"""
HTTP API сервиса разбора. Договор описан в docs/parser_api.md.

    POST   /api/v1/parses                        принять файл, вернуть ID
    POST   /api/v1/parses/import                 готовый итоговый JSON (+ документ) -> ID
    GET    /api/v1/parses                        список разборов
    GET    /api/v1/parses/<id>                   статус; когда готово — и результат
    GET    /api/v1/parses/<id>/result            только результат (JSON-файл)
    GET    /api/v1/parses/<id>/pages/<n>/image   картинка страницы
    DELETE /api/v1/parses/<id>                   удалить разбор
    GET    /api/v1/health                        жив ли сервис
"""

import json
import os

import requests
from flask import Flask, jsonify, request, send_file
from werkzeug.exceptions import HTTPException, RequestEntityTooLarge

from . import __version__, block_ids, coverage, damage, importer, layers, storage, timing, truth
from .storage import ParseNotFound


API = '/api/v1'


def error(http_status, code, message, **extra):
    body = {'error': {'code': code, 'message': message}}
    body['error'].update(extra)
    return jsonify(body), http_status


def create_app(store, worker, max_upload_mb=25):
    app = Flask(__name__)
    app.config['MAX_CONTENT_LENGTH'] = max_upload_mb * 1024 * 1024
    app.json.ensure_ascii = False        # кириллица в ответах — как есть, не К
    app.json.sort_keys = False           # порядок полей — как в документе
    # JSON с отступами, как в файлах на диске: результат и сырой JSON
    # скачивают и читают глазами, одна строка в 100 КБ для этого не годится
    app.json.compact = False

    def links(parse_id):
        base = '%s/parses/%s' % (API, parse_id)
        return {'self': base, 'result': base + '/result', 'raw': base + '/raw'}

    def read_json(path):
        with open(path, encoding='utf-8') as f:
            return json.load(f)

    def raw_of(parse_id):
        path = store.raw_path(parse_id)
        return read_json(path) if path else None

    def with_ids(parse_id, result):
        """
        Результат с ID блоков. Разборы, сделанные до появления ID, получают
        их здесь, при выдаче: ID зависят только от порядка блоков на
        странице, поэтому совпадают с теми, что дал бы новый разбор.
        """
        if result is None:
            return result
        raw = None
        if not block_ids.has_ids(result):
            raw = raw_of(parse_id)
            block_ids.ensure_result_ids(result, raw)
        if 'layers' not in result:
            # слои — в самом JSON: разбор, сделанный до них, получает их здесь
            layers.ensure(result, raw if raw is not None else raw_of(parse_id))
        # время по шагам и слоям — из timing.json рядом с разбором
        timing.apply(result, store.work_dir(parse_id))
        # доля реально обработанного: у старых разборов считается здесь, по картинкам страниц
        coverage.apply(result, store.work_dir(parse_id),
                       lambda n: store.page_image_path(parse_id, n))
        # повреждения документа (damage.py): у старых разборов — здесь, по картинкам страниц
        damage.apply(result, store.work_dir(parse_id),
                     lambda n: store.page_image_path(parse_id, n))
        # есть эталон — сколько прочитано верно (truth.py)
        truth.apply(result, store.work_dir(parse_id))
        return result

    def status_view(status, with_result=True):
        view = {
            'id': status['id'],
            'status': status['status'],
            'filename': status.get('filename'),
            'size_bytes': status.get('size_bytes'),
            'created_at': status.get('created_at'),
            'started_at': status.get('started_at'),
            'finished_at': status.get('finished_at'),
            'queue_position': worker.queue_position(status['id']),
            'error': status.get('error'),
            'summary': status.get('summary'),
            # разбор загружен готовым JSON, а не распознан здесь
            'imported': status.get('imported'),
            # настройки разбора: {"llm": false} — без модели
            'options': status.get('options') or {},
            # сырой ответ OCR готов раньше результата — сразу после распознавания
            'raw_ready': store.raw_path(status['id']) is not None,
            'links': links(status['id']),
        }
        if status['status'] == storage.FAILED and status.get('logs'):
            view['logs'] = status['logs']
        if with_result and status['status'] == storage.DONE:
            view['result'] = with_ids(status['id'], store.get_result(status['id']))
        return view

    # --- ошибки единым форматом ---------------------------------------------
    @app.errorhandler(ParseNotFound)
    def _not_found(_exc):
        return error(404, 'not_found', 'Разбор с таким ID не найден')

    @app.errorhandler(RequestEntityTooLarge)
    def _too_large(_exc):
        return error(413, 'file_too_large', 'Файл больше %d МБ' % max_upload_mb)

    @app.errorhandler(HTTPException)
    def _http(exc):
        return error(exc.code, exc.name.lower().replace(' ', '_'), exc.description)

    @app.errorhandler(Exception)
    def _unexpected(exc):
        app.logger.exception('Необработанная ошибка')
        return error(500, 'internal_error', str(exc) or exc.__class__.__name__)

    # CORS: результат по ID может забрать и страница с другого адреса.
    @app.after_request
    def _cors(resp):
        resp.headers['Access-Control-Allow-Origin'] = '*'
        resp.headers['Access-Control-Allow-Methods'] = 'GET, POST, DELETE, OPTIONS'
        resp.headers['Access-Control-Allow-Headers'] = 'Content-Type'
        return resp

    # --- маршруты ------------------------------------------------------------
    @app.post(API + '/parses')
    def create_parse():
        file = request.files.get('file')
        if file is None:
            return error(400, 'file_missing', 'Файл не передан: ожидается поле формы "file"')
        if not file.filename:
            return error(400, 'file_missing', 'У файла нет имени')
        if storage.extension_of(file.filename) not in storage.ALLOWED_EXTENSIONS:
            return error(415, 'unsupported_format',
                         'Формат не поддерживается: %s' % file.filename,
                         allowed=list(storage.ALLOWED_EXTENSIONS))

        # llm=off — разбор без модели, только правила (сравнить скорость и качество)
        llm = (request.form.get('llm') or 'on').strip().lower()
        if llm not in ('on', 'off'):
            return error(400, 'bad_option', 'llm: ожидается on или off')
        parse_id = store.create(file.filename, file.save)
        if llm == 'off':
            store.update_status(parse_id, options={'llm': False})   # до очереди: обработчик прочтёт
        worker.submit(parse_id)
        resp = jsonify(status_view(store.get_status(parse_id), with_result=False))
        resp.status_code = 202
        resp.headers['Location'] = links(parse_id)['self']
        return resp

    @app.post(API + '/parses/import')
    def import_parse():
        """
        Готовый итоговый JSON -> разбор с ID, без распознавания. Поля формы:
        json — итоговый JSON (обязательно), file — документ, к которому он
        относится (PDF/PNG/JPG; без него страницы будут белыми).
        """
        js = request.files.get('json')
        if js is None or not js.filename:
            return error(400, 'json_missing', 'JSON не передан: ожидается поле формы "json"')
        doc = request.files.get('file')
        document = (doc.filename, doc.read()) if doc is not None and doc.filename else None
        try:
            parse_id = importer.import_result(store, js.read(), js.filename, document)
        except importer.ImportFailed as exc:
            return error(422, 'bad_import', str(exc))
        resp = jsonify(status_view(store.get_status(parse_id), with_result=False))
        resp.status_code = 201
        resp.headers['Location'] = links(parse_id)['self']
        return resp

    # --- эталон: что на самом деле в документе (truth.py) --------------------
    def done_result(parse_id):
        status = store.get_status(parse_id)
        if status['status'] != storage.DONE:
            return None
        return store.get_result(parse_id)

    @app.post(API + '/parses/<parse_id>/truth')
    def put_truth(parse_id):
        """Эталон к разбору: JSON в теле запроса или файлом в поле формы «file»."""
        result = done_result(parse_id)
        if result is None:
            return error(409, 'not_ready', 'Эталон загружается к готовому разбору')
        file = request.files.get('file')
        try:
            data = json.loads(file.read().decode('utf-8-sig')) if file else request.get_json(force=True)
            truth.validate(data)
        except (ValueError, UnicodeDecodeError) as exc:
            return error(422, 'bad_truth', 'Эталон не подходит: %s' % exc)
        truth.save(store.work_dir(parse_id), data)
        return jsonify(with_ids(parse_id, result).get('accuracy'))

    @app.get(API + '/parses/<parse_id>/truth')
    def get_truth(parse_id):
        path = os.path.join(store.work_dir(parse_id), truth.TRUTH_FILE)
        store.get_status(parse_id)                      # 404, если разбора нет
        if not os.path.isfile(path):
            return error(404, 'truth_not_found', 'К этому разбору эталон не загружен')
        return jsonify(read_json(path))

    @app.delete(API + '/parses/<parse_id>/truth')
    def delete_truth(parse_id):
        path = os.path.join(store.work_dir(parse_id), truth.TRUTH_FILE)
        store.get_status(parse_id)
        if os.path.isfile(path):
            os.remove(path)
        return '', 204

    @app.get(API + '/parses/<parse_id>/truth/template')
    def truth_template(parse_id):
        """Черновик эталона из самого разбора: сверить с документом и исправить."""
        result = done_result(parse_id)
        if result is None:
            return error(409, 'not_ready', 'Черновик эталона — из готового разбора')
        resp = jsonify(truth.template(with_ids(parse_id, result)))
        resp.headers['Content-Disposition'] = 'attachment; filename="truth_%s.json"' % parse_id
        return resp

    @app.get(API + '/parses')
    def list_parses():
        limit = request.args.get('limit', default=100, type=int)
        items = [status_view(s, with_result=False) for s in store.list(limit=max(1, limit))]
        return jsonify({'items': items, 'count': len(items)})

    @app.get(API + '/parses/<parse_id>')
    def get_parse(parse_id):
        return jsonify(status_view(store.get_status(parse_id)))

    @app.get(API + '/parses/<parse_id>/result')
    def get_result(parse_id):
        status = store.get_status(parse_id)
        if status['status'] != storage.DONE:
            return error(409, 'not_ready', 'Результата пока нет: разбор в состоянии "%s"'
                         % status['status'], status=status['status'])
        resp = jsonify(with_ids(parse_id, store.get_result(parse_id)))
        resp.headers['Cache-Control'] = 'no-cache'
        return resp

    @app.get(API + '/parses/<parse_id>/raw')
    def get_raw(parse_id):
        """Сырой JSON: ответ Tesseract до обработки (ocr_raw.json)."""
        status = store.get_status(parse_id)
        path = store.raw_path(parse_id)
        if not path:
            if status.get('imported'):
                return error(404, 'raw_not_found', 'Разбор загружен готовым JSON: '
                             'распознавания не было, сырого JSON нет')
            if status['status'] in (storage.QUEUED, storage.PROCESSING):
                return error(409, 'not_ready', 'Сырой JSON появится, когда закончится '
                             'распознавание текста', status=status['status'])
            return error(404, 'raw_not_found', 'Для этого разбора сырой JSON не сохранён: '
                         'разбор сделан до его появления или упал до распознавания')
        # ID блоков, строк и слов — и у сырого JSON, сохранённого до их появления
        resp = jsonify(block_ids.ensure_raw_ids(read_json(path)))
        resp.headers['Cache-Control'] = 'no-cache'
        return resp

    @app.get(API + '/parses/<parse_id>/pages/<int:page>/image')
    def get_page_image(parse_id, page):
        store.get_status(parse_id)                      # 404, если разбора нет
        path = store.page_image_path(parse_id, page)
        if not path:
            return error(404, 'page_not_found', 'Страницы %d нет или она ещё не готова' % page)
        return send_file(path, mimetype='image/png', max_age=3600)

    @app.delete(API + '/parses/<parse_id>')
    def delete_parse(parse_id):
        status = store.get_status(parse_id)
        if status['status'] == storage.PROCESSING:
            return error(409, 'busy', 'Разбор сейчас обрабатывается, удалить можно после')
        store.delete(parse_id)
        return '', 204

    @app.get(API + '/health')
    def health():
        return jsonify({
            'status': 'ok',
            'service': 'parser_service',
            'version': __version__,
            'queue_length': worker.queue_length(),
            'processing': worker.current,
            'llm': llm_health(),
        })

    return app


def llm_health():
    """
    Отвечает ли Ollama. Сервис работает и без неё (поля соберут правила),
    но об этом лучше знать до того, как отправлять документы.
    """
    host = os.environ.get('OLLAMA_HOST', 'http://localhost:11434').rstrip('/')
    if '://' not in host:
        host = 'http://' + host
    try:
        resp = requests.get(host + '/api/tags', timeout=1.5)
        models = [m.get('name') for m in resp.json().get('models', [])]
        return {'url': host, 'reachable': resp.ok, 'models': models}
    except (requests.RequestException, ValueError, AttributeError):
        return {'url': host, 'reachable': False, 'models': []}
