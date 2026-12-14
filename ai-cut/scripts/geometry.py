"""Shared projection for composition and checking annotated evidence regions."""

import math

from common import fps, primary, sec

FULL = [0.0, 0.0, 1.0, 1.0]


def clamp(x):
    return max(0.0, min(1.0, x))


def ease(x, k="smooth"):
    x = clamp(x)
    if k == "linear":
        return x
    if k == "in":
        return x**3
    if k == "out":
        return 1 - (1 - x) ** 3
    if k == "smoother":
        return x * x * x * (x * (x * 6 - 15) + 10)
    return x * x * (3 - 2 * x)


def interp(r, f, W, H):
    base = {
        "opacity": 1.0,
        "blur": 0.0,
        "radius": 0.0,
        "yaw": 0.0,
        "pitch": 0.0,
        "roll": 0.0,
        "box": [0, 0, W, H],
        "shadow": 0.0,
    }
    for name, default in list(base.items()):
        u, lo = r.get(name, default), 0
        for key in r.get("keys", []):
            if name not in key:
                continue
            hi, v = key["f"], key[name]
            if f < hi:
                q = ease((f - lo) / (hi - lo), key.get("ease", "smooth"))
                if name == "box":
                    rect = [a + (b - a) * q for a, b in zip(u, v)]
                    if "via" in key:
                        # Quadratic path for the center. Width and height keep their easing.
                        for axis, ctl in enumerate(key["via"]):
                            c0 = u[axis] + u[axis + 2] / 2
                            c1 = v[axis] + v[axis + 2] / 2
                            rect[axis] += q * (1 - q) * (2 * ctl - c0 - c1)
                    u = rect
                else:
                    u += (v - u) * q
                break
            lo, u = hi, v
        base[name] = u
    return base


def geometry(info):
    st = primary(info, "video")
    rotation = next(
        (v["rotation"] for v in st.get("side_data_list", []) if "rotation" in v),
        sec(st.get("tags", {}).get("rotate")),
    )
    if rotation % 90:
        raise ValueError("非正交旋转，需先制作方向已校正的代理")
    w, h = st["width"], st["height"]
    sar = fps(st.get("sample_aspect_ratio", "1").replace(":", "/")) or 1.0
    w = max(1, round(w * sar))
    return (h, w) if rotation % 180 else (w, h)


def placement(r, val, imgw, imgh):
    x, y, bw, bh = val["box"]
    u, v, cw, ch = r.get("crop", FULL)
    ix, iy, iw, ih = u * imgw, v * imgh, cw * imgw, ch * imgh
    if r.get("fit") == "cover":
        scale = max(bw / iw, bh / ih)
        fx, fy = r.get("focus", [0.5, 0.5])
        ix += max(0, min(iw - bw / scale, fx * iw - bw / scale / 2))
        iy += max(0, min(ih - bh / scale, fy * ih - bh / scale / 2))
        iw, ih = bw / scale, bh / scale
        w, h = bw, bh
    else:
        scale = min(bw / iw, bh / ih)
        w, h = iw * scale, ih * scale
    pitch, yaw = map(math.radians, (val["pitch"], val["yaw"]))
    sp, cp, sy, cy = math.sin(pitch), math.cos(pitch), math.sin(yaw), math.cos(yaw)
    lens = 1.45 * max(w, h)
    return (
        (ix, iy, iw, ih),
        (w, h),
        scale,
        (cy, sy * sp, 0.0, 0.0, cp, 0.0, -sy / lens, cy * sp / lens, 1.0),
    )


def project(r, state, dims, target=None, mirror=False):
    """Four corners on the final frame. target is the raw display-space ROI."""
    (ix, iy, iw, ih), (w, h), _, m = placement(r, state, *dims)
    x, y, bw, bh = state["box"]
    angle = math.radians(state["roll"])
    c, s = math.cos(angle), math.sin(angle)
    if target is not None:
        u, v, sw, sh = target
        left = (u * dims[0] - ix) * w / iw - w / 2
        top = (v * dims[1] - iy) * h / ih - h / 2
        width = sw * dims[0] * w / iw
        height = sh * dims[1] * h / ih
    else:
        left, top, width, height = -w * 0.5, -h * 0.5, w, h
    rad = min(state["radius"], w / 2, h / 2)
    out = []
    for a, b in [(left, top), (left + width, top), (left + width, top + height), (left, top + height)]:
        if target is not None:
            dx = max(0.0, abs(a) - w / 2 + rad)
            dy = max(0.0, abs(b) - h / 2 + rad)
            if math.hypot(dx, dy) > rad + 0.1:
                raise ValueError("目标超出裁切或圆角")
        if mirror:
            a = -a
        z = m[6] * a + m[7] * b + 1
        X = (m[0] * a + m[1] * b) / z
        Y = m[4] * b / z
        out.append((x + bw * 0.5 + c * X - s * Y, y + bh * 0.5 + s * X + c * Y))
    return out


