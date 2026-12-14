import numpy as np
import soundfile as sf
from media import Set, ff, plan, read, save

# isort: split
from sound import ride, voice_review


class Dialogue(Set):
    def test_lift_at_exact_samples(self):
        # dB is relative to the clip. Gain changes must interpolate inside, not just between frames.
        x = np.ones((48000 * 12, 2), dtype=np.float32)
        y = ride(x, [[0, 0], [300, -12], [342, -12], [350, 6]], 1600)
        self.assertAlmostEqual(y[0, 0], 1)
        for frame, level in [(150, -6), (300, -12), (329, -12), (346, -3), (350, 6), (358, 6)]:
            self.assertAlmostEqual(float(y[frame * 1600, 0]), 10 ** (level / 20), places=6)
        self.assertTrue(np.array_equal(y[:, 0], y[:, 1]))
        self.assertLess(float(np.abs(np.diff(y[:, 0])).max()), 0.001)

    def test_voice_competition_and_local_fix(self):
        ff("-f", "lavfi", "-i", "sine=f=891:r=48000:d=3", self.root / "piano.wav")
        video = {"in": 0, "src": "camera"}
        background = {"at": 6, "n": 72, "src": "piano", "role": "music", "db": 2}
        shot = dict(
            id="line",
            intent="听清中间一句",
            n=90,
            layers=[video],
            sound=[dict(src="camera", role="voice"), background],
        )
        sequence = dict(
            size=[320, 180],
            fps=30,
            media={
                "camera": dict(kind="camera", path=self.cam.name),
                "piano": dict(kind="audio", path="piano.wav"),
            },
            scenes=[shot],
        )

        def submit(stem):
            save(self.root / (stem + ".json"), sequence)
            self.cli("render", stem + ".json", "--stems", "-o", stem + ".mp4")
            return self.info("qc", stem + ".mp4", "--report", stem + ".cut.json")

        a = submit("before-ride")
        self.assertTrue(any("频带" in m for m in a["review"]))
        (item,) = a["voice_review"]["competition"]
        self.assertLessEqual(item["start_sec"], 0.2)
        self.assertGreaterEqual(item["end_sec"], 2.6)
        background["gainKeys"] = [[0, 0], [6, -16], [68, -16], [72, 0]]
        b = submit("after-ride")
        self.assertFalse(b["voice_review"]["competition"])
        self.assertFalse(any("频带" in m for m in b["review"]))
        result = self.info(
            "compare",
            "before-ride.cut.json",
            "after-ride.cut.json",
            "--lock-picture",
            "--allow",
            "line",
            "--lock-subs",
            "--lock-times",
        )
        self.assertEqual(result["changed"], {"line": ["audio"]})
        self.assertEqual(result["locked_tracks"], {"subs": True, "picture": True})
        v0, v1 = (sf.read(self.root / (s + "-ride.voice.wav"))[0] for s in ("before", "after"))
        self.assertTrue(np.array_equal(v0, v1))
        m0, m1 = (sf.read(self.root / (s + "-ride.music.wav"))[0][24000:48000] for s in ("before", "after"))
        self.assertAlmostEqual(
            float(20 * np.log10(np.linalg.norm(m1) / np.linalg.norm(m0))), -16.0, places=3
        )
        self.assertFalse(read(self.root / "after-ride.cut.json")["audio"]["voice_review"]["mono_loss"])

    def test_downmix_and_short_events(self):
        # A mono channel folded to one side is intentional. Opposite polarity cancels on a phone.
        x = np.sin(np.arange(48000 * 11) * 2 * np.pi * 527 / 48000) * 0.1
        v = np.stack([x, x], axis=1)
        v[:48000, 1] = 0
        v[-48000:, 1] *= -1
        m = v.copy()
        m[48000 : 48000 + 3000] += v[48000 : 48000 + 3000]
        r = voice_review(v, m)
        self.assertFalse(r["competition"])
        self.assertEqual(len(r["mono_loss"]), 1)
        self.assertAlmostEqual(r["mono_loss"][0]["start_sec"], 10.0, delta=0.1)
        self.assertLess(r["mono_loss"][0]["min_db"], -35)
        self.assertFalse(voice_review(v[:100], m[:100])["competition"])

    def test_invalid_envelope(self):
        for keys in (
            [],
            [[0, -4]],
            [[0, 0], [2, -10], [2, 0]],
            [[0, 0], [200, 0]],
            [[0, 0], [5, 40]],
            [[1, 0], [5, 0]],
            [[0, 0], [5.5, -12]],
            None,
        ):
            with self.subTest(keys=keys):
                p = plan()
                p["scenes"][0]["sound"][0]["gainKeys"] = keys
                save(self.root / "bad-mix.json", p)
                self.assertIn("音量", self.cli("check", "bad-mix.json", status=1).stderr)
