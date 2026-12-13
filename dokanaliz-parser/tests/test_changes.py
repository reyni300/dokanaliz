"""
Журнал правок (changes.py) и справочник форм (form_rules.py).
"""
import unittest

from tests.helpers import ROOT  # noqa: F401  (настраивает пути)
from parser_service import changes, form_rules, number_words, roman, structure, truth

COLS = [100, 1200, 1400, 1900, 2380]


def word(text, x, y, w=60, h=33, conf=95):
    return {'text': text, 'left': x, 'top': y, 'width': w, 'height': h, 'confidence': conf}


def balance_page():
    """Стр. 1 баланса: раздел I (заголовок — мусор «С»), строки 110–190, раздел II, строка 210."""
    rows = [100 + 60 * i for i in range(10)]
    grid = {'rows': rows, 'cols': COLS}
    blocks = [word('С', 120, 110, 30, 20)]                              # «I. ДОЛГОСРОЧНЫЕ АКТИВЫ» под кляксой
    data = [('110', 'Основные средства', '1 169'), ('120', 'активы', '57'),
            ('130', 'Доходные вложения в материальные активы', '-'), ('190', 'итог О по разделу Т', '1 226')]
    for i, (code, label, value) in enumerate(data, start=1):
        y = rows[i] + 12
        x = 120
        for w in label.split():
            blocks.append(word(w, x, y, 18 * len(w)))
            x += 18 * len(w) + 14
        blocks += [word(code, 1250, y), word(value, 1800, y)]
    blocks.append(word('II.', 120, rows[5] + 12, 40))
    blocks.append(word('КРАТКОСРОЧНЫЕ', 180, rows[5] + 12, 250))
    blocks.append(word('АКТИВЫ', 450, rows[5] + 12, 130))
    blocks += [word('Запасы', 120, rows[6] + 12, 120), word('210', 1250, rows[6] + 12), word('6', 1840, rows[6] + 12, 20)]
    blocks += [word('Прочие', 120, rows[7] + 12, 110), word('краткосрочные', 240, rows[7] + 12, 230),   # 280 — код только баланса
               word('активы', 480, rows[7] + 12, 110), word('280', 1250, rows[7] + 12)]
    return blocks, grid


def build(blocks, grid):
    table = structure.page_table(blocks, grid, 1)
    table['index'] = 0
    lines, segs = structure.page_text(blocks, table, [])
    return {'tables': [table], 'pages': [{'number': 1, 'table_grid': grid, 'segments': segs, 'lines': lines}],
            'layers': []}


class FormRulesTest(unittest.TestCase):
    def test_detect_form(self):
        self.assertEqual(form_rules.detect_form(['110', '120', '211', '290']), 'balance')
        self.assertEqual(form_rules.detect_form(['010', '020', '090']), 'profit_loss')
        # одни общие коды (вторая страница ОПиУ: 220–260) — продолжение прошлой формы
        self.assertEqual(form_rules.detect_form(['220', '230', '240'], 'profit_loss'), 'profit_loss')

    def test_labels_and_sections(self):
        blocks, grid = balance_page()
        res = build(blocks, grid)
        form_rules.apply(res)
        labels = {r.get('code') or r['kind']: r.get('label') for r in res['tables'][0]['rows']}
        self.assertEqual(labels['120'], 'Нематериальные активы')          # «активы» — часть названия
        self.assertEqual(labels['190'], 'ИТОГО по разделу I')
        self.assertEqual(labels['110'], 'Основные средства')               # верное не трогаем
        sections = [r['label'] for r in res['tables'][0]['rows'] if r['kind'] == 'section']
        self.assertIn('I. ДОЛГОСРОЧНЫЕ АКТИВЫ', sections)                  # «С» — восстановлено
        self.assertIn('II. КРАТКОСРОЧНЫЕ АКТИВЫ', sections)
        # на листе — тоже
        texts = [s['text'] for s in res['pages'][0]['segments']]
        self.assertIn('Нематериальные активы', texts)
        restored = next(s for s in res['pages'][0]['segments'] if s['text'] == 'I. ДОЛГОСРОЧНЫЕ АКТИВЫ')
        self.assertTrue(restored['restored'])
        self.assertEqual(restored['bbox']['w'], COLS[1] - COLS[0])         # рамка — во всю клетку

    def test_other_text_untouched(self):
        # совсем другой текст — может быть бланк другого года: не заменяем
        self.assertFalse(form_rules._similar('Прочие активы долгосрочного характера', 'Основные средства'))
        self.assertTrue(form_rules._similar('активы', 'Нематериальные активы'))
        self.assertTrue(form_rules._similar('Дол госрочные финансовые вложения', 'Долгосрочные финансовые вложения'))


class ChangesTest(unittest.TestCase):
    def test_journal(self):
        blocks, grid = balance_page()
        blocks.append(word('Ш', 300, 900, 30))                     # вне таблицы: не номер раздела, не трогаем
        next(b for b in blocks if b['text'] == '6')['text'] = '6,'  # «6,» в клетке 210 — мусорная запятая
        number_words.clean_blocks(blocks, grid)
        res = build(blocks, grid)
        form_rules.apply(res)
        ch = changes.collect(res, [{'page': 1, 'blocks': blocks}])
        changes.attach(res, ch)
        by = {(it['rule'], it['after']): it for it in ch['items']}
        junk = by[('number_junk', '6')]
        self.assertEqual((junk['before'], junk['code'], junk['where']), ('6,', '210', 'строка 210, графа 3'))
        label = by[('form_label', 'Нематериальные активы')]
        self.assertEqual((label['before'], label['where'], label['restored']), ('активы', 'строка 120, название', False))
        restored = by[('form_restored', 'I. ДОЛГОСРОЧНЫЕ АКТИВЫ')]
        self.assertTrue(restored['restored'])
        self.assertIn('не прочитан со скана', restored['why'])
        self.assertEqual(restored['where'], 'заголовок раздела')
        # служебные пометки из результата убраны
        self.assertFalse(any('fixes' in c for r in res['tables'][0]['rows'] for c in r['cells']))
        layer = next(l for l in res['layers'] if l['id'] == 'changes')
        self.assertEqual(len(layer['items']), ch['count'])

    def test_fold_chain(self):
        # «-» -> «1» (перечитано) -> «-» (прочерк по скану): итог не изменился — правки нет;
        # «_ 3)» -> «(13)» -> «(13)» мусор: одна строка «было -> стало»
        base = {'page': 1, 'x': 0, 'y': 0, 'w': 1, 'h': 1, 'code': '420', 'label': '', 'restored': False}
        items = [dict(base, rule='reread_cell', title='t', before='-', after='1', why='a', row=4, column=2),
                 dict(base, rule='dash_digit', title='t', before='1', after='-', why='b', row=4, column=2),
                 dict(base, rule='reread_cell', title='t', before='_ 3)', after='(13)', why='c', row=5, column=3)]
        out = changes._fold(items)
        self.assertEqual([(it['before'], it['after']) for it in out], [('_ 3)', '(13)')])

    def test_accuracy_counts_form_labels(self):
        blocks, grid = balance_page()
        res = build(blocks, grid)
        form_rules.apply(res)
        data = {'tables': [{'page': 1, 'rows': [{'code': '120', 'label': 'Нематериальные активы', 'values': ['57', '']}]}]}
        acc = truth.compare(res, truth.validate(data))
        self.assertEqual(acc['labels_from_form'], 1)               # верно, но из справочника — видно отдельно


if __name__ == '__main__':
    unittest.main()
