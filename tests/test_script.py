"""Align only to independent observations. A near textual match does not authorize a cut."""

import random
import unittest

import numpy as np
from media import Set, read

# isort: split
from align import distance, match, timed


def transcript(lines):
    return {
        "lines": [{"start": i * 2, "end": i * 2 + 1, "text": s, "id": f"v{i}"} for i, s in enumerate(lines)]
    }


class Script(unittest.TestCase):
    def test_match_multiple_readings(self):
        d = transcript(
            [
                "这次比较值得关注的就是",
                "这次比较值得关注的就是持续工作模式",
                "接着我们去做实操",
                "接着我们去做实操",
            ]
        )
        res = match(
            d,
            [
                {"text": "这次比较值得关注的就是持续工作模式"},
                {"text": "接着我们去做实操"},
                {"text": "这一行完全没有出现过"},
            ],
        )
        first, second, absent = res["rows"]
        self.assertEqual(first["candidates"][0]["range_sec"], [2, 3])
        self.assertEqual(len(second["candidates"]), 2)
        self.assertIn("存在多个相近读法", second["review"])
        self.assertEqual(absent["review"], ["未定位"])
        self.assertIn("v0", res["unmatched_lines"])

    def test_protect_facts_and_negation(self):
        d = transcript(["最长可以持续24小时", "不用视频模型", "共有9项测试，有7项超过了Fable 5.2"])
        r = match(
            d,
            [
                {"text": "最长可以持续48小时"},
                {"text": "用视频模型"},
                {"text": "共有９项测试，有9项超过了Fable 5.5"},
            ],
        )["rows"]
        self.assertTrue(any("数字" in s for s in r[0]["review"]))
        self.assertIn("核听前置限定 不", r[1]["review"])
        self.assertTrue(any("数字" in s for s in r[2]["review"]))
        self.assertTrue(any(e["script"] == "5.5" for e in r[2]["candidates"][0]["differences"]))

    def test_word_pieces_keep_time_and_edits_fall_back_to_lines(self):
        d = transcript(["测 Persistent Mode。"])
        d["lines"][0]["words"] = [
            [0, 0.2, "测", 0.8],
            [0.2, 0.3, "P", 0.4],
            [0.3, 0.55, "ers", 0.9],
            [0.55, 0.7, "istent", 0.95],
            [0.7, 1, " Mode。", 0.8],
        ]
        words, marks = timed(d["lines"])
        self.assertEqual(words, ["测", "persistent", "mode"])
        self.assertEqual(marks[1], (0.2, 0.7, "v0", "word", 0.4))
        d["lines"][0]["text"] = "测另一种模式"
        self.assertTrue(all(m[3] == "line" for m in timed(d["lines"])[1]))

    def test_wrong_time_does_not_match_repetition_elsewhere(self):
        d = transcript(["人声与开关", "接下来是正片", "最后看成片"])
        r = match(d, [{"text": "人声与开关", "expected_sec": [4.1, 4.9]}], True)
        self.assertEqual(r["rows"][0]["review"], ["未定位"])

    def test_distance_matches_classical_algorithm(self):
        rng = random.Random(117)
        for free in [True, False]:
            for _ in range(24):
                q = [rng.randrange(6) for j in range(11)]
                v = [rng.randrange(6) for j in range(39)]
                prev = [0] * (len(v) + 1) if free else list(range(len(v) + 1))
                for i, s in enumerate(q, 1):
                    curr = [i]
                    for j, w in enumerate(v, 1):
                        curr.append(min(prev[j] + 1, prev[j - 1] + (s != w), curr[-1] + 1))
                    prev = curr
                self.assertEqual(distance(np.array(q), np.array(v), free).tolist(), prev)


class ScriptCLI(Set):
    def test_headings_and_independence(self):
        self.cli("voice", self.cap / "voice.wav", "--srt", "校对.srt", "-o", "spoken.json")
        (self.root / "稿子.md").write_text("### 本期标题\n\n再来试一次。\n")
        self.cli("align", "spoken.json", "稿子.md", "-o", "map.json")
        d = read(self.root / "map.json")
        self.assertEqual(len(d["rows"]), 1)
        self.assertEqual(d["rows"][0]["line"], 3)
        self.assertEqual(len(d["rows"][0]["candidates"]), 2)
        error = self.cli("align", "spoken.json", "校对.srt", "--timed", "-o", "bad.json", status=1)
        self.assertIn("独立转写", error.stderr)
        self.assertFalse((self.root / "bad.json").exists())
