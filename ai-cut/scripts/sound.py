"""Sample-locked stereo mix with optional source stems, never an automatic score."""

import math
import subprocess

import numpy as np
import soundfile as sf
from common import FF, RATE, input_args
from scipy.signal import butter, sosfilt
from timeline import interval, req


def amplitude(level):
    return 10.0 ** (level / 20.0)


def decibels(v):
    return round(20 * math.log10(max(1.0e-8, float(v))), 3)


def metrics(x):
    return dict(
        peak_dBFS=decibels(np.max(np.abs(x))), rms_dBFS=decibels(np.sqrt(np.mean(x * x, dtype=np.float64)))
    )


def cue(name, n):
    # A short tactile vocabulary. Deterministic between revisions, pitch unrelated to voice.
    n = min(n, int(RATE * 1.6))
    t = np.arange(n) / RATE
    rng = np.random.default_rng(268)
    pi2 = 2 * np.pi
    noise = rng.standard_normal(n)

    def band(lo, hi):
        return sosfilt(butter(2, [lo, hi], fs=RATE, btype="band", output="sos"), noise)

    def bell(hz, sec, off=0):
        a = np.maximum(0, t - off)
        return np.sin(pi2 * hz * a) * np.exp(-a / sec) * (1 - np.exp(-a / 0.0012))

    if name == "air":
        x = (band(170, 900) + 0.11 * band(900, 5800)) * np.exp(-(((t - 0.18) / 0.09) ** 2))
    elif name == "focus":
        x = (
            0.8 * bell(393, 0.066)
            + 0.3 * bell(590, 0.098, 0.007)
            + 0.2 * bell(1184, 0.04)
            + band(1100, 4600) * np.exp(-t / 0.018) * 0.21
        )
    elif name == "glass":
        x = (
            bell(880, 0.35)
            + 0.26 * bell(1318.51, 0.24)
            + 0.12 * bell(2376, 0.09)
            + 0.47 * bell(442, 0.38, 0.03)
        )
    elif name == "detent":
        x = (0.5 * band(450, 6500) + 0.25 * bell(330, 0.028)) * np.exp(-t / 0.011) + 0.19 * bell(
            1180, 0.018, 0.008
        )
    elif name == "paper":
        x = (band(260, 5500) * 0.48 + band(500, 1450)) * np.clip(t / 0.1, 0, 1) ** 0.7 * np.exp(-t / 0.044)
    elif name == "sub":
        x = np.sin(pi2 * (54 * t + (1.0 - np.exp(-43 * t)) * 1.5)) * np.exp(-t / 0.153) * (
            1 - np.exp(-t / 0.01)
        ) + 0.09 * bell(120, 0.13)
    elif name == "lock":
        x = (
            bell(155, 0.072)
            + 0.35 * bell(760, 0.025)
            + 0.69 * bell(290, 0.063, 0.046)
            + 0.38 * band(100, 6100) * np.exp(-t / 0.023)
        )
    else:
        raise ValueError("未知合成音 " + name)
    return np.array(x / max(1.0e-6, np.abs(x).max()), dtype=np.float32)


def decode(path, stream, start, n):
    args = [
        *FF,
        "-xerror",
        "-ss",
        f"{start:.10f}",
        *input_args(path),
        "-map",
        f"0:a:{stream}",
        "-vn",
        "-sn",
        "-dn",
        "-t",
        f"{n / RATE:.10f}",
        "-af",
        f"aresample={RATE}:async=1:first_pts=0",
        "-ar",
        str(RATE),
        "-ac",
        "2",
        "-f",
        "f32le",
        "-",
    ]
    x = np.frombuffer(subprocess.check_output(args), "<f4").reshape(-1, 2)
    req(len(x) and np.isfinite(x).all(), "未能取得有效音频 " + str(path))
    if len(x) < n:
        req(n - len(x) <= 2000, f"{path} 声音不足 {(n - len(x)) / RATE:.3f}s")
        return np.pad(x, ((0, n - len(x)), (0, 0)))
    return x[:n].copy()


def shape(x, db, pan, fi, fo):
    n = len(x)
    for side, duration in [(x, fi), (x[::-1], fo)]:
        length = min(int(round(RATE * duration)), n)
        if length:
            a = np.linspace(0, 0.5 * np.pi, length, dtype=np.float32)
            side[:length] *= np.sin(a[:, None]) ** 2
    x *= amplitude(db)
    if pan:
        x[:, int(pan < 0)] *= math.cos(abs(pan) * math.pi * 0.5)
    return x


