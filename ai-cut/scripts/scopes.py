"""Editorial SDR matching sheet. Inspect decoded display RGB, not compressed delivery levels."""

import io

import numpy as np
import skia as sk
from common import SDR, atomic, color_tags, primary
from geometry import geometry
from PIL import Image
from rhythm import COPPER, FAINT, HAIR, INK, PAPER, display_name
from sheet import get
from timeline import rect, req
from visual import RGBA, col, font, typeset

TRACES = ("EBF2E8", "FF8372", "90E4AA", "72BBFD")
BG = np.array([23, 27, 32], dtype=np.float32)


def channels(frame):
    # Y'709 from decoded R'G'B'. No claims about source legal levels or linear scene values.
    rgb = np.asarray(frame, dtype=np.uint8)
    r, g, b = rgb.transpose(2, 0, 1)
    return (np.rint(r * 0.2126 + g * 0.7152 + b * 0.0722).astype(np.uint8), r, g, b)


def waveform(plane, width, tint):
    h, w = plane.shape
    if w < width:
        plane = plane[:, np.arange(width) * w // width]
        w = width
    positions = (255 - plane).astype(np.int32) * width + np.arange(w) * width // w
    hist = np.bincount(positions.ravel(), minlength=256 * width).reshape(256, width)
    # Uniform gain for all channels and frames. Retain faint details in sparse highlights.
    intensity = np.clip(np.log1p(300 * hist / (h * w / width)) / 3.7, 0, 1) ** 0.58
    rgb = BG + intensity[:, :, None] * (np.array(list(bytes.fromhex(tint))) - BG)
    rgb[::51] += 12
    return Image.fromarray(rgb.round().clip(0, 255).astype(np.uint8))


def draw(path, dest, marks, info, region):
    track = primary(info, "video")
    req(
        track.get("color_transfer") not in ("smpte2084", "arib-std-b67")
        and track.get("color_primaries") not in ("bt2020", "smpte432", "smpte431"),
        "宽色域或 HDR 源请先在色彩管理环境中制作经过确认的 SDR 代理",
    )
    req(len(marks) <= 12, "波形对照一次最多 12 帧，用 --at 选接点和相邻帧")
    req(rect(region, True), "region 需要归一化的 x y w h")
    width, height = geometry(info)
    width = int(width * min(1, 1920 / width, 1920 / height))
    req(width >= 16, "信号图的有效采样宽度不足")
    X, Y, step = 1920, 204, 340
    stop = Y + len(marks) * step
    page = sk.Surface(X, stop + 82)
    cv = page.getCanvas()
    cv.clear(col(PAPER))

    def label(x, y, text, size=20, ink=INK, weight=500, anchor="left"):
        typeset(cv, text, font(None, size, weight), x, y, ink, anchor=anchor)

    def line(y):
        cv.drawLine(62, y, 1858, y, sk.Paint(Color=col(HAIR), StrokeWidth=1.4))

    def insert(x, y, im):
        cv.drawImage(sk.Image.fromarray(np.array(im.convert("RGBA")), colorType=RGBA, copy=True), x, y)

    label(62, 52, "AI CUT     /     镜头对色", 21, COPPER, 640)
    label(62, 111, display_name(path), 44, INK, 660)
    label(1858, 52, "显示信号    /    R′ G′ B′    ·    8 bit", 21, FAINT, 510, "right")
    tags = color_tags(track)
    summary = "BT.709    ·    TV" if tags == SDR else "请复核原始色彩标记"
    label(1858, 105, summary, 25, INK if tags == SDR else COPPER, 600, "right")
    line(138)
    grid = [(606, 475), (1128, 234), (1376, 234), (1624, 234)]
    area = "全幅" if region == [0, 0, 1, 1] else "局部    " + "   ".join(f"{v:g}"[:7] for v in region)
    label(62, 182, area, 19, FAINT)
    for (x, _), caption in zip(grid, ["亮度波形    Y′", "红    R′", "绿    G′", "蓝    B′"]):
        label(x, 182, caption, 20, FAINT, 530)
    for i, (at, tag) in enumerate(marks):
        top = Y + step * i
        im = get(path, at, width)
        x, y, w, h = region
        box = (
            round(x * im.width),
            round(y * im.height),
            round((x + w) * im.width),
            round((y + h) * im.height),
        )
        req(box[2] - box[0] >= 8 and box[3] - box[1] >= 8, "选区小于 8 个采样像素")
        im = im.crop(box)
        planes = channels(im)
        im.thumbnail((456, 256), Image.Resampling.LANCZOS)
        cv.drawRect(sk.Rect.MakeXYWH(62, top, 456, 256), sk.Paint(Color=col("171B20")))
        insert(62 + (456 - im.width) // 2, top + (256 - im.height) // 2, im)
        label(62, top + 296, f"{int(at // 60):02d}:{at % 60:06.3f}", 22, INK, 600)
        label(518, top + 296, tag, 19, FAINT, 470, "right")
        for k in (0, 51, 102, 153, 204, 255):
            label(590, top + 261 - k, str(k), 15, FAINT, 450, "right")
        for j, ((px, pw), plane, tint) in enumerate(zip(grid, planes, TRACES, strict=True)):
            insert(px, top, waveform(plane, pw, tint))
            mid = np.median(plane)
            if not j:
                lo, hi = np.percentile(plane, [5, 95])
                stat = f"P05   {lo:.0f}           P50   {mid:.0f}           P95   {hi:.0f}"
            else:
                stat = f"P50   {mid:.0f}"
            label(px, top + 296, stat, 19, INK, 510)
        line(top + 319)
    label(62, stop + 33, "纵向为解码后的显示值，横向对应画面位置。P05、P50、P95 为选区百分位。", 20)
    label(1858, stop + 33, "用于看相邻镜头差异，不能据此判定源信号是否越界。", 18, FAINT, 500, "right")
    buf = io.BytesIO()
    Image.fromarray(page.toarray(colorType=RGBA)).convert("RGB").save(
        buf, "PNG" if dest.suffix.lower() == ".png" else "JPEG", quality=95, subsampling=0
    )
    atomic(dest, buf.getvalue())
