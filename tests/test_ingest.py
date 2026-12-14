from pathlib import Path

from media import Set, ff, plan, read, save


class Intake(Set):
    def test_general_probe(self):
        self.cli("probe", ".", "-o", "素材.json")
        d = read(self.root / "素材.json")
        assets = {Path(r["path"]).name: r for r in d["assets"]}
        self.assertEqual(set(assets), {"口播 01.mov", "vfr.mp4", "voice.wav", "still.png", "竖拍.mp4"})
        self.assertEqual(assets["still.png"]["kind"], "still")
        self.assertEqual(assets["vfr.mp4"]["tracks"][0]["cadence"], "check-vfr")
        self.assertEqual(assets["竖拍.mp4"]["tracks"][0]["display_size"], [180, 320])
        self.assertEqual(assets["口播 01.mov"]["tracks"][0]["avg_frame_rate"], "24000/1001")
        self.assertTrue(any(p.endswith(".srt") for p in d["sidecars_or_projects"]))
        self.assertEqual(len(d["bundles"]), 1)
        a, b = d["bundles"][0]["segments"]
        self.assertEqual(a["tracks"]["display"]["offset_sec"], 0.15)
        self.assertEqual(a["tracks"]["display"]["asset"], b["tracks"]["display"]["asset"])
        self.assertEqual(a["clicks"], [{"time": 0.15, "xy": [0.67, 0.5], "inside": True}])
        self.assertNotIn("camera", b["tracks"])
        self.assertTrue(any("超出工程" in v for v in d["warnings"]))

    def test_malformed_project_keeps_nested_and_loose_sources(self):
        import shutil
        import tempfile

        with tempfile.TemporaryDirectory(dir=self.root) as td:
            p = Path(td) / "缺轨.cap"
            (p / "segments").mkdir(parents=True)
            shutil.copy(self.cam, p / "direct.mov")
            shutil.copy(self.cap / "voice.wav", p / "segments/mic.wav")
            try:
                (p / "shortcut.mov").symlink_to(self.cam)
            except OSError as error:
                if getattr(error, "winerror", 0) != 1314:
                    raise
            meta = p / "recording-meta.json"
            for bad in ("{", None):
                if bad:
                    meta.write_text(bad)
                else:
                    save(meta, {"segments": [{"camera": "old.mov", "mic": "segments/mic.wav"}]})
                self.cli("probe", p, "-o", "salvage.json")
                data = read(self.root / "salvage.json")
                self.assertEqual({Path(m["path"]).name for m in data["assets"]}, {"direct.mov", "mic.wav"})
                self.assertTrue(data["warnings"])

    def test_non_square_pixel_material_and_its_preview(self):
        import tempfile

        from PIL import Image

        with tempfile.TemporaryDirectory(dir=self.root) as td:
            film = Path(td) / "wide.mp4"
            ff(
                "-f",
                "lavfi",
                "-i",
                "color=c=green:s=240x180:r=30:d=1",
                "-vf",
                "setsar=4/3",
                "-an",
                "-c:v",
                "libx264",
                film,
            )
            self.cli("probe", film, "-o", "wide.json")
            self.assertEqual(
                read(self.root / "wide.json")["assets"][0]["tracks"][0]["display_size"], [320, 180]
            )
            last = Path(td) / "verify.png"
            self.cli("sheet", film, "--at", "0.45", "--width", "320", "-o", last)
            with Image.open(last) as im:
                self.assertEqual(im.size, (320 + 16, 180 + 25 + 16))

    def test_unreadable_and_foreign_json(self):
        path = self.root / "损坏.mp4"
        path.write_bytes(b"invalid data")
        try:
            self.cli("probe", path, "-o", "bad.json", status=2)
            self.assertEqual(read(self.root / "bad.json")["assets"][0]["kind"], "unreadable")
        finally:
            path.unlink()
        before = read(self.root / "剪辑.json")
        self.cli("probe", self.cam, "-o", "剪辑.json", status=1)
        self.assertEqual(read(self.root / "剪辑.json"), before)

    def test_playlist_is_not_followed(self):
        p = self.root / "list.ffconcat"
        p.write_text("ffconcat version 1.0\nfile '口播 01.mov'\n")
        try:
            self.cli("probe", p, "-o", "unsafe.json", status=2)
        finally:
            p.unlink()

    def test_srt_and_pauses(self):
        self.cli("voice", self.cap / "voice.wav", "--srt", "校对.srt", "-o", "with.json")
        data = read(self.root / "with.json")
        self.assertEqual(len(data["possible_retake"]), 1)
        self.assertEqual(len(data["pause_candidates"]), 1)
        proposal = data["pause_candidates"][0]
        self.assertEqual(proposal["transcript_overlap"], [])
        self.assertAlmostEqual(proposal["proposed_remove_sec"][0], 1.12, delta=0.011)
        self.cli(
            "rough",
            "with.json",
            "--picture",
            self.cam,
            "--mirror",
            "--size",
            "320x180",
            "--subs",
            "-o",
            "full.json",
        )
        full = self.info("check", "full.json", "--typeset")
        self.assertEqual(full["frames"], 120)
        self.cli(
            "rough",
            "with.json",
            "--picture",
            self.cam,
            "--mirror",
            "--size",
            "320x180",
            "--subs",
            "--accept",
            proposal["id"],
            "-o",
            "trim.json",
        )
        edit = read(self.root / "trim.json")
        self.assertTrue(edit["media"]["video"]["mirror"])
        result = self.info("check", "trim.json")
        self.assertEqual(result["frames"], 120 - 65 + 34)
        self.assertEqual(len(result["captions"]), 2)
        self.assertEqual(result["captions"][1][0], full["captions"][1][0] - 31)
        self.cli("rough", "with.json", "-o", "trim.json", status=1)

    def test_delayed_mic(self):
        self.cli("voice", self.cap / "voice.wav", "--srt", "校对.srt", "-o", "sound.json")
        self.cli(
            "rough",
            "sound.json",
            "--picture",
            self.cam,
            "--mic-lag",
            ".1",
            "--subs",
            "--remove",
            "1.2",
            "2.2",
            "--size",
            "320x180",
            "-o",
            "lag.json",
        )
        e = read(self.root / "lag.json")
        self.assertAlmostEqual(e["scenes"][0]["layers"][0]["in"], 0.1)
        self.assertAlmostEqual(e["scenes"][0]["sound"][0]["in"], 0)
        self.assertAlmostEqual(e["scenes"][1]["sound"][0]["in"], 2.1)
        self.assertAlmostEqual(e["scenes"][1]["layers"][0]["in"], 2.2)
        self.assertEqual(self.info("check", "lag.json")["frames"], 90)

    def test_crossing_and_negative_ranges(self):
        self.cli("voice", self.cap / "voice.wav", "--srt", "校对.srt", "-o", "x.json")
        self.cli("rough", "x.json", "--remove", ".5", ".7", "--subs", "-o", "cross.json")
        self.assertIn("穿过字幕", self.cli("check", "cross.json", status=1).stderr)
        self.cli(
            "rough", "x.json", "--remove", ".2", "2", "--remove", "1.5", "2.4", "-o", "other.json", status=1
        )
        self.cli("rough", "x.json", "--remove", "0", "4", "-o", "other.json", status=1)
        self.cli("rough", "x.json", "--kind", "screen", "--mirror", "-o", "other.json", status=1)
        self.assertFalse((self.root / "other.json").exists())

    def test_silent_mode_no_model(self):
        self.cli("voice", self.cam, "--start", "1", "--length", "1.5", "--pauses-only", "-o", "pauses.json")
        src = read(self.root / "pauses.json")
        self.assertEqual(src["range_sec"], [1, 2.5])
        self.assertEqual(src["method"], "waveform")
        self.assertFalse(src["lines"])
        self.assertFalse(src["pause_candidates"])

    def test_dual_audio(self):
        out = self.root / "双轨.mkv"
        try:
            ff(
                "-i",
                self.cam,
                "-i",
                self.cap / "voice.wav",
                "-map",
                "0:v",
                "-map",
                "0:a",
                "-map",
                "1:a",
                "-c",
                "copy",
                out,
            )
            self.cli("voice", out, "--track", "1", "--pauses-only", "-o", "dual.json")
            mic = read(self.root / "dual.json")
            self.assertEqual(mic["track"], 1)
            self.assertEqual(len(mic["pause_candidates"]), 1)
        finally:
            out.unlink(missing_ok=True)

    def test_no_write_back_to_symlink(self):
        link = self.root / "软链.mp4"
        try:
            link.symlink_to(self.cam)
        except OSError as error:
            if getattr(error, "winerror", 0) != 1314:
                raise
            self.skipTest("Windows 缺少建立符号链接的权限")
        self.assertIn("软链接", self.cli("render", "剪辑.json", "-o", link, "--replace", status=1).stderr)
        link.unlink()

    def test_refuse_remote_media(self):
        p = plan()
        p["media"]["cam"]["path"] = "https://example.invalid/clip.mov"
        save(self.root / "network.json", p)
        self.cli("check", "network.json", status=1)

    def test_intersection_trim_and_crossing_evidence(self):
        self.cli("voice", self.cap / "voice.wav", "--srt", "校对.srt", "-o", "hint.json")
        opts = ["rough", "hint.json", "--picture", self.cam, "--mic-lag", ".1", "--subs"]
        output = self.root / "工程" / "分镜.json"
        txt = self.cli(*opts, "--remove", "0", ".7", "--remove", "3.8", "10", "-o", output)
        self.assertIn("0.10000, 4.10000", txt.stdout)
        self.assertIn("再来试一次", txt.stdout)
        data = read(output)
        self.assertEqual(data["media"]["mic"]["path"], "../演示 1.cap/voice.wav")
        self.assertEqual(data["media"]["video"]["path"], "../口播 01.mov")
        (scene,) = data["scenes"]
        self.assertEqual(scene["n"], 93)
        self.assertAlmostEqual(scene["sound"][0]["in"], 0.6, places=6)
        self.assertAlmostEqual(scene["layers"][0]["in"], 0.7, places=6)
        (item,) = scene.pop("review_crossings")
        self.assertEqual(item["text"], "再来试一次")
        self.assertEqual(item["audio_sec"], [0.12, 0.85])
        self.assertEqual(item["retained_frames"], [0, 7])
        save(output, data)
        self.assertEqual(self.info("check", output)["frames"], 93)
        self.assertIn(
            "停顿 ID 不存在", self.cli(*opts, "--accept", "fake", "-o", "reject.json", status=1).stderr
        )
        for bounds in [("0", ".05"), ("4.1", "6"), ("-1", ".4")]:
            self.cli(*opts, "--remove", *bounds, "-o", "reject.json", status=1)
