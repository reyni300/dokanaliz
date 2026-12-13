"""
Журнал правок: всё, что сервис исправил после распознавания, — было, стало,
где и почему.

Каждый шаг, который меняет прочитанное OCR, помечает слово (или ячейку
таблицы) записью в fixes:

    {'rule': 'roman', 'before': 'Ш', 'after': 'III', 'why': '…'}

В конце разбора записи собираются в result.changes:

    count            сколько правок
    rules            [{rule, title, count}] — по правилам
    items            [{id, page, rule, title, before, after, why, restored,
                       x, y, w, h, row, column, code, label}]

restored — текст не распознан со скана, а подставлен (из справочника формы):
так и написано, чтобы его не принимали за прочитанное.

И слой «Исправления» — рамки исправленных мест на листе; на листе результата
в рамке — то, что стало.
"""

LAYER_ID = 'changes'

RULES = {
    'reread_cell': 'число перечитано по клетке',
    'column_numbers': 'номер графы дочитан',
    'latin': 'слово перечитано по-русски',
    'box': 'рамка слова подрезана по скану',
    'roman': 'римский номер раздела',
    'number_junk': 'с числа счищен мусор',
    'row_code': 'код строки по бланку',
    'dash_added': 'прочерк найден по скану',
    'dash_digit': 'прочерк вместо цифры',
    'dash_removed': 'ложный прочерк убран',
    'dash_clean': 'прочерк очищен от мусора',
    'form_label': 'название строки по справочнику формы',
    'form_restored': 'восстановлено по справочнику формы',
}


def mark(obj, rule, before, after, why, **extra):
    """Записать правку у слова или ячейки (на месте)."""
    entry = {'rule': rule, 'before': before, 'after': after, 'why': why}
    entry.update({k: v for k, v in extra.items() if v is not None})
    obj.setdefault('fixes', []).append(entry)
    return obj


def _box(obj):
    if 'left' in obj:
        return {'x': int(obj.get('left', 0)), 'y': int(obj.get('top', 0)),
                'w': int(obj.get('width', 0)), 'h': int(obj.get('height', 0))}
    b = obj.get('bbox') or obj
    return {'x': int(b.get('x', 0)), 'y': int(b.get('y', 0)),
            'w': int(b.get('w', 0)), 'h': int(b.get('h', 0))}


def _where(table, box):
    """Строка и графа таблицы, где лежит рамка: (ряд, графа, код, название)."""
    if not table:
        return None, None, None, None
    from .structure import locate_cell
    cell = locate_cell(table, box)
    if not cell:
        return None, None, None, None
    row = next((r for r in table.get('rows') or [] if r.get('index') == cell[0]), {})
    return cell[0], cell[1], row.get('code'), row.get('label')


def collect(result, ocr_pages):
    """Собрать правки слов (ocr_pages[].blocks) и ячеек таблиц в result.changes."""
    tables = {t.get('page'): t for t in result.get('tables') or []}
    found = []
    for page in ocr_pages or []:
        n = page.get('page')
        for b in page.get('blocks') or []:
            for f in b.pop('fixes', None) or []:
                found.append((n, _box(b), f))
    for t in result.get('tables') or []:
        for row in t.get('rows') or []:
            for cell in row.get('cells') or []:
                for f in cell.pop('fixes', None) or []:
                    found.append((t.get('page'), _box(cell), dict(f, _row=row.get('index'),
                                                                   _column=cell.get('column'))))
            for f in row.pop('fixes', None) or []:
                found.append((t.get('page'), _box(row), dict(f, _row=row.get('index'))))
        for f in t.pop('removed', None) or []:
            found.append((t.get('page'), {k: f.pop(k) for k in ('x', 'y', 'w', 'h')}, f))
    items = []
    for n, box, f in sorted(found, key=lambda x: (x[0] or 0, x[1]['y'], x[1]['x'])):
        table = tables.get(n)
        if '_row' in f:
            r, c = f.pop('_row'), f.pop('_column', None)
            row = next((x for x in (table or {}).get('rows') or [] if x.get('index') == r), {})
            code, label = row.get('code'), row.get('label')
        else:
            r, c, code, label = _where(table, box)
        rule = f['rule']
        items.append(dict(box, id='p%s-x%d' % (n, len(items) + 1), page=n, rule=rule,
                          title=RULES.get(rule, rule), before=f.get('before') or '',
                          after=f.get('after') or '', why=f.get('why') or '',
                          restored=rule == 'form_restored',
                          row=r, column=c, code=code, label=label))
    items = _fold(items)
    for i, it in enumerate(items, start=1):
        it['id'] = 'p%s-x%d' % (it['page'], i)
        it['where'] = _place(tables.get(it['page']), it)
    counts = {}
    for it in items:
        counts[it['rule']] = counts.get(it['rule'], 0) + 1
    return {
        'count': len(items),
        'rules': [{'rule': k, 'title': RULES.get(k, k), 'count': v}
                  for k, v in sorted(counts.items(), key=lambda kv: -kv[1])],
        'items': items,
    }


