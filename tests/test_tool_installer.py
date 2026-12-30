"""Cài Git / Node / Python nền: chỉ nguồn winget, kiểm tra trước, theo dõi mã thoát, PATH, xác minh, dự phòng Git chính thức."""
import hashlib
import io
import json
import os
import subprocess
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

from runner import agent_cli, tool_installer as ti

EXPECTED = ["winget", "install", "--id", "Git.Git", "--exact", "--source", "winget", "--accept-package-agreements",
            "--accept-source-agreements", "--disable-interactivity"]


class FakeProc:
    def __init__(self, code, out="", err=""):
        self.code = code
        self.stdout, self.stderr = io.StringIO(out), io.StringIO(err)

    def wait(self, timeout=None):
        return self.code

    def kill(self):
        pass


class Machine:
    """Máy giả: git chỉ xuất hiện sau khi cài xong (PATH được nạp lại)."""

    def __init__(self, winget_ok=True, winget_code=0, winget_err="", installed=False, admin=True, signature=None,
                 installer_code=0, release=None, payload=b"setup-bytes"):
        self.winget_ok, self.winget_code, self.winget_err = winget_ok, winget_code, winget_err
        self.installed, self.admin_flag, self.installer_code = installed, admin, installer_code
        self.signature = signature or {"Status": "Valid", "Subject": "CN=Johannes Schindelin, O=Johannes Schindelin"}
        self.payload = payload
        digest = "sha256:" + hashlib.sha256(payload).hexdigest()
        self.release = release or {"assets": [
            {"name": "Git-2.47.1-64-bit.tar.bz2", "browser_download_url": "https://github.com/x"},
            {"name": "Git-2.47.1-64-bit.exe", "digest": digest,
             "browser_download_url": "https://github.com/git-for-windows/git/releases/download/v2.47.1.windows.1/Git-2.47.1-64-bit.exe"}]}
        self.calls, self.popens, self.urls, self.refreshed = [], [], [], 0
        self.path_ready = installed

    def which(self, name):
        if name == "winget":
            return "C:/winget.exe"
        if name in ("git", "node", "python") and self.path_ready:
            return f"C:/bin/{name}.exe"
        return None

    def run(self, args, **kw):
        self.calls.append(list(args))
        if args[0] == "C:/winget.exe":
            return SimpleNamespace(returncode=0 if self.winget_ok else 1, stdout="v1.9", stderr="")
        if args[-1] == "--version":
            return SimpleNamespace(returncode=0, stdout="git version 2.47.1.windows.1\n", stderr="")
        if args[0] == "powershell" and "Get-AuthenticodeSignature" in args[-1]:
            assert kw["env"]["HANA_SIGN_FILE"].endswith(".exe")
            return SimpleNamespace(returncode=0, stdout=json.dumps(self.signature), stderr="")
        if args[0] == "powershell" and "RunAs" in args[-1]:
            if self.installer_code == 0:
                self.installed = True
            return SimpleNamespace(returncode=self.installer_code, stdout="", stderr="")
        raise AssertionError(args)

    def popen(self, args, **kw):
        self.popens.append(list(args))
        if args[0] == "C:/winget.exe":
            if self.winget_code == 0:
                self.installed = True
            return FakeProc(self.winget_code, "Found Git [Git.Git]\nSuccessfully installed\n", self.winget_err)
        self.installed = self.installer_code == 0
        return FakeProc(self.installer_code)

    def refresh(self, what):
        self.refreshed += 1
        self.path_ready = self.installed

    def urlopen(self, request, timeout=None):
        url = request.full_url
        self.urls.append(url)
        if url == ti.GIT_RELEASE_API:
            return io.BytesIO(json.dumps(self.release).encode())
        return io.BytesIO(self.payload)

    def installer(self):
        return ti.Installer(run=self.run, popen=self.popen, which=self.which, urlopen=self.urlopen, windows=True,
                            admin=lambda: self.admin_flag, refresh=self.refresh, machine=lambda: "AMD64")


class WingetCommandTests(unittest.TestCase):
    def test_exact_command_uses_only_winget_source(self):
        self.assertEqual(ti.winget_command("Git.Git"), EXPECTED)
        for what in ("git", "node", "python"):
            cmd = agent_cli.INSTALL[what]["nt"]
            self.assertIn("--source winget", cmd)
            self.assertIn("--exact", cmd)
            self.assertIn("--disable-interactivity", cmd)
            self.assertNotIn("msstore", cmd)
        self.assertEqual(agent_cli.INSTALL["git"]["nt"], " ".join(EXPECTED))

    def test_hresult_handles_negative_exit_codes(self):
        self.assertEqual(ti.hresult(-1978335138), 0x8A15005E)


