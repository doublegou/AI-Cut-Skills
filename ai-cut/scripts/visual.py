"""CPU reference compositor. Local frames, source-second seek, display-space masks."""

import functools
import math
import subprocess
import tempfile

import numpy as np
import skia as sk
from runtime import HOME
from common import FF, input_args, primary, probe
from geometry import (
    FULL,
    ease,
    geometry,
    interp,
    intersect,
    placement,
    project,
    rectangle,
)
from timeline import interval, req, shown_subs

RGBA = sk.ColorType.kRGBA_8888_ColorType
LINEAR = sk.SamplingOptions(sk.FilterMode.kLinear)
CUBIC = sk.SamplingOptions(sk.CubicResampler.Mitchell())


def col(hex_, alpha=1):
    return int(hex_, 16) | (round(min(1, max(0, alpha)) * 255) << 24)


class Decoder:
    def __init__(self, row, asset, length, rate, W, H, skip=0):
        self.row = row
        self.asset = asset
        self.n = length
        path = asset["path"]
        info = probe(path)
        st = primary(info, "video")
        self.fixed = asset["kind"] == "still" or row.get("freeze", False)
        n = 1 if self.fixed else length
        w, h = geometry(info)
        regions = [row.get("box", [0, 0, W, H])] + [k["box"] for k in row.get("keys", []) if "box" in k]
        cw, ch = row.get("crop", FULL)[-2:]
        # Use Lanczos prefilter for cameras reduced to small insets.
        ratio = max(max(bw / w / cw, bh / h / ch) for _, _, bw, bh in regions)
        if ratio < 0.68:
            factor = max(0.02, ratio * 1.35)
            w, h = max(2, round(w * factor)), max(2, round(h * factor))
        self.w, self.h = w, h
        self.frame = None
        self.i = 0
        self.proc = None
        t0 = row.get("in", 0)
        if not self.fixed:
            t0 += skip * row.get("speed", 1) / rate
        preroll = min(t0, 0.125 if st.get("codec_name") == "prores" else 1.0)
        filters = []
        args = [*FF, "-xerror", "-threads", "3"]
        if t0 > preroll:
            # A VFR UI may hold the last packet for many seconds. FFmpeg's
            # accurate seek discards that packet, leaking a future result.
            args += ["-noaccurate_seek", "-ss", f"{t0 - preroll:.9f}"]
        args += input_args(path) + ["-an", "-sn", "-dn", "-map", f"0:{st['index']}", "-filter_threads", "2"]
        if asset["kind"] != "still":
            # A screen state is valid from its PTS, never before. Work in
            # microseconds to avoid losing precision on speed changes. Allow
            # 2 µs for time-base and demuxer rounding at the sample boundary.
            rounding = "up" if asset["kind"] == "screen" else "near"
            filters += [
                "settb=AVTB",
                f"setpts=(PTS-{preroll:.9f}/TB-2)/{row.get('speed', 1):.9f}",
                f"fps=fps={rate}:start_time=0:round={rounding}:eof_action=pass",
            ]
        if ratio < 0.68 or st.get("sample_aspect_ratio") not in (None, "N/A", "1:1", "0:1"):
            # A negative-lobed scaling filter can leave a faint copy outside the matte.
            # Remove secret pixels before reduction, then seal the display-space box below.
            for x, y, mw, mh in asset.get("mask", []):
                filters.append(
                    f"drawbox=x=floor(iw*{x:.12f}):y=floor(ih*{y:.12f}):"
                    f"w=ceil(iw*{mw:.12f})+1:h=ceil(ih*{mh:.12f})+1:color=0x181818:t=fill"
                )
        filters += [f"scale={w}:{h}:flags=lanczos+accurate_rnd:out_range=full", "format=rgba", "setsar=1"]
        args += [
            "-vf",
            ",".join(filters),
            "-frames:v",
            str(n),
            "-threads",
            "2",
            "-pix_fmt",
            "rgba",
            "-f",
            "rawvideo",
            "-",
        ]
        self.err = tempfile.TemporaryFile()
        self.proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=self.err)

    def take(self):
        if self.fixed and self.frame is not None:
            return self.frame
        w, h = self.w, self.h
        raw = self.proc.stdout.read(w * h * 4)
        if len(raw) != w * h * 4:
            rc = self.proc.wait()
            if not rc and not raw and self.frame is not None and self.i == self.n - 1:
                self.i += 1
                return self.frame
            self.err.seek(0)
            raise ValueError(
                f"{self.row['src']} 仅解出 {self.i}/{self.n} 帧。"
                + self.err.read().decode(errors="replace")[-500:]
            )
        arr = np.frombuffer(raw, np.uint8).reshape(h, w, 4)
        if self.asset.get("mask"):
            # Suppress information, not merely blur readable text. Before crop, mirror or transform.
            arr = arr.copy()
            for x, y, bw, bh in self.asset["mask"]:
                arr[
                    max(0, math.floor(y * h) - 1) : math.ceil((y + bh) * h) + 1,
                    max(0, math.floor(x * w) - 1) : math.ceil((x + bw) * w) + 1,
                ] = [24, 24, 24, 255]
        self.i += 1
        # An unowned raw frame can be deallocated while another worker renders.
        self.frame = sk.Image.fromarray(arr, colorType=RGBA, copy=True)
        return self.frame

    def close(self, *, complete=False):
        if not self.proc:
            return
        pr = self.proc
        self.proc = None
        pr.stdout.close()
        try:
            pr.wait(timeout=3)
        except subprocess.TimeoutExpired:
            pr.kill()
            pr.wait()
        if complete and pr.returncode:
            self.err.seek(0)
            msg = self.err.read().decode(errors="replace")[-500:]
            self.err.close()
            raise ValueError(f"{self.row['src']} 解码异常 {msg}")
        self.err.close()


