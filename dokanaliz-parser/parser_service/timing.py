"""
Время обработки по шагам и по слоям — в формате выдачи PaddleOCR (Кости),
чтобы файлы можно было сравнивать.

result.timing (к тому, что уже есть: created_at, started_at, finished_at,
duration_sec) добавляется:

    recognition_sec   распознавание: предобработка + OCR всех страниц
    pages             [{page, seconds}] — распознавание по страницам
    layers            [{name, title, seconds, total_seconds}] — по слоям, в
                      порядке выполнения: seconds — сам шаг, total_seconds —
                      сколько прошло от начала разбора к его концу
    postprocess_sec   всё после распознавания
    total_sec         всего
    steps             наши шаги подробнее (модель, правила, сборка …)

У каждого слоя в result.layers то же самое — в поле timing.

Наши слои и шаги:
    Слова OCR    распознавание Tesseract (без поиска таблицы)
    Строки OCR   тот же шаг, что «Слова OCR» (Tesseract отдаёт слова и строки
                 вместе): seconds 0, same_as: ocr_words
    Таблица      поиск линий таблицы (внутри распознавания)
    Поля         нормализация, модель, классификация и правила, поиск мест
    Блоки        сборка блоков и результата

Замеры пишутся ещё и в файл timing.json рядом с разбором: API подмешивает их
в результат при выдаче (apply), даже если result.timing потом перезаписали.
"""

import json
import os

TIMING_FILE = 'timing.json'


def _r(x, nd=4):
    return round(float(x or 0), nd)


def build(steps, pages):
    """
    steps — секунды наших шагов: preprocess, ocr, table, normalize, llm,
    classify, locate, build. pages — [{page, seconds}] распознавания.
    """
    s = {k: float(steps.get(k) or 0) for k in
         ('preprocess', 'ocr', 'table', 'normalize', 'llm', 'classify', 'locate', 'build')}
    recognition = s['preprocess'] + s['ocr']
    words = max(0.0, recognition - s['table'])
    fields = s['normalize'] + s['llm'] + s['classify'] + s['locate']
    order = [
        ('ocr_words', 'Слова OCR', words,
         {'recognition_sec': _r(recognition, 1), 'processing_sec': _r(0)}),
        ('ocr_lines', 'Строки OCR', 0.0, {'same_as': 'ocr_words'}),
        ('table', 'Таблица', s['table'], {}),
        ('fields', 'Поля', fields, {'llm_sec': _r(s['llm']), 'rules_sec': _r(s['classify'] + s['locate'])}),
        ('blocks', 'Блоки', s['build'], {}),
    ]
    layers, total = [], 0.0
    for name, title, sec, extra in order:
        total += sec
        item = {'name': name, 'title': title, 'seconds': _r(sec), 'total_seconds': _r(total, 3)}
        item.update(extra)
        layers.append(item)
    return {
        'recognition_sec': _r(recognition, 1),
        'pages': [{'page': p['page'], 'seconds': _r(p['seconds'], 1)} for p in pages],
        'layers': layers,
        'postprocess_sec': _r(total - recognition),
        'total_sec': _r(total, 3),
        'steps': {k: _r(v) for k, v in s.items()},
    }


def attach(result, timing):
    """Время — в result.timing и в timing каждого слоя (на месте)."""
    if not timing:
        return result
    current = result.get('timing') if isinstance(result.get('timing'), dict) else {}
    result['timing'] = dict(current, **timing)
    by_name = {l['name']: l for l in timing.get('layers') or []}
    for layer in result.get('layers') or []:
        if isinstance(layer, dict) and layer.get('id') in by_name and 'timing' not in layer:
            layer['timing'] = by_name[layer['id']]
    return result


def save(work_dir, timing):
    path = os.path.join(work_dir, TIMING_FILE)
    with open(path + '.tmp', 'w', encoding='utf-8') as f:
        json.dump(timing, f, ensure_ascii=False, indent=1)
    os.replace(path + '.tmp', path)


def apply(result, work_dir):
    """Подмешать замеры из timing.json, если их нет в результате."""
    if not result or (isinstance(result.get('timing'), dict) and 'layers' in result['timing']):
        return result
    path = os.path.join(work_dir, TIMING_FILE)
    if os.path.isfile(path):
        with open(path, encoding='utf-8') as f:
            attach(result, json.load(f))
    return result

