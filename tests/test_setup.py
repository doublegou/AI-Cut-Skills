"""Offline first-run, recovery, credential-free platform selection and download contracts."""
import contextlib
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from media import SKILL
import doctor
import downloads
import runtime as rt
import setup
import voice


class Response(io.BytesIO):
    def __init__(self, body, interval=None, size=None):
        super().__init__(body)
        self.status = 206 if interval else 200
        self.headers = {"Content-Range": interval, "Content-Length": len(body) if size is None else size}

    def geturl(self):
        return "https://example.invalid/model.pt"


class Downloads(unittest.TestCase):
    data = b"abcdefghijklmno"
    digest = hashlib.sha256(data).hexdigest()
    url = "https://example.invalid/model.pt"

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.out = Path(d.name) / "权重 1.pt"
        self.part = self.out.with_name(self.out.name + ".part")

    def fetch(self, *replies):
        with contextlib.redirect_stdout(io.StringIO()) as log, patch.object(
                downloads.urllib.request, "urlopen", side_effect=replies) as net, patch.object(downloads.time, "sleep"):
            result = downloads.download(self.url, self.digest, self.out)
        self.assertEqual(result, self.out)
        self.assertEqual(self.out.read_bytes(), self.data)
        self.assertFalse(self.part.exists())
        return [c.args[0].get_header("Range") for c in net.call_args_list], log.getvalue()

    def test_consecutive_ranges_resume_from_bytes_on_disk(self):
        self.part.write_bytes(self.data[:3])
        ranges, log = self.fetch(Response(self.data[3:8], "bytes 3-7/15"), Response(self.data[8:], "bytes 8-14/15"))
        self.assertEqual([s.split("-")[0] for s in ranges], ["bytes=3", "bytes=8"])
        self.assertIn("100.0%", log)

    def test_truncated_response_then_resume(self):
        ranges, _ = self.fetch(Response(self.data[:5], size=15), Response(self.data[5:], "bytes 5-14/15"))
        self.assertTrue(ranges[1].startswith("bytes=5-"))

    def test_ignored_range_restarts_stream(self):
        self.part.write_bytes(b"old")
        self.fetch(Response(self.data))

    def test_invalid_interval_never_appends_to_partial(self):
        self.part.write_bytes(self.data[:6])
        ranges, _ = self.fetch(Response(b"xxxx", "bytes 4-7/15"), Response(self.data))
        self.assertTrue(ranges[1].startswith("bytes=0-"))

    def test_stale_proxy_repeating_first_chunk_has_bounded_retries(self):
        parts = [Response(b"abc", "bytes 0-2/15") for _ in range(6)]
        with self.assertRaisesRegex(RuntimeError, "错误的文件范围"):
            self.fetch(*parts)
        self.assertFalse(self.out.exists())

    def test_bad_digest_keeps_previous_destination(self):
        self.out.write_bytes(b"previous")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            self.fetch(Response(b"damaged"))
        self.assertEqual(self.out.read_bytes(), b"previous")
        self.assertFalse(self.part.exists())

    def test_already_complete_downloads_do_not_hit_network(self):
        self.part.write_bytes(self.data)
        self.assertEqual(self.fetch()[0], [])
        self.assertEqual(self.fetch()[0], [])

    def test_416_discards_bad_offset(self):
        self.part.write_bytes(b"invalid offset   ")
        err = urllib.error.HTTPError(self.url, 416, "wrong range", {}, None)
        ranges, _ = self.fetch(err, Response(self.data))
        self.assertTrue(ranges[1].startswith("bytes=0-"))

    def test_retry_budget_keeps_data_for_next_invocation(self):
        with self.assertRaisesRegex(RuntimeError, "续传"):
            self.fetch(Response(b"abc", size=15), OSError("offline"), OSError("offline"))
        self.assertEqual(self.part.read_bytes(), b"abc")
        self.assertFalse(self.out.exists())

    def test_https_and_pinned_hash(self):
        for url, digest in [("http://example.invalid", self.digest), (self.url, "1234")]:
            with self.assertRaises(ValueError):
                downloads.download(url, digest, self.out)
        redirected = Response(self.data)
        redirected.geturl = lambda: "http://example.invalid/other"
        with self.assertRaises(ValueError):
            self.fetch(redirected)
        self.assertFalse(self.out.exists())

    def test_extract_windows_uv_from_wheel_without_installing_it(self):
        with zipfile.ZipFile(self.out, "w") as z:
            z.writestr("uv-1.data/scripts/uv.exe", self.data)
            z.writestr("uv-1.data/scripts/uvx.exe", b"unused")
        with patch.multiple(downloads, BIN=self.out.parent, EXE=".exe", fetch=Mock(return_value=self.out)):
            exe = downloads.tool_executable("uv")
        self.assertEqual(exe.read_bytes(), self.data)
        self.assertFalse(exe.with_name("uvx.exe").exists())


