"""
Отчёт о движении денежных средств (форма 4): форма по кодам, названия строк
и заголовки разделов по справочнику, коды строк по бланку.
"""
import unittest

from tests.helpers import ROOT  # noqa: F401  (настраивает пути)
from parser_service import changes, form_rules, structure

COLS = [100, 1200, 1400, 1900, 2380]


def word(text, x, y, w=60, h=33, conf=95):
    return {'text': text, 'left': x, 'top': y, 'width': w, 'height': h, 'confidence': conf}


def put(blocks, y, label, code=None, value=None):
    x = 120
    for w in label.split():                     # 13 px на букву: длинное название влезает в графу
        blocks.append(word(w, x, y, 13 * len(w)))
        x += 13 * len(w) + 10
    if code:
        blocks.append(word(code, 1250, y))
    if value:
        blocks.append(word(value, 1800, y))


def cash_flow_page():
    """Заголовок раздела под кляксой («С»), строки 020–040 с ошибками в названиях, 120/130 с датами."""
    data = [('С', None, None),
            ('Поступило денежных средств - всего', '020', '1 512'),
            ('в том числе:', None, None),
            ('от покупателей продукции, товаров, заказчиков работ, услуг', '021', '1 400'),
            ('от покупателей материалов и других запасов', '022', '-'),
            ('роялти', '023', '-'),
            ('прочие поступлепия', '024', '112'),
            ('Направлено денежных средств - всего', '030', '(1 300)'),
            ('на оплату труда', '032', '(500)'),
            ('Результат движения денежных средств по текущей деятельноcти', '040', '212'),
            ('Остаток денежных средств и эквивалентов денежных средств на 31.12.2025', '120', '50'),
            ('Остаток деиежных средств и зквивалентов', '130', '262')]
    rows = [100 + 60 * i for i in range(len(data) + 1)]
    grid = {'rows': rows, 'cols': COLS}
    blocks = []
    for i, (label, code, value) in enumerate(data):
        put(blocks, rows[i] + 12, label, code, value)
    return blocks, grid


def build(blocks, grid):
    table = structure.page_table(blocks, grid, 1)
    table['index'] = 0
    lines, segs = structure.page_text(blocks, table, [])
    return {'tables': [table], 'pages': [{'number': 1, 'table_grid': grid, 'segments': segs, 'lines': lines}],
            'documents': [{'page': 1, 'document_type': 'документ'}], 'layers': []}


