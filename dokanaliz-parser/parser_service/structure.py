"""
Весь текст страницы и структура таблицы бланка.

До сих пор наружу уходили только найденные значения полей. Здесь собирается
всё остальное, что есть на странице:

- строки текста — весь распознанный текст по порядку чтения, с координатами;
- таблица бланка — строки и графы по линейкам самого документа: название
  показателя, код строки, заголовки граф и значения в ячейках. Каждая
  ячейка знает свою строку и графу, поэтому у любого значения есть связь
  с названием показателя и с заголовком графы.

Разбор идёт по той же сетке и тем же функциям, что и подсветка значений
(rule_fields), — таблица и поля не могут разойтись.
"""

import rule_fields as rf


# --- общие мелочи -----------------------------------------------------------
def _bbox(blocks):
    if not blocks:
        return None
    left = min(b.get('left', 0) for b in blocks)
    top = min(b.get('top', 0) for b in blocks)
    right = max(b.get('left', 0) + b.get('width', 0) for b in blocks)
    bottom = max(b.get('top', 0) + b.get('height', 0) for b in blocks)
    return {'x': int(left), 'y': int(top), 'w': int(right - left), 'h': int(bottom - top)}


def _box(block):
    return {'x': int(block.get('left', 0)), 'y': int(block.get('top', 0)),
            'w': int(block.get('width', 0)), 'h': int(block.get('height', 0)),
            'text': str(block.get('text', '')),
            'confidence': block.get('confidence')}


def _word(block):
    """Слово для вывода: текст, x, y, w, h, уверенность."""
    return {'text': str(block.get('text', '')),
            'x': int(block.get('left', 0)), 'y': int(block.get('top', 0)),
            'w': int(block.get('width', 0)), 'h': int(block.get('height', 0)),
            'confidence': block.get('confidence')}


def _rows(items):
    """
    Блоки -> строки (по вертикали), слева направо. Тот же признак, что у
    rf.group_lines, но без отсева «обрывков рамки»: сюда приходят уже
    отобранные слова и блоки, терять их нельзя.
    """
    rows = []
    for b in sorted(items, key=lambda b: (b.get('top', 0), b.get('left', 0))):
        top, bottom = b.get('top', 0), b.get('top', 0) + b.get('height', 0)
        for row in rows:
            r_top = min(q.get('top', 0) for q in row)
            r_bottom = max(q.get('top', 0) + q.get('height', 0) for q in row)
            overlap = min(bottom, r_bottom) - max(top, r_top)
            shortest = min(bottom - top, r_bottom - r_top) or 1
            centers = abs((top + bottom) / 2 - (r_top + r_bottom) / 2)
            if overlap > 0.4 * shortest and centers < 0.5 * (r_bottom - r_top or 1):
                row.append(b)
                break
        else:
            rows.append([b])
    for row in rows:
        row.sort(key=lambda b: b.get('left', 0))
    rows.sort(key=lambda row: min(b.get('top', 0) for b in row))
    return rows


def value_pieces(blocks):
    """
    Слова значения -> куски, каждый в своём месте страницы: по строкам, а в
    строке ещё и по большим промежуткам. Так значение, встреченное на
    странице несколько раз, не склеивается в одну рамку на полстраницы.
    """
    pieces = []
    for row in _rows([b for b in blocks if str(b.get('text', '')).strip()]):
        pieces.extend(rf.split_cells(row))
    return pieces


# --- что считать текстом ---------------------------------------------------
MIN_CONFIDENCE = 10          # ниже — не слово, а печать или росчерк подписи (у них 0-9)
MAX_HEIGHT_FACTOR = 2.0      # выше двух строк — картинка (печать, подпись), не буквы
MIN_HEIGHT_FACTOR = 0.35     # буква не бывает ниже трети строки — это обрывок линии («a ee ee»)
SIGN_MIN_CONFIDENCE = 50     # одинокий знак без букв и цифр («+») — только уверенно прочитанный


