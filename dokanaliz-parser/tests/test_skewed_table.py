"""
Отчёт о прибылях и убытках со скана, лежащего с наклоном.

Случай с сайта SMART Партнёр (ОПУ за 2025 год): лист отсканирован под углом
0,7°, и сетка таблицы не находилась — таблицы не было, связанные значения
не выводились, модель склеивала код строки с числами («010 6 265 3 918»).
Плюс у отчёта о прибылях коды строк 010..090 с ведущим нулём, а принимались
только коды от 100.
"""
import unittest

import cv2
import numpy as np

from tests.helpers import ROOT  # noqa: F401  (настраивает пути)
import rule_fields as rf
from ocr.ocr_module import OCRModule
from parser_service import result_schema, structure
from tests.test_structure import COLS, ROWS, row, words


def ruled_sheet(angle):
    """Лист A4 при 300 dpi с таблицей 40x4 во всю ширину и линейками в 2 пикселя, как у ОПУ, повёрнутый на angle°."""
    h, w = 3508, 2480
    img = np.full((h, w), 255, np.uint8)
    xs = [80, 1260, 1420, 1900, 2370]
    ys = list(range(1000, 1000 + 41 * 55, 55))
    for y in ys:
        cv2.line(img, (xs[0], y), (xs[-1], y), 0, 2)
    for x in xs:
        cv2.line(img, (x, ys[0]), (x, ys[-1]), 0, 2)
    turn = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    return cv2.warpAffine(img, turn, (w, h), borderValue=255)


class DeskewTest(unittest.TestCase):
    def setUp(self):
        self.ocr = OCRModule()

    def test_skewed_sheet_has_no_grid_until_straightened(self):
        sheet = ruled_sheet(0.7)
        self.assertIsNone(self.ocr.table_grid(self.ocr.preprocess(sheet)))
        straight, angle = self.ocr.deskew(sheet)
        self.assertAlmostEqual(abs(angle), 0.7, delta=0.1)
        grid = self.ocr.table_grid(self.ocr.preprocess(straight))
        self.assertIsNotNone(grid)
        self.assertEqual(len(grid['cols']), 5)
        self.assertEqual(straight.shape, sheet.shape)                # размер листа тот же

    def test_straight_sheet_is_not_touched(self):
        sheet = ruled_sheet(0)
        same, angle = self.ocr.deskew(sheet)
        self.assertEqual(angle, 0.0)
        self.assertIs(same, sheet)

    def test_sheet_without_lines_is_not_touched(self):
        receipt = np.full((1200, 800), 255, np.uint8)
        cv2.putText(receipt, 'PRIORBANK 258.00 BYN', (50, 200), cv2.FONT_HERSHEY_SIMPLEX, 1.5, 0, 3)
        _, angle = self.ocr.deskew(receipt)
        self.assertEqual(angle, 0.0)


class ProfitReportCodesTest(unittest.TestCase):
    def test_codes_with_leading_zero(self):
        for code in ('010', '020', '090', '100', '260'):
            self.assertTrue(rf._is_row_code(code), code)
        for text in ('1', '10', '2025', '(250)', '6 265'):
            self.assertFalse(rf._is_row_code(text), text)

    def test_profit_rows_are_items_not_header(self):
        blocks = (
            words('Наименование показателей', 15, 105) + words('Код', 405, 105)
            + words('За январь - декабрь 2025 г.', 475, 105)
            + words('За январь - декабрь 2024 г.', 645, 105)
            + row(1, (0, '1'), (1, '2'), (2, '3'), (3, '4'))
            + row(2, (0, 'Выручка'), (1, '010'), (2, '6 265'), (3, '3 918'))
            + row(3, (0, 'Себестоимость'), (1, '020'), (2, '(250)'), (3, '(302)'))
            + row(4, (0, 'Валовая прибыль'), (1, '030'), (2, '6 015'), (3, '3 616'))
            + row(5, (0, 'Управленческие расходы'), (1, '040'), (2, '(1 066)'), (3, '(673)'))
            + row(6, (0, 'Расходы на реализацию'), (1, '050'), (2, '-'), (3, '-'))
        )
        table = structure.page_table(blocks, {'rows': ROWS, 'cols': COLS}, page=1)
        rows = {r['code']: r for r in table['rows'] if r['code']}
        self.assertEqual(sorted(rows), ['010', '020', '030', '040', '050'])
        self.assertEqual(rows['010']['kind'], 'item')
        self.assertEqual(rows['010']['label'], 'Выручка')
        values = [c['value'] for c in rows['010']['cells'] if c['column'] >= 2]
        self.assertEqual(values, [6265, 3918])

    def test_address_above_gap_is_not_column_header(self):
        """Адрес доходит до графы кодов, но отделён от шапки пустым рядом."""
        blocks = (
            row(2, (0, 'Выручка'), (1, '010'), (2, '6 265'), (3, '3 918'))
            + row(3, (0, 'Себестоимость'), (1, '020'), (2, '(250)'), (3, '(302)'))
            + row(4, (0, 'Валовая прибыль'), (1, '030'), (2, '6 015'), (3, '3 616'))
            + row(5, (0, 'Управленческие расходы'), (1, '040'), (2, '(1 066)'), (3, '(673)'))
            + row(1, (0, 'Показатель'), (1, 'Код'), (2, 'За 2025 г.'), (3, 'За 2024 г.'))
            + words('Адрес', 15, 15) + words('пом.219', COLS[1] + 5, 15)   # ряд 10..40
        )                                                                  # ряд 40..100 пуст
        grid = {'rows': [10, 40] + ROWS, 'cols': COLS}
        table = structure.page_table(blocks, grid, page=1)
        headers = [c['header'] for c in table['columns']]
        self.assertEqual(headers, ['Показатель', 'Код', 'За 2025 г.', 'За 2024 г.'])
        kinds = {r['label']: r['kind'] for r in table['rows']}
        self.assertEqual(kinds['Адрес'], 'other')


class NextPageHeaderTest(unittest.TestCase):
    def table(self, header):
        roles = ['label', 'code', 'value', 'value']
        return {'page': 1, 'columns': [
            {'index': i, 'role': r, 'header': header[i] if header else None,
             'period': ('2025', '2024')[i - 2] if header and i >= 2 else None, 'number': None}
            for i, r in enumerate(roles)]}

    def test_continuation_takes_header_of_previous_page(self):
        first = self.table(['Показатель', 'Код', 'За 2025 г.', 'За 2024 г.'])
        second = self.table(None)
        second['page'] = 2
        result_schema._continue_header(first, second)
        self.assertEqual([c['header'] for c in second['columns']],
                         ['Показатель', 'Код', 'За 2025 г.', 'За 2024 г.'])
        self.assertEqual(second['columns'][2]['period'], '2025')
        self.assertEqual(second['columns'][2]['header_page'], 1)

    def test_own_header_is_kept(self):
        first = self.table(['Показатель', 'Код', 'За 2025 г.', 'За 2024 г.'])
        second = self.table(['Активы', 'Код', 'На 30.06.2026', 'На 31.12.2025'])
        result_schema._continue_header(first, second)
        self.assertEqual(second['columns'][2]['header'], 'На 30.06.2026')


if __name__ == '__main__':
    unittest.main()