def layer(cv, im, r, asset, f, W, H, rate):
    val = interp(r, f, W, H)
    alpha = val["opacity"]
    if alpha <= 0.0001:
        return
    x, y, bw, bh = val["box"]
    (ix, iy, iw, ih), (w, h), scale, matrix = placement(r, val, im.width(), im.height())
    cv.save()
    cv.translate(x + bw * 0.5, y + bh * 0.5)
    if val["roll"]:
        cv.rotate(val["roll"])
    if val["yaw"] or val["pitch"]:
        cv.concat(sk.Matrix.MakeAll(*matrix))
    reg = sk.Rect.MakeXYWH(-w / 2, -h / 2, w, h)
    rad = min(w / 2, h / 2, val["radius"])
    frame = sk.RRect.MakeRectXY(reg, rad, rad)
    if val["shadow"] > 0:
        depth = max(0.1, min(w, h) / 22)
        cv.save()
        cv.translate(0, depth * 0.58)
        cv.drawRRect(
            frame,
            sk.Paint(
                Color=col("000000", alpha * val["shadow"]),
                AntiAlias=True,
                MaskFilter=sk.MaskFilter.MakeBlur(sk.BlurStyle.kNormal_BlurStyle, depth),
            ),
        )
        cv.restore()
    cv.save()
    if rad > 0:
        cv.clipRRect(frame, True)
    if asset.get("mirror"):
        cv.scale(-1, 1)
    src = sk.Rect.MakeXYWH(ix, iy, iw, ih)
    p = sk.Paint(AntiAlias=not rad, Alphaf=alpha)
    cv.drawImageRect(im, src, reg, CUBIC if scale > 1.08 else LINEAR, p)
    if "pointer" in r and f < r.get("pointerEnd", math.inf):
        from pointer import draw

        fade = ease((r.get("pointerEnd", math.inf) - f) / 6)
        cv.saveLayerAlpha(None, round(255 * alpha * fade))
        draw(cv, im, asset, r, f, rate, src, reg, H)
        cv.restore()
    cv.restore()
    if "border" in r:
        cv.drawRRect(
            frame,
            sk.Paint(
                Color=col(r["border"], alpha * 0.45),
                Style=sk.Paint.kStroke_Style,
                StrokeWidth=max(0.75, H / 930),
                AntiAlias=True,
            ),
        )
    cv.restore()


@functools.lru_cache(192)
def font(name, size, weight, italic=False):
    mgr = sk.FontMgr.RefDefault()
    style = sk.FontStyle(
        round(weight), 5, sk.FontStyle.kItalic_Slant if italic else sk.FontStyle.kUpright_Slant
    )
    for family in (
        [name] if name else ["PingFang SC", "Noto Sans CJK SC", "Source Han Sans SC", "Microsoft Yahei"]
    ):
        typeface = mgr.matchFamilyStyle(family, style)
        if typeface and (name or typeface.unicharToGlyph(ord("剪"))):
            break
    else:
        fallback = HOME / "fonts/NotoSansCJKsc-Regular.otf"
        if name or not fallback.is_file():
            raise ValueError("找不到字体 " + str(name or "中文"))
        typeface = sk.Typeface.MakeFromFile(str(fallback))
        if not typeface or not typeface.unicharToGlyph(ord("剪")):
            raise ValueError("备用中文字体不可用")
    f = sk.Font(typeface, size)
    f.setHinting(sk.FontHinting.kNone)
    f.setEdging(sk.Font.Edging.kAntiAlias)
    f.setSubpixel(True)
    return f


