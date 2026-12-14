"""Make an editable frame plan from verified takes and independent mic/video sources."""

import argparse
import math
import os
from pathlib import Path

from common import dur, primary, probe, protect, read, run_main, save


def remap(q, edits, rate, origin):
    # Consecutive samples stay at 1.0x. Boundary captions are never silently shortened.
    lines = []
    for r in q:
        a = round((r["start"] - origin) * rate)
        b = round((r["end"] - origin) * rate)
        if b > a and r["text"].strip():
            lines.append((a, b, r))
    for edit in edits:
        a, b = edit["frames"]
        edit["subs"] = []
        edit["crossings"] = []
        for i, j, row in lines:
            if j <= a or i >= b:
                continue
            if i < a or j > b:
                edit["crossings"].append(
                    {
                        "line": row["id"],
                        "text": row["text"],
                        "audio_sec": [row["start"], row["end"]],
                        "retained_frames": [max(a, i) - a, min(j, b) - a],
                    }
                )
                continue
            edit["subs"].append([i - a, j - a, row["text"]])


def build(voice, camera, mic_lag, kind, remove, rate, size, mirror, subs, db):
    # Positive mic_lag: mic recording begins after video. Translate audio -> camera time.
    a, b = voice["range_sec"]
    lo = max(0, round((a + mic_lag) * rate))
    hi = math.floor((b + mic_lag) * rate + 1e-5)
    if hi <= lo:
        raise ValueError("声音选区与画面无交集，请调整起点或同步偏移")
    edits = []
    at = lo
    if any(not all(math.isfinite(x) for x in row) or row[0] < 0 or row[0] >= row[1] for row in remove):
        raise ValueError("删除区间需从非负时间开始，起点早于终点")
    for left, right in sorted(remove) + [(hi / rate, hi / rate)]:
        # Removing from zero is natural even when the mic starts later.
        # Clip a partially overlapping deletion to the A/V intersection, never extend coverage.
        i = max(lo, round(left * rate))
        j = min(hi, round(right * rate))
        if i < at or j < i or (i == j and left != right):
            raise ValueError(
                f"删除区间重叠、短于一帧或不在共同范围 [{lo / rate:.5f}, {hi / rate:.5f}) 秒内"
            )
        if i > at:
            edits.append({"frames": [at, i]})
        at = j
    if not edits:
        raise ValueError("不能删除整条")
    if subs:
        remap(voice["lines"], edits, rate, -mic_lag)
    media = {"mic": {"path": voice["path"], "kind": "audio"}}
    if camera:
        media["video"] = {"path": str(Path(camera).resolve()), "kind": kind, "mirror": mirror}
    out = {"size": size, "fps": rate, "media": media, "scenes": []}
    for i, part in enumerate(edits):
        a, b = part["frames"]
        scene = {
            "id": f"take_{a:07d}",
            "n": b - a,
            "intent": "粗剪核听",
            "layers": [],
            "sound": [
                {
                    "src": "mic",
                    "in": max(0.0, a / rate - mic_lag),
                    "stream": voice["track"],
                    "role": "voice",
                    "db": db,
                }
            ],
        }
        if camera:
            scene["layers"] = [{"src": "video", "in": a / rate}]
        else:
            scene["intent"] = "仅核听声音，黑底"
        if subs:
            scene["subs"] = part["subs"]
            if part["crossings"]:
                scene["review_crossings"] = part["crossings"]
        out["scenes"].append(scene)
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("voice")
    p.add_argument("-o", "--out", required=True)
    p.add_argument("--picture", help="视频路径，若含口播则可与转写输入相同")
    p.add_argument("--kind", choices=["camera", "screen", "footage"], default="camera")
    p.add_argument("--mirror", action="store_true")
    p.add_argument("--mic-lag", type=float, default=0.0)
    p.add_argument("--gain", type=float, default=0.0)
    p.add_argument("--fps", type=int, default=30)
    p.add_argument("--size", default="1920x1080")
    p.add_argument(
        "--remove",
        nargs=2,
        type=float,
        action="append",
        default=[],
        metavar=("IN", "OUT"),
        help="按画面源时钟删除的秒区间，可重复",
    )
    p.add_argument("--accept", nargs="+", default=[], help="核听后接受的停顿 ID")
    p.add_argument("--subs", action="store_true", help="使用已校对的转写，跨切点逐项提示")
    a = p.parse_args()
    if a.mirror and a.kind != "camera":
        raise ValueError("只能镜像独立人像")
    if a.fps not in [24, 25, 30, 48, 50, 60]:
        raise ValueError("时间线请选择 24/25/30/48/50/60，其他时基请先做有时间码的代理")
    m = read(a.voice)
    if m.get("ai_cut_voice") != 1:
        raise ValueError("需要 voice.py 的结果")
    out = protect(a.out, [a.voice, m["path"]] + ([a.picture] if a.picture else []), [".json"])
    if out.exists():
        raise ValueError("保留现有剪辑单，请换用新文件名")
    pauses = {x["id"]: x["proposed_remove_sec"] for x in m["pause_candidates"]}
    absent = set(a.accept) - set(pauses)
    if absent:
        raise ValueError("停顿 ID 不存在 " + ", ".join(sorted(absent)))
    cuts = a.remove + [[max(0, t + a.mic_lag) for t in pauses[pid]] for pid in a.accept]
    if a.picture:
        info = probe(a.picture)
        v = primary(info, "video")
        if not v:
            raise ValueError("画面轨不存在")
        end = dur(info, v)
        if end:
            m["range_sec"][1] = min(m["range_sec"][1], end - a.mic_lag)
    plan = build(
        m,
        a.picture,
        a.mic_lag,
        a.kind,
        cuts,
        a.fps,
        list(map(int, a.size.split("x"))),
        a.mirror,
        a.subs,
        a.gain,
    )
    for media in plan["media"].values():
        path = Path(media["path"]).resolve()
        try:
            media["path"] = os.path.relpath(path, out.parent.resolve())
        except ValueError:  # Windows cannot express a relative path across drives.
            media["path"] = str(path)
    save(out, plan)
    start, end = m["range_sec"]
    first = max(0, round((start + a.mic_lag) * a.fps)) / a.fps
    last = math.floor((end + a.mic_lag) * a.fps + 1e-5) / a.fps
    print(f"画面源时钟可用范围 [{first:.5f}, {last:.5f}) 秒，删除区间只在此范围内生效")
    for scene in plan["scenes"]:
        for line in scene.get("review_crossings", []):
            print("待重断", scene["id"], line["line"], line["text"])
    print(
        len(plan["scenes"]),
        "段，需重定时的字幕段",
        sum(bool(x.get("review_crossings")) for x in plan["scenes"]),
        "·",
        out,
    )


if __name__ == "__main__":
    run_main(main)
