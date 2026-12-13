"""
Мусорные знаки, прилипшие к числу с краёв: «1,», «673]», «(4 787):», «290_»,
«_(594)». Это остатки линеек и пятна, прочитанные вместе с цифрами. Сверка
с эталоном честно считает «1,» ошибкой, а в просмотре число выглядит
грязным, поэтому знаки счищаются ещё в словах OCR — до таблицы и блоков.

Трогаем только слово без букв, где есть цифра. Скобки («(124)» — расход) и
точка внутри («12.12.2016») остаются: счищаются лишь знаки по краям.
"""

ЗНАКИ = ' |_:;,]‘’`['


def clean(text):
    t = str(text or '')
    if not any(ch.isdigit() for ch in t) or any(ch.isalpha() for ch in t):
        return t
    out = t.strip(ЗНАКИ)
    # «(4 787):» -> «(4 787)», но и «(90]» не трогаем дальше: скобка — часть числа
    return out or t


def _band(v, bounds):
    for i in range(len(bounds) - 1):
        if bounds[i] <= v < bounds[i + 1]:
            return i
    return None


def _cell(b, grid):
    cx = b.get('left', 0) + b.get('width', 0) / 2
    cy = b.get('top', 0) + b.get('height', 0) / 2
    r, c = _band(cy, grid['rows']), _band(cx, grid['cols'])
    return None if r is None or c is None else (r, c)


def clean_blocks(blocks, grid=None):
    """
    Счистить мусор с чисел в словах страницы (на месте). Отдаёт, сколько слов
    исправлено.

    Только у числа, которое стоит в клетке таблицы одно: в тексте запятая
    после числа — это текст («211440, ул.Кирова» в адресе), а не мусор.
    Без сетки таблицы (чек) ничего не трогаем.
    """
    rows, cols = (grid or {}).get('rows') or [], (grid or {}).get('cols') or []
    if len(rows) < 2 or len(cols) < 2:
        return 0
    grid = {'rows': rows, 'cols': cols}
    by_cell = {}
    for b in blocks:
        if any(ch.isalnum() for ch in str(b.get('text', ''))):
            by_cell.setdefault(_cell(b, grid), []).append(b)
    fixed = 0
    for b in blocks:
        old = str(b.get('text', ''))
        cell = _cell(b, grid)
        if cell is None or any(o is not b and o.get('left', 0) > b.get('left', 0)
                               for o in by_cell.get(cell, [])):
            continue                            # вне таблицы или дальше в клетке текст
        new = clean(old)
        if new != old:
            from . import changes
            changes.mark(b, 'number_junk', old, new,
                         'знак с края числа — остаток линейки или пятно, а не часть числа')
            b.setdefault('ocr_text', old)
            b['text'] = new
            fixed += 1
    return fixed
