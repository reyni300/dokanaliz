"""
Справочник форм (form_rules.json): название строки по её коду и заголовки
разделов — как в бланке.

Чем помогает:
  • название строки, прочитанное с ошибкой, исправляется по коду: «активы» в
    строке 120 -> «Нематериальные активы», «Дол госрочные финансовые
    вложения» -> «Долгосрочные финансовые вложения»;
  • то же для отчёта о движении денежных средств (форма 4); в названиях
    строк 120 и 130 стоит дата отчёта — она берётся из прочитанного;
  • заголовок раздела, который распознать не удалось (закрыт маркером,
    прочитан мусором «с»), восстанавливается по месту: между строками 190 и
    210 баланса стоит «II. КРАТКОСРОЧНЫЕ АКТИВЫ».

Название заменяется, только если прочитанное на него похоже (одна строка,
прочитанная с ошибками) или его нет вовсе. Совсем другой текст не трогаем:
это может быть бланк другого года с другой формулировкой.

Всё, что взято из справочника, а не распознано, помечено: у ячейки
source: "form", и в журнале правок (changes.py) — «название строки по
справочнику» или, если прочитанного не было, «восстановлено по справочнику
формы: текст подставлен из шаблона, а не распознан со скана».
"""

import difflib
import json
import os
import re

from . import changes
from .truth import norm_text

RULES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'form_rules.json')
DATA_KINDS = ('item', 'total')
ПОХОЖЕ = 0.6             # сходство прочитанного и бланка — та же строка, прочитанная с ошибками
СВОИХ_КОДОВ = 0.8       # доля кодов страницы, которые есть в форме
_FORMS = None


def forms():
    global _FORMS
    if _FORMS is None:
        with open(RULES_FILE, encoding='utf-8') as f:
            _FORMS = {k: v for k, v in json.load(f).items() if not k.startswith('_')}
    return _FORMS


def detect_form(codes, previous=None):
    """
    Форма таблицы по кодам строк: у баланса и отчёта о прибылях часть кодов
    общая (110–260), решают коды, которые есть только в одной форме.
    previous — форма таблицы на прошлой странице (продолжение формы).
    """
    best, score = None, 0
    all_forms = forms()
    for name, form in all_forms.items():
        own = set(form['rows'])
        others = set().union(*(set(f['rows']) for n, f in all_forms.items() if n != name))
        s = sum(1 for c in codes if c in own and c not in others)
        # почти все коды страницы — из этой формы: у отчёта об изменении
        # собственного капитала коды 051–066 тоже есть, но это не ОДДС
        if s > score and sum(1 for c in codes if c in own) >= СВОИХ_КОДОВ * len(codes):
            best, score = name, s
    if best:
        return best
    # одни общие коды — продолжение той же формы, если все коды в ней есть
    if previous and codes and all(c in forms()[previous]['rows'] for c in codes):
        return previous
    return None


def _similar(read, template):
    a, b = norm_text(read), norm_text(template)
    if not a:
        return True
    if difflib.SequenceMatcher(None, a, b).ratio() >= ПОХОЖЕ:
        return True
    words = set(norm_text(w) for w in str(read).split()) - {''}
    tpl = set(norm_text(w) for w in str(template).split())
    return len(a) >= 3 and words and words <= tpl          # «активы» из «Нематериальные активы»


ДАТА = '{дата}'
_MONTHS = 'января|февраля|марта|апреля|мая|июня|июля|августа|сентября|октября|ноября|декабря'
_DATE_RE = re.compile(r'(\d{1,2})\s*[.,]\s*(\d{1,2})\s*[.,]\s*(\d{4})(\s*г\b\.?)?'
                      r'|(\d{1,2}\s+(?:%s)\s+\d{4}(?:\s*г\b\.?)?)' % _MONTHS, re.I)


def _with_date(template, read):
    """
    Название с датой («Остаток … на {дата}»): дата в каждом отчёте своя —
    берём её из прочитанного. Не прочитана — None: название не трогаем,
    дату не придумываем.
    """
    if ДАТА not in template:
        return template
    m = _DATE_RE.search(str(read or ''))
    if not m:
        return None
    if m.group(1):                          # «31.12.2023 г.» — «г.» как на бланке
        date = '%02d.%02d.%s' % (int(m.group(1)), int(m.group(2)), m.group(3)) + (' г.' if m.group(4) else '')
    else:
        date = re.sub(r'\s+', ' ', m.group(5))
    return template.replace(ДАТА, date)


def _strip_including(text):
    t = str(text or '')
    low = t.lower()
    i = low.find('в том числе')
    if i == 0:
        t = t[len('в том числе'):].lstrip(' :;,.')
    return t


