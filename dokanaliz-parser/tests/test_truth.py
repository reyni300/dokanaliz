"""
Сверка с эталоном (parser_service/truth.py): доля верно прочитанного —
верно / проверено, без весов и штрафов.
"""
import io
import json
import os
import shutil
import tempfile
import unittest

from tests.helpers import ROOT  # noqa: F401  (настраивает пути)
from parser_service import storage, truth
from parser_service.api import create_app
from parser_service.storage import ParseStore


def result():
    """Разбор: одна таблица на стр. 1 (110, 120, 130), два реквизита."""
    def row(i, code, label, a, b):
        cells = [{'column': 0, 'text': label, 'bbox': {'x': 100, 'y': 1000 + 80 * i, 'w': 400, 'h': 40}},
                 {'column': 1, 'text': code}]
        for c, v in ((2, a), (3, b)):
            if v is not None:
                cells.append({'column': c, 'text': v,
                              'bbox': {'x': 1500 + 500 * (c - 2), 'y': 1000 + 80 * i, 'w': 100, 'h': 40}})
        return {'index': i, 'kind': 'item', 'code': code, 'label': label, 'cells': cells,
                'bbox': {'x': 100, 'y': 1000 + 80 * i, 'w': 2280, 'h': 80}}
    return {
        'id': 'a' * 32, 'source': {'filename': 'balans.pdf'},
        'tables': [{'page': 1, 'label_column': 0, 'code_column': 1,
                    'columns': [{'index': 0, 'role': 'label', 'bbox': {'x': 100, 'y': 1000, 'w': 1100, 'h': 400}},
                                {'index': 1, 'role': 'code', 'bbox': {'x': 1200, 'y': 1000, 'w': 200, 'h': 400}},
                                {'index': 2, 'role': 'value', 'bbox': {'x': 1400, 'y': 1000, 'w': 500, 'h': 400}},
                                {'index': 3, 'role': 'value', 'bbox': {'x': 1900, 'y': 1000, 'w': 480, 'h': 400}}],
                    'rows': [row(0, '110', 'Основные средства', '1 169', '323'),
                             row(1, '120', 'Нематериальные активы', '5r00', '51'),
                             row(2, '130', 'Доходные вложения', None, '-')]}],
        'documents': [{'page': 1, 'fields': [
            {'name': 'org', 'label': 'Организация', 'value': 'ООО «СМАРТ Партнер»',
             'bbox': {'x': 500, 'y': 500, 'w': 600, 'h': 40}},
            {'name': 'unp', 'label': 'Учетный номер плательщика', 'value': '191766663',
             'bbox': {'x': 500, 'y': 560, 'w': 300, 'h': 40}},
            {'name': 'v110', 'label': 'Основные средства', 'value': '1169',
             'table_cell': {'row_code': '110'}}]}],
        'layers': [],
    }


TRUTH = {
    'document': 'balans.pdf',
    'fields': {'Организация': 'ООО «СМАРТ Партнёр»', 'Учетный номер плательщика': '191 766 663'},
    'tables': [{'page': 1, 'rows': [
        {'code': '110', 'label': 'Основные средства', 'values': ['1 169', '323']},
        {'code': '120', 'label': 'Нематериальные активы', 'values': ['5 100', '51']},
        {'code': '130', 'label': 'Доходные вложения в материальные активы', 'values': ['-', '-']},
        {'code': '140', 'label': 'Вложения в долгосрочные активы', 'values': ['18', '-']},
    ]}],
}


