"""
Разбор без модели: POST /parses с llm=off. Настройка лежит в статусе
(options), обработчик очереди читает её оттуда (pipeline.read_options).
"""
import io
import os
import shutil
import tempfile
import unittest

from tests.helpers import ROOT  # noqa: F401  (настраивает пути)
from parser_service.api import create_app
from parser_service.storage import ParseStore
from tests.test_import import NoWorker, png_bytes


class LlmOptionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.store = ParseStore(os.path.join(self.tmp, 'parses'))
        self.worker = NoWorker()
        self.worker.submitted = []
        self.client = create_app(self.store, self.worker).test_client()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def post(self, **form):
        form['file'] = (io.BytesIO(png_bytes()), 'чек.png')
        return self.client.post('/api/v1/parses', data=form, content_type='multipart/form-data')

    def test_without_model(self):
        resp = self.post(llm='off')
        self.assertEqual(resp.status_code, 202)
        body = resp.get_json()
        self.assertEqual(body['options'], {'llm': False})
        self.assertEqual(self.worker.submitted, [body['id']])
        self.assertEqual(self.store.get_status(body['id'])['options'], {'llm': False})

    def test_default_with_model(self):
        body = self.post().get_json()
        self.assertEqual(body['options'], {})
        self.assertNotIn('options', self.store.get_status(body['id']))

    def test_bad_value(self):
        resp = self.post(llm='maybe')
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(self.store.list(), [])


if __name__ == '__main__':
    unittest.main()
