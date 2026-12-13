"""
Весь текст страницы и таблица бланка: строки, графы, ячейки и связь
значения с названием показателя и заголовком графы.

Фрагмент построен по странице баланса ментора (раздел III): те же графы,
коды и значения, шапка в две строки, ряд номеров граф «1 2 3 4».
"""
import unittest

from tests.helpers import ROOT  # noqa: F401  (настраивает пути)
from parser_service import result_schema, structure

H = 28
COLS = [10, 400, 470, 640, 900]                       # подписи | код | 2026 | 2025
ROWS = [100, 160, 190, 220, 250, 280, 310, 340, 370, 400]


def words(text, x, y):
    out, cursor = [], x
    for w in text.split():
        out.append({'text': w, 'left': cursor, 'top': y, 'width': len(w) * 11, 'height': H,
                    'confidence': 90})
        cursor += (len(w) + 1) * 11
    return out


def row(r, *cells):
    """Слова в ряду r: (графа, текст)."""
    y = ROWS[r] + 1
    out = []
    for c, text in cells:
        out += words(text, COLS[c] + 5, y)
    return out


BLOCKS = (
    words('Собственный капитал и обязательства', 15, 105)
    + words('Код', 405, 105) + words('строки', 405, 130)
    + words('На 30 июня', 475, 105) + words('2026 г.', 475, 130)
    + words('На 31 декабря 2025 г.', 645, 105)
    + row(1, (0, '1'), (1, '2'), (2, '3'), (3, '4'))
    + row(2, (0, 'III. СОБСТВЕННЫЙ КАПИТАЛ'))
    + row(3, (0, 'Уставный капитал'), (1, '410'), (2, '93'), (3, '93'))
    + row(4, (0, 'Неоплаченная часть уставного капитала'), (1, '420'), (2, '-'), (3, '-'))
    + row(5, (0, 'Резервный капитал'), (1, '440'), (2, '82'), (3, '82'))
    + row(6, (0, 'Нераспределенная прибыль'), (1, '460'), (2, '3 326'), (3, '(171)'))
    + row(7, (0, 'ИТОГО по разделу III'), (1, '490'), (2, '4 910'), (3, '3 511'))
    + row(8, (0, 'БАЛАНС'), (1, '700'), (2, '34 759'), (3, '29 198'))
    + [{'text': 'ee', 'left': COLS[3] + 150, 'top': ROWS[4] + 3, 'width': 20, 'height': 20}]
    + words('Руководитель Иванов И.И.', 20, 430)          # под таблицей, вне сетки
)
GRID = {'rows': ROWS, 'cols': COLS}