def text_words(blocks, min_conf=MIN_CONFIDENCE):
    """
    Слова страницы без «мусора» — того, что Tesseract нашёл в печати и
    росчерках подписей: огромные рамки высотой в несколько строк и слова,
    прочитанные почти наугад. Слова с цифрами по уверенности не отсеиваем:
    одиночная цифра в ячейке бывает прочитана неуверенно, но это значение.

    min_conf=None — по уверенности не отсеивать вовсе. Так разбирается
    таблица: на сером скане настоящие слова («задолженность», «АКТИВЫ»)
    бывают прочитаны с уверенностью 10-30, и порог выбрасывал их из текста.
    """
    words = [b for b in blocks if str(b.get('text', '')).strip()]
    heights = sorted(b.get('height', 0) for b in words)
    median = heights[len(heights) // 2] if heights else 0
    kept = []
    for b in words:
        text = str(b.get('text', ''))
        if median and b.get('height', 0) > MAX_HEIGHT_FACTOR * median:
            continue
        # Буквы высотой в несколько пикселей — пунктир или линия, которую
        # Tesseract прочитал как «a ee ee a a». Прочерки в таблице (без букв)
        # такие же низкие, но это значения — их не трогаем.
        if (median and any(ch.isalpha() for ch in text)
                and b.get('height', 0) < MIN_HEIGHT_FACTOR * median):
            continue
        conf = b.get('confidence')
        has_digit = any(ch.isdigit() for ch in text)
        if (min_conf is not None and isinstance(conf, (int, float))
                and 0 <= conf < min_conf and not has_digit):
            continue
        # Вне таблицы одинокий знак («+», «|») без букв и цифр — обрывок
        # рамки, если прочитан неуверенно. В таблице знаки не трогаем:
        # прочерк «-» там значит «значения нет».
        if (min_conf is not None and not any(ch.isalnum() for ch in text)
                and isinstance(conf, (int, float)) and 0 <= conf < SIGN_MIN_CONFIDENCE):
            continue
        kept.append(b)
    return kept


# --- весь текст -------------------------------------------------------------
def page_lines(blocks):
    """Строки текста страницы сверху вниз: [{'text', 'bbox'}]."""
    blocks = text_words(blocks)
    lines = []
    for line in rf.group_lines(blocks):
        text = ' '.join(str(b.get('text', '')) for b in line).strip()
        if text:
            lines.append({'text': text, 'bbox': _bbox(line)})
    return lines


# --- таблица бланка ---------------------------------------------------------
def _number(text):
    """Значение ячейки числом: «3 326» -> 3326, «(171)» -> -171; иначе None."""
    s = str(text).strip()
    negative = s.startswith('(') and s.endswith(')')
    n = rf.normalize_number(s.strip('()') if negative else s)
    if n is None or n == '—':
        return None
    try:
        value = float(n) if '.' in n else int(n)
    except ValueError:
        return None
    return -value if negative else value


def _is_dash(text):
    """Прочерк «-», «—», «——» (в том числе с прилипшей точкой или чертой рамки)."""
    t = str(text).strip(' .,:;|')
    return bool(t) and all(ch in '-–—_' for ch in t)


def _column_numbering(texts):
    """
    Ряд «1 | 2 | 3 | 4» под шапкой: номера граф, а не заголовок. OCR часто
    читает единицу как «I», а часть номеров теряет, поэтому достаточно, чтобы
    все ячейки были коротенькими и хотя бы две содержали цифру.
    """
    filled = [t.replace(' ', '') for t in texts if t]
    return (len(filled) >= 2 and all(len(t) <= 3 for t in filled)
            and sum(any(ch.isdigit() for ch in t) for t in filled) >= 2)


def _form_code_sets():
    """Коды строк каждой формы справочника (form_rules.json): {форма: {коды}}."""
    import json
    import os
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'form_rules.json')
    with open(path, encoding='utf-8') as f:
        return {k: frozenset(v['rows']) for k, v in json.load(f).items() if not k.startswith('_')}


