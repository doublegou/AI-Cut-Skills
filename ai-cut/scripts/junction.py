"""Check a match cut in actual presentation order. No score or optical-flow assumptions."""

import io
import subprocess

import numpy as np
import skia as sk
from common import FF, atomic, input_args
from geometry import geometry
from PIL import Image
from rhythm import COPPER, FAINT, HAIR, INK, JADE, PAPER, display_name
from scipy.ndimage import gaussian_filter, sobel
from timeline import req
from visual import RGBA, col, font, typeset

MARGIN, COLUMN, GAP = 60, 376, 12
WIDTH = MARGIN * 2 + COLUMN * 5 + GAP * 4


def junctions(report, frames, span):
    req(2 <= span <= 48, "每侧观察范围须为 2–48 帧")
    if frames is not None:
        req(
            1 <= len(frames) <= 12 and len(frames) == len(set(frames)) and min(frames) > 0,
            "给出 1–12 个不同的 B 镜首帧，前面至少留一帧",
        )
    req(report or frames, "剪口图请指定 --report 或 --frames")
    bounds = {}
    if report:
        req(report["ai_cut_report"] == 1, "清单不是交付记录")
        for left, right in zip(report["cuts"], report["cuts"][1:]):
            req(left["end"] == right["start"], "清单的镜头区间不连续")
            bounds[right["start"]] = (left["start"], right["end"])
    starts = sorted(frames or bounds)
    req(1 <= len(starts) <= 12, "没有镜头边界或超过 12 个，请用 --frames 指定")
    end = report["frames"] if report else None
    out = []
    for f in starts:
        lo, hi = bounds.get(f, (0, end))
        req(hi is None or f < hi, "指定帧超出成片")
        out.append((max(lo, f - span), f - 1, f, min(f + span, hi) - 1 if hi else f + span - 1))
    return out


def stepped(path, ids, size):
    # No fps filter, keyframe rounding or assumptions about VFR. Count presented frames from zero.
    wanted = sorted(set(ids))
    exp = "+".join(f"eq(n\\,{k})" for k in wanted)
    w, h = size
    vf = f"select={exp},scale={w}:{h}:flags=lanczos:out_range=full,format=rgb24"
    data = subprocess.check_output(
        [
            *FF,
            "-xerror",
            "-threads",
            "4",
            *input_args(path),
            "-map",
            "0:V:0",
            "-an",
            "-sn",
            "-filter_threads",
            "2",
            "-vf",
            vf,
            "-fps_mode",
            "passthrough",
            "-frames:v",
            str(len(wanted)),
            "-f",
            "rawvideo",
            "-",
        ]
    )
    arr = np.frombuffer(data, np.uint8).reshape(-1, h, w, 3)
    return dict(zip(wanted, arr))


def outlines(a, b):
    def lines(im):
        y = im.astype(np.float32) @ np.array([0.2126, 0.7152, 0.0722], np.float32)
        y = gaussian_filter(y, 0.78)
        slope = np.hypot(sobel(y, axis=0), sobel(y, axis=1))
        # Soft response keeps faint contours visible without normalizing away dark, still frames.
        return (slope / (slope + 83.0))[:, :, None] ** 1.14

    prev, nxt = lines(a), lines(b)
    canvas = np.array([16, 20, 24]) + prev * np.array([265, 102, 39]) + nxt * np.array([44, 205, 247])
    return np.clip(canvas, 0, 255).astype(np.uint8)


def draw(path, dest, info, report, frames, span):
    rows = junctions(report, frames, span)
    w, h = geometry(info)
    s = min(COLUMN / w, 520 / h)
    w, h = max(2, round(s * w)), max(2, round(s * h))
    wants = [f for row in rows for f in row]
    img = stepped(path, wants, (w, h))
    for row in rows:
        req(all(f in img for f in row[:3]), "无法完整读取指定剪口两侧的画面")
    # If an external file ends in the sampling window, get its actual last frame.
    if rows[-1][-1] not in img:
        f = rows[-1][2]
        possible = stepped(path, range(f, f + span), (w, h))
        req(bool(possible), "无法读取指定帧")
        img.update(possible)
        rows = [(*r[:3], min(r[3], max(possible))) for r in rows]
    stride = h + 99
    head = 198
    height = head + len(rows) * stride + 78
    page = sk.Surface(WIDTH, height)
    c = page.getCanvas()
    c.clear(col(PAPER))

    def label(x, y, txt, pt=20, color=INK, weight=520, anchor="left"):
        typeset(c, txt, font(None, pt, weight), x, y, color, anchor=anchor)

    def rule(y):
        c.drawRect(sk.Rect.MakeXYWH(MARGIN, y, WIDTH - 2 * MARGIN, 1), sk.Paint(Color=col(HAIR)))

    def paste(x, y, values):
        rgba = np.asarray(Image.fromarray(values).convert("RGBA"))
        im = sk.Image.fromarray(rgba, colorType=RGBA, copy=True)
        c.drawRect(sk.Rect.MakeXYWH(x, y, COLUMN, h), sk.Paint(Color=col("101418")))
        c.drawImage(im, x + (COLUMN - w) // 2, y)

    label(MARGIN, 56, "AI CUT     /     剪口对照", 21, COPPER, 650)
    label(MARGIN, 111, display_name(path), 42, INK, 660)
    label(WIDTH - MARGIN, 55, f"{len(rows):02d}  处     /     每侧最多 {span} 帧", 21, FAINT, 500, "right")
    label(WIDTH - MARGIN, 108, "先跟动作方向，再看主体位置和大小能否接上。", 23, INK, 560, "right")
    rule(134)
    cols = [MARGIN + i * (COLUMN + GAP) for i in range(5)]
    for i, (title, clr) in enumerate(
        zip(
            ["A    进入剪口前", "A    尾帧", "尾帧与首帧轮廓", "B    首帧", "B    离开剪口后"],
            [FAINT, COPPER, INK, JADE, FAINT],
            strict=True,
        )
    ):
        label(cols[i] + COLUMN / 2, 174, title, 20, clr, 580, "center")
    for i, (pre, a, b, post) in enumerate(rows):
        y = head + i * stride
        for j, cell in enumerate((pre, a, None, b, post)):
            x = cols[j]
            if cell is None:
                paste(x, y, outlines(img[a], img[b]))
                label(
                    x + COLUMN / 2,
                    y + h + 42,
                    f"{i + 1:02d}     /     f{a}   →   f{b}",
                    23,
                    INK,
                    650,
                    "center",
                )
            else:
                paste(x, y, img[cell])
                label(
                    x + COLUMN / 2,
                    y + h + 42,
                    f"f{cell}",
                    21,
                    COPPER if j == 1 else JADE if j == 3 else FAINT,
                    540,
                    "center",
                )
        rule(y + stride - 27)
    label(
        MARGIN,
        height - 43,
        "橙色来自前镜，青色来自后镜，轮廓重叠处偏白。画面中的字幕和小窗也会留下轮廓。",
        20,
        FAINT,
    )
    label(WIDTH - MARGIN, height - 43, "按实际显示顺序计帧，从 0 开始。", 20, INK, 540, "right")
    buff = io.BytesIO()
    Image.fromarray(page.toarray(colorType=RGBA)).convert("RGB").save(
        buff, "PNG" if dest.suffix.lower() == ".png" else "JPEG", quality=94, subsampling=0
    )
    atomic(dest, buff.getvalue())
    return len(rows)
