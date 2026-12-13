"""
Координаты без склейки (формат 1.3) и сырой ответ OCR.

Слова и координаты — с настоящей квитанции Приорбанка (Prior.pdf), на
которой ментор спросил: «x, y, w, h у „Номер карт-чека 547788888“ — это
координаты чего?». Теперь у подписи и у значения рамки свои, у значения,
которое встречается несколько раз, — рамка на каждое место.
"""

import json
import os
import shutil
import tempfile
import unittest

from PIL import Image

from tests.helpers import ROOT  # noqa: F401  (настраивает пути и заглушки)
from tests.test_parse_pipeline import FakeClassifier, FakeLLM, H, W, word


def w(text, x, y, width, height, conf=93):
    return word(text, x, y, width, height, conf)


PRIOR = [
    w('Номер', 209, 785, 150, 52), w('карт-чека', 374, 798, 217, 39),
    w('547788888', 797, 785, 242, 40, 96),
    w('Сумма', 212, 1333, 154, 48), w('258.00', 797, 1331, 147, 40, 96), w('BYN', 960, 1333, 61, 36),
    w('Детали', 209, 1610, 165, 49), w('платежа', 386, 1621, 187, 27),
    w('Чек', 209, 1731, 85, 38), w('547788888', 311, 1730, 242, 40),
    w('Получатель', 211, 2014, 264, 39), w('платежа:', 491, 2026, 185, 26),
    w('"Общество', 724, 2014, 223, 43), w('с', 964, 2027, 19, 25),
    w('ограниченной', 999, 2026, 317, 37),
    w('ответственностью', 212, 2082, 408, 26), w('"Датком', 655, 2070, 168, 48),
    w('Столица"",', 839, 2070, 229, 43), w('УНИ', 1098, 2070, 115, 38),
    w('192955209,', 1233, 2068, 240, 41),
    w('Сумма:', 212, 2422, 151, 46), w('258', 404, 2420, 79, 39), w('BYN', 500, 2422, 104, 36),
]
PW, PH = 2480, 3509

RECORD = {
    '_page': 1, 'total': '258.00', 'currency': 'BYN', 'date': None,
    'company': 'Общество с ограниченной ответственностью Датком Столица',
    'invoice_number': '547788888', 'vat': None, 'document_type': 'Банковская квитанция',
    'extra_fields': {'Номер карт-чека': '547788888'},
}


def raw_tesseract(words):
    """Ответ image_to_data, как его отдаёт pytesseract: блок 1, по строке на слово-ряд."""
    d = {k: [] for k in ('level', 'page_num', 'block_num', 'par_num', 'line_num', 'word_num',
                         'left', 'top', 'width', 'height', 'conf', 'text')}

    def add(level, b, ln, wn, x, y, ww, hh, conf, text):
        for k, v in zip(d, (level, 1, b, 1 if level >= 3 else 0, ln, wn, x, y, ww, hh, conf, text)):
            d[k].append(v)
    add(1, 0, 0, 0, 0, 0, PW, PH, -1, '')
    add(2, 1, 0, 0, 209, 785, 900, 100, -1, '')
    add(3, 1, 0, 0, 209, 785, 900, 100, -1, '')
    add(4, 1, 1, 0, 209, 785, 830, 52, -1, '')
    for i, b in enumerate(words[:3], start=1):
        add(5, 1, 1, i, b['left'], b['top'], b['width'], b['height'], b['confidence'], b['text'])
    add(5, 1, 1, 4, 1100, 790, 5, 5, -1, ' ')           # пустое «слово» Tesseract
    add(5, 1, 1, 5, 1200, 790, 60, 4, 0, '----')        # обрывок линейки — в сыром остаётся
    return d


class FakeOCR:
    def extract(self, file_path, pages_dir=None):
        from ocr.ocr_module import OCRModule
        return {
            'pages': [{
                'page': 1, 'text': OCRModule._text_from_blocks(PRIOR),
                'blocks': [dict(b) for b in PRIOR], 'grid': None, 'png_path': file_path,
                'img_width': PW, 'img_height': PH,
                'ocr_raw': {'psm': 3, 'remove_lines': False, 'data': raw_tesseract(PRIOR)},
            }],
            'timestamp': 'test', 'ocr_engine': 'Tesseract 5.5.0',
        }


class CoordinatesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from parser_service.pipeline import DocumentPipeline
        cls.tmp = tempfile.mkdtemp()
        cls.work_dir = os.path.join(cls.tmp, 'b' * 32)
        os.makedirs(cls.work_dir)
        source = os.path.join(cls.work_dir, 'source.png')
        Image.new('RGB', (PW, PH), 'white').save(source)
        pipeline = DocumentPipeline()
        orch = pipeline.orchestrator
        orch.ocr = FakeOCR()
        orch.llm = pipeline.llm = FakeLLM([RECORD])
        orch.classifier = FakeClassifier()
        orch.translator = None
        cls.result = pipeline.run('b' * 32, source, 'Prior.pdf', cls.work_dir)
        cls.fields = {f['name']: f for f in cls.result['documents'][0]['fields']}
        cls.lines = cls.result['pages'][0]['lines']

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def line(self, start):
        return next(l for l in self.lines if l['text'].startswith(start))

    def test_label_and_value_have_own_boxes(self):
        line = self.line('Номер карт-чека')
        self.assertEqual([(b['role'], b['text']) for b in line['blocks']],
                         [('label', 'Номер карт-чека'), ('value', '547788888')])
        label, value = line['blocks']
        self.assertEqual(label['bbox'], {'x': 209, 'y': 785, 'w': 382, 'h': 52})
        self.assertEqual(value['bbox'], {'x': 797, 'y': 785, 'w': 242, 'h': 40})
        self.assertEqual([x['text'] for x in label['words']], ['Номер', 'карт-чека'])
        # одно число — значение двух полей: номер счёта и «Номер карт-чека»
        self.assertEqual(set(value['fields']), {'invoice_number', 'extra::Номер карт-чека'})

    def test_line_without_pair_is_text(self):
        line = self.line('Детали платежа')
        self.assertEqual([(b['role'], b['text']) for b in line['blocks']], [('text', 'Детали платежа')])

    def test_every_place_of_value_separately(self):
        total = self.fields['total']
        self.assertEqual([(p['text'], p['bbox']['x'], p['occurrence']) for p in total['places']],
                         [('258.00', 797, 1), ('258', 404, 2)])
        self.assertEqual([p['label']['text'] for p in total['places']], ['Сумма', 'Сумма:'])
        self.assertEqual(total['places'][0]['label']['bbox'], {'x': 212, 'y': 1333, 'w': 154, 'h': 48})
        # bbox поля — рамка первого места, а не одна рамка через полстраницы
        self.assertEqual(total['bbox'], {'x': 797, 'y': 1331, 'w': 147, 'h': 40})

    def test_value_on_two_lines_is_one_occurrence_two_boxes(self):
        company = self.fields['company']
        self.assertEqual([p['occurrence'] for p in company['places']], [1, 1])
        first, second = company['places']
        self.assertEqual(first['text'], '"Общество с ограниченной')
        self.assertEqual(first['label']['text'], 'Получатель платежа:')
        self.assertTrue(second['text'].startswith('ответственностью'))
        self.assertIsNone(second['label'])              # продолжение: подпись у первой части
        self.assertEqual(first['bbox']['x'], 724)        # рамка не залезает на подпись
        self.assertEqual(second['bbox']['y'], 2070)

    def test_place_boxes_are_ocr_words(self):
        words = {(x['x'], x['y'], x['w'], x['h'], x['text']) for x in self.result['pages'][0]['words']}
        for f in self.fields.values():
            for p in f['places']:
                for x in p['words']:
                    self.assertIn((x['x'], x['y'], x['w'], x['h'], x['text']), words)

    def test_raw_ocr_saved_as_tree(self):
        with open(os.path.join(self.work_dir, 'ocr_raw.json'), encoding='utf-8') as f:
            raw = json.load(f)
        self.assertEqual(raw['kind'], 'ocr_raw')
        self.assertEqual(raw['ocr'], 'Tesseract 5.5.0')
        page = raw['pages'][0]
        self.assertEqual((page['width'], page['height']), (PW, PH))
        self.assertEqual(page['mode'], {'psm': 3, 'remove_table_lines': False})
        block = page['blocks'][0]
        self.assertEqual(block['bbox'], {'x': 209, 'y': 785, 'w': 900, 'h': 100})
        line = block['lines'][0]
        self.assertEqual(line['bbox'], {'x': 209, 'y': 785, 'w': 830, 'h': 52})
        self.assertEqual([x['text'] for x in line['words']],
                         ['Номер', 'карт-чека', '547788888', '----'])   # мусор остаётся, пустое — нет
        self.assertEqual(line['words'][0], {'text': 'Номер', 'x': 209, 'y': 785, 'w': 150, 'h': 52,
                                            'confidence': 93, 'id': 'p1-r1-l1-w1'})   # у слова свой ID


class RawTreeTest(unittest.TestCase):
    def test_no_data(self):
        from parser_service.ocr_raw import page_tree
        self.assertEqual(page_tree(None), [])

    def test_confidence_minus_one_is_none(self):
        from parser_service.ocr_raw import _conf
        self.assertIsNone(_conf(-1))
        self.assertEqual(_conf('96.5'), 96.5)
        self.assertEqual(_conf(90.0), 90)


if __name__ == '__main__':
    unittest.main()
