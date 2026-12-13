"""
Повреждения документа: клякса, закрашено или зачёркнуто маркером, надрыв.

Сервис ищет их по самой картинке страницы и говорит:
  • ГДЕ — страница и рамка места на скане;
  • ЧТО — вид повреждения;
  • ЧТО ПОТЕРЯНО — какие клетки таблицы оно задело (строка с кодом и
    названием, графа с годом) и что сервис в них прочитал: ничего (значение
    потеряно) или что-то (прочитано ненадёжно — оно под повреждением).

Как ищется:
  • Закрашено, зачёркнуто, клякса — сплошное тёмное или цветное пятно. Буквы,
    цифры, линейки, печать и подпись состоят из штрихов в несколько пикселей;
    если «стереть» всё тоньше ~11 пикселей (морфологическое открытие),
    остаются только сплошные пятна. Длинное и низкое — закрашено/зачёркнуто
    маркером, остальное — клякса.
  • Надрыв — тёмная неровная линия поперёк строк таблицы (край надорванной
    бумаги или тень от него). Буквы не бывают выше строки, линейки прямые и
    стираются, печать и подпись цветные — остаётся сам надрыв.

Результат — result.damage:

    count, affected               сколько мест и сколько из них задели данные
    items [{id, page, kind, title, x, y, w, h, where, affects,
            cells: [{row, column, code, label, column_title, got, status}]}]

и два слоя: «Повреждения» (сами места на скане) и «Потеряно из-за
повреждений» (задетые клетки; на листе результата в их рамке написано, что
там случилось). Считается в конце разбора; разбору, сделанному раньше, — при
первой выдаче, кэшируется в damage.json.
"""

import json
import os

DAMAGE_FILE = 'damage.json'
LAYER_ID = 'damage'
CELLS_LAYER_ID = 'damage_cells'

# На 300 dpi; на другом разрешении — по высоте страницы
ТЁМНОЕ = 110             # маркер и клякса темнее букв скана
ЦВЕТНОСТЬ = 45           # цветное пятно (синие чернила)
ШТРИХ = 11               # тоньше — буквы, линейки, печать, подпись
МИН_ПЛОЩАДЬ = 900        # пикселей сплошного пятна
МИН_ТОЛЩИНА = 14
ПОЛЕ = 0.012             # у края листа — тень сканера, не повреждение
ЗАДЕТА = 0.08            # доля клетки под повреждением, чтобы считать её задетой

KINDS = {
    'marker': 'закрашено маркером',
    'blot': 'клякса',
    'color_blot': 'клякса (цветная)',
    'tear': 'надрыв',
}


def _masks(rgb, scale):
    import cv2
    import numpy as np
    img = rgb[:, :, :3]
    gray = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)
    i16 = img.astype(np.int16)
    colored = ((i16.max(axis=2) - i16.min(axis=2)) > ЦВЕТНОСТЬ) & (gray < 200)
    dark = gray < ТЁМНОЕ
    k = max(5, int(round(ШТРИХ * scale)) | 1)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
    solid = cv2.morphologyEx((dark | colored).astype(np.uint8), cv2.MORPH_OPEN, kernel)
    return solid, colored, gray


def _part_of_stamp(region, clabels, cstats, colored, spot_area):
    """Пятно — часть большой редкой цветной фигуры (печать, росчерк подписи)?"""
    import numpy as np
    ids = clabels[region]
    ids = ids[ids > 0]
    if not len(ids):
        return False
    j = int(np.bincount(ids).argmax())
    x, y, w, h, _ = cstats[j]
    if w * h < 3 * spot_area:
        return False                                    # фигура — само пятно: клякса
    fill = float(colored[y:y + h, x:x + w].sum()) / max(1, w * h)
    return fill < 0.35


