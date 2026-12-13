"""
Одиночная цифра в широкой пустой ячейке («1» и «2» в строке 220 ОПУ, «3»
в «прочие запасы»): ни один режим Tesseract по всей ячейке её не видит,
поэтому она перечитывается отдельно — вырезом по чернилам.
"""
import unittest

import cv2
import numpy as np

from tests.helpers import ROOT  # noqa: F401  (настраивает пути)
from ocr.ocr_module import OCRModule

COLS = [89, 1267, 1422, 1897, 2371]
ROWS = [200, 281, 360, 440]


def table(text=None, specks=False):
    img = np.full((500, 2480), 255, np.uint8)
    for x in COLS[1:]:
        cv2.line(img, (x, 150), (x, 450), 0, 3)
    for y in ROWS:
        cv2.line(img, (80, y), (2380, y), 0, 3)
    if text:
        (w, _), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_COMPLEX, 1.3, 2)
        cv2.putText(img, text, (COLS[3] - 20 - w, 335), cv2.FONT_HERSHEY_COMPLEX, 1.3, 0, 2)
    if specks:
        for x, y in ((1500, 300), (1650, 320), (1800, 310)):
            img[y:y + 3, x:x + 3] = 0
    return img


class SingleDigitTest(unittest.TestCase):
    def setUp(self):
        self.ocr = OCRModule()
        self.grid = {'rows': ROWS, 'cols': COLS}

    def read(self, img):
        return [b['text'] for b in self.ocr._прочитать_ячейку(img, self.grid, 1, 2,
                                                              self.ocr.remove_table_lines(img))]

    def test_lone_digits(self):
        for digit in '1235':
            self.assertEqual(''.join(self.read(table(digit))), digit, digit)

    def test_cut_by_ink_reads_digit_in_page_coordinates(self):
        img = table('1')
        y0, x0 = ROWS[1] + self.ocr.ОТСТУП_ОТ_ЛИНЕЙКИ, COLS[2] + self.ocr.ОТСТУП_ОТ_ЛИНЕЙКИ
        кроп = img[y0:ROWS[2] - self.ocr.ОТСТУП_ОТ_ЛИНЕЙКИ, x0:COLS[3] - self.ocr.ОТСТУП_ОТ_ЛИНЕЙКИ]
        out = self.ocr._прочитать_одиночное(кроп, x0, y0, None, img)
        self.assertEqual([b['text'] for b in out], ['1'])
        self.assertGreater(out[0]['left'], COLS[3] - 80)          # рамка — у правого края ячейки

    def test_number_in_brackets(self):
        # Расход «(4)», «(13)»: с одними цифрами в списке знаков Tesseract видит
        # такое число с уверенностью 0, и клетка оставалась пустой
        for text in ('(4)', '(13)', '(124)'):
            self.assertEqual(''.join(self.read(table(text))), text, text)
        self.assertTrue(OCRModule._похоже_на_число('(3 404)'))
        self.assertFalse(OCRModule._похоже_на_число('(a)'))

    def test_specks_are_not_digits(self):
        self.assertEqual(self.read(table(specks=True)), [])
        self.assertEqual(self.read(table()), [])


