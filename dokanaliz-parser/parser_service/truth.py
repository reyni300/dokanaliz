"""
Сверка с эталоном: сколько прочитано ВЕРНО.

«Обработано N%» (coverage.py) говорит, сколько документа попало в результат.
Верно ли оно прочитано, без эталона не узнать: «5 180» вместо «5 100» —
обычное число. Эталон — файл, где человек записал, что на самом деле стоит в
документе. Процент — доля совпавшего: верно / проверено, без весов и штрафов.

Формат эталона (truth.json рядом с разбором):

    {
      "document": "balans-2kv-2026.pdf",
      "fields": { "Организация": "Общество …", "Учетный номер плательщика": "191 766 663" },
      "tables": [
        { "page": 1,
          "rows": [ { "code": "110", "label": "Основные средства", "values": ["1 169", "323"] },
                    { "code": "130", "label": "Доходные вложения …", "values": ["-", "-"] } ] }
      ]
    }

values — значения граф по порядку, слева направо (графы значений таблицы,
без названия и кода). «-» — прочерк. Строки ищутся по странице и коду.

Сравнение:
    числа    — после нормализации: без пробелов, «(171)» = «-171», прочерки
               «-», «—», «–» равны между собой;
    прочерки — верен, только если в разборе в ячейке есть прочерк. Пустая
               ячейка разбора — ошибка: сервис ничего не увидел, и раньше такое
               засчитывалось как прочерк, а процент по прочеркам выходил
               завышенным. Пустая ячейка в эталоне ("") — на скане пусто;
               верна только пустая ячейка разбора;
    названия — без регистра, пробелов и знаков; совпадает, если сходство не
               меньше 90% (одна-две ошибочные буквы в длинном названии);
    реквизиты — как названия.

Черновик эталона (template) собирается из самого разбора: остаётся сверить его
с документом и исправить ошибки.
"""

import difflib
import json
import os
import re

TRUTH_FILE = 'truth.json'
LAYER_ID = 'truth_errors'
LABEL_SIMILARITY = 0.9
DATA_KINDS = ('item', 'total')

STATS = [
    ('rows', 'строки найдены'),
    ('labels', 'названия строк'),
    ('numbers', 'числа'),
    ('dashes', 'прочерки'),
    ('fields', 'реквизиты'),
]


class TruthError(ValueError):
    pass


# --- нормализация ----------------------------------------------------------------
_DASHES = set('-–—_')


def is_dash(text):
    t = str(text or '').strip(' .,:;|')
    return bool(t) and all(ch in _DASHES for ch in t)


def norm_number(text):
    """«1 169» -> '1169', «(171)» -> '-171', прочерк -> '-', пусто -> ''."""
    t = str(text if text is not None else '').strip()
    if not t:
        return ''
    if is_dash(t):
        return '-'
    t = t.replace(' ', '').replace(' ', '')
    if t.startswith('(') and t.endswith(')'):
        t = '-' + t[1:-1]
    return t.replace(',', '.')


def norm_text(text):
    return re.sub(r'[\W_]+', '', str(text or '').lower().replace('ё', 'е'))


def same_text(a, b):
    a, b = norm_text(a), norm_text(b)
    if not a or not b:
        return a == b
    return a == b or difflib.SequenceMatcher(None, a, b).ratio() >= LABEL_SIMILARITY


# --- эталон ----------------------------------------------------------------------
def validate(data):
    if not isinstance(data, dict):
        raise TruthError('Эталон — объект с полями tables и/или fields')
    tables = data.get('tables') or []
    fields = data.get('fields') or {}
    if not isinstance(tables, list) or not isinstance(fields, dict):
        raise TruthError('tables — список таблиц, fields — объект «реквизит: значение»')
    if not tables and not fields:
        raise TruthError('В эталоне нет ни таблиц (tables), ни реквизитов (fields)')
    for i, t in enumerate(tables, start=1):
        if not isinstance(t, dict) or not isinstance(t.get('rows'), list):
            raise TruthError('Таблица %d: нужен список строк rows' % i)
        if not isinstance(t.get('page'), int):
            raise TruthError('Таблица %d: нужен номер страницы page' % i)
        for j, r in enumerate(t['rows'], start=1):
            if not isinstance(r, dict) or not str(r.get('code') or '').strip():
                raise TruthError('Таблица %d, строка %d: нужен код строки code' % (i, j))
            if not isinstance(r.get('values', []), list):
                raise TruthError('Таблица %d, строка %s: values — список значений граф'
                                 % (i, r.get('code')))
    return data


