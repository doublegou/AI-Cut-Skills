"""Decode the delivered file, check sync, captions, luminance, holds and repeated shots."""

import argparse
import json
import re
import subprocess
from pathlib import Path

import numpy as np
from common import (
    FF,
    SDR,
    color_tags,
    digest,
    dur,
    fps,
    input_args,
    parse_srt,
    primary,
    probe,
    protect,
    read,
    run_main,
    save,
    sec,
    srt,
)
from timeline import req


def ff_metrics(path, sound, hold):
    vid = f"blackdetect=d=0.09:pix_th=0.043:pic_th=0.986,freezedetect=n=-55dB:d={hold}"
    audio = (
        ["-map", "0:a:0", "-af", "silencedetect=n=-55dB:d=1.05,ebur128=peak=true:framelog=verbose"]
        if sound
        else []
    )
    p = subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-nostats",
            "-loglevel",
            "info",
            "-xerror",
            *input_args(path),
            "-map",
            "0:V:0",
            "-vf",
            vid,
            *audio,
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
    )
    if p.returncode != 0:
        raise ValueError("解码失败 " + p.stderr[-500:])

    def num(pattern):
        m = re.findall(pattern, p.stderr, re.MULTILINE)
        return float(m[-1]) if m and "inf" not in m[-1] else None

    def events(pattern):
        return [round(float(x), 4) for x in re.findall(pattern, p.stderr)]

    return dict(
        decoded=True,
        integrated_lufs=num(r"^\s+I:\s+([-0-9.inf]+) LUFS"),
        lra_lu=num(r"^\s+LRA:\s+([0-9.]+) LU"),
        true_peak_dbtp=num(r"^\s+Peak:\s+([-0-9.inf]+) dBFS"),
        black_at=events(r"black_start:([0-9.]+)"),
        freeze_at=events(r"freeze_start:\s*([0-9.]+)"),
        silence_at=events(r"silence_start:\s*([0-9.]+)"),
    )


def timing(path, st, frame_rate):
    raw = subprocess.check_output(
        [
            "ffprobe",
            "-v",
            "error",
            "-of",
            "csv=p=0",
            "-select_streams",
            "V:0",
            "-show_entries",
            "packet=pts",
            *input_args(path),
        ],
        text=True,
    )
    pts = sorted(int(x.split(",")[0]) for x in raw.splitlines() if re.match("^-?[0-9]+", x))
    req(len(pts) > 0, "没有可解码的时间戳")
    unit = fps(st["time_base"])
    diffs = np.diff(np.array(pts, dtype="int64")) * unit
    return dict(
        frames=len(pts),
        pts_start=pts[0] * unit,
        collisions=int(np.count_nonzero(diffs <= 0)),
        irregular_steps=int(np.count_nonzero(np.abs(diffs - 1 / frame_rate) > max(unit, 0.00001) * 1.01)),
    )


def repeats(path, duration):
    # Exclude the lower third and screen borders. Check multi-frame motion as well as composition.
    freq = min(3, max(0.25, 1800 / max(0.1, duration)))
    raw = subprocess.check_output(
        [
            *FF,
            "-threads",
            "4",
            *input_args(path),
            "-an",
            "-map",
            "0:V:0",
            "-vf",
            f"fps={freq},scale=72:42:flags=area,format=gray",
            "-f",
            "rawvideo",
            "-",
        ]
    )
    if not raw:
        return [], []
    x = np.frombuffer(raw, np.uint8).reshape(-1, 42, 72)[:, 3:28, 6:67].astype(np.float32)
    close = np.mean(abs(np.diff(x, axis=0)), axis=(1, 2)) < 0.44
    changes = np.flatnonzero(np.diff(np.r_[False, close, False].astype("int8")))
    static = [
        dict(start=round(a / freq, 3), end=round(b / freq, 3))
        for a, b in changes.reshape(-1, 2)
        if b - a > 2.3 * freq
    ]
    # Wide duration support without an unbounded frame-by-frame square matrix.
    proxy = x[:, ::2, ::2].reshape(len(x), -1)
    avg = proxy.mean(axis=1)
    norm = proxy - avg[:, None]
    contrast = norm.std(axis=1)
    norm /= np.maximum(np.linalg.norm(norm, axis=1, keepdims=True), 0.0001)
    pairs = []
    last = -100
    for base in range(0, len(x), 128):
        scores = norm[base : base + 128] @ norm.T
        for j, row in enumerate(scores):
            i = base + j
            if i - last < freq * 3 or i < freq * 4 or contrast[i] < 10:
                continue
            limit = i - int(freq * 3.9)
            matches = np.flatnonzero((row[:limit] > 0.992) & (abs(avg[:limit] - avg[i]) < 6))
            if not len(matches):
                continue
            k = max(2, round(freq))
            for a in matches[:8]:
                if any(z["start"] <= i / freq <= z["end"] + 0.6 and z["start"] <= a / freq for z in static):
                    continue
                if a < k or np.dot(norm[a - k], norm[i - k]) <= 0.989 or np.mean(abs(x[i] - x[a])) >= 5:
                    continue
                # A seated speaker often has the same framing but a different motion signature.
                u = np.diff(x[i - k : i + 1], axis=0).ravel()
                v = np.diff(x[a - k : a + 1], axis=0).ravel()
                # A nod with the same direction at a very different amplitude is not reuse.
                moving = float((2 * np.dot(u, v)) / max(1, np.dot(u, u) + np.dot(v, v))) > 0.81
                still = max(np.mean(abs(u)), np.mean(abs(v)), np.mean(abs(x[i] - x[a]))) < 0.54
                if moving or still:
                    pairs.append([round(a / freq, 3), round(i / freq, 3)])
                    last = i
                    break
            if len(pairs) >= 30:
                return static, pairs
    return static, pairs