class Setup(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory(prefix="AI Cut 安装 ")
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        self.home = self.root / "私有环境"
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("AICUT_")}
        self.env.update(AICUT_HOME=str(self.home), PYTHONUTF8="1", XDG_CACHE_HOME=str(self.root / "缓存"))

    def entry(self, *args, rc=0):
        run = subprocess.run([sys.executable, "-B", SKILL / "cut", "setup", *args], env=self.env, cwd=self.root,
                             stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", timeout=50)
        self.assertEqual(run.returncode, rc, run.stderr[-500:])
        self.assertNotIn("Traceback", run.stderr)
        return run

    def test_plan_is_read_only_and_complete(self):
        data = json.loads(self.entry("--plan", "--json").stdout)
        self.assertTrue(data["host"]["supported"])
        self.assertEqual(data["home"], str(self.home.resolve()))
        self.assertFalse(data["ready"])
        self.assertIn(data["recommended"], rt.MODELS_MB)
        self.assertEqual(set(m["name"] for m in data["models"]), set(rt.MODELS_MB))
        self.assertTrue(data["blender"])
        self.assertFalse(self.home.exists())

    def test_non_tty_cannot_silently_download(self):
        self.assertIn("--yes", self.entry(rc=2).stderr)
        self.entry("--json", rc=2)
        self.entry("--model", "not-a-model", "--yes", rc=2)
        self.assertFalse(self.home.exists())

    def test_previous_selection_survives_a_missing_environment(self):
        self.home.mkdir()
        (self.home / "state.json").write_text(json.dumps({
            "schema": 1, "model": "small", "torch": "cpu", "blender": False, "verified": ["edit"]
        }))
        data = json.loads(self.entry("--plan", "--json").stdout)
        self.assertFalse(data["ready"])
        self.assertFalse(data["blender"])
        self.assertEqual(data["model"], "small")
        self.assertEqual(data["torch"], "cpu")
        override = json.loads(self.entry("--plan", "--model", "medium", "--blender", "install", "--json").stdout)
        self.assertEqual(override["model"], "medium")
        self.assertTrue(override["blender"])
        self.assertEqual(json.loads((self.home / "state.json").read_text())["model"], "small")

    def test_malformed_state_stays_unverified(self):
        self.home.mkdir()
        for body in ("{", "[]", '{"schema":1,"model":[]}', '{"schema":1,"model":"base","verified":{}}'):
            (self.home / "state.json").write_text(body)
            with patch.object(rt, "STATE", self.home / "state.json"):
                self.assertEqual(rt.settings(), {})

    def test_no_overwrite_of_existing_npm_project(self):
        directory = self.home / "motion"
        directory.mkdir(parents=True)
        file = directory / "package.json"
        file.write_text('{"name":"other-project"}')
        run = self.entry("--yes", "--blender", "skip", rc=1)
        self.assertIn("保护现有项目", run.stderr)
        self.assertEqual(file.read_text(), '{"name":"other-project"}')
        self.assertEqual(list(self.home.iterdir()), [directory])

    def test_platforms_models_and_integrity_data(self):
        self.assertTrue(rt.supported("win32", "AMD64"))
        self.assertTrue(rt.supported("darwin", "arm64"))
        for platform, cpu in (("win32","ARM64"), ("linux","x86_64"), ("darwin","x86_64")):
            self.assertFalse(rt.supported(platform, cpu))
        manifest = json.loads((SKILL / "assets/tools.json").read_text())
        self.assertEqual(set(manifest), {"darwin", "win32"})
        for items in manifest.values():
            self.assertEqual(set(items), {"blender", "node", "uv", "ffmpeg", "ffprobe"})
            for url, digest in items.values():
                self.assertTrue(url.startswith("https://"))
                self.assertRegex(digest, "^[0-9a-f]{64}$")
        self.assertEqual(set(setup.CHOICES), set(rt.MODELS_MB))
        self.assertEqual(setup.recommended(32, 3), "base")
        self.assertEqual(setup.recommended(8, 50), "small")
        self.assertEqual(setup.recommended(16, 50), "large-v3-turbo")

    def test_user_can_decline_or_pick_both_options(self):
        args = SimpleNamespace(model=None, weights=None, blender=None)
        p = {"model": "large-v3-turbo", "blender": True}
        with patch("builtins.input", side_effect=["", "", ""]):
            self.assertFalse(setup.choose(p, args))
        with patch("builtins.input", side_effect=["3", "n", "yes"]):
            self.assertTrue(setup.choose(p, args))
        self.assertEqual(p, {"model": "small", "blender": False})

    def test_no_ready_state_before_validation(self):
        self.home.mkdir()
        state = self.home / "state.json"
        state.write_text('{"original":true}')
        weights = self.home / "base.pt"
        weights.write_bytes(b"OK")
        choices = dict(blender=False, model="base", torch="cpu")
        args = SimpleNamespace(repair=False, weights=None)
        with contextlib.redirect_stdout(io.StringIO()), patch.object(rt, "STATE", state), patch.multiple(
                setup, python_env=Mock(), install_font=Mock(), javascript=Mock(), ff_ok=Mock(return_value=True),
                model=Mock(return_value=weights)), patch.dict(os.environ):
            with patch.object(setup, "validate", side_effect=RuntimeError("smoke")):
                with self.assertRaisesRegex(RuntimeError, "smoke"):
                    setup.run_install(choices, args)
            self.assertEqual(state.read_text(), '{"original":true}')
            with patch.object(setup, "validate", return_value=["edit", "asr", "qc", "remotion"]):
                setup.run_install(choices, args)
            ready = rt.settings()
            self.assertEqual(ready["weight"], setup.weight_stamp(weights))
            self.assertFalse(ready["blender"])
            weights.write_bytes(b"corrupt")
            self.assertNotEqual(ready["weight"], setup.weight_stamp(weights))

    def test_concurrent_setup_refused_and_lock_released(self):
        with patch.object(rt, "HOME", self.root):
            with setup.install_lock():
                with self.assertRaisesRegex(RuntimeError, "安装锁"), setup.install_lock():
                    self.fail("允许了并发安装")
            with setup.install_lock():
                pass

    def test_explicit_windows_build_switch_only_reinstalls_torch(self):
        for old, new in (("cpu", "cu132"), ("cu132", "cpu"), ("cpu", "auto")):
            flags = setup.torch_options(new, "2.15.0+" + old, old)
            self.assertEqual(flags, ["--torch-backend", new, "--reinstall-package", "torch"])
        for name in ("cpu", "cu132", "auto"):
            self.assertEqual(setup.torch_options(name, "", None), ["--torch-backend", name])
            self.assertEqual(setup.torch_options(name, "2.15.0+cpu" if name == "auto" else "2.15.0+" + name,
                                                 name), ["--torch-backend", name])

    def test_cpu_and_cuda_selection(self):
        torch = SimpleNamespace(cuda=SimpleNamespace(is_available=lambda: True))
        with patch.dict(os.environ, {"AICUT_TORCH": "cpu"}):
            self.assertEqual(voice.choose_device(torch, "auto"), "cpu")
        with patch.dict(os.environ, {"AICUT_TORCH": "auto"}):
            self.assertEqual(voice.choose_device(torch, "auto"), "cuda")
        torch.cuda.is_available = lambda: False
        self.assertEqual(voice.choose_device(torch, "auto"), "cpu")
        with self.assertRaisesRegex(ValueError, "CUDA"):
            voice.choose_device(torch, "cuda")

    def test_blender_cpu_fallback_must_render_valid_pixels(self):
        attempts = []
        def run(cmd, timeout):
            device = cmd[cmd.index("--device") + 1]
            attempts.append(device)
            if device == "auto":
                return False, "GPU compilation failed"
            Path(cmd[cmd.index("-o") + 1]).write_bytes(b"image")
            return True, "AI Cut Cycles device = CPU"
        sample = bytearray(192 * 108 * 3)
        with patch.object(doctor, "attempt", run), patch.object(doctor, "input_args", return_value=[]), patch.object(
                doctor.subprocess, "check_output", return_value=sample):
            self.assertFalse(doctor.test_frame("blender", self.root)[0])
            sample[(54 * 192 + 96) * 3] = 255
            passed, report = doctor.test_frame("blender", self.root)
            self.assertTrue(passed)
            self.assertEqual(report["fallback"], "cpu")
            self.assertIn("GPU", report["previousFailure"])
        self.assertEqual(attempts, ["auto", "cpu", "auto", "cpu"])

    def test_reported_device_does_not_override_explicit_choices(self):
        fixture = {"tools": {"blender": {"ok": True, "detail": {"still": "CPU", "fallback": "cpu"}}},
                   "requiredIssues": []}
        for n in ["encode", "font", "edit", "qc", "asr", "remotion"]:
            fixture["tools"][n] = {"ok": True, "detail": {}}
        plan = {"blender": True, "torch": "auto", "host": {"metal": False}}
        response = SimpleNamespace(stdout=json.dumps(fixture), returncode=0)
        with contextlib.redirect_stdout(io.StringIO()), patch.object(setup.subprocess, "run", return_value=response):
            self.assertIn("blender", setup.validate(plan, self.root / "tiny.pt"))
        self.assertEqual(plan["blender_device"], "cpu")
        self.assertEqual(plan["torch"], "auto")

    def test_windows_node_layout_and_no_overwrite(self):
        target = self.root / "node"
        with patch.multiple(downloads, HOME=self.root, NODE=target, WIN=True):
            for second in (False, True):
                archive = self.root / "node-win-x64.zip"
                with zipfile.ZipFile(archive, "w") as z:
                    z.writestr("node-win-x64/node.exe", b"bad" if second else b"ok")
                with patch.object(downloads, "fetch", return_value=archive):
                    if second:
                        with self.assertRaises(ValueError):
                            downloads.install_archive("node")
                    else:
                        downloads.install_archive("node")
                self.assertEqual((target / "node.exe").read_bytes(), b"ok")
