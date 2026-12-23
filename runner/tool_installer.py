"""Cài công cụ nền (Git, Node.js, Python) trên Windows, chạy nền và báo tiến trình cho giao diện.

Vì sao có module này: lệnh cũ `winget install -e --id Git.Git` không chỉ định nguồn nên winget truy vấn cả nguồn
`msstore`; trên máy có chứng chỉ của Microsoft Store bị lỗi / bị chặn, winget dừng với
«Failed when searching source: msstore — 0x8a15005e: The server certificate did not match any of the expected values»
và không cài được gì.

Cách làm:
  1. Kiểm tra công cụ đã có chưa (tìm trong PATH và thư mục cài mặc định, chạy `--version`). Có rồi thì không cài.
  2. Kiểm tra WinGet có và chạy được (`winget --version`).
  3. Cài bằng đúng nguồn `winget` (không hỏi msstore), id chính xác, không tương tác:
     winget install --id Git.Git --exact --source winget --accept-package-agreements --accept-source-agreements
     --disable-interactivity
     Bộ cài cần quyền Administrator thì winget tự hiện hộp UAC của Windows.
  4. Theo dõi mã thoát, stdout, stderr.
  5. Cài xong: nạp lại PATH của tiến trình app từ registry (Máy + Người dùng) và thư mục cài mặc định.
  6. Xác minh bằng `git --version` (hoặc `node --version`, `python --version`).
  7. Git: nếu WinGet không có / không chạy / lỗi nguồn, tải bộ cài Git for Windows từ bản phát hành chính thức
     (github.com/git-for-windows/git), so SHA-256 GitHub công bố, kiểm tra chữ ký số Authenticode hợp lệ và đúng người
     ký của Git for Windows, rồi mới chạy (cần quyền Administrator thì hỏi qua UAC).
Không bao giờ tắt kiểm tra chứng chỉ SSL/TLS: tải bằng urllib với ngữ cảnh SSL mặc định.
"""
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import uuid
from pathlib import Path

WINDOWS = os.name == "nt"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

PACKAGES = {
    "git": {"id": "Git.Git", "name": "Git", "exe": "git", "page": "https://git-scm.com/download/win"},
    "node": {"id": "OpenJS.NodeJS.LTS", "name": "Node.js LTS", "exe": "node", "page": "https://nodejs.org"},
    "python": {"id": "Python.Python.3.12", "name": "Python 3.12", "exe": "python", "page": "https://www.python.org/downloads/"},
}

GIT_RELEASE_API = "https://api.github.com/repos/git-for-windows/git/releases/latest"
GIT_SIGNERS = ("Johannes Schindelin",)  # người ký bộ cài Git for Windows chính thức
GIT_SILENT = ["/VERYSILENT", "/NORESTART", "/NOCANCEL", "/SP-", "/SUPPRESSMSGBOXES", "/CLOSEAPPLICATIONS"]

# Mã thoát winget (HRESULT 0x8A15xxxx) hay gặp — https://github.com/microsoft/winget-cli/blob/master/doc/windows/package-manager/winget/returnCodes.md
WINGET_ALREADY = {0x8A15002B, 0x8A150061}  # không có bản nâng cấp / gói đã cài
WINGET_SOURCE_ERRORS = {0x8A15005E, 0x8A15000F, 0x8A150044, 0x8A150045, 0x8A150046}  # chứng chỉ / nguồn / mạng
WINGET_NOT_FOUND = {0x8A150014}

