"""
Слои в самом JSON (parser_service/layers.py): просмотр показывает те слои,
что пришли в файле, поэтому сервис кладёт их в итоговый результат.
"""
import io
import json
import os
import shutil
import tempfile
import unittest

from tests.helpers import ROOT  # noqa: F401  (настраивает пути)
from parser_service import layers, ocr_raw, storage, structure
from parser_service.api import create_app
from parser_service.storage import ParseStore
from tests.test_block_ids import WORDS, tesseract_data
from tests.test_import import NoWorker, result_json
from tests.test_structure import BLOCKS, GRID


def our_result():
    table = structure.page_table(BLOCKS, GRID, page=1)
    lines, segments = structure.page_text(BLOCKS, table, [])
    return {'id': 'a' * 32, 'pages': [{'number': 1, 'width': 900, 'height': 600, 'lines': lines,
                                       'segments': segments,
                                       'table_grid': {'rows': [10, 50, 90], 'cols': [5, 300, 600]}}],
            'documents': [{'page': 1, 'fields': [
                {'name': 'total', 'label': 'Итого', 'value': '100',
                 'boxes': [{'page': 1, 'x': 400, 'y': 50, 'w': 60, 'h': 30}]}]}]}


def our_raw():
    return {'pages': [{'number': 1, 'blocks': ocr_raw.page_tree(tesseract_data(WORDS))}]}


class BuildTest(unittest.TestCase):
    def test_our_layers(self):
        built = layers.build(our_result(), our_raw())
        self.assertEqual([l['id'] for l in built],
                         ['blocks', 'ocr_words', 'ocr_lines', 'table', 'fields'])
        self.assertEqual([l['enabled'] for l in built], [True, False, False, False, False])
        by = {l['id']: l for l in built}
        self.assertEqual(by['blocks']['role'], 'blocks')
        self.assertEqual([i['text'] for i in by['ocr_words']['items']][:3],
                         ['Номер', 'карт-чека', '547788888'])
        self.assertEqual(len(by['ocr_lines']['items']), 2)
        self.assertEqual(len(by['table']['items']), 3 + 3)        # 3 строки + 3 графы
        self.assertIn('x1', by['table']['items'][0])
        self.assertEqual(by['fields']['items'][0]['label'], 'Итого')
        for layer in built:
            layers.validate([layer])                               # наш формат проходит проверку

    def test_items_have_ids_for_links(self):
        """У элементов слоёв свои ID: на них даётся ссылка &layer=…&block=…"""
        by = {l['id']: l for l in layers.build(our_result(), our_raw())}
        self.assertEqual(by['ocr_words']['items'][0]['id'], 'p1-r1-l1-w1')    # ID сырого JSON
        self.assertEqual(by['ocr_lines']['items'][1]['id'], 'p1-r1-l2')
        self.assertEqual(by['table']['items'][0]['id'], 'p1-row1')
        self.assertEqual(by['table']['items'][3]['id'], 'p1-col1')
        self.assertEqual(by['fields']['items'][0]['id'], 'p1-f1-1')
        for layer in by.values():
            ids = [i['id'] for i in layer['items']]
            self.assertEqual(len(ids), len(set(ids)), layer['id'])           # без повторов

    def test_without_raw_no_ocr_layers(self):
        self.assertEqual([l['id'] for l in layers.build(our_result())],
                         ['blocks', 'table', 'fields'])

    def test_weak_words(self):
        raw = our_raw()
        raw['pages'][0]['blocks'][0]['lines'][0]['words'][0]['confidence'] = 30
        items = layers.ocr_words_layer(raw)['items']
        self.assertTrue(items[0]['weak'])
        self.assertNotIn('weak', items[1])

    def test_stages_become_layers(self):
        final = json.loads(result_json())
        stages = [{'name': 'paddle', 'title': 'Paddle', 'accuracy': {'overall': 0.92}, 'result': final},
                  {'name': 'letters', 'title': 'Буквы', 'result': final}]
        built = layers.from_stages(final, stages)
        self.assertEqual([l['id'] for l in built],
                         ['blocks', 'stage_paddle', 'stage_letters', 'table', 'fields'])
        self.assertEqual(built[1]['title'], 'Paddle')
        self.assertIn('точность 92%', built[1]['description'])
        self.assertEqual(built[1]['items'][0]['text'], 'БАЛАНС')
        self.assertEqual(built[1]['items'][0]['id'], 'p1-b0')
        self.assertFalse(built[1]['enabled'])

    def test_validate(self):
        for bad, text in (({}, 'списком'), ([{'id': 'a'}], 'id, title и items'),
                          ([{'id': 'a', 'title': 'A', 'items': [{'x': 1}]}], 'page'),
                          ([{'id': 'a', 'title': 'A', 'items': []}] * 2, 'дважды')):
            with self.assertRaises(layers.LayersError) as cm:
                layers.validate(bad)
            self.assertIn(text, str(cm.exception))


class ApiLayersTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.store = ParseStore(os.path.join(self.tmp, 'parses'))
        self.client = create_app(self.store, NoWorker()).test_client()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_old_parse_gets_layers_from_raw(self):
        def save(path):
            with open(path, 'wb') as f:
                f.write(b'x')
        pid = self.store.create('чек.png', save)
        self.store.save_result(pid, our_result())
        self.store.update_status(pid, status=storage.DONE)
        with open(os.path.join(self.store.work_dir(pid), ocr_raw.RAW_FILE), 'w', encoding='utf-8') as f:
            json.dump(our_raw(), f)
        body = self.client.get('/api/v1/parses/%s/result' % pid).get_json()
        self.assertEqual([l['id'] for l in body['layers']],
                         ['blocks', 'ocr_words', 'ocr_lines', 'table', 'fields'])

    def send(self, data):
        return self.client.post('/api/v1/parses/import',
                                data={'json': (io.BytesIO(json.dumps(data, ensure_ascii=False).encode()),
                                               'r.json')},
                                content_type='multipart/form-data')

    def test_import_keeps_layers_from_file(self):
        data = json.loads(result_json())
        data['layers'] = [{'id': 'mine', 'title': 'Мой этап', 'color': '#123456', 'enabled': True,
                           'items': [{'page': 1, 'x': 1, 'y': 2, 'w': 3, 'h': 4, 'text': 'а'}]}]
        pid = self.send(data).get_json()['id']
        body = self.client.get('/api/v1/parses/%s/result' % pid).get_json()
        self.assertEqual(body['layers'], data['layers'])         # как в файле

    def test_import_without_layers_builds_ours(self):
        pid = self.send(json.loads(result_json())).get_json()['id']
        body = self.client.get('/api/v1/parses/%s/result' % pid).get_json()
        self.assertEqual([l['id'] for l in body['layers']], ['blocks', 'table', 'fields'])

    def test_import_stages(self):
        inner = json.loads(result_json())
        pid = self.send({'result': inner, 'layers': [{'name': 'paddle', 'result': inner},
                                                     {'name': 'letters', 'result': inner}]}).get_json()['id']
        body = self.client.get('/api/v1/parses/%s/result' % pid).get_json()
        self.assertEqual([l['id'] for l in body['layers']],
                         ['blocks', 'stage_paddle', 'stage_letters', 'table', 'fields'])

    def test_import_bad_layers(self):
        data = json.loads(result_json())
        data['layers'] = [{'id': 'x'}]
        resp = self.send(data)
        self.assertEqual(resp.status_code, 422)
        self.assertIn('Слои (layers)', resp.get_json()['error']['message'])


if __name__ == '__main__':
    unittest.main()
