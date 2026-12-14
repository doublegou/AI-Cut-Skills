"""Find when a UI region first resembles its held result. An editorial hint, never OCR."""

import subprocess

import numpy as np
from common import FF, input_args
from timeline import req


def read_area(file, roi, start, rate, speed, count, size=(112, 64)):
    """Sample only the requested source area, before any inset, move or graphic is applied."""
    x, y, w, h = roi
    width, height = size
    pre = min(start, 1.0)
    vf = (
        f"settb=AVTB,setpts=(PTS-{pre:.9f}/TB-2)/{speed:.9f},"
        f"fps=fps={rate}:start_time=0:round=up:eof_action=pass,"
        f"crop=w=iw*{w:.9f}:h=ih*{h:.9f}:x=iw*{x:.9f}:y=ih*{y:.9f}:exact=1,"
        f"scale={width}:{height}:flags=area:out_range=full,format=rgb24"
    )
    raw = subprocess.check_output(
        [
            *FF,
            "-xerror",
            "-noaccurate_seek",
            "-ss",
            f"{start - pre:.9f}",
            "-threads",
            "3",
            *input_args(file),
            "-an",
            "-sn",
            "-map",
            "0:V:0",
            "-filter_threads",
            "1",
            "-vf",
            vf,
            "-frames:v",
            str(count),
            "-f",
            "rawvideo",
            "-",
        ]
    )
    return np.frombuffer(raw, dtype=np.uint8).reshape(-1, height, width, 3)


def find_state(images, before, hold):
    """Reject static inputs, unstable references and one-frame previews of the final state."""
    n = len(images)
    if before < 2 or n - before < hold:
        return {"status": "short"}
    initial = np.median(images[:before], axis=0).astype(np.float32)
    final = np.median(images[-hold:], axis=0).astype(np.float32)
    # Weight the meaningful part of a change instead of the surrounding unchanged panel.
    delta = np.abs(final - initial).mean(-1)
    changed = delta > 22
    share = round(float(changed.mean()), 5)
    if share < 0.018:
        return {"status": "no_clear_change", "changed_fraction": share}
    diff = np.abs(final[changed] - initial[changed]).mean()

    def distance(ref, group):
        return np.abs(group[:, changed] - ref[changed]).mean(axis=(1, 2)) / diff

    if distance(initial, images[:before]).max() > 0.2 or distance(final, images[-hold:]).max() > 0.2:
        return {"status": "moving", "changed_fraction": share}
    # Work backwards. Crossing the target for a frame then returning to a spinner is not results time.
    last = n - hold
    while last > before:
        error = np.abs(images[last - 1][changed] - final[changed]).mean()
        if error / diff > 0.2:
            break
        last -= 1
    return {"status": "candidate", "changed_fraction": share, "index": last}


def inspect_state(asset, layer, e, cut, rate):
    if asset["kind"] != "screen" or "click" not in e or layer.get("freeze"):
        return None
    offset = layer.get("at", 0)
    head = max(offset, e["click"] - round(rate * 0.14))
    end = e.get("end", cut["end"] - cut["start"])
    total = end - head
    if total > 20 * rate or total > 1200:
        return {"status": "long", "note": "请在较短区间检查结果"}
    speed = layer.get("speed", 1)
    start = layer.get("in", 0) + (head - offset) * speed / rate
    images = read_area(asset["path"], e["roi"], start, rate, speed, total)
    if len(images) < total:
        return {"status": "short", "note": "结果末帧不足"}
    data = find_state(images, e["click"] - head, max(3, round(rate * 0.13)))
    if data["status"] == "candidate":
        f = head + data.pop("index")
        req(e["click"] <= f < end, "结果时刻超出实录区间")
        data.update(
            candidate_frame=cut["start"] + f,
            candidate_source_sec=round(layer.get("in", 0) + (f - offset) * speed / rate, 6),
            declared_frame=cut["start"] + e["visible"],
            verdict_lead_frames=e["verdict"] - f if "verdict" in e else None,
            held_frames=end - f,
            note="实录目标区持续接近区间末态。正的间隔表示先接近末态再评价，不能据此判断语义或文字可读性。",
        )
    return data
