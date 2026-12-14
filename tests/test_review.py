"""Use real exports to test focus areas instead of trusting planned timestamps."""

import numpy as np
from media import Set, ff, plan, read, save
from PIL import Image


class Review(Set):
    def test_board(self):
        self.cli("board", "剪辑.json", "--only", "reveal", "--values", "--width", "312", "-o", "预演.png")
        path = self.root / "预演.png"
        with Image.open(path) as im:
            self.assertGreater(im.width, 312 * 3)
            self.assertEqual(im.mode, "RGB")
            self.assertGreater(im.height, 215)
        self.cli("board", "剪辑.json", "--only", "other", "-o", "other.png", status=1)
        self.cli("board", "剪辑.json", "-o", "预演.png", status=1)

    def test_check_occlusion_through_output(self):
        self.cli("render", "剪辑.json", "--only", "reveal", "-o", "clean.mp4")
        ok = self.info("qc", "clean.mp4", "--report", "clean.cut.json", "--plan", "剪辑.json")
        r = ok["result_regions"][0]
        self.assertEqual(r["frames"], 28)
        self.assertEqual(r["suspicious"], 0, r)
        p = plan()
        # Opaque graphic appears for six frames. Endpoints and the midpoint miss it.
        p["scenes"][1]["layers"].append(
            {"src": "frame", "box": [139, 46, 80, 68], "fit": "cover", "at": 17, "n": 6}
        )
        save(self.root / "cover.json", p)
        self.cli("render", "cover.json", "-o", "covered.mp4")
        flagged = self.info("qc", "covered.mp4", "--report", "covered.cut.json", "--plan", "cover.json")
        r = flagged["result_regions"][0]
        self.assertEqual(r["first_suspicious"], 33 + 17)
        self.assertEqual(r["suspicious"], 6)
        self.assertTrue(any("遮挡" in w for w in flagged["review"]))
        self.assertIn(
            "版本",
            self.cli(
                "qc", "covered.mp4", "--report", "covered.cut.json", "--plan", "剪辑.json", status=1
            ).stderr,
        )

    def test_ui_result_later_than_reported_then_retime(self):
        # A button flashes active once before the real response. No packets in between.
        src = self.root / "screen.mp4"
        ff(
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=320x180:d=3:r=30",
            "-vf",
            "drawbox=x=130:y=70:w=60:h=40:c=yellow:t=fill:enable='eq(n,15)+gte(n,36)',"
            "select='lte(n,17)+gte(n,36)'",
            "-fps_mode",
            "vfr",
            "-c:v",
            "libx264",
            src,
        )
        event = dict(
            name="查看结果",
            layer=0,
            click=8,
            visible=11,
            hold=13,
            verdict=13,
            end=38,
            roi=[0.39, 0.37, 0.21, 0.26],
        )
        layer = {"src": "screen", "at": 3, "in": 0.2, "n": 35, "speed": 1.5}
        t = {
            "size": [320, 180],
            "fps": 30,
            "media": {"screen": {"path": src.name, "kind": "screen", "mask": []}},
            "scenes": [
                {"n": 7, "id": "before", "intent": "看下一步", "bg": "222222"},
                {"n": 38, "id": "verify", "intent": "检查结果", "layers": [layer], "checks": [event]},
            ],
        }

        def render(name):
            save(self.root / (name + ".json"), t)
            self.cli("render", name + ".json", "-o", name + ".mp4")
            return self.info(
                "qc",
                name + ".mp4",
                "--allow-silent",
                "--report",
                name + ".cut.json",
                "--plan",
                name + ".json",
            )

        q = render("early")
        data = q["result_regions"][0]
        # With no occluder a simple match to the source would have passed.
        self.assertEqual(data["suspicious"], 0)
        state = data["source_response"]
        self.assertEqual(state["candidate_source_sec"], 1.2)
        self.assertEqual(state["candidate_frame"], 7 + 3 + 20)
        self.assertEqual(state["verdict_lead_frames"], -10)
        self.assertTrue(any("评价早于" in s for s in q["review"]), q)
        layer["speed"] = 2.0
        event.update(visible=18, verdict=24)
        corrected = render("ontime")
        final = corrected["result_regions"][0]["source_response"]
        self.assertEqual(final["candidate_frame"], 7 + 18)
        self.assertEqual(final["verdict_lead_frames"], 6)
        self.assertFalse(any("末态" in s for s in corrected["review"]), corrected)

    def test_result_timing_can_abstain(self):
        from response import find_state

        img = np.zeros((22, 32, 24, 3), np.uint8)
        self.assertEqual(find_state(img, 4, 4)["status"], "no_clear_change")
        img[-3:] = 255
        self.assertEqual(find_state(img, 4, 4)["status"], "moving")
        self.assertEqual(find_state(img, 1, 4)["status"], "short")
        img[11:] = 174
        self.assertEqual(find_state(img, 4, 4)["index"], 11)

    def test_picture_only_change_no_audio(self):
        self.cli("render", "剪辑.json", "-o", "raw.mp4")
        p = plan()
        p["media"]["cam"]["mirror"] = False
        save(self.root / "camera.json", p)
        self.cli("render", "camera.json", "-o", "unflipped.mp4")
        d = self.info("compare", "raw.cut.json", "unflipped.cut.json")
        self.assertTrue(d["changed"])
        self.assertFalse(any("audio" in v for v in d["changed"].values()))
        opts = [
            "compare",
            "raw.cut.json",
            "unflipped.cut.json",
            "--lock-audio",
            "--lock-subs",
            "--lock-picture",
        ]
        result = self.info(*opts, status=2)
        self.assertEqual(result["locked_tracks"], {"audio": True, "subs": True, "picture": False})
        self.assertEqual(result["unexpected"], ["*picture"])
        self.cli(*opts, "--movies", "raw.mp4", "raw.mp4", status=1)

    def test_reordered_without_timing_lock(self):
        from compare import compare

        # Deleting a shot moves the rest. Swapping two unapproved shots is an extra change.
        def report(selection):
            return dict(
                ai_cut_report=1,
                size=[320, 180],
                fps=30,
                frames=len(selection) * 30,
                cuts=[
                    dict(
                        id=name,
                        start=i * 30,
                        end=(i + 1) * 30,
                        picture=name,
                        audio="a",
                        subs="s",
                        encoded_sha256=name,
                        checks=[],
                    )
                    for i, name in enumerate(selection)
                ],
                audio={"safety_trim_db": 0},
            )

        first = report("abcd")
        self.assertFalse(compare(first, report("acd"), ["b"])["unexpected"])
        self.assertFalse(compare(first, report("acbd"), ["b"])["unexpected"])
        self.assertEqual(compare(first, report("adc"), ["b"])["unexpected"], ["c", "d"])
        self.assertEqual(compare(first, report("adbc"), [])["reordered"], ["b", "c", "d"])
        with self.assertRaises(ValueError):
            compare(first, report("abcbb"))

    def test_frame_ranges_exclude_matches_and_anchor_to_scene(self):
        from compare import frame_changes

        a = {"old": (0, ["z"]), "label": (1, list("ABCDEF")), "still": (7, ["q"])}
        b = {"label": (0, list("ABcDeFg")), "still": (7, ["q"]), "new": (8, ["r"])}
        detail = frame_changes(a, b)
        self.assertEqual(detail["identical"], ["still"])
        self.assertEqual(
            detail["changed"]["label"],
            {
                "before": [1, 7],
                "after": [0, 7],
                "local_ranges": [[2, 3], [4, 5], [6, 7]],
                "different_frames": 3,
            },
        )
        self.assertIsNone(detail["changed"]["old"]["after"])
        self.assertIsNone(detail["changed"]["new"]["before"])

    def test_decoded_revision_after_ripple_and_undisclosed_change(self):
        self.cli("render", "剪辑.json", "-o", "all.mp4")
        self.cli("render", "剪辑.json", "--only", "reveal", "end", "-o", "tail.mp4")
        args = ["compare", "all.cut.json", "tail.cut.json", "--frame-diff", "--allow", "talk"]
        detail = self.info(*args)
        self.assertFalse(detail["unexpected"])
        self.assertEqual(detail["frame_diff"]["identical"], ["reveal", "end"])
        self.assertEqual(detail["frame_diff"]["changed"]["talk"]["local_ranges"], [[0, 33]])
        self.assertEqual(self.info(*args[:3], "--lock-times", status=2)["unexpected"], ["end", "reveal"])

        # Even stale per-shot cache keys cannot certify actual delivered pixels.
        p = plan()
        p["scenes"][-1]["layers"][1]["opacity"] = 0.11
        save(self.root / "dimmer.json", p)
        self.cli("render", "dimmer.json", "-o", "diff.mp4")
        before, after = (read(self.root / name) for name in ["all.cut.json", "diff.cut.json"])
        after["cuts"] = before["cuts"]
        save(self.root / "stale.cut.json", after)
        audit = self.info("compare", "all.cut.json", "stale.cut.json", "--allow", "--frame-diff", status=2)
        self.assertFalse(audit["changed"])
        self.assertEqual(audit["unexpected"], ["end"])
        self.assertEqual(audit["frame_diff"]["changed"]["end"]["local_ranges"], [[0, 24]])
        after["cuts"][-1]["end"] -= 1
        save(self.root / "gap.cut.json", after)
        self.assertIn(
            "解码帧数", self.cli("compare", "all.cut.json", "gap.cut.json", "--frame-diff", status=1).stderr
        )

    def test_validate_actual_streams_in_allowed_shot(self):
        self.cli("render", "剪辑.json", "-o", "audio-before.mp4")
        p = plan()
        p["scenes"][1]["sound"][0]["db"] = -8
        save(self.root / "audio-only.json", p)
        self.cli("render", "audio-only.json", "-o", "audio-after.mp4")
        opts = [
            "compare",
            "audio-before.cut.json",
            "audio-after.cut.json",
            "--allow",
            "reveal",
            "--lock-times",
            "--lock-picture",
            "--lock-subs",
        ]
        self.assertFalse(self.info(*opts)["unexpected"])
        self.assertEqual(self.info(*opts, "--lock-audio", status=2)["unexpected"], ["*audio"])
        (self.root / "audio-after.srt").write_text("unrelated")
        self.assertIn("字幕附件", self.cli(*opts, status=1).stderr)

    def test_selection_motion(self):
        self.cli("render", "剪辑.json", "-o", "start.mp4")
        data = read(self.root / "start.cut.json")
        edited = read(self.root / "start.cut.json")
        edited["cuts"][0]["end"] += 1
        for row in edited["cuts"][1:]:
            row["start"] += 1
            row["end"] += 1
        edited["frames"] = data["frames"] + 1
        save(self.root / "moved.cut.json", edited)
        result = self.info("compare", "start.cut.json", "moved.cut.json", "--allow", "talk")
        self.assertEqual(result["moved"], ["reveal", "end"])
        self.assertFalse(result["unexpected"])
        result = self.info(
            "compare", "start.cut.json", "moved.cut.json", "--allow", "talk", "--lock-times", status=2
        )
        self.assertEqual(result["unexpected"], ["end", "reveal"])

    def test_subtitle_fades_into_background_and_returns(self):
        # A six-frame white window crosses white text. All final SRT timings remain valid.
        from media import ff

        ff(
            "-f",
            "lavfi",
            "-i",
            "color=c=white:s=512x288:r=25:d=1",
            "-frames:v",
            "1",
            self.root / "panel.png",
        )
        p = {
            "fps": 25,
            "size": [1024, 576],
            "look": {"captionSize": 26, "captionWeight": 300, "captionColor": "FFFFFF"},
            "media": {"white": {"kind": "still", "path": "panel.png"}},
            "scenes": [
                {
                    "id": "contrast",
                    "intent": "亮色反例",
                    "n": 25,
                    "layers": [{"at": 8, "n": 6, "src": "white"}],
                    "subs": [[1, 24, "对照背景颜色"]],
                }
            ],
        }

        def take(name, *flags):
            save(self.root / (name + ".json"), p)
            self.cli("render", name + ".json", "-o", name + ".mp4", *flags)
            return self.info(
                "qc",
                name + ".mp4",
                "--report",
                name + ".cut.json",
                "--plan",
                name + ".json",
                "--allow-silent",
            )

        q = take("nocard")
        self.assertTrue(any("反差偏弱" in n for n in q["review"]))
        c = q["caption_preview"]
        self.assertEqual(c["caption_frames"], 23)
        self.assertEqual(c["suspects"][0]["first"], 8)
        self.assertEqual(c["suspects"][0]["last"], 13)
        self.assertEqual(c["suspects"][0]["suspect_frames"], 6)
        p["look"]["captionPlate"] = True
        ok = take("plate")
        self.assertFalse(ok["caption_preview"]["suspects"])
        clean = take("no-burn", "--clean")
        self.assertNotIn("caption_preview", clean)
        self.assertIn("对照背景颜色", (self.root / "no-burn.srt").read_text())

    def test_ab_matching_with_real_frames(self):
        from junction import COLUMN, GAP, MARGIN, junctions, stepped

        movie = self.cap / "vfr.mp4"
        # Keep VFR presentation order in the independent reference as well.
        arr = np.frombuffer(
            ff("-i", movie, "-fps_mode", "passthrough", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"),
            np.uint8,
        ).reshape(-1, 180, 320, 3)
        extract = stepped(movie, [35, 36, len(arr) - 1], (320, 180))
        for i, frame in extract.items():
            self.assertLess(float(np.abs(arr[i].astype(int) - frame).mean()), 1.0)
        self.cli("sheet", self.cam, "--cuts", "--frames", "24", "-o", "pair.png")
        with Image.open(self.root / "pair.png") as im:
            frames = np.asarray(im)
        # White cue appears on frame 24 just inside the B shot, never on the A shot.
        for col, bright in [(0, False), (1, False), (3, True), (4, False)]:
            values = frames[225, MARGIN + col * (COLUMN + GAP) + round(COLUMN / 3)]
            self.assertEqual(min(values) > 200, bright)
        self.cli("sheet", movie, "--cuts", "--frames", str(len(arr) - 1), "-o", "last.png")
        self.assertTrue((self.root / "last.png").is_file())
        for frames in [[], ["0"], ["42", "42"], [str(len(arr))]]:
            flags = ["--frames", *frames] if frames else []
            self.cli("sheet", movie, "--cuts", *flags, "-o", "miss.png", status=1)
        self.assertEqual(
            junctions(
                dict(
                    ai_cut_report=1,
                    frames=4,
                    cuts=[{"start": 0, "end": 1}, {"start": 1, "end": 3}, {"start": 3, "end": 4}],
                ),
                None,
                5,
            ),
            [(0, 0, 1, 2), (1, 2, 3, 3)],
        )

    def test_terminal_edges(self):
        from junction import outlines

        a = np.zeros((40, 80, 3), np.uint8)
        a[:, 40:] = 243
        b = np.zeros_like(a)
        b[:, 20:] = 243
        c = outlines(a, b)
        self.assertGreater(int(c[22, 40, 0]), int(c[22, 40, 2]) + 80)
        self.assertGreater(int(c[22, 20, 2]), int(c[22, 20, 0]) + 80)

    def test_moving_pip_crosses_caption_and_is_repaired(self):
        p = plan()
        shot = p["scenes"][1]
        pip = shot["layers"][1]
        pip.update(
            box=[9, 119, 50, 50],
            keys=[{"f": 16, "box": [9, 119, 50, 50]}, {"f": 35, "box": [261, 119, 50, 50]}],
        )
        save(self.root / "crossing.json", p)
        flags = self.info("check", "crossing.json", "--typeset")["flags"]
        self.assertTrue(any("字幕1 与人像小窗" in msg for msg in flags), flags)
        self.assertFalse(any("talk " in msg and "人像小窗" in msg for msg in flags))
        pip["keys"][1].update(via=[161, 20])
        save(self.root / "adjusted.json", p)
        flags = self.info("check", "adjusted.json", "--typeset")["flags"]
        self.assertFalse(any("与人像小窗" in msg for msg in flags), flags)

    def test_no_doubled_type_keep_srt_and_speech(self):
        from media import pixels

        p = plan()
        title = p["scenes"][0]["titles"][0]
        p["keep"] = ["第一句", "确认"]
        title.update(text="第一句", effect="hold", xy=[150, 67])
        save(self.root / "twice.json", p)
        self.cli("render", "twice.json", "-o", "twice.mp4")
        p["scenes"][0]["srtOnly"] = [2]
        save(self.root / "once.json", p)
        self.cli("render", "once.json", "-o", "once.mp4")
        old = pixels(self.root / "twice.mp4")
        new = pixels(self.root / "once.mp4")
        self.assertTrue(np.allclose(old[33:], new[33:]))
        self.assertGreater(
            float(np.abs(old[15, 147:, 120:200].astype(int) - new[15, 147:, 120:200]).max()), 100
        )
        self.assertLess(float(np.abs(old[15, :95].astype(int) - new[15, :95]).mean()), 0.6)
        self.assertEqual((self.root / "once.srt").read_bytes(), (self.root / "twice.srt").read_bytes())
        delta = self.info(
            "compare",
            "twice.cut.json",
            "once.cut.json",
            "--allow",
            "talk",
            "--lock-audio",
            "--lock-subs",
            status=2,
        )
        self.assertEqual(delta["unexpected"], ["*subs"])
        result = self.info("qc", "once.mp4", "--plan", "once.json", "--report", "once.cut.json")
        self.assertEqual(result["caption_preview"]["cues"], 1)
        self.assertEqual(result["caption_preview"]["caption_frames"], 23)
        self.assertEqual(result["caption_preview"]["srt_only"], 1)
        p["scenes"][0]["srtOnly"] = [3]
        save(self.root / "loose.json", p)
        self.assertIn("srtOnly", self.cli("check", "loose.json", status=1).stderr)

    def test_mask_precedes_resampling(self):
        # Two source frames have different secrets up to the exact edge of the mask.
        # No trace should survive in the decoded display proxy used in moving inserts.
        from visual import RGBA, Decoder

        sample = np.full((720, 1280, 3), 210, dtype=np.uint8)
        views = []
        for index, value in enumerate((1, 254)):
            sample[0:144, 128:896] = value
            im = self.root / f"secret{index}.png"
            Image.fromarray(sample).save(im)
            src = Decoder(
                {"src": "ui", "box": [0, 0, 260, 142]},
                dict(kind="still", path=im, mask=[[0.1, 0, 0.6, 0.2]]),
                1,
                30,
                320,
                180,
            )
            try:
                views.append(src.take().toarray(colorType=RGBA))
            finally:
                src.close(complete=True)
        self.assertTrue(np.array_equal(*views))
        self.assertLess(views[0].shape[1], 400)
        self.assertEqual(views[0][18, 125, 0], 24)
        self.assertGreater(views[0][18, 320, 0], 195)
