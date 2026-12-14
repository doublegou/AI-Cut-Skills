"""Installation, doctor fault isolation, and a scratch-project acceptance exercise."""

import json
import os
import re
import shutil
import sys
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml
from media import SKILL, fixture, read, save


class Contract(unittest.TestCase):
    def test_instructions(self):
        doc = (SKILL / "SKILL.md").read_text()
        metadata = yaml.safe_load(doc.split("---", 2)[1])
        self.assertEqual(metadata["name"], "ai-cut")
        self.assertGreater(len(metadata["description"]), 32)
        self.assertEqual(re.findall(r"^### (\d\d) ", doc, re.M), [f"{i:02d}" for i in range(1, 9)])
        spec = yaml.safe_load((SKILL / "agents/openai.yaml").read_text())["interface"]
        self.assertEqual(spec["display_name"], "AI Cut")
        self.assertIn("$ai-cut", spec["default_prompt"])
        for file in SKILL.rglob("*.md"):
            body = file.read_text()
            self.assertNotIn("/Users/", body)
            for target in re.findall(r"\]\(([^)]+)\)", body):
                if target.startswith(("http:", "https:", "#")):
                    continue
                path = (file.parent / target.split("#")[0]).resolve()
                self.assertTrue(path.is_file(), (file, target))
                self.assertTrue(path.is_relative_to(SKILL))
        for file in (SKILL / "references").glob("*.md"):
            self.assertIn("references/" + file.name, doc, file)

    def setUp(self):
        td = tempfile.TemporaryDirectory(prefix="新的一期 仓库外 ")
        self.addCleanup(td.cleanup)
        self.root = Path(td.name)
        self.link = self.root / "技能 目录"
        shutil.copytree(SKILL, self.link, ignore=shutil.ignore_patterns("__pycache__", ".DS_Store"))
        self.workspace = self.root / "本期"
        self.workspace.mkdir()

    def launch(self, *args, rc=0):
        cp = subprocess.run(
            [sys.executable, "-B", self.link / "cut", *args],
            cwd=self.workspace,
            env={**os.environ, "PYTHONNOUSERSITE": "1", "AICUT_PYTHON": sys.executable},
            timeout=120,
            encoding="utf-8",
            capture_output=True,
        )
        self.assertEqual(cp.returncode, rc, (args, cp.stderr[-500:], cp.stdout[:500]))
        return cp.stdout

    def test_local_entry(self):
        cmds = self.launch("--help").splitlines()[0].split(" · ")[1].split(" / ")
        self.assertGreaterEqual(len(set(cmds)), 14)
        reference = (SKILL / "references/engine.md").read_text()
        for command in cmds:
            self.assertIn("usage:", self.launch(command, "--help"))
            self.assertIn(command, reference)

    def test_missing_probe_keeps_a_readable_environment_report(self):
        tools = self.root / "可用工具"
        tools.mkdir()
        binary = Path(shutil.which("ffmpeg"))
        if os.name == "nt":
            shutil.copy2(binary, tools / "ffmpeg.exe")
        else:
            (tools / "ffmpeg").symlink_to(binary)
        run = subprocess.run(
            [sys.executable, "-B", self.link / "cut", "doctor", "--need", "edit", "qc", "--smoke"],
            cwd=self.workspace,
            env={**os.environ, "PATH": str(tools), "AICUT_HOME": str(self.root / "专用环境"), "AICUT_PYTHON": sys.executable},
            timeout=90,
            encoding="utf-8",
            capture_output=True,
        )
        self.assertEqual(run.returncode, 1, run.stderr)
        report = json.loads(run.stdout)
        self.assertEqual(report["requiredIssues"], ["encode", "ffprobe", "qc"])
        self.assertTrue(report["tools"]["ffmpeg"]["ok"])
        self.assertIn("ffprobe", report["tools"]["encode"]["detail"])

    def test_optional_dependencies_are_isolated(self):
        path = self.workspace / "损坏的项目/node_modules/react"
        path.mkdir(parents=True)
        (path / "package.json").write_text('{"version":')
        data = json.loads(
            self.launch("doctor", "--project", "损坏的项目", "--need", "edit", "qc", "--smoke")
        )
        self.assertEqual(data["requiredIssues"], [])
        self.assertFalse(data["tools"]["remotion"]["ok"])
        self.assertTrue(data["tools"]["font"]["ok"])
        self.assertLess(data["tools"]["qc"]["detail"]["test_true_peak"], 0)
        broken = json.loads(self.launch("doctor", "--project", "损坏的项目", "--need", "remotion", rc=1))
        self.assertEqual(broken["requiredIssues"], ["remotion"])
        (self.workspace / "bad.pt").write_bytes(b"broken weights")
        unavailable = json.loads(
            self.launch("doctor", "--model", "bad.pt", "--need", "asr", "--smoke", rc=1)
        )
        self.assertEqual(unavailable["requiredIssues"], ["asr"])

    def test_from_documented_example_in_a_new_project(self):
        # Use a snapshot of our documented minimal plan, not test-only schema.
        path = self.workspace
        self.assertFalse(list(path.iterdir()))
        src = path / "素材"
        src.mkdir()
        cam, _ = fixture(src)
        shutil.copy(cam, path / "camera.mov")
        ref = (SKILL / "references/engine.md").read_text()
        data = json.loads(re.search(r"\x60{3}json\n(.*?)\n\x60{3}", ref, re.S)[1])
        save(path / "plan.json", data)
        self.launch("probe", "素材", "camera.mov", "-o", "inventory.json")
        self.assertGreaterEqual(len(read(path / "inventory.json")["assets"]), 5)
        self.launch("voice", "camera.mov", "--pauses-only", "-o", "pauses.json")
        self.launch("check", "plan.json", "--typeset")
        self.launch("board", "plan.json", "-o", "board.jpg")
        self.launch("render", "plan.json", "--stems", "-o", "out/film.mp4")
        d = json.loads(
            self.launch(
                "qc",
                "out/film.mp4",
                "--report",
                "out/film.cut.json",
                "--plan",
                "plan.json",
                "-o",
                "out/test.json",
            )
        )
        self.assertTrue(d["signal_pass"])
        self.assertIn("caption_preview", d)
        self.launch(
            "study",
            "out/film.mp4",
            "--report",
            "out/film.cut.json",
            "-o",
            "out/timing.json",
            "--chart",
            "out/分析.jpg",
        )
        self.assertTrue((path / "out/分析.jpg").is_file())
        before = read(path / "out/film.cut.json")
        self.assertEqual(before["frames"], 60)
        self.assertEqual(before["size"], [1920, 1080])
        self.assertTrue((path / "out/film.voice.wav").is_file())
        data["scenes"][0]["subs"][0][2] = "看结果"
        save(path / "plan.json", data)
        self.launch("render", "plan.json", "-o", "out/revision.mp4")
        delta = json.loads(
            self.launch(
                "compare", "out/film.cut.json", "out/revision.cut.json", "--allow", "intro", "--lock-times"
            )
        )
        self.assertEqual(delta["unexpected"], [])
        self.assertIn("subs", delta["changed"]["intro"])
        self.assertNotIn("audio", delta["changed"]["intro"])
