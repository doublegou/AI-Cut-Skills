"""Render a checked local assembly. Content-addressed picture cache, deterministic audio."""

import argparse
import os
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from common import (
    FF,
    HERE,
    SDR,
    SDR_FILTER,
    atomic,
    color_tags,
    digest,
    dur,
    fps,
    input_args,
    primary,
    probe,
    protect,
    run_main,
    save,
    shortkey,
    srt,
)
from sound import mix
from timeline import interval, req, shown_subs, validate
from visual import frames, preflight


def runtime():
    import platform

    import numpy
    import skia

    return shortkey(
        [
            digest(HERE / f)
            for f in ("geometry.py", "pointer.py", "visual.py", "render.py", "timeline.py", "common.py")
        ]
        + [
            platform.platform(),
            skia.__version__,
            numpy.__version__,
            subprocess.check_output(["ffmpeg", "-version"], text=True).splitlines()[0],
        ]
    )


def keys(t, burn, quality, sources):
    checks = {}
    asset_keys = {}
    for k, v in t["media"].items():
        path = v["path"]
        if path not in checks:
            checks[path] = digest(path)
        sources[k] = {"path": checks[path]}
        if "cursor" in v:
            sources[k]["cursor"] = digest(v["cursor"])
        asset_keys[k] = shortkey(
            [
                checks[path],
                v["kind"],
                v.get("mask", []),
                v.get("mirror", False),
                sources[k].get("cursor"),
            ]
        )
    head = [runtime(), t["size"], t["fps"], t["look"], burn, quality]
    engine = digest(HERE / "sound.py")

    def audio_keys(rows):
        return [[row, checks[t["media"][row["src"]]["path"]] if "src" in row else None] for row in rows]

    def payload(rows):
        return [[row, asset_keys.get(row.get("src"))] for row in rows]

    return [
        dict(
            picture=shortkey(
                [
                    *head,
                    s["n"],
                    s.get("bg"),
                    payload(s.get("layers", [])),
                    s.get("titles", []),
                    shown_subs(s) if burn else [],
                ]
            ),
            audio=shortkey([s["n"], t["fps"], audio_keys(s.get("sound", [])), engine]),
            subs=shortkey(s.get("subs", [])),
        )
        for s in t["scenes"]
    ]


def map_sources(t, report):
    """Edit decision record without copying local paths. All intervals are half-open."""
    seen = {}
    credits = {}
    for shot, cut in zip(t["scenes"], report["cuts"], strict=True):
        uses = []
        for track in ("layers", "sound"):
            for index, row in enumerate(shot.get(track, [])):
                a, b = interval(row, shot["n"])
                ref = row.get("src")
                if not ref:
                    continue
                media = t["media"][ref]
                pic = track == "layers"
                speed = (
                    0 if pic and (row.get("freeze") or media["kind"] == "still") else row.get("speed", 1)
                )
                start = row.get("in", 0)
                end = start + (b - a) * speed / t["fps"]
                entry = dict(
                    src=ref,
                    index=index,
                    role="picture" if pic else row["role"],
                    frames=[cut["start"] + a, cut["start"] + b],
                    source_seconds=[start, round(end, 9)],
                    speed=speed,
                )
                if not pic:
                    entry["stream"] = row.get("stream", 0)
                uses.append(entry)
                if media["kind"] == "external" or media.get("source"):
                    credits[ref] = {key: media[key] for key in ("source", "rights", "note") if key in media}
                if pic and media["kind"] in ("original", "footage", "external", "still"):
                    key = report["source_hashes"][ref]["path"]
                    old = seen.setdefault(key, [])
                    for previous, lo, hi, label in old:
                        if previous == ref:
                            continue
                        if min(end, hi) - max(start, lo) > 0.35 or (end == start == lo == hi):
                            report["flags"].append(
                                f"{label} 和 {cut['id']} 的 {previous}、{ref} 内容摘要相同且画面复用，确认用途"
                            )
                            break
                    old.append((ref, start, end, cut["id"]))
        cut["uses"] = uses
    report["credits"] = credits