def find_spots(rgb, scale=None):
    """Сплошные пятна страницы: [(вид, рамка)]."""
    import cv2
    H, W = rgb.shape[:2]
    scale = scale or H / 3508.0
    import numpy as np
    solid, colored, _gray = _masks(rgb, scale)
    n, labels, stats, _ = cv2.connectedComponentsWithStats(solid)
    поле = int(ПОЛЕ * min(H, W))
    # Цветные фигуры целиком (печать, подпись): буквы печати толстые и
    # «открытие» их не стирает, но вся печать — большая и редкая фигура,
    # а клякса — сплошная
    k = max(3, int(9 * scale))
    cn, clabels, cstats, _ = cv2.connectedComponentsWithStats(
        cv2.dilate(colored.astype(np.uint8), np.ones((k, k), np.uint8)))
    out = []
    for i in range(1, n):
        x, y, w, h, area = stats[i]
        if area < МИН_ПЛОЩАДЬ * scale * scale or min(w, h) < МИН_ТОЛЩИНА * scale:
            continue
        if x < поле or y < поле or x + w > W - поле or y + h > H - поле:
            continue                                    # тень у края листа
        region = labels[y:y + h, x:x + w] == i
        if region.sum() < 0.45 * w * h:
            continue                                    # не сплошное: кольцо печати, дуга росчерка
        цветного = float((colored[y:y + h, x:x + w] & region).sum()) / max(1, int(region.sum()))
        if цветного > 0.3 and _part_of_stamp(region, clabels[y:y + h, x:x + w], cstats, colored, w * h):
            continue                                    # кусок печати или подписи
        if w >= 3 * h:
            kind = 'marker'
        elif цветного > 0.5:
            kind = 'color_blot'
        else:
            kind = 'blot'
        out.append((kind, {'x': int(x), 'y': int(y), 'w': int(w), 'h': int(h)}))
    return out


def _thin(part, scale):
    """Линия, а не буквы: в большинстве своих строчек пикселей она узкая."""
    import numpy as np
    widths = [int(np.ptp(np.where(r)[0])) + 1 for r in part if r.any()]
    return bool(widths) and float(np.median(widths)) <= 15 * scale


def _jagged(part, scale):
    """Линия рваная, а не прямая: середины её строк заметно уходят от прямой."""
    import numpy as np
    ys = [y for y in range(part.shape[0]) if part[y].any()]
    if len(ys) < 10:
        return False
    xs = [float(np.where(part[y])[0].mean()) for y in ys]
    k, c = np.polyfit(ys, xs, 1)
    resid = np.array(xs) - (k * np.array(ys) + c)
    return float(resid.std()) > max(2.5, 5.0 * scale)


