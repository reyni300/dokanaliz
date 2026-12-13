"""
Правки слов OCR перед разбором структуры и текст вокруг таблицы:

  • scan_boxes — рамка слова, слипшаяся с линейкой, подрезается по чернилам
    («Нематериальные» высотой 6 пикселей, «49» высотой 77);
  • roman — номера разделов, прочитанные русскими буквами («Ш», «ТУ»);
  • structure — реквизиты над таблицей и подписи под ней идут текстом, а не
    клетками графы чисел («Некрасов Ю.А.» пропадал).
"""
import unittest

import cv2
import numpy as np

from tests.helpers import ROOT  # noqa: F401  (настраивает пути)
from parser_service import roman, scan_boxes, structure

H, W = 3508, 2480
COLS = [100, 1200, 1400, 1900, 2380]
ROWS = [1000, 1060, 1120, 1180]


def word(text, x, y, w, h, conf=95):
    return {'text': text, 'left': x, 'top': y, 'width': w, 'height': h, 'confidence': conf}


class TightenTest(unittest.TestCase):
    def setUp(self):
        self.img = np.full((H, W, 3), 255, np.uint8)
        for x in COLS:
            cv2.line(self.img, (x, ROWS[0]), (x, ROWS[-1]), (0, 0, 0), 3)
        for y in ROWS:
            cv2.line(self.img, (COLS[0], y), (COLS[-1], y), (0, 0, 0), 3)
        cv2.putText(self.img, 'Intangible', (120, 1100), cv2.FONT_HERSHEY_COMPLEX, 1.3, (0, 0, 0), 2)
        cv2.putText(self.img, '49', (1820, 1100), cv2.FONT_HERSHEY_COMPLEX, 1.3, (0, 0, 0), 2)
        self.grid = {'rows': ROWS, 'cols': COLS}

    def blocks(self):
        return [word('Нематериальные', 118, 1115, 230, 6),       # только линия под словом
                word('49', 1815, 1062, 50, 77, conf=83),         # слово вместе с линейкой
                word('110', 1250, 1010, 60, 33), word('Основные', 120, 1012, 170, 33),
                word('средства', 300, 1012, 170, 33), word('323', 2300, 1012, 60, 33)]

    def test_boxes_cut_to_ink(self):
        blocks = self.blocks()
        self.assertEqual(scan_boxes.tighten(blocks, self.grid, self.img), 2)
        label, number = blocks[0], blocks[1]
        self.assertTrue(1070 <= label['top'] <= 1080 and 25 <= label['height'] <= 40, label)
        self.assertEqual(label['ocr_box']['h'], 6)
        self.assertTrue(1070 <= number['top'] <= 1080 and 25 <= number['height'] <= 40, number)
        self.assertEqual(blocks[2]['height'], 33)                 # нормальные рамки не трогаем

    def test_word_is_kept_in_table(self):
        blocks = self.blocks()
        scan_boxes.tighten(blocks, self.grid, self.img)
        kept = [b['text'] for b in structure.text_words(blocks, min_conf=None)]
        self.assertIn('Нематериальные', kept)
        self.assertIn('49', kept)

    def test_unsure_scrap_untouched(self):
        blocks = [word('ee', 120, 1115, 130, 1, conf=17)] + self.blocks()[2:]
        self.assertEqual(scan_boxes.tighten(blocks, self.grid, self.img), 0)


class RomanTest(unittest.TestCase):
    def line(self, *texts, y=500):
        out, x = [], 100
        for t in texts:
            out.append(word(t, x, y, 20 * len(t) + 10, 34))
            x += 20 * len(t) + 40
        return out

    def fixed(self, blocks):
        roman.fix_blocks(blocks)
        return [b['text'] for b in blocks]

    def test_total_by_row_code(self):
        self.assertEqual(self.fixed(self.line('ИТОГО', 'по', 'разделу', 'Ш', '490', '4 159')),
                         ['ИТОГО', 'по', 'разделу', 'III', '490', '4 159'])
        self.assertEqual(self.fixed(self.line('ИТОГО', 'no', 'разделу', 'ТУ', '590')),
                         ['ИТОГО', 'по', 'разделу', 'IV', '590'])

    def test_section_by_title(self):
        # «II.» прочитано как «|1.» — по похожести это I, по названию — II
        blocks = self.line('|1.', 'КРАТКОСРОЧНЫЕ', 'АКТИВЫ')
        self.assertEqual(self.fixed(blocks)[0], 'II.')
        self.assertEqual(blocks[0]['ocr_text'], '|1.')
        self.assertEqual(self.fixed(self.line('ШП.', 'СОБСТВЕННЫЙ', 'КАПИТАЛ'))[0], 'III.')
        self.assertEqual(self.fixed(self.line('У.', 'КРАТКОСРОЧНЫЕ', 'ОБЯЗАТЕЛЬСТВА'))[0], 'V.')

    def test_ordinary_words_untouched(self):
        texts = ['Уставный', 'капитал', '410', '93', 'И', 'прочие']
        self.assertEqual(self.fixed(self.line(*texts)), texts)