def encode(t, s, cache, key, burn, crf):
    W, H = t["size"]
    rate = t["fps"]
    f = cache / (key + ".mp4")
    cs = cache / (key + ".sha256")
    if f.is_file() and cs.is_file() and not f.is_symlink() and cs.read_text().strip() == digest(f):
        return f, True
    with tempfile.TemporaryDirectory(dir=cache) as td:
        path = Path(td) / "scene.mp4"
        cmd = [
            *FF,
            "-filter_threads",
            "2",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgba",
            "-s",
            f"{W}x{H}",
            "-r",
            str(rate),
            "-i",
            "-",
            "-vf",
            "scale=out_color_matrix=bt709:out_range=tv:flags=accurate_rnd+full_chroma_int,format=yuv420p,"
            + SDR_FILTER,
            "-c:v",
            "libx264",
            "-threads",
            "4",
            "-crf",
            str(crf),
            "-preset",
            "fast",
            "-an",
            "-g",
            str(2 * rate),
            "-color_primaries",
            "bt709",
            "-color_trc",
            "bt709",
            "-colorspace",
            "bt709",
            "-video_track_timescale",
            "120000",
            str(path),
        ]
        with subprocess.Popen(cmd, stdin=subprocess.PIPE) as proc:
            try:
                for frame in frames(t, s, burn):
                    proc.stdin.write(frame)
            finally:
                proc.stdin.close()
            req(proc.wait() == 0, "视频编码中断")
        req(int(primary(probe(path), "video").get("nb_frames", 0)) == s["n"], s["id"] + " 视频编码掉帧")
        os.replace(path, f)
        atomic(cs, digest(f))
    return f, False


def join(scenes, dest, wav, rate, lengths):
    # Only hashed filenames written by this process enter the concat list.
    cache = scenes[0].parent
    with tempfile.NamedTemporaryFile(suffix=".ffconcat", dir=cache, mode="w", encoding="ascii",
                                     newline="\n", delete=False) as f:
        f.write("ffconcat version 1.0\n")
        # Absolute boundaries avoid accumulating per-file millisecond rounding.
        frame = last_us = 0
        for q, length in zip(scenes, lengths, strict=True):
            frame += length
            end_us = round(frame * 1_000_000 / rate)
            f.write(f"file {q.name}\nduration {end_us - last_us}us\n")
            last_us = end_us
    # Close before FFmpeg reopens the manifest on Windows.
    try:
        tick = 120000 // rate
        # Consecutive IDRs are independent. Very short GOPs have a smaller
        # local reorder delay. Keep one decode clock for the full H.264 stream.
        bsf = f"setts=pts=round(PTS/{tick})*{tick}:dts=(N-2)*{tick}:duration={tick}"
        subprocess.run(
            [
                *FF,
                "-xerror",
                "-protocol_whitelist",
                "file",
                "-safe",
                "1",
                "-f",
                "concat",
                "-i",
                f.name,
                *input_args(wav),
                "-map",
                "0:v:0",
                "-map",
                "1:a:0",
                "-map_metadata",
                "-1",
                "-c:v",
                "copy",
                "-bsf:v",
                bsf,
                "-video_track_timescale",
                "120000",
                "-c:a",
                "aac",
                "-b:a",
                "256k",
                "-ar",
                "48000",
                "-movflags",
                "+faststart",
                str(dest),
            ],
            check=True,
        )
    finally:
        Path(f.name).unlink(missing_ok=True)


def commit(products, td, replace):
    moves = []
    try:
        for tmp, dest in products:
            backup = td / ("old_" + dest.name)
            if dest.exists():
                req(replace and dest.is_file() and not dest.is_symlink(), "已有输出 " + dest.name)
                os.replace(dest, backup)
            moves.append((dest, backup))
            os.replace(tmp, dest)
    except BaseException:
        for dest, bak in reversed(moves):
            if bak.exists():
                os.replace(bak, dest)
            elif dest.is_file():
                dest.unlink()
        raise


