"""
Загрузка готового итогового JSON — без распознавания.

Зачем: открыть в просмотре разбор, сделанный в другом месте (например,
другим OCR, но в нашем формате 1.3), так же, как наш: скан слева,
результат справа, подсветка, слои и ссылки на блоки.

Что делаем:
  1. проверяем, что JSON в нашем формате: есть страницы, у каждой — номер,
     размер и блоки (segments или lines);
  2. делаем картинки страниц ровно того размера, что записан в JSON
     (pages[].width × pages[].height): координаты в JSON относятся к нему.
     Источник картинки — документ, приложенный к JSON (PDF, PNG, JPG). Лист,
     который при разборе выравнивали (deskew_angle), поворачиваем на тот же
     угол. Документа нет — страница белая того же размера: подсветка и
     результат видны, только без скана;
  3. сохраняем JSON под новым ID разбора. Меняются только id и ссылки на
     картинки страниц; прежний ID записывается в imported.original_id.

Сырого JSON у такого разбора нет: распознавания здесь не было.
"""

import io

from PIL import Image

from . import layers as layers_mod, storage


PAGE_IMAGE_URL = '/api/v1/parses/{id}/pages/{n}/image'
MAX_PAGE_SIDE = 12000          # защита от JSON с размером страницы «на весь диск»


class ImportFailed(ValueError):
    """JSON или документ не подходят. Текст — для человека."""


def load_json(data):
    import json
    try:
        result = json.loads(data.decode('utf-8-sig') if isinstance(data, bytes) else data)
    except (UnicodeDecodeError, ValueError) as exc:
        raise ImportFailed('Файл не читается как JSON: %s' % exc) from None
    return validate(unwrap(result))


def unwrap(data):
    """
    Итоговый JSON, завёрнутый в обёртку: {"id", "filename", "result": {…},
    "layers": [{"name", "result": {…}}, …]} — так выдаёт этапы обработки
    разбор на PaddleOCR (paddle -> geometry -> numbers -> letters). Берём
    итоговый result; какие этапы были в файле — пишем в imported.
    """
    if isinstance(data, dict) and 'pages' not in data and isinstance(data.get('result'), dict) \
            and 'pages' in data['result']:
        result = data['result']
        stages = [l for l in data.get('layers') or [] if isinstance(l, dict)]
        result['_wrapper'] = {'stages': [l.get('name') for l in stages], 'used': 'result'}
        if 'layers' not in result:
            # этапы обработки -> слои: каждый этап виден в просмотре отдельно
            result['layers'] = layers_mod.from_stages(result, stages)
        return result
    return data


def validate(result):
    """Проверяет, что это итоговый JSON нашего формата. Отдаёт его же."""
    if not isinstance(result, dict):
        raise ImportFailed('Ожидается итоговый JSON разбора — объект с полем pages')
    if result.get('kind') == 'ocr_raw':
        raise ImportFailed('Это сырой JSON (ответ OCR). Нужен итоговый JSON разбора')
    pages = result.get('pages')
    if not isinstance(pages, list) or not pages:
        raise ImportFailed('В JSON нет страниц (pages)')
    seen = set()
    for i, page in enumerate(pages, start=1):
        if not isinstance(page, dict):
            raise ImportFailed('pages[%d] — не объект' % i)
        n, w, h = page.get('number'), page.get('width'), page.get('height')
        if not isinstance(n, int) or n < 1:
            raise ImportFailed('pages[%d]: нет номера страницы (number)' % i)
        if n in seen:
            raise ImportFailed('Страница %d встречается дважды' % n)
        seen.add(n)
        if not all(isinstance(v, (int, float)) and 0 < v <= MAX_PAGE_SIDE for v in (w, h)):
            raise ImportFailed('Стр. %d: нет размера страницы (width, height) — без него '
                               'координаты не к чему привязать' % n)
        if not isinstance(page.get('segments'), list) and not isinstance(page.get('lines'), list):
            raise ImportFailed('Стр. %d: нет блоков текста (segments или lines)' % n)
    for key in ('documents', 'tables'):
        if key in result and not isinstance(result[key], list):
            raise ImportFailed('%s должен быть списком' % key)
    if 'layers' in result:
        try:
            layers_mod.validate(result['layers'])
        except layers_mod.LayersError as exc:
            raise ImportFailed('Слои (layers): %s' % exc) from None
    else:
        # слоёв в файле нет — строим наши из того, что в нём есть (без OCR:
        # сырого JSON у загруженного разбора нет)
        result['layers'] = layers_mod.build(result)
    return result


# --- картинки страниц ---------------------------------------------------------
def _fit(img, page):
    """Картинка ровно под размер страницы из JSON, с тем же выравниванием."""
    size = (int(page['width']), int(page['height']))
    if img.mode not in ('1', 'L', 'RGB'):
        img = img.convert('RGB')
    if img.size != size:
        img = img.resize(size, Image.LANCZOS)
    angle = float(page.get('deskew_angle') or 0)
    if angle:
        # Как при разборе: поворот вокруг центра, размер листа тот же,
        # углы, вышедшие за край, — белые
        white = 255 if img.mode in ('1', 'L') else (255, 255, 255)
        img = img.rotate(angle, resample=Image.BILINEAR, fillcolor=white)
    return img