def inspect(path, log=None, subs=None, hold=1.25, allow_silent=False, target=None, sample=True):
    info = probe(path)
    st = primary(info, "video")
    sound = primary(info, "audio")
    req(st, "缺视频")
    rate = fps(st.get("avg_frame_rate")) or fps(st["r_frame_rate"])
    req(rate > 0, "未知帧率")
    duration = dur(info, st)
    req(duration and duration > 0, "未知片长")
    er = []
    notes = []
    timeline = timing(path, st, rate)
    measures = ff_metrics(path, sound, hold)
    r = {
        "ai_cut_qc": 1,
        "file": Path(path).name,
        "sha256": digest(path),
        "duration": duration,
        "size": [st["width"], st["height"]],
        "fps": rate,
        "color": color_tags(st),
        "timing": timeline,
        "signal": measures,
        "errors": er,
        "review": notes,
    }
    if log and r["color"] != SDR:
        er.append("本地输出的色彩标记与 SDR BT.709 不符")
    elif not log and "unknown" in r["color"].values():
        notes.append("源文件色彩标记不全，检查灰阶和肤色再安排转换")
    if timeline["collisions"]:
        er.append("视频存在重复或倒退时间戳")
    if timeline["irregular_steps"]:
        (er if log else notes).append("视频并非常帧率，复查时间基准")
    if sound:
        r["av_offset_ms"] = round(1000 * (sec(sound.get("start_time")) - sec(st.get("start_time"))), 3)
        r["av_length_diff_ms"] = round(1000 * (dur(info, sound) - duration), 3)
        if max(abs(r[k]) for k in ["av_offset_ms", "av_length_diff_ms"]) > max(25, 1000 / rate + 0.5):
            er.append("音画容器时间偏差超过容限")
        tp = measures["true_peak_dbtp"]
        lu = measures["integrated_lufs"]
        # ebur128 can report the absolute gate (-70 LUFS) for digital silence.
        # A very short cue with a finite peak may not fill a gating block.
        if not allow_silent and (tp is None or tp <= -80):
            er.append("没有可测的有效声压")
        elif not allow_silent and (lu is None or lu <= -69.9):
            notes.append("综合响度未超过门限，请复核音轨与片长")
        if tp is not None and tp >= 0:
            er.append("解码真峰值达到或超过 0 dBTP")
        elif tp is not None and tp > -1:
            notes.append("检查有损编码后的真峰值余量")
        if target is not None and lu is not None and abs(lu - target) > 1.2:
            notes.append(f"响度与项目目标 {target} LUFS 有较大差异")
    elif not allow_silent:
        er.append("缺音轨")
    for k, msg in [("black_at", "黑场"), ("freeze_at", "疑似定格"), ("silence_at", "长静音")]:
        if measures[k]:
            notes.append(f"{msg}起点（秒） {measures[k][:15]}")
    if log:
        m = read(log)
        if m.get("ai_cut_report") != 1:
            raise ValueError("需要 render 的 .cut.json")
        if m["sha256"] != r["sha256"]:
            er.append("文件已变化或审错版本")
        if m["frames"] != timeline["frames"] or abs(m["fps"] - rate) > 0.001 or m["size"] != r["size"]:
            er.append("帧数、帧率或尺寸与计划不符")
        if abs(duration - m["seconds"]) > 1 / rate:
            er.append("时长与剪辑单不符")
        if abs(timeline["pts_start"]) > 0.0001:
            er.append("首帧没有归零")
        if m["audio"]["safety_trim_db"] < -0.5:
            notes.append("母带整体衰减，请判断瞬态是否压低了对白")
        if "voice" in m["audio"]["stems"]:
            if m["audio"]["stems"]["voice"]["peak_dBFS"] < -65:
                er.append("口播轨静音")
            elif target is None and sound and lu is not None and lu < -26 and duration >= 2:
                notes.append(f"带口播的成片综合响度为 {lu:g} LUFS，偏轻，核听人声并确认交付目标")
            if "voice_review" in m["audio"]:
                r["voice_review"] = m["audio"]["voice_review"]
                for field, msg in [
                    ("competition", "其他声音在人声频带内持续接近或盖过对白"),
                    ("mono_loss", "人声合为单声道后明显减弱"),
                ]:
                    windows = r["voice_review"][field]
                    if windows:
                        ranges = "、".join(f"{q['start_sec']:g}–{q['end_sec']:g}s" for q in windows[:8])
                        notes.append(f"{msg}，核听 {ranges}")
        notes += m["flags"]
        if subs is None:
            subs = Path(path).with_suffix(".srt")
        if not Path(subs).is_file():
            er.append("缺对应字幕附件")
        elif Path(subs).read_text(encoding="utf-8-sig") != srt(m["captions"], m["fps"]):
            er.append("字幕附件与剪辑单不一致")
    if subs and not Path(subs).is_file() and not log:
        er.append("缺指定字幕附件")
    if subs and Path(subs).is_file() and Path(subs).stat().st_size > 0:
        last = 0
        for i, (a, b, text) in enumerate(parse_srt(subs)):
            if not (last <= a < b <= duration + 0.003 and text.strip()):
                er.append(f"字幕 {i + 1} 重叠或越界")
            last = b
    if sample:
        r["static_main"], r["similar_pairs"] = repeats(path, duration)
        if r["static_main"]:
            notes.append("画面中上部变化很少，检查是否意外冻帧或合理阅读停留")
        if r["similar_pairs"]:
            notes.append("疑似复用画面，核对两个时刻的叙事用途")
    r["signal_pass"] = not er
    r["requires_editor_review"] = True
    return r


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("movie")
    p.add_argument("-o", "--out")
    p.add_argument("--report", help="交付时指定 render 同名 .cut.json")
    p.add_argument("--srt")
    p.add_argument("--plan", help="配合 --report，逐帧对照标注 roi 的源画面和导出像素")
    p.add_argument("--allow-silent", action="store_true")
    p.add_argument("--hold", type=float, default=1.25)
    p.add_argument("--target", type=float, help="本次指定响度 LUFS")
    p.add_argument("--skip-similarity", action="store_true")
    a = p.parse_args()
    if a.hold <= 0:
        raise ValueError("最低冻结时长须为正")
    d = inspect(a.movie, a.report, a.srt, a.hold, a.allow_silent, a.target, not a.skip_similarity)
    if a.plan:
        req(a.report, "--plan 必须同时提供 --report")
        if not d["errors"]:
            from evidence import verify
            from legibility import assess

            manifest = read(a.report)
            d["result_regions"], notes = verify(a.movie, manifest, a.plan)
            d["review"].extend(notes)
            legible, notes = assess(a.movie, manifest, a.plan)
            if legible:
                d["caption_preview"] = legible
            d["review"].extend(notes)
    if a.out:
        out = protect(a.out, [x for x in (a.movie, a.srt, a.report, a.plan) if x], [".json"])
        if out.exists() and read(out).get("ai_cut_qc") != 1:
            raise ValueError("拒绝覆盖其他 JSON")
        save(out, d)
    print(json.dumps(d, ensure_ascii=False, indent=2))
    if not d["signal_pass"]:
        raise SystemExit(2)


if __name__ == "__main__":
    run_main(main)