class ShortPageTest(unittest.TestCase):
    """
    Вторая страница ОПУ: строки 200–250, в графах значений всего по два числа.
    Раньше такие графы не считались числовыми (меньше 4 чисел), ячейки не
    перечитывались, и «1» и «2» строки 220 пропадали.
    """
    COLS = [89, 1267, 1422, 1897, 2371]
    CODES = ['200', '210', '220', '230', '240', '250']
    VALUES = {'210': ('2489', '1185'), '220': ('1', '2'), '240': ('2490', '1187')}

    def page(self):
        rows = [100 + 80 * i for i in range(len(self.CODES) + 1)]
        img = np.full((rows[-1] + 60, 2480), 255, np.uint8)
        for x in self.COLS:
            cv2.line(img, (x, rows[0]), (x, rows[-1]), 0, 3)
        for y in rows:
            cv2.line(img, (self.COLS[0], y), (self.COLS[-1], y), 0, 3)
        blocks = []

        def put(text, right, y, block):
            (w, h), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_COMPLEX, 1.3, 2)
            cv2.putText(img, text, (right - w, y + 55), cv2.FONT_HERSHEY_COMPLEX, 1.3, 0, 2)
            if block:                     # общий проход по странице прочитал это число
                blocks.append({'text': text, 'left': right - w, 'top': y + 55 - h,
                               'width': w, 'height': h, 'confidence': 90})
        for i, code in enumerate(self.CODES):
            y = rows[i]
            put(code, self.COLS[2] - 40, y, True)
            for c, value in zip((3, 4), self.VALUES.get(code, ())):
                put(value, self.COLS[c] - 20, y, code != '220')   # «1» и «2» общий проход не видит
        return img, {'rows': rows, 'cols': self.COLS}, blocks

    def test_lone_values_on_short_page(self):
        ocr = OCRModule()
        img, grid, blocks = self.page()
        out = ocr.refine_number_cells(img, blocks, grid)
        row_220 = grid['rows'][2]
        found = sorted(b['text'] for b in out if row_220 < b['top'] < grid['rows'][3]
                       and b['left'] > self.COLS[2])
        self.assertEqual(found, ['1', '2'])
        self.assertIn('2489', [b['text'] for b in out])          # прочитанное общим проходом цело



class ColumnNumbersTest(unittest.TestCase):
    """
    Ряд номеров граф «1 | 2 | 3 | 4» над таблицей: одиночную цифру посреди
    широкой клетки общий проход не видит (в balans-1kv-2026 на второй
    странице пропали «2» и «3») — она дочитывается по клетке.
    """
    COLS = [89, 1267, 1422, 1897, 2371]
    CODES = ['410', '420', '430', '440', '450']

    def page(self):
        rows = [100 + 70 * i for i in range(len(self.CODES) + 2)]
        img = np.full((rows[-1] + 60, 2480), 255, np.uint8)
        for x in self.COLS:
            cv2.line(img, (x, rows[0]), (x, rows[-1]), 0, 3)
        for y in rows:
            cv2.line(img, (self.COLS[0], y), (self.COLS[-1], y), 0, 3)
        blocks = []

        def put(text, cx, y, block, right=False):
            (w, h), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_COMPLEX, 1.3, 2)
            x = cx - w if right else cx - w // 2
            cv2.putText(img, text, (x, y + 50), cv2.FONT_HERSHEY_COMPLEX, 1.3, 0, 2)
            if block:
                blocks.append({'text': text, 'left': x, 'top': y + 50 - h,
                               'width': w, 'height': h, 'confidence': 90})
        for c, n in enumerate('1234'):              # общий проход видит только «1» и «4»
            put(n, (self.COLS[c] + self.COLS[c + 1]) // 2, rows[0], n in '14')
        for i, code in enumerate(self.CODES):
            put(code, self.COLS[2] - 40, rows[i + 1], True, right=True)
            put(str(100 + i * 7), self.COLS[3] - 20, rows[i + 1], True, right=True)
        return img, {'rows': rows, 'cols': self.COLS}, blocks

    def test_numbers_of_columns(self):
        img, grid, blocks = self.page()
        out = OCRModule().refine_number_cells(img, blocks, grid)
        row = [b for b in out if grid['rows'][0] < b['top'] < grid['rows'][1]]
        self.assertEqual([b['text'] for b in sorted(row, key=lambda b: b['left'])], ['1', '2', '3', '4'])
        two = next(b for b in row if b['text'] == '2')
        self.assertTrue(self.COLS[1] < two['left'] < self.COLS[2])     # в своей клетке, в координатах листа


if __name__ == '__main__':
    unittest.main()
