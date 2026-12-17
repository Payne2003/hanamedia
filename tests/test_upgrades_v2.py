"""Tests for HanaMedia 2.0 Technology Upgrades: PyAV, MCP Server, Vector Memory, Adaptive/Silero VAD, Pydantic + SSE, and Delta Patch."""
from __future__ import annotations

import array
import json
import math
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import wave
import zipfile
from pathlib import Path
from unittest.mock import patch

import app as app_mod
from runner import frames, reverse_engineer, video_tools as video
from runner.delta_updater import apply_delta_patch, create_delta_package, runtime_compat_hash, verify_delta_package
from runner.engine import Engine
from runner.license import key_id, public_from_private
from runner.mcp_server import HanaMediaMCPTools, handle_jsonrpc_message, write_workspace_mcp_config
from runner.schemas import ImageGeneratePayload, SendToVideoPayload, parse_payload
from runner.silero_vad import analyze_speech_vad, pick_clean_reference_vad
from runner.store import Store
from runner.voice import has_background_noise, speech_spans


def _write_pcm16_wav(path: Path, segments: list[tuple[float, float, float]], sr: int = 16000) -> None:
    """Create a deterministic PCM16 mono WAV from (duration_s, tone_amp, noise_amp) segments."""
    samples = array.array("h")
    phase = 0.0
    for idx, (dur_s, tone_amp, noise_amp) in enumerate(segments):
        count = int(dur_s * sr)
        for n in range(count):
            t = n / float(sr)
            sig = tone_amp * math.sin(2.0 * math.pi * 220.0 * t + phase)
            if noise_amp > 0:
                sig += noise_amp * (1.0 if ((n * 7 + idx) % 5) < 2 else -1.0)
            val = max(-32767, min(32767, int(sig * 32767)))
            samples.append(val)
        phase += 0.3
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(samples.tobytes())


class PyAVAndShotDetectionTests(unittest.TestCase):
    def test_pyav_frame_differences_pts_and_extract_avoid_ffmpeg_subprocess(self):
        try:
            video.ffmpeg()
        except Exception:
            self.skipTest("ffmpeg unavailable to generate fixture video")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mp4 = root / "multi_shot.mp4"
            res = video.run(
                [
                    video.ffmpeg(),
                    "-v",
                    "error",
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=black:s=160x90:r=15:d=0.6",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=white:s=160x90:r=15:d=0.6",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=red:s=160x90:r=15:d=0.6",
                    "-filter_complex",
                    "[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]",
                    "-map",
                    "[v]",
                    "-c:v",
                    "libx264",
                    "-pix_fmt",
                    "yuv420p",
                    str(mp4),
                ],
                30,
            )
            self.assertEqual(res.returncode, 0)

            with patch.object(reverse_engineer, "_frame_differences", side_effect=AssertionError("Should use PyAV, not FFmpeg subprocess!")):
                scores, times = reverse_engineer.frame_differences(mp4)
            self.assertGreater(len(scores), 15)
            self.assertEqual(len(times), len(scores) + 1)

            shots = reverse_engineer.detect_shots_from_metrics(scores, times, 1.8, 15.0)
            self.assertGreaterEqual(len(shots), 2)

            pts = frames.frame_pts(mp4)
            self.assertGreater(len(pts), 15)

            jpg = root / "frame_mid.jpg"
            got_pts = frames.extract(mp4, 0.9, jpg, width=160, height=90)
            self.assertIsNotNone(got_pts)
            self.assertTrue(jpg.is_file())
            self.assertGreater(jpg.stat().st_size, 500)


