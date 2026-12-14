"""Inspect the rhythm of a local reference or edit. Measure changes, never assign a taste score."""

import argparse
import math
import subprocess
import tempfile
from pathlib import Path

import numpy as np
from common import (
    FF,
    digest,
    dur,
    fps,
    input_args,
    primary,
    probe,
    protect,
    read,
    run_main,
    save,
)
from timeline import rect, req
from voice import pcm


def visual(file, start, duration, hz, region):
    """Low-res temporal differences, including short holds. No frame-sized accumulation."""
    w, h = 128, 72
    x, y, rw, rh = region
    ix = slice(round(w * x), round(w * (x + rw)))
    iy = slice(round(h * y), round(h * (y + rh)))
    req(ix.stop - ix.start >= 8 and iy.stop - iy.start >= 6, "分析区域过小")
    pre = min(start, 0.125)
    n = max(1, math.ceil(duration * hz - 1e-4))
    args = [
        *FF,
        "-xerror",
        "-threads",
        "4",
        "-noaccurate_seek",
        "-ss",
        str(start - pre),
        *input_args(file),
        "-an",
        "-sn",
        "-map",
        "0:V:0",
        "-filter_threads",
        "2",
        "-vf",
        f"settb=AVTB,setpts=PTS-{pre:.9f}/TB-2,fps=fps={hz}:start_time=0:round=up:eof_action=pass,"
        f"scale={w}:{h}:flags=area:out_range=full,format=rgb24",
        "-frames:v",
        str(n),
        "-f",
        "rawvideo",
        "-",
    ]
    step = w * h * 3
    prev = None
    error1, error2, vals, palette, color = [], [], [], [], []
    with tempfile.TemporaryFile() as tmp, subprocess.Popen(args, stdout=subprocess.PIPE, stderr=tmp) as p:
        try:
            while data := p.stdout.read(step * 24):
                req(len(data) % step == 0, "抽样未完成")
                z = np.frombuffer(data, np.uint8).reshape(-1, h, w, 3)[:, iy, ix, :]
                a = z.astype(np.float32)
                if prev is None:
                    prev = np.repeat(a[:1], 2, axis=0)
                both = np.concatenate([prev, a], axis=0)
                error1.append(np.abs(both[2:] - both[1:-1]).mean((1, 2, 3)))
                error2.append(np.abs(both[2:] - both[:-2]).mean((1, 2, 3)))
                prev = both[-2:].copy()
                # Per-row color scan. Keep vertical order, reserve averages for the JSON.
                pcolors = a.mean(axis=2)
                palette.append(pcolors)
                rgb = pcolors.mean(axis=1)
                color.append(rgb)
                vals.append(rgb @ np.array([0.2126, 0.7152, 0.0722]))
        finally:
            p.stdout.close()
        if p.wait():
            tmp.seek(0)
            raise ValueError("参考片解码失败 " + tmp.read().decode(errors="replace")[-300:])
    req(error1, "片段没有可读画面")
    return tuple(np.concatenate(seq, axis=0) for seq in (error1, error2, vals, palette, color))


def discontinuities(motion, span, hz):
    """Local floor rejects fast moves. A brief excursion that returns is a flash candidate."""
    neighbors = max(3, round(hz * 0.38))
    events = []
    flashes = []
    after = -1
    for j in np.flatnonzero(motion > 13):
        j = int(j)
        if j <= after or j == 0:
            continue
        a = motion[j]
        around = np.r_[motion[max(1, j - neighbors) : j], motion[j + 1 : j + neighbors + 1]]
        floor = float(np.median(around)) if len(around) else 0
        if a < max(13, 3.6 * floor, 8 + floor * 2.2):
            continue
        if j + 1 < len(motion) and span[j + 1] < a * 0.28 and motion[j + 1] > 0.65 * a:
            flashes.append(j)
            after = j + 1
        else:
            events.append(j)
    return events, flashes


def volume(samples, hz, n):
    if samples is None:
        return None
    # RMS of 10 ms windows, in dBFS. This is not integrated loudness or an inferred musical beat.
    q = math.ceil(len(samples) / 160)
    if not q:
        return None
    x = np.pad(samples, (0, q * 160 - len(samples))).reshape(-1, 160)
    db = 10 * np.log10(np.maximum(np.mean(x * x, axis=1), 1e-10))
    req(np.isfinite(db).all(), "音轨包含无效采样")
    out = np.full(n, -100, dtype=np.float32)
    pos = np.floor(np.arange(q) * hz / 100).astype(int)
    valid = pos < n
    np.maximum.at(out, pos[valid], db[valid])
    return out


def time_list(items, start, hz):
    return [round(start + n / hz, 5) for n in items]


