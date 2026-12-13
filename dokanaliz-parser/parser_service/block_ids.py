"""
Уникальные ID блоков — в итоговом и в сыром JSON.

Зачем: на любой блок документа можно дать ссылку. Просмотр открывает
разбор по ссылке /view?id=<ID разбора>&block=<ID блока>, переходит на
нужную страницу и выделяет этот блок.

Формат ID — читаемый, по нему сразу видно страницу:

  итоговый JSON (pages[].segments[] и pages[].lines[].blocks[]):
      p1-b42        страница 1, блок 42
      p1-b42-w2     второе слово этого блока (lines[].blocks[].words[].id;
                    у сегмента — список word_ids). Блок «Долгосрочные активы»
                    остаётся одним блоком, но на каждое его слово тоже можно
                    сослаться: p1-b42-w1 — «Долгосрочные», p1-b42-w2 — «активы»
  сырой JSON (дерево Tesseract: блок -> строка -> слово):
      p1-r3         блок Tesseract 3 на странице 1
      p1-r3-l2      его строка 2
      p1-r3-l2-w5   её слово 5

ID уникален внутри разбора, а вместе с ID разбора — вообще. Номера идут
по порядку на странице, поэтому один и тот же разбор всегда получает одни
и те же ID: их можно проставить и разбору, сделанному до их появления
(ensure_* ниже вызывает API при выдаче JSON).

Связь итогового блока с сырым: raw_words — ID слов сырого JSON, из которых
собран блок, а у слова итогового JSON — raw_id. Слово сопоставляется по
рамке: она у них общая, потому что
итоговый блок строится из тех же слов Tesseract. Слова, перечитанные
отдельно (числа в ячейках таблицы), в сыром JSON другие — у таких блоков
raw_words пустой.
"""


def _key(box):
    """Рамка слова или блока -> ключ для сопоставления."""
    if 'x' in box:
        return (int(box['x']), int(box['y']), int(box['w']), int(box['h']))
    return (int(box['left']), int(box['top']), int(box['width']), int(box['height']))


def _center_in(box, outer, tol=1):
    cx, cy = box['x'] + box['w'] / 2, box['y'] + box['h'] / 2
    return (outer['x'] - tol <= cx <= outer['x'] + outer['w'] + tol
            and outer['y'] - tol <= cy <= outer['y'] + outer['h'] + tol)


# --- сырой JSON --------------------------------------------------------------
def raw_page_ids(blocks, page):
    """Проставляет id блокам, строкам и словам одной страницы сырого JSON."""
    for b, block in enumerate(blocks, start=1):
        block['id'] = 'p%d-r%d' % (page, b)
        for ln, line in enumerate(block.get('lines', []), start=1):
            line['id'] = '%s-l%d' % (block['id'], ln)
            for w, word in enumerate(line.get('words', []), start=1):
                word['id'] = '%s-w%d' % (line['id'], w)
    return blocks


def ensure_raw_ids(raw):
    """Сырой JSON с ID (на месте). Отдаёт его же."""
    for page in (raw or {}).get('pages', []):
        raw_page_ids(page.get('blocks', []), page['number'])
    return raw


def _raw_word_index(raw_blocks):
    """Рамка слова -> его ID в сыром JSON."""
    index = {}
    for block in raw_blocks or []:
        for line in block.get('lines', []):
            for word in line.get('words', []):
                if 'id' in word:
                    index.setdefault(_key(word), word['id'])
    return index


# --- итоговый JSON -----------------------------------------------------------
def page_ids(page, raw_blocks=None):
    """
    ID блокам одной страницы итогового JSON (на месте).

    segments[i] получает block_id p<стр>-b<i>. Блок строки текста
    (lines[].blocks[]) — тот же блок, что и сегмент с той же рамкой, и
    получает тот же block_id. raw_words — если есть сырой JSON страницы.
    """
    n = page['number']
    segments = page.get('segments') or []
    by_box = {}
    for seg in segments:
        seg['block_id'] = 'p%d-b%d' % (n, seg['id'])
        by_box.setdefault(_key(seg['bbox']), seg)

    index = _raw_word_index(raw_blocks)
    words_of = {}                                   # block_id -> слова блока строки
    for line in page.get('lines') or []:
        for block in line.get('blocks', []):
            seg = by_box.get(_key(block['bbox']))
            if seg:
                block['block_id'] = seg['block_id']
                words_of[seg['block_id']] = block.get('words') or []
                # Своё ID у каждого слова блока: p1-b42-w1, p1-b42-w2, …
                for k, word in enumerate(block.get('words') or [], start=1):
                    word['id'] = '%s-w%d' % (seg['block_id'], k)
                    if _key(word) in index:
                        word['raw_id'] = index[_key(word)]
            if index:
                block['raw_words'] = [index[_key(w)] for w in block.get('words') or []
                                      if _key(w) in index]

    for seg in segments:
        # Слова сегмента: у его блока строки, а у значения, вложенного в
        # более широкий блок той же строки, — у хозяина, по положению
        words = words_of.get(seg['block_id'])
        if words is None:
            host = next((s for s in segments if s is not seg and s['block_id'] in words_of
                         and _center_in(seg['bbox'], s['bbox'])), None)
            words = [w for w in words_of.get(host['block_id'], []) if _center_in(w, seg['bbox'])] \
                if host else []
        seg['word_ids'] = [w['id'] for w in words if 'id' in w]
        if index:
            seg['raw_words'] = [index[_key(w)] for w in words if _key(w) in index]
    return page


def ensure_result_ids(result, raw=None):
    """
    Итоговый JSON с ID блоков (на месте). raw — сырой JSON того же
    разбора, если он есть: тогда у блоков появятся raw_words.
    """
    raw_pages = {}
    if raw:
        ensure_raw_ids(raw)
        raw_pages = {p['number']: p.get('blocks', []) for p in raw.get('pages', [])}
    for page in (result or {}).get('pages', []):
        page_ids(page, raw_pages.get(page['number']))
    return result


def has_ids(result):
    """Есть ли уже ID блоков и слов (у разборов вчерашней версии — только блоков)."""
    return all('block_id' in s and 'word_ids' in s for p in (result or {}).get('pages', [])
               for s in p.get('segments') or [])
