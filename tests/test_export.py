"""Look at decoded pixels and real timestamps, not just the expected timeline."""

import subprocess

import numpy as np
import soundfile as sf
from media import Set, ff, pixels, read, save


class Delivery(Set):
    def test_short_cuts_and_frame_rates(self):
        # A single-frame white exposure between two normal GOPs used to give non-monotonic DTS.
        durations = [1, 15, 1, 2, 4, 12, 1, 1, 34, 9, 1]
        for fps in (24, 25, 30, 48, 50, 60):
            with self.subTest(fps=fps):
                parts = [
                    {"id": str(i), "n": n, "bg": "FEFEFE" if i % 2 else "000000", "intent": "检查点切"}
                    for i, n in enumerate(durations)
                ]
                parts[-3]["sound"] = [{"role": "fx", "cue": "lock", "db": -12, "at": 2}]
                save(self.root / "cut.json", {"media": {}, "fps": fps, "size": [96, 96], "scenes": parts})
                self.cli("render", "cut.json", "-o", "clock.mp4", "--stems", "--replace")
                qc = self.info("qc", "clock.mp4", "--report", "clock.cut.json")
                self.assertEqual(
                    qc["timing"],
                    {"pts_start": 0, "frames": sum(durations), "collisions": 0, "irregular_steps": 0},
                )
                self.assertEqual(
                    qc["color"],
                    {
                        "color_space": "bt709",
                        "color_range": "tv",
                        "color_primaries": "bt709",
                        "color_transfer": "bt709",
                    },
                )
                self.assertEqual(qc["color"], read(self.root / "clock.cut.json")["color"])
                actual = ff("-i", self.root / "clock.mp4", "-pix_fmt", "gray", "-f", "rawvideo", "-")
                frame = np.frombuffer(actual, np.uint8).reshape(-1, 96, 96)[:, 44, 52] > 180
                self.assertEqual(
                    frame.tolist(), [bool(i % 2) for i, n in enumerate(durations) for _ in range(n)]
                )
                wave, sr = sf.read(self.root / "clock.master.wav")
                self.assertEqual(len(wave), round(sr * sum(durations) / fps))
                start = (sum(durations[:-3]) + 2) * sr // fps
                self.assertEqual(abs(wave[:start]).max(), 0)
                self.assertGreater(abs(wave[start : start + sr // fps]).max(), 0.04)
                table = subprocess.check_output(
                    [
                        "ffprobe",
                        "-loglevel",
                        "error",
                        "-select_streams",
                        "v:0",
                        "-show_entries",
                        "packet=dts",
                        "-of",
                        "csv=p=0",
                        self.root / "clock.mp4",
                    ],
                    text=True,
                )
                self.assertEqual(set(np.diff([int(s) for s in table.splitlines()])), {120000 // fps})

    def test_find_repeated_movie_even_without_plan(self):
        source = self.root / "repeat.mp4"
        ff(
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=320x180:d=5:r=30",
            "-filter_complex",
            "[0:v]split=2[x][y];[x][y]concat=n=2:v=1:a=0[out]",
            "-map",
            "[out]",
            "-c:v",
            "libx264",
            "-crf",
            "13",
            source,
        )
        d = self.info("qc", source, "--allow-silent")
        self.assertTrue(any(abs(b - a - 5) < 0.02 for a, b in d["similar_pairs"]))
        self.assertTrue(any("复用" in x for x in d["review"]))

    def test_one_frame_selection(self):
        save(
            self.root / "single.json",
            {
                "media": {},
                "fps": 60,
                "size": [96, 96],
                "scenes": [{"id": "dip", "intent": "白闪", "n": 1, "bg": "FFFFFF"}],
            },
        )
        self.cli("render", "single.json", "-o", "single.mp4")
        self.assertEqual(read(self.root / "single.cut.json")["frames"], 1)
        d = self.info("qc", "single.mp4", "--report", "single.cut.json", "--allow-silent")
        self.assertEqual(d["timing"]["frames"], 1)

    def test_idle_capture_does_not_reveal_a_future_state(self):
        from sheet import get

        # No packets for 4.53s. A click changes the panel from red to blue at exactly 5.0s.
        held = self.root / "idle.mp4"
        ff(
            "-f",
            "lavfi",
            "-i",
            "color=red:s=320x180:r=30:d=7",
            "-vf",
            "drawbox=color=blue:w=320:h=180:t=fill:enable='gte(n,150)',select='lt(n,15)+gte(n,150)'",
            "-fps_mode",
            "vfr",
            "-c:v",
            "libx264",
            held,
        )
        self.assertGreater(get(held, 4.995, 320).getpixel((50, 50))[0], 230)
        self.assertGreater(get(held, 5.000, 320).getpixel((50, 50))[2], 230)
        shots = []
        expected = []
        for i, speed in enumerate([0.5, 1, 1.5, 2, 3]):
            switch = int(np.ceil(15 / speed))
            length = switch + 5
            shots.append(
                {
                    "id": f"s{i}",
                    "n": length,
                    "intent": "不能抢在点击前给结果",
                    "layers": [{"src": "panel", "in": 4.5, "speed": speed}],
                    "checks": [
                        {
                            "name": "进入",
                            "layer": 0,
                            "visible": switch,
                            "verdict": switch + 2,
                            "sourceTime": 5,
                            "roi": [0.1, 0.2, 0.5, 0.5],
                        }
                    ],
                }
            )
            expected.extend([False] * switch + [True] * 5)
        save(
            self.root / "held.json",
            {
                "size": [320, 180],
                "fps": 30,
                "media": {"panel": {"path": held.name, "kind": "screen", "mask": []}},
                "scenes": shots,
            },
        )
        self.cli("render", "held.json", "-o", "held.mp4")
        self.assertEqual((pixels(self.root / "held.mp4")[:, 50, 50, 2] > 210).tolist(), expected)
        info = self.info(
            "qc", "held.mp4", "--report", "held.cut.json", "--plan", "held.json", "--allow-silent"
        )
        self.assertEqual([e["suspicious"] for e in info["result_regions"]], [0] * len(shots))

    def test_quiet_mic_review_is_relative_to_delivery_brief(self):
        shot = {
            "id": "mic",
            "n": 72,
            "intent": "独立人声音量",
            "layers": [{"src": "take"}],
            "sound": [{"src": "take", "role": "voice", "db": -14}],
        }
        save(
            self.root / "quiet.json",
            dict(
                size=[320, 180],
                fps=30,
                media={"take": {"kind": "camera", "path": self.cam.name}},
                scenes=[shot],
            ),
        )
        self.cli("render", "quiet.json", "-o", "quiet.mp4")
        opts = ["qc", "quiet.mp4", "--report", "quiet.cut.json"]
        check = self.info(*opts)
        self.assertTrue(check["signal_pass"])
        self.assertTrue(any("偏轻" in x for x in check["review"]))
        level = check["signal"]["integrated_lufs"]
        self.assertLess(level, -26)
        self.assertFalse(any("响度" in x for x in self.info(*opts, "--target", str(level))["review"]))
        self.assertTrue(any("项目目标" in x for x in self.info(*opts, "--target", "-16")["review"]))