class CashFlowTest(unittest.TestCase):
    def test_detect_form(self):
        self.assertEqual(form_rules.detect_form(['020', '021', '024', '030', '031', '040']), 'cash_flow')
        # отчёт о прибылях не путается с ОДДС: коды 020–090 общие, решают 010 и 101–122
        self.assertEqual(form_rules.detect_form(['010', '020', '030', '090', '100', '101', '102']),
                         'profit_loss')

    def test_labels_sections_and_type(self):
        res = build(*cash_flow_page())
        form_rules.apply(res)
        rows = res['tables'][0]['rows']
        labels = {r.get('code'): r.get('label') for r in rows if r.get('code')}
        self.assertEqual(labels['024'], 'прочие поступления')
        # «в том числе:» отдельной строкой выше — в названии 021 его нет
        self.assertEqual(labels['021'], 'от покупателей продукции, товаров, заказчиков работ, услуг')
        self.assertEqual(labels['040'], 'Результат движения денежных средств по текущей деятельности')
        # дата — из прочитанного; не прочитана — название не трогаем
        self.assertEqual(labels['120'],
                         'Остаток денежных средств и эквивалентов денежных средств на 31.12.2025')
        self.assertEqual(labels['130'], 'Остаток деиежных средств и зквивалентов')
        sections = [r['label'] for r in rows if r['kind'] == 'section']
        self.assertIn('Движение денежных средств по текущей деятельности', sections)
        self.assertIn('в том числе:', sections)                  # «в том числе» не трогаем
        self.assertEqual(res['documents'][0]['document_type'], 'Отчет о движении денежных средств')
        self.assertEqual(res['documents'][0]['document_type_source'], 'form')

    def test_equity_statement_is_not_cash_flow(self):
        # отчёт об изменении собственного капитала: коды 051–066 общие с ОДДС,
        # но 010, 056–059, 065, 066 в ОДДС нет — формы не знаем, ничего не трогаем
        codes = ['010', '020', '030', '040', '050', '051', '052', '053', '054', '055', '056', '057',
                 '058', '059', '060', '061', '062', '063', '064', '065', '066']
        self.assertIsNone(form_rules.detect_form(codes))
        self.assertIsNone(form_rules.detect_form(['067', '068', '069', '070', '080', '090', '100', '120', '130',
                                                  '140', '150', '151', '153', '154', '155', '156', '157']))

    def test_continuation_page_heading(self):
        # стр. 2 ОДДС начинается с заголовка раздела — без шапки таблицы
        data = [('Движение денежных средств но финансовой', None, None),
                ('Поступило денежных средств - всего', '080', '994'),
                ('в том числе:', None, None),
                ('кредиты и займы', '081', '694'),
                ('от выпуска акций', '082', '-'),
                ('вклады собственника имущества (учредителей, участников)', '083', '300'),
                ('прочие поступления', '084', None),
                ('Направлено денежных средств - всего', '090', '(746)')]
        rows = [100 + 60 * i for i in range(len(data) + 1)]
        grid = {'rows': rows, 'cols': COLS}
        blocks = []
        for i, (label, code, value) in enumerate(data):
            put(blocks, rows[i] + 12, label, code, value)
        blocks.append(word('деятельности', 1250, rows[0] + 12, 200))     # хвост названия в графе кода
        res = build(blocks, grid)
        self.assertEqual(res['tables'][0]['rows'][0]['kind'], 'header')  # так видит разбор таблицы
        form_rules.apply(res)
        head = res['tables'][0]['rows'][0]
        self.assertEqual((head['kind'], head['label']),
                         ('section', 'Движение денежных средств по финансовой деятельности'))
        self.assertEqual(len(head['cells']), 1)
        self.assertEqual(head['cells'][0]['bbox']['x'] + head['cells'][0]['bbox']['w'], 1250 + 200)
        texts = [sg['text'] for sg in res['pages'][0]['segments']]
        self.assertNotIn('деятельности', texts)

    def test_journal(self):
        res = build(*cash_flow_page())
        form_rules.apply(res)
        ch = changes.collect(res, [])
        by = {it['after']: it for it in ch['items']}
        self.assertEqual(by['прочие поступления']['where'], 'строка 024, название')
        restored = by['Движение денежных средств по текущей деятельности']
        self.assertTrue(restored['restored'])

    def test_including_in_same_cell(self):
        # «в том числе:» в одной клетке с названием (Новополоцкбыт) — остаётся
        data = [('Движение денежных средств по текущей деятельности', None, None),
                ('Поступило денежных средств - всего', '020', '6 319'),
                ('в том числе: от покупателей продукции, товаров, заказчиков работ, услуг', '021', '6 213'),
                ('от покупателей материалов и других запасов', '022', '-'),
                ('роялти', '023', '-'), ('прочие поступления', '024', '106'),
                ('Направлено денежных средств - всего', '030', '(5 976)'),
                ('в TOM чиеле: на приобретение запасов, работ, услуг', '031', '(3 376)')]
        rows = [100 + 60 * i for i in range(len(data) + 1)]
        blocks = []
        for i, (label, code, value) in enumerate(data):
            put(blocks, rows[i] + 12, label, code, value)
        res = build(blocks, {'rows': rows, 'cols': COLS})
        form_rules.apply(res)
        labels = {r.get('code'): r.get('label') for r in res['tables'][0]['rows'] if r.get('code')}
        self.assertEqual(labels['021'], 'в том числе: от покупателей продукции, товаров, заказчиков работ, услуг')
        self.assertEqual(labels['031'], 'в том числе: на приобретение запасов, работ, услуг')

    def test_with_date(self):
        tpl = 'Остаток денежных средств на {дата}'
        self.assertEqual(form_rules._with_date(tpl, 'Остаток на 1 . 1 . 2026'), 'Остаток денежных средств на 01.01.2026')
        self.assertEqual(form_rules._with_date(tpl, 'на 31 декабря 2025 г.'),
                         'Остаток денежных средств на 31 декабря 2025 г.')
        self.assertEqual(form_rules._with_date(tpl, 'на 31.12.2023 г.'), 'Остаток денежных средств на 31.12.2023 г.')
        self.assertIsNone(form_rules._with_date(tpl, 'Остаток на начало'))
        self.assertEqual(form_rules._with_date('Запасы', ''), 'Запасы')


class RowCodesTest(unittest.TestCase):
    def codes(self, texts):
        cells = [[{'text': t}] for t in texts]
        structure.fix_row_codes(cells)
        return [c[0]['text'] for c in cells]

    def test_cash_flow_codes(self):
        # «081» между 030 и 032: код в бланке есть, но стоять здесь не может —
        # по одной цифре между соседями подходит только 031
        self.assertEqual(self.codes(['020', '021', '022', '023', '024', '030', '081', '032', '033', '034', '040']),
                         ['020', '021', '022', '023', '024', '030', '031', '032', '033', '034', '040'])

    def test_balance_ignores_cash_flow_codes(self):
        # на странице баланса «200» — не код отчёта о прибылях, а ошибка: между 190 и 211 — 210
        self.assertEqual(self.codes(['110', '120', '130', '140', '150', '160', '170', '180', '190', '200', '211', '212']),
                         ['110', '120', '130', '140', '150', '160', '170', '180', '190', '210', '211', '212'])


if __name__ == '__main__':
    unittest.main()