def load(path):
    with open(path, encoding='utf-8') as f:
        return json.load(f)


def save(work_dir, data):
    path = os.path.join(work_dir, TRUTH_FILE)
    with open(path + '.tmp', 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(path + '.tmp', path)


# --- разбор: строки таблиц и реквизиты ---------------------------------------------
def _value_columns(table):
    return [c['index'] for c in table.get('columns') or [] if c.get('role') == 'value']


def result_rows(result):
    """(страница, код) -> {label, values: [текст по графам значений], bbox ячеек}."""
    out = {}
    for t in result.get('tables') or []:
        cols = _value_columns(t)
        col_bbox = {c['index']: c.get('bbox') for c in t.get('columns') or []}
        for row in t.get('rows') or []:
            code = str(row.get('code') or '').strip()
            if row.get('kind') not in DATA_KINDS or not code:
                continue
            cells = {c['column']: c for c in row.get('cells') or []}

            def cell_box(c, row=row):
                cell = cells.get(c)
                if cell and cell.get('bbox'):
                    return cell['bbox']
                rb, cb = row.get('bbox') or {}, col_bbox.get(c) or {}
                if rb and cb:
                    return {'x': cb['x'], 'y': rb['y'], 'w': cb['w'], 'h': rb['h']}
                return rb or None
            label_col = t.get('label_column', 0)
            out.setdefault((t.get('page'), code), {
                'label': (cells.get(label_col) or {}).get('text') or row.get('label') or '',
                'label_from_form': (cells.get(label_col) or {}).get('source') == 'form',
                'values': [(cells.get(c) or {}).get('text') or '' for c in cols],
                'boxes': [cell_box(c) for c in cols],
                'label_box': cell_box(label_col),
                'row_box': row.get('bbox'),
            })
    return out


def result_fields(result):
    """Реквизиты разбора: поля вне строк данных таблицы -> [(название, значение, рамка, стр.)]."""
    out = []
    for doc in result.get('documents') or []:
        for f in doc.get('fields') or []:
            cell = f.get('table_cell') or {}
            if cell.get('row_code'):
                continue                        # значение строки таблицы, не реквизит
            out.append((f.get('label') or f.get('name') or '', f.get('value'),
                        f.get('bbox'), doc.get('page')))
    return out


# --- сверка ----------------------------------------------------------------------
def compare(result, data):
    stats = {k: [0, 0] for k, _ in STATS}
    errors = []
    rows = result_rows(result)
    from_form = 0

    def error(kind, page, where, expected, got, box):
        errors.append({'id': 'p%s-e%d' % (page, len(errors) + 1), 'kind': kind, 'page': page,
                       'where': where, 'expected': expected, 'got': got,
                       **({'x': box['x'], 'y': box['y'], 'w': box['w'], 'h': box['h']} if box else {})})

    for t in data.get('tables') or []:
        page = t['page']
        for r in t['rows']:
            code = str(r['code']).strip()
            got = rows.get((page, code))
            stats['rows'][1] += 1
            values = r.get('values') or []
            if got is None:
                error('строка не найдена', page, 'строка %s' % code,
                      r.get('label') or code, '', None)
                if r.get('label'):
                    stats['labels'][1] += 1
                for v in values:
                    stats['dashes' if is_dash(v) or not str(v).strip() else 'numbers'][1] += 1
                continue
            stats['rows'][0] += 1
            if r.get('label'):
                stats['labels'][1] += 1
                if same_text(r['label'], got['label']):
                    stats['labels'][0] += 1
                    if got.get('label_from_form'):
                        from_form += 1      # верно — но взято из справочника формы, не распознано
                else:
                    error('название', page, 'строка %s' % code, r['label'], got['label'],
                          got['label_box'] or got['row_box'])
            for i, v in enumerate(values):
                want = norm_number(v)
                kind = 'dashes' if want in ('-', '') else 'numbers'
                stats[kind][1] += 1
                have = got['values'][i] if i < len(got['values']) else ''
                # Прочерк засчитывается, только если он в разборе есть: пустая
                # ячейка значит «сервис ничего не увидел», а не «прочерк»
                ok = norm_number(have) == want
                if ok:
                    stats[kind][0] += 1
                else:
                    box = got['boxes'][i] if i < len(got['boxes']) else got['row_box']
                    error('прочерк' if kind == 'dashes' else 'число', page,
                          'строка %s, графа %d' % (code, i + 1), v, have, box)

    have_fields = result_fields(result)
    for name, value in (data.get('fields') or {}).items():
        stats['fields'][1] += 1
        # сначала точное совпадение названия, потом похожее: «Вид … (2026)» и
        # «Вид … (2026) (2)» похожи на 95%, но это разные реквизиты
        match = (next((f for f in have_fields if norm_text(f[0]) == norm_text(name)), None)
                 or next((f for f in have_fields if same_text(f[0], name)), None))
        if match and same_text(match[1], value):
            stats['fields'][0] += 1
        else:
            error('реквизит', match[3] if match else 1, name, value,
                  match[1] if match else '', match[2] if match else None)

    ok = sum(v[0] for v in stats.values())
    total = sum(v[1] for v in stats.values())
    return {
        'overall': round(ok / total, 4) if total else None,
        'percent': round(100.0 * ok / total, 1) if total else None,
        'ok': ok,
        'total': total,
        'found': round(stats['rows'][0] / stats['rows'][1], 4) if stats['rows'][1] else None,
        'stats': [{'name': k, 'title': t, 'ok': stats[k][0], 'total': stats[k][1]}
                  for k, t in STATS if stats[k][1]],
        'errors': errors,
        'errors_total': len(errors),
        # из верных названий строк — сколько подставлено из справочника формы, а не распознано
        'labels_from_form': from_form,
        'truth': data.get('document') or TRUTH_FILE,
        'method': 'Сверка с эталоном: доля совпавшего с тем, что на самом деле в документе '
                  '(верно / проверено), без весов и штрафов.',
    }


def errors_layer(accuracy):
    items = [{'page': e['page'], 'id': e['id'], 'x': e['x'], 'y': e['y'], 'w': e['w'], 'h': e['h'],
              'label': '%s — %s: ожидалось «%s», в разборе «%s»'
                       % (e['kind'], e['where'], e['expected'], e['got'])}
             for e in accuracy.get('errors') or [] if 'x' in e]
    return {'id': LAYER_ID, 'title': 'Ошибки по эталону',
            'description': 'не совпало с эталоном (%s%% верно)' % accuracy.get('percent'),
            'color': '#f97316', 'enabled': False, 'text': False, 'fill': True,
            'dashed': True, 'items': items}


def apply(result, work_dir):
    """Есть эталон рядом с разбором — сверка в result.accuracy и слой ошибок."""
    path = os.path.join(work_dir, TRUTH_FILE)
    if not result or not os.path.isfile(path):
        return result
    try:
        accuracy = compare(result, validate(load(path)))
    except (TruthError, ValueError, OSError) as exc:
        result.setdefault('warnings', []).append('Эталон не прочитан: %s' % exc)
        return result
    result['accuracy'] = accuracy
    layers = result.get('layers')
    if isinstance(layers, list):
        layers[:] = [l for l in layers if not (isinstance(l, dict) and l.get('id') == LAYER_ID)]
        layers.append(errors_layer(accuracy))
    return result


# --- черновик эталона из разбора ------------------------------------------------------
def template(result):
    tables = {}
    for (page, code), row in sorted(result_rows(result).items(),
                                    key=lambda kv: (kv[0][0] or 0, kv[1]['row_box']['y']
                                                    if kv[1].get('row_box') else 0)):
        tables.setdefault(page, []).append({
            'code': code, 'label': row['label'],
            # Непрочитанная ячейка — пустая строка, а не «-»: иначе пропущенный
            # прочерк в черновике выглядел бы прочитанным
            'values': list(row['values'])})
    fields = {}
    for name, value, _box, _page in result_fields(result):
        if name and value not in (None, '') and name not in fields:
            fields[name] = str(value)
    return {
        'document': (result.get('source') or {}).get('filename'),
        'note': 'Черновик эталона из разбора %s. Сверьте каждое значение с документом и '
                'исправьте ошибки; лишние строки и реквизиты удалите, пропущенные добавьте.'
                % result.get('id'),
        'fields': fields,
        'tables': [{'page': p, 'rows': rows} for p, rows in sorted(tables.items(), key=lambda x: x[0] or 0)],
    }
