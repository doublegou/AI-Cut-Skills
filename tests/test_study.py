"""A repeated reference is not needed. Generate known cuts, continuous motion and clean flashes."""

from media import Set, ff, read, save
from PIL import Image


class Study(Set):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.src = cls.root / "朱红 ◇ 影调.mov"
        fil = "drawbox=w=iw:h=ih:c=white:t=fill:enable='eq(n,15)',drawbox=w=iw:h=ih:c=blue:t=fill:enable='gte(n,30)'"
        ff(
            "-f",
            "lavfi",
            "-i",
            "color=c=red:s=320x180:r=30:d=3",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000:duration=3",
            "-vf",
            fil,
            "-c:v",
            "libx264",
            "-c:a",
            "pcm_s16le",
            cls.src,
        )

    def test_study_timestamps_and_color(self):
        self.cli("study", self.src, "-o", "table.json", "--chart", "rhythm.jpg")
        result = read(self.root / "table.json")
        self.assertEqual(result["possible_cuts"], [1.0])
        self.assertEqual(result["possible_flash"], [0.5])
        self.assertEqual(result["samples"], 90)
        self.assertEqual(result["audio_track"], 0)
        self.assertGreater(result["buckets"][0]["luma"], result["buckets"][-1]["luma"])
        self.assertGreater(result["buckets"][3]["max_rms_dbfs"], -24)
        with Image.open(self.root / "rhythm.jpg") as im:
            self.assertGreater(im.width, 1600)
            self.assertGreater(im.height, 800)
        self.cli("study", self.src, "-o", "table.json", "--chart", "rhythm.jpg", status=1)

    def test_color_sheet_selects_displayed_states(self):
        args = ["sheet", self.src, "--at", "0.1", "0.5", "1.0"]
        self.cli(*args, "--scopes", "--region", "0.25", "0.20", "0.5", "0.6", "-o", "值域.png")
        with Image.open(self.root / "值域.png") as im:
            self.assertEqual(im.size, (1920, 1306))
            red, white, blue = [im.getpixel((290, 332 + j * 340)) for j in range(3)]
            self.assertGreater(red[0] - red[2], 230)
            self.assertGreater(min(white), 230)
            self.assertGreater(blue[2] - blue[0], 230)
            self.assertGreater(max(im.getpixel((1200, y))[0] for y in range(204, 215)), 220)
            self.assertLess(max(im.getpixel((1200, y))[0] for y in range(884, 895)), 63)
        self.cli(*args, "--scopes", "--region", "0.9", "0.5", "0.5", "0.6", "-o", "bad.jpg", status=1)
        self.cli(*args, "--region", "0", "0", "1", "1", "-o", "bad.jpg", status=1)
        self.assertFalse((self.root / "bad.jpg").exists())

    def test_waveform_tracks_horizontal_position(self):
        import numpy as np
        from scopes import channels, waveform

        stripes = np.array([[(0, 0, 0), (255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 255)]], np.uint8)
        luma = channels(stripes)[0]
        self.assertEqual(luma[0].tolist(), [0, 54, 182, 18, 255])
        plot = np.asarray(waveform(luma, 5, "FEFEFE"))
        self.assertEqual(plot[:, :, 0].argmax(0).tolist(), [255, 201, 73, 237, 0])

    def test_source_time_and_inputs(self):
        self.cli(
            "study",
            self.src,
            "-o",
            "selection.json",
            "--start",
            "0.75",
            "--length",
            "0.75",
            "--hz",
            "24",
            "--region",
            "0.1",
            "0.1",
            "0.8",
            "0.8",
        )
        d = read(self.root / "selection.json")
        self.assertEqual(d["possible_cuts"], [1])
        self.assertEqual(d["samples"], 18)
        self.assertEqual(d["buckets"][0]["at"], 0.75)
        self.assertFalse(d["possible_flash"])
        save(self.root / "old.json", {"ai_cut_report": 1, "sha256": "incorrect"})
        self.cli("study", self.src, "-o", "out.json", "--report", "old.json", status=1)
        self.cli("study", self.src, "-o", "old.json", status=1)
        self.cli("study", self.src, "-o", "out.json", "--region", "0.8", "0", "1", "1", status=1)

    def test_smooth_picture_silent_movie(self):
        film = self.root / "dusk.mp4"
        ff(
            "-f",
            "lavfi",
            "-i",
            "color=c=white:s=320x180:r=30:d=3",
            "-vf",
            "fade=t=in:st=0:d=2.2",
            "-c:v",
            "libx264",
            film,
        )
        self.cli("study", film, "-o", "fade.json", "--chart", "fade.png")
        d = read(self.root / "fade.json")
        self.assertEqual(d["possible_cuts"], [])
        self.assertEqual(d["possible_flash"], [])
        self.assertIsNone(d["audio_track"])
        self.assertIsNone(d["buckets"][0]["max_rms_dbfs"])
        self.assertGreater(d["buckets"][3]["image_change"], d["buckets"][-1]["image_change"])
