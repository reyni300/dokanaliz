"""
Повреждения документа (parser_service/damage.py): клякса, закрашено маркером,
надрыв — где на скане и какие клетки таблицы задеты.
"""
import json
import os
import shutil
import tempfile
import unittest

import cv2
import numpy as np

from tests.helpers import ROOT  # noqa: F401  (настраивает пути)
from parser_service import damage
from tests.test_coverage import COLS, ROWS, result, scan


def measure(img):
    tmp = tempfile.mkdtemp()
    try:
        path = os.path.join(tmp, 'page-1.png')
        cv2.imwrite(path, cv2.cvtColor(img, cv2.COLOR_RGB2BGR))
        return damage.measure(result(), lambda n: path if n == 1 else None)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def blot(img, cx, cy, r, color):
    rng = np.random.default_rng(1)
    pts = [(int(cx + r * (0.75 + 0.5 * rng.random()) * np.cos(a)),
            int(cy + r * (0.75 + 0.5 * rng.random()) * np.sin(a)))
           for a in np.linspace(0, 2 * np.pi, 30, endpoint=False)]
    cv2.fillPoly(img, [np.array(pts, np.int32)], color)


class DamageTest(unittest.TestCase):
    def test_clean_page(self):
        # чистый лист: печать (синий круг), линейки и текст — не повреждения
        d = measure(scan())
        self.assertEqual((d['count'], d['affected']), (0, 0))

    def test_marker_over_value(self):
        img = scan()
        cv2.rectangle(img, (COLS[2] + 20, ROWS[0] + 12), (COLS[3] - 10, ROWS[1] - 12), (20, 20, 25), -1)
        d = measure(img)
        self.assertEqual(d['count'], 1)
        it = d['items'][0]
        self.assertEqual((it['kind'], it['where']), ('marker', 'строка 110'))
        cell = next(c for c in it['cells'] if c['column'] == 2)
        self.assertEqual((cell['code'], cell['got'], cell['status']), ('110', '1169', 'unsure'))

    def test_blots(self):
        img = scan()
        blot(img, COLS[4] - 70, ROWS[2] + 40, 38, (30, 60, 160))      # синяя клякса на 130/графа 4
        blot(img, COLS[3] - 70, ROWS[3] + 40, 38, (15, 15, 15))       # чёрная на 140/графа 3
        kinds = sorted((it['kind'], it['where']) for it in measure(img)['items'])
        self.assertEqual(kinds, [('blot', 'строка 140'), ('color_blot', 'строка 130')])

    def test_tear_across_rows(self):
        img = scan()
        rng = np.random.default_rng(3)
        ys = np.arange(ROWS[0] + 5, ROWS[-1] - 5, 10)
        xs = 1650 + np.cumsum(rng.integers(-9, 10, len(ys)))
        cv2.polylines(img, [np.stack([xs, ys], 1).astype(np.int32)], False, (60, 60, 60), 4)
        d = measure(img)
        tears = [it for it in d['items'] if it['kind'] == 'tear']
        self.assertEqual(len(tears), 1)
        self.assertGreaterEqual(len({c['code'] for c in tears[0]['cells']}), 3)

    def test_straight_line_is_not_tear(self):
        img = scan()
        cv2.line(img, (1650, ROWS[0] + 5), (1665, ROWS[-1] - 5), (60, 60, 60), 3)   # линейка скана с наклоном
        self.assertEqual(measure(img)['count'], 0)

    def test_layers(self):
        img = scan()
        cv2.rectangle(img, (COLS[2] + 20, ROWS[0] + 12), (COLS[3] - 10, ROWS[1] - 12), (20, 20, 25), -1)
        res = dict(result(), layers=[])
        damage.attach(res, measure(img))
        spots, cells = res['layers']
        self.assertEqual((spots['id'], cells['id']), ('damage', 'damage_cells'))
        self.assertTrue(spots['enabled'])
        self.assertEqual(cells['items'][0]['damage'], spots['items'][0]['id'])
        self.assertEqual(cells['items'][0]['text'], '⚠ закрашено маркером')
        self.assertIn('прочитано «1169»', cells['items'][0]['label'])
        # нет повреждений — нет и слоёв
        res = dict(result(), layers=[])
        damage.attach(res, measure(scan()))
        self.assertEqual(res['layers'], [])

    def test_cached(self):
        tmp = tempfile.mkdtemp()
        try:
            path = os.path.join(tmp, 'page-1.png')
            cv2.imwrite(path, cv2.cvtColor(scan(), cv2.COLOR_RGB2BGR))
            res = dict(result(), layers=[])
            damage.apply(res, tmp, lambda n: path)
            self.assertTrue(os.path.isfile(os.path.join(tmp, damage.DAMAGE_FILE)))
            with open(os.path.join(tmp, damage.DAMAGE_FILE), encoding='utf-8') as f:
                self.assertEqual(json.load(f)['count'], 0)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    unittest.main()
