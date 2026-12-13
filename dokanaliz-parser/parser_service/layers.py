"""
Слои разбора — в самом JSON (поле layers итогового результата).

Зачем: просмотр не знает заранее, какие слои бывают. Он показывает те,
что пришли в файле: строит по ним меню, кнопку и легенду и рисует их
одинаково. Слоёв может быть сколько угодно — у каждой системы разбора
свои этапы (у нас OCR -> блоки -> таблица -> поля, у PaddleOCR свои).

Формат слоя:

    {
      "id": "ocr_words",                 уникальный в разборе
      "title": "Слова OCR",              название для меню и легенды
      "description": "…",                подсказка (необязательно)
      "color": "#f59e0b",                цвет рамок и значка в легенде
      "enabled": false,                  включён ли при открытии
      "text": true,                      писать текст элемента в рамке на листе справа
      "fill": false,                     заливать рамку полупрозрачным цветом
      "dashed": false,                   рамки пунктиром
      "role": "blocks",                  необязательно, см. ниже
      "items": [                         что рисовать, координаты — в пикселях страницы
        {"page": 1, "x": 10, "y": 20, "w": 80, "h": 30, "text": "Баланс", "weak": false},
        {"page": 1, "x1": 10, "y1": 50, "x2": 900, "y2": 50}          линия
      ]
    }

weak у элемента — неуверенное: рисуется пунктиром и красным. id элемента —
чтобы дать на него ссылку: /view?id=<разбор>&layer=<id слоя>&block=<id элемента>
(у слов и строк OCR — их ID в сыром JSON, у этапов — ID блока этапа).

role "blocks" — слой, который включает и выключает сами блоки разбора
(pages[].segments — то, на что наводят, что закрепляют и на что дают
ссылку). Его items пустые: блоки и так лежат в pages[].segments.

Наши слои строятся из того, что уже есть в разборе, поэтому их получает
и разбор, сделанный до их появления (API достраивает их при выдаче).
"""

from .block_ids import ensure_raw_ids

LAYER_KEYS = ('id', 'title', 'items')
WEAK_CONFIDENCE = 50          # слово OCR ниже этой уверенности — «неуверенное»


class LayersError(ValueError):
    pass


def _box(page, b, **extra):
    item = {'page': page, 'x': int(b['x']), 'y': int(b['y']), 'w': int(b['w']), 'h': int(b['h'])}
    item.update({k: v for k, v in extra.items() if v is not None})
    return item


# --- наши слои ---------------------------------------------------------------
def blocks_layer(result):
    return {'id': 'blocks', 'title': 'Блоки', 'role': 'blocks', 'enabled': True,
            'description': 'итоговые блоки текста (pages[].segments)',
            'color': '#3b82f6', 'text': False, 'fill': False, 'dashed': False, 'items': []}


def ocr_words_layer(raw):
    ensure_raw_ids(raw)
    items = []
    for page in (raw or {}).get('pages', []):
        for block in page.get('blocks', []):
            for line in block.get('lines', []):
                for w in line.get('words', []):
                    conf = w.get('confidence')
                    items.append(_box(page['number'], w, id=w.get('id'), text=w.get('text'),
                                      weak=True if conf is not None and conf < WEAK_CONFIDENCE else None,
                                      line_y=line['bbox']['y'] if line.get('bbox') else None,
                                      line_h=line['bbox']['h'] if line.get('bbox') else None))
    return {'id': 'ocr_words', 'title': 'Слова OCR', 'enabled': False,
            'description': 'слова, как их прочитал OCR (красным — неуверенно)',
            'color': '#f59e0b', 'text': True, 'fill': False, 'dashed': False, 'items': items}


def ocr_lines_layer(raw):
    ensure_raw_ids(raw)
    items = [_box(page['number'], line['bbox'], id=line.get('id'),
                  text=' '.join(w.get('text', '') for w in line.get('words', [])))
             for page in (raw or {}).get('pages', [])
             for block in page.get('blocks', [])
             for line in block.get('lines', []) if line.get('bbox')]
    return {'id': 'ocr_lines', 'title': 'Строки OCR', 'enabled': False,
            'description': 'строки, как их собрал OCR',
            'color': '#a855f7', 'text': False, 'fill': False, 'dashed': True, 'items': items}


def table_layer(result):
    items = []
    for page in result.get('pages', []):
        g = page.get('table_grid') or {}
        rows, cols = g.get('rows') or [], g.get('cols') or []
        if len(rows) < 2 or len(cols) < 2:
            continue
        n = page['number']
        items += [{'page': n, 'id': 'p%d-row%d' % (n, i + 1),
                   'x1': cols[0], 'y1': y, 'x2': cols[-1], 'y2': y} for i, y in enumerate(rows)]
        items += [{'page': n, 'id': 'p%d-col%d' % (n, i + 1),
                   'x1': x, 'y1': rows[0], 'x2': x, 'y2': rows[-1]} for i, x in enumerate(cols)]
    return {'id': 'table', 'title': 'Таблица', 'enabled': False,
            'description': 'найденные линии строк и граф (pages[].table_grid)',
            'color': '#16a34a', 'text': False, 'fill': False, 'dashed': False, 'items': items}