def render(a):
    plan_sha = digest(a.plan)
    t, report = validate(a.plan)
    if a.only:
        ids = set(a.only)
        req(ids <= {s["id"] for s in t["scenes"]}, "选中的镜头不存在")
        t["scenes"] = [s for s in t["scenes"] if s["id"] in ids]
        report["cuts"] = []
        report["frames"] = 0
        report["captions"] = []
        for s in t["scenes"]:
            f = report["frames"]
            report["cuts"].append(dict(id=s["id"], start=f, end=f + s["n"], intent=s["intent"]))
            for i, j, text in s.get("subs", []):
                report["captions"].append([i + f, j + f, text])
            report["frames"] += s["n"]
        report["seconds"] = report["frames"] / t["fps"]
    report["srt_only_frames"] = [
        c["start"] + q
        for c, s in zip(report["cuts"], t["scenes"], strict=True)
        for q in sorted(s.get("srtOnly", []))
    ]
    report["flags"].extend(preflight(t, not a.clean))
    sources = [a.plan] + [r[k] for r in t["media"].values() for k in ("path", "cursor") if k in r]
    out = protect(a.out, sources, [".mp4"])
    out.parent.mkdir(exist_ok=True, parents=True)
    dst = {"picture": out, "subs": out.with_suffix(".srt"), "report": out.with_suffix(".cut.json")}
    if a.stems:
        for k in {"master", *(x["role"] for s in t["scenes"] for x in s.get("sound", []))}:
            dst[k] = out.with_suffix("." + k + ".wav")
    for dest in dst.values():
        protect(dest, sources)
        if not a.replace:
            req(not dest.exists(), "已有成片或同名附件，请换名，或确认允许替换后使用 --replace")
    if a.replace and dst["report"].is_file():
        from common import read

        previous = read(dst["report"])
        req(previous.get("ai_cut_report") == 1, "已有同名 JSON 并非本工具的文件")
        stale = [
            role
            for role in ("master", *previous["audio"]["stems"])
            if role not in dst and out.with_suffix("." + role + ".wav").exists()
        ]
        req(not stale, "同名旧的声音分轨会过期，请加 --stems 或换用新片名 " + ", ".join(stale))
    cache = Path(a.cache).resolve() if a.cache else out.parent / ".ai-cut-cache"
    cache.mkdir(parents=True, exist_ok=True)
    report["source_hashes"] = {}
    sigs = keys(t, not a.clean, a.crf, report["source_hashes"])
    map_sources(t, report)
    for k in sigs:
        for ext in (".mp4", ".sha256"):
            protect(cache / (k["picture"] + ext), sources + list(dst.values()))
    for flag in report["flags"]:
        print("复查 ·", flag, flush=True)
    with tempfile.TemporaryDirectory(prefix=".cut-", dir=out.parent) as d:
        td = Path(d)
        film = td / "main.mp4"
        report["audio"] = mix(t, td, a.stems)

        def job(i):
            s = t["scenes"][i]
            try:
                shot, hit = encode(t, s, cache, sigs[i]["picture"], not a.clean, a.crf)
            except Exception as e:
                raise ValueError("镜头 " + s["id"] + " · " + str(e)) from e
            print("命中" if hit else "渲染", s["id"], s["n"], "帧", flush=True)
            report["cuts"][i].update(
                sigs[i], cacheHit=hit, encoded_sha256=digest(shot), checks=s.get("checks", [])
            )
            return shot

        with ThreadPoolExecutor(max_workers=a.jobs) as pool:
            shots = list(pool.map(job, range(len(t["scenes"]))))
        join(shots, film, td / "master.wav", t["fps"], [s["n"] for s in t["scenes"]])
        info = probe(film)
        v = primary(info, "video")
        sound = primary(info, "audio")
        req(
            int(v["nb_frames"]) == report["frames"] and abs(fps(v["avg_frame_rate"]) - t["fps"]) < 0.001,
            "帧总数或帧率异常",
        )
        req(abs(dur(info, sound) - report["seconds"]) < 0.03, "音频长度错误")
        req(color_tags(v) == SDR, "成片色彩标记与 SDR BT.709 不符，请检查编码器")
        report.update(
            ai_cut_report=1,
            color=color_tags(v),
            output=out.name,
            sha256=digest(film),
            plan_sha256=plan_sha,
            burned=not a.clean,
            crf=a.crf,
            selection=a.only,
        )
        atomic(td / "export.srt", srt(report["captions"], t["fps"]))
        save(td / "log.json", report)
        prod = [(film, out), (td / "export.srt", dst["subs"]), (td / "log.json", dst["report"])]
        if a.stems:
            prod += [(td / (role + ".wav"), dst[role]) for role in ["master", *report["audio"]["stems"]]]
        req(digest(a.plan) == plan_sha, "渲染期间剪辑单已改变，保留现有文件，请重新执行")
        commit(prod, td, a.replace)
        print(f"{out} · {report['frames']} 帧 · {report['seconds']:.3f} 秒")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("plan")
    p.add_argument("-o", "--out", required=True)
    p.add_argument("--jobs", type=int, default=2, choices=range(1, 7))
    p.add_argument("--only", nargs="+", help="只渲染指定镜头组成的审片段落，遵循原顺序")
    p.add_argument("--cache", help="本地可重建的画面缓存目录")
    p.add_argument("--crf", type=int, choices=range(10, 29), default=15)
    p.add_argument("--clean", action="store_true", help="不烧录逐句字幕，保留镜头内设计文字")
    p.add_argument("--stems", action="store_true", help="同时输出母带与实际使用的分轨")
    p.add_argument("--replace", action="store_true", help="显式替换同名成片及相应附件")
    render(p.parse_args())


if __name__ == "__main__":
    run_main(main)
