"""Find weak subtitle strokes after encoding and a small-screen downscale.

This is a matched spatial filter, not a test of comprehension. It evaluates the
known typeset mask, never OCRs a frame and never promises that text can be read.
"""

import math
import subprocess

import numpy as np
import skia as sk
from common import FF, input_args, read
from PIL import Image
from scipy.ndimage import gaussian_filter
from timeline import req
from visual import RGBA, caption


def groups(surface, text, style, dims, target):
    w, h = dims
    tw, th = target
    c = surface.getCanvas()
    c.clear(sk.ColorBLACK)
    caption(c, text, {**style, "captionColor": "FFFFFF", "captionPlate": False}, w, h)
    coverage = surface.toarray(colorType=RGBA)[:, :, 0]
    mask = (
        np.asarray(Image.fromarray(coverage).resize(target, Image.Resampling.BOX), dtype=np.float32) / 255
    )
    ys, xs = np.where(mask > 0.045)
    if not len(xs):
        return []
    # Locally subtract the background. A plain patch has exactly zero energy.
    # Zero-mean weights are built per neighborhood so a white-to-black
    # background split is not mistaken for an entire line of visible type.
    em = style.get("captionSize", max(13, min(h * 0.046, w * 0.036))) * tw / w
    radius = float(np.clip(em * 0.088, 0.84, 2.15))
    pad = math.ceil(radius * 3)
    x0 = max(0, int(xs.min()) - pad)
    y0 = max(0, int(ys.min()) - pad)
    x1 = min(tw, int(xs.max()) + pad + 1)
    y1 = min(th, int(ys.max()) + pad + 1)
    windows = []
    n = max(1, round((x1 - x0) / max(em * 2.5, 16)))
    for a, b in zip(
        np.linspace(x0, x1, n + 1).round().astype(int)[:-1],
        np.linspace(x0, x1, n + 1).round().astype(int)[1:],
    ):
        for j, k in zip(
            np.linspace(y0, y1, 2 + text.count("\n")).round().astype(int)[:-1],
            np.linspace(y0, y1, 2 + text.count("\n")).round().astype(int)[1:],
        ):
            cell = mask[j:k, a:b]
            high = cell - gaussian_filter(cell, radius, mode="reflect")
            high -= high.mean()
            norm = float(np.sum(high * cell))
            if norm < 0.08:
                continue
            windows.append((np.s_[j:k, a:b], high / norm))
    return windows


def assess(movie, report, plan, screen_width=480):
    """Measure the local contrast of each printed word group in actual decoded frames."""
    if not report.get("burned") or not report["captions"]:
        return None, []
    skipped = set(report.get("srt_only_frames", []))
    cues = [(i, q) for i, q in enumerate(report["captions"], start=1) if q[0] not in skipped]
    if not cues:
        return None, []
    w, h = report["size"]
    style = read(plan).get("look", {})
    small_w = min(w, screen_width)
    small_h = max(2, round(h * small_w / w))
    dims = small_w, small_h
    args = [
        *FF,
        "-xerror",
        "-threads",
        "3",
        *input_args(movie),
        "-map",
        "0:V:0",
        "-an",
        "-sn",
        "-filter_threads",
        "2",
        "-vf",
        f"scale={small_w}:{small_h}:flags=area:in_color_matrix=bt709:out_range=full,format=gray",
        "-fps_mode",
        "passthrough",
        "-f",
        "rawvideo",
        "-",
    ]
    alerts = []
    reviews = []
    count = 0
    scanned = 0
    weakest = None
    surface = sk.Surface(w, h)
    nominal_px = style.get("captionSize", max(13, min(h * 0.046, w * 0.036))) * small_w / w
    if nominal_px < 8.0:
        reviews.append(f"缩到 {small_w} 像素宽后，字幕标称字号只有 {nominal_px:.1f} 像素。请看手机尺寸")
    bytes_per = small_w * small_h
    with subprocess.Popen(args, stdout=subprocess.PIPE) as proc:
        try:
            for idx, (a, b, text) in cues:
                spans = groups(surface, text, style, (w, h), dims)
                local = []
                while count < b:
                    raw = proc.stdout.read(bytes_per)
                    req(len(raw) == bytes_per, "字幕审看片段未能完整解码")
                    if count >= a:
                        scanned += 1
                        view = np.frombuffer(raw, np.uint8).reshape(small_h, small_w)
                        contrasts = [
                            abs(float(np.einsum("ij,ij->", view[roi], kernel))) for roi, kernel in spans
                        ]
                        if not contrasts:
                            contrasts = [0.0]
                        low = sum(c < 40 for c in contrasts) / len(contrasts)
                        local.append((count, low, min(255, float(np.median(contrasts)))))
                    count += 1
                bad = [f for f, low, p in local if low >= 0.33 or p < 62]
                worst = min(local, key=lambda v: v[2])
                if weakest is None or worst[2] < weakest[1]:
                    weakest = worst[0], worst[2]
                if bad:
                    alerts.append(
                        dict(
                            cue=idx,
                            range=[a, b],
                            first=bad[0],
                            last=bad[-1],
                            suspect_frames=len(bad),
                            peak_weak_share=round(max(r[1] for r in local), 3),
                            min_median_difference=round(worst[2], 1),
                        )
                    )
            while raw := proc.stdout.read(bytes_per):
                req(len(raw) == bytes_per, "字幕审片尾帧不完整")
                count += 1
        finally:
            proc.stdout.close()
        req(proc.wait() == 0 and count == report["frames"], "字幕审片解码帧数不符")
    if alerts:
        frames = "、".join("f" + str(x["first"]) for x in alerts[:10])
        reviews.append(f"实片缩至 {small_w} 像素宽，{len(alerts)} 处字幕局部反差偏弱，复查 {frames}")
    return dict(
        width=small_w,
        nominal_px=round(nominal_px, 2),
        caption_frames=scanned,
        cues=len(cues),
        srt_only=len(skipped),
        weakest_frame=weakest[0],
        min_median_difference=round(weakest[1], 1),
        suspects=alerts,
        note="按输出字形与邻域在灰度图中的局部反差提示，单位为 8 位灰阶。仅限内置烧录字幕，不能判断阅读、语义或外部合成的文字。",
    ), reviews
