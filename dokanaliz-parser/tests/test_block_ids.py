"""
Уникальные ID блоков в итоговом и сыром JSON (parser_service/block_ids.py).

По ID блока просмотр открывает ссылку /view?id=<разбор>&block=<блок>,
поэтому ID должны быть уникальными, одинаковыми при повторной выдаче и
появляться и у разборов, сделанных до них.
"""
import io
import json
import os
import shutil
import tempfile
import unittest

from tests.helpers import ROOT  # noqa: F401  (настраивает пути)
from parser_service import block_ids, ocr_raw, storage, structure
from parser_service.api import create_app
from parser_service.storage import ParseStore
from tests.test_structure import BLOCKS, GRID


def tesseract_data(words):
    """Ответ image_to_data: блок 1, строка 1, слова words [(text, x, y, w, h)]."""
    rows = [(2, 1, 1, 1, 0, '', 10, 10, 900, 60, -1),
            (4, 1, 1, 1, 0, '', 10, 10, 900, 30, -1)]
    rows += [(5, 1, 1, 1, i + 1, t, x, y, w, h, 91) for i, (t, x, y, w, h) in enumerate(words)]
    rows += [(4, 1, 1, 2, 0, '', 10, 50, 300, 30, -1),
             (5, 1, 1, 2, 1, 'Итого', 10, 50, 80, 30, 88)]
    keys = ('level', 'block_num', 'par_num', 'line_num', 'word_num', 'text',
            'left', 'top', 'width', 'height', 'conf')
    return {k: [r[i] for r in rows] for i, k in enumerate(keys)}


WORDS = [('Номер', 10, 10, 80, 30), ('карт-чека', 100, 10, 130, 30), ('547788888', 400, 10, 150, 30)]


class RawIdsTest(unittest.TestCase):
    def test_every_block_line_and_word_has_id(self):
        tree = block_ids.raw_page_ids(ocr_raw.page_tree(tesseract_data(WORDS)), page=2)
        block = tree[0]
        self.assertEqual(block['id'], 'p2-r1')
        self.assertEqual([ln['id'] for ln in block['lines']], ['p2-r1-l1', 'p2-r1-l2'])
        self.assertEqual([w['id'] for w in block['lines'][0]['words']],
                         ['p2-r1-l1-w1', 'p2-r1-l1-w2', 'p2-r1-l1-w3'])
        self.assertEqual(block['lines'][1]['words'][0]['id'], 'p2-r1-l2-w1')

    def test_build_raw_has_ids(self):
        ocr_data = {'pages': [{'page': 1, 'img_width': 900, 'img_height': 600,
                               'ocr_raw': {'psm': 11, 'remove_lines': True,
                                           'data': tesseract_data(WORDS)}}]}
        raw = ocr_raw.build_raw('a' * 32, 'чек.png', ocr_data, '/img/{id}/{n}')
        self.assertEqual(raw['pages'][0]['blocks'][0]['lines'][0]['words'][2]['id'], 'p1-r1-l1-w3')