# Коды строк бланков (Национальный стандарт, постановление Минфина № 104):
# бухгалтерский баланс, отчёт о прибылях и убытках, отчёт о движении
# денежных средств — по справочнику форм
FORM_CODE_SETS = _form_code_sets()
FORM_CODES = frozenset().union(*FORM_CODE_SETS.values())


def _hamming1(a, b):
    return len(a) == len(b) and sum(x != y for x, y in zip(a, b)) == 1


def fix_row_codes(code_cells):
    """
    Код строки, прочитанный с ошибкой в одной цифре, — по бланку (на месте).

    «700» в строке БАЛАНС прочитано как «790», а «510» как «210», и строка
    пропадала: кода 790 в бланке нет, а 210 после 490 стоять не может. Коды
    в бланке идут по возрастанию, поэтому неверный код — тот, которого нет в
    бланке или который не больше предыдущего. Ему ищем замену: код бланка,
    отличный ровно одной цифрой и стоящий между соседями. Меняем, только
    если такой код один. На странице другой формы (коды не из справочника
    форм) ничего не трогаем.

    code_cells — блоки графы кодов по строкам данных сверху вниз. Прочитанный
    OCR код остаётся у слова в ocr_text.
    """
    codes = []
    for blocks in code_cells:
        digits = [b for b in blocks if any(ch.isdigit() for ch in str(b.get('text', '')))]
        text = ''.join(ch for b in digits for ch in str(b.get('text', '')) if ch.isdigit())
        codes.append((digits[0] if len(digits) == 1 else None, text))
    # коды сверяем с бланком той формы, что на странице: код ОДДС «021» на
    # странице баланса — ошибка чтения, а не строка
    known, form_codes = max(((sum(1 for _, c in codes if c in s), s) for s in FORM_CODE_SETS.values()),
                            key=lambda x: x[0], default=(0, FORM_CODES))
    if not codes or known < 0.8 * len(codes):
        return 0
    fixed = 0
    prev = None
    for i, (block, code) in enumerate(codes):
        nxt = next((c for _, c in codes[i + 1:]
                    if c in form_codes and (prev is None or c > prev)), None)
        # код из бланка, но больше следующего («081» между 030 и 032) — тоже ошибка
        ok = code in form_codes and (prev is None or code > prev) and (nxt is None or code < nxt)
        if not ok and block is not None:
            cands = [c for c in form_codes if _hamming1(c, code)
                     and (prev is None or c > prev) and (nxt is None or c < nxt)]
            if len(cands) == 1:
                from . import changes
                changes.mark(block, 'row_code', block.get('text'), cands[0],
                             ('кода %s в бланке нет' % code if code not in form_codes else
                              'код %s не может стоять после %s' % (code, prev)
                              if prev is not None and code <= prev else
                              'код %s не может стоять перед %s' % (code, nxt))
                             + '; по бланку между соседними строками с отличием в одну цифру '
                               'подходит только %s' % cands[0])
                block.setdefault('ocr_text', block.get('text'))
                block['text'] = cands[0]
                code = cands[0]
                fixed += 1
        if code in form_codes and (prev is None or code > prev):
            prev = code
    return fixed