def _set_label(result, table, row, text, rule, why):
    """Название строки: в таблице, в блоке на листе и в строке текста страницы."""
    page = next((p for p in result.get('pages') or [] if p.get('number') == table.get('page')), {})
    col = table.get('label_column', 0)
    cell = next((c for c in row.get('cells') or [] if c.get('column') == col), None)
    before = (cell or {}).get('text') or row.get('label') or ''
    grid = page.get('table_grid') or {}
    rows, cols = grid.get('rows') or [], grid.get('cols') or []
    r = row['index']
    # восстановленному тексту — рамка во всю клетку названия: прочитанного
    # (мусорной «С» под маркером) для него мало
    full = ({'x': int(cols[col]), 'y': int(rows[r]), 'w': int(cols[col + 1] - cols[col]),
             'h': int(rows[r + 1] - rows[r])}
            if r + 1 < len(rows) and col + 1 < len(cols) else None)
    if cell is None:
        if not full:
            return False
        cell = {'column': col, 'text': '', 'value': None, 'empty': False, 'bbox': full, 'boxes': []}
        row.setdefault('cells', []).append(cell)
        row['cells'].sort(key=lambda c: c['column'])
    elif rule == 'form_restored' and full:
        cell['bbox'] = dict(full)
    cell['ocr_text'] = before
    cell['text'] = text
    cell['source'] = 'form'
    row['label'] = text
    changes.mark(cell, rule, before, text, why)
    # блок на листе и строка текста страницы
    where = {'row': row['index'], 'column': col}
    seg = next((s for s in page.get('segments') or [] if s.get('table_cell') == where), None)
    if seg:
        seg['text'] = text
        seg['source'] = 'form'
        if rule == 'form_restored' and full:
            seg['bbox'] = dict(full)
            seg['restored'] = True
    elif page.get('segments') is not None and cell.get('bbox'):
        page['segments'].append({'id': 1 + max((sg.get('id', -1) for sg in page['segments']), default=-1),
                                 'kind': 'cell', 'text': text,
                                 'bbox': dict(cell['bbox']), 'table_cell': where, 'source': 'form',
                                 'restored': True})
    for line in page.get('lines') or []:
        for b in line.get('blocks') or []:
            if b.get('table_cell') == where:
                b['text'] = text
                b['source'] = 'form'
        line['text'] = ' '.join(b.get('text', '') for b in line.get('blocks') or [])
    return True


def apply(result):
    """Исправить названия строк и восстановить заголовки разделов по справочнику (на месте)."""
    fixed = 0
    previous = None
    for table in result.get('tables') or []:
        rows = table.get('rows') or []
        codes = [r['code'] for r in rows if r.get('code') and r.get('kind') in DATA_KINDS]
        name = detect_form(codes, previous)
        previous = name or previous
        if not name:
            continue
        form = forms()[name]
        # 1. названия строк по коду
        for i, row in enumerate(rows):
            code = row.get('code')
            if row.get('kind') not in DATA_KINDS or code not in form['rows']:
                continue
            read = row.get('label') or ''
            template = _with_date(form['rows'][code], read)
            if template is None:
                continue                    # дата не прочитана — не выдумываем
            # «в том числе:» стоит отдельной строкой выше — в названии его нет
            above = rows[i - 1] if i else {}
            if 'в том числе' in str(above.get('label') or '').lower():
                template = _strip_including(template)
            if norm_text(read) == norm_text(template):
                continue
            if not _similar(read, template):
                continue                    # другой текст — может быть бланк другого года
            if read:
                why = 'название строки по коду %s из справочника формы (%s)' % (code, form['title'])
                fixed += _set_label(result, table, row, template, 'form_label', why)
            else:
                why = ('название строки %s не распознано — текст подставлен из справочника формы, '
                       'а не прочитан со скана' % code)
                fixed += _set_label(result, table, row, template, 'form_restored', why)
        # 2. заголовки разделов по месту
        for sec in form.get('sections') or []:
            fixed += _restore_section(result, table, rows, sec, form)
        _set_document_type(result, table.get('page'), form['title'])
    return fixed


def _set_document_type(result, page, title):
    """
    Тип документа по форме таблицы — если его не определила модель (разбор
    «без модели» оставлял «документ»). Форма узнаётся по кодам строк.
    """
    docs = result.get('documents') or []
    doc = next((d for d in docs if d.get('page') == page), docs[0] if len(docs) == 1 else None)
    # без модели правила пишут просто «документ» — это не тип
    if doc is not None and str(doc.get('document_type') or '').strip().lower() in ('', 'документ'):
        doc['document_type'] = title
        doc['document_type_source'] = 'form'
    summary = result.get('summary')
    if (isinstance(summary, dict) and docs
            and str(summary.get('document_type') or '').strip().lower() in ('', 'документ')):
        summary['document_type'] = docs[0].get('document_type')