def width(text, ft, tracking=0):
    return (
        ft.measureText(text)
        if not tracking
        else sum(ft.measureText(c) for c in text) + tracking * (len(text) - 1)
    )


def glyphs(text, ft):
    missing = {c for c, i in zip(text, ft.textToGlyphs(text)) if not i and c != "\n"}
    req(not missing, "缺少字形 " + "".join(sorted(missing)))


def typeset(cv, txt, ft, x, y, color, alpha=1, anchor="left", spacing=0, shadow=0):
    glyphs(txt, ft)
    left = x - width(txt, ft, spacing) * {"center": 0.5, "left": 0, "right": 1}[anchor]
    for blur in [True, False] if shadow > 0 else [False]:
        paint = sk.Paint(
            AntiAlias=True, Color=col("000107" if blur else color, alpha * (shadow if blur else 1))
        )
        if blur:
            paint.setMaskFilter(
                sk.MaskFilter.MakeBlur(sk.BlurStyle.kNormal_BlurStyle, max(0.4, ft.getSize() * 0.075))
            )
        baseline = y + (ft.getSize() * 0.04 if blur else 0)
        if spacing:
            xx = left
            for ch in txt:
                cv.drawString(ch, xx, baseline, ft, paint)
                xx += ft.measureText(ch) + spacing
        else:
            cv.drawString(txt, left, baseline, ft, paint)


