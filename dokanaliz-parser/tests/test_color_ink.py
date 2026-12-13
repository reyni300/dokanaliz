"""
Цветные чернила (синяя печать, подпись) убираются перед распознаванием
(OCRModule.remove_color_ink): Tesseract больше не читает их как буквы.
"""
import unittest

import numpy as np

from tests.helpers import ROOT  # noqa: F401  (настраивает пути)
from ocr.ocr_module import OCRModule, config


def sheet():
    """Белый лист: чёрная буква, синяя печать, буква под печатью, бледный край печати."""
    img = np.full((60, 120, 3), 255, np.uint8)
    img[10:20, 10:20] = (15, 15, 15)          # чёрный текст
    img[10:20, 40:60] = (60, 90, 190)         # синяя печать
    img[12:16, 44:48] = (20, 22, 30)          # буква под печатью: тёмная, почти бесцветная
    img[10:20, 60:62] = (170, 175, 190)       # бледный край штриха печати
    img[40:50, 90:100] = (180, 180, 180)      # серое пятно далеко от печати
    return img


class ColorInkTest(unittest.TestCase):
    def setUp(self):
        self.ocr = OCRModule()
        self.saved = dict(config['ocr'])
        config['ocr']['remove_color_ink'] = True

    def tearDown(self):
        config['ocr'].clear()
        config['ocr'].update(self.saved)

    def test_stamp_removed_text_kept(self):
        out = self.ocr.remove_color_ink(sheet())
        self.assertTrue((out[10:20, 10:20] == 15).all())          # чёрный текст на месте
        self.assertTrue((out[10:12, 40:60] == 255).all())         # печати нет
        self.assertTrue((out[12:16, 44:48] == (20, 22, 30)).all())  # буква под печатью цела
        self.assertTrue((out[10:20, 60:62] == 255).all())         # и бледного края нет
        self.assertTrue((out[40:50, 90:100] == 180).all())        # серое вдали не трогаем

    def test_black_and_white_scan_unchanged(self):
        gray = np.full((30, 30, 3), 200, np.uint8)
        gray[5:10, 5:10] = 0
        self.assertIs(self.ocr.remove_color_ink(gray), gray)
        g2 = np.full((30, 30), 200, np.uint8)
        self.assertIs(self.ocr.remove_color_ink(g2), g2)

    def test_can_be_switched_off(self):
        config['ocr']['remove_color_ink'] = False
        img = sheet()
        self.assertIs(self.ocr.remove_color_ink(img), img)

    def test_page_image_for_viewer_not_changed(self):
        img = sheet()
        before = img.copy()
        self.ocr.preprocess(img)
        self.assertTrue((img == before).all())                    # чистится копия для OCR


if __name__ == '__main__':
    unittest.main()
