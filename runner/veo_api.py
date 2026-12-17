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


class VeoAPIError(ValueError):
    def __init__(self, message, code=0, retry_after=None):
        super().__init__(message)
        self.code = code
        self.retry_after = retry_after


def _parse_retry_after(error):
    raw = str(getattr(error, "headers", {}).get("Retry-After", "") or "").strip() if getattr(error, "headers", None) else ""
    try:
        return min(30.0, max(0.5, float(raw))) if raw else None
    except ValueError:
        return None


def request(method, url, key, payload=None):
    from .net import TRANSIENT_ERRORS, urlopen, urlopen_retry

    parsed = urlsplit(url)
    if parsed.scheme != 'https' or parsed.hostname != 'generativelanguage.googleapis.com' or parsed.username or parsed.port:
        raise VeoAPIError('Địa chỉ API video không hợp lệ.')
    data = None if payload is None else json.dumps(payload).encode('utf-8')
    headers = {'x-goog-api-key': key}
    if data is not None:
        headers['Content-Type'] = 'application/json'
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    is_get = str(method or '').upper() == 'GET'
    try:
        if is_get:
            resp_ctx = urlopen_retry(
                req,
                timeout=60,
                handlers=(NoRedirect(),),
                retries=3,
                retry_statuses=(429, 500, 502, 503, 504),
                base_delay=1.0,
                max_delay=15.0,
                idempotent=True,
            )
        else:
            setattr(req, '_hana_allow_proxy_fallback', False)
            resp_ctx = urlopen(req, timeout=60, handlers=(NoRedirect(),), allow_proxy_fallback=False)
        with resp_ctx as response:
            return response.read(201_000_000)
    except urllib.error.HTTPError as error:
        if is_get and error.code in (301, 302, 303, 307, 308):
            target = urljoin(url, error.headers.get('Location', ''))
            destination = urlsplit(target)
            if destination.scheme == 'https' and destination.hostname == 'storage.googleapis.com' and not destination.username and not destination.port:
                try:
                    dl_req = urllib.request.Request(target, method='GET')
                    with urlopen_retry(dl_req, timeout=60, handlers=(NoRedirect(),), retries=2, idempotent=True) as response:
                        return response.read(201_000_000)
                except Exception:
                    raise VeoAPIError('Không tải được video từ kho lưu trữ Google.', error.code) from None
            raise VeoAPIError('Địa chỉ tải video của Google không hợp lệ.', error.code) from None
        raise VeoAPIError(
            f'Google API trả lỗi HTTP {error.code}. Kiểm tra quyền sử dụng Veo và hạn mức API.',
            error.code,
            _parse_retry_after(error),
        ) from None
    except TRANSIENT_ERRORS:
        raise VeoAPIError('Không kết nối được Google API. Kiểm tra mạng và thử tiếp.') from None
    except Exception:
        raise VeoAPIError('Không kết nối được Google API. Kiểm tra mạng và thử tiếp.') from None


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
    import uuid as _uuid

    data = request('GET', uri, key)
    tag = _uuid.uuid4().hex[:8]
    tmp = path.with_name(f'.{path.name}.{tag}.part')
    candidate = path.with_name(f'.{path.name}.{tag}.download.mp4')
    try:
        tmp.write_bytes(data)
        # valid_mp4 checks the extension as well as the container.
        tmp.replace(candidate)
        if not valid_mp4(candidate):
            raise ValueError('Google API trả về video không hợp lệ.')
        candidate.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
        candidate.unlink(missing_ok=True)

