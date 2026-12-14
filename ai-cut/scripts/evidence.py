"""Compare a declared on-screen result with the pixels delivered during its reading interval."""

import subprocess
from contextlib import closing

import numpy as np
from common import FF, digest, input_args, probe
from geometry import geometry, interp, project
from PIL import Image, ImageDraw
from response import inspect_state
from timeline import req, validate
from visual import frames


def decoded(movie, start, n, size, rate):
    # Accurate seek to a point just before the exact frame to avoid rounding up by 1 tick.
    w, h = size
    seek = max(0, (start - 0.125) / rate)
    args = [
        *FF,
        "-xerror",
        "-ss",
        str(seek),
        *input_args(movie),
        "-map",
        "0:V:0",
        "-an",
        "-frames:v",
        str(n),
        "-vf",
        "scale=in_color_matrix=bt709:out_range=full,format=rgb24",
        "-fps_mode",
        "passthrough",
        "-f",
        "rawvideo",
        "-",
    ]
    proc = subprocess.Popen(args, stdout=subprocess.PIPE)
    try:
        for _ in range(n):
            data = proc.stdout.read(w * h * 3)
            req(len(data) == w * h * 3, "复验区域未能完整解码")
            yield np.frombuffer(data, np.uint8).reshape(h, w, 3)
        req(proc.wait() == 0, "复验区域解码错误")
    finally:
        proc.stdout.close()
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def differences(target, deliver, quad):
    # Work in a small bounding box. Ignore differences within codec and chroma-subsampling noise.
    x, y = np.floor(np.min(quad, axis=0)).astype(int).clip(min=0)
    x2, y2 = np.ceil(np.max(quad, axis=0)).astype(int)
    a = target[y:y2, x:x2, :3].astype(np.int16)
    b = deliver[y:y2, x:x2, :3]
    h, w = a.shape[:2]
    req(w > 0 and h > 0, "目标区域没有像素")
    mask = Image.new("1", (w, h))
    ImageDraw.Draw(mask).polygon([(round(i - x), round(j - y)) for i, j in quad], fill=1)
    diff = np.abs(a - b)[np.asarray(mask)]
    req(len(diff) > 0, "目标区域过小")
    # Look at luma-like color error, not a single channel on a subpixel edge.
    err = (diff[:, 0] * 2 + diff[:, 1] * 5 + diff[:, 2]) / 8
    return float(np.mean(err)), float(np.mean(err > 35)), h, w


def verify(movie, report, plan):
    req(digest(plan) == report["plan_sha256"], "剪辑单与成片版本不同，无法复验目标")
    t, _ = validate(plan)
    rate = t["fps"]
    w, h = t["size"]
    shots = {s["id"]: s for s in t["scenes"]}
    rows = []
    warnings = []
    checked = {}
    for cut in report["cuts"]:
        shot = shots[cut["id"]]
        for e in shot.get("checks", []):
            if "roi" not in e:
                continue
            layer = shot["layers"][e["layer"]]
            asset = t["media"][layer["src"]]
            if report.get("source_hashes"):
                for field in ["path", "cursor"]:
                    if field not in asset:
                        continue
                    file = asset[field]
                    if file not in checked:
                        checked[file] = digest(file)
                    req(
                        checked[file] == report["source_hashes"][layer["src"]][field],
                        "目标源文件已变化，重新确认素材",
                    )
            dims = geometry(probe(asset["path"]))
            start, end = e["visible"], e.get("end", shot["n"])
            solo = {**shot, "layers": [layer], "titles": []}
            src = frames(t, solo, False, start=start, stop=end)
            actual = decoded(movie, cut["start"] + start, end - start, t["size"], rate)
            worst = 0
            peak = 0
            first = None
            smallest = [h, w]
            count = 0
            with closing(src), closing(actual):
                for f, (expected, output) in enumerate(zip(src, actual, strict=True), start):
                    state = interp(layer, f - layer.get("at", 0), w, h)
                    quad = project(layer, state, dims, e["roi"], asset.get("mirror", False))
                    mean, fraction, mh, mw = differences(expected, output, quad)
                    smallest = [min(a, b) for a, b in zip(smallest, [mh, mw])]
                    if mean > 12 or fraction > 0.08:
                        count += 1
                        if first is None:
                            first = f + cut["start"]
                    worst = max(worst, mean)
                    peak = max(peak, fraction)
            label = cut["id"] + " " + e["name"]
            if first is not None:
                warnings.append(f"{label} 从成片 f{first} 起目标区与独立实录层差异明显，查遮挡、标注或时序")
            if smallest[0] < 10 or smallest[1] < 10:
                warnings.append(label + " 目标显示很小，请复看")
            if min(dims[0] * e["roi"][2], dims[1] * e["roi"][3]) < 2:
                state_hint = {"status": "small", "note": "目标区原始像素过少，需手动检查实录"}
            else:
                state_hint = inspect_state(asset, layer, e, cut, rate)
            if state_hint and state_hint["status"] == "candidate":
                f = state_hint["candidate_frame"]
                if (state_hint["verdict_lead_frames"] or 0) < 0:
                    warnings.append(f"{label} 评价早于实录接近末态的 f{f}，核对结果是否已经读得清")
                elif f > state_hint["declared_frame"] + 2 or state_hint["held_frames"] < e.get("hold", 0):
                    warnings.append(f"{label} 实录到 f{f} 才接近末态，复查可辨时刻和阅读停留")
            rows.append(
                dict(
                    id=cut["id"],
                    source_response=state_hint,
                    name=e["name"],
                    frames=end - start,
                    frame_range=[cut["start"] + start, cut["start"] + end],
                    suspicious=count,
                    first_suspicious=first,
                    peak_mean_error=round(worst, 3),
                    max_changed_share=round(peak, 5),
                    min_height_width=smallest,
                )
            )
    return rows, warnings
