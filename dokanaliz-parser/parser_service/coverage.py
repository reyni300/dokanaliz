"""
Сколько документа РЕАЛЬНО обработано — по самому скану, без штрафов и весов.

Не «100% минус штрафы за найденные проблемы» (так оценка ничего не знает о
том, чего не заметила), а доля: обработано / есть на документе.

  Знаменатель — что на скане действительно есть. Берём картинку страницы,
  убираем цветные чернила (печать, подпись) и линейки таблицы; что осталось
  тёмным — чернила, то есть содержимое документа:
    • ячейка строки данных таблицы (строки с кодом), в которой есть чернила;
    • участок текста вне строк данных: шапка, реквизиты, разделы, подписи
      (слово, кусок строки).
  Числитель — что из этого есть в результате:
    • ячейка — в tables[] у этой строки и графы есть текст;
    • участок текста — его чернила хотя бы наполовину лежат внутри блоков
      результата (pages[].segments).

  Ячейками считаются только строки данных: сетка страницы общая, и над
  таблицей в неё попадают реквизиты («Организация», «Адрес») со своими
  графами — по графам основной таблицы их делить нельзя.

Верность прочитанного здесь НЕ проверяется: «5r00» вместо «5 100» —
ячейка обработана. Верность — это сверка с эталоном, отдельная задача.

Результат — result.processing:

    percent, ok, total            итог по документу
    stats    [{name, title, ok, total}]   по видам (как accuracy.stats у PaddleOCR)
    pages    [{page, ok, total, percent}]
    missed   [{id, page, kind, title, x, y, w, h, row, column, code, label}]

и слой «Не обработано» (layers) — рамки пропущенного на листе.

Считается в конце разбора; разбору, сделанному раньше, — при первой выдаче
(картинки страниц лежат рядом), результат кэшируется в processing.json.
"""

import json
import os

PROCESSING_FILE = 'processing.json'
LAYER_ID = 'missed'

# На 300 dpi (страница A4 — 3508 пикселей в высоту); на другом разрешении
# пороги масштабируются по высоте страницы
ТЕМНЕЕ = 150               # серое темнее — чернила
ЦВЕТНОСТЬ = 45             # цветное (печать, подпись) — не содержимое
ОТСТУП = 6                 # от линейки строки внутрь ячейки
ОТСТУП_ГРАФЫ = 2           # от линейки графы: прочерк стоит почти вплотную к ней
МИН_ЧЕРНИЛ = 40            # пикселей чернил в ячейке, чтобы считать её непустой
МИН_ВЫСОТА = 8             # ниже — соринка
ПРОЧЕРК_ВЫСОТА = 12        # прочерк: низкий и широкий

KINDS = [
    ('labels', 'названия строк'),
    ('codes', 'коды строк'),
    ('values', 'значения'),
    ('dashes', 'прочерки'),
    ('text', 'текст: шапка, реквизиты, разделы, подписи'),
]
TITLES = dict(KINDS)


# --- чернила на скане ------------------------------------------------------------
ПЫЛИНКА = 4              # пикселей на 300 dpi: точка-пылинка, а не знак