def ride(x, keys, unit):
    """Relative dB values at local frame boundaries, eased at audio sample resolution."""
    for i, (frame, db) in enumerate(keys):
        lo = frame * unit
        if lo >= len(x):
            break
        if i + 1 == len(keys):
            x[lo:] *= amplitude(db)
            break
        right, end = keys[i + 1]
        hi = right * unit
        if end == db:
            x[lo:hi] *= amplitude(db)
            continue
        for a in range(lo, min(hi, len(x)), RATE * 10):
            b = min(a + RATE * 10, hi, len(x))
            t = (np.arange(a, b, dtype=np.float64) - lo) / (hi - lo)
            level = db + (end - db) * t * t * (3 - 2 * t)
            x[a:b] *= np.exp(level * math.log(10) / 20)[:, None]
    return x


def voice_review(voice, master):
    """Find sustained competition or mono cancellation. Energy is not intelligibility."""
    hop = RATE // 10
    size = (len(voice) // hop) * hop
    summary = dict(band_hz=[120, 5800], window_ms=200, step_ms=100, competition=[], mono_loss=[])
    if size < 4 * hop:
        return summary
    band = butter(2, summary["band_hz"], btype="bandpass", fs=RATE, output="sos")
    state = np.zeros((len(band), 2, 4))
    power = []
    for start in range(0, size, hop * 100):
        end = min(start + hop * 100, size)
        v = voice[start:end]
        y, state = sosfilt(band, np.hstack([v, master[start:end] - v]), axis=0, zi=state)
        stereo = y[:, :2]
        mono = stereo.mean(axis=1)
        other = y[:, 2:]
        z = np.column_stack([(stereo**2).mean(1), mono**2, (other**2).mean(1)])
        power.append(z.reshape(-1, hop, 3).mean(1))
    p = np.vstack(power)
    main, mono, others = (10 * np.log10(np.maximum((p[1:] + p[:-1]) / 2, 1e-14))).T
    active = main > max(-55, float(np.percentile(main, 90)) - 23)
    for label, score, limit in [("competition", main - others, 4), ("mono_loss", mono - main, -10)]:
        risky = active & (score < limit)
        groups = np.flatnonzero(np.diff(np.r_[False, risky, False].astype("int8"))).reshape(-1, 2)
        for begin, end in groups:
            if end - begin >= 3:
                summary[label].append(
                    dict(
                        start_sec=int(begin) / 10,
                        end_sec=(int(end) + 1) / 10,
                        min_db=round(float(score[begin:end].min()), 2),
                    )
                )
    return summary


def mix(t, folder, stems=False):
    # Track-local memmaps bound peak RAM on long narrations.
    rate = t["fps"]
    unit = RATE // rate
    N = unit * sum(s["n"] for s in t["scenes"])

    def blank(tag):
        return np.memmap(folder / ("." + tag + ".f32"), dtype="<f4", mode="w+", shape=(N, 2))

    tracks = {}
    master = blank("master")
    head = 0
    for s in t["scenes"]:
        for row in s.get("sound", []):
            a, b = interval(row, s["n"])
            n = (b - a) * unit
            role = row["role"]
            start = head + a * unit
            if role not in tracks:
                tracks[role] = blank(role)
            if "cue" in row:
                src = cue(row["cue"], n)
                x = np.repeat(src[:, None], 2, axis=1)
                db = row.get("db", -25)
            else:
                x = decode(t["media"][row["src"]]["path"], row.get("stream", 0), row.get("in", 0), n)
                db = row.get("db", 0)
            x = shape(x, db, row.get("pan", 0), row.get("fadeIn", 0.004), row.get("fadeOut", 0.005))
            if "gainKeys" in row:
                ride(x, row["gainKeys"], unit)
            tracks[role][start : start + len(x)] += x
        head += s["n"] * unit
    report = {"samples": N, "rate": RATE, "channels": 2, "stems": {}}
    for k, v in tracks.items():
        master += v
        report["stems"][k] = metrics(v)
    if "voice" in tracks:
        report["voice_review"] = voice_review(tracks["voice"], master)
    peak = np.max(np.abs(master))
    gain = min(1.0, amplitude(-1.8) / max(float(peak), 1.0e-8))
    report["safety_trim_db"] = decibels(gain)
    master *= gain
    report["mix"] = metrics(master)
    sf.write(folder / "master.wav", master, RATE, subtype="PCM_24")
    if stems:
        for role, v in tracks.items():
            # Stems share master trim, floating point to preserve peaks on their own.
            v *= gain
            sf.write(folder / (role + ".wav"), v, RATE, subtype="FLOAT")
    return report