class InstallerTests(unittest.TestCase):
    def setUp(self):
        # Máy chạy test có thể đã cài Git / Node thật ở C:\\Program Files: máy giả không được nhìn thấy chúng.
        patcher = mock.patch.object(ti, "known_dirs", lambda *a, **k: [])
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_already_installed_skips_install(self):
        m = Machine(installed=True)
        job = m.installer().start("git", "vi", wait=True)
        self.assertEqual(job["state"], "done")
        self.assertEqual(job["method"], "existing")
        self.assertIn("đã có", job["message"])
        self.assertEqual(m.popens, [])

    def test_winget_success_refreshes_path_and_verifies(self):
        m = Machine()
        job = m.installer().start("git", "en", wait=True)
        self.assertEqual(job["state"], "done", job)
        self.assertEqual(m.popens[0], ["C:/winget.exe"] + EXPECTED[1:])
        self.assertEqual(job["exit_code"], 0)
        self.assertEqual(job["method"], "winget")
        self.assertEqual(m.refreshed, 1)
        self.assertEqual(job["version"], "git version 2.47.1.windows.1")
        self.assertTrue(job["message"].startswith("Git installed"))
        self.assertIn("Successfully installed", "\n".join(job["log"]))  # stdout được ghi lại

    def test_msstore_certificate_error_falls_back_to_signed_official_installer(self):
        m = Machine(winget_code=-1978335138, winget_err="Failed when searching source: msstore\n0x8a15005e : The server "
                                                       "certificate did not match any of the expected values.\n", admin=False)
        job = m.installer().start("git", "vi", wait=True)
        self.assertEqual(job["state"], "done", job["log"])
        self.assertEqual(job["method"], "git-for-windows")
        log = "\n".join(job["log"])
        self.assertIn("0x8A15005E", log)
        self.assertIn("Lỗi nguồn / chứng chỉ", log)
        self.assertIn("msstore", log)  # stderr được ghi lại
        self.assertIn("SHA-256 khớp", log)
        self.assertEqual(m.urls[0], ti.GIT_RELEASE_API)
        self.assertTrue(m.urls[1].endswith("Git-2.47.1-64-bit.exe"))
        runas = [c for c in m.calls if c[0] == "powershell" and "RunAs" in c[-1]]
        self.assertEqual(len(runas), 1)  # không phải admin: xin quyền qua UAC

    def test_no_winget_and_admin_runs_installer_directly(self):
        m = Machine(winget_ok=False)
        job = m.installer().start("git", "vi", wait=True)
        self.assertEqual(job["state"], "done", job["log"])
        self.assertEqual(m.popens[0][1:], ti.GIT_SILENT)
        self.assertIn("Không thấy WinGet", "\n".join(job["log"]))

    def test_bad_signature_is_refused(self):
        m = Machine(winget_ok=False, signature={"Status": "HashMismatch", "Subject": "CN=Someone Else"})
        job = m.installer().start("git", "vi", wait=True)
        self.assertEqual(job["state"], "error")
        self.assertIn("Chữ ký số không hợp lệ", job["message"])
        self.assertEqual(m.popens, [])

    def test_wrong_signer_is_refused(self):
        m = Machine(winget_ok=False, signature={"Status": "Valid", "Subject": "CN=Evil Corp"})
        job = m.installer().start("git", "en", wait=True)
        self.assertEqual(job["state"], "error")
        self.assertIn("not from Git for Windows", job["message"])

    def test_hash_mismatch_is_refused(self):
        m = Machine(winget_ok=False)
        m.payload = b"tampered"
        job = m.installer().start("git", "vi", wait=True)
        self.assertEqual(job["state"], "error")
        self.assertIn("KHÔNG khớp", job["message"])
        self.assertFalse(any(c[0] == "powershell" for c in m.calls))

    def test_uac_declined_reports_elevation(self):
        m = Machine(winget_ok=False, admin=False, installer_code=1223)
        job = m.installer().start("git", "vi", wait=True)
        self.assertEqual(job["state"], "error")
        self.assertIn("Administrator", job["message"])

    def test_node_winget_failure_reports_manual_link(self):
        m = Machine(winget_code=0x8A150014)
        job = m.installer().start("node", "vi", wait=True)
        self.assertEqual(job["state"], "error")
        self.assertIn("OpenJS.NodeJS.LTS", job["message"])
        self.assertIn("nodejs.org", job["message"])
        self.assertEqual(m.urls, [])  # chỉ Git có phương án tải dự phòng

    def test_non_windows_does_not_install(self):
        m = Machine()
        inst = m.installer()
        inst.windows = False
        job = inst.start("git", "vi", wait=True)
        self.assertEqual(job["state"], "error")
        self.assertIn("git-scm.com", job["message"])

    def test_https_downloads_only_from_official_release(self):
        m = Machine(winget_ok=False)
        m.release["assets"][1]["browser_download_url"] = "https://evil.example/Git-2.47.1-64-bit.exe"
        job = m.installer().start("git", "vi", wait=True)
        self.assertEqual(job["state"], "error")
        self.assertEqual(len(m.urls), 1)


class RefreshPathTests(unittest.TestCase):
    def test_adds_registry_and_default_dirs_once(self):
        with tempfile.TemporaryDirectory() as root:
            git_cmd = os.path.join(root, "Git", "cmd")
            os.makedirs(git_cmd)
            env = {"PATH": "/usr/bin", "ProgramFiles": root}
            added = ti.refresh_path("git", env=env, read_registry=lambda: [git_cmd, "/usr/bin", "/missing"])
            self.assertEqual(added, [git_cmd])
            self.assertEqual(env["PATH"], os.pathsep.join(["/usr/bin", git_cmd]))
            self.assertEqual(ti.refresh_path("git", env=env, read_registry=lambda: [git_cmd]), [])


class ApiTests(unittest.TestCase):
    def test_install_returns_job_on_windows_and_status_lookup(self):
        m = Machine(installed=True)
        old_inst, old_win = ti.INSTALLER, agent_cli.WINDOWS
        ti.INSTALLER = m.installer()
        agent_cli.WINDOWS = True
        try:
            job = agent_cli.install("git", "en")["job"]
            for _ in range(200):
                status = agent_cli.install_status(job["id"])
                if status["state"] != "running":
                    break
                import time
                time.sleep(0.01)
            self.assertEqual(status["state"], "done")
            with self.assertRaises(ValueError):
                agent_cli.install_status("nope")
        finally:
            ti.INSTALLER, agent_cli.WINDOWS = old_inst, old_win


if __name__ == "__main__":
    unittest.main()
