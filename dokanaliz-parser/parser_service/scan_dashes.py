"""
Прочерки «-» в таблице — по самому скану.

Tesseract прочерк почти не видит: чёрточка 12×4 пикселя для него не буква.
В balans-1kv-2026 из 42 прочерков он прочитал 5 — остальные ячейки
оставались пустыми, на листе их нечем было подсветить, а «Обработано»
честно считало их пропущенными.

Здесь пустая ячейка значения в строке данных (строка с кодом) проверяется
по картинке страницы: если в ней есть чернила и они выглядят как прочерк —
низкие, широкие и короче половины ячейки, — в ячейку пишется «-» с рамкой
этих чернил. Признак прочерка — тот же, по которому «Обработано» считает
прочерки на скане (coverage.looks_like_dash), так что разбор и подсчёт не
могут разойтись. Цветное (печать, подпись) и линейки таблицы в чернила не
входят.

Так же правится ячейка, где OCR прочерк увидел, но прочитал его цифрой
(«4» с уверенностью 12 в строке 430): если все чернила ячейки — одна
чёрточка высотой в несколько пикселей, цифры там быть не может (цифра на
300 dpi — около 30 пикселей в высоту). Прочитанное OCR остаётся в ocr_text.

Прочерк, прочитанный самим OCR, тоже сверяется со сканом: если в клетке нет
ни пятна чернил, это была линейка под клеткой, прочитанная как «—», и прочерк
убирается; если чёрточка есть — рамка ставится по ней.

У дописанной ячейки source: "scan" — значение взято со скана, а не из OCR.
"""

from . import changes, coverage

DATA_KINDS = ('item', 'total')


def _is_dash(text):
    """Прочерк, в том числе с мусором: «— -», «-| —»."""
    t = str(text or '').replace(' ', '').replace('|', '').strip('.,:;')
    return bool(t) and all(ch in '-–—_' for ch in t)


def fill(table, grid, rgb):
    """
    Дописать в table прочерки, найденные на скане (на месте).
    rgb — картинка страницы (та, по которой шло распознавание). Отдаёт,
    сколько прочерков дописано, исправлено или убрано.
    """
    rows, cols = (grid or {}).get('rows') or [], (grid or {}).get('cols') or []
    if not table or len(rows) < 2 or len(cols) < 2:
        return 0
    value_cols = [c['index'] for c in table.get('columns') or [] if c.get('role') == 'value']
    if not value_cols:
        return 0
    scale = rgb.shape[0] / 3508.0
    mask = coverage.ink_mask(rgb, scale)
    added = 0
    for row in table.get('rows') or []:
        r = row.get('index')
        if row.get('kind') not in DATA_KINDS or r is None or r + 1 >= len(rows):
            continue
        have = {cell['column']: cell for cell in row.get('cells') or []}
        for c in value_cols:
            cell = have.get(c)
            if c + 1 >= len(cols):
                continue
            n, box = coverage.cell_ink(mask, cols, rows, r, c, scale)
            is_dash = coverage.looks_like_dash(n, box, cols[c + 1] - cols[c], scale)
            if cell and (cell.get('empty') or _is_dash(cell.get('text'))):
                # Прочерк прочитан OCR — сверяем со сканом. Бывает, что это
                # линейка под клеткой (рамка высотой в пиксель на самой линии,
                # строка 550 Новополоцкбыта): в клетке чернил нет вовсе —
                # прочерка нет. Настоящему ставим рамку по его чернилам: у OCR
                # она бывает на линейке или во всю клетку
                if not box:
                    row['cells'].remove(cell)
                    b = cell.get('bbox') or {}
                    table.setdefault('removed', []).append({
                        'rule': 'dash_removed', 'before': cell.get('text'), 'after': '',
                        'why': 'в клетке нет чернил — «%s» было линейкой под клеткой'
                               % cell.get('text'),
                        '_row': r, '_column': c,
                        'x': b.get('x', 0), 'y': b.get('y', 0), 'w': b.get('w', 0), 'h': b.get('h', 0)})
                    added += 1
                elif is_dash:
                    if (cell.get('text') or '-').strip() not in ('-', '–', '—'):
                        # «— -», «-| —»: прочерк с мусором — просто прочерк
                        changes.mark(cell, 'dash_clean', cell.get('text'), '-',
                                     'в клетке одна чёрточка; лишние знаки — остатки линеек')
                        cell['ocr_text'] = cell.get('text')
                        cell['text'] = '-'
                    cell['bbox'] = dict(box)
                    cell['boxes'] = [dict(box, text=cell.get('text') or '-',
                                          confidence=(cell.get('boxes') or [{}])[0].get('confidence'))]
                continue
            if not is_dash:
                continue
            dash = {'column': c, 'text': '-', 'value': None, 'empty': True,
                    'bbox': dict(box), 'source': 'scan',
                    'boxes': [dict(box, text='-', confidence=None)]}
            if cell:                            # OCR принял прочерк за цифру
                dash['ocr_text'] = cell.get('text')
                changes.mark(dash, 'dash_digit', cell.get('text'), '-',
                             'в клетке только чёрточка в несколько пикселей — цифры там быть не может')
                cell.clear()
                cell.update(dash)
            else:
                changes.mark(dash, 'dash_added', '', '-',
                             'OCR чёрточку не увидел — прочерк найден по чернилам скана')
                row['cells'].append(dash)
            added += 1
        row['cells'].sort(key=lambda cell: cell['column'])
    return added
