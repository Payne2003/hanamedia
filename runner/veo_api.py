"""Google Gemini API video generation and download."""
import json
import re
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from .ai_api import NoRedirect
from .muse import valid_mp4

BASE = 'https://generativelanguage.googleapis.com/v1beta/'
MODELS = {'Veo 3.1 - Fast': 'veo-3.1-fast-generate-preview',
          'Veo 3.1 - Quality': 'veo-3.1-generate-preview'}
OPERATION = re.compile(r'models/[a-zA-Z0-9._-]+/operations/[a-zA-Z0-9._-]+')


def request(method, url, key, payload=None):
    parsed = urlsplit(url)
    if parsed.scheme != 'https' or parsed.hostname != 'generativelanguage.googleapis.com' or parsed.username or parsed.port:
        raise ValueError('Địa chỉ API video không hợp lệ.')
    data = None if payload is None else json.dumps(payload).encode('utf-8')
    headers = {'x-goog-api-key': key}
    if data is not None:
        headers['Content-Type'] = 'application/json'
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=60) as response:
            return response.read(201_000_000)
    except urllib.error.HTTPError as error:
        if method == 'GET' and error.code in (301, 302, 303, 307, 308):
            target = urljoin(url, error.headers.get('Location', ''))
            destination = urlsplit(target)
            if destination.scheme == 'https' and destination.hostname == 'storage.googleapis.com' and not destination.username and not destination.port:
                try:
                    with urllib.request.build_opener(NoRedirect()).open(target, timeout=60) as response:
                        return response.read(201_000_000)
                except Exception:
                    raise ValueError('Không tải được video từ kho lưu trữ Google.') from None
            raise ValueError('Địa chỉ tải video của Google không hợp lệ.') from None
        raise ValueError('Google API trả lỗi HTTP %s. Kiểm tra quyền sử dụng Veo và hạn mức API.' % error.code) from None
    except Exception:
        raise ValueError('Không kết nối được Google API. Kiểm tra mạng và thử tiếp.') from None


def start(key, model, aspect, prompt):
    if model not in MODELS:
        raise ValueError('API hỗ trợ Veo 3.1 Fast và Quality. Hãy chọn một trong hai mô hình.')
    body = {'instances': [{'prompt': prompt}], 'parameters': {'aspectRatio': aspect, 'sampleCount': 1}}
    result = json.loads(request('POST', BASE + 'models/' + MODELS[model] + ':predictLongRunning', key, body))
    name = result.get('name', '')
    if not OPERATION.fullmatch(name):
        raise ValueError('Google API chưa trả mã tác vụ hợp lệ.')
    return name


def poll(key, name):
    if not OPERATION.fullmatch(name):
        raise ValueError('Mã tác vụ Google API không hợp lệ.')
    return json.loads(request('GET', BASE + name, key))


_DEFAULT_REQUEST = request


def download(key, result, path):
    response = result.get('response') or {}
    generated = response.get('generateVideoResponse') or {}
    samples = generated.get('generatedSamples') or []
    if len(samples) != 1:
        raise ValueError('Google API chưa trả về một video. Kiểm tra kết quả và chính sách nội dung.')
    uri = (samples[0].get('video') or {}).get('uri', '')
    path = Path(path)
    if request is _DEFAULT_REQUEST:
        parsed = urlsplit(uri)
        if (
            parsed.scheme == 'https'
            and parsed.hostname == 'generativelanguage.googleapis.com'
            and not parsed.username
            and not parsed.port
        ):
            from .smart_download import (
                GoogleVeoApiMediaAdapter,
                SmartDownloadRequest,
                get_smart_download_engine,
            )

            adapter = GoogleVeoApiMediaAdapter()
            task_name = str(result.get('name') or path.stem)
            candidates = adapter.collect_candidates({'uri': uri, 'task_id': task_name})
            if candidates:
                dl_dir = path.parent / f".veo_smart_{path.stem}"
                dl_res = get_smart_download_engine().download_sync(
                    SmartDownloadRequest(
                        candidates=candidates,
                        destination_dir=dl_dir,
                        filename_stem=path.stem,
                        task_id=task_name,
                        provider=adapter.provider_id,
                        headers={'x-goog-api-key': key},
                        timeout_s=90.0,
                    )
                )
                try:
                    if dl_res.ok and dl_res.path and valid_mp4(dl_res.path):
                        path.parent.mkdir(parents=True, exist_ok=True)
                        dl_res.path.replace(path)
                        return
                finally:
                    for item in dl_dir.glob("*"):
                        item.unlink(missing_ok=True)
                    try:
                        dl_dir.rmdir()
                    except OSError:
                        pass
    data = request('GET', uri, key)
    tmp = path.with_suffix('.part')
    try:
        tmp.write_bytes(data)
        # valid_mp4 checks the extension as well as the container.
        candidate = tmp.with_suffix('.download.mp4')
        tmp.replace(candidate)
        if not valid_mp4(candidate):
            raise ValueError('Google API trả về video không hợp lệ.')
        candidate.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
        path.with_suffix('.download.mp4').unlink(missing_ok=True)

