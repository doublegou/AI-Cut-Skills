"""Inventory local sources and Cap segment metadata, keeping distinct clocks."""

import argparse
import bisect
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import median

from common import dur, fps, primary, probe, protect, read, run_main, save, sec

SKIP = {
    ".md",
    ".html",
    ".xml",
    ".fcpxml",
    ".json",
    ".txt",
    ".bin",
    ".toml",
    ".css",
    ".js",
    ".py",
    ".pdf",
    ".proj",
    ".prproj",
    ".drp",
    ".srt",
    ".vtt",
    ".ttf",
    ".ttc",
    ".otf",
    ".ass",
    ".zip",
    ".movpkg",
    ".key",
    ".plist",
    ".dylib",
    ".log",
    ".sh",
}


def streams(path):
    info = probe(path)
    out = []
    for s in info["streams"]:
        if s["codec_type"] not in ("video", "audio") or s.get("disposition", {}).get("attached_pic"):
            continue
        d = {
            k: s[k]
            for k in (
                "index",
                "codec_type",
                "codec_name",
                "sample_rate",
                "channels",
                "width",
                "height",
                "time_base",
                "pix_fmt",
                "sample_aspect_ratio",
                "color_transfer",
                "color_space",
                "color_primaries",
                "color_range",
                "avg_frame_rate",
                "r_frame_rate",
            )
            if k in s
        }
        d["duration"] = dur(info, s)
        d["start"] = sec(s.get("start_time"))
        if s["codec_type"] == "video":
            d["rotation"] = next(
                (x["rotation"] for x in s.get("side_data_list", []) if "rotation" in x),
                sec(s.get("tags", {}).get("rotate")),
            )
            sar = fps(s.get("sample_aspect_ratio", "1").replace(":", "/")) or 1.0
            d["display_size"] = [max(1, round(s["width"] * sar)), s["height"]][
                :: (-1 if int(d["rotation"]) % 180 == 90 else 1)
            ]
            d["hdr"] = s.get("color_transfer") in ("smpte2084", "arib-std-b67")
            d["cadence"] = "unknown"
            if d["duration"]:
                try:
                    packets = probe(path, True)["packets"]
                    pts = sorted(
                        set(
                            sec(x["pts_time"])
                            for x in packets
                            if x["stream_index"] == s["index"] and "pts_time" in x
                        )
                    )
                    steps = [b - a for a, b in zip(pts, pts[1:])]
                    if len(steps) > 4:
                        delta = median(steps)
                        d["cadence"] = (
                            "check-vfr"
                            if any(abs(x - delta) > 0.075 * delta for x in steps[1:])
                            or abs(1 - fps(s["avg_frame_rate"]) * delta) > 0.025
                            else "regular-sample"
                        )
                except (ValueError, KeyError):
                    pass
        out.append(d)
    if not out:
        raise ValueError("无可用音视频轨")
    v = primary(info, "video")
    still = bool(
        v
        and not primary(info, "audio")
        and (
            info["format"]["format_name"].endswith("_pipe")
            or v.get("nb_frames") == "1"
            or info["format"]["format_name"] == "image2"
        )
    )
    return {
        "kind": "still" if still else "video" if v else "audio",
        "container": info["format"]["format_name"],
        "tracks": out,
    }


def inside(bundle, path):
    p = (bundle / path).resolve(strict=True)
    if not p.is_relative_to(bundle) or not p.is_file():
        raise ValueError("Cap 引用超出工程或非文件")
    return p


def clicks(p):
    c = read(p)
    moves = sorted((float(v["time_ms"]), float(v["x"]), float(v["y"])) for v in c["moves"])
    ts = [a for a, *_ in moves]
    events = []
    for e in c["clicks"]:
        if not e.get("down"):
            continue
        t = float(e["time_ms"])
        i = bisect.bisect_right(ts, t) - 1
        xy = [round(n, 6) for n in moves[i][1:]] if i >= 0 else None
        inside = all(0 <= v <= 1 for v in xy) if xy else None
        events.append({"time": round(t * 0.001, 5), "xy": xy, "inside": inside})
    return events