class ResultIdsTest(unittest.TestCase):
    def setUp(self):
        table = structure.page_table(BLOCKS, GRID, page=1)
        lines, segments = structure.page_text(BLOCKS, table, [])
        self.page = {'number': 3, 'lines': lines, 'segments': segments}

    def test_unique_ids_with_page(self):
        block_ids.page_ids(self.page)
        ids = [s['block_id'] for s in self.page['segments']]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertTrue(all(i.startswith('p3-b') for i in ids))
        self.assertEqual(self.page['segments'][5]['block_id'], 'p3-b5')

    def test_line_blocks_share_id_with_segments(self):
        block_ids.page_ids(self.page)
        seg_ids = {s['block_id']: s for s in self.page['segments']}
        for line in self.page['lines']:
            for block in line['blocks']:
                self.assertIn(block['block_id'], seg_ids)
                self.assertEqual(seg_ids[block['block_id']]['bbox'], block['bbox'])

    def test_every_word_has_id(self):
        """«Уставный капитал» — один блок, но у каждого слова свой ID."""
        block_ids.page_ids(self.page)
        seg = next(s for s in self.page['segments'] if s['text'] == 'Уставный капитал')
        self.assertEqual(seg['word_ids'], [seg['block_id'] + '-w1', seg['block_id'] + '-w2'])
        words = {w['id']: w['text'] for line in self.page['lines'] for b in line['blocks']
                 for w in b['words']}
        self.assertEqual([words[i] for i in seg['word_ids']], ['Уставный', 'капитал'])
        self.assertEqual(len(words), sum(len(b['words']) for line in self.page['lines']
                                          for b in line['blocks']))      # ID не повторяются

    def test_same_ids_every_time(self):
        first = [s['block_id'] for s in block_ids.page_ids(self.page)['segments']]
        again = [s['block_id'] for s in block_ids.page_ids(self.page)['segments']]
        self.assertEqual(first, again)

    def test_raw_words_link_to_raw_json(self):
        """Блок итогового JSON знает, из каких слов сырого JSON он собран."""
        raw_words = [{'text': b['text'], 'x': b['left'], 'y': b['top'], 'w': b['width'],
                      'h': b['height'], 'id': 'p3-r1-l1-w%d' % (i + 1)}
                     for i, b in enumerate(BLOCKS)]
        raw_tree = [{'id': 'p3-r1', 'lines': [{'id': 'p3-r1-l1', 'words': raw_words}]}]
        block_ids.page_ids(self.page, raw_tree)
        by_text = {s['text']: s for s in self.page['segments']}
        label = by_text['Уставный капитал']
        self.assertEqual(len(label['raw_words']), 2)
        texts = {w['id']: w['text'] for w in raw_words}
        self.assertEqual([texts[i] for i in label['raw_words']], ['Уставный', 'капитал'])
        word = next(w for line in self.page['lines'] for b in line['blocks'] for w in b['words']
                    if w['id'] == label['word_ids'][1])
        self.assertEqual(texts[word['raw_id']], 'капитал')          # слово -> слово сырого JSON


class ApiIdsTest(unittest.TestCase):
    """Разбор, сохранённый до появления ID, получает их при выдаче."""

    class NoWorker:
        current = None

        def submit(self, parse_id):
            pass

        def queue_position(self, parse_id):
            return None

        def queue_length(self):
            return 0

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.store = ParseStore(os.path.join(self.tmp, 'parses'))
        self.pid = self.store.create('чек.png', lambda path: open(path, 'wb').write(b'x'))
        table = structure.page_table(BLOCKS, GRID, page=1)
        lines, segments = structure.page_text(BLOCKS, table, [])
        self.store.save_result(self.pid, {'id': self.pid, 'pages': [
            {'number': 1, 'lines': lines, 'segments': segments}]})
        self.store.update_status(self.pid, status=storage.DONE)
        raw = {'pages': [{'number': 1, 'blocks': ocr_raw.page_tree(tesseract_data(WORDS))}]}
        with open(os.path.join(self.store.work_dir(self.pid), ocr_raw.RAW_FILE), 'w',
                  encoding='utf-8') as f:
            json.dump(raw, f)
        self.client = create_app(self.store, self.NoWorker()).test_client()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_result_and_status_have_ids(self):
        for url, pick in (('/api/v1/parses/%s/result', lambda b: b),
                          ('/api/v1/parses/%s', lambda b: b['result'])):
            body = pick(self.client.get(url % self.pid).get_json())
            segs = body['pages'][0]['segments']
            self.assertEqual(segs[0]['block_id'], 'p1-b0')
            self.assertTrue(all('block_id' in s and 'word_ids' in s for s in segs))
            self.assertEqual(segs[0]['word_ids'][0], 'p1-b0-w1')

    def test_json_is_indented(self):
        """Скачанный JSON читается глазами: с переносами и отступами, не одной строкой."""
        for url in ('/api/v1/parses/%s/result', '/api/v1/parses/%s/raw'):
            text = self.client.get(url % self.pid).get_data(as_text=True)
            self.assertGreater(text.count('\n'), 20)
            self.assertIn('\n  ', text)

    def test_raw_has_ids(self):
        body = self.client.get('/api/v1/parses/%s/raw' % self.pid).get_json()
        self.assertEqual(body['pages'][0]['blocks'][0]['lines'][0]['words'][0]['id'], 'p1-r1-l1-w1')


if __name__ == '__main__':
    unittest.main()