def ink_mask(rgb, scale=1.0):
    """Картинка страницы -> маска чернил (bool) без цветного и без линеек таблицы."""
    import cv2
    import numpy as np
    img = rgb[:, :, :3].astype(np.int16) if rgb.ndim == 3 else None
    gray = (cv2.cvtColor(rgb[:, :, :3], cv2.COLOR_RGB2GRAY) if rgb.ndim == 3 else rgb)
    ink = gray < ТЕМНЕЕ
    if img is not None:
        ink &= (img.max(axis=2) - img.min(axis=2)) <= ЦВЕТНОСТЬ
    m = ink.astype(np.uint8) * 255
    h, w = m.shape
    lines = cv2.add(
        cv2.morphologyEx(m, cv2.MORPH_OPEN,
                         cv2.getStructuringElement(cv2.MORPH_RECT, (max(25, w // 25), 1))),
        cv2.morphologyEx(m, cv2.MORPH_OPEN,
                         cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(25, h // 25)))))
    lines = cv2.dilate(lines, np.ones((3, 3), np.uint8))
    mask = (m > 0) & (lines == 0)
    # Пылинки скана — точки в несколько пикселей — не чернила: одна такая в
    # клетке растягивала рамку чернил, и прочерк рядом с ней переставал
    # выглядеть прочерком. Самый маленький прочерк — от 15 пикселей
    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
    specks = stats[:, cv2.CC_STAT_AREA] <= ПЫЛИНКА * scale * scale
    specks[0] = False
    if specks.any():
        mask &= ~specks[labels]
    return mask


def looks_like_dash(n, box, cell_width, scale):
    """
    Чернила ячейки значения — прочерк «-»: низкие и широкие, и их мало.
    Шире половины ячейки — уже не прочерк, а остаток линейки.
    n — пикселей чернил, box — их рамка (как отдаёт _ink_box).
    """
    return bool(box) and (box['h'] <= ПРОЧЕРК_ВЫСОТА * scale
                          # шире высоты хотя бы в 1,6 раза: прочерк в 6 пикселей
                          # высотой бывает всего 10 в ширину (строка 660)
                          and max(1.6 * box['h'], 8 * scale) <= box['w'] <= 0.5 * cell_width
                          and n >= 15 * scale * scale)


def cell_ink(mask, cols, rows, r, c, scale):
    """
    Чернила внутри ячейки (r, c) сетки, без её линеек: (пикселей, рамка или None).

    Сверху и снизу отступаем от линеек на ОТСТУП, а слева и справа — на
    ОТСТУП_ГРАФЫ: значения в бланке прижаты вправо, и прочерк стоит почти
    вплотную к линейке графы. С отступом 6 пикселей от него оставалась
    половина (7×5 вместо 12×5), он не проходил по виду прочерка и терялся
    вовсе — в balans-1kv-2026 так пропадали прочерки строк 280, 634–660.
    Сами вертикальные линейки из маски уже убраны (ink_mask).
    """
    отступ = max(2, int(ОТСТУП * scale))
    сбоку = max(1, int(ОТСТУП_ГРАФЫ * scale))
    return _ink_box(mask, cols[c] + сбоку, rows[r] + отступ,
                    cols[c + 1] - сбоку, rows[r + 1] - отступ, scale)


def _ink_box(mask, x0, y0, x1, y1, scale):
    """Чернила в прямоугольнике: (пикселей, рамка чернил или None)."""
    import numpy as np
    part = mask[max(0, y0):max(0, y1), max(0, x0):max(0, x1)]
    n = int(part.sum())
    if not n:
        return 0, None
    ys, xs = np.where(part)
    box = {'x': int(x0 + xs.min()), 'y': int(y0 + ys.min()),
           'w': int(xs.max() - xs.min() + 1), 'h': int(ys.max() - ys.min() + 1)}
    return n, box


# --- таблицы ---------------------------------------------------------------------
def _table_cells(table):
    """(ряд, графа) -> текст ячейки в результате."""
    read = {}
    for row in table.get('rows') or []:
        for cell in row.get('cells') or []:
            # подставленное из справочника формы — не распознано: считаем то, что прочитал OCR
            text = cell.get('ocr_text', '') if cell.get('source') == 'form' else cell.get('text')
            read[(row['index'], cell['column'])] = str(text or '').strip()
    return read


_ЧИСЛО = set('0123456789 ()-–—.,')


def _garbage_number(text):
    """В значении буквы или знаки: «5r00», «1O5» — прочитано, но не число."""
    t = str(text).replace('\u00a0', ' ')
    return bool(t) and not all(ch in _ЧИСЛО for ch in t)


def _row_kinds(table):
    return {row['index']: row for row in table.get('rows') or []}


DATA_KINDS = ('item', 'total')     # строки данных: с кодом строки


def data_rows(page, table):
    """Ряды сетки — строки данных таблицы: [(ряд, y0, y1, строка)]."""
    rows = (page.get('table_grid') or {}).get('rows') or []
    known = {row.get('index'): row for row in (table or {}).get('rows') or []}
    data = [r for r, row in known.items()
            if row.get('kind') in DATA_KINDS and r is not None and r + 1 < len(rows)]
    if not data:
        return []
    # Ряд внутри таблицы, которого нет в результате вовсе, — потерянная
    # строка данных: её ячейки тоже считаются (и все — необработанными)
    out = []
    for r in range(min(data), max(data) + 1):
        row = known.get(r)
        if row is None:
            out.append((r, rows[r], rows[r + 1], {'index': r, 'kind': 'lost'}))
        elif row.get('kind') in DATA_KINDS:
            out.append((r, rows[r], rows[r + 1], row))
    return out


def table_items(page, table, mask, scale):
    """Ячейки строк данных с чернилами: [(вид, обработана, рамка, ряд, графа, код, подпись)]."""
    grid = page.get('table_grid') or {}
    rows, cols = grid.get('rows') or [], grid.get('cols') or []
    if len(rows) < 2 or len(cols) < 2:
        return []
    roles = {c['index']: c['role'] for c in (table or {}).get('columns') or []}
    read = _table_cells(table or {})
    out = []
    for r, _y0, _y1, row in data_rows(page, table):
        for c in range(len(cols) - 1):
            n, box = cell_ink(mask, cols, rows, r, c, scale)
            if not box:
                continue
            role = roles.get(c, 'value')
            # Прочерк «-» — низкий и широкий, и чернил в нём мало: проверяем его
            # раньше, чем отсеивать соринки, иначе он отсеялся бы вместе с ними
            if role == 'value' and looks_like_dash(n, box, cols[c + 1] - cols[c], scale):
                kind = 'dashes'
            elif n < МИН_ЧЕРНИЛ * scale * scale or box['h'] < МИН_ВЫСОТА * scale:
                continue                        # соринка
            elif role == 'label':
                kind = 'labels'
            elif role == 'code':
                kind = 'codes'
            else:
                kind = 'values'
            text = read.get((r, c), '')
            # «5r00» в графе значений: ячейка прочитана, но это не число —
            # считаем её необработанной (и подсвечиваем), а не «взятой»
            мусор = kind == 'values' and _garbage_number(text)
            out.append((kind, bool(text) and not мусор, box, r, c,
                        row.get('code'), row.get('label'), text if мусор else None))
    return out


# --- текст вне таблиц ------------------------------------------------------------
def text_items(page, tables, mask, scale):
    """Участки текста вне строк данных: [(вид, обработан, рамка)]."""
    import cv2
    import numpy as np
    outside = mask.copy()
    cols = (page.get('table_grid') or {}).get('cols') or []
    if cols and tables:
        # строки данных уже посчитаны ячейками — из текста их убираем
        x0, x1 = max(0, cols[0] - 4), cols[-1] + 4
        for _r, y0, y1, _row in data_rows(page, tables[0]):
            outside[max(0, y0 - 2):y1 + 2, x0:x1] = False
    if not outside.any():
        return []
    # буквы -> слова и куски строк: склеиваем по горизонтали
    kx, ky = max(3, int(25 * scale)), max(1, int(5 * scale))
    joined = cv2.dilate(outside.astype(np.uint8), np.ones((ky, kx), np.uint8))
    n, labels, stats, _ = cv2.connectedComponentsWithStats(joined)
    covered = np.zeros_like(mask)
    p = max(2, int(4 * scale))
    for seg in page.get('segments') or []:
        b = seg.get('bbox') or {}
        if seg.get('restored'):
            continue                            # подставлен из справочника — не распознан
        if b:
            covered[max(0, b['y'] - p):b['y'] + b['h'] + p,
                    max(0, b['x'] - p):b['x'] + b['w'] + p] = True
    out = []
    H, W = mask.shape
    поле = int(0.015 * min(H, W))               # у края листа — тень сканера, не текст
    for i in range(1, n):
        x, y, w, h, _ = stats[i]
        if h < МИН_ВЫСОТА * scale * 1.5 or w < 6 * scale:
            continue                            # соринки и обрывки
        if x < поле or y < поле or x + w > W - поле or y + h > H - поле:
            continue
        region = (labels[y:y + h, x:x + w] == i) & outside[y:y + h, x:x + w]
        ink = int(region.sum())
        if ink < МИН_ЧЕРНИЛ * scale * scale:
            continue
        inside = int((region & covered[y:y + h, x:x + w]).sum())
        out.append(('text', inside >= 0.5 * ink, {'x': int(x), 'y': int(y), 'w': int(w), 'h': int(h)}))
    return out


# --- по документу ----------------------------------------------------------------
def page_rgb(path):
    from PIL import Image
    import numpy as np
    with Image.open(path) as img:
        return np.array(img.convert('RGB'))


def measure(result, image_of):
    """
    result — итоговый JSON; image_of(n) — путь к картинке страницы n или None.
    Отдаёт processing или None, если сканов нет (загруженный JSON без документа).
    """
    stats = {k: [0, 0] for k, _ in KINDS}
    pages_out, missed = [], []
    tables_by_page = {}
    for t in result.get('tables') or []:
        tables_by_page.setdefault(t.get('page'), []).append(t)
    any_scan = False
    for page in result.get('pages') or []:
        n = page['number']
        path = image_of(n)
        if not path:
            continue
        rgb = page_rgb(path)
        scale = rgb.shape[0] / 3508.0
        mask = ink_mask(rgb, scale)
        if not mask.any():
            continue                            # белый лист: документа не прислали
        any_scan = True
        tables = tables_by_page.get(n, [])
        items = []
        for kind, ok, box, r, c, code, label, мусор in table_items(
                page, tables[0] if tables else None, mask, scale):
            extra = {'row': r, 'column': c, 'code': code, 'label': label}
            if мусор:
                extra.update(reason='не число', got=мусор)
            items.append((kind, ok, box, extra))
        for kind, ok, box in text_items(page, tables, mask, scale):
            items.append((kind, ok, box, {}))
        ok_n = sum(1 for _, ok, _, _ in items if ok)
        pages_out.append({'page': n, 'ok': ok_n, 'total': len(items),
                          'percent': round(100.0 * ok_n / len(items), 1) if items else None})
        for kind, ok, box, extra in items:
            stats[kind][1] += 1
            if ok:
                stats[kind][0] += 1
                continue
            missed.append(dict({'id': 'p%d-m%d' % (n, len(missed) + 1), 'page': n,
                                'kind': kind, 'title': TITLES[kind]}, **box,
                               **{k: v for k, v in extra.items() if v is not None}))
    if not any_scan:
        return None
    ok = sum(v[0] for v in stats.values())
    total = sum(v[1] for v in stats.values())
    return {
        'percent': round(100.0 * ok / total, 1) if total else None,
        'ok': ok,
        'total': total,
        'stats': [{'name': k, 'title': t, 'ok': stats[k][0], 'total': stats[k][1]}
                  for k, t in KINDS if stats[k][1]],
        'pages': pages_out,
        'missed': missed,
        'method': 'Доля обработанного по самому скану: элементы, где на листе есть '
                  'чернила (ячейки таблицы и участки текста; печать, подпись и линейки '
                  'не считаются), и сколько из них есть в результате. Верность '
                  'прочитанного не проверяется.',
    }


def missed_layer(processing):
    """Слой «Не обработано»: рамки пропущенного на листе."""
    items = []
    for m in processing.get('missed') or []:
        where = []
        if m.get('code'):
            where.append('строка %s' % m['code'])
        elif m.get('row') is not None:
            where.append('ряд %d' % (m['row'] + 1))
        if m.get('column') is not None:
            where.append('графа %d' % (m['column'] + 1))
        reason = (' (прочитано «%s» — не число)' % m['got']) if m.get('reason') else ''
        items.append({'page': m['page'], 'id': m['id'],
                      'x': m['x'], 'y': m['y'], 'w': m['w'], 'h': m['h'],
                      'label': m['title'] + (' — ' + ', '.join(where) if where else '') + reason})
    return {'id': LAYER_ID, 'title': 'Не обработано',
            'description': 'есть на скане, но нет в результате (%s%% обработано)'
                           % processing.get('percent'),
            'color': '#ef4444', 'enabled': False, 'text': False, 'fill': True,
            'dashed': False, 'items': items}


def attach(result, processing):
    """processing и слой «Не обработано» — в результат (на месте)."""
    if not processing:
        return result
    result['processing'] = processing
    layers = result.get('layers')
    if isinstance(layers, list) and not any(
            isinstance(l, dict) and l.get('id') == LAYER_ID for l in layers):
        layers.append(missed_layer(processing))
    return result


def save(work_dir, processing):
    path = os.path.join(work_dir, PROCESSING_FILE)
    with open(path + '.tmp', 'w', encoding='utf-8') as f:
        json.dump(processing, f, ensure_ascii=False, indent=1)
    os.replace(path + '.tmp', path)


def apply(result, work_dir, image_of):
    """
    При выдаче: processing из processing.json, а нет его — посчитать по
    картинкам страниц и сохранить (разбор, сделанный до появления подсчёта).
    """
    if not result or 'processing' in result:
        return result
    path = os.path.join(work_dir, PROCESSING_FILE)
    processing = None
    if os.path.isfile(path):
        with open(path, encoding='utf-8') as f:
            processing = json.load(f)
    else:
        try:
            processing = measure(result, image_of)
        except Exception:                       # подсчёт — дополнение, выдачу не роняет
            processing = None
        if processing is not None:
            try:
                save(work_dir, processing)
            except OSError:
                pass
    return attach(result, processing)
