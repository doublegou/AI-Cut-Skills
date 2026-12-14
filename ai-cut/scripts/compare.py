"""Check bounded revisions against a prior render manifest."""

import argparse
import hashlib
import json
import subprocess
from itertools import zip_longest
from pathlib import Path

from common import FF, digest, input_args, read, run_main, srt


def packet_key(movie, stream):
    # The bitstream, decoding setup and packet schedule must match, not just the chosen takes.
    key = hashlib.sha256()
    packet = False
    cmd = [
        *FF,
        "-xerror",
        "-copyts",
        *input_args(movie),
        "-map",
        stream,
        "-c",
        "copy",
        "-f",
        "framehash",
        "-hash",
        "sha256",
        "-",
    ]
    with subprocess.Popen(cmd, stdout=subprocess.PIPE) as job:
        with job.stdout as src:
            for row in src:
                if row.startswith(b"#software:"):
                    continue
                packet |= not row.startswith(b"#")
                key.update(row)
        if job.wait() or not packet:
            raise ValueError("读取成片轨道失败 " + str(movie))
    return key.hexdigest()


def decoded_shots(movie, report):
    """Hash the delivered YUV pixels in display order, including burned type and encoding changes."""
    rows = subprocess.check_output(
        [
            *FF,
            "-xerror",
            *input_args(movie),
            "-map",
            "0:V:0",
            "-fps_mode",
            "passthrough",
            "-c:v",
            "rawvideo",
            "-threads:v",
            "1",
            "-f",
            "framehash",
            "-hash",
            "sha256",
            "-",
        ]
    ).splitlines()
    width, height = report["size"]
    if f"#dimensions 0: {width}x{height}".encode() not in rows:
        raise ValueError("成片尺寸与清单不符 " + str(movie))
    keys = [line.split(b",")[5].strip() for line in rows if line and not line.startswith(b"#")]
    at = 0
    shots = {}
    for shot in report["cuts"]:
        stop = shot["end"]
        if shot["start"] != at or not isinstance(stop, int) or not at < stop <= len(keys):
            raise ValueError("镜头区间与成片不符 " + str(shot["id"]))
        shots[shot["id"]] = (at, keys[at:stop])
        at = stop
    if not at or at != report["frames"] or at != len(keys):
        raise ValueError("解码帧数与清单不符 " + str(movie))
    return shots


def frame_changes(before, after):
    """Compare by stable shot and local frame so removal does not flag every following shot."""
    changes = {}
    identical = []
    for name in dict.fromkeys([*before, *after]):
        left, a = before.get(name, (None, []))
        right, b = after.get(name, (None, []))
        if a == b:
            identical.append(name)
            continue
        ranges = []
        for i, (x, y) in enumerate(zip_longest(a, b)):
            if x == y:
                continue
            if ranges and ranges[-1][1] == i:
                ranges[-1][1] = i + 1
            else:
                ranges.append([i, i + 1])
        changes[name] = dict(
            before=None if left is None else [left, left + len(a)],
            after=None if right is None else [right, right + len(b)],
            different_frames=sum(j - i for i, j in ranges),
            local_ranges=ranges,
        )
    return dict(identical=identical, changed=changes)


def fingerprints(report, path, film, locks):
    if film:
        movie = Path(film)
    else:
        basename = report["output"]
        if Path(basename).name != basename:
            raise ValueError("清单中的成片名称不是本地文件名")
        movie = Path(path).parent / basename
    if not movie.is_file() or digest(movie) != report["sha256"]:
        raise ValueError(f"无法核对成片版本 {movie}，请指定与清单对应的 --movies")
    values = {}
    for k in locks:
        if k == "frames":
            values[k] = decoded_shots(movie, report)
        elif k == "subs":
            subs = movie.with_suffix(".srt")
            actual = subs.read_bytes()
            if actual != srt(report["captions"], report["fps"]).encode():
                raise ValueError("字幕附件与清单不一致 " + str(subs))
            values[k] = [
                report["burned"],
                report.get("srt_only_frames", []) if report["burned"] else [],
                hashlib.sha256(actual).hexdigest(),
            ]
        else:
            values[k] = packet_key(movie, "0:a:0" if k == "audio" else "0:V:0")
    return values