def analyze(path, start, length, hz, track, area, report):
    info = probe(path)
    video = primary(info, "video")
    req(video, "需要本地视频")
    end = dur(info, video)
    req(end and 0 <= start < end and (length is None or length > 0), "时段越界或无有效时长")
    length = min(end - start, length) if length is not None else end - start
    native = fps(video.get("avg_frame_rate")) or fps(video.get("r_frame_rate")) or 30
    if hz is None:
        hz = max(1, min(60, math.ceil(native - 0.0001), int(42000 / length)))
    req(1 <= hz <= 120 and length * hz <= 125000, "抽样过长，请分段或设置较低 --hz")
    req(rect(area, True), "region 需要归一化的 x y w h")
    emitted = []
    sha = digest(path)
    if report:
        log = read(report)
        req(log.get("ai_cut_report") == 1 and sha == log["sha256"], "渲染清单和文件不匹配")
        emitted = [
            {"id": s["id"], "time": round(s["start"] / log["fps"], 5)}
            for s in log["cuts"]
            if start < s["start"] / log["fps"] < start + length
        ]
    motion, span, luma, palette, color = visual(path, start, length, hz, area)
    points, flashes = discontinuities(motion, span, hz)
    streams = [v for v in info["streams"] if v.get("codec_type") == "audio"]
    req(track >= 0 and (not streams and not track or track < len(streams)), "参考音频序号无效")
    wave = pcm(path, start, length, track) if streams else None
    energy = volume(wave, hz, len(motion))
    action = motion.copy()
    for j in points + flashes + [k + 1 for k in flashes]:
        action[j] = 0
    secs = time_list(points, start, hz)
    jumps = time_list(flashes, start, hz)
    edges = [start, *secs, start + length]
    summaries = []
    # Bounded bins for long sources. Keep exact candidate sample times separately.
    win = max(1, round(hz * max(0.5, length / 600)))
    for j in range(0, len(motion), win):
        seg = slice(j, min(len(motion), j + win))
        av = color[seg].mean(axis=0).round().clip(0, 255).astype(np.uint8)
        summaries.append(
            dict(
                at=round(start + j / hz, 4),
                mean_rgb=bytes(av).hex().upper(),
                luma=round(float(luma[seg].mean()), 2),
                image_change=round(float(action[seg].mean()), 2),
                max_rms_dbfs=round(float(energy[seg].max()), 2) if energy is not None else None,
            )
        )
    data = dict(
        ai_cut_study=1,
        source=Path(path).name,
        sha256=sha,
        seconds=[start, start + length],
        sample_hz=hz,
        samples=len(motion),
        region=area,
        possible_cuts=secs,
        possible_flash=jumps,
        median_interval_sec=round(float(np.median(np.diff(edges))), 4),
        planned_boundaries=emitted,
        audio_track=track if streams else None,
        bucket_sec=round(win / hz, 4),
        buckets=summaries,
        note="按显示时间抽样，候选切点需回看。主画面变化是排除候选切点后的通道平均绝对差，非镜头速度。亮度为 0–255 显示信号。声音为单声道 10 ms 窗口中的最高均方根电平。",
    )
    return data, (palette, action, energy)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("movie")
    p.add_argument("-o", "--out", required=True)
    p.add_argument("--chart", help="可选本地分析图，含原片取样，限已脱敏材料")
    p.add_argument("--report", help="同版 .cut.json。叠加剪辑单镜头边界")
    p.add_argument("--start", type=float, default=0)
    p.add_argument("--length", type=float)
    p.add_argument("--hz", type=int, help="每秒抽样数，默认按片长与帧率选择")
    p.add_argument("--track", type=int, default=0)
    p.add_argument(
        "--region", type=float, nargs=4, default=[0, 0, 1, 1], help="主画面测量范围 x y w h，不能用作脱敏"
    )
    a = p.parse_args()
    inputs = [f for f in [a.movie, a.report] if f]
    out = protect(a.out, inputs, [".json"])
    req(not out.exists() or read(out).get("ai_cut_study") == 1, "输出 JSON 已存在且不是分析记录")
    chart = protect(a.chart, inputs, [".jpg", ".png"]) if a.chart else None
    req(not chart or not chart.exists(), "分析图已存在，请换名")
    data, signals = analyze(a.movie, a.start, a.length, a.hz, a.track, a.region, a.report)
    if chart:
        from rhythm import draw

        draw(a.movie, chart, data, *signals)
    save(out, data)
    print(
        f"{data['samples']} 次抽样 · {len(data['possible_cuts'])} 处切点候选 · {len(data['possible_flash'])} 处闪帧候选 · {out}"
    )


if __name__ == "__main__":
    run_main(main)
