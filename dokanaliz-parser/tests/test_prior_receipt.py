"""
Квитанция Приорбанка целиком — все слова, как их распознал Tesseract у
пользователя (tests/fixtures/prior_words.py). Проверяем то, что было видно
при сравнении сырого и обработанного JSON:

- из логотипа банка не получаются поля («LLOE Li OME (OEE» = «PREY»,
  «Открытое акционерное общество» = «Group»);
- обрывки линий («a ee ee a a», «+») не попадают в текст страницы;
- значение, перенесённое на следующую строку, дочитывается целиком;
- «BYN», прочитанное как «ВУ», в значении поля исправляется.
"""

import os
import shutil
import tempfile
import unittest

from PIL import Image

from tests.helpers import ROOT  # noqa: F401  (настраивает пути и заглушки)
from tests.fixtures.prior_words import HEIGHT, WIDTH, blocks
from tests.test_parse_pipeline import FakeClassifier, FakeLLM


class PriorOCR:
    def extract(self, file_path, pages_dir=None):
        from ocr.ocr_module import OCRModule
        b = blocks()
        return {'pages': [{'page': 1, 'text': OCRModule._text_from_blocks(b), 'blocks': b,
                           'grid': None, 'png_path': file_path,
                           'img_width': WIDTH, 'img_height': HEIGHT}],
                'timestamp': 'test', 'ocr_engine': 'Tesseract 5.5.0'}


# Что вернула модель на этой квитанции у пользователя
MODEL = {
    '_page': 1, 'total': '258.00', 'currency': 'BYN', 'date': '07.02.2022',
    'company': 'Общество с ограниченной ответственностью Датком Столица',
    'invoice_number': '547788888', 'vat': None, 'document_type': 'Банковская квитанция',
    'extra_fields': {'Номер карт-чека': '547788888', 'Дата': '07.02.2022 09:41:40',
                     'Карта': 'Дебетовая карта (**** 0000)', 'Плательщик': 'Иван Иван Иванович'},
}


class PriorReceiptTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from parser_service.pipeline import DocumentPipeline
        cls.tmp = tempfile.mkdtemp()
        work_dir = os.path.join(cls.tmp, 'd' * 32)
        os.makedirs(work_dir)
        source = os.path.join(work_dir, 'source.png')
        Image.new('RGB', (WIDTH, HEIGHT), 'white').save(source)
        pipeline = DocumentPipeline()
        orch = pipeline.orchestrator
        orch.ocr = PriorOCR()
        orch.llm = pipeline.llm = FakeLLM([MODEL])
        orch.classifier = FakeClassifier()
        orch.translator = None
        cls.result = pipeline.run('d' * 32, source, 'Prior.pdf', work_dir)
        cls.fields = {f['name']: f for f in cls.result['documents'][0]['fields']}
        cls.text = cls.result['pages'][0]['text'].split('\n')

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_no_fields_from_logo(self):
        self.assertNotIn('LLOE Li OME (OEE', self.fields)
        self.assertNotIn('Открытое акционерное общество', self.fields)
        values = {str(f['value']) for f in self.fields.values()}
        self.assertNotIn('PREY', values)
        self.assertNotIn('Group', values)

    def test_real_pairs_without_colon_stay(self):
        self.assertEqual(self.fields['Услуга']['value'], 'Вывоз мусора')
        self.assertEqual(self.fields['Автооплата']['value'], 'Нет')
        self.assertEqual(self.fields['Лицевой счет']['value'], 'ORDER-365')
        self.assertEqual(self.fields['RRN']['value'], '203899067977')

    def test_line_scraps_are_not_text(self):
        self.assertNotIn('a ee ee a a', self.text)
        self.assertNotIn('+', self.text)
        self.assertNotIn('PREY', ' '.join(self.text))            # логотип выше двух строк

    def test_wide_spaced_title_is_one_block(self):
        line = next(l for l in self.result['pages'][0]['lines']
                    if l['text'].startswith('Открытое'))
        self.assertEqual(line['blocks'][0]['text'], 'Открытое акционерное общество')
        self.assertTrue(all(b['role'] == 'text' for b in line['blocks']))

    def test_value_continued_on_next_line(self):
        f = self.fields['Получатель платежа']
        self.assertEqual(f['value'], 'Общество с ограниченной ответственностью Датком Столица')
        self.assertEqual([p['occurrence'] for p in f['places']], [1, 1])      # две строки
        self.assertEqual(f['places'][0]['label']['text'], 'Получатель платежа:')
        self.assertNotIn('УНИ', ' '.join(p['text'] for p in f['places']))   # дальше не залезли

    def test_currency_misread_fixed_in_value_only(self):
        f = self.fields['Сумма']
        self.assertEqual(f['value'], '258.00 BYN')
        self.assertEqual([p['text'] for p in f['places']], ['258.00 ВУ'])   # рамки — как напечатано

    def test_every_box_is_an_ocr_word(self):
        words = {(w['x'], w['y'], w['w'], w['h'], w['text'])
                 for w in self.result['pages'][0]['words']}
        for f in self.fields.values():
            for b in f['boxes']:
                self.assertIn((b['x'], b['y'], b['w'], b['h'], b['text']), words)


class CurrencyFixTest(unittest.TestCase):
    def test_variants(self):
        from rule_fields import fix_currency
        self.assertEqual(fix_currency('258.00 ВУ'), '258.00 BYN')
        self.assertEqual(fix_currency('258.00 BY'), '258.00 BYN')
        self.assertEqual(fix_currency('258 ВУН'), '258 BYN')
        self.assertEqual(fix_currency('258.0 BYM'), '258.0 BYN')
        for same in ('258.00 BYN', '100 USD', 'Вывоз мусора', 'ORDER-365', '1 400'):
            self.assertEqual(fix_currency(same), same)


if __name__ == '__main__':
    unittest.main()