def changed_order(first, second, exclude):
    # Ripple edits can move every later cut. Compare ranks among the protected shots only.
    common = (first.keys() & second.keys()) - set(exclude)
    before = [s for s in first if s in common]
    after = [s for s in second if s in common]
    return [x for x, y in zip(before, after, strict=True) if x != y]


def compare(a, b, allowed=None, lock_times=False):
    if a.get("ai_cut_report") != 1 or b.get("ai_cut_report") != 1:
        raise ValueError("输入应为两次 render 的 .cut.json")
    first, second = [{s["id"]: s for s in u["cuts"]} for u in (a, b)]
    if any(len(q["cuts"]) != len(by_id) for q, by_id in ((a, first), (b, second))):
        raise ValueError("清单镜头 ID 重复")
    for q in allowed or []:
        if q not in first and q not in second:
            raise ValueError("未知变更项 " + q)
    differences = {}
    retimed = []
    if (a["size"], a["fps"]) != (b["size"], b["fps"]):
        differences["*format"] = ["format"]
    for name in dict.fromkeys([*first, *second]):
        s = first.get(name)
        d = second.get(name)
        if not d:
            differences[name] = ["removed"]
            continue
        if not s:
            differences[name] = ["added"]
            continue
        if s["start"] != d["start"]:
            retimed.append(name)
        diff = [k for k in ["picture", "audio", "subs", "encoded_sha256", "checks"] if d[k] != s[k]]
        if d["end"] - d["start"] != s["end"] - s["start"]:
            diff.append("duration")
        if diff:
            differences[name] = diff
    if abs(a["audio"]["safety_trim_db"] - b["audio"]["safety_trim_db"]) > 0.001:
        differences["*master"] = ["trim"]
    changed = set(differences)
    if lock_times:
        changed.update(retimed)
    unexpected = []
    if lock_times and allowed is None:
        unexpected = sorted(retimed)
    if allowed is not None:
        changed.update(changed_order(first, second, allowed))
        unexpected = sorted(changed - set(allowed))
    return dict(
        delta_frames=b["frames"] - a["frames"],
        changed=differences,
        moved=retimed,
        reordered=changed_order(first, second, ()),
        unexpected=unexpected,
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("before")
    p.add_argument("after")
    p.add_argument("--allow", nargs="*", help="只允许这些镜头变化，空列表要求全不变")
    p.add_argument("--lock-times", action="store_true", help="锁住允许列表以外的镜头起点")
    p.add_argument(
        "--frame-diff", action="store_true", help="解码两条成片，按镜头列出实际像素不同的局部帧区间"
    )
    p.add_argument(
        "--lock-audio", action="store_true", help="复查实际编码音轨与包时间戳，即使在可改镜头内也要相同"
    )
    p.add_argument("--lock-picture", action="store_true", help="复查实际编码画面与包时间戳")
    p.add_argument("--lock-subs", action="store_true", help="复查字幕附件内容、时间及烧录开关")
    p.add_argument(
        "--movies", nargs=2, metavar=("BEFORE", "AFTER"), help="两个对应的成片路径，默认在各清单同目录"
    )
    a = p.parse_args()
    old, new = read(a.before), read(a.after)
    diff = compare(old, new, a.allow, a.lock_times)
    locks = [k for k in ("audio", "picture", "subs") if getattr(a, "lock_" + k)]
    requested = locks + (["frames"] if a.frame_diff else [])
    if requested:
        before, after = a.movies or (None, None)
        left = fingerprints(old, a.before, before, requested)
        right = fingerprints(new, a.after, after, requested)
        if a.frame_diff:
            decoded = frame_changes(left["frames"], right["frames"])
            diff["frame_diff"] = decoded
            if a.allow is not None:
                extra = set(decoded["changed"]) - set(a.allow)
                diff["unexpected"] = sorted(extra.union(diff["unexpected"]))
        if locks:
            diff["locked_tracks"] = {k: left[k] == right[k] for k in locks}
            diff["unexpected"].extend("*" + k for k in locks if left[k] != right[k])
    elif a.movies:
        raise ValueError("--movies 需指定要锁定的轨道或 --frame-diff")
    print(json.dumps(diff, ensure_ascii=False, indent=2))
    if diff["unexpected"]:
        raise SystemExit(2)


if __name__ == "__main__":
    run_main(main)
