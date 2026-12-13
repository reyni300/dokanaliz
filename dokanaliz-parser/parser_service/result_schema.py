"""
Сборка результата разбора в формат, который сервис отдаёт наружу.

Формат описан в docs/parser_api.md. Любое изменение здесь — изменение
договора с потребителями: несовместимое требует поднять SCHEMA_VERSION.
"""

from . import block_ids, coverage, ocr_raw, scan_dashes, structure

# 1.1: добавлены весь текст страницы (pages[].text, pages[].lines), таблица
# бланка (tables) и связь поля с ячейкой таблицы (fields[].table_cell).
# 1.2: весь текст страницы блоками (pages[].segments).
# 1.3: координаты без склейки. Строки текста разбиты на блоки (подпись,
#      значение, код, текст) со своими рамками (pages[].lines[].blocks); у поля
#      каждое место значения отдельно (fields[].places) с подписью и её рамкой;
#      fields[].bbox — рамка первого места, а не одна рамка на все места.
SCHEMA_VERSION = '1.3'

STANDARD_FIELDS = (
    ('total', 'Сумма'),
    ('date', 'Дата'),
    ('company', 'Компания'),
    ('invoice_number', 'Номер счёта'),
    ('vat', 'НДС'),
    ('currency', 'Валюта'),
)

_EMPTY = ('', 'N/A', 'None', 'null', '-')


def _is_empty(value):
    return value is None or str(value).strip() in _EMPTY


def _plain(value):
    """Значение в JSON-совместимом виде: числа и строки как есть, прочее строкой."""
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _box(block, page):
    return {
        'page': page,
        'x': int(block.get('left', 0)),
        'y': int(block.get('top', 0)),
        'w': int(block.get('width', 0)),
        'h': int(block.get('height', 0)),
        'text': str(block.get('text', '')),
        'confidence': _plain(block.get('confidence')),
    }


def _union(boxes):
    if not boxes:
        return None
    left = min(b['x'] for b in boxes)
    top = min(b['y'] for b in boxes)
    right = max(b['x'] + b['w'] for b in boxes)
    bottom = max(b['y'] + b['h'] for b in boxes)
    return {'x': left, 'y': top, 'w': right - left, 'h': bottom - top}


def _table_link(table, bbox):
    """
    Связь поля со строкой и графой таблицы: где стоит значение, какой это
    показатель (название, код) и какая графа (заголовок, период).
    bbox — рамка первого места значения: общая рамка нескольких мест могла
    лечь центром в чужую ячейку.
    """
    if not table or not bbox:
        return None
    place = structure.locate_cell(table, bbox)
    if place is None:
        return None
    r, c = place
    row = next((x for x in table['rows'] if x['index'] == r), None)
    column = next((x for x in table['columns'] if x['index'] == c), None)
    if row is None or column is None or column['role'] != 'value':
        return None
    return {
        'row': r,
        'column': c,
        'row_label': row['label'],
        'row_code': row['code'],
        'column_header': column['header'],
        'period': column['period'],
    }


def build_fields(record, mapping, page, table=None):
    """Поля одной записи со значениями, источником, координатами и местом в таблице."""
    by_rules_record = record.get('extracted_by') == 'rules'
    rule_labels = set(record.get('_rule_fields') or [])
    fields = []

    for key, label in STANDARD_FIELDS:
        value = record.get(key)
        if _is_empty(value):
            continue
        boxes = [_box(b, page) for b in (mapping.get(key) or [])]
        places = structure.field_places(boxes, value)
        first = places[0]['bbox'] if places else None
        fields.append({
            'name': key,
            'label': label,
            'kind': 'standard',
            'value': _plain(value),
            'source': 'rules' if by_rules_record else 'model',
            'boxes': boxes,
            'bbox': first,
            'places': places,
            'table_cell': _table_link(table, first),
        })

    for label, value in (record.get('extra_fields') or {}).items():
        if _is_empty(value):
            continue
        boxes = [_box(b, page) for b in (mapping.get('extra::%s' % label) or [])]
        places = structure.field_places(boxes, value)
        first = places[0]['bbox'] if places else None
        fields.append({
            'name': label,
            'label': label,
            'kind': 'extra',
            'value': _plain(value),
            'source': 'rules' if (by_rules_record or label in rule_labels) else 'model',
            'boxes': boxes,
            'bbox': first,
            'places': places,
            'table_cell': _table_link(table, first),
        })
    return fields


def build_document(index, record, mapping, page, table=None):
    fields = build_fields(record, mapping, page, table)
    errors = record.get('validation_errors') or []
    return {
        'index': index,
        'page': page,
        'document_type': _plain(record.get('document_type')),
        'category': _plain(record.get('category')),
        'extracted_by': 'rules' if record.get('extracted_by') == 'rules' else 'model',
        'validation': {
            'valid': bool(record.get('validation_valid', not errors)),
            'errors': [str(e) for e in errors],
        },
        'fields': fields,
        'fields_total': len(fields),
        'fields_located': sum(1 for f in fields if f['boxes']),
    }