def find_tears(rgb, grid, data_span=None, scale=None):
    """
    Надрывы: тёмная неровная линия поперёк строк таблицы — край надорванной
    бумаги или тень от него на скане. Буквы и цифры не выше строки, линейки
    таблицы прямые (их стираем), подпись и печать — цветные и под таблицей.
    Значит, тонкая рваная тёмная линия внутри таблицы через 2,5 строки и больше — надрыв.
    data_span — (первый, последний) ряд сетки с данными: ищем только там.

    Надрыв на светлой крышке сканера (бумаги нет — белое) так не увидеть:
    он виден только по пропавшему тексту, а это «Не обработано».
    """
    import cv2
    import numpy as np
    rows, cols = (grid or {}).get('rows') or [], (grid or {}).get('cols') or []
    if len(rows) < 3 or len(cols) < 2:
        return []
    H, W = rgb.shape[:2]
    scale = scale or H / 3508.0
    _solid, colored, gray = _masks(rgb, scale)
    ink = ((gray < 150) & ~colored).astype(np.uint8) * 255
    lines = cv2.add(
        cv2.morphologyEx(ink, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (max(25, W // 25), 1))),
        cv2.morphologyEx(ink, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(25, H // 25)))))
    rest = (ink > 0) & (cv2.dilate(lines, np.ones((3, 3), np.uint8)) == 0)
    # там, где надрыв пересекал линейку, его стёрли вместе с ней — сшиваем
    k = max(5, int(11 * scale))
    joined = cv2.dilate(rest.astype(np.uint8), np.ones((k, 3), np.uint8))
    lo, hi = data_span if data_span else (0, len(rows) - 2)
    y0, y1 = rows[max(0, lo)], rows[min(len(rows) - 1, hi + 1)]
    x0, x1 = cols[0], cols[-1]
    row_h = float(np.median(np.diff(rows)))
    n, labels, stats, _ = cv2.connectedComponentsWithStats(joined)
    out = []
    for i in range(1, n):
        x, y, w, h, _a = stats[i]
        if h < 2.5 * row_h or w < 8 * scale:
            continue                                     # ниже 2,5 строк — буквы (бывают сшиты по две); узкое — линейка
        if x < x0 - 5 or x + w > x1 + 5 or y + h < y0 or y > y1:
            continue                                     # вне таблицы или заходит за её край (тень у края листа)
        cy0, cy1 = max(y, y0), min(y + h, y1)
        if cy1 - cy0 < 2.5 * row_h:
            continue                                     # в таблицу заходит краем
        part = rest[y:y + h, x:x + w] & (labels[y:y + h, x:x + w] == i)
        if part.sum() > 0.25 * w * h:
            continue                                     # сплошное — это пятно, его ищет find_spots
        mean_x = x + float(np.where(part)[1].mean())
        if any(abs(mean_x - cx) <= 12 * scale for cx in cols):
            continue                                     # вдоль линейки графы — её неровный остаток
        if not _thin(part, scale):
            continue                                     # буквы соседних строк, сшитые через стёртую линейку
        if not _jagged(part, scale):
            continue                                     # прямая — остаток линейки скана с наклоном
        out.append(('tear', {'x': int(x), 'y': int(y), 'w': int(w), 'h': int(h)}))
    return out


# --- что задето -------------------------------------------------------------------
def _overlap(a, b):
    w = min(a['x'] + a['w'], b['x'] + b['w']) - max(a['x'], b['x'])
    h = min(a['y'] + a['h'], b['y'] + b['h']) - max(a['y'], b['y'])
    return max(0, w) * max(0, h)


def _column_title(table, c):
    col = next((x for x in table.get('columns') or [] if x.get('index') == c), {})
    if col.get('role') == 'label':
        return 'название'
    if col.get('role') == 'code':
        return 'код строки'
    return col.get('period') or col.get('header') or 'графа %d' % (c + 1)


def _heading(label):
    """Заголовок раздела («II. КРАТКОСРОЧНЫЕ АКТИВЫ») пишется прописными."""
    letters = [ch for ch in str(label or '') if ch.isalpha()]
    return len(letters) >= 4 and sum(ch.isupper() for ch in letters) >= 0.7 * len(letters)


def _neighbours(table, r):
    """Коды ближайших строк данных выше и ниже ряда r."""
    data = [(x['index'], x.get('code')) for x in table.get('rows') or []
            if x.get('code') and x.get('kind') in ('item', 'total')]
    above = [c for i, c in data if i < r]
    below = [c for i, c in data if i > r]
    return (above[-1] if above else None), (below[0] if below else None)


def affected_cells(box, table, grid):
    """Клетки таблицы под повреждением: [{row, column, code, label, column_title, got, status, x, y, w, h}]."""
    rows, cols = (grid or {}).get('rows') or [], (grid or {}).get('cols') or []
    if not table or len(rows) < 2 or len(cols) < 2:
        return []
    by_index = {r.get('index'): r for r in table.get('rows') or []}
    out = []
    for r in range(len(rows) - 1):
        row = by_index.get(r)
        if row is None or row.get('kind') in ('other', 'numbering'):
            continue
        for c in range(len(cols) - 1):
            cell_box = {'x': cols[c], 'y': rows[r], 'w': cols[c + 1] - cols[c], 'h': rows[r + 1] - rows[r]}
            if _overlap(box, cell_box) < ЗАДЕТА * cell_box['w'] * cell_box['h']:
                continue
            cell = next((x for x in row.get('cells') or [] if x.get('column') == c), None)
            got = str(cell.get('text') or '') if cell else ''
            place = None
            if not row.get('code') and row.get('kind') != 'header' and not _heading(row.get('label')):
                # код строки под повреждением — называем её по соседям
                up, down = _neighbours(table, r)
                place = ('строка между %s и %s' % (up, down) if up and down
                         else 'строка после %s' % up if up else 'строка перед %s' % down if down else None)
            out.append(dict(cell_box, row=r, column=c, code=row.get('code'),
                            label=None if place else row.get('label'), place=place,
                            column_title=_column_title(table, c), got=got,
                            status='unsure' if got else 'lost'))
    return out


def _where(item_cells, box, table, grid):
    if item_cells:
        codes = sorted({c['code'] for c in item_cells if c.get('code')})
        places = sorted({c['place'] for c in item_cells if c.get('place')})
        labels = [c['label'] for c in item_cells if c.get('label') and not c.get('code')]
        if codes or places:
            parts = (['строки ' + ', '.join(codes) if len(codes) > 1 else 'строка ' + codes[0]]
                     if codes else []) + places
            return '; '.join(parts)
        if labels:
            return '«%s»' % labels[0]
        return 'таблица'
    rows = (grid or {}).get('rows') or []
    if table and rows and rows[0] <= box['y'] + box['h'] / 2 <= rows[-1]:
        return 'таблица, данные не задеты'
    return 'вне таблицы'


def measure(result, image_of):
    """result — итоговый JSON; image_of(n) — путь к картинке страницы n или None."""
    from .coverage import page_rgb
    tables = {t.get('page'): t for t in result.get('tables') or []}
    items, any_scan = [], False
    for page in result.get('pages') or []:
        n = page['number']
        path = image_of(n)
        if not path:
            continue
        any_scan = True
        rgb = page_rgb(path)
        scale = rgb.shape[0] / 3508.0
        grid = page.get('table_grid')
        table = tables.get(n)
        span = None
        if table:
            data = [r['index'] for r in table.get('rows') or [] if r.get('kind') in ('item', 'total')]
            span = (min(data), max(data)) if data else None
        found = find_spots(rgb, scale) + (find_tears(rgb, grid, span, scale) if span else [])
        for kind, box in found:
            cells = affected_cells(box, table, grid) if table else []
            k = len(items) + 1
            items.append(dict(box, id='p%d-d%d' % (n, k), page=n, kind=kind, title=KINDS[kind],
                              where=_where(cells, box, table, grid),
                              affects=bool(cells), cells=cells))
    if not any_scan:
        return None
    return {
        'count': len(items),
        'affected': sum(1 for it in items if it['affects']),
        'items': items,
        'method': 'Повреждения по самой картинке страницы: сплошные пятна (клякса, '
                  'закрашено маркером) и тёмные линии поперёк строк таблицы (надрыв). '
                  'Для каждого — клетки таблицы, которые оно задело, и что в них прочитано.',
    }


def _cell_text(item, cell):
    """Надпись в рамке клетки на листе результата — коротко: прочитанное видно рядом."""
    if cell['status'] == 'lost':
        return '⚠ не прочитано: %s' % item['title']
    return '⚠ %s' % item['title']


def _cell_label(item, cell):
    """Подсказка к клетке — полностью: что задето и что прочитано."""
    if cell['status'] == 'lost':
        return 'не прочитано: %s' % item['title']
    return 'прочитано «%s», но оно под повреждением (%s) — ненадёжно' % (cell['got'], item['title'])


def layers_of(damage):
    spots, cells = [], []
    for it in damage.get('items') or []:
        where = it.get('where') or ''
        spots.append({'page': it['page'], 'id': it['id'], 'x': it['x'], 'y': it['y'],
                      'w': it['w'], 'h': it['h'], 'text': it['title'],
                      'label': '%s — %s' % (it['title'], where)})
        for j, c in enumerate(it.get('cells') or [], start=1):
            what = (c.get('code') and 'строка %s' % c['code'] or c.get('place')
                    or c.get('label') and '«%s»' % c['label'] or 'клетка')
            cells.append({'page': it['page'], 'id': '%s-c%d' % (it['id'], j), 'damage': it['id'],
                          'x': c['x'], 'y': c['y'], 'w': c['w'], 'h': c['h'],
                          'text': _cell_text(it, c),
                          'label': '%s, %s: %s' % (what, c['column_title'], _cell_label(it, c)),
                          'weak': c['status'] == 'unsure' or None})
    has = bool(spots)
    return [
        {'id': LAYER_ID, 'title': 'Повреждения', 'enabled': has,
         'description': 'клякса, закрашено маркером, надрыв — где на скане (%d)' % len(spots),
         'color': '#be123c', 'text': False, 'fill': True, 'dashed': False, 'items': spots},
        {'id': CELLS_LAYER_ID, 'title': 'Потеряно из-за повреждений', 'enabled': has,
         'description': 'клетки таблицы под повреждением: что там должно быть и что прочитано',
         'color': '#e11d48', 'text': True, 'fill': False, 'dashed': True, 'items': cells},
    ]


def attach(result, damage):
    if not damage:
        return result
    result['damage'] = damage
    layers = result.get('layers')
    if isinstance(layers, list):
        layers[:] = [l for l in layers
                     if not (isinstance(l, dict) and l.get('id') in (LAYER_ID, CELLS_LAYER_ID))]
        if damage.get('items'):                 # нет повреждений — нет и слоёв
            layers.extend(layers_of(damage))
    return result


def save(work_dir, damage):
    path = os.path.join(work_dir, DAMAGE_FILE)
    with open(path + '.tmp', 'w', encoding='utf-8') as f:
        json.dump(damage, f, ensure_ascii=False, indent=1)
    os.replace(path + '.tmp', path)


def apply(result, work_dir, image_of):
    """При выдаче: damage из damage.json, а нет его — посчитать по картинкам и сохранить."""
    if not result or 'damage' in result:
        return result
    path = os.path.join(work_dir, DAMAGE_FILE)
    damage = None
    if os.path.isfile(path):
        with open(path, encoding='utf-8') as f:
            damage = json.load(f)
    else:
        try:
            damage = measure(result, image_of)
        except Exception:                       # дополнение: выдачу не роняет
            damage = None
        if damage is not None:
            try:
                save(work_dir, damage)
            except OSError:
                pass
    return attach(result, damage)