def page_table(blocks, grid, page, min_codes=4):
    """
    Таблица бланка со строками, графами и ячейками — или None.

    Таблицей считаем разлинованную область, где есть графа кодов строк (как
    в балансе и отчёте о прибылях). На чеке сетки нет — там None, и весь
    текст документа передаётся строками (page_lines).
    """
    if not grid:
        return None
    cells = rf.grid_cells(text_words(blocks, min_conf=None), grid)
    n_rows, n_cols = len(grid['rows']) - 1, len(grid['cols']) - 1

    def cell_blocks(r, c, numeric=False):
        return rf._cell_keep(cells.get((r, c), []), numeric)

    def cell_text(r, c, numeric=False):
        return rf._clean(rf._cell_text(cell_blocks(r, c, numeric)))

    # Графа кодов строк — где больше всего трёхзначных кодов
    code_col, best = None, 0
    for c in range(n_cols):
        codes = sum(1 for r in range(n_rows) if rf._is_row_code(cell_text(r, c)))
        if codes > best:
            code_col, best = c, codes
    if best < min_codes:
        return None
    data_rows = [r for r in range(n_rows) if rf._is_row_code(cell_text(r, code_col))]
    first, last = min(data_rows), max(data_rows)
    fix_row_codes([cells.get((r, code_col), []) for r in data_rows])

    # Графа подписей — где больше всего буквенных ячеек
    label_col, best = 0, -1
    for c in range(n_cols):
        letters = sum(1 for r in range(first, last + 1)
                      if any(ch.isalpha() for ch in cell_text(r, c)))
        if letters > best:
            label_col, best = c, letters

    # Шапка таблицы — ряды ПРЯМО над телом таблицы, в которых есть текст в
    # графе кодов («Активы | Код строки | На 31 декабря 2024 г.»). Именно в
    # графе кодов: реквизиты над таблицей («Дата утверждения», «…, д.7,
    # пом.219») тоже бывают правее графы подписей, но в графу кодов не
    # заходят — иначе они приклеивались к заголовку графы значений.
    # Идём от первой строки с кодом вверх и останавливаемся на первом ряду,
    # который шапкой не является. Выше может лежать что угодно из той же
    # разлиновки — например, таблица реквизитов «Организация | ОАО "Витмил"»,
    # и раньше она вся считалась шапкой графы подписей.
    # Ряд «1 2 3 4» — номера граф; ряд только с подписью между шапкой и
    # первым кодом — заголовок раздела («I. ДОЛГОСРОЧНЫЕ АКТИВЫ»).
    # Пустой ряд над уже найденной шапкой — зазор между таблицей и
    # разлиновкой реквизитов: шапка на нём кончается. В отчёте о прибылях
    # SMART Партнёр адрес «…, д.7, пом.219» доходит до графы кодов, и без
    # этой остановки он становился частью заголовка графы значений.
    header_rows, numbering_row, section_rows = [], None, set()
    for r in range(first - 1, -1, -1):
        texts = [cell_text(r, c) for c in range(n_cols)]
        if not any(texts):
            if header_rows:
                break
            continue
        only_label = all(not t for c, t in enumerate(texts) if c != label_col)
        if numbering_row is None and not header_rows and _column_numbering(texts):
            numbering_row = r
        elif texts[code_col]:
            header_rows.append(r)
        elif only_label and not header_rows:
            section_rows.add(r)
        else:
            break
    header_rows.sort()

    columns = []
    for c in range(n_cols):
        header_blocks = [b for r in header_rows for b in cell_blocks(r, c)]
        header = ' '.join(cell_text(r, c) for r in header_rows if cell_text(r, c)).strip()
        period = None
        if c not in (code_col, label_col):
            for r in reversed(header_rows):            # ближний к таблице ряд шапки
                t = cell_text(r, c)
                if rf._FORM_DATE_RE.search(t):
                    continue
                year = rf._YEAR_RE.search(t)
                if year:
                    period = year.group(0)
                    break
        columns.append({
            'index': c,
            'role': 'label' if c == label_col else 'code' if c == code_col else 'value',
            'header': header or None,
            'number': cell_text(numbering_row, c) or None if numbering_row is not None else None,
            'period': period,
            'bbox': {'x': int(grid['cols'][c]), 'y': int(grid['rows'][0]),
                     'w': int(grid['cols'][c + 1] - grid['cols'][c]),
                     'h': int(grid['rows'][-1] - grid['rows'][0])},
            'header_bbox': _bbox(header_blocks),
        })

    rows = []
    for r in range(n_rows):
        texts = [cell_text(r, c) for c in range(n_cols)]
        if not any(texts):
            continue
        code = cell_text(r, code_col, numeric=True)
        label = cell_text(r, label_col)
        if r in header_rows:
            kind = 'header'
        elif r == numbering_row:
            kind = 'numbering'
        elif rf._is_row_code(code):
            code_n = int(rf.normalize_number(code))
            upper = label.upper()
            kind = ('total' if code_n % 100 in (90, 0) or upper.startswith('ИТОГО')
                    or upper.startswith('БАЛАНС') else 'item')
        elif r in section_rows or first < r < last:
            kind = 'section'
        else:
            kind = 'other'                     # под таблицей: подписи, печать

        row_cells = []
        for c in range(n_cols):
            # В шапке графы значений — текст («На 30 июня 2026 г.»), а не число.
            # В рядах «other» (реквизиты над таблицей, подписи под ней) тоже
            # текст: «Некрасов Ю.А.» и «Дата утверждения» стоят под графами
            # значений, и как «число без цифр» они выбрасывались
            numeric = (columns[c]['role'] in ('value', 'code') and r not in header_rows
                       and kind != 'other')
            blocks_c = cell_blocks(r, c, numeric)
            if numeric and r not in header_rows and r != numbering_row and not any(
                    ch.isdigit() for b in blocks_c for ch in str(b.get('text', ''))):
                # В графе чисел без цифр: либо прочерк, либо обрывок стёртой
                # линейки («a», «ee»). Прочерк оставляем, обрывки — нет.
                blocks_c = [b for b in cells.get((r, c), []) if _is_dash(b.get('text', ''))]
            text = rf._clean(rf._cell_text(blocks_c))
            if not text:
                continue
            row_cells.append({
                'column': c,
                'text': text,
                'value': _number(text) if columns[c]['role'] == 'value' else None,
                'empty': _is_dash(text),
                'bbox': _bbox(blocks_c),
                'boxes': [_box(b) for b in blocks_c],
            })
        rows.append({
            'index': r,
            'kind': kind,
            'label': label or None,
            'code': code if rf._is_row_code(code) else None,
            'bbox': {'x': int(grid['cols'][0]), 'y': int(grid['rows'][r]),
                     'w': int(grid['cols'][-1] - grid['cols'][0]),
                     'h': int(grid['rows'][r + 1] - grid['rows'][r])},
            'cells': row_cells,
        })

    return {
        'page': page,
        'bbox': {'x': int(grid['cols'][0]), 'y': int(grid['rows'][0]),
                 'w': int(grid['cols'][-1] - grid['cols'][0]),
                 'h': int(grid['rows'][-1] - grid['rows'][0])},
        'label_column': label_col,
        'code_column': code_col,
        'columns': columns,
        'rows': rows,
    }