class CompareTest(unittest.TestCase):
    def test_real_share_of_correct(self):
        acc = truth.compare(result(), truth.validate(TRUTH))
        stats = {s['name']: (s['ok'], s['total']) for s in acc['stats']}
        self.assertEqual(stats, {'rows': (3, 4),           # 140 не найдена
                                 'labels': (2, 4),         # 130 — короче эталона, 140 нет
                                 'numbers': (3, 5),        # «5r00» != «5 100», «18» в ненайденной строке
                                 'dashes': (1, 3),         # 130/1 — в разборе пусто: прочерк не найден; 140/2 — нет строки
                                 'fields': (2, 2)})        # «Партнер» ≈ «Партнёр», пробелы в номере
        self.assertEqual((acc['ok'], acc['total']), (11, 18))
        self.assertEqual(acc['percent'], round(100 * 11 / 18, 1))
        kinds = sorted(e['kind'] for e in acc['errors'])
        self.assertEqual(kinds, ['название', 'прочерк', 'строка не найдена', 'число'])
        dash = next(e for e in acc['errors'] if e['kind'] == 'прочерк')
        self.assertEqual((dash['where'], dash['expected'], dash['got']), ('строка 130, графа 1', '-', ''))
        num = next(e for e in acc['errors'] if e['kind'] == 'число')
        self.assertEqual((num['expected'], num['got'], num['where']), ('5 100', '5r00', 'строка 120, графа 1'))
        self.assertEqual(num['x'], 1500)                  # рамка ошибки — рамка ячейки

    def test_template_matches_own_result(self):
        draft = truth.template(result())
        self.assertEqual([r['code'] for r in draft['tables'][0]['rows']], ['110', '120', '130'])
        # непрочитанная ячейка — пустая, а не «-»: пропущенный прочерк не маскируется
        self.assertEqual(draft['tables'][0]['rows'][2]['values'], ['', '-'])
        self.assertNotIn('Основные средства', draft['fields'])          # значение таблицы — не реквизит
        acc = truth.compare(result(), truth.validate(draft))
        self.assertEqual(acc['percent'], 100.0)

    def test_validate(self):
        for bad in ({}, {'tables': 'x'}, {'tables': [{'rows': []}]},
                    {'tables': [{'page': 1, 'rows': [{'label': 'без кода'}]}]}):
            with self.assertRaises(truth.TruthError):
                truth.validate(bad)

    def test_numbers_normalized(self):
        self.assertEqual(truth.norm_number('(1 066)'), '-1066')
        self.assertEqual(truth.norm_number('—'), '-')
        self.assertEqual(truth.norm_number('3 326'), truth.norm_number('3326'))


class NoWorker:
    current = None

    def submit(self, parse_id):
        pass

    def queue_position(self, parse_id):
        return None

    def queue_length(self):
        return 0


class ApiTruthTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.store = ParseStore(os.path.join(self.tmp, 'parses'))

        def save(path):
            with open(path, 'wb') as f:
                f.write(b'x')
        self.pid = self.store.create('balans.pdf', save)
        self.store.save_result(self.pid, result())
        self.store.update_status(self.pid, status=storage.DONE)
        self.client = create_app(self.store, NoWorker()).test_client()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def url(self, tail=''):
        return '/api/v1/parses/%s%s' % (self.pid, tail)

    def test_upload_and_result_has_accuracy(self):
        resp = self.client.post(self.url('/truth'), data={'file': (io.BytesIO(
            json.dumps(TRUTH, ensure_ascii=False).encode()), 'truth.json')},
            content_type='multipart/form-data')
        self.assertEqual(resp.status_code, 200, resp.get_data(as_text=True))
        self.assertEqual(resp.get_json()['ok'], 11)
        body = self.client.get(self.url('/result')).get_json()
        self.assertEqual(body['accuracy']['total'], 18)
        layer = next(l for l in body['layers'] if l['id'] == 'truth_errors')
        self.assertTrue(any('5r00' in i['label'] for i in layer['items']))
        self.assertEqual(self.client.get(self.url('/truth')).get_json()['document'], 'balans.pdf')
        self.assertEqual(self.client.delete(self.url('/truth')).status_code, 204)
        self.assertNotIn('accuracy', self.client.get(self.url('/result')).get_json())

    def test_template(self):
        resp = self.client.get(self.url('/truth/template'))
        self.assertEqual(resp.status_code, 200)
        self.assertIn('attachment', resp.headers['Content-Disposition'])
        self.assertEqual(resp.get_json()['tables'][0]['rows'][0]['code'], '110')

    def test_bad_truth(self):
        resp = self.client.post(self.url('/truth'), json={'tables': 'нет'})
        self.assertEqual(resp.status_code, 422)
        self.assertEqual(self.client.get(self.url('/truth')).status_code, 404)


if __name__ == '__main__':
    unittest.main()