TEXT = {
    "vi": {
        "checking": "Đang kiểm tra {name} đã có trên máy chưa…",
        "already": "{name} đã có trên máy: {version}",
        "not_windows": "Tự cài chỉ hỗ trợ Windows. Trên máy này hãy cài {name} từ trang chính thức: {page}",
        "winget_check": "Đang kiểm tra WinGet…",
        "winget_missing": "Không thấy WinGet (App Installer) hoặc WinGet không chạy được.",
        "winget_run": "Đang cài {name} bằng WinGet (nguồn winget, không dùng msstore). Windows có thể hỏi quyền Administrator — bấm Yes.",
        "winget_failed": "WinGet cài {name} không thành công (mã {code}). {detail}",
        "winget_source": "Lỗi nguồn / chứng chỉ của WinGet.",
        "winget_not_found": "WinGet không tìm thấy gói {pkg}.",
        "elevation": "Cần quyền Administrator nhưng Windows chưa cho phép (có thể bạn bấm No ở hộp UAC).",
        "fallback": "Chuyển sang tải bộ cài Git for Windows chính thức…",
        "download": "Đang tải {file}…",
        "hash_ok": "SHA-256 khớp với bản phát hành chính thức.",
        "hash_bad": "SHA-256 của file tải về KHÔNG khớp bản phát hành chính thức — đã xóa file, không cài.",
        "sign_check": "Đang kiểm tra chữ ký số của bộ cài…",
        "sign_bad": "Chữ ký số không hợp lệ hoặc không phải của Git for Windows ({detail}) — đã xóa file, không cài.",
        "run_installer": "Đang chạy bộ cài Git for Windows (im lặng). Windows có thể hỏi quyền Administrator — bấm Yes.",
        "installer_failed": "Bộ cài Git for Windows thoát với mã {code}.",
        "path": "Đang cập nhật PATH của ứng dụng…",
        "verify": "Đang xác minh: {cmd}",
        "done": "Đã cài xong {name}: {version}",
        "verify_failed": "Đã chạy cài đặt nhưng chưa chạy được «{cmd}». Đóng và mở lại HanaMedia rồi bấm Kiểm tra lại.",
        "network": "Không tải được bộ cài ({detail}). Kiểm tra mạng rồi thử lại, hoặc cài tay từ {page}",
        "manual": "Không tự cài được {name}. Cài tay từ trang chính thức: {page}",
        "busy": "Đang cài {name}, đợi xong rồi thử lại.",
        "unknown": "Không có mục cài này.",
    },
    "en": {
        "checking": "Checking whether {name} is already installed…",
        "already": "{name} is already installed: {version}",
        "not_windows": "Automatic install is only supported on Windows. Install {name} from the official site: {page}",
        "winget_check": "Checking WinGet…",
        "winget_missing": "WinGet (App Installer) was not found or does not work.",
        "winget_run": "Installing {name} with WinGet (winget source only, not msstore). Windows may ask for Administrator rights — click Yes.",
        "winget_failed": "WinGet could not install {name} (code {code}). {detail}",
        "winget_source": "WinGet source / certificate error.",
        "winget_not_found": "WinGet could not find package {pkg}.",
        "elevation": "Administrator rights are required but were not granted (the UAC prompt may have been declined).",
        "fallback": "Falling back to the official Git for Windows installer…",
        "download": "Downloading {file}…",
        "hash_ok": "SHA-256 matches the official release.",
        "hash_bad": "The downloaded file's SHA-256 does NOT match the official release — file deleted, nothing installed.",
        "sign_check": "Checking the installer's digital signature…",
        "sign_bad": "The digital signature is invalid or not from Git for Windows ({detail}) — file deleted, nothing installed.",
        "run_installer": "Running the Git for Windows installer (silent). Windows may ask for Administrator rights — click Yes.",
        "installer_failed": "The Git for Windows installer exited with code {code}.",
        "path": "Refreshing the application's PATH…",
        "verify": "Verifying: {cmd}",
        "done": "{name} installed: {version}",
        "verify_failed": "Installation ran but «{cmd}» does not work yet. Restart HanaMedia and click Check again.",
        "network": "Could not download the installer ({detail}). Check the network and retry, or install manually from {page}",
        "manual": "Could not install {name} automatically. Install it from the official site: {page}",
        "busy": "{name} is being installed; wait for it to finish.",
        "unknown": "Unknown install item.",
    },
}


def lang_of(value):
    return "en" if str(value or "").lower().startswith("en") else "vi"


def t(lang, key, **kw):
    return TEXT[lang_of(lang)][key].format(**kw)


def winget_command(package_id, winget="winget"):
    """Lệnh cài chỉ dùng nguồn winget (không truy vấn msstore), id chính xác, không hỏi gì."""
    return [winget, "install", "--id", package_id, "--exact", "--source", "winget",
            "--accept-package-agreements", "--accept-source-agreements", "--disable-interactivity"]


def winget_shell(package_id):
    """Cùng lệnh trên dạng chuỗi (dùng khi mở cửa sổ dòng lệnh cho người dùng tự xem)."""
    return subprocess.list2cmdline(winget_command(package_id))


def hresult(code):
    """Mã thoát của winget là HRESULT 32 bit; Python có thể nhận số âm."""
    try:
        return int(code) & 0xFFFFFFFF
    except (TypeError, ValueError):
        return None