def _restore_section(result, table, rows, sec, form):
    """Заголовок раздела: первый ряд «раздела» после строки sec['after'] (или с начала) до sec['before']."""
    idx = {r.get('code'): i for i, r in enumerate(rows) if r.get('code') and r.get('kind') in DATA_KINDS}
    if sec['before'] not in idx:
        return 0
    end = idx[sec['before']]
    # раздел начинается после последней строки с кодом меньше sec['before']
    # (обычно это итог прошлого раздела); нет такой на странице — с начала
    earlier = [i for c, i in idx.items() if c < sec['before'] and i < end]
    start = max(earlier) + 1 if earlier else 0
    cands = [r for r in rows[start:end] if r.get('kind') == 'section'
             and 'в том числе' not in str(r.get('label') or '').lower()]
    if not cands:
        # Страница-продолжение (ОДДС, стр. 2) начинается сразу с заголовка
        # раздела, без шапки: разбор таблицы принимает его за шапку, а
        # хвост названия («деятельности») — за заголовок другой графы
        row = next((r for r in rows[start:end] if r.get('kind') == 'header'
                    and _similar_title(_row_text(r), sec['title'])), None)
        if row is None:
            return 0
        _header_to_section(result, table, row)
        cands = [row]
    row = cands[0]
    read = row.get('label') or ''
    if norm_text(read) == norm_text(sec['title']):
        return 0
    if read and difflib.SequenceMatcher(None, norm_text(read), norm_text(sec['title'])).ratio() >= ПОХОЖЕ:
        return int(_set_label(result, table, row, sec['title'], 'form_label',
                              'заголовок раздела из справочника формы (%s)' % form['title']))
    why = ('заголовок раздела не распознан%s — текст подставлен из справочника формы, а не '
           'прочитан со скана' % (' (прочитано «%s»)' % read if read else ''))
    return int(_set_label(result, table, row, sec['title'], 'form_restored', why))


def _row_text(row):
    return ' '.join(c.get('text') or '' for c in sorted(row.get('cells') or [], key=lambda c: c['column'])).strip()


def _similar_title(read, title):
    return bool(read) and difflib.SequenceMatcher(None, norm_text(read), norm_text(title)).ratio() >= ПОХОЖЕ


def _header_to_section(result, table, row):
    """Ряд «шапки» — на деле заголовок раздела: одна ячейка названия во всю строку."""
    col = table.get('label_column', 0)
    cells = sorted(row.get('cells') or [], key=lambda c: c['column'])
    keep = next((c for c in cells if c['column'] == col), None)
    rest = [c for c in cells if c is not keep]
    if keep is None:
        return
    boxes = [c['bbox'] for c in cells if c.get('bbox')]
    if boxes:
        x0, y0 = min(b['x'] for b in boxes), min(b['y'] for b in boxes)
        x1, y1 = max(b['x'] + b['w'] for b in boxes), max(b['y'] + b['h'] for b in boxes)
        keep['bbox'] = {'x': x0, 'y': y0, 'w': x1 - x0, 'h': y1 - y0}
    keep['text'] = _row_text(row)
    row['cells'] = [keep]
    row['kind'] = 'section'
    row['label'] = keep['text']
    # хвост названия не был заголовком графы
    for c in table.get('columns') or []:
        if any(c.get('index') == r['column'] and c.get('header') == r.get('text') for r in rest):
            c['header'] = None
    page = next((p for p in result.get('pages') or [] if p.get('number') == table.get('page')), {})
    gone = [{'row': row['index'], 'column': r['column']} for r in rest]
    if page.get('segments') is not None:
        page['segments'] = [sg for sg in page['segments'] if sg.get('table_cell') not in gone]
        seg = next((sg for sg in page['segments'] if sg.get('table_cell') == {'row': row['index'], 'column': col}), None)
        if seg is not None:
            seg['text'] = keep['text']
            seg['bbox'] = dict(keep['bbox'])
    # строки текста страницы — так же: блок хвоста убираем, блок названия
    # растягиваем (block_ids связывает блок строки с сегментом по рамке)
    here = {'row': row['index'], 'column': col}
    for line in page.get('lines') or []:
        blocks = line.get('blocks') or []
        moved = [b for b in blocks if b.get('table_cell') in gone]
        if not moved:
            continue
        line['blocks'] = [b for b in blocks if b.get('table_cell') not in gone]
        for b in line['blocks']:
            if b.get('table_cell') == here:
                b['text'] = keep['text']
                b['bbox'] = dict(keep['bbox'])
                b['words'] = (b.get('words') or []) + [w for m in moved for w in m.get('words') or []]
        line['text'] = ' '.join(b.get('text', '') for b in line['blocks'])