def title_layout(r, idx, duration, style):
    size = r["size"]
    x, y = r["xy"]
    txt = r["text"]
    t = r.get("effect", "reveal")
    ft = font(r.get("font", style.get("font")), size, r.get("weight", 600), r.get("italic", False))
    span = r.get("enter", min(13, max(0, duration // 3)))
    on = ease(idx / span, "out") if t != "hold" and span else 1
    off = ease((duration - idx - 1) / r["exit"]) if r.get("exit") else 1
    tracking = r.get("tracking", 0)
    if t == "track":
        tracking += (1 - on) * size * 0.20
    y += (1 - on) * size * (1.23 if t == "reveal" else 0.32 if t == "rise" else 0)
    clip = (r["xy"][1] - 1.2 * size, r["xy"][1] + 0.3 * size) if t == "reveal" else None
    return txt, ft, x, y, on * off, tracking, clip


def title(cv, r, idx, duration, style):
    txt, ft, x, y, alpha, tracking, clip = title_layout(r, idx, duration, style)
    cv.save()
    if clip:
        cv.clipRect(sk.Rect.MakeLTRB(-50000, clip[0], 50000, clip[1]))
    typeset(
        cv,
        txt,
        ft,
        x,
        y,
        r.get("color", "FAFAFA"),
        alpha,
        r.get("anchor", "left"),
        tracking,
        r.get("shadow", 0),
    )
    cv.restore()


def caption_metrics(string, style, w, h):
    size = style.get("captionSize", max(13, min(h * 0.046, w * 0.036)))
    ft = font(style.get("font"), size, style.get("captionWeight", 600))
    center = style.get("captionX", w * 0.5)
    base = style.get("captionY", h * 0.927)
    space = min(style.get("captionWidth", w * 0.80), center * 2 - 0.04 * w, (w - center) * 2 - 0.04 * w)
    lines = string.split("\n")
    req(len(lines) <= 2 and all(s.strip() for s in lines), "字幕需人工分成一到两行")
    reach = max(width(line, ft) for line in lines)
    req(reach <= space + 1, f"字幕超过 {space:.0f}px，请按语意切分 「{string}」")
    linegap = size * 1.27
    first = base - linegap * (len(lines) - 1)
    req(first - size > 0 and base + 0.32 * size < h, "字幕基线超出画幅")
    return ft, center, base, lines, reach, linegap, first, size


def caption(cv, string, style, w, h):
    ft, center, base, lines, reach, linegap, first, size = caption_metrics(string, style, w, h)
    if style.get("captionPlate", False):
        rect = sk.Rect.MakeXYWH(
            center - reach / 2 - size * 0.40,
            first - size * 1.06,
            reach + 0.80 * size,
            base - first + size * 1.48,
        )
        cv.drawRoundRect(
            rect, size * 0.22, size * 0.22, sk.Paint(Color=col("0D0D10", 0.75), AntiAlias=True)
        )
    for idx, txt in enumerate(lines):
        typeset(
            cv,
            txt,
            ft,
            center,
            first + linegap * idx,
            style.get("captionColor", "FFFFFF"),
            1,
            "center",
            shadow=0.86,
        )


def expose(cv, im, r, asset, f, n, W, H, rate):
    # Sample transformations (never interpolate moving source pixels). Keep the
    # source opaque until each sample is complete, then accumulate premultiplied layers.
    base = interp(r, f, W, H)
    blur = base["blur"]
    width = r.get("shutter", 0)
    a = max(0, f - width / 2)
    b = min(n - 1, f + width / 2)
    count = 1
    if b > a and r.get("keys"):
        left, right = [interp(r, t, W, H) for t in (a, b)]
        delta = max(abs(x - y) for x, y in zip(left["box"], right["box"]))
        swing = max(abs(left[k] - right[k]) for k in ("yaw", "pitch", "roll"))
        count = min(9, max(1, math.ceil(max(delta / 4, swing * 3))))
    if blur > 0.05:
        cv.saveLayer(None, sk.Paint(ImageFilter=sk.ImageFilters.Blur(blur, blur)))
    if count == 1:
        layer(cv, im, r, asset, f, W, H, rate)
    else:
        # A sum of 8-bit layers can make a stationary dark background pump
        # as sample count changes. Accumulate in floating-point before rounding.
        info = sk.ImageInfo.Make(W, H, sk.ColorType.kRGBA_F16_ColorType, sk.AlphaType.kPremul_AlphaType)
        acc = sk.Surface.MakeRaster(info)
        buf = acc.getCanvas()
        buf.clear(sk.ColorTRANSPARENT)
        paint = sk.Paint(Alphaf=1 / count, BlendMode=sk.BlendMode.kPlus)
        for j in range(count):
            buf.saveLayer(None, paint)
            layer(buf, im, r, asset, a + (b - a) * (j + 0.5) / count, W, H, rate)
            buf.restore()
        cv.drawImage(acc.makeImageSnapshot(), 0.0, 0.0)
    if blur > 0.05:
        cv.restore()


def ink(txt, ft, x, y, tracking, anchor):
    """Visible glyph rectangle, including sidebearing overhang of italic letters."""
    p = x - width(txt, ft, tracking) * {"left": 0, "center": 0.5, "right": 1}[anchor]
    rect = sk.Rect.MakeEmpty()
    if tracking == 0:
        ft.measureText(txt, bounds=rect)
        rect.offset(p, y)
        return rect
    for char in txt:
        q = sk.Rect.MakeEmpty()
        p0 = p
        p += ft.measureText(char, bounds=q) + tracking
        if not q.isEmpty():
            q.offset(p0, y)
            rect.join(q)
    return rect


def type_contacts(shot, style, W, H, burn, cameras=None):
    """Warn on projected box contact. Intentional ligatures and overlaps are allowed."""
    cameras = cameras or {}
    on_screen = [
        (i, row, cameras[row["src"]])
        for i, row in enumerate(shot.get("layers", []))
        if row["src"] in cameras
    ]
    if not shot.get("titles") and not (burn and on_screen):
        return []
    hits = {}
    active = {}
    for i, row in enumerate(shot.get("titles", [])):
        a, b = interval(row, shot["n"])
        for f in range(a, b):
            txt, ft, x, y, alpha, spacing, clip = title_layout(row, f - a, b - a, style)
            if alpha < 0.2:
                continue
            r = ink(txt, ft, x, y, spacing, row.get("anchor", "left"))
            if clip and not r.intersect(sk.Rect.MakeLTRB(-50000, clip[0], 50000, clip[1])):
                continue
            if not r.isEmpty():
                active.setdefault(f, []).append((f"标题{i + 1}", r))
    if burn:
        for j, (a, b, txt) in enumerate(shot.get("subs", [])):
            if a in shot.get("srtOnly", []):
                continue
            ft, c, base, lines, span, gap, first, size = caption_metrics(txt, style, W, H)
            if style.get("captionPlate"):
                rects = [
                    sk.Rect.MakeXYWH(
                        c - span / 2 - size * 0.4,
                        first - size * 1.06,
                        span + 0.8 * size,
                        base - first + size * 1.48,
                    )
                ]
            else:
                rects = [ink(line, ft, c, first + k * gap, 0, "center") for k, line in enumerate(lines)]
            for f in range(a, b):
                if on_screen or f in active:
                    active.setdefault(f, []).extend((f"字幕{j + 1}", r) for r in rects)
    for f, items in sorted(active.items()):
        # A full-size portrait has room for typography. During a move, check the inset
        # against the actual glyph positions, including rotated and foreshortened poses.
        for index, row, dims in on_screen:
            lo, hi = interval(row, shot["n"])
            if not lo <= f < hi:
                continue
            pose = interp(row, f - lo, W, H)
            if pose["opacity"] < 0.2:
                continue
            area = project(row, pose, dims)
            cover = abs(sum(x * area[j - 1][1] - y * area[j - 1][0] for j, (x, y) in enumerate(area))) / 2
            if cover > W * H / 3:
                continue
            for label, rect in items:
                if intersect(area, rectangle(rect.left(), rect.top(), rect.width(), rect.height())):
                    hits.setdefault(f"{label} 与人像小窗（图层 {index}）相交", f)
        for i, (label, rect) in enumerate(items):
            if not label.startswith("标题"):
                continue
            if rect.left() < -0.5 or rect.top() < -0.5 or rect.right() > W + 0.5 or rect.bottom() > H + 0.5:
                hits.setdefault(label + " 墨迹越界", f)
            for other, q in items[i + 1 :]:
                if sk.Rect.Intersects(rect, q):
                    hits.setdefault(f"{label} 与{other} 字形包围盒相交", f)
    return [f"{shot['id']} 镜头第 {f} 帧 {kind}，复查排字" for kind, f in hits.items()]


def preflight(t, burn=True):
    # Probe every new run of text at final scale before rendering any heavy shots.
    W, H = t["size"]
    surface = sk.Surface(2, 2)
    cv = surface.getCanvas()
    warnings = []
    visible = {row["src"] for s in t["scenes"] for row in s.get("layers", [])}
    cameras = {
        k: geometry(probe(v["path"]))
        for k, v in t["media"].items()
        if k in visible and v["kind"] == "camera"
    }
    for shot in t["scenes"]:
        try:
            for row in shot.get("titles", []):
                size = row["size"]
                ft = font(
                    row.get("font", t["look"].get("font")),
                    size,
                    row.get("weight", 600),
                    row.get("italic", False),
                )
                glyphs(row["text"], ft)
                span = width(row["text"], ft, row.get("tracking", 0))
                x, y = row["xy"]
                x -= span * {"left": 0, "right": 1, "center": 0.5}[row.get("anchor", "left")]
                if x < -1 or x + span > W + 1 or y < size * 0.77 or y > H:
                    warnings.append(shot["id"] + " 确认越界排字属于设计意图 " + row["text"][:18])
            if burn:
                for _, _, text in shown_subs(shot):
                    caption(cv, text, t["look"], W, H)
            warnings.extend(type_contacts(shot, t["look"], W, H, burn, cameras))
        except ValueError as exc:
            raise ValueError(f"{shot['id']} · {exc}") from exc
    return warnings


def frames(t, s, burn=True, *, start=0, stop=None):
    stop = s["n"] if stop is None else stop
    req(0 <= start < stop <= s["n"], "预演区间越界")
    W, H = t["size"]
    rate = t["fps"]
    style = t["look"]
    bg = col(s.get("bg", style.get("bg", "111111")))
    surface = sk.Surface(W, H)
    canvas = surface.getCanvas()
    live = {}
    captions = shown_subs(s) if burn else []
    try:
        for f in range(start, stop):
            canvas.clear(bg)
            for i, r in enumerate(s.get("layers", [])):
                a, b = interval(r, s["n"])
                if not a <= f < b:
                    continue
                asset = t["media"][r["src"]]
                if i not in live:
                    live[i] = Decoder(r, asset, min(b, stop) - f, rate, W, H, skip=f - a)
                img = live[i].take()
                expose(canvas, img, r, asset, f - a, b - a, W, H, rate)
                if r.get("shade"):
                    amax = r["shade"] * interp(r, f - a, W, H)["opacity"]
                    shader = sk.GradientShader.MakeLinear(
                        [sk.Point(0, H * 0.682), sk.Point(0, H)],
                        [col("070811", 0), col("070811", 0.13 * amax), col("070811", amax)],
                        [0.0, 0.34, 1.0],
                    )
                    canvas.drawRect(sk.Rect.MakeXYWH(0, 0, W, H), sk.Paint(Shader=shader))
                if f + 1 == min(b, stop):
                    live.pop(i).close(complete=True)
            for row in s.get("titles", []):
                a, b = interval(row, s["n"])
                if a <= f < b:
                    title(canvas, row, f - a, b - a, style)
            if burn:
                for a, b, text in captions:
                    if a <= f < b:
                        caption(canvas, text, style, W, H)
                        break
            yield surface.toarray(colorType=RGBA)
    finally:
        for src in live.values():
            src.close()
