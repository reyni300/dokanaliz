"""
«Сырой» JSON: что распознал Tesseract, до нашей обработки.

Здесь нет ни полей, ни таблицы, ни связей подписей со значениями, ни отсева
мусора — только ответ Tesseract того прохода, по которому собиралась
страница, разложенный деревом так, как Tesseract сам поделил страницу:

    страница -> блок -> строка -> слово

У каждого уровня свои координаты — это прямоугольники Tesseract, а не наши.
Файл сохраняется сразу после распознавания, до модели, поэтому его можно
скачать, пока разбор ещё идёт.
"""

import json
import os

from .block_ids import raw_page_ids

RAW_FILE = 'ocr_raw.json'

# Уровни в ответе pytesseract.image_to_data
_BLOCK, _LINE, _WORD = 2, 4, 5


def _bbox(data, i):
    return {'x': int(data['left'][i]), 'y': int(data['top'][i]),
            'w': int(data['width'][i]), 'h': int(data['height'][i])}


def _conf(value):
    """Уверенность как её дал Tesseract; -1 (нет оценки) -> None."""
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    if value < 0:
        return None
    return int(value) if value.is_integer() else round(value, 2)


def page_tree(data):
    """
    Ответ image_to_data -> [{block, bbox, lines: [{paragraph, line, bbox, words}]}].

    Пустые «слова» (пробелы, у которых Tesseract ставит уверенность -1) не
    выводим: текста в них нет. Всё остальное — как есть, включая обрывки
    линеек и слова с нулевой уверенностью.
    """
    if not data:
        return []
    blocks, lines = {}, {}
    n = len(data.get('text', []))
    for i in range(n):
        level = int(data['level'][i])
        b, p, ln = int(data['block_num'][i]), int(data['par_num'][i]), int(data['line_num'][i])
        if level == _BLOCK:
            blocks[b] = {'block': b, 'bbox': _bbox(data, i), 'lines': []}
        elif level == _LINE:
            lines[(b, p, ln)] = {'paragraph': p, 'line': ln, 'bbox': _bbox(data, i), 'words': []}
        elif level == _WORD:
            text = str(data['text'][i])
            if not text.strip():
                continue
            word = {'text': text, **_bbox(data, i), 'confidence': _conf(data['conf'][i])}
            line = lines.get((b, p, ln))
            if line is None:           # на всякий случай: слово без своей строки
                line = lines[(b, p, ln)] = {'paragraph': p, 'line': ln,
                                            'bbox': _bbox(data, i), 'words': []}
            line['words'].append(word)

    for (b, _p, _ln), line in sorted(lines.items()):
        if not line['words']:
            continue
        block = blocks.get(b)
        if block is None:
            block = blocks[b] = {'block': b, 'bbox': line['bbox'], 'lines': []}
        block['lines'].append(line)
    return [blocks[b] for b in sorted(blocks) if blocks[b]['lines']]


def build_raw(parse_id, filename, ocr_data, page_image_url):
    pages = []
    for page in ocr_data.get('pages', []):
        raw = page.get('ocr_raw') or {}
        pages.append({
            'number': page['page'],
            'width': int(page.get('img_width') or 0),
            'height': int(page.get('img_height') or 0),
            'image_url': page_image_url.format(id=parse_id, n=page['page']),
            'mode': ({'psm': raw.get('psm'), 'remove_table_lines': raw.get('remove_lines')}
                     if raw else None),
            # У каждого блока, строки и слова — свой ID (p1-r3-l2-w5)
            'blocks': raw_page_ids(page_tree(raw.get('data')), page['page']),
        })
    return {
        'kind': 'ocr_raw',
        'id': parse_id,
        'source': {'filename': filename},
        'ocr': ocr_data.get('ocr_engine'),
        'note': ('Ответ Tesseract как есть, до обработки: без полей, таблицы, '
                 'связей и отсева мусора. Деление на блоки и строки — самого Tesseract.'),
        'coordinate_system': {
            'unit': 'px',
            'origin': 'top-left',
            'relative_to': 'pages[].image_url — картинка страницы, по которой шло распознавание',
        },
        'pages': pages,
    }


def save(work_dir, data):
    """Атомарно: оборванная запись не оставит полфайла."""
    path = os.path.join(work_dir, RAW_FILE)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)
    return path
