"""Recover an omitted Cap pointer from normalized positions, never from keystrokes."""

import bisect
import math
from functools import lru_cache

from common import read


@lru_cache(16)
def track(path):
    raw = read(path)
    moves = sorted((float(m["time_ms"]) * 0.001, float(m["x"]), float(m["y"])) for m in raw["moves"])
    downs = sorted(float(m["time_ms"]) * 0.001 for m in raw.get("clicks", []) if m.get("down"))
    if not moves or not all(math.isfinite(v) for m in moves for v in m):
        raise ValueError("光标轨迹无效")
    return [x[0] for x in moves], moves, downs


def sample(path, seconds):
    times, moves, downs = track(path)
    i = bisect.bisect_right(times, seconds) - 1
    if i < 0:
        return None
    t, x, y = moves[i]
    if i + 1 < len(moves):
        t1, u, v = moves[i + 1]
        if 0 < t1 - t < 0.12 and math.hypot(u - x, v - y) < 0.21:
            k = (seconds - t) / (t1 - t)
            x += (u - x) * k
            y += (v - y) * k
    j = bisect.bisect_right(downs, seconds) - 1
    if not 0 <= x <= 1 or not 0 <= y <= 1:
        return None
    return x, y, seconds - downs[j] if j >= 0 else 1.0e4


def draw(c, img, asset, row, f, rate, src, dst, h):
    import skia as sk

    pt = sample(
        asset["cursor"], row.get("in", 0) + (0 if row.get("freeze") else f * row.get("speed", 1) / rate)
    )
    if not pt:
        return
    px, py, dt = pt
    for x, y, w, height in asset.get("mask", []):
        if x <= px <= x + w and y <= py <= y + height:
            return
    x = dst.x() + (px * img.width() - src.x()) / src.width() * dst.width()
    y = dst.y() + (py * img.height() - src.y()) / src.height() * dst.height()
    if not dst.contains(x, y):
        return
    c.save()
    c.clipRect(dst)
    c.translate(x, y)
    size = max(0.52, h / 1080) * row.get("pointer", 1)
    size *= 1 - 0.20 * math.sin(math.pi * min(1.0, dt / 0.18))
    c.scale(size, size)
    if 0 <= dt <= 0.35:
        u = dt / 0.35
        p = sk.Paint(
            AntiAlias=True,
            Color=sk.ColorSetARGB(int(205 * (1 - u) ** 2), 255, 255, 255),
            Style=sk.Paint.kStroke_Style,
            StrokeWidth=2.3,
        )
        c.drawCircle(0, 0, 6 + 46 * (1 - (1 - u) ** 2), p)
    arrow = sk.Path()
    arrow.moveTo(0, 0)
    for p in [(2, 27), (8, 21), (13, 32), (18, 30), (13, 19), (22, 18)]:
        arrow.lineTo(*p)
    arrow.close()
    c.drawPath(
        arrow,
        sk.Paint(
            AntiAlias=True,
            Color=0xFF111119,
            Style=sk.Paint.kStroke_Style,
            StrokeWidth=3.8,
            StrokeJoin=sk.Paint.kRound_Join,
        ),
    )
    c.drawPath(arrow, sk.Paint(AntiAlias=True, Color=0xFFFAFAFF))
    c.restore()