def rectangle(x, y, w, h):
    return [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]


def intersect(a, b):
    # Separating axes on both convex footprints.
    for shape in [a, b]:
        for i, (x, y) in enumerate(shape):
            u, v = shape[i - 1]
            dx = v - y
            dy = x - u
            r1 = [px * dx + py * dy for px, py in a]
            r2 = [px * dx + py * dy for px, py in b]
            if max(r1) <= min(r2) or max(r2) <= min(r1):
                return False
    return True


def check_inside(row, info, W, H, length, label, warn):
    """Validate the projected rectangle throughout the actual move, not just at keys."""
    dims = geometry(info)

    def overflow(f):
        state = interp(row, f, W, H)
        if state["opacity"] <= 0.0001:
            return 0
        points = project(row, state, dims)
        return max(0, *[max(-x, -y, x - W, y - H) for x, y in points])

    strict = row.get("inside", False)
    if not strict and (not row.get("keys") or overflow(0) > 0.5 or overflow(length - 1) > 0.5):
        return
    width = row.get("shutter", 0)
    for f in range(length if row.get("keys") else 1):
        times = [f]
        if width and row.get("keys"):
            times += [max(0, f - width / 2), min(length - 1, f + width / 2)]
        margin = max(overflow(t) for t in times)
        if margin > 0.5:
            message = f"{label} 图层第 {f} 帧投影越界 {margin:.1f}px，检查运动路径与透视角"
            if strict:
                raise ValueError(message)
            warn(message)
            return


def check_area(t, scene, event, refs, warn):
    W, H = t["size"]
    a = event["layer"]
    row = scene["layers"][a]
    asset = t["media"][row["src"]]
    dims = geometry(refs[row["src"]])
    roi = event["roi"]
    style = t["look"]
    sid = scene["id"] + " " + event["name"]
    for mask in asset.get("mask", []):
        if intersect(rectangle(*mask), rectangle(*roi)):
            raise ValueError(sid + " 遮挡区和展示目标重叠")
    for f in range(event["visible"], event.get("end", scene["n"])):
        state = interp(row, f - row.get("at", 0), W, H)
        try:
            quad = project(row, state, dims, roi, asset.get("mirror", False))
        except ValueError as exc:
            raise ValueError(f"{sid} 第 {f} 帧 {exc}") from exc
        if any(px < -0.5 or py < -0.5 or px > W + 0.5 or py > H + 0.5 for px, py in quad):
            raise ValueError(f"{sid} 第 {f} 帧结果离开画面")
        if state["opacity"] < 0.1:
            raise ValueError(f"{sid} 第 {f} 帧结果图层不可见")
        if state["blur"] > 1.5 or state["opacity"] < 0.9:
            warn(sid + " 复查阅读期清晰度")
        for other in scene["layers"][a + 1 :]:
            local = f - other.get("at", 0)
            if local < 0 or local >= other.get("n", scene["n"]):
                continue
            cover = t["media"][other["src"]]
            if cover["kind"] not in ("camera", "screen"):
                continue
            pose = interp(other, local, W, H)
            if pose["opacity"] < 0.05:
                continue
            occ = project(other, pose, geometry(refs[other["src"]]))
            if intersect(quad, occ):
                warn(sid + " 目标与上层人像或界面的投影相交，检查遮挡")
        size = style.get("captionSize", min(0.046 * H, 0.036 * W))
        cy = style.get("captionY", 0.927 * H)
        cx = style.get("captionX", W * 0.5)
        for i, j, line in scene.get("subs", []):
            if i <= f < j and i not in scene.get("srtOnly", []):
                width = min(
                    style.get("captionWidth", W * 0.8), size * max(len(v) for v in line.splitlines())
                )
                height = size * (1.4 + line.count("\n") * 1.27)
                if intersect(quad, rectangle(cx - width / 2, cy + 0.36 * size - height, width, height)):
                    warn(sid + " 字幕估计区域与展示目标相交，复查实帧")