def fields_layer(result):
    items, n = [], 0
    for doc in result.get('documents') or []:
        for f in doc.get('fields') or []:
            n += 1                                   # номер поля по порядку в разборе
            for k, b in enumerate(f.get('boxes') or [], start=1):
                if all(key in b for key in ('x', 'y', 'w', 'h')):
                    page = b.get('page') or doc.get('page') or 1
                    # p1-f3-2: страница, поле 3, его вторая рамка (имя поля бывает
                    # по-русски и с пробелами — в ссылку такое не годится)
                    item_id = 'p%d-f%d-%d' % (page, n, k)
                    items.append(_box(page, b, id=item_id, text=b.get('text'),
                                      label=f.get('label') or f.get('name'), value=f.get('value')))
    return {'id': 'fields', 'title': 'Поля', 'enabled': False,
            'description': 'найденные значения полей (documents[].fields)',
            'color': '#ec4899', 'text': False, 'fill': True, 'dashed': False, 'items': items}


def build(result, raw=None):
    """Наши слои по готовому разбору. raw — сырой JSON OCR, если он есть."""
    layers = [blocks_layer(result)]
    if raw:
        layers += [ocr_words_layer(raw), ocr_lines_layer(raw)]
    layers += [table_layer(result), fields_layer(result)]
    return layers


def ensure(result, raw=None):
    """Слои в результате (на месте), если их ещё нет. Отдаёт результат."""
    if result is not None and 'layers' not in result:
        result['layers'] = build(result, raw)
    return result


# --- этапы PaddleOCR -> слои ---------------------------------------------------
STAGE_COLORS = ('#0ea5e9', '#f97316', '#84cc16', '#e11d48', '#8b5cf6', '#14b8a6', '#eab308')


def stage_layer(stage, index):
    """Этап обработки (целый разбор) -> слой: блоки этапа с их текстом."""
    result = stage.get('result') or {}
    items = [_box(page['number'], seg['bbox'], text=seg.get('text'),
                  id=seg.get('block_id') or 'p%d-b%s' % (page['number'], seg.get('id')))
             for page in result.get('pages') or []
             for seg in page.get('segments') or [] if seg.get('bbox')]
    name = stage.get('name') or 'stage%d' % (index + 1)
    desc = stage.get('method') or ''
    acc = (stage.get('accuracy') or {}).get('overall')
    if acc is not None:
        desc = ('%s · точность %d%%' % (desc, round(acc * 100))).strip(' ·')
    layer_timing = stage.get('timing') if isinstance(stage.get('timing'), dict) else None
    return {'id': 'stage_' + name, 'title': stage.get('title') or name, 'description': desc,
            **({'timing': layer_timing} if layer_timing else {}),
            'color': STAGE_COLORS[index % len(STAGE_COLORS)],
            # при открытии включён только итог (слой блоков), этапы — по галочке:
            # их текст лежит поверх итогового, и все сразу не прочитать
            'enabled': False,
            'text': True, 'fill': False, 'dashed': False, 'items': items}


def from_stages(result, stages):
    """Слои файла с этапами: итоговые блоки, этапы по порядку, таблица и поля итога."""
    final = blocks_layer(result)
    final['title'] = 'Блоки (итог)'
    return ([final] + [stage_layer(s, i) for i, s in enumerate(stages) if isinstance(s, dict)]
            + [table_layer(result), fields_layer(result)])


# --- проверка слоёв из файла ---------------------------------------------------
def validate(layers):
    if not isinstance(layers, list):
        raise LayersError('layers должен быть списком слоёв')
    ids = set()
    for i, layer in enumerate(layers, start=1):
        if not isinstance(layer, dict) or any(k not in layer for k in LAYER_KEYS):
            raise LayersError('Слой %d: нужны поля id, title и items' % i)
        if layer['id'] in ids:
            raise LayersError('Слой «%s» встречается дважды' % layer['id'])
        ids.add(layer['id'])
        if not isinstance(layer['items'], list):
            raise LayersError('Слой «%s»: items должен быть списком' % layer['id'])
        for item in layer['items']:
            if not isinstance(item, dict) or not isinstance(item.get('page'), int):
                raise LayersError('Слой «%s»: у каждого элемента нужен номер страницы page'
                                  % layer['id'])
    return layers