def document_pages(path, ext, pages):
    """
    Картинки страниц документа {номер: PIL.Image}, каждая под свой размер из
    JSON. Страницы, которых в документе нет, — ошибка: подсветка легла бы не
    на тот лист.
    """
    wanted = sorted(p['number'] for p in pages)
    by_number = {p['number']: p for p in pages}
    images = {}
    if ext == 'pdf':
        from pdf2image import convert_from_path, pdfinfo_from_path
        try:
            total = int(pdfinfo_from_path(path).get('Pages') or 0)
        except Exception as exc:                       # битый PDF
            raise ImportFailed('PDF не открывается: %s' % exc) from None
        if wanted[-1] > total:
            raise ImportFailed('В JSON %d стр., а в PDF только %d — это другой документ?'
                               % (wanted[-1], total))
        for n in wanted:
            p = by_number[n]
            img = convert_from_path(path, first_page=n, last_page=n,
                                    size=(int(p['width']), int(p['height'])))[0]
            images[n] = _fit(img, p)
    else:
        if wanted != [1]:
            raise ImportFailed('Картинка — одна страница, а в JSON страниц %d. '
                               'Приложите PDF' % len(wanted))
        try:
            with Image.open(path) as img:
                img.load()
                images[1] = _fit(img, by_number[1])
        except OSError as exc:
            raise ImportFailed('Картинка не открывается: %s' % exc) from None
    return images


def blank_pages(pages):
    """Документа нет — белые страницы того же размера."""
    return {p['number']: Image.new('L', (int(p['width']), int(p['height'])), 255) for p in pages}


# --- сохранение ----------------------------------------------------------------
def summary_of(result):
    """Краткий итог для истории: из JSON, а если его нет — по полям."""
    s = result.get('summary')
    if isinstance(s, dict):
        return s
    docs = [d for d in result.get('documents') or [] if isinstance(d, dict)]
    return {'documents': len(docs),
            'fields': sum(len(d.get('fields') or []) for d in docs),
            'document_type': (docs[0].get('type') if docs else None)}


def import_result(store, json_bytes, json_name, document=None):
    """
    Сохраняет готовый JSON как разбор. document — (имя, байты) или None.
    Отдаёт ID нового разбора. Ошибки формата — ImportFailed.
    """
    result = load_json(json_bytes)
    pages = result['pages']

    if document:
        doc_name, doc_bytes = document
        ext = storage.extension_of(doc_name)
        if ext not in storage.ALLOWED_EXTENSIONS:
            raise ImportFailed('Документ должен быть PDF, PNG или JPG: %s' % doc_name)
        filename = doc_name
    else:
        filename = ((result.get('source') or {}).get('filename') if isinstance(
            result.get('source'), dict) else None) or json_name or 'result.json'
        ext, doc_bytes = 'json', json_bytes

    # Разбор заводится сразу «упавшим»: если сервис остановят посреди
    # загрузки, обработчик очереди не примет его за документ для OCR
    def save_source(path):
        with open(path, 'wb') as f:
            f.write(doc_bytes)

    parse_id = store.create(filename, save_source,
                            source_ext=ext,
                            status=storage.FAILED, error='Загрузка JSON не завершена')
    try:
        if document:
            images = document_pages(store.source_path(parse_id), ext, pages)
        else:
            images = blank_pages(pages)
        for n, img in images.items():
            img.save(store.page_image_target(parse_id, n), 'PNG')

        original_id = result.get('id')
        result['id'] = parse_id
        result['status'] = storage.DONE
        for page in pages:
            page['image_url'] = PAGE_IMAGE_URL.format(id=parse_id, n=page['number'])
        wrapper = result.pop('_wrapper', None)
        result['imported'] = {
            'original_id': original_id,
            # файл был обёрткой с этапами обработки — взят итоговый result
            'stages': wrapper['stages'] if wrapper else None,
            'json_file': json_name,
            'document': filename if document else None,
            'at': storage.now_iso(),
        }
        if not document:
            warnings = result.get('warnings') if isinstance(result.get('warnings'), list) else []
            result['warnings'] = warnings + ['Загружен только JSON, без документа: '
                                             'страницы белые, скана нет.']
        store.save_result(parse_id, result)
    except Exception:
        store.delete(parse_id)                  # не оставляем полузагруженный разбор
        raise

    now = storage.now_iso()
    store.update_status(parse_id, status=storage.DONE, error=None, started_at=now,
                        finished_at=now, summary=summary_of(result),
                        imported={'original_id': original_id, 'json_file': json_name,
                                  'with_document': bool(document)})
    return parse_id
