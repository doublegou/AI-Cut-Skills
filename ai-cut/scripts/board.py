"""Previsualize the actual camera, typography and color sequence before a long render."""

import argparse
import io

import numpy as np
import skia as sk
from common import atomic, protect, run_main
from PIL import Image
from timeline import req, validate
from visual import RGBA, col, font, frames, preflight, typeset, width


def still(t, s, f, burn):
    item = frames(t, s, burn, start=f, stop=f + 1)
    try:
        return Image.fromarray(next(item)).convert("RGB")
    finally:
        item.close()


def marks(t, s, sequence):
    n = s["n"]
    samples = [(0, "IN"), (n // 2, "MID"), (n - 1, "OUT")]
    if sequence:
        return samples
    for event in s.get("checks", []):
        if "click" in event and "verdict" in event:
            return [(event[k], k.upper()) for k in ("click", "visible", "verdict")]
    return samples


def draw(t, dst, only, tw, burn, values, sequence):
    W, H = t["size"]
    rate = t["fps"]
    th = round(tw * H / W)
    pad = round(tw * 0.075)
    gutter = max(6, round(tw * 0.018))
    w = 3 * tw + 2 * (gutter + pad)
    head = round(tw * 0.245)
    bottom = round(tw * 0.19)
    whole = sum(s["n"] for s in t["scenes"])
    rows = [s for s in t["scenes"] if not only or s["id"] in only]
    req(bool(rows) and (not only or set(only) <= {s["id"] for s in rows}), "找不到所选镜头")
    ht = head + len(rows) * (th + bottom) + pad
    req(0 < ht <= 30000 and ht * w < 64000000, "分镜图过大，请用 --only 分批或减小宽度")
    page = sk.Surface(w, ht)
    c = page.getCanvas()
    c.clear(col("161719"))

    def label(x, y, string, scale, weight, color, limit=0, anchor="left"):
        f = font(None, max(11, round(tw * scale)), weight)
        if limit and width(string, f) > limit:
            while string and width(string + "…", f) > limit:
                string = string[:-1]
            string += "…"
        typeset(c, string, f, x, y, color, anchor=anchor)

    def line(x, y, length, color, thickness=1):
        c.drawRect(sk.Rect.MakeXYWH(x, y, length, thickness), sk.Paint(Color=col(color)))

    label(pad, head * 0.58, t.get("name") or "分镜预演", 0.058, 600, "F3F1ED", w - pad * 2 - tw)
    label(
        w - pad,
        head * 0.57,
        f"{W} × {H}     {rate} fps     {whole / rate:.2f} s",
        0.036,
        500,
        "B3B6BD",
        anchor="right",
    )
    line(pad, head * 0.8, w - pad * 2, "404144")
    at = 0
    y = head
    for idx, s in enumerate(t["scenes"]):
        if only and s["id"] not in only:
            at += s["n"]
            continue
        label(pad, y + tw * 0.047, f"{idx + 1:02}   {s['id']}", 0.037, 540, "EAB07C", tw * 0.68)
        label(
            pad + tw * 0.72, y + tw * 0.047, " ".join(s["intent"].split()), 0.039, 480, "E3E4E3", tw * 1.94
        )
        label(w - pad, y + tw * 0.047, f"{s['n'] / rate:.2f} s", 0.036, 430, "AAABB3", anchor="right")
        top = y + round(tw * 0.078)
        for j, (f, stage) in enumerate(marks(t, s, sequence)):
            x = pad + j * (tw + gutter)
            im = still(t, s, f, burn).resize((tw, th), Image.Resampling.LANCZOS)
            if values:
                im = (
                    im.convert("L")
                    .point(lambda v: 31 if v < 80 else 131 if v < 164 else 233)
                    .convert("RGB")
                )
            else:
                im = im.convert("RGB")
            frame = sk.Image.fromarray(np.array(im.convert("RGBA")), colorType=RGBA, copy=True)
            c.drawImage(frame, x, top)
            yy = top + th + tw * 0.050
            label(x, yy, stage, 0.029, 500, "B1B4BF")
            label(
                x + tw, yy, f"{(at + f) / rate:.3f} s     f{at + f}", 0.029, 440, "B1B4BF", anchor="right"
            )
        by = y + th + round(tw * 0.165)
        line(pad, by, w - 2 * pad, "37393F", 2)
        line(
            pad + round(at / whole * (w - 2 * pad)),
            by,
            max(1, round(s["n"] / whole * (w - 2 * pad))),
            "EDAF7D",
            2,
        )
        at += s["n"]
        y += th + bottom
    buf = io.BytesIO()
    Image.fromarray(page.toarray(colorType=RGBA)).convert("RGB").save(
        buf, "PNG" if dst.suffix.lower() == ".png" else "JPEG", quality=95, subsampling=0
    )
    atomic(dst, buf.getvalue())


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("plan")
    p.add_argument("-o", "--out", required=True)
    p.add_argument("--only", nargs="+")
    p.add_argument("--width", type=int, default=432)
    p.add_argument("--clean", action="store_true", help="排除普通字幕")
    p.add_argument("--values", action="store_true", help="把画面分为暗、中、亮三块，检查视觉层级")
    p.add_argument("--sequence", action="store_true", help="全部取首、中、末，不优先取操作落点")
    a = p.parse_args()
    t, report = validate(a.plan)
    req(224 <= a.width <= 1280, "每格宽度为 224–1280")
    files = [a.plan] + [v["path"] for v in t["media"].values()]
    dst = protect(a.out, files, [".jpg", ".jpeg", ".png"])
    req(not dst.exists(), "已有预演图，请更换文件名")
    for msg in report["flags"] + preflight(t, not a.clean):
        print("复查 ·", msg)
    draw(t, dst, a.only, a.width, not a.clean, a.values, a.sequence)
    print(dst)


if __name__ == "__main__":
    run_main(main)
