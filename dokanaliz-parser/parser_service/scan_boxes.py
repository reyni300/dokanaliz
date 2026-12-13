"""
Рамки слов, слипшиеся с линейкой таблицы, — подрезаем по чернилам скана.

Tesseract иногда отдаёт слово с рамкой, захватившей линейку: «Нематериальные»
высотой 6 пикселей (только линия под словом), «капитала» и «49» — по 67–77
(слово вместе с линейкой над ним). Дальше такая рамка выглядит мусором:
слишком низкая — «обрывок линии», слишком высокая — «печать», и слово,
прочитанное с уверенностью 95, выбрасывалось (structure.text_words). В
balans-1kv-2026 так пропадали «Нематериальные» (строка 120), «капитала»
(строка 420) и число 49.

Здесь у каждого уверенно прочитанного слова с ненормальной высотой рамка
пересчитывается по чернилам картинки страницы: по ширине — как у слова, по
высоте — в пределах его ряда таблицы (вне таблицы — полторы строки вокруг).
Линейки и цветное (печать, подпись) в чернила не входят (coverage.ink_mask).
Если по чернилам вышла нормальная высота, рамка слова заменяется; прежняя
остаётся в ocr_box.
"""

from . import changes, coverage

MIN_CONFIDENCE = 60       # неуверенное слово рамкой не спасаем: это и правда может быть мусор
LOW, HIGH = 0.5, 1.6      # высота рамки в долях медианной — нормальная


def _median_height(blocks):
    hs = sorted(b.get('height', 0) for b in blocks
                if any(ch.isalnum() for ch in str(b.get('text', ''))))
    return hs[len(hs) // 2] if hs else 0


def _center_in(block, box):
    cx = block.get('left', 0) + block.get('width', 0) / 2
    cy = block.get('top', 0) + block.get('height', 0) / 2
    return box['x'] <= cx <= box['x'] + box['w'] and box['y'] <= cy <= box['y'] + box['h']


def _band(v, bounds):
    for i in range(len(bounds) - 1):
        if bounds[i] <= v < bounds[i + 1]:
            return i
    return None


def tighten(blocks, grid, rgb):
    """Подрезать рамки слов страницы (на месте). Отдаёт, сколько рамок исправлено."""
    median = _median_height(blocks)
    if not median:
        return 0
    rows = (grid or {}).get('rows') or []
    scale = rgb.shape[0] / 3508.0
    mask = None
    fixed = 0
    for b in blocks:
        text = str(b.get('text', ''))
        conf = b.get('confidence')
        h = b.get('height', 0)
        alnum = [ch for ch in text if ch.isalnum()]
        # Слово, а не обрывок: число из двух цифр или от четырёх букв
        word = (sum(ch.isdigit() for ch in alnum) >= 2 or sum(ch.isalpha() for ch in alnum) >= 4
                or (len(alnum) == len(text.strip()) and len(alnum) >= 1 and text.strip().isdigit()))
        # Число (цифры, пробелы, скобки) подрезаем при любой уверенности: его
        # отдаёт перечитывание клетки, где уверенность Tesseract мало что
        # значит («11498» в итоге раздела III — уверенность 7, рамка во всю
        # клетку), а цифры там уже проверены списком разрешённых знаков
        number = bool(text.strip()) and all(ch.isdigit() or ch in ' ()' for ch in text.strip())
        if (not word or not isinstance(conf, (int, float))
                or (conf < MIN_CONFIDENCE and not number)
                or LOW * median <= h <= HIGH * median):
            continue
        if mask is None:
            mask = coverage.ink_mask(rgb, scale)
        x0, x1 = b.get('left', 0), b.get('left', 0) + b.get('width', 0)
        cy = b.get('top', 0) + h / 2
        r = _band(cy, rows) if rows else None
        if r is not None:
            y0, y1 = rows[r] + 2, rows[r + 1] - 2
        else:
            y0, y1 = int(cy - 1.5 * median), int(cy + 1.5 * median)
        _n, box = coverage._ink_box(mask, int(x0), int(y0), int(x1), int(y1), scale)
        if not box or not LOW * median <= box['h'] <= HIGH * median:
            continue
        # На найденном месте уже стоит другое слово — значит, это рамка
        # обрывка линии, «прочитанного» как буквы, а чернила — чужие
        if any(o is not b and _center_in(o, box) for o in blocks):
            continue
        b['ocr_box'] = {'x': b.get('left', 0), 'y': b.get('top', 0),
                        'w': b.get('width', 0), 'h': h}
        b.update(left=box['x'], top=box['y'], width=box['w'], height=box['h'])
        changes.mark(b, 'box', text, text,
                     'рамка слова слиплась с линейкой (высота %d пикс. при обычной %d) — '
                     'подрезана по чернилам скана, иначе слово отсеялось бы как мусор'
                     % (h, median))
        fixed += 1
    return fixed
