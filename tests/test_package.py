"""Release checks run against the local source and the extracted CI archive."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

from media import SKILL
from package_skill import build, verify, SOURCES


class Release(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory(prefix="AI Cut 发行 ")
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)

    def test_public_skill_is_one_reviewed_directory(self):
        actual = {p.relative_to(SKILL).as_posix() for p in SKILL.rglob("*")
                  if p.is_file() and p.name != ".DS_Store" and "__pycache__" not in p.parts}
        self.assertEqual(actual, SOURCES)
        self.assertEqual([p.name for p in SKILL.rglob("requirements*.txt")], ["requirements.txt"])
        pkg = json.loads((SKILL / "package.json").read_text(encoding="utf-8"))
        lock = json.loads((SKILL / "package-lock.json").read_text(encoding="utf-8"))["packages"]
        self.assertTrue(pkg["private"])
        self.assertEqual(pkg["dependencies"], lock[""]["dependencies"])
        for name, version in pkg["dependencies"].items():
            self.assertEqual(lock["node_modules/" + name]["version"], version)
        for key in ("compositor-darwin-arm64", "compositor-win32-x64-msvc"):
            self.assertIn("node_modules/@remotion/" + key, lock)
        for k, data in lock.items():
            if k:
                self.assertTrue(data.get("resolved", "").startswith("https://registry.npmjs.org/"), k)
                self.assertRegex(data["integrity"], "^sha512-")

    def test_build_is_portable_and_repeatable(self):
        copy = self.root / "source"
        shutil.copytree(SKILL, copy)
        for private in ("拍摄.mov", "models/语音.pt", "assets/私人照片.png", ".env", "references/临时复盘.md"):
            target = copy / private
            target.parent.mkdir(exist_ok=True, parents=True)
            target.write_bytes(b"private")
        clean = build(self.root / "first", SKILL)
        guarded = build(self.root / "next", copy)
        self.assertEqual(clean.read_bytes(), guarded.read_bytes())
        with zipfile.ZipFile(clean) as z:
            self.assertEqual(len(z.namelist()), len(SOURCES))
            self.assertEqual(z.getinfo("ai-cut/cut").external_attr >> 16, 0o100755)
        work = self.root / "install"
        verify(clean, SKILL, work)
        subprocess.run([sys.executable, "-B", work / "ai-cut" / "cut", "--help"], cwd=work,
                       env={**os.environ, "AICUT_HOME": str(self.root / "new")}, capture_output=True,
                       check=True, timeout=20)
        self.assertFalse((self.root / "new").exists())

    def test_detect_tampering_and_protect_previous_install(self):
        archive = build(self.root, SKILL)
        work = self.root / "install"
        verify(archive, SKILL, work)
        with self.assertRaises(FileExistsError):
            verify(archive, SKILL, work)
        with archive.open("ab") as f:
            f.write(b"trailing data")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            verify(archive, SKILL, self.root / "other")
        self.assertFalse((self.root / "other").exists())