def locate_cell(table, box):
    """
    Ячейка таблицы, в которой лежит прямоугольник поля: (ряд, графа) или None.
    По ней поле связывается со своей строкой (название, код) и графой (заголовок).
    """
    cx = box['x'] + box['w'] / 2
    cy = box['y'] + box['h'] / 2
    col = next((c['index'] for c in table['columns']
                if c['bbox']['x'] <= cx < c['bbox']['x'] + c['bbox']['w']), None)
    row = next((r['index'] for r in table['rows']
                if r['bbox']['y'] <= cy < r['bbox']['y'] + r['bbox']['h']), None)
    if col is None or row is None:
        return None
    return row, col


# --- весь текст блоками -----------------------------------------------------
def _frame_scrap(block):
    """
    Обрывок рамки вне таблицы: «|», «_», «—_» — линейка реквизитов или
    подписи, прочитанная как знак. Уверенность у них бывает и 90, поэтому
    отсев по уверенности их не берёт, а во фразе они склеивают подпись со
    значением: «| Учетный номер плательщика».
    """
    t = str(block.get('text', '')).strip()
    if not t or any(ch.isalnum() for ch in t):
        return False
    return all(ch in '|_' for ch in t) or (all(ch in '|_-–—' for ch in t)
                                           and block.get('height', 0) <= 4)


