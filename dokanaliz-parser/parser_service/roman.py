"""
Римские номера разделов, которые OCR читает русскими буквами.

Tesseract с русским языком видит в «III» букву «Ш», в «IV» — «ТУ», в «II» —
«П» или «И», в «V» — «У», а «II.» в заголовке раздела бывает и «1.». Сам
распознаватель так ошибаться и будет, поэтому номер восстанавливается после
него — по смыслу, а не только по похожести букв:

  • «ИТОГО по разделу X» — номер раздела задаёт код строки на той же строке
    (190 → I, 290 → II, 490 → III, 590 → IV, 690 → V; так в бланке баланса);
  • «X. НАЗВАНИЕ РАЗДЕЛА» — номер задаёт название («КРАТКОСРОЧНЫЕ АКТИВЫ» —
    раздел II), иначе «1. КРАТКОСРОЧНЫЕ АКТИВЫ» не отличить от раздела I;
  • если ни кода, ни знакомого названия нет — по таблице похожих букв.

Заодно латинское «no» перед «разделу» становится «по».

Правится только слово, стоящее на месте номера раздела; прочитанное OCR
остаётся у слова в ocr_text.
"""

import re

from . import changes, structure

BY_CODE = {'190': 'I', '290': 'II', '490': 'III', '590': 'IV', '690': 'V'}

SECTIONS = [                       # раздел баланса -> номер
    (('ДОЛГОСРОЧН', 'АКТИВ'), 'I'),
    (('КРАТКОСРОЧН', 'АКТИВ'), 'II'),
    (('СОБСТВЕНН', 'КАПИТАЛ'), 'III'),
    (('ДОЛГОСРОЧН', 'ОБЯЗАТЕЛЬСТВ'), 'IV'),
    (('КРАТКОСРОЧН', 'ОБЯЗАТЕЛЬСТВ'), 'V'),
]

LOOKALIKE = {
    'I': 'I', '1': 'I', 'l': 'I', '|': 'I',
    'II': 'II', '11': 'II', 'П': 'II', 'И': 'II', 'Il': 'II',
    'III': 'III', '111': 'III', 'Ш': 'III', 'ШП': 'III', 'Ш1': 'III',
    'IV': 'IV', 'ТУ': 'IV', 'TV': 'IV', 'ТV': 'IV', 'ГУ': 'IV', 'IУ': 'IV', '1V': 'IV', 'TУ': 'IV',
    'V': 'V', 'У': 'V',
}


def _token(text):
    """Слово на месте номера: без точки и мусорных знаков по краям."""
    t = str(text or '').strip().strip('‘’`\'",;:')
    if len(t) > 1:
        t = t.lstrip('|')                # прилипшая линейка: «|1.»
    return t.rstrip('.').strip()


def _numeral_like(text):
    t = _token(text)
    return 0 < len(t) <= 4 and (t in LOOKALIKE or re.fullmatch(r'[IVXІ]+', t) is not None)


def _code_on_line(line):
    for b in line:
        digits = re.sub(r'\D', '', str(b.get('text', '')))
        if digits in BY_CODE and len(digits) == 3:
            return digits
    return None


def _section_numeral(words):
    title = ' '.join(str(b.get('text', '')) for b in words).upper()
    for keys, numeral in SECTIONS:
        if all(k in title for k in keys):
            return numeral
    return None


def _set(block, text, why):
    if block.get('text') != text:
        changes.mark(block, 'roman', block.get('text'), text, why)
        block.setdefault('ocr_text', block.get('text'))
        block['text'] = text
        return 1
    return 0


def fix_blocks(blocks):
    """Исправить номера разделов в словах страницы (на месте). Отдаёт, сколько слов исправлено."""
    words = [b for b in blocks if str(b.get('text', '')).strip()]
    heights = sorted(b.get('height', 0) for b in words)
    median = heights[len(heights) // 2] if heights else 0
    fixed = 0
    for line in structure._rows(words):
        # обрывки линеек («ee» высотой в пиксель) номером раздела не бывают
        line = [b for b in line if b.get('height', 0) >= 0.35 * median]
        for i, b in enumerate(line):
            text = str(b.get('text', ''))
            nxt = line[i + 1] if i + 1 < len(line) else None
            prev = line[i - 1] if i else None
            if text.strip().lower() in ('no', 'nо', 'пo') and nxt is not None \
                    and str(nxt.get('text', '')).lower().startswith('раздел'):
                fixed += _set(b, 'по', 'латинское «no» перед «разделу» — русское «по»')
            elif prev is not None and str(prev.get('text', '')).lower().startswith('раздел') \
                    and _numeral_like(text):
                code = _code_on_line(line)
                numeral = BY_CODE.get(code) or LOOKALIKE.get(_token(text))
                if numeral:
                    fixed += _set(b, numeral, 'итог раздела в строке %s — раздел %s' % (code, numeral)
                                  if code in BY_CODE else
                                  'после «разделу» стоит римский номер: «%s» — это %s' % (text, numeral))
            elif i == 0 and _numeral_like(text) and len(line) > 1 \
                    and str(line[1].get('text', '')).isupper():
                by_title = _section_numeral(line[1:])
                numeral = by_title or LOOKALIKE.get(_token(text))
                if numeral:
                    fixed += _set(b, numeral + '.', 'номер раздела по его названию («%s»)'
                                  % ' '.join(str(x.get('text', '')) for x in line[1:3])
                                  if by_title else 'римский номер, прочитанный русскими буквами')
    return fixed