def build_page(ocr_page, image_url, table=None, page_fields=()):
    lines, segments = structure.page_text(ocr_page.get('blocks', []), table, page_fields)
    return {
        'number': ocr_page['page'],
        'text': '\n'.join(line['text'] for line in lines),
        'lines': lines,
        'segments': segments,
        'width': int(ocr_page.get('img_width') or 0),
        'height': int(ocr_page.get('img_height') or 0),
        'image_url': image_url,
        'table_grid': ocr_page.get('grid'),
        # На сколько градусов выровнен скан с наклоном (0 — не поворачивали).
        # Картинка страницы уже выровнена, координаты относятся к ней.
        'deskew_angle': _plain(ocr_page.get('deskew_angle') or 0),
        'words': [
            {
                'x': int(b.get('left', 0)), 'y': int(b.get('top', 0)),
                'w': int(b.get('width', 0)), 'h': int(b.get('height', 0)),
                'text': str(b.get('text', '')),
                'confidence': _plain(b.get('confidence')),
            }
            for b in ocr_page.get('blocks', [])
        ],
    }


def build_summary(documents):
    """Короткая выжимка для списка разборов (история в интерфейсе)."""
    first = documents[0] if documents else None
    values = {f['name']: f['value'] for f in (first['fields'] if first else [])
              if f['kind'] == 'standard'}
    return {
        'documents': len(documents),
        'fields': sum(d['fields_total'] for d in documents),
        'fields_located': sum(d['fields_located'] for d in documents),
        'document_type': first['document_type'] if first else None,
        'category': first['category'] if first else None,
        'total': values.get('total'),
        'currency': values.get('currency'),
    }


def _field_key(field):
    """Ключ поля, как его знает интерфейс: 'total' или 'extra::<название>'."""
    return field['name'] if field['kind'] == 'standard' else 'extra::' + field['name']


def _continue_header(prev, table):
    """
    Продолжение таблицы на следующей странице берёт шапку граф у предыдущей.

    Вторая страница отчёта о прибылях начинается сразу со строки 200: шапки
    («За январь – декабрь 2025 г.») на ней нет, и значения строк 210, 240
    подписывались как «Графа 3», «Графа 4», без года. Берём шапку, только
    если графы те же: столько же и с теми же ролями (подпись, код, значения).
    """
    if any(c['header'] for c in table['columns']):
        return
    roles = [c['role'] for c in table['columns']]
    if roles != [c['role'] for c in prev['columns']]:
        return
    for col, before in zip(table['columns'], prev['columns']):
        for key in ('header', 'period', 'number'):
            if col.get(key) is None:
                col[key] = before.get(key)
        if col['header']:
            col['header_page'] = prev['page']     # шапка взята с этой страницы


def build_result(parse_id, filename, records, mappings, ocr_pages, image_urls,
                 engine, logs=None, warnings=None, page_image=None):
    """page_image(n) — путь к картинке страницы n или None: по ней в таблицу
    дописываются прочерки, которых не увидел OCR (scan_dashes)."""
    tables = []
    table_by_page = {}
    for p in ocr_pages:
        try:
            table = structure.page_table(p.get('blocks', []), p.get('grid'), p['page'])
        except Exception as exc:          # таблица — дополнение, разбор из-за неё не падает
            table = None
            warnings = list(warnings or []) + ['Стр. %d: таблицу разобрать не удалось (%s)'
                                               % (p['page'], exc)]
        if table and page_image:
            path = page_image(p['page'])
            if path:
                try:
                    scan_dashes.fill(table, p.get('grid'), coverage.page_rgb(path))
                except Exception as exc:  # дополнение: без него таблица та же, что раньше
                    warnings = list(warnings or []) + ['Стр. %d: прочерки по скану не найдены (%s)'
                                                       % (p['page'], exc)]
        if table:
            if tables:
                _continue_header(tables[-1], table)
            table['index'] = len(tables)
            tables.append(table)
            table_by_page[p['page']] = table

    documents = []
    for i, (record, mapping) in enumerate(zip(records, mappings)):
        page = record.get('_page') or (i + 1)
        documents.append(build_document(i + 1, record, mapping, page, table_by_page.get(page)))

    pages = [build_page(p, image_urls.get(p['page']), table_by_page.get(p['page']),
                        [(_field_key(f), f) for d in documents if d['page'] == p['page']
                         for f in d['fields']])
             for p in ocr_pages]

    # Подпись к каждому месту значения — из строк страницы (или из таблицы)
    lines_by_page = {pg['number']: pg['lines'] for pg in pages}
    for doc in documents:
        lines = lines_by_page.get(doc['page'], [])
        table = table_by_page.get(doc['page'])
        for f in doc['fields']:
            seen = set()
            for place in f['places']:
                if place['occurrence'] in seen:        # продолжение значения на новой строке
                    continue
                seen.add(place['occurrence'])
                cell = (structure.locate_cell(table, place['bbox'])
                        if table and f.get('table_cell') else None)
                place['label'] = structure.place_label(
                    place, lines, table,
                    {'row': cell[0], 'column': cell[1]} if cell else None)

    # Уникальный ID каждого блока (p1-b42) и его слова в сыром JSON
    # (raw_words: p1-r3-l2-w5) — сырой JSON собирается из того же прохода OCR
    for page in pages:
        ocr_page = next((p for p in ocr_pages if p['page'] == page['number']), {})
        raw_tree = ocr_raw.page_tree((ocr_page.get('ocr_raw') or {}).get('data'))
        block_ids.page_ids(page, block_ids.raw_page_ids(raw_tree, page['number']))

    return {
        'schema_version': SCHEMA_VERSION,
        'id': parse_id,
        'status': 'done',
        'source': {'filename': filename},
        'engine': engine,
        'coordinate_system': {
            'unit': 'px',
            'origin': 'top-left',
            'relative_to': 'pages[].image_url — картинка страницы, по которой шло распознавание',
        },
        'pages': pages,
        'documents': documents,
        'tables': tables,
        'summary': build_summary(documents),
        'warnings': list(warnings or []),
        'logs': list(logs or []),
    }
