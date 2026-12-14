import copy

import numpy as np
import soundfile as sf
from media import Set, ff, pixels, plan, read, save
from PIL import Image

# isort: split
# The fixture makes the local skill modules importable.
from common import digest
from geometry import interp, placement
from pointer import sample
from sound import cue
from timeline import CUES


class Plan(Set):
    def fail_plan(self, p, fragment, *extra):
        save(self.root / "broken.json", p)
        msg = self.cli("check", "broken.json", *extra, status=1).stderr
        self.assertIn(fragment, msg)
        self.assertNotIn("Traceback", msg)

    def test_protected_words(self):
        p = plan()
        p["keep"].append("额度")
        self.fail_plan(p, "遗漏指定文字")
        p = plan()
        p["scenes"][0]["subs"][0][2] = "草稿"
        self.fail_plan(p, "仍存在已删除文字")

    def test_visual_authority(self):
        p = plan()
        p["media"]["ui"]["mirror"] = True
        self.fail_plan(p, "镜像")
        p = plan()
        del p["media"]["ui"]["mask"]
        self.fail_plan(p, "核查隐私")
        p = plan()
        p["media"]["cam"].update(kind="external", mirror=False)
        self.fail_plan(p, "使用依据")
        p["media"]["cam"].update(rights="reference", source="样例")
        self.fail_plan(p, "参考")

    def test_event_causality_and_target(self):
        changes = [
            ({"visible": 17}, "不合序"),
            ({"sourceTime": 0.82}, "未对齐"),
            ({"roi": [0.2, 0.15, 0.3, 0.09]}, "遮挡区"),
            ({"hold": 44}, "不合序"),
        ]
        for change, frag in changes:
            with self.subTest(change):
                p = plan()
                p["scenes"][1]["checks"][0].update(change)
                self.fail_plan(p, frag)
        p = plan()
        p["scenes"][1]["layers"][0]["keys"].append({"f": 28, "box": [355, 0, 320, 180]})
        self.fail_plan(p, "离开画面")
        p = plan()
        p["scenes"][1]["layers"][0].update(fit="cover", focus=[0.95, 0.5], box=[20, 20, 57, 134], keys=[])
        self.fail_plan(p, "超出裁切")

    def test_soft_checks(self):
        p = plan()
        p["scenes"][1]["checks"][0]["roi"] = [0.05, 0.75, 0.10, 0.10]
        p["scenes"][0]["subs"][0][1] = 5
        save(self.root / "warn.json", p)
        messages = self.info("check", "warn.json")["flags"]
        self.assertTrue(any("读速" in k for k in messages))
        self.assertTrue(any("相交" in k for k in messages))

    def test_bounds(self):
        for change, frag in [
            ({"in": 4.1}, "源仅"),
            ({"n": 79}, "无效区间"),
            ({"yaw": 87}, "透视"),
            ({"speed": 0}, "速度"),
            ({"speeed": 1.4}, "不认识字段"),
            ({"crop": [0, 0, 9, 1]}, "越界"),
            ({"keys": [{"f": 4}, {"f": 4}]}, "关键帧"),
        ]:
            with self.subTest(change):
                p = plan()
                p["scenes"][0]["layers"][0].update(change)
                self.fail_plan(p, frag)
        p = plan()
        p["scenes"][0]["subs"] = [[1, 3, "第一句"], [2, 4, "重叠"]]
        self.fail_plan(p, "重叠")

    def test_font_fails_before_render(self):
        p = plan()
        p["scenes"][0]["subs"][0][2] = "这一句实在是太长了一行肯定排不下但是还想继续加把它撑出画面。"
        self.fail_plan(p, "字幕超过", "--typeset")
        p = plan()
        p["scenes"][0]["titles"][0]["font"] = "No such font ABCDE23209"
        self.fail_plan(p, "找不到字体", "--typeset")

    def test_type_collisions_over_time_and_animated_enter(self):
        p = plan()
        p["keep"] = ["确认"]
        ss = p["scenes"][0]
        ss["titles"] = [
            dict(text="24", xy=[125, 96], anchor="left", size=24, effect="hold", at=1, n=18),
            dict(text="小时", xy=[136, 96], size=20, effect="hold", at=16, n=10),
            dict(text="不覆盖", xy=[125, 96], size=24, effect="hold", at=26, n=7),
            dict(text="字幕区", xy=[140, 166], size=14, effect="hold", at=8, n=4),
            dict(text="出界", xy=[305, 65], size=16, effect="rise", at=16, n=17),
        ]
        save(self.root / "typecheck.json", p)
        flags = self.info("check", "typecheck.json", "--typeset")["flags"]
        self.assertTrue(any("第 16 帧 标题1 与标题2" in m for m in flags))
        self.assertFalse(any("标题3" in m for m in flags))
        self.assertTrue(any("标题4 与字幕1" in m for m in flags))
        self.assertTrue(any("标题5 墨迹越界" in m for m in flags))

    def test_cursor_samples_and_gaps(self):
        path = str(self.cap / "cursor.json")
        self.assertIsNone(sample(path, -0.1))
        self.assertAlmostEqual(sample(path, 0.05)[0], 0.66)
        self.assertAlmostEqual(sample(path, 0.6)[0], 0.67)
        self.assertAlmostEqual(sample(path, 0.2)[-1], 0.05)
        self.assertIsNone(sample(path, 1.5))

    def test_contain_and_easing(self):
        row = {"keys": [{"f": 10, "roll": 10, "ease": "linear"}, {"f": 20, "opacity": 0.4}]}
        s = interp(row, 5, 320, 180)
        self.assertEqual(s["roll"], 5)
        l, wh, scale, m = placement(row, s, 320, 200)
        self.assertEqual(wh, (288, 180))
        self.assertEqual(scale, 0.9)
        self.assertEqual(l, (0, 0, 320, 200))

    def test_arc_geometry_and_result_area(self):
        row = {
            "box": [0, 80, 40, 40],
            "keys": [{"f": 5, "yaw": 9}, {"f": 10, "box": [140, 10, 100, 80], "via": [60, 10]}],
        }
        # Original center (20,100) and destination (190,50), control (60,10).
        self.assertEqual(interp(row, 0, 320, 180)["box"], row["box"])
        self.assertEqual(interp(row, 10, 320, 180)["box"], row["keys"][1]["box"])
        middle = interp(row, 5, 320, 180)
        self.assertEqual(middle["box"], [47.5, 12.5, 70, 60])
        self.assertEqual(middle["yaw"], 9)
        for key in (
            {"f": 3, "via": [1, 2]},
            {"f": 4, "via": [1], "box": [0, 0, 10, 10]},
            {"f": 0, "via": [1, 1], "box": [0, 0, 10, 10]},
        ):
            p = plan()
            p["scenes"][0]["layers"][0]["keys"] = [key]
            self.fail_plan(p, "via")
        # The two endpoints are legal but the move temporarily loses the indicated button.
        p = plan()
        p["scenes"][1]["layers"][0]["keys"].append({"f": 37, "box": [0, 0, 320, 180], "via": [160, -350]})
        self.fail_plan(p, "离开画面")

    def test_camera_frame_leaving_only_in_between(self):
        p = plan()
        clip = p["scenes"][0]["layers"][0]
        clip.update(
            box=[0, 0, 320, 180], fit="cover", keys=[{"f": 22, "box": [10, 128, 42, 42], "via": [98, 173]}]
        )
        save(self.root / "overshoot.json", p)
        self.assertTrue(any("投影越界" in x for x in self.info("check", "overshoot.json")["flags"]))
        clip["inside"] = True
        self.fail_plan(p, "投影越界")
        clip["keys"][0]["via"] = [101, 103]
        save(self.root / "arc.json", p)
        self.assertFalse(any("投影越界" in x for x in self.info("check", "arc.json")["flags"]))

    def test_foley(self):
        for k in CUES:
            a = cue(k, 22000)
            self.assertEqual(len(a), 22000)
            self.assertTrue(np.array_equal(a, cue(k, 22000)))
            self.assertAlmostEqual(np.max(abs(a)), 1, places=4)