class TableTest(unittest.TestCase):
    def setUp(self):
        self.table = structure.page_table(BLOCKS, GRID, page=2)
        self.rows = {r['code']: r for r in self.table['rows'] if r['code']}

    def test_columns_with_headers_and_roles(self):
        cols = self.table['columns']
        self.assertEqual([c['role'] for c in cols], ['label', 'code', 'value', 'value'])
        self.assertEqual(cols[1]['header'], 'Код строки')
        self.assertEqual(cols[2]['header'], 'На 30 июня 2026 г.')
        self.assertEqual(cols[2]['period'], '2026')
        self.assertEqual(cols[3]['period'], '2025')
        self.assertEqual([c['number'] for c in cols], ['1', '2', '3', '4'])

    def test_rows_with_label_code_and_kind(self):
        kinds = [(r['kind'], r['label']) for r in self.table['rows']]
        self.assertIn(('header', 'Собственный капитал и обязательства'), kinds)
        self.assertIn(('section', 'III. СОБСТВЕННЫЙ КАПИТАЛ'), kinds)
        self.assertEqual(self.rows['410']['label'], 'Уставный капитал')
        self.assertEqual(self.rows['410']['kind'], 'item')
        self.assertEqual(self.rows['490']['kind'], 'total')
        self.assertEqual(self.rows['700']['kind'], 'total')

    def test_cells_keep_text_value_and_coordinates(self):
        cells = {c['column']: c for c in self.rows['460']['cells']}
        self.assertEqual(cells[0]['text'], 'Нераспределенная прибыль')     # весь текст строки
        self.assertEqual(cells[1]['text'], '460')
        self.assertEqual(cells[2]['value'], 3326)
        self.assertEqual(cells[3]['value'], -171)                          # скобки — минус
        self.assertEqual(cells[2]['bbox']['x'], COLS[2] + 5)
        dash = {c['column']: c for c in self.rows['420']['cells']}[2]
        self.assertTrue(dash['empty'])
        self.assertIsNone(dash['value'])

    def test_line_scraps_in_number_columns_are_dropped(self):
        cells = {c['column']: c['text'] for c in self.rows['420']['cells']}
        self.assertEqual(cells[3], '-')                                    # «ee» не приклеилось

    def test_details_table_above_is_not_header(self):
        """Реквизиты над таблицей («Организация …») — не шапка графы подписей."""
        # Как на балансе ментора: адрес заканчивается в графе значений
        # («…, д.7, пом.219»), а таблица дат стоит прямо над шапкой
        blocks = (BLOCKS + words('Адрес', 15, 15) + words('д.7, пом.219', COLS[2] + 5, 15)
                  + words('Дата принятия', COLS[2] + 5, 45))
        table = structure.page_table(blocks, {'rows': [10, 40, 70] + ROWS, 'cols': COLS}, page=1)
        headers = [c['header'] for c in table['columns']]
        self.assertEqual(headers, ['Собственный капитал и обязательства', 'Код строки',
                                   'На 30 июня 2026 г.', 'На 31 декабря 2025 г.'])
        kinds = {r['label']: r['kind'] for r in table['rows']}
        self.assertEqual(kinds['Адрес'], 'other')

    def test_numbering_row_read_badly(self):
        """«1 2 3 4» с потерянными номерами и «I» вместо единицы — всё равно номера граф."""
        self.assertTrue(structure._column_numbering(['1 I', '', '', '4']))
        self.assertFalse(structure._column_numbering(['Активы', 'Код', '', '']))

    def test_no_table_without_grid(self):
        self.assertIsNone(structure.page_table(BLOCKS, None, page=1))

    def test_all_text_as_lines(self):
        lines = [l['text'] for l in structure.page_lines(BLOCKS)]
        self.assertIn('Руководитель Иванов И.И.', lines)                 # и то, что вне таблицы
        self.assertIn('Уставный капитал 410 93 93', lines)


class FieldLinkTest(unittest.TestCase):
    """Поле-значение знает свою строку и графу."""

    def test_field_linked_to_row_and_column(self):
        value = next(b for b in BLOCKS if b['text'] == '93' and b['left'] < COLS[3])
        record = {'_page': 1, 'extra_fields': {'Уставный капитал (2026)': '93'},
                  '_rule_fields': ['Уставный капитал (2026)']}
        mapping = {'extra::Уставный капитал (2026)': [value]}
        page = {'page': 1, 'img_width': 900, 'img_height': 500, 'blocks': BLOCKS, 'grid': GRID}
        result = result_schema.build_result('a' * 32, 'баланс.pdf', [record], [mapping], [page],
                                            {1: '/img'}, engine={})
        self.assertEqual(result['schema_version'], '1.3')
        self.assertEqual(len(result['tables']), 1)
        field = result['documents'][0]['fields'][0]
        link = field['table_cell']
        self.assertEqual(link['row_label'], 'Уставный капитал')
        self.assertEqual(link['row_code'], '410')
        self.assertEqual(link['column_header'], 'На 30 июня 2026 г.')
        self.assertEqual(link['period'], '2026')
        self.assertIn('Уставный капитал 410 93 93', result['pages'][0]['text'])