def known_dirs(what, env=None):
    """Thư mục cài mặc định (khi PATH của tiến trình chưa được cập nhật)."""
    env = os.environ if env is None else env
    pf = [env.get("ProgramFiles", r"C:\Program Files"), env.get("ProgramW6432", ""), env.get("ProgramFiles(x86)", "")]
    local = env.get("LOCALAPPDATA", "")
    out = []
    if what == "git":
        out += [os.path.join(p, "Git", "cmd") for p in pf if p]
        if local:
            out.append(os.path.join(local, "Programs", "Git", "cmd"))
    elif what == "node":
        out += [os.path.join(p, "nodejs") for p in pf if p]
    elif what == "python" and local:
        out += [os.path.join(local, "Programs", "Python", "Python312"),
                os.path.join(local, "Programs", "Python", "Python312", "Scripts")]
    return list(dict.fromkeys(out))


def registry_path():
    """PATH hiện tại của Máy + Người dùng trong registry (bộ cài ghi vào đây; tiến trình đang chạy không tự thấy)."""
    if not WINDOWS:
        return []
    import winreg
    parts = []
    for root, key in ((winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
                      (winreg.HKEY_CURRENT_USER, r"Environment")):
        try:
            with winreg.OpenKey(root, key) as handle:
                value, _kind = winreg.QueryValueEx(handle, "Path")
        except OSError:
            continue
        parts += [os.path.expandvars(p) for p in str(value).split(os.pathsep) if p.strip()]
    return parts


def refresh_path(what=None, env=None, read_registry=registry_path, isdir=os.path.isdir):
    """Thêm các thư mục mới (registry + thư mục cài mặc định) vào PATH của tiến trình app. Trả về các thư mục đã thêm."""
    env = os.environ if env is None else env
    current = [p for p in env.get("PATH", "").split(os.pathsep) if p]
    seen = {os.path.normcase(os.path.normpath(p)) for p in current}
    added = []
    for p in list(read_registry()) + (known_dirs(what, env) if what else []):
        norm = os.path.normcase(os.path.normpath(p))
        if norm in seen or not isdir(p):
            continue
        seen.add(norm)
        added.append(p)
    if added:
        env["PATH"] = os.pathsep.join(current + added)
    return added


def is_admin():
    if not WINDOWS:
        return os.geteuid() == 0 if hasattr(os, "geteuid") else False
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


class Installer:
    """Chạy cài đặt trong luồng nền; giao diện hỏi trạng thái theo id."""

    def __init__(self, run=subprocess.run, popen=subprocess.Popen, which=shutil.which, urlopen=urllib.request.urlopen,
                 windows=WINDOWS, admin=is_admin, refresh=refresh_path, tmpdir=None, machine=platform.machine):
        self.run, self.popen, self.which, self.urlopen = run, popen, which, urlopen
        self.windows, self.admin, self.refresh, self.tmpdir, self.machine = windows, admin, refresh, tmpdir, machine
        self.jobs = {}
        self.lock = threading.Lock()

    # ---------- giao diện ----------
    def start(self, what, lang="vi", wait=False):
        if what not in PACKAGES:
            raise ValueError(t(lang, "unknown"))
        with self.lock:
            for job in self.jobs.values():
                if job["what"] == what and job["state"] == "running":
                    return dict(job, log=list(job["log"]))
            job = {"id": uuid.uuid4().hex[:12], "what": what, "name": PACKAGES[what]["name"], "lang": lang_of(lang),
                   "state": "running", "step": "", "message": "", "method": "", "exit_code": None, "version": "",
                   "log": [], "started": time.time(), "finished": None}
            self.jobs[job["id"]] = job
        thread = threading.Thread(target=self._work, args=(job,), name=f"install-{what}", daemon=True)
        thread.start()
        if wait:
            thread.join()
        return self.status(job["id"])

    def status(self, job_id):
        with self.lock:
            job = self.jobs.get(str(job_id or ""))
            return dict(job, log=list(job["log"][-40:])) if job else None

    # ---------- nội bộ ----------
    def _say(self, job, key, **kw):
        text = t(job["lang"], key, name=job["name"], **kw)
        with self.lock:
            job["step"] = text
            job["log"].append(text)
        return text

    def _log(self, job, line):
        line = str(line).rstrip()
        if not line or set(line) <= set("-\\|/ █▒░"):  # bỏ thanh tiến trình quay của winget
            return
        with self.lock:
            job["log"].append(line[:300])
            del job["log"][:-200]

    def _finish(self, job, state, message, **extra):
        with self.lock:
            job.update(state=state, message=message, step=message, finished=time.time(), **extra)
            job["log"].append(message)

    def _exec(self, args, timeout=30):
        try:
            result = self.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                              stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
        except (OSError, subprocess.SubprocessError) as error:
            return None, "", str(error)
        return result.returncode, result.stdout or "", result.stderr or ""

    def find(self, what):
        exe = PACKAGES[what]["exe"]
        found = self.which(exe)
        if not found and what == "python":
            found = self.which("py")
        if not found and self.windows:
            for folder in known_dirs(what):
                cand = os.path.join(folder, exe + ".exe")
                if os.path.isfile(cand):
                    return cand
        return found

    def version(self, what):
        path = self.find(what)
        if not path:
            return None
        code, out, err = self._exec([path, "--version"], timeout=20)
        if code != 0:
            return None
        lines = (out or err).strip().splitlines()
        return lines[0][:80] if lines else "?"

    def winget(self):
        path = self.which("winget")
        if not path:
            return None
        code, _out, _err = self._exec([path, "--version"], timeout=20)
        return path if code == 0 else None

    def stream(self, job, args, timeout=1800):
        """Chạy và theo dõi stdout + stderr theo thời gian thực. Trả (mã thoát, stdout, stderr)."""
        try:
            proc = self.popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                              text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
        except OSError as error:
            return None, "", str(error)
        chunks = {"out": [], "err": []}

        def pump(pipe, key):
            for line in iter(pipe.readline, ""):
                chunks[key].append(line)
                self._log(job, line)
            pipe.close()
        readers = [threading.Thread(target=pump, args=(proc.stdout, "out"), daemon=True),
                   threading.Thread(target=pump, args=(proc.stderr, "err"), daemon=True)]
        for r in readers:
            r.start()
        try:
            code = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            code = proc.wait()
        for r in readers:
            r.join(5)
        return code, "".join(chunks["out"]), "".join(chunks["err"])

    def _work(self, job):
        what, pkg, lang = job["what"], PACKAGES[job["what"]], job["lang"]
        try:
            self._say(job, "checking")
            have = self.version(what)
            if have:
                return self._finish(job, "done", t(lang, "already", name=pkg["name"], version=have), version=have,
                                    method="existing")
            if not self.windows:
                return self._finish(job, "error", t(lang, "not_windows", name=pkg["name"], page=pkg["page"]))
            self._say(job, "winget_check")
            winget = self.winget()
            problem = ""
            if winget:
                self._say(job, "winget_run")
                with self.lock:
                    job["method"] = "winget"
                code, out, err = self.stream(job, winget_command(pkg["id"], winget))
                with self.lock:
                    job["exit_code"] = code
                hr = hresult(code)
                if code == 0 or hr in WINGET_ALREADY:
                    return self._verify(job)
                detail = (t(lang, "winget_source") if hr in WINGET_SOURCE_ERRORS or "0x8a15005e" in (out + err).lower()
                          else t(lang, "winget_not_found", pkg=pkg["id"]) if hr in WINGET_NOT_FOUND
                          else t(lang, "elevation") if hr in (1223, 0x800704C7, 5, 0x80070005)
                          else (err or out).strip().splitlines()[-1][:200] if (err or out).strip() else "")
                problem = t(lang, "winget_failed", name=pkg["name"], code=f"0x{hr:08X}" if hr is not None else "?",
                            detail=detail)
                self._log(job, problem)
            else:
                problem = t(lang, "winget_missing")
                self._log(job, problem)
            if what == "git":
                return self._git_fallback(job)
            return self._finish(job, "error", problem + " " + t(lang, "manual", name=pkg["name"], page=pkg["page"]))
        except Exception as error:  # luồng nền không được chết im lặng
            return self._finish(job, "error", f"{type(error).__name__}: {error}")

    def _verify(self, job):
        what, lang = job["what"], job["lang"]
        self._say(job, "path")
        self.refresh(what)
        cmd = f"{PACKAGES[what]['exe']} --version"
        self._say(job, "verify", cmd=cmd)
        have = self.version(what)
        if have:
            return self._finish(job, "done", t(lang, "done", name=job["name"], version=have), version=have)
        return self._finish(job, "error", t(lang, "verify_failed", cmd=cmd))

    # ---------- Git for Windows chính thức (khi WinGet hỏng) ----------
    def _git_asset(self):
        with self.urlopen(urllib.request.Request(GIT_RELEASE_API, headers={"Accept": "application/vnd.github+json",
                                                                            "User-Agent": "HanaMedia-installer"}),
                          timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        arch = "arm64" if "arm" in str(self.machine() or "").lower() else "64-bit"
        pattern = re.compile(rf"^Git-[0-9][0-9A-Za-z.]*-{re.escape(arch)}\.exe$")
        for asset in data.get("assets") or []:
            if pattern.match(str(asset.get("name") or "")):
                url = str(asset.get("browser_download_url") or "")
                if not url.startswith("https://github.com/git-for-windows/git/releases/download/"):
                    continue
                digest = str(asset.get("digest") or "")
                return asset["name"], url, digest[7:].lower() if digest.startswith("sha256:") else ""
        raise OSError("no Git for Windows installer in the latest release")

    def signature(self, path):
        """Chữ ký Authenticode do Windows kiểm tra (chuỗi chứng chỉ tới gốc tin cậy). Trả (hợp lệ?, chi tiết)."""
        script = ("$s=Get-AuthenticodeSignature -LiteralPath $env:HANA_SIGN_FILE;"
                  "[pscustomobject]@{Status=[string]$s.Status;Subject=[string]$s.SignerCertificate.Subject}|ConvertTo-Json -Compress")
        env = dict(os.environ, HANA_SIGN_FILE=str(path))
        try:
            result = self.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=60, stdin=subprocess.DEVNULL,
                              creationflags=NO_WINDOW, env=env)
            info = json.loads((result.stdout or "").strip() or "{}")
        except (OSError, subprocess.SubprocessError, ValueError) as error:
            return False, str(error)
        status, subject = str(info.get("Status") or ""), str(info.get("Subject") or "")
        ok = status == "Valid" and any(f"CN={s}" in subject for s in GIT_SIGNERS)
        return ok, f"{status or '?'} · {subject or '?'}"

    def run_installer(self, job, path):
        args = GIT_SILENT
        if self.admin():
            return self.stream(job, [str(path), *args])
        # Không phải Administrator: nhờ Windows hỏi quyền (UAC), chờ xong và lấy mã thoát.
        script = ("$p=Start-Process -FilePath $env:HANA_SETUP -ArgumentList $env:HANA_ARGS -Verb RunAs -Wait -PassThru;"
                  "exit $p.ExitCode")
        env = dict(os.environ, HANA_SETUP=str(path), HANA_ARGS=" ".join(args))
        try:
            result = self.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=1800, stdin=subprocess.DEVNULL,
                              creationflags=NO_WINDOW, env=env)
        except (OSError, subprocess.SubprocessError) as error:
            return None, "", str(error)
        for line in (result.stdout or "").splitlines() + (result.stderr or "").splitlines():
            self._log(job, line)
        return result.returncode, result.stdout or "", result.stderr or ""

    def _git_fallback(self, job):
        lang, page = job["lang"], PACKAGES["git"]["page"]
        self._say(job, "fallback")
        with self.lock:
            job["method"] = "git-for-windows"
        try:
            name, url, digest = self._git_asset()
        except (OSError, ValueError) as error:
            return self._finish(job, "error", t(lang, "network", detail=str(error)[:160], page=page))
        folder = Path(tempfile.mkdtemp(prefix="hana-git-", dir=self.tmpdir))
        target = folder / name
        try:
            self._say(job, "download", file=name)
            sha = hashlib.sha256()
            try:
                with self.urlopen(urllib.request.Request(url, headers={"User-Agent": "HanaMedia-installer"}),
                                  timeout=60) as resp, open(target, "wb") as out:
                    while True:
                        chunk = resp.read(1 << 16)
                        if not chunk:
                            break
                        sha.update(chunk)
                        out.write(chunk)
            except OSError as error:
                return self._finish(job, "error", t(lang, "network", detail=str(error)[:160], page=page))
            if digest:
                if sha.hexdigest() != digest:
                    return self._finish(job, "error", t(lang, "hash_bad"))
                self._log(job, t(lang, "hash_ok"))
            self._say(job, "sign_check")
            ok, detail = self.signature(target)
            self._log(job, detail)
            if not ok:
                return self._finish(job, "error", t(lang, "sign_bad", detail=detail))
            self._say(job, "run_installer")
            code, out, err = self.run_installer(job, target)
            with self.lock:
                job["exit_code"] = code
            if code != 0:
                text = (out + err).lower()
                if code in (1223, 5) or "canceled by the user" in text or "operation was canceled" in text:
                    return self._finish(job, "error", t(lang, "elevation"))
                return self._finish(job, "error", t(lang, "installer_failed", code=code))
            return self._verify(job)
        finally:
            shutil.rmtree(folder, ignore_errors=True)


INSTALLER = Installer()
