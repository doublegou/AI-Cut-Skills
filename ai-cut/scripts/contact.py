"""Inspect physical events with sampled picture, 16 kHz audio and a short-time spectrum."""

import io
import math

import numpy as np
import skia as sk
from common import atomic, dur, primary
from geometry import geometry
from PIL import Image
from response import read_area
from rhythm import COPPER, FAINT, HAIR, INK, PAPER, display_name
from timeline import rect, req
from visual import RGBA, col, font, typeset
from voice import pcm

SR = 16000
COUNT = 13
CELL = 144
STRIP = COUNT * CELL


def sound_window(path, start, seconds, track):
    """Keep video and audio on the same absolute clock, even at file boundaries."""
    n = round(seconds * SR)
    pad = max(0, -round(start * SR))
    req(pad < n, "音轨和请求窗口没有重合")
    data = pcm(path, max(0, start), (n - pad) / SR, track)[: n - pad]
    req(len(data) and np.isfinite(data).all(), "该时刻没有可读声音")
    return np.pad(data, (pad, n - pad - len(data)))


def spectrum(wave, width):
    # A 12 ms Hann window with 1 ms spacing. Use a common range per strip.
    frames = np.lib.stride_tricks.sliding_window_view(np.pad(wave, (96, 96)), 192)[::16]
    power = np.abs(np.fft.rfft(frames * np.hanning(192), n=256, axis=1))
    log = 20 * np.log10(np.maximum(power / 48, 1.0e-6))
    top = max(-55, log.max())
    weight = np.clip((log[:, :112].T[::-1] - top + 53) / 53, 0, 1)
    table = np.array([[27, 30, 36], [33, 62, 76], [86, 147, 153], [240, 210, 153], [255, 245, 212]], float)
    rgb = np.stack([np.interp(weight * 4, np.arange(5), channel) for channel in table.T], axis=2)
    return Image.fromarray(rgb.astype(np.uint8)).resize((width, 84), Image.Resampling.BILINEAR)


def draw(path, dest, marks, info, region, mic, track, lag, hz):
    req(rect(region, True), "region 需要归一化的 x y w h")
    req(
        0 < len(marks) <= 8 and 12 <= hz <= 120 and math.isfinite(lag) and track >= 0,
        "同步对照每次 1–8 段，每秒 12–120 帧",
    )
    width, height = geometry(info)
    req(width * region[2] >= 8 and height * region[3] >= 8, "同步选区太小")
    ratio = (width * region[2]) / (height * region[3])
    size = (min(CELL - 2, max(1, round(113 * ratio))), min(113, max(1, round((CELL - 2) / ratio))))
    length = dur(info, primary(info, "video"))
    W = STRIP + 144
    stride = 318
    bottom = 148 + len(marks) * stride
    surface = sk.Surface(W, bottom + 78)
    cv = surface.getCanvas()
    cv.clear(col(PAPER))

    def text(x, y, value, pt=18, ink=INK, wt=520, anchor="left"):
        typeset(cv, value, font(None, pt, wt), x, y, ink, anchor=anchor)

    def line(x1, y1, x2, y2, clr=HAIR, sw=1):
        cv.drawLine(x1, y1, x2, y2, sk.Paint(Color=col(clr), StrokeWidth=sw, AntiAlias=True))

    def insert(x, y, im):
        cv.drawImage(sk.Image.fromarray(np.array(im.convert("RGBA")), colorType=RGBA, copy=True), x, y)

    text(72, 52, "AI CUT     /     声画对位", 21, COPPER, 650)
    text(72, 109, display_name(path), 42, INK, 660)
    text(
        W - 72,
        54,
        f"每秒 {hz:g} 次     /     音轨 {track}     /     声音偏移 {1000 * lag:+.1f} ms",
        21,
        FAINT,
        500,
        "right",
    )
    text(W - 72, 106, "每格从标出的画面秒数开始。下方为同期波形与频谱。", 23, INK, 560, "right")
    line(72, 134, W - 72, 134)
    for i, (t, _) in enumerate(marks):
        top = 148 + i * stride
        dt = COUNT / hz
        start = max(0, t - (COUNT // 2) / hz)
        if length and length < start + dt:
            start = max(0, length - dt)
        selected = min(COUNT - 1, round((t - start) * hz))
        frames = read_area(path, region, start, hz, 1, COUNT, size)
        req(len(frames) > 0, "该时刻没有可读画面")
        wave = sound_window(mic or path, start - lag, dt, track)
        cv.drawRect(sk.Rect.MakeXYWH(72, top + 37, STRIP, 113), sk.Paint(Color=col("191E21")))
        insert(72, top + 212, spectrum(wave, STRIP))
        height_scale = 26 / max(1e-5, np.max(abs(wave)))
        boundaries = np.linspace(0, len(wave), STRIP + 1).round().astype(int)
        mid = top + 181
        line(72, mid, W - 72, mid)
        for j, (a, b) in enumerate(zip(boundaries, boundaries[1:])):
            part = wave[a : max(b, a + 1)]
            if len(part):
                line(
                    72 + j,
                    mid - height_scale * max(0, float(part.max())),
                    72 + j,
                    mid - height_scale * min(0, float(part.min())),
                    "196A61",
                    1.1,
                )
        for j in range(COUNT):
            left = 72 + j * CELL
            if j < len(frames):
                im = Image.fromarray(frames[j])
                insert(left + (CELL - size[0]) // 2, top + 37 + (113 - size[1]) // 2, im)
                text(
                    left + CELL // 2,
                    top + 25,
                    f"{start + j / hz:.4f}",
                    18,
                    COPPER if j == selected else INK,
                    620 if j == selected else 495,
                    "center",
                )
            if j:
                line(left, top + 150, left, top + 211)
                line(left, top + 212, left, top + 296, "576264")
        xx = 72 + CELL * selected
        line(xx, top + 34, xx + CELL, top + 34, COPPER, 4)
        line(xx, top + 150, xx, top + 296, COPPER, 2)
        line(xx + CELL, top + 150, xx + CELL, top + 296, COPPER, 2)
        line(72, top + 307, W - 72, top + 307)
    text(
        72,
        bottom + 34,
        "颜色越浅表示该频率能量越强。频率由下到上为 0–7 kHz。每行独立缩放，不能比较响度。",
        18,
    )
    text(W - 72, bottom + 34, "画面秒数 = 声音源秒数 + 偏移秒数", 18, FAINT, 500, "right")
    buf = io.BytesIO()
    Image.fromarray(surface.toarray(colorType=RGBA)).convert("RGB").save(
        buf, "PNG" if dest.suffix.lower() == ".png" else "JPEG", quality=95, subsampling=0
    )
    atomic(dest, buf.getvalue())