class VADAndVoiceCleanTests(unittest.TestCase):
    def test_vad_detects_speech_spans_clean_vs_noisy_and_picks_best_window(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clean_wav = root / "clean.wav"
            _write_pcm16_wav(
                clean_wav,
                [
                    (0.6, 0.0, 0.0),
                    (2.0, 0.55, 0.0),
                    (0.5, 0.0, 0.0),
                    (4.5, 0.60, 0.0),
                    (0.5, 0.0, 0.0),
                    (5.0, 0.55, 0.0),
                ],
            )
            info_clean = analyze_speech_vad(clean_wav)
            self.assertFalse(info_clean["noisy"])
            self.assertGreaterEqual(len(info_clean["spans"]), 2)

            start, end, _ = pick_clean_reference_vad(clean_wav, shortest=6.0, longest=12.0)
            self.assertGreaterEqual(end - start, 6.0)
            self.assertLessEqual(end - start, 12.1)

            spans, dur = speech_spans(clean_wav)
            self.assertGreater(dur, 12.0)
            self.assertGreaterEqual(len(spans), 2)
            self.assertFalse(has_background_noise(clean_wav))

            noisy_wav = root / "noisy.wav"
            _write_pcm16_wav(noisy_wav, [(3.0, 0.20, 0.14)])
            self.assertTrue(has_background_noise(noisy_wav))


class MCPServerAndSemanticMemoryTests(unittest.TestCase):
    def test_semantic_memory_and_mcp_jsonrpc_flow(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = Store(root / "studio.sqlite3")
            with store.connect() as db:
                db.execute(
                    "INSERT INTO projects(id, name, created, updated) VALUES (?, ?, 1.0, 1.0)",
                    ("proj1", "Demo"),
                )
                db.execute(
                    "INSERT INTO characters(id, project_id, code, name, description, image_prompt, created, updated) VALUES (?, ?, ?, ?, ?, ?, 1.0, 1.0)",
                    ("c1", "proj1", "HO_VAN", "Hổ Vằn Siberi", "Siberian tiger with amber eyes and scarred left brow", "Keep scar visible"),
                )
            import uuid as _uuid

            store.enqueue(["Golden eagle soaring over snowy ridge in crisp morning sun"], 1, _uuid.uuid4().hex)
            with store.connect() as db:
                db.execute("UPDATE jobs SET status='done'")

            tools = HanaMediaMCPTools(store, root / "wf_home")
            synced = tools.memory.sync_from_store()
            self.assertEqual(synced["characters"], 1)
            self.assertEqual(synced["prompts"], 1)

            init_resp = handle_jsonrpc_message(tools, {"jsonrpc": "2.0", "id": 1, "method": "initialize"})
            self.assertEqual(init_resp["result"]["serverInfo"]["name"], "hanamedia-mcp")

            list_resp = handle_jsonrpc_message(tools, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
            tool_names = {t["name"] for t in list_resp["result"]["tools"]}
            self.assertTrue({"list_characters", "list_scene_refs", "validate_prompts", "search_prompt_memory", "get_skill_instructions"} <= tool_names)

            call_mem = handle_jsonrpc_message(
                tools,
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": "search_prompt_memory", "arguments": {"query": "Siberian tiger scarred brow", "scope": "character"}},
                },
            )
            mem_data = json.loads(call_mem["result"]["content"][0]["text"])
            self.assertEqual(mem_data["results"][0]["title"], "Hổ Vằn Siberi")

            call_val = handle_jsonrpc_message(
                tools,
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "tools/call",
                    "params": {"name": "validate_prompts", "arguments": {"prompts": ["SCENE 1 | Short", "Wide tracking shot following a silver wolf across misty pines at dawn."], "model": "muse"}},
                },
            )
            val_data = json.loads(call_val["result"]["content"][0]["text"])
            self.assertEqual(val_data["passed"], 1)
            self.assertFalse(val_data["results"][0]["ok"])

            mcp_cfg = write_workspace_mcp_config(root / "ws", root)
            cfg_json = json.loads(mcp_cfg.read_text(encoding="utf-8"))
            self.assertIn("hanamedia", cfg_json["mcpServers"])
            self.assertIn("--mcp-server", cfg_json["mcpServers"]["hanamedia"]["args"])


class SchemasSSEAndDeltaPatchTests(unittest.TestCase):
    def test_pydantic_validation_and_sse_events_and_memory_endpoints(self):
        with self.assertRaises(ValueError):
            parse_payload(ImageGeneratePayload, {"prompt": "   ", "aspect_ratio": "16:9"})
        with self.assertRaises(ValueError):
            parse_payload(ImageGeneratePayload, {"prompt": "ok", "aspect_ratio": "21:9"})
        parsed_v = parse_payload(SendToVideoPayload, {"prompt": "Run", "engine": "VEO", "duration": "8"})
        self.assertEqual((parsed_v.engine, parsed_v.duration), ("veo", 8))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.object(app_mod, "DATA", root):
                store = Store(root / "studio.sqlite3")
                eng = Engine(store, root)
                srv = app_mod.AppServer(0, store, eng)
                srv.license.check = lambda *_a, **_kw: True
                t = threading.Thread(target=srv.serve_forever, daemon=True)
                t.start()
                received_sse: list[str] = []
                sse_ready = threading.Event()
                stop_sse = threading.Event()

                def listen_sse():
                    req = urllib.request.Request(f"{srv.origin}/api/events", headers={"Accept": "text/event-stream", "Origin": srv.origin})
                    try:
                        with urllib.request.urlopen(req, timeout=10) as resp:
                            for raw in resp:
                                line = raw.decode("utf-8", "replace").strip()
                                if line:
                                    received_sse.append(line)
                                if "event: connected" in line:
                                    sse_ready.set()
                                if "event: memory" in line or stop_sse.is_set():
                                    break
                    except Exception:
                        pass

                sse_thread = threading.Thread(target=listen_sse, daemon=True)
                sse_thread.start()
                try:
                    self.assertTrue(sse_ready.wait(timeout=3.0))
                    headers = {"Origin": srv.origin, "X-Runner-Key": srv.secret, "Content-Type": "application/json"}

                    req_up = urllib.request.Request(
                        f"{srv.origin}/api/memory/upsert",
                        data=json.dumps({"scope": "prompt", "key": "p1", "title": "Night Wolf", "content": "Silver wolf howling under aurora sky"}).encode("utf-8"),
                        headers=headers,
                        method="POST",
                    )
                    with urllib.request.urlopen(req_up, timeout=5) as r1:
                        self.assertTrue(json.loads(r1.read().decode("utf-8"))["ok"])

                    sse_thread.join(timeout=3.0)
                    self.assertTrue(any("event: memory" in ln for ln in received_sse), received_sse)

                    req_s = urllib.request.Request(
                        f"{srv.origin}/api/memory/search",
                        data=json.dumps({"query": "aurora wolf", "scope": "prompt"}).encode("utf-8"),
                        headers=headers,
                        method="POST",
                    )
                    with urllib.request.urlopen(req_s, timeout=5) as r2:
                        found = json.loads(r2.read().decode("utf-8"))["results"]
                    self.assertEqual(found[0]["title"], "Night Wolf")
                finally:
                    stop_sse.set()
                    srv.automation.shutdown()
                    srv.voice.stop()
                    eng.shutdown()
                    srv.shutdown()
                    srv.server_close()

    def test_delta_patch_create_verify_and_atomic_apply_with_ed25519(self):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        priv = Ed25519PrivateKey.generate().private_bytes(
            serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()
        )
        pub = public_from_private(priv)
        trusted = {key_id(pub): pub}

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "src"
            live = root / "live"
            for d in (src / "runner", src / "hanaqt", live / "runner", live / "hanaqt"):
                d.mkdir(parents=True)
            (src / "app.py").write_text("# v2.0.0\nVAL = 2\n", encoding="utf-8")
            (src / "runner" / "mod.py").write_text("X = 'new'\n", encoding="utf-8")
            (live / "app.py").write_text("# v1.1\nVAL = 1\n", encoding="utf-8")
            (live / "runner" / "mod.py").write_text("X = 'old'\n", encoding="utf-8")

            patch_zip = root / "HanaMedia-Delta-2.0.0.zip"
            pkg = create_delta_package(src, patch_zip, "2.0.0", signing_private_key=priv)
            self.assertEqual(pkg["compat_hash"], runtime_compat_hash())

            # Bad SHA rejected
            with self.assertRaises(ValueError):
                verify_delta_package(patch_zip, expected_sha256="0" * 64)

            # Path traversal zip rejected
            bad_zip = root / "bad.zip"
            with zipfile.ZipFile(bad_zip, "w") as zf:
                zf.writestr("../evil.py", "bad")
                zf.writestr("delta_manifest.json", json.dumps({"version": "2.0", "compat_hash": runtime_compat_hash(), "files": {"../evil.py": "abc"}}))
            with self.assertRaises(ValueError):
                verify_delta_package(bad_zip)

            # Valid signed delta patch updates live cleanly
            applied = apply_delta_patch(
                patch_zip,
                live,
                expected_sha256=pkg["sha256"],
                signature_token=pkg["signature"],
                trusted_keys=trusted,
            )
            self.assertTrue(applied["ok"])
            self.assertEqual((live / "app.py").read_text(encoding="utf-8"), "# v2.0.0\nVAL = 2\n")
            self.assertEqual((live / "runner" / "mod.py").read_text(encoding="utf-8"), "X = 'new'\n")


if __name__ == "__main__":
    unittest.main()