def _place(table, it):
    """Где правка — по-человечески: «строка 170, 2026», «заголовок раздела», «шапка»."""
    if it.get('row') is None:
        return 'вне таблицы'
    col = next((c for c in (table or {}).get('columns') or [] if c.get('index') == it.get('column')), {})
    role = col.get('role')
    what = ('название' if role == 'label' else 'код строки' if role == 'code'
            else col.get('period') or 'графа %s' % (col.get('number') or (it.get('column') or 0) + 1))
    if it.get('code'):
        place = 'строка %s' % it['code']
    else:
        row = next((r for r in (table or {}).get('rows') or [] if r.get('index') == it['row']), {})
        place = {'section': 'заголовок раздела', 'header': 'шапка таблицы',
                 'numbering': 'номера граф', 'other': 'вне таблицы'}.get(row.get('kind'), 'ряд %d' % (it['row'] + 1))
    if place in ('шапка таблицы', 'вне таблицы', 'заголовок раздела'):
        return place
    return place + (', ' + what if what else '')


ORDER = ['reread_cell', 'column_numbers', 'latin', 'box', 'roman', 'number_junk', 'row_code',
         'dash_digit', 'dash_clean', 'dash_added', 'dash_removed', 'form_label', 'form_restored']


def _fold(items):
    """
    Несколько правок одной клетки подряд — одна строка журнала: «-» -> «1» ->
    «-» превращается в ничто, «_ 3)» -> «(13)» -> … — в «было -> стало».
    Правки идут в порядке шагов разбора (ORDER); рамка (box) текст не меняет
    и остаётся отдельной строкой.
    """
    groups, out = {}, []
    for it in items:
        if it['row'] is None or it['rule'] == 'box':
            out.append(it)
        else:
            groups.setdefault((it['page'], it['row'], it['column']), []).append(it)
    for group in groups.values():
        group.sort(key=lambda it: ORDER.index(it['rule']) if it['rule'] in ORDER else len(ORDER))
        chain = None
        for it in group:
            if chain is not None and it['before'] == chain['after']:
                chain['after'] = it['after']
                chain['rules'].append(it['rule'])
                chain['why'] = chain['why'] + '; затем ' + it['title'] + ': ' + it['why']
                if it['rule'] == 'form_restored':
                    chain['restored'] = True
                continue
            if chain is not None:
                out.append(chain)
            chain = dict(it, rules=[it['rule']])
        if chain is not None:
            out.append(chain)
    out = [it for it in out if it['rule'] == 'box' or it['before'] != it['after']]
    for it in out:
        rules = it.pop('rules', None)
        if rules and len(rules) > 1:
            it['rule'] = rules[-1]                  # итог — по последнему шагу
            it['title'] = RULES.get(rules[-1], rules[-1])
            it['steps'] = [RULES.get(r, r) for r in rules]
    out.sort(key=lambda it: (it['page'] or 0, it['y'], it['x']))
    return out


def layer_of(changes):
    items = [{'page': it['page'], 'id': it['id'], 'x': it['x'], 'y': it['y'], 'w': it['w'], 'h': it['h'],
              'text': it['after'] or '∅',
              'label': '%s: «%s» → «%s» — %s' % (it['title'], it['before'], it['after'], it['why'])}
             for it in changes.get('items') or [] if it['w'] and it['h']]
    return {'id': LAYER_ID, 'title': 'Исправления', 'enabled': False,
            'description': 'что сервис исправил после распознавания (%d)' % len(items),
            'color': '#22c55e', 'text': True, 'fill': False, 'dashed': True, 'items': items}


def attach(result, changes):
    if changes is None:
        return result
    result['changes'] = changes
    layers = result.get('layers')
    if isinstance(layers, list):
        layers[:] = [l for l in layers if not (isinstance(l, dict) and l.get('id') == LAYER_ID)]
        if changes.get('items'):
            layers.append(layer_of(changes))
    return result