class AroundTableTest(unittest.TestCase):
    """Подписи под таблицей попадают в разлиновку (ряд «other»), но это текст."""

    def test_signatures_are_text(self):
        grid = {'rows': [100, 160, 220, 280, 340, 420], 'cols': COLS}
        blocks = []
        for i, code in enumerate(['410', '420', '430', '440']):
            y = 110 + 60 * i
            blocks += [word('Показатель', 120, y, 200, 33), word(code, 1250, y, 60, 33),
                       word(str(90 + i), 1820, y, 40, 33)]
        blocks += [word('Руководитель', 120, 360, 260, 40),
                   word('Некрасов', 1450, 360, 180, 40), word('Ю.А.', 1645, 360, 80, 40)]
        table = structure.page_table(blocks, grid, 2)
        other = next(r for r in table['rows'] if r['kind'] == 'other')
        self.assertIn('Некрасов Ю.А.', [c['text'] for c in other['cells']])   # не выброшено как «не число»
        texts = [s['text'] for s in structure.page_segments(blocks, table, [])]
        self.assertIn('Руководитель', texts)
        self.assertIn('Некрасов Ю.А.', texts)                     # отдельной фразой, не клеткой


if __name__ == '__main__':
    unittest.main()


class NumberJunkTest(unittest.TestCase):
    """Мусорный знак с края числа счищается, только если число в клетке одно."""
    GRID = {'rows': [100, 160, 220], 'cols': [100, 1200, 1400, 1900, 2380]}

    def test_alone_in_cell(self):
        from parser_service import number_words
        blocks = [word('1,', 1850, 110, 20, 33), word('673]', 1800, 170, 60, 33),
                  word('(4 787):', 2300, 110, 70, 33)]
        self.assertEqual(number_words.clean_blocks(blocks, self.GRID), 3)
        self.assertEqual([b['text'] for b in blocks], ['1', '673', '(4 787)'])
        self.assertEqual(blocks[0]['ocr_text'], '1,')

    def test_text_untouched(self):
        from parser_service import number_words
        # «211440, ул.Кирова» — запятая в тексте; вне сетки (чек) — ничего не трогаем
        blocks = [word('211440,', 120, 110, 120, 33), word('ул.Кирова,3,', 260, 110, 200, 33)]
        self.assertEqual(number_words.clean_blocks(blocks, self.GRID), 0)
        self.assertEqual(number_words.clean_blocks([word('5,', 10, 10, 20, 20)], None), 0)


class RowCodesTest(unittest.TestCase):
    """Код строки с ошибкой в одной цифре — по бланку и порядку кодов."""

    def cells(self, *codes):
        return [[word(c, 1250, 100 + 60 * i, 60, 33)] for i, c in enumerate(codes)]

    def test_unknown_and_out_of_order(self):
        cells = self.cells('610', '620', '630', '670', '690', '790')       # «700» прочитано как «790»
        self.assertEqual(structure.fix_row_codes(cells), 1)
        self.assertEqual(cells[-1][0]['text'], '700')
        self.assertEqual(cells[-1][0]['ocr_text'], '790')
        cells = self.cells('460', '470', '480', '490', '210', '520', '530')  # «510» как «210»
        structure.fix_row_codes(cells)
        self.assertEqual(cells[4][0]['text'], '510')

    def test_other_form_untouched(self):
        # коды не из справочника форм — другая форма, не трогаем
        cells = self.cells('311', '312', '313', '314', '321', '322', '790')
        self.assertEqual(structure.fix_row_codes(cells), 0)

    def test_ambiguous_untouched(self):
        cells = self.cells('110', '120', '130', '199', '210')   # между 130 и 210 — только 190
        structure.fix_row_codes(cells)
        self.assertEqual(cells[3][0]['text'], '190')
        cells = self.cells('110', '120', '130', '135', '160')   # 131, 132 или 133 — не угадываем
        structure.fix_row_codes(cells)
        self.assertEqual(cells[3][0]['text'], '135')
