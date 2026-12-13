"""
Доля реально обработанного (parser_service/coverage.py): по самому скану
считается, что на листе есть, и сколько из этого есть в результате.
"""
import json
import os
import shutil
import tempfile
import unittest

import cv2
import numpy as np

from tests.helpers import ROOT  # noqa: F401  (настраивает пути)
from parser_service import coverage, storage
from parser_service.api import create_app
from parser_service.storage import ParseStore

H, W = 3508, 2480
COLS = [100, 1200, 1400, 1900, 2380]
ROWS = [1000, 1080, 1160, 1240, 1320]


def put(img, text, x, y, scale=1.3):
    cv2.putText(img, text, (x, y), cv2.FONT_HERSHEY_COMPLEX, scale, (0, 0, 0), 2)


def scan():
    """Лист: заголовок над таблицей, 4 строки данных, прочерк, синяя печать."""
    img = np.full((H, W, 3), 255, np.uint8)
    put(img, 'BALANCE SHEET', 900, 600)                       # заголовок — текст вне строк данных
    for x in COLS:
        cv2.line(img, (x, ROWS[0]), (x, ROWS[-1]), (0, 0, 0), 3)
    for y in ROWS:
        cv2.line(img, (COLS[0], y), (COLS[-1], y), (0, 0, 0), 3)
    rows = [('Fixed assets', '110', '1169', '323'), ('Intangible', '120', '57', None),
            ('Investments', '130', '18', '90'), ('Other', '140', '60', '2')]
    for i, (label, code, a, b) in enumerate(rows):
        y = ROWS[i] + 55
        put(img, label, COLS[0] + 15, y)
        put(img, code, COLS[1] + 40, y)
        put(img, a, COLS[3] - 150, y)
        if b:
            put(img, b, COLS[4] - 150, y)
        else:
            cv2.line(img, (COLS[4] - 40, y - 15), (COLS[4] - 25, y - 15), (0, 0, 0), 4)   # прочерк
    cv2.circle(img, (1600, 2200), 200, (190, 90, 60), 12)      # синяя печать: не содержимое
    return img


def result(read_all=True):
    """Результат: таблица прочитана вся (или без строки 130), заголовок — блоком."""
    rows = []
    data = [('Fixed assets', '110', '1169', '323'), ('Intangible', '120', '57', '-'),
            ('Investments', '130', '18', '90'), ('Other', '140', '60', '2')]
    for i, (label, code, a, b) in enumerate(data):
        if not read_all and code == '130':
            continue                                           # строку не прочитали совсем
        cells = [{'column': c, 'text': t} for c, t in enumerate((label, code, a, b))]
        if not read_all and code == '140':
            cells = cells[:2]                                  # значения строки 140 не прочитаны
        rows.append({'index': i, 'kind': 'item', 'code': code, 'label': label, 'cells': cells})
    return {
        'pages': [{'number': 1, 'width': W, 'height': H,
                   'table_grid': {'rows': ROWS, 'cols': COLS},
                   'segments': [{'id': 0, 'text': 'BALANCE SHEET',
                                 'bbox': {'x': 895, 'y': 565, 'w': 420, 'h': 45}}]}],
        'tables': [{'page': 1, 'columns': [{'index': 0, 'role': 'label'}, {'index': 1, 'role': 'code'},
                                           {'index': 2, 'role': 'value'}, {'index': 3, 'role': 'value'}],
                    'rows': rows}],
        'layers': [],
    }


class MeasureTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.png = os.path.join(self.tmp, 'page-1.png')
        cv2.imwrite(self.png, cv2.cvtColor(scan(), cv2.COLOR_RGB2BGR))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def measure(self, res):
        return coverage.measure(res, lambda n: self.png if n == 1 else None)

    def stats(self, p):
        return {s['name']: (s['ok'], s['total']) for s in p['stats']}

    def test_everything_read(self):
        p = self.measure(result())
        self.assertEqual(self.stats(p), {'labels': (4, 4), 'codes': (4, 4), 'values': (7, 7),
                                         'dashes': (1, 1), 'text': (1, 1)})
        self.assertEqual((p['ok'], p['total'], p['percent']), (17, 17, 100.0))
        self.assertEqual(p['missed'], [])

    def test_real_share_of_what_is_on_the_scan(self):
        p = self.measure(result(read_all=False))
        # строки 130 в результате нет вовсе (4 ячейки), у 140 нет двух значений
        self.assertEqual(self.stats(p), {'labels': (3, 4), 'codes': (3, 4), 'values': (3, 7),
                                         'dashes': (1, 1), 'text': (1, 1)})
        self.assertEqual((p['ok'], p['total']), (11, 17))
        self.assertEqual(p['percent'], round(100 * 11 / 17, 1))
        missed = sorted((m['row'], m['kind']) for m in p['missed'])
        self.assertEqual(missed, [(2, 'codes'), (2, 'labels'), (2, 'values'), (2, 'values'),
                                  (3, 'values'), (3, 'values')])
        self.assertEqual({m.get('code') for m in p['missed'] if m['row'] == 3}, {'140'})
        self.assertTrue(all(m['id'].startswith('p1-m') for m in p['missed']))

    def test_garbage_in_number_is_not_processed(self):
        """«5r00» в графе значений: прочитано, но не число — ячейка не обработана."""
        res = result()
        res['tables'][0]['rows'][0]['cells'][2]['text'] = '1l69'
        p = self.measure(res)
        self.assertEqual(self.stats(p)['values'], (6, 7))
        bad = [m for m in p['missed'] if m.get('reason')]
        self.assertEqual([(m['code'], m['got']) for m in bad], [('110', '1l69')])
        coverage.attach(res, p)
        self.assertIn('не число', res['layers'][-1]['items'][0]['label'])

    def test_unread_title_is_missed_text(self):
        res = result()
        res['pages'][0]['segments'] = []
        p = self.measure(res)
        self.assertEqual(self.stats(p)['text'], (0, 1))

    def test_blank_page_is_not_measured(self):
        blank = os.path.join(self.tmp, 'blank.png')
        cv2.imwrite(blank, np.full((H, W, 3), 255, np.uint8))
        self.assertIsNone(coverage.measure(result(), lambda n: blank))

    def test_missed_layer(self):
        res = result(read_all=False)
        coverage.attach(res, self.measure(res))
        layer = res['layers'][-1]
        self.assertEqual(layer['id'], 'missed')
        self.assertEqual(len(layer['items']), 6)
        labels = [i['label'] for i in layer['items']]
        self.assertIn('названия строк — ряд 3, графа 1', labels)     # потерянная строка: кода нет
        self.assertIn('значения — строка 140, графа 3', labels)


class ApiCoverageTest(unittest.TestCase):
    """Разбор, сделанный до подсчёта, получает его при выдаче — по картинкам страниц."""

    class NoWorker:
        current = None

        def submit(self, parse_id):
            pass

        def queue_position(self, parse_id):
            return None

        def queue_length(self):
            return 0

    def test_old_parse_measured_on_read_and_cached(self):
        tmp = tempfile.mkdtemp()
        try:
            store = ParseStore(os.path.join(tmp, 'parses'))

            def save(path):
                with open(path, 'wb') as f:
                    f.write(b'x')
            pid = store.create('scan.pdf', save)
            res = result(read_all=False)
            del res['layers']
            store.save_result(pid, res)
            store.update_status(pid, status=storage.DONE)
            cv2.imwrite(store.page_image_target(pid, 1), cv2.cvtColor(scan(), cv2.COLOR_RGB2BGR))
            client = create_app(store, self.NoWorker()).test_client()
            body = client.get('/api/v1/parses/%s/result' % pid).get_json()
            self.assertEqual((body['processing']['ok'], body['processing']['total']), (11, 17))
            self.assertIn('missed', [l['id'] for l in body['layers']])
            cached = os.path.join(store.work_dir(pid), coverage.PROCESSING_FILE)
            self.assertTrue(os.path.isfile(cached))
            with open(cached, encoding='utf-8') as f:
                self.assertEqual(json.load(f)['ok'], 11)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    unittest.main()