def _center_in(block, box):
    cx = block.get('left', 0) + block.get('width', 0) / 2
    cy = block.get('top', 0) + block.get('height', 0) / 2
    return box['x'] <= cx <= box['x'] + box['w'] and box['y'] <= cy <= box['y'] + box['h']


def _as_block(box):
    return {'left': box['x'], 'top': box['y'], 'width': box['w'], 'height': box['h'],
            'text': box.get('text', ''), 'confidence': box.get('confidence')}


PHRASE_GAP_FACTOR = 2.0      # во сколько высот строки просвет разделяет фразы


def page_segments(blocks, table, fields):
    """
    Весь текст страницы блоками — то, что интерфейс рисует на листе.

    Каждое слово страницы попадает ровно в один блок:
      field — найденное значение поля (со ссылкой на поле и на ячейку таблицы);
      cell  — ячейка таблицы бланка: название показателя, код, заголовок графы,
              раздел (со ссылкой на строку и графу);
      text  — остальной текст: фраза из рядом стоящих слов одной строки
              (шапка документа, подписи, текст чека).

    fields — [(ключ_поля, поле_результата)], поля этой страницы.
    """
    return [{k: v for k, v in s.items() if k != '_words'}
            for s in _segments(blocks, table, fields)]


def _segments(blocks, table, fields):
    """page_segments со словами каждого блока (служебный ключ _words)."""
    segments = []

    def add(kind, text, bbox, words, **extra):
        if not text or not bbox:
            return
        segment = {'id': len(segments), 'kind': kind, 'text': text, 'bbox': bbox}
        segment.update(extra)
        segment['_words'] = [_word(b) for b in words]
        segments.append(segment)

    # 1. Значения полей — блок на каждое место значения (строка, а в строке —
    #    отдельный кусок, если значение встречается в ней дважды)
    claimed = []
    for key, field in fields:
        if not field.get('boxes'):
            continue
        claimed.extend(field['boxes'])
        for piece in value_pieces([_as_block(b) for b in field['boxes']]):
            add('field', ' '.join(str(b['text']) for b in piece).strip(), _bbox(piece), piece,
                field=key, table_cell=field.get('table_cell'))

    def is_claimed(block):
        return any(_center_in(block, box) for box in claimed)

    # 2. Ячейки таблицы, которые не стали полями. Ряды «other» — не таблица:
    #    это реквизиты над ней и подписи под ней, которые попали в разлиновку
    #    (линии подписей сервис принимает за продолжение сетки). Клеткой такой
    #    ряд склеивал строки: «(подпись) Главный бухгалтер» одним блоком. Их
    #    текст идёт фразами, как всё вне таблицы (шаг 3)
    if table:
        for row in table['rows']:
            if row.get('kind') == 'other':
                continue
            for cell in row['cells']:
                rest = [_as_block(b) for b in cell['boxes'] if not is_claimed(_as_block(b))]
                if not rest:
                    continue
                text = rf._clean(rf._cell_text(rest))
                add('cell', text, _bbox(rest), rest,
                    table_cell={'row': row['index'], 'column': cell['column']})

    # 3. Весь остальной текст — фразами (вне таблицы: внутри неё всё уже
    #    разложено по ячейкам, а оставшееся там — обрывки стёртых линеек)
    in_table = [row['bbox'] for row in table['rows'] if row.get('kind') != 'other'] if table else []
    rest = [b for b in text_words(blocks)            # вне таблицы: отсев печати и подписей
            if not is_claimed(b) and not _frame_scrap(b)
            and not any(_center_in(b, box) for box in in_table)]
    for line in rf.group_lines(rest):
        # Фразу режем только по по-настоящему большому просвету: в шапке
        # документа слова стоят вразрядку («Открытое  акционерное  общество»),
        # и обычный порог резал название на три блока. Подпись от значения
        # на чеке отделяет просвет в несколько строк — он режется и так.
        for phrase in rf.split_cells(line, gap_factor=PHRASE_GAP_FACTOR):
            add('text', ' '.join(str(b.get('text', '')) for b in phrase).strip(), _bbox(phrase),
                phrase, confidence=min((b.get('confidence') for b in phrase
                                if isinstance(b.get('confidence'), (int, float))), default=None))
    return segments