class TableLinesTest(unittest.TestCase):
    """Строки текста в таблице: блоки подпись | код | значения, место и подпись значения."""

    def setUp(self):
        blocks = [dict(b) for b in BLOCKS]
        # «82» за 2026 год сдвинуто вниз, как «7» в строке 480 у ментора
        self.shifted = next(b for b in blocks if b['text'] == '82' and b['left'] < COLS[3])
        self.shifted['top'] += 12
        record = {'_page': 1, 'extra_fields': {'Резервный капитал (2026)': '82'}}
        mapping = {'extra::Резервный капитал (2026)': [self.shifted]}
        page = {'page': 1, 'img_width': 900, 'img_height': 500, 'blocks': blocks, 'grid': GRID}
        self.result = result_schema.build_result('a' * 32, 'баланс.pdf', [record], [mapping],
                                                 [page], {1: '/img'}, engine={})
        self.lines = self.result['pages'][0]['lines']

    def test_table_row_is_one_line_even_if_value_shifted(self):
        line = next(l for l in self.lines if l['text'].startswith('Резервный капитал'))
        self.assertEqual([(b['role'], b['text']) for b in line['blocks']],
                         [('label', 'Резервный капитал'), ('code', '440'),
                          ('value', '82'), ('value', '82')])
        self.assertEqual(line['blocks'][2]['fields'], ['extra::Резервный капитал (2026)'])
        self.assertEqual(line['blocks'][3]['fields'], [])        # не стало полем — но значение
        self.assertEqual(line['blocks'][2]['table_cell'], {'row': 5, 'column': 2})

    def test_place_label_is_row_name_with_its_box(self):
        field = self.result['documents'][0]['fields'][0]
        place = field['places'][0]
        self.assertEqual(place['bbox']['y'], self.shifted['top'])
        self.assertEqual(place['label']['text'], 'Резервный капитал')
        self.assertEqual(place['label']['bbox']['x'], COLS[0] + 5)

    def test_header_and_section_rows_are_text(self):
        roles = {l['text']: [b['role'] for b in l['blocks']] for l in self.lines}
        self.assertEqual(roles['III. СОБСТВЕННЫЙ КАПИТАЛ'], ['text'])


class SegmentsTest(unittest.TestCase):
    """Весь текст страницы блоками: значения, ячейки таблицы, фразы."""

    def setUp(self):
        value = next(b for b in BLOCKS if b['text'] == '93' and b['left'] < COLS[3])
        record = {'_page': 1, 'extra_fields': {'Уставный капитал (2026)': '93'}}
        mapping = {'extra::Уставный капитал (2026)': [value]}
        page = {'page': 1, 'img_width': 900, 'img_height': 500, 'blocks': BLOCKS, 'grid': GRID}
        self.result = result_schema.build_result('a' * 32, 'баланс.pdf', [record], [mapping],
                                                 [page], {1: '/img'}, engine={})
        self.segments = self.result['pages'][0]['segments']

    def by_text(self, text):
        return [s for s in self.segments if s['text'] == text]

    def test_value_is_a_field_block_linked_to_row_and_column(self):
        field = [s for s in self.segments if s['kind'] == 'field']
        self.assertEqual(len(field), 1)
        self.assertEqual(field[0]['field'], 'extra::Уставный капитал (2026)')
        self.assertEqual(field[0]['table_cell']['row_code'], '410')

    def test_value_not_duplicated_as_cell(self):
        # «93» за 2026 — только блок поля; «93» за 2025 — ячейка таблицы
        kinds = sorted(s['kind'] for s in self.by_text('93'))
        self.assertEqual(kinds, ['cell', 'field'])

    def test_table_text_is_cells_with_row_and_column(self):
        label = self.by_text('Уставный капитал')[0]
        self.assertEqual(label['kind'], 'cell')
        self.assertEqual(label['table_cell']['column'], 0)
        header = self.by_text('На 30 июня 2026 г.')[0]
        self.assertEqual(header['kind'], 'cell')
        self.assertIn(self.by_text('III. СОБСТВЕННЫЙ КАПИТАЛ')[0]['kind'], ('cell',))

    def test_text_outside_table_is_phrases(self):
        phrase = self.by_text('Руководитель Иванов И.И.')
        self.assertEqual(len(phrase), 1)
        self.assertEqual(phrase[0]['kind'], 'text')

    def test_scraps_inside_table_are_not_blocks(self):
        self.assertEqual(self.by_text('ee'), [])

    def test_stamp_and_signature_noise_is_not_text(self):
        noisy = BLOCKS + [
            {'text': 'Ae', 'left': 300, 'top': 420, 'width': 400, 'height': 250, 'confidence': 38},
            {'text': 'Fee', 'left': 150, 'top': 440, 'width': 60, 'height': 28, 'confidence': 9},
            {'text': '7', 'left': 700, 'top': 440, 'width': 12, 'height': 28, 'confidence': 12},
        ]
        texts = [l['text'] for l in structure.page_lines(noisy)]
        self.assertFalse(any('Ae' in t or 'Fee' in t for t in texts))
        self.assertTrue(any(t.endswith('7') for t in texts))      # цифру не выбрасываем

    def test_ids_are_sequential(self):
        self.assertEqual([s['id'] for s in self.segments], list(range(len(self.segments))))


if __name__ == '__main__':
    unittest.main()
