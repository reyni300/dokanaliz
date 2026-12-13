"""
Прочерки по скану (parser_service/scan_dashes.py): пустая ячейка значения,
в которой на картинке короткая чёрточка, получает «-» с рамкой чернил.
"""
import copy
import os
import shutil
import tempfile
import unittest

import cv2

from tests.helpers import ROOT  # noqa: F401  (настраивает пути)
from parser_service import coverage, scan_dashes
from tests.test_coverage import COLS, ROWS, result, scan


def without_dash(res):
    """Разбор, где OCR прочерк строки 120 не увидел (так и было в balans-1kv-2026)."""
    res = copy.deepcopy(res)
    row = next(r for r in res['tables'][0]['rows'] if r['code'] == '120')
    row['cells'] = [c for c in row['cells'] if c['column'] != 3]
    return res


class FillTest(unittest.TestCase):
    def setUp(self):
        self.img = scan()
        self.grid = {'rows': ROWS, 'cols': COLS}

    def test_dash_from_scan(self):
        res = without_dash(result())
        table = res['tables'][0]
        self.assertEqual(scan_dashes.fill(table, self.grid, self.img), 1)
        row = next(r for r in table['rows'] if r['code'] == '120')
        cell = next(c for c in row['cells'] if c['column'] == 3)
        self.assertEqual((cell['text'], cell['empty'], cell['source']), ('-', True, 'scan'))
        # рамка — сама чёрточка (линия 2340..2355 на y=1120, толщина 4)
        b = cell['bbox']
        self.assertTrue(2330 <= b['x'] <= 2345 and 10 <= b['w'] <= 25, b)
        self.assertTrue(1110 <= b["y"] <= 1120 and b["h"] <= 8, b)
        self.assertEqual(cell['boxes'][0]['text'], '-')
        self.assertEqual([c['column'] for c in row['cells']], [0, 1, 2, 3])

    def test_unread_number_is_not_a_dash(self):
        # «2» в строке 140 не прочитано — это число, не прочерк: ячейку не трогаем
        res = result()
        row = next(r for r in res['tables'][0]['rows'] if r['code'] == '140')
        row['cells'] = row['cells'][:3]
        self.assertEqual(scan_dashes.fill(res['tables'][0], self.grid, self.img), 0)
        self.assertNotIn(3, [c['column'] for c in row['cells']])

    def test_dash_read_as_digit(self):
        # OCR прочитал прочерк строки 120 как «4» (так было в строке 430 balans-1kv-2026)
        res = result()
        row = next(r for r in res['tables'][0]['rows'] if r['code'] == '120')
        cell = next(c for c in row['cells'] if c['column'] == 3)
        cell.update(text='4', value=4)
        self.assertEqual(scan_dashes.fill(res['tables'][0], self.grid, self.img), 1)
        cell = next(c for c in row['cells'] if c['column'] == 3)
        self.assertEqual((cell['text'], cell['value'], cell['ocr_text']), ('-', None, '4'))

    def test_line_read_as_dash_removed(self):
        # OCR прочитал линейку под пустой клеткой как «—» (строка 550 Новополоцкбыта)
        res = result()
        row = next(r for r in res['tables'][0]['rows'] if r['code'] == '140')
        row['cells'] = row['cells'][:2] + [{'column': 2, 'text': '—', 'empty': True,
                                            'bbox': {'x': 1500, 'y': 1319, 'w': 40, 'h': 1},
                                            'boxes': [{'x': 1500, 'y': 1319, 'w': 40, 'h': 1}]}]
        img = scan()
        img[ROWS[3] + 5:ROWS[4] - 5, COLS[2] + 5:COLS[3] - 5] = 255      # клетка 140/графа 2 пустая
        img[ROWS[3] + 5:ROWS[4] - 5, COLS[3] + 5:COLS[4] - 5] = 255
        scan_dashes.fill(res['tables'][0], self.grid, img)
        self.assertNotIn(2, [c['column'] for c in row['cells']])

    def test_ocr_dash_gets_ink_box(self):
        res = result()
        row = next(r for r in res['tables'][0]['rows'] if r['code'] == '120')
        cell = next(c for c in row['cells'] if c['column'] == 3)
        cell.update(empty=True, bbox={'x': 2300, 'y': 1080, 'w': 40, 'h': 80},
                    boxes=[{'x': 2300, 'y': 1080, 'w': 40, 'h': 80, 'confidence': 91}])
        scan_dashes.fill(res['tables'][0], self.grid, self.img)
        self.assertLessEqual(cell['bbox']['h'], 8)
        self.assertEqual(cell['boxes'][0]['confidence'], 91)

    def test_read_cells_untouched(self):
        # прочитанные клетки остаются те же; у прочерка — только рамка по чернилам
        res = result()
        before = copy.deepcopy(res['tables'][0])
        self.assertEqual(scan_dashes.fill(res['tables'][0], self.grid, self.img), 0)
        texts = lambda t: [[(c['column'], c['text']) for c in r['cells']] for r in t['rows']]
        self.assertEqual(texts(res['tables'][0]), texts(before))
        numbers = lambda t: [c for r in t['rows'] for c in r['cells'] if c['text'] != '-']
        self.assertEqual(numbers(res['tables'][0]), numbers(before))

    def test_no_grid(self):
        self.assertEqual(scan_dashes.fill(result()['tables'][0], None, self.img), 0)


class CoverageAfterFillTest(unittest.TestCase):
    """Найденный по скану прочерк «Обработано» считает обработанным."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.png = os.path.join(self.tmp, 'page-1.png')
        cv2.imwrite(self.png, cv2.cvtColor(scan(), cv2.COLOR_RGB2BGR))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def dashes(self, res):
        p = coverage.measure(res, lambda n: self.png)
        return next((s['ok'], s['total']) for s in p['stats'] if s['name'] == 'dashes')

    def test_missed_then_processed(self):
        res = without_dash(result())
        self.assertEqual(self.dashes(res), (0, 1))
        scan_dashes.fill(res['tables'][0], {'rows': ROWS, 'cols': COLS}, coverage.page_rgb(self.png))
        self.assertEqual(self.dashes(res), (1, 1))


if __name__ == '__main__':
    unittest.main()
