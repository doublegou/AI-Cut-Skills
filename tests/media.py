"""Tiny self-contained film set. No personal material or network needed."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import soundfile as sf

BASE = Path(__file__).resolve().parents[1]
SKILL = Path(os.environ.get("AICUT_TEST_SKILL") or BASE / "ai-cut").resolve()
CUT = SKILL / "cut"
sys.path.insert(0, str(SKILL / "scripts"))


def ff(*args):
    return subprocess.check_output(["ffmpeg", "-nostdin", "-loglevel", "error", *args], timeout=60)


def read(path):
    return json.loads(Path(path).read_text())


def save(path, data):
    Path(path).write_text(json.dumps(data, ensure_ascii=False) + "\n")


def pixels(movie):
    raw = ff("-i", movie, "-pix_fmt", "rgb24", "-f", "rawvideo", "-")
    return np.frombuffer(raw, dtype=np.uint8).reshape(-1, 180, 320, 3)


def fixture(root):
    cap = root / "演示 1.cap"
    cap.mkdir()
    # Two colors on opposite sides, plus a single visual transient at 1 second.
    cam = root / "口播 01.mov"
    lav = "color=c=red:s=320x180:r=24000/1001:d=4.2"
    filt = "drawbox=160:0:160:180:blue:t=fill,drawbox=90:0:45:65:white:t=fill:enable='between(t,1,1.065)'"
    ff(
        "-f",
        "lavfi",
        "-i",
        lav,
        "-f",
        "lavfi",
        "-i",
        "sine=f=661:r=48000:d=4.2",
        "-vf",
        filt,
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "pcm_s16le",
        cam,
    )
    rotated = root / "竖拍.mp4"
    ff("-display_rotation", "90", "-i", cam, "-map", "0:v", "-c:v", "copy", rotated)
    display = cap / "vfr.mp4"
    ff(
        "-f",
        "lavfi",
        "-i",
        "testsrc2=size=320x180:rate=60:duration=4.2",
        "-vf",
        "select='not(eq(mod(n,5),1))'",
        "-an",
        "-fps_mode",
        "vfr",
        "-c:v",
        "libx264",
        display,
    )
    ff("-f", "lavfi", "-i", "color=c=yellow:s=320x180:d=0.2", "-frames:v", "1", root / "still.png")
    mic = cap / "voice.wav"
    sr = 48000
    wave = np.zeros(sr * 4)
    t = np.arange(38400) / sr
    tone = np.sin(2 * np.pi * (241 * t + 52 * t * t)) * 0.18
    wave[4800:43200] = tone
    wave[115200:153600] = tone
    sf.write(mic, wave, sr)
    cursor = cap / "cursor.json"
    save(
        cursor,
        {
            "moves": [
                {"time_ms": 0, "x": 0.65, "y": 0.45},
                {"time_ms": 100, "x": 0.67, "y": 0.5},
                {"time_ms": 870, "x": 1.1, "y": 0.5},
            ],
            "clicks": [{"time_ms": 150, "down": True}, {"time_ms": 158, "down": False}],
        },
    )
    save(
        cap / "recording-meta.json",
        {
            "status": {"status": "Complete"},
            "segments": [
                {
                    "display": {"path": "vfr.mp4", "start_time": 0.15},
                    "mic": "voice.wav",
                    "cursor": "cursor.json",
                },
                {"display": "vfr.mp4", "camera": {"path": "../口播 01.mov"}},
            ],
        },
    )
    (root / "校对.srt").write_text(
        "1\n00:00:00,120 --> 00:00:00,850\n再来试一次\n\n2\n00:00:02,450 --> 00:00:03,200\n再来试一次\n\n",
        encoding="utf-8-sig",
    )
    return cam, cap


def plan():
    return {
        "size": [320, 180],
        "fps": 30,
        "look": {"captionSize": 14, "captionPlate": True},
        "keep": ["演示", "确认"],
        "avoid": ["草稿"],
        "media": {
            "cam": {"path": "口播 01.mov", "kind": "camera", "mirror": True},
            "ui": {
                "path": "演示 1.cap/vfr.mp4",
                "kind": "screen",
                "mask": [[0, 0, 1, 0.21]],
                "cursor": "演示 1.cap/cursor.json",
            },
            "frame": {"path": "still.png", "kind": "still"},
        },
        "scenes": [
            {
                "id": "talk",
                "n": 33,
                "intent": "镜像保留左右关系",
                "layers": [{"src": "cam"}],
                "sound": [{"role": "voice", "src": "cam", "db": -1, "pan": 0.05}],
                "titles": [
                    {
                        "text": "演示",
                        "xy": [159, 112],
                        "size": 18,
                        "anchor": "center",
                        "tracking": 1,
                        "effect": "track",
                        "exit": 6,
                    }
                ],
                "subs": [[2, 26, "第一句"]],
            },
            {
                "id": "reveal",
                "n": 45,
                "intent": "点击结果",
                "layers": [
                    {
                        "src": "ui",
                        "pointer": 1,
                        "pointerEnd": 25,
                        "speed": 1.5,
                        "radius": 9,
                        "shutter": 0.5,
                        "keys": [
                            {"f": 0, "yaw": -11, "blur": 1.1, "roll": -2, "box": [5, 2, 303, 171]},
                            {
                                "f": 9,
                                "yaw": 0,
                                "blur": 0,
                                "roll": 0,
                                "box": [0, 0, 320, 180],
                                "ease": "smoother",
                            },
                        ],
                    },
                    {
                        "src": "cam",
                        "box": [9, 119, 50, 50],
                        "radius": 9,
                        "fit": "cover",
                        "shadow": 0.48,
                        "border": "EADDCC",
                        "in": 1.1,
                    },
                ],
                "sound": [
                    {"role": "voice", "src": "cam", "in": 1.1},
                    {"role": "fx", "cue": "detent", "at": 3, "db": -15},
                ],
                "subs": [[16, 39, "确认结果"]],
                "checks": [
                    {
                        "name": "选择",
                        "click": 3,
                        "visible": 12,
                        "verdict": 16,
                        "hold": 18,
                        "end": 40,
                        "roi": [0.47, 0.38, 0.13, 0.16],
                        "layer": 0,
                        "sourceTime": 0.6,
                    }
                ],
            },
            {
                "id": "end",
                "n": 24,
                "intent": "停一拍",
                "layers": [
                    {"src": "frame"},
                    {"src": "cam", "freeze": True, "in": 1.1, "box": [120, 62, 80, 45], "opacity": 0.51},
                ],
                "sound": [{"role": "voice", "src": "cam", "in": 2.6}],
            },
        ],
    }


class Set(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        tmp = tempfile.TemporaryDirectory(prefix="AI Cut 试片 ")
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        cls.cam, cls.cap = fixture(cls.root)
        save(cls.root / "剪辑.json", plan())

    def cli(self, *args, status=0):
        out = subprocess.run([sys.executable, "-B", CUT, *args], cwd=self.root, encoding="utf-8",
                             env={**os.environ, "AICUT_PYTHON": sys.executable}, capture_output=True, timeout=90)
        self.assertEqual(out.returncode, status, f"{args} {out.stderr[-1000:]} {out.stdout[-800:]}")
        return out

    def info(self, *args, status=0):
        return json.loads(self.cli(*args, status=status).stdout)