class Render(Set):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.movie = cls.root / "出 片.mp4"
        cls.log = cls.movie.with_suffix(".cut.json")
        cls.preview = cls.movie.with_suffix(".srt")
        cls().cli("render", "剪辑.json", "--jobs", "3", "--stems", "-o", cls.movie)
        cls.report = read(cls.log)

    def test_provenance_and_renamed_duplicate(self):
        import shutil

        p = plan()
        dupe = self.root / "same.mov"
        shutil.copyfile(self.cam, dupe)
        record = {"kind": "external", "source": "本次测试的本地制片记录", "rights": "原创练习"}
        p["media"].update(one=dict(record, path=self.cam.name), two=dict(record, path=dupe.name))
        p["scenes"][0]["layers"][0] = {"src": "one"}
        p["scenes"][2]["layers"] = [{"src": "two", "speed": 1.5, "in": 0.1}]
        save(self.root / "credits.json", p)
        self.cli("render", "credits.json", "--only", "talk", "end", "-o", "clip.mp4")
        report = read(self.root / "clip.cut.json")
        self.assertEqual(set(report["credits"]), {"one", "two"})
        self.assertIn("内容摘要相同", " ".join(report["flags"]))
        self.assertEqual(report["cuts"][1]["uses"][0]["frames"], [33, 57])
        self.assertEqual(report["cuts"][1]["uses"][0]["source_seconds"], [0.1, 1.3])
        self.assertEqual(report["cuts"][1]["uses"][1]["role"], "voice")
        self.assertNotIn(str(self.root), str(report))
        p["media"]["one"]["rights"] = "  UNKNOWN "
        save(self.root / "not-ok.json", p)
        self.assertIn("参考", self.cli("check", "not-ok.json", status=1).stderr)

    def test_mirror_and_masks(self):
        frames = pixels(self.movie)
        self.assertEqual(len(frames), 102)
        self.assertTrue(frames[0, 50, 14, 2] > 205 and frames[0, 50, 282, 0] > 205)
        self.assertLess(np.max(abs(frames[50, 5:30, 50:210].astype(float) - 24)), 14)
        self.assertGreater(frames[50, 54:110, 110:240].std(), 25)
        self.assertGreater(frames[90, 14, 3, 0], 218)
        self.assertLess(frames[90, 14, 3, 2], 30)
        # First appearance is an actual encoded flash at 1.001s, not frame-count rounding.
        flash = np.flatnonzero(np.min(frames[:33, 15, 210], axis=1) > 210)
        self.assertTrue(len(flash) and abs(int(flash[0]) - 30) <= 1)

    def test_sound_and_sub_alignment(self):
        master, voice, effect = [
            self.movie.with_suffix("." + k + ".wav") for k in ["master", "voice", "fx"]
        ]
        self.assertEqual(sf.info(master).subtype, "PCM_24")
        self.assertEqual(sf.info(voice).subtype, "FLOAT")
        track, rate = sf.read(master)
        dialogue, _ = sf.read(voice)
        fx, _ = sf.read(effect)
        self.assertEqual(rate, 48000)
        self.assertEqual(track.shape, (102 * 1600, 2))
        self.assertLess(np.max(abs(track - dialogue - fx)), 2e-7)
        self.assertEqual(np.abs(fx[: 36 * 1600]).max(), 0)
        self.assertGreater(np.abs(fx[36 * 1600 : 37 * 1600]).max(), 0.03)
        self.assertIn("00:00:01,633 --> 00:00:02,400\n确认结果", self.preview.read_text())

    def test_sheet_and_qc(self):
        data = self.info("qc", self.movie, "--report", self.log, "-o", "out.json")
        self.assertTrue(data["signal_pass"] and data["requires_editor_review"])
        self.assertEqual(data["timing"]["irregular_steps"], 0)
        self.assertEqual(data["sha256"], digest(self.movie))
        self.assertEqual(data["timing"]["frames"], 102)
        self.assertAlmostEqual(data["av_offset_ms"], 0, delta=1)
        self.assertTrue(data["signal"]["true_peak_dbtp"] < 0)
        self.cli(
            "sheet", self.movie, "--report", self.log, "--cols", "3", "--width", "160", "-o", "film.jpg"
        )
        with Image.open(self.root / "film.jpg") as im:
            self.assertEqual(im.size, (512, 500))
        self.cli("sheet", self.movie, "--at", ".04", "3.34", "--width", "160", "-o", "two.png")
        self.cli("sheet", self.movie, "--at", "4", "-o", "out.jpg", status=1)

    def test_qc_bad_pairs(self):
        fake = self.root / "changed.srt"
        fake.write_text(self.preview.read_text().replace("确认", "没有"))
        bad = self.info("qc", self.movie, "--report", self.log, "--srt", fake, status=2)
        self.assertIn("字幕附件与剪辑单不一致", bad["errors"])
        info = copy.deepcopy(self.report)
        info["sha256"] = "0" * 64
        save(self.root / "stale.cut.json", info)
        mismatched = self.info("qc", self.movie, "--report", "stale.cut.json", status=2)
        self.assertIn("文件已变化或审错版本", mismatched["errors"])

    def test_cache_and_local_revision(self):
        addr = self.root / ".ai-cut-cache" / (self.report["cuts"][1]["picture"] + ".mp4")
        addr.write_bytes(b"corrupted")
        self.cli("render", "剪辑.json", "--jobs", "1", "-o", "retry.mp4")
        again = read(self.root / "retry.cut.json")
        self.assertEqual([v["cacheHit"] for v in again["cuts"]], [True, False, True])
        self.assertEqual(self.report["sha256"], again["sha256"])
        self.info("compare", self.log, "retry.cut.json", "--allow", "--lock-times")
        p = plan()
        p["scenes"][1]["subs"][0][-1] = "确认输出"
        save(self.root / "fix.json", p)
        self.cli("render", "fix.json", "-o", "rev.mp4")
        rev = self.info("compare", self.log, "rev.cut.json", "--allow", "reveal", "--lock-times")
        self.assertEqual(set(rev["changed"]), {"reveal"})
        self.assertNotIn("audio", rev["changed"]["reveal"])
        fail = self.info("compare", self.log, "rev.cut.json", "--allow", "talk", status=2)
        self.assertEqual(fail["unexpected"], ["reveal"])

    def test_selected_and_clean(self):
        self.cli("render", "剪辑.json", "--only", "end", "talk", "--clean", "-o", "two.mp4")
        out = read(self.root / "two.cut.json")
        self.assertEqual(out["frames"], 57)
        self.assertEqual([v["id"] for v in out["cuts"]], ["talk", "end"])
        self.assertFalse(out["burned"])
        self.assertEqual(len(out["captions"]), 1)
        self.info("qc", "two.mp4", "--report", "two.cut.json")

    def test_rotation_and_portrait(self):
        p = plan()
        p["size"] = [180, 320]
        p["keep"] = []
        p["media"]["vertical"] = {"kind": "footage", "path": "竖拍.mp4"}
        p["scenes"] = [
            {
                "id": "rotate",
                "n": 31,
                "layers": [{"src": "vertical", "in": 1.55}],
                "sound": [{"src": "cam", "role": "voice", "in": 1.55}],
                "intent": "原始方向",
            }
        ]
        save(self.root / "vertical.json", p)
        self.cli("render", "vertical.json", "-o", "竖版.mp4")
        im = np.frombuffer(
            ff("-i", self.root / "竖版.mp4", "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"),
            dtype=np.uint8,
        ).reshape(320, 180, 3)
        self.assertTrue(im[5, 20, 2] > 200 and im[305, 20, 0] > 200)
        self.info("qc", "竖版.mp4", "--report", "竖版.cut.json")

    def test_collision_and_replacement(self):
        self.cli("render", "剪辑.json", "-o", self.movie, status=1)
        self.cli("render", "剪辑.json", "--replace", "-o", self.movie, status=1)
        self.assertEqual(digest(self.movie), self.report["sha256"])
        self.cli("render", "剪辑.json", "-o", "reuse.mp4")
        self.cli("render", "剪辑.json", "-o", "reuse.mp4", "--replace", "--only", "end")
        self.assertEqual(read(self.root / "reuse.cut.json")["frames"], 24)

    def test_black_silence_no_audio(self):
        plain = self.root / "black.mp4"
        ff("-f", "lavfi", "-i", "color=black:s=320x180:r=24:d=3", "-c:v", "libx264", plain)
        data = self.info("qc", plain, status=2)
        self.assertTrue(data["signal"]["black_at"])
        self.assertTrue(data["signal"]["freeze_at"])
        self.assertIn("缺音轨", data["errors"])
        self.info("qc", plain, "--allow-silent")
        mute = self.root / "mute.mp4"
        ff(
            "-i",
            plain,
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=48000:cl=stereo",
            "-t",
            "3",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            mute,
        )
        data = self.info("qc", mute, status=2)
        self.assertTrue(data["signal"]["silence_at"])
        self.assertFalse(data["signal_pass"])
