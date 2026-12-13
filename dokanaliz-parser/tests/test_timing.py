"""
Время обработки по шагам и слоям (parser_service/timing.py) — в формате
выдачи PaddleOCR: recognition_sec, pages, layers (seconds, total_seconds),
postprocess_sec, total_sec.
"""
import io
import json
import os
import shutil
import tempfile
import unittest

from tests.helpers import ROOT  # noqa: F401  (настраивает пути)
from parser_service import layers, storage, timing
from parser_service.api import create_app
from parser_service.storage import ParseStore
from tests.test_import import NoWorker, result_json
from tests.test_layers import our_raw, our_result

STEPS = {'preprocess': 0.5, 'ocr': 20.0, 'table': 2.0, 'normalize': 0.1, 'llm': 600.0,
         'classify': 0.4, 'locate': 0.5, 'build': 1.0}
PAGES = [{'page': 1, 'seconds': 12.04}, {'page': 2, 'seconds': 7.96}]


class BuildTest(unittest.TestCase):
    def test_kostya_format(self):
        t = timing.build(STEPS, PAGES)
        self.assertEqual(t['recognition_sec'], 20.5)                # предобработка + OCR
        self.assertEqual(t['pages'], [{'page': 1, 'seconds': 12.0}, {'page': 2, 'seconds': 8.0}])
        self.assertEqual([l['name'] for l in t['layers']],
                         ['ocr_words', 'ocr_lines', 'table', 'fields', 'blocks'])
        by = {l['name']: l for l in t['layers']}
        self.assertEqual(by['ocr_words']['seconds'], 18.5)          # без поиска таблицы
        self.assertEqual(by['ocr_lines']['same_as'], 'ocr_words')
        self.assertEqual(by['table']['total_seconds'], 20.5)        # к концу распознавания
        self.assertEqual(by['fields']['seconds'], 601.0)            # модель + правила + места
        self.assertEqual(by['fields']['llm_sec'], 600.0)
        self.assertEqual(t['total_sec'], 622.5)
        self.assertEqual(t['postprocess_sec'], 602.0)
        self.assertEqual(by['blocks']['total_seconds'], t['total_sec'])

    def test_attach_to_result_and_layers(self):
        result = our_result()
        result['timing'] = {'created_at': 'x', 'duration_sec': 623}
        result['layers'] = layers.build(result, our_raw())
        timing.attach(result, timing.build(STEPS, PAGES))
        self.assertEqual(result['timing']['created_at'], 'x')       # прежнее не теряется
        self.assertEqual(result['timing']['total_sec'], 622.5)
        by = {l['id']: l for l in result['layers']}
        self.assertEqual(by['fields']['timing']['seconds'], 601.0)
        self.assertEqual(by['blocks']['timing']['name'], 'blocks')


class ApiTimingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.store = ParseStore(os.path.join(self.tmp, 'parses'))
        self.client = create_app(self.store, NoWorker()).test_client()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_timing_file_merged_even_if_result_timing_overwritten(self):
        def save(path):
            with open(path, 'wb') as f:
                f.write(b'x')
        pid = self.store.create('чек.png', save)
        result = our_result()
        result['timing'] = {'duration_sec': 623}                    # как пишет обработчик очереди
        self.store.save_result(pid, result)
        self.store.update_status(pid, status=storage.DONE)
        timing.save(self.store.work_dir(pid), timing.build(STEPS, PAGES))
        body = self.client.get('/api/v1/parses/%s/result' % pid).get_json()
        self.assertEqual(body['timing']['duration_sec'], 623)
        self.assertEqual(body['timing']['total_sec'], 622.5)
        by = {l['id']: l for l in body['layers']}
        self.assertEqual(by['table']['timing']['seconds'], 2.0)

    def test_old_parse_without_timing(self):
        def save(path):
            with open(path, 'wb') as f:
                f.write(b'x')
        pid = self.store.create('чек.png', save)
        result = our_result()
        result['timing'] = {'duration_sec': 1805.2}
        self.store.save_result(pid, result)
        self.store.update_status(pid, status=storage.DONE)
        body = self.client.get('/api/v1/parses/%s/result' % pid).get_json()
        self.assertEqual(body['timing'], {'duration_sec': 1805.2})  # по шагам не замерялось

    def test_paddle_stages_keep_their_timing(self):
        inner = json.loads(result_json())
        inner['timing'] = {'recognition_sec': 33.5, 'total_sec': 33.918}
        data = {'result': inner, 'timing': inner['timing'], 'layers': [
            {'name': 'paddle', 'title': 'Paddle', 'result': inner,
             'timing': {'name': 'paddle', 'seconds': 33.5431, 'total_seconds': 33.543}},
            {'name': 'letters', 'title': 'Буквы', 'result': inner,
             'timing': {'name': 'letters', 'seconds': 0.0184, 'total_seconds': 33.918}}]}
        resp = self.client.post('/api/v1/parses/import',
                                data={'json': (io.BytesIO(json.dumps(data).encode()), 'k.json')},
                                content_type='multipart/form-data')
        pid = resp.get_json()['id']
        body = self.client.get('/api/v1/parses/%s/result' % pid).get_json()
        self.assertEqual(body['timing']['total_sec'], 33.918)
        by = {l['id']: l for l in body['layers']}
        self.assertEqual(by['stage_paddle']['timing']['seconds'], 33.5431)
        self.assertEqual(by['stage_letters']['timing']['total_seconds'], 33.918)


if __name__ == '__main__':
    unittest.main()