# --- строки текста, разбитые на блоки ----------------------------------------
def _contains(outer, inner, tol=3):
    return (inner['x'] >= outer['x'] - tol and inner['y'] >= outer['y'] - tol
            and inner['x'] + inner['w'] <= outer['x'] + outer['w'] + tol
            and inner['y'] + inner['h'] <= outer['y'] + outer['h'] + tol)


def _center_inside(inner, outer):
    cx, cy = inner['x'] + inner['w'] / 2, inner['y'] + inner['h'] / 2
    return (outer['x'] <= cx <= outer['x'] + outer['w']
            and outer['y'] <= cy <= outer['y'] + outer['h'])


def _cell_role(table, cell):
    """Роль ячейки таблицы в строке показателя: подпись, код или значение."""
    row = next((r for r in table['rows'] if r['index'] == cell['row']), None)
    column = next((c for c in table['columns'] if c['index'] == cell['column']), None)
    if not row or not column or row['kind'] not in ('item', 'total'):
        return 'text'
    return column['role']                      # label | code | value


def page_text(blocks, table, fields):
    """
    Весь текст страницы: строки, а в каждой строке — блоки со своими рамками.

    Роли блоков:
      label — подпись («Номер карт-чека», название показателя в таблице);
      value — значение (fields — ключи полей, чьё это значение; у одного числа
              их бывает несколько: номер чека и «Номер карт-чека»);
      code  — код строки таблицы («110»);
      text  — остальной текст («Детали платежа», шапка, заголовки граф).

    Возвращает (lines, segments): строки для pages[].lines и блоки для
    pages[].segments — из одних и тех же блоков, так что они не расходятся.
    """
    segments = _segments(blocks, table, fields)

    # Одно и то же место бывает значением нескольких полей: 547788888 — и
    # номер чека, и «Номер карт-чека»; «258.0» — часть «l шт. x 258.0 BYN».
    # В строке это один блок: берём самый широкий, остальные поля — в него.
    items = []
    for seg in sorted((s for s in segments if s['kind'] == 'field'),
                      key=lambda s: -(s['bbox']['w'] * s['bbox']['h'])):
        host = next((it for it in items if _contains(it['bbox'], seg['bbox'])), None)
        if host:
            if seg['field'] not in host['fields']:
                host['fields'].append(seg['field'])
            continue
        # Ячейка — по месту этого куска: одно и то же число бывает в двух
        # строках таблицы (588 в строках 130 и 131)
        place = locate_cell(table, seg['bbox']) if (table and seg.get('table_cell')) else None
        items.append({'role': 'value', 'text': seg['text'], 'bbox': seg['bbox'],
                      'fields': [seg['field']], 'words': seg['_words'],
                      'table_cell': {'row': place[0], 'column': place[1]} if place else None})
    for seg in segments:
        if seg['kind'] == 'field':
            continue
        cell = seg.get('table_cell')
        role = _cell_role(table, cell) if (seg['kind'] == 'cell' and table and cell) else 'text'
        item = {'role': role, 'text': seg['text'], 'bbox': seg['bbox'], 'words': seg['_words'],
                'table_cell': cell}
        if role == 'value':
            item['fields'] = []                # значение таблицы, не ставшее полем (прочерк)
        items.append(item)

    pseudo = [dict(it, left=it['bbox']['x'], top=it['bbox']['y'],
                   width=it['bbox']['w'], height=it['bbox']['h']) for it in items]
    # В таблице строка текста — это строка таблицы: число в ячейке бывает
    # сдвинуто по высоте относительно подписи, но относится к своей строке.
    # Вне таблицы — строки по положению на странице.
    by_row, free = {}, []
    for it in pseudo:
        cell = it.get('table_cell')
        if table and cell:
            by_row.setdefault(cell['row'], []).append(it)
        else:
            free.append(it)
    groups = list(by_row.values()) + _rows(free)
    for group in groups:
        group.sort(key=lambda it: it['left'])
    groups.sort(key=lambda g: (min(it['top'] for it in g), min(it['left'] for it in g)))

    lines = []
    for row in groups:
        # Текст прямо перед значением в той же строке — его подпись
        for left, right in zip(row, row[1:]):
            if left['role'] == 'text' and right['role'] == 'value':
                left['role'] = 'label'
        out = []
        for it in row:
            block = {'role': it['role'], 'text': it['text'], 'bbox': it['bbox']}
            if it['role'] == 'value':
                block['fields'] = it['fields']
            if it.get('table_cell'):
                block['table_cell'] = it['table_cell']
            block['words'] = it['words']
            out.append(block)
        lines.append({
            'text': ' '.join(b['text'] for b in out),
            'bbox': _bbox([{'left': b['bbox']['x'], 'top': b['bbox']['y'],
                            'width': b['bbox']['w'], 'height': b['bbox']['h']} for b in out]),
            'blocks': out,
        })
    public = [{k: v for k, v in s.items() if k != '_words'} for s in segments]
    return lines, public


