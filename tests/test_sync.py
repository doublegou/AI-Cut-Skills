import numpy as np
import soundfile as sf
from media import Set, read
from scipy.signal import resample_poly

# isort: split
# Local modules on the test fixture path
from sync import solve


class Clocks(Set):
    def test_positive_and_negative_offset(self):
        sr = 16000
        rng = np.random.default_rng(82)
        t = np.arange(sr * 10) / sr
        x = rng.normal(size=len(t)) * 0.055 * (0.7 + 0.45 * np.sin(4.3 * t))
        b = -0.24 * x[4800:] + 0.009 * rng.normal(size=len(x) - 4800)
        sf.write(self.root / "ref.wav", x, sr)
        sf.write(self.root / "ext.wav", b, sr)
        for names, expected in [(("ref.wav", "ext.wav"), 0.3), (("ext.wav", "ref.wav"), -0.3)]:
            r = self.info("sync", *names)
            self.assertAlmostEqual(r["mic_lag"], expected, delta=0.001)
            self.assertTrue(all(q["inverted"] for q in r["matched"]))
        self.cli("voice", "ref.wav", "--pauses-only", "-o", "early.json")
        self.cli("rough", "early.json", "--picture", self.cam, "--mic-lag", "-.3", "-o", "aligned.json")
        part = read(self.root / "aligned.json")["scenes"][0]
        self.assertAlmostEqual(part["layers"][0]["in"], 0)
        self.assertAlmostEqual(part["sound"][0]["in"], 0.3)

    def test_unrelated_noise_and_tone_are_ambiguous(self):
        rng = np.random.default_rng(44)
        args = [rng.normal(size=128000) * 0.03 for _ in range(2)]
        self.assertFalse(solve(*args)["usable"])
        tone = np.sin(np.arange(16000 * 12) * 2 * np.pi * 352 / 16000)
        self.assertFalse(solve(tone, tone)["usable"])
        no_match = self.info("sync", self.cam, self.cap / "voice.wav", status=2)
        self.assertIsNone(no_match["mic_lag"])

    def test_clock_drift(self):
        rng = np.random.default_rng(41)
        a = rng.normal(size=16000 * 65) * 0.15
        b = resample_poly(a, 2501, 2500)
        data = solve(a, b, search_sec=0.1)
        self.assertFalse(data["usable"])
        self.assertIsNone(data["mic_lag"])
        self.assertAlmostEqual(data["drift_ms"], -26, delta=3)

    def test_selected_frame_and_separate_sound(self):
        from contact import CELL, STRIP, sound_window
        from PIL import Image

        lagged = sound_window(self.cap / "voice.wav", -0.05, 0.29, 0)
        self.assertEqual(len(lagged), 4640)
        self.assertAlmostEqual(float(np.max(np.abs(lagged[:2200]))), 0, places=5)
        self.assertGreater(float(np.max(np.abs(lagged[2700:]))), 0.15)
        # 24000/1001 camera transient starts at 1.001s. The highlighted cell must show it.
        self.cli(
            "sheet",
            self.cam,
            "--sync",
            "--at",
            "1.033333",
            "0.0",
            "--hz",
            "30",
            "--region",
            ".29",
            "0",
            ".1",
            ".3",
            "--mic",
            self.cap / "voice.wav",
            "--mic-lag",
            ".2",
            "-o",
            "strip.png",
        )
        with Image.open(self.root / "strip.png") as img:
            self.assertEqual(img.width, STRIP + 144)
            a = np.array(img)
        for i in [5, 6, 7, 8]:
            rgb = a[148 + 80, 72 + i * CELL + CELL // 2]
            if i in (6, 7):
                self.assertTrue(min(rgb) > 200, rgb)
            else:
                self.assertTrue(rgb[0] > 200 and rgb[1] < 30, rgb)
        wave = a[148 + 158 : 148 + 201, 72:-72]

        def area(j):
            region = wave[:, CELL * j : CELL * (j + 1), :].astype(int)
            return int(((region[:, :, 1] - region[:, :, 0]) > 40).sum())

        self.assertGreater(area(4), 150)
        self.assertEqual(area(10), 0)

    def test_contact_sheet_argument_validation(self):
        base = ["sheet", self.cam, "--sync", "-o", "invalid.png"]
        for flags, code in [
            ([], 1),
            (["--at", "1", "--hz", "10"], 1),
            (["--at", "1", "--region", "0", "0", ".01", ".01"], 1),
            (["--at", "1", "--mic-lag", "4"], 1),
            (["--at", "1", "--scopes"], 2),
        ]:
            with self.subTest(flags=flags):
                self.cli(*base, *flags, status=code)
        self.assertFalse((self.root / "invalid.png").exists())