def inventory(inputs, outfile):
    files = {}
    bundles = []
    warnings = []
    ignored = []

    def add(p):
        p = p.resolve()
        files.setdefault(p, {"id": "m%03d" % (len(files) + 1), "path": str(p)})
        return files[p]["id"]

    def cap(p):
        meta = p / "recording-meta.json"
        b = {"root": str(p), "segments": []}
        bundles.append(b)
        try:
            src = read(inside(p, meta))
            if not isinstance(src.get("segments"), list) or not src["segments"]:
                raise ValueError("未识别的分段结构")
            b["status"] = (
                src.get("status", {}).get("status", "unknown")
                if isinstance(src.get("status", {}), dict)
                else src["status"]
            )
            if b["status"] not in ["Complete", "unknown"]:
                warnings.append(f"{p.name} 未标为录制完成")
            partial = False
            for i, seg in enumerate(src["segments"]):
                d = {"segment": i, "tracks": {}, "clicks": []}
                b["segments"].append(d)
                for role in ("display", "camera", "mic", "system_audio", "audio"):
                    raw = seg.get(role)
                    if not raw:
                        continue
                    row = raw if isinstance(raw, dict) else {"path": raw}
                    try:
                        f = inside(p, row["path"])
                    except (OSError, KeyError, ValueError, TypeError) as err:
                        partial = True
                        warnings.append(f"{p.name} #{i} {role} 缺失 {err}")
                        continue
                    d["tracks"][role] = {"asset": add(f), "offset_sec": sec(row.get("start_time"), None)}
                if seg.get("cursor"):
                    try:
                        cp = inside(p, seg["cursor"])
                        d["clicks"] = clicks(cp)
                        d["cursor_path"] = str(cp)
                    except (OSError, KeyError, ValueError, TypeError):
                        warnings.append(f"{p.name} 光标数据待核实")
                if not d["tracks"]:
                    partial = True
                    warnings.append(f"{p.name} #{i} 分段缺少已知轨")
            if partial:
                walk_media(p)
        except (KeyError, AttributeError, ValueError, TypeError, OSError) as err:
            warnings.append(f"{p.name} 元数据无法完整解析，回到媒体文件盘点 {err}")
            walk_media(p)

    def walk_media(p):
        for f in sorted(p.iterdir()):
            if f.is_symlink() or f.name.startswith(".") or f.name in ("__pycache__", "node_modules"):
                continue
            walk(f)

    def walk(p, explicit=False):
        if p == outfile:
            return
        if p.is_dir():
            if p.suffix.lower() == ".cap" or (p / "recording-meta.json").is_file():
                cap(p)
                return
            walk_media(p)
        elif p.is_file() and (explicit or p.suffix.lower() not in SKIP):
            add(p)
        elif explicit:
            warnings.append(f"找不到媒体 {p}")
        elif p.suffix.lower() in (".srt", ".vtt", ".fcpxml", ".prproj", ".drp", ".ass", ".xml"):
            ignored.append(str(p))

    for p in dict.fromkeys(Path(f).resolve() for f in inputs):
        walk(p, True)

    def inspect(p):
        try:
            return streams(p)
        except (ValueError, subprocess.SubprocessError, OSError) as err:
            return {"kind": "unreadable", "error": str(err)}

    with ThreadPoolExecutor(max_workers=4) as pool:
        for p, meta in zip(files, pool.map(inspect, files)):
            files[p].update(meta)
            if meta["kind"] == "unreadable":
                warnings.append(f"{p.name} 无法直接读取")
    return {
        "assets": list(files.values()),
        "bundles": bundles,
        "sidecars_or_projects": ignored,
        "warnings": warnings,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="+")
    parser.add_argument("-o", "--out", required=True)
    a = parser.parse_args()
    p = protect(a.out, a.paths, [".json"])
    if p.exists() and not (isinstance(read(p), dict) and read(p).get("ai_cut_inventory") == 1):
        raise ValueError("输出已存在且不是本工具的盘点单")
    data = inventory(a.paths, p)
    save(p, dict(ai_cut_inventory=1, **data))
    n = len([m for m in data["assets"] if m["kind"] != "unreadable"])
    print(f"{n} 可用媒体，{len(data['bundles'])} 个工程，{len(data['warnings'])} 条提示。{p}")
    if not n:
        raise SystemExit(2)


if __name__ == "__main__":
    run_main(main)