# --- места значения поля ---------------------------------------------------
def _norm(text):
    return ''.join(ch for ch in str(text).lower() if ch.isalnum())


def field_places(boxes, value):
    """
    Каждое место, где на странице стоит значение поля, — отдельно, со своей
    рамкой. Сумма 258.00 на чеке стоит в четырёх местах — четыре места, а не
    одна рамка на полстраницы.

    Значение, перенесённое на следующую строку («Общество с ограниченной /
    ответственностью …»), — несколько мест с одним номером вхождения
    (occurrence): рамка у каждой части своя, склейки через строку нет.
    """
    pieces = value_pieces([_as_block(b) for b in boxes])
    whole = _norm(value)
    places, occurrence, acc, prev = [], 0, '', None
    for piece in pieces:
        text = ' '.join(str(b.get('text', '')) for b in piece).strip()
        norm = _norm(text)
        bbox = _bbox(piece)
        continues = (prev is not None and acc and whole and acc != whole
                     and whole.startswith(acc + norm)
                     and bbox['y'] - (prev['y'] + prev['h']) < 1.5 * max(prev['h'], 1))
        if continues:
            acc += norm
        else:
            occurrence += 1
            acc = norm
        places.append({
            'page': boxes[0].get('page') if boxes else None,
            'occurrence': occurrence,
            'text': text,
            'bbox': bbox,
            'words': [_word(b) for b in piece],
            'label': None,
        })
        prev = bbox
    return places


def place_label(place, lines, table=None, table_cell=None):
    """
    Подпись к месту значения: {'text', 'bbox'} или None.

    В таблице — название показателя в строке значения. Вне таблицы — блок-
    подпись прямо перед значением в той же строке («Номер карт-чека»).
    """
    if table and table_cell:
        row = next((r for r in table['rows'] if r['index'] == table_cell['row']), None)
        cell = row and next((c for c in row['cells']
                             if c['column'] == table['label_column']), None)
        if cell and cell.get('bbox'):
            return {'text': cell['text'], 'bbox': cell['bbox']}
        return None
    for line in lines:
        for left, block in zip(line['blocks'], line['blocks'][1:]):
            if block['role'] == 'value' and _center_inside(place['bbox'], block['bbox']):
                if left['role'] == 'label':
                    return {'text': left['text'], 'bbox': left['bbox']}
                return None
    return None
