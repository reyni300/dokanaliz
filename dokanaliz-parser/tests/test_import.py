"""
Загрузка готового итогового JSON (parser_service/importer.py,
POST /api/v1/parses/import): разбор без распознавания, который открывается
в просмотре так же, как обычный.
"""
import io
import json
import os
import shutil
import tempfile
import unittest

from PIL import Image

from tests.helpers import ROOT  # noqa: F401  (настраивает пути)
from parser_service import storage
from parser_service.api import create_app
from parser_service.storage import ParseStore


def result_json(pages=((1, 1240, 1754),), **extra):
    """Итоговый JSON нашего формата: страницы и по блоку на каждой."""
    data = {
        'schema_version': '1.3', 'id': 'f' * 32, 'status': 'done',
        'source': {'filename': 'balans.pdf'},
        'pages': [{'number': n, 'width': w, 'height': h,
                   'image_url': '/api/v1/parses/%s/pages/%d/image' % ('f' * 32, n),
                   'segments': [{'id': 0, 'text': 'БАЛАНС',
                                 'bbox': {'x': 100, 'y': 50, 'w': 200, 'h': 30}}],
                   'lines': []} for n, w, h in pages],
        'documents': [{'page': 1, 'type': 'balance', 'fields': [{'key': 'a'}, {'key': 'b'}]}],
    }
    data.update(extra)
    return json.dumps(data, ensure_ascii=False).encode('utf-8')


def pdf_bytes(sizes):
    """PDF со страницами заданного размера (в точках при 72 dpi)."""
    pages = [Image.new('RGB', s, (200, 200, 200)) for s in sizes]
    buf = io.BytesIO()
    pages[0].save(buf, 'PDF', save_all=True, append_images=pages[1:], resolution=72)
    return buf.getvalue()


def png_bytes(size=(620, 877)):
    buf = io.BytesIO()
    Image.new('RGB', size, (10, 20, 30)).save(buf, 'PNG')
    return buf.getvalue()


class NoWorker:
    current = None
    submitted = []

    def submit(self, parse_id):
        self.submitted.append(parse_id)

    def queue_position(self, parse_id):
        return None

    def queue_length(self):
        return 0


class ImportApiTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.store = ParseStore(os.path.join(self.tmp, 'parses'))
        self.worker = NoWorker()
        self.worker.submitted = []
        self.client = create_app(self.store, self.worker).test_client()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def send(self, js, doc=None, json_name='result.json'):
        data = {'json': (io.BytesIO(js), json_name)}
        if doc:
            data['file'] = (io.BytesIO(doc[1]), doc[0])
        return self.client.post('/api/v1/parses/import', data=data,
                                content_type='multipart/form-data')

    def page_size(self, pid, n):
        resp = self.client.get('/api/v1/parses/%s/pages/%d/image' % (pid, n))
        self.assertEqual(resp.status_code, 200)
        with Image.open(io.BytesIO(resp.data)) as img:
            return img.size

    def test_json_with_pdf_opens_like_a_parse(self):
        js = result_json(pages=((1, 1240, 1754), (2, 2480, 3508)))
        resp = self.send(js, ('balans.pdf', pdf_bytes([(595, 842), (595, 842)])))
        self.assertEqual(resp.status_code, 201)
        body = resp.get_json()
        pid = body['id']
        self.assertEqual(body['status'], storage.DONE)
        self.assertEqual(body['filename'], 'balans.pdf')
        self.assertTrue(body['imported']['with_document'])
        self.assertEqual(self.worker.submitted, [])          # распознавания нет

        result = self.client.get('/api/v1/parses/%s/result' % pid).get_json()
        self.assertEqual(result['id'], pid)
        self.assertEqual(result['imported']['original_id'], 'f' * 32)
        self.assertEqual(result['pages'][1]['image_url'], '/api/v1/parses/%s/pages/2/image' % pid)
        self.assertEqual(result['pages'][0]['segments'][0]['bbox'],
                         {'x': 100, 'y': 50, 'w': 200, 'h': 30})   # координаты не тронуты
        self.assertEqual(result['pages'][0]['segments'][0]['block_id'], 'p1-b0')
        # картинка страницы — ровно размера из JSON: координаты ложатся один в один
        self.assertEqual(self.page_size(pid, 1), (1240, 1754))
        self.assertEqual(self.page_size(pid, 2), (2480, 3508))

    def test_wrapper_with_stages(self):
        """Обёртка {"result": …, "layers": […]} (этапы PaddleOCR) — берётся итоговый result."""
        inner = json.loads(result_json())
        wrapped = {'id': 'f' * 32, 'filename': 'balans.pdf', 'result': inner,
                   'layers': [{'name': 'paddle', 'result': inner}, {'name': 'letters', 'result': inner}]}
        resp = self.send(json.dumps(wrapped, ensure_ascii=False).encode())
        self.assertEqual(resp.status_code, 201, resp.get_data(as_text=True))
        result = self.client.get('/api/v1/parses/%s/result' % resp.get_json()['id']).get_json()
        self.assertEqual(result['imported']['stages'], ['paddle', 'letters'])
        self.assertNotIn('_wrapper', result)
        self.assertEqual(result['pages'][0]['width'], 1240)

    def test_json_only_gives_white_pages(self):
        resp = self.send(result_json())
        self.assertEqual(resp.status_code, 201)
        pid = resp.get_json()['id']
        self.assertEqual(resp.get_json()['filename'], 'balans.pdf')
        self.assertEqual(self.page_size(pid, 1), (1240, 1754))
        img = Image.open(io.BytesIO(self.client.get('/api/v1/parses/%s/pages/1/image' % pid).data))
        self.assertEqual(img.getextrema(), (255, 255))
        result = self.client.get('/api/v1/parses/%s/result' % pid).get_json()
        self.assertTrue(any('без документа' in w for w in result['warnings']))

    def test_picture_is_resized_to_json_page(self):
        resp = self.send(result_json(), ('scan.png', png_bytes((620, 877))))
        self.assertEqual(resp.status_code, 201)
        self.assertEqual(self.page_size(resp.get_json()['id'], 1), (1240, 1754))

    def test_deskewed_page_keeps_size(self):
        js = json.loads(result_json())
        js['pages'][0]['deskew_angle'] = 1.5
        resp = self.send(json.dumps(js).encode(), ('scan.png', png_bytes()))
        self.assertEqual(resp.status_code, 201)
        self.assertEqual(self.page_size(resp.get_json()['id'], 1), (1240, 1754))

    def test_raw_is_absent_with_clear_message(self):
        pid = self.send(result_json()).get_json()['id']
        resp = self.client.get('/api/v1/parses/%s/raw' % pid)
        self.assertEqual(resp.status_code, 404)
        self.assertIn('готовым JSON', resp.get_json()['error']['message'])

    def test_listed_in_history(self):
        pid = self.send(result_json()).get_json()['id']
        items = self.client.get('/api/v1/parses').get_json()['items']
        self.assertEqual([i['id'] for i in items], [pid])
        self.assertEqual(items[0]['summary']['fields'], 2)

    def assertRejected(self, resp, text):
        self.assertEqual(resp.status_code, 422, resp.get_data(as_text=True))
        self.assertIn(text, resp.get_json()['error']['message'])
        self.assertEqual(self.store.list(), [])            # ничего не осталось

    def test_bad_inputs(self):
        self.assertRejected(self.send(b'{not json'), 'не читается как JSON')
        self.assertRejected(self.send(b'{"kind": "ocr_raw", "pages": []}'), 'сырой JSON')
        self.assertRejected(self.send(b'{"pages": []}'), 'нет страниц')
        no_size = json.loads(result_json())
        del no_size['pages'][0]['width']
        self.assertRejected(self.send(json.dumps(no_size).encode()), 'нет размера страницы')
        two = result_json(pages=((1, 1240, 1754), (2, 1240, 1754)))
        self.assertRejected(self.send(two, ('scan.png', png_bytes())), 'Приложите PDF')
        self.assertRejected(self.send(two, ('one.pdf', pdf_bytes([(595, 842)]))), 'только 1')
        self.assertRejected(self.send(result_json(), ('doc.txt', b'x')), 'PDF, PNG или JPG')

    def test_json_missing(self):
        resp = self.client.post('/api/v1/parses/import', data={},
                                content_type='multipart/form-data')
        self.assertEqual(resp.status_code, 400)


if __name__ == '__main__':
    unittest.main()
