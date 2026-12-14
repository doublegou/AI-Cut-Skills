"""Inspect delivered pixels. Overview or exact-time requests and both sides of edits."""

import argparse
import io
import math
import subprocess

from common import (
    FF,
    atomic,
    digest,
    dur,
    fps,
    input_args,
    primary,
    probe,
    protect,
    read,
    run_main,
)
from PIL import Image, ImageDraw, ImageFont
from timeline import req


def get(path, second, width):
    # Keep the packet that was still on-screen at the requested time, even
    # if a VFR capture was idle. Accurate seek alone selects a future update.
    pre = min(second, 0.125)
    data = subprocess.check_output(
        [
            *FF,
            "-noaccurate_seek",
            "-ss",
            f"{second - pre:.9f}",
            "-threads",
            "3",
            *input_args(path),
            "-an",
            "-map",
            "0:V:0",
            "-frames:v",
            "1",
            "-vf",
            f"settb=AVTB,setpts=PTS-{pre:.9f}/TB-2,fps=fps=30:start_time=0:round=up:eof_action=pass,"
            f"scale={width}:max(2\\,2*round({width}/dar/2)):flags=lanczos,setsar=1",
            "-f",
            "image2pipe",
            "-vcodec",
            "png",
            "-",
        ]
    )
    if not data:
        raise ValueError(f"时间 {second:.6f}s 没有输出帧")
    return Image.open(io.BytesIO(data)).convert("RGB")


def sheet(movie, marks, cols, width, page):
    gutter = 8
    strip = 25
    first = get(movie, marks[0][0], width)
    w, h = first.size
    height = (h + strip + gutter) * math.ceil(len(marks) / cols) + gutter
    req(height <= 30000 and height * (w + gutter) * cols < 1.3e8, "请降低列数、缩小宽度或分批抽帧")
    view = Image.new("RGB", ((w + gutter) * cols + gutter, height), (20, 20, 20))
    draw = ImageDraw.Draw(view)
    font = ImageFont.load_default(size=14)
    for i, (when, desc) in enumerate(marks):
        x, y = gutter + i % cols * (w + gutter), gutter + i // cols * (h + strip + gutter)
        view.paste(first if i == 0 else get(movie, when, width), (x, y))
        draw.text(
            (x + 3, y + h + 5),
            f"{int(when // 60):02d}:{when % 60:06.3f}   {desc}",
            font=font,
            fill="#f6f3ef",
        )
    buf = io.BytesIO()
    view.save(buf, "PNG" if page.suffix.lower() == ".png" else "JPEG", quality=94, subsampling=0)
    atomic(page, buf.getvalue())


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("movie")
    p.add_argument("-o", "--out", required=True)
    p.add_argument("--width", type=int, default=384)
    p.add_argument("--cols", type=int, default=3)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--cuts", action="store_true", help="剪口前后及轮廓交叠，给 --report 或 --frames")
    p.add_argument("--frames", nargs="+", type=int, help="剪口后镜头的首帧编号，从 0 起")
    p.add_argument("--span", type=int, help="剪口每侧取样跨度，默认 5 帧")
    mode.add_argument("--sync", action="store_true", help="声画对位图，用 --at 指定中心秒数")
    p.add_argument("--mic", help="同步对照用独立麦路径，默认同一素材")
    p.add_argument("--track", type=int, default=0, help="同步对照声音轨序号")
    p.add_argument("--mic-lag", type=float, default=0, help="画面秒数减声音秒数")
    p.add_argument("--hz", type=float, help="同步对照每秒采样数，默认用画面平均帧率")
    mode.add_argument(
        "--scopes", action="store_true", help="改出对色图，画面与波形并排，固定版式，最多 12 帧"
    )
    p.add_argument("--region", type=float, nargs=4, help="同步或对色图的归一化选区 x y w h，不能用作脱敏")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--at", nargs="+", type=float, help="秒，抽取该时刻正在显示的帧")
    g.add_argument("--every", type=float, help="等距抽取间隔，秒")
    g.add_argument("--report", help="成片 .cut.json，检查镜头首中末与操作结果")
    a = p.parse_args()
    info = probe(a.movie)
    st = primary(info, "video")
    req(st, "缺视频轨")
    duration = dur(info, st)
    hz = fps(st["avg_frame_rate"]) or fps(st.get("r_frame_rate")) or 30
    req(128 <= a.width <= 3840 and 1 <= a.cols <= 9, "宽度或列数异常")
    out = protect(a.out, [a.movie], [".png", ".jpg", ".jpeg"])
    req(not out.exists(), "目标已存在，请更换审片图文件名")
    m = None
    if a.report:
        m = read(a.report)
        req(digest(a.movie) == m["sha256"], "版本与清单不一致")
    if not a.sync:
        req(
            a.mic is None and a.track == 0 and a.mic_lag == 0 and a.hz is None,
            "声音选项和 --hz 仅供 --sync",
        )
    if a.cuts:
        from junction import draw

        req(
            a.at is None and a.every is None and a.region is None,
            "剪口对照按显示帧号取样，使用 --report 或 --frames",
        )
        count = draw(a.movie, out, info, m, a.frames, 5 if a.span is None else a.span)
        print(f"{count} 处剪口 · {out}")
        return
    req(a.frames is None and a.span is None, "--frames 与 --span 仅供 --cuts")
    if a.report:
        marks = {}
        for j, c in enumerate(m["cuts"]):
            start = c["start"]
            end = c["end"]
            for frame in [start, (start + end) // 2, end - 1]:
                marks[frame] = f"{j + 1:02d}   f{frame}"
            for check in c["checks"]:
                for k in ("click", "visible", "verdict"):
                    if k in check:
                        marks[start + check[k]] = k
        marks = [(fr / m["fps"], desc) for fr, desc in sorted(marks.items())]
    else:
        if a.at:
            ts = a.at
        else:
            req(duration, "未知时长，请指定 --at")
            dt = a.every if a.every is not None else duration / 12
            req(dt > 0 and duration / dt <= 250, "间隔必须为正，单次最多 250 张")
            ts = [i * dt for i in range(math.ceil(duration / dt)) if i * dt <= duration - 0.5 / hz] or [0.0]
        marks = [(a, "") for a in ts]
    req(
        0 < len(marks) <= 250 and all(0 <= i and (not duration or i < duration) for i, _ in marks),
        "抽帧请求越界或过多",
    )
    if a.sync:
        from contact import draw

        req(a.at, "同步对照用 --at 指定中心时刻（秒）")
        draw(
            a.movie,
            out,
            marks,
            info,
            a.region or [0, 0, 1, 1],
            a.mic,
            a.track,
            a.mic_lag,
            a.hz if a.hz is not None else max(12, min(120, hz)),
        )
    elif a.scopes:
        from scopes import draw

        draw(a.movie, out, marks, info, a.region or [0, 0, 1, 1])
    else:
        req(a.region is None, "局部测量需加 --scopes 或 --sync")
        sheet(a.movie, marks, min(a.cols, len(marks)), a.width, out)
    print(f"{len(marks)} 张 · {out}")


if __name__ == "__main__":
    run_main(main)
