"""Estimate offset and clock drift from shared sound without altering or trusting either track."""

import argparse
import json
import math
from itertools import combinations

import numpy as np
from common import run_main
from scipy.signal import butter, fftconvolve, sosfilt
from timeline import req
from voice import pcm

SR = 8000


def speech_band(x):
    if len(x) < 16000 or not np.isfinite(x).all():
        raise ValueError("同步需要两条有效的现场声音")
    sos = butter(4, [135, 3300], fs=SR * 2, output="sos", btype="bandpass")
    filtered = sosfilt(sos, x)[::2]
    return np.asarray(filtered, dtype=np.float32)


def match(a, b, start, n, guess, margin):
    """Find the same event in reference A as at sample start in B. Reject near-ties."""
    left = max(0, start + guess - margin)
    right = min(len(a), start + guess + margin + n)
    y = b[start : start + n].astype(np.float64)
    x = a[left:right].astype(np.float64)
    if len(x) < len(y) or len(y) != n or np.std(y) < 1e-5:
        return None
    y -= np.mean(y)
    corr = fftconvolve(x, y[::-1], mode="valid")
    c = np.r_[0, np.cumsum(x * x)]
    norms = np.sqrt(np.maximum((c[n:] - c[:-n]) * (y @ y), 1e-16))
    v = np.abs(corr / norms)
    top = int(np.argmax(v))
    score = float(v[top])
    if score < 0.22:
        return None
    v[max(0, top - 360) : top + 361] = 0
    second = float(v.max())
    if score < second * 1.24 or score - second < 0.09:
        return None
    return {
        "mic_sec": round((start + n / 2) / SR, 5),
        "offset_sec": (left + top - start) / SR,
        "score": round(score, 4),
        "inverted": bool(corr[top] < 0),
    }


def solve(reference, mic, guess_sec=0.0, search_sec=4.0, points=9):
    req(
        math.isfinite(guess_sec) and 0.02 <= search_sec <= 120 and 3 <= points <= 31,
        "同步范围或采样数不合理",
    )
    a, b = speech_band(reference), speech_band(mic)
    lo = max(0, round(-guess_sec * SR))
    hi = min(len(b), len(a) - round(guess_sec * SR))
    req(hi - lo >= SR * 2, "共同录音过短，请检查偏移方向或直接对照同步事件")
    n = min(round(SR * 1.45), int((hi - lo) / 3))
    spans = np.linspace(lo, hi - n, points).astype(int)
    matched = []
    for start in spans:
        value = match(a, b, int(start), n, round(guess_sec * SR), round(search_sec * SR))
        if value:
            matched.append(value)
    data = {
        "matched": matched,
        "windows": points,
        "usable": False,
        "mic_lag": None,
        "meaning": "同一事件在相机上的时刻 = 麦克风秒数 + offset_sec。正值表示麦晚开。",
    }
    if len(matched) < 3:
        data["review"] = "共同声音不足或相关峰不唯一。用拍手、口型或明确的共同事件核对。"
        return data
    times = np.array([v["mic_sec"] for v in matched])
    lags = np.array([v["offset_sec"] for v in matched])
    slopes = [(lags[j] - lags[i]) / (times[j] - times[i]) for i, j in combinations(range(len(times)), 2)]
    slope = float(np.median(slopes))
    base = float(np.median(lags - times * slope))
    valid = np.abs(base + times * slope - lags) < 0.006
    span = np.ptp(times[valid]) if np.any(valid) else 0
    data["consistent"] = int(valid.sum())
    if valid.sum() < max(3, math.ceil(len(matched) * 0.65)) or span < 0.39 * (hi - lo) / SR:
        data["review"] = "有效标记不覆盖头尾，或中途有剪口。请分段核对。"
        return data
    drift = slope * (hi - lo) / SR
    data.update(
        offset_at_mic_zero=round(base, 6), rate_ratio=round(1 + slope, 9), drift_ms=round(drift * 1000, 3)
    )
    if abs(drift) > 0.012 or np.ptp(lags[valid]) > 0.015:
        data["review"] = "偏移随时间变化。请检查时钟漂移、重录或断点，避免整条套用固定偏移。"
        return data
    data.update(
        usable=True,
        mic_lag=round(float(np.median(lags[valid])), 6),
        review="仅为候选偏移。核听头、中、尾的共同发音后再交给 rough --mic-lag。",
    )
    return data


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("reference", help="相机或其他带有参考声的画面")
    p.add_argument("mic", help="外置麦或另一段含共同录音的素材")
    p.add_argument("--track", type=int, default=0, help="参考声在该文件的音频序号，从 0 起")
    p.add_argument("--mic-track", type=int, default=0)
    p.add_argument("--guess", type=float, default=0.0, help="大概偏移，秒。麦克风晚开为正")
    p.add_argument("--search", type=float, default=4.0, help="在预估值左右各搜几秒")
    p.add_argument("--points", type=int, default=9)
    a = p.parse_args()
    req(min(a.track, a.mic_track) >= 0, "音频序号不能为负")
    result = solve(
        pcm(a.reference, stream=a.track), pcm(a.mic, stream=a.mic_track), a.guess, a.search, a.points
    )
    print(json.dumps(result, indent=2, ensure_ascii=False))
    if not result["usable"]:
        raise SystemExit(2)


if __name__ == "__main__":
    run_main(main)
