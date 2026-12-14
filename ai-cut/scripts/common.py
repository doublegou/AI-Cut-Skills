"""AI Cut shared local IO. Frame intervals are half-open. Times are seconds."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import subprocess
import tempfile
from fractions import Fraction
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).resolve().parent
RATE = 48000
# The renderer paints display-referred SDR RGBA. Matrix conversion is done by scale.
# The frame tags as well as the encoder options matter on FFmpeg 9.
SDR = {"color_space": "bt709", "color_range": "tv", "color_primaries": "bt709", "color_transfer": "bt709"}
SDR_FILTER = "setparams=colorspace=bt709:color_primaries=bt709:color_trc=bt709:range=tv"


def color_tags(stream):
    return {key: stream.get(key, "unknown") for key in SDR}


FF = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error"]


@lru_cache(maxsize=1)
def local_options():
    # Query the local decoder, not a filename extension table. Exclude indirect inputs.
    raw = subprocess.check_output(["ffprobe", "-hide_banner", "-demuxers"], text=True)
    skip = {
        "concat",
        "hls",
        "dash",
        "webm_dash_manifest",
        "rtsp",
        "sdp",
        "sap",
        "live_flv",
        "vapoursynth",
        "avisynth",
        "tty",
        "libopenmpt",
        "libgme",
        "bin",
        "data",
        "svg_pipe",
    }
    formats = sorted(
        x
        for line in raw.splitlines()
        if line.startswith(" D   ")
        for x in line.split()[1].split(",")
        if x not in skip
    )
    if "mov" not in formats:
        raise RuntimeError("ffprobe 未能列出本机解复用器")
    return ["-protocol_whitelist", "file", "-format_whitelist", ",".join(formats)]


# Local inputs only. No protocols, EXEs, or arbitrary playlists embedded in plans.
def input_args(path):
    p = Path(path).resolve(strict=True)
    if not p.is_file():
        raise ValueError(f"需要单个媒体文件 {p}")
    return [*local_options(), "-i", str(p)]


def probe(path, packets=False):
    args = ["ffprobe", "-v", "error", "-of", "json"]
    if packets:
        args += [
            "-read_intervals",
            "%+#121",
            "-show_packets",
            "-show_entries",
            "packet=pts_time,duration_time,stream_index",
        ]
    else:
        args += ["-show_streams", "-show_format"]
    p = subprocess.run([*args, *input_args(path)], capture_output=True, timeout=45)
    if p.returncode:
        raise ValueError(p.stderr.decode(errors="replace")[-420:].strip() or "ffprobe failed")
    return json.loads(p.stdout)


def sec(v, default=0.0):
    try:
        val = float(v)
        return val if math.isfinite(val) else default
    except (ValueError, TypeError):
        return default


def fps(v):
    try:
        return float(Fraction(str(v)))
    except (ValueError, TypeError, ZeroDivisionError):
        return 0.0


def primary(info, kind):
    return next(
        (
            x
            for x in info.get("streams", [])
            if x["codec_type"] == kind and not x.get("disposition", {}).get("attached_pic")
        ),
        None,
    )


def dur(info, stream=None):
    return sec((stream or {}).get("duration"), sec(info["format"].get("duration"), None))


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def protect(path, sources=(), suffixes=None):
    path = Path(path).absolute()
    if path.is_symlink():
        raise ValueError(f"输出为软链接 {path}")
    if suffixes and path.suffix.lower() not in suffixes:
        raise ValueError(f"输出扩展名应为 {suffixes}")
    for p in sources:
        if path.resolve() == Path(p).resolve() or (path.exists() and Path(p).exists() and path.samefile(p)):
            raise ValueError(f"输出与输入同名 {path}")
    return path


def atomic(path, data):
    p = protect(path)
    p.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.NamedTemporaryFile(dir=p.parent, delete=False) as f:
        f.write(data if isinstance(data, bytes) else data.encode("utf-8"))
    os.replace(f.name, p)


def save(path, data):
    atomic(path, json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n")


def stamp(fr, rate):
    n = round(fr * 1000 / rate)
    return f"{n // 3600000:02d}:{n // 60000 % 60:02d}:{n // 1000 % 60:02d},{n % 1000:03d}"


def srt(caps, rate):
    return "".join(
        f"{i}\n{stamp(a, rate)} --> {stamp(b, rate)}\n{c}\n\n" for i, (a, b, c) in enumerate(caps, 1)
    )


def parse_srt(path):
    def t(x):
        h, m, s, ms = map(int, re.split("[:,.]", x))
        if m > 59 or s > 59:
            raise ValueError(f"非法字幕时间 {x}")
        return h * 3600 + m * 60 + s + ms / 1000

    data = Path(path).read_text(encoding="utf-8-sig").strip()
    out = []
    if not data:
        return out
    for block in re.split(r"\n\s*\n", data):
        lines = block.strip().splitlines()
        if lines and lines[0].strip().isdigit():
            lines = lines[1:]
        stamp_re = r"(\d{2,}:\d\d:\d\d[,.]\d{3})"
        match = re.fullmatch(stamp_re + r"\s*-->\s*" + stamp_re, lines[0].strip() if lines else "")
        if not match or len(lines) < 2:
            raise ValueError(f"字幕格式错误 {block[:75]}")
        start, end = t(match[1]), t(match[2])
        if end <= start or (out and start < out[-1][1]):
            raise ValueError(f"字幕重叠或时长无效 {block[:75]}")
        out.append([start, end, "\n".join(lines[1:]).strip()])
    return out


def digest(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def shortkey(obj):
    return hashlib.sha256(
        json.dumps(obj, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()
    ).hexdigest()[:20]


def run_main(main):
    try:
        main()
    except subprocess.CalledProcessError as exc:
        details = exc.stderr or ""
        if isinstance(details, bytes):
            details = details.decode(errors="replace")
        name = Path(exc.cmd[0]).name if isinstance(exc.cmd, (tuple, list)) else "子进程"
        raise SystemExit(f"AI Cut · {name} 执行失败 ({exc.returncode}) " + str(details)[-500:].strip())
    except (
        ValueError,
        OSError,
        KeyError,
        AttributeError,
        OverflowError,
        ImportError,
        TypeError,
        IndexError,
        RuntimeError,
        subprocess.SubprocessError,
    ) as exc:
        raise SystemExit(f"AI Cut · {exc}")
