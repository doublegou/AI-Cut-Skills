"""Local color script with a common clock for imagery, luminance, cuts and sound."""

import io
import math
from pathlib import Path

import numpy as np
import skia as sk
from common import atomic
from PIL import Image
from sheet import get
from visual import RGBA, col, font, typeset, width

INK = "20211F"
FAINT = "6A6861"
PAPER = "F2F1EB"
HAIR = "CECFC6"
COPPER = "B73E1E"
JADE = "17665F"


def dial(seconds):
    if seconds < 60:
        return f"{seconds:.2f}"
    return f"{int(seconds // 60)}′{seconds % 60:05.2f}"


def display_name(path):
    # Avoid exposing directories or arbitrary filenames except the media's short title.
    raw = " ".join(Path(path).stem.split())
    f = font(None, 44, 650)
    chars = []
    for s in raw:
        if f.unicharToGlyph(ord(s)):
            chars.append(s)
        elif not chars or chars[-1] != "·":
            chars.append("·")
    name = "".join(chars)
    while len(name) > 1 and width(name, f) > 720:
        name = name[:-2] + "…"
    return name


def draw(path, dest, data, palette, action, energy):
    W, H = 2160, 1130
    left, right = 250, 2090
    span = right - left
    page = sk.Surface(W, H)
    cv = page.getCanvas()
    cv.clear(col(PAPER))
    start, end = data["seconds"]
    total = end - start
    hz = data["sample_hz"]
    count = len(data["possible_cuts"])

    def xpos(t):
        return left + span * (t - start) / total

    def label(x, y, txt, size=19, color=INK, weight=510, anchor="left", spacing=0):
        f = font(None, size, weight)
        typeset(cv, txt, f, x, y, color, anchor=anchor, spacing=spacing)

    def line(x1, y1, x2, y2, color=HAIR, sw=1):
        cv.drawLine(x1, y1, x2, y2, sk.Paint(Color=col(color), StrokeWidth=sw, AntiAlias=True))

    def insert(im, x, y):
        image = sk.Image.fromarray(np.array(im.convert("RGBA")), colorType=RGBA, copy=True)
        cv.drawImage(image, x, y)

    def axis(y, heading, foot):
        label(68, y, heading, 25, INK, 590)
        label(68, y + 34, foot, 17, FAINT, 470)

    # Running head, edition and clock.
    label(68, 63, "AI CUT     /     影像分析", 21, COPPER, 640)
    label(68, 129, display_name(path), 44, INK, 650)
    label(2090, 66, f"{dial(start)} – {dial(end)}  s     /     每秒 {hz} 次", 22, FAINT, 520, "right")
    label(
        2090,
        127,
        f"{count} 处切点候选     ·     {len(data['possible_flash'])} 处闪帧候选",
        29,
        INK,
        580,
        "right",
    )
    line(68, 159, right, 159, INK, 1.5)

    # Equal intervals keep the stills registered to all four strips beneath.
    axis(256, "画面取样", "等距时刻 · 秒")
    cells = 7
    gutter = 6
    boxw = math.floor(span / cells - gutter)
    boxh = 148
    for i in range(cells):
        x = left + (i + 0.5) * span / cells
        moment = start + (i + 0.5) * total / cells
        im = get(path, moment, boxw * 2)
        im.thumbnail((boxw, boxh), Image.Resampling.LANCZOS)
        insert(im, round(x - im.width / 2), round(258 - im.height / 2))
        label(x, 363, dial(moment), 19, FAINT, 465, "center")

    axis(427, "色彩", "横向平均色")
    rgb = np.clip(palette.transpose((1, 0, 2)).round(), 0, 255).astype(np.uint8)
    barcode = Image.fromarray(rgb).resize((span, 127), Image.Resampling.BOX)
    insert(barcode, left, 393)
    # The plots share the exact same X axis.
    raw = total / 7
    power = 10 ** math.floor(math.log10(raw))
    tick = next(v * power for v in [1, 2, 2.5, 5, 10] if v * power >= raw)
    for k in range(32):
        value = start + tick * k
        if value > end - 0.065 * total:
            break
        x = xpos(value)
        line(x, 528, x, 1001)
        label(x, 1033, dial(value), 18, FAINT, 485, "center" if k else "left")
    label(right, 1033, dial(end) + " s", 18, FAINT, 485, "right")
    line(right, 528, right, 1001)
    for t in data["planned_boundaries"]:
        x = xpos(t["time"])
        line(x, 523, x, 537, INK, 3)

    axis(581, "切点", "相邻画面突变")
    line(left, 600, right, 600)
    last = left - 100
    for sec in data["possible_cuts"]:
        x = xpos(sec)
        line(x, 543, x, 600, COPPER, 2.4)
        line(x, 600, x, 997, "DFC2B3", 1.2)
        if x - last > 94 and x < right - 81:
            label(x + 8, 578, dial(sec), 19, COPPER, 590)
            last = x
    for sec in data["possible_flash"]:
        x = xpos(sec)
        cv.drawCircle(x, 594, 5, sk.Paint(Color=col(JADE), AntiAlias=True))
    if not count and not data["possible_flash"]:
        label(left + 16, 575, "没有检出突变", 20, FAINT)

    # For long clips, take the most active sample per horizontal pixel.
    def curve(vals, bottom, height, color, fill, peak):
        a = np.array(vals, dtype=float)
        if len(a) > span:
            indices = (np.arange(len(a)) * span / len(a)).astype(int)
            data = np.zeros(span)
            np.maximum.at(data, indices, a)
            a = data
        xs = np.linspace(left, right, len(a), endpoint=False)
        ys = bottom - height * np.clip(a / peak, 0, 1)
        p = sk.Path()
        for i, (x, y) in enumerate(zip(xs, ys)):
            if i:
                p.lineTo(x, y)
            else:
                p.moveTo(x, y)
        p.lineTo(right, ys[-1])
        hull = sk.Path(p)
        hull.lineTo(right, bottom)
        hull.lineTo(left, bottom)
        hull.close()
        cv.drawPath(hull, sk.Paint(Color=col(fill, 0.78), AntiAlias=True))
        cv.drawPath(
            p, sk.Paint(Color=col(color), Style=sk.Paint.kStroke_Style, StrokeWidth=2, AntiAlias=True)
        )
        line(left, bottom, right, bottom, color, 0.75)

    upper = max(5, int(math.ceil(float(action.max()) / 5)) * 5)
    axis(692, "画面变化", f"平均差   0 – {upper}")
    curve(action, 761, 126, COPPER, "D99778", upper)
    axis(862, "声音", "−60 至 0 dBFS")
    if energy is not None:
        for k in [0, 20, 40]:
            line(left, 820 + k * 2.5, right, 820 + k * 2.5)
            label(right - 8, 816 + k * 2.5, str(-k), 14, FAINT, 455, "right")
        curve(np.maximum(0, energy + 60), 970, 150, JADE, "6DA69B", 60)
    else:
        label(left + 16, 890, "没有音轨", 20, FAINT)
    line(68, 1057, right, 1057, INK, 1)
    cap = "红线是视觉切点候选，绿点是闪帧候选。"
    if data["planned_boundaries"]:
        cap += "色带下的黑色短线标记剪辑单分段。"
    label(68, 1098, cap, 18, INK, 495)
    label(right, 1098, "画面曲线剔除切点候选。声音取 10 ms 窗口电平。", 18, FAINT, 485, "right")
    buf = io.BytesIO()
    Image.fromarray(page.toarray(colorType=RGBA)).convert("RGB").save(
        buf, "PNG" if dest.suffix.lower() == ".png" else "JPEG", quality=95, subsampling=0
    )
    atomic(dest, buf.getvalue())
