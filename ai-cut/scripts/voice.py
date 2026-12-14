"""Local speech map. Keep transcript, actual waveform, and editorial proposals separate."""

import argparse
import os
import re
import subprocess
from difflib import SequenceMatcher
from pathlib import Path

import numpy as np
import runtime as rt
from common import (
    FF,
    digest,
    input_args,
    parse_srt,
    protect,
    read,
    run_main,
    save,
)


def pcm(path, start=0, duration=None, stream=0):
    args = [*FF, "-xerror", "-ss", str(start), *input_args(path), "-map", f"0:a:{stream}"]
    if duration:
        args += ["-t", str(duration)]
    return np.frombuffer(
        subprocess.check_output(
            [
                *args,
                "-af",
                "aresample=16000:async=1:first_pts=0",
                "-ac",
                "1",
                "-ar",
                "16000",
                "-f",
                "f32le",
                "-",
            ]
        ),
        "<f4",
    )


def spans(mask):
    edges = np.diff(np.r_[False, mask, False].astype("int8"))
    return zip(np.flatnonzero(edges == 1).tolist(), np.flatnonzero(edges == -1).tolist())


def quiet(x, offset, threshold=None):
    # Resolve sibilants and preserve room tone. Use 10 ms windows and close tiny gaps.
    power = np.sqrt(np.mean(x[: x.size // 160 * 160].reshape(-1, 160) ** 2, axis=-1))
    level = 20 * np.log10(power + 1e-9)
    nf, top = np.percentile(level, [12, 93])
    if threshold is None:
        threshold = float(np.clip(min(nf + 10, top - 19), -61, -34))
    flags = level < threshold
    for a, b in spans(~flags):
        if b - a < 3 and level[a:b].max() < threshold + 3:
            flags[a:b] = True
    result = []
    for a, b in spans(flags):
        if b - a < 20:
            continue
        result.append([round(offset + a * 0.01, 4), round(offset + b * 0.01, 4)])
    return round(threshold, 2), result, float(top)


def verify_model(model):
    p = Path(model).resolve()
    if not p.is_file():
        raise ValueError(f"找不到本地权重 {p}，可改用 --srt 或 --pauses-only")
    import whisper

    key = next((key for key, url in whisper._MODELS.items() if Path(url).name == p.name), None)
    if not key or digest(p) != whisper._MODELS[key].split("/")[-2]:
        raise ValueError("需要校验匹配的 Whisper 官方本地权重")
    return key, p


def choose_device(torch, requested):
    if requested == "auto":
        if os.environ.get("AICUT_TORCH", rt.settings().get("torch")) == "cpu":
            return "cpu"
        return "cuda" if torch.cuda.is_available() else "cpu"
    if requested == "cuda" and not torch.cuda.is_available():
        raise ValueError("CUDA 不可用，请检查显卡驱动和 PyTorch 构建，或使用 --device cpu")
    return requested


def transcribe(x, model, offset, lang, hint, device="auto"):
    key, p = verify_model(model)
    import torch
    import whisper

    torch.set_num_threads(min(6, os.cpu_count() or 4))
    device = choose_device(torch, device)
    # Load the verified file by local path. A rendering job never triggers a model download.
    # Setting alignment heads builds a CPU tensor. Move it together with the weights.
    net = whisper.load_model(str(p), device="cpu")
    net.set_alignment_heads(whisper._ALIGNMENT_HEADS[key])
    if device != "cpu":
        net.to(device)
    result = net.transcribe(
        x.copy(),
        language=lang,
        word_timestamps=True,
        condition_on_previous_text=False,
        temperature=0,
        fp16=device == "cuda",
        verbose=None,
        initial_prompt=hint or None,
    )
    lines = []
    for r in result["segments"]:
        if not r["text"].strip():
            continue
        a, b = r["start"], r["end"]
        words = [
            [
                round(offset + w["start"], 3),
                round(offset + w["end"], 3),
                w["word"],
                round(w["probability"], 3),
            ]
            for w in r["words"]
        ]
        lines.append(
            dict(
                start=round(a + offset, 3),
                end=round(b + offset, 3),
                text=r["text"].strip(),
                words=words,
                logprob=round(r["avg_logprob"], 3),
            )
        )
    return lines


def retakes(lines):
    def plain(s):
        return re.sub(r"[\W_]+", "", s.lower())

    out = []
    for i, r in enumerate(lines):
        first = plain(r["text"])
        if len(first) < 4:
            continue
        for nextline in lines[i + 1 :]:
            if nextline["start"] - r["end"] > 25:
                break
            second = plain(nextline["text"])
            if len(second) < 4:
                continue
            matcher = SequenceMatcher(None, first, second, autojunk=False)
            block = matcher.find_longest_match()
            if (
                block.size >= 5 and block.size / min(len(first), len(second)) >= 0.65
            ) or matcher.ratio() >= 0.79:
                out.append(
                    {"check": [r["id"], nextline["id"]], "same": first[block.a : block.a + block.size]}
                )
    return out


def verify_delivery(x, rows, pauses, offset, threshold):
    """Flag long merged words and acoustically similar starts left out by ASR.

    Correlation of level- and timbre-normalized short spectra after two pauses.
    Never apply the proposed cut automatically. A similar sound is not a repeated idea.
    """

    def shape(t, scale):
        a = round((t - offset) * 16000)
        if a < 0:
            return None
        n = 20 * round(440 * scale)
        y = x[a : a + n]
        if len(y) != n or np.max(abs(y)) < 10 ** ((threshold + 8) / 20):
            return None
        windows = y.reshape(20, -1)
        spec = np.abs(np.fft.rfft(windows * np.hanning(windows.shape[1]), n=544)) ** 2
        bands = np.unique(np.geomspace(4, 235, 30).astype(int))
        log = np.log(np.add.reduceat(spec, bands, axis=1)[:, :-1] + 1.0e-7)
        log -= log.mean(axis=1, keepdims=True)
        log -= log.mean(axis=0, keepdims=True)
        mag = np.linalg.norm(log)
        return (log / mag).ravel() if mag > 2.0 else None

    onsets = []
    straddles = []
    for row in rows:
        for left, right, word, score in row.get("words", []):
            count = max(1, len(re.sub(r"[\W_]+", "", word)))
            crosses = any(min(hi, right) - max(lo, left) >= 0.155 for lo, hi in pauses)
            if (right - left >= 0.63 and count <= 2 and crosses) or (right - left > 1.05 and crosses):
                row["listen"] = True
                straddles.append(dict(id=row["id"], word=word, span=[left, right]))
    out = []
    for _, t in pauses:
        root = shape(t, 1.0)
        if root is None:
            continue
        prev = [(start, v) for start, v in onsets if 0.66 <= t - start <= 12]
        if prev:
            options = [
                v
                for eps in (-0.03, 0.0, 0.03, 0.06)
                for scale in (0.80, 0.90, 1.0, 1.10, 1.20)
                if (v := shape(t + eps, scale)) is not None
            ]
            if options:
                scores = np.stack([v for _, v in prev]) @ np.stack(options).T
                for (start, _), score in zip(prev, scores.max(axis=1)):
                    if score < (0.55 if t - start < 2.5 else 0.64):
                        continue
                    lines = [row["id"] for row in rows if row["start"] <= t + 0.5 and row["end"] >= start]
                    for row in rows:
                        if row["id"] in lines:
                            row["listen"] = True
                    out.append(dict(onsets=[start, t], lines=lines, correlation=round(float(score), 3)))
        onsets = [pair for pair in onsets if t - pair[0] < 12] + [(t, root)]
    return {"possible_restart": out, "long_word_over_gap": straddles}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("source")
    p.add_argument("-o", "--out", required=True)
    p.add_argument("--start", type=float, default=0)
    p.add_argument("--length", type=float)
    p.add_argument("--track", default=0, type=int)
    p.add_argument("--language", default="zh")
    p.add_argument("--terms", default="")
    p.add_argument("--device", choices=["auto", "cpu", "cuda"], default="auto")
    p.add_argument("--threshold", type=float)
    p.add_argument("--min-pause", type=float, default=0.95)
    g = p.add_mutually_exclusive_group()
    g.add_argument("--srt")
    g.add_argument("--model")
    g.add_argument("--pauses-only", action="store_true")
    a = p.parse_args()
    out = protect(a.out, [a.source] + ([a.srt] if a.srt else []), [".json"])
    if out.exists() and read(out).get("ai_cut_voice") != 1:
        raise ValueError("拒绝覆盖非本工具的 JSON")
    if a.start < 0 or (a.length is not None and a.length <= 0) or a.track < 0:
        raise ValueError("无效起止或音轨")
    x = pcm(a.source, a.start, a.length, a.track)
    if x.size < 160 or not np.isfinite(x).all():
        raise ValueError("选区无可用声音")
    threshold, pauses, peak = quiet(x, a.start, a.threshold)
    end = a.start + x.size / 16000
    opts = []
    if a.srt:
        rows = [dict(start=i, end=j, text=t) for i, j, t in parse_srt(a.srt) if i < end and j > a.start]
        source = "srt"
    elif a.pauses_only:
        rows = []
        source = "waveform"
    else:
        model = Path(a.model) if a.model else rt.selected_model()
        rows = transcribe(x, model, a.start, a.language, a.terms, a.device)
        source = model.name
    for i, row in enumerate(rows):
        row["id"] = f"v{i + 1:04d}"
        if not a.srt:
            words = row["words"]
            if row["logprob"] < -0.65 or any(w[-1] < 0.30 for w in words):
                row["listen"] = True
    for i, (lo, hi) in enumerate(pauses):
        if hi - lo < max(0.6, a.min_pause) or peak < threshold + 6:
            continue
        trim = [round(lo + 0.22, 4), round(hi - 0.23, 4)]
        if lo <= a.start + 0.06 or hi > end - 0.06:
            continue
        overlap = [
            r["id"]
            for r in rows
            if any(
                b > trim[0] and aa < trim[1] for aa, b, *_ in (r.get("words") or [[r["start"], r["end"]]])
            )
        ]
        opts.append({"id": f"p{i + 1:04d}", "proposed_remove_sec": trim, "transcript_overlap": overlap})
    audit = verify_delivery(x, rows, pauses, a.start, threshold)
    save(
        out,
        {
            "ai_cut_voice": 1,
            **audit,
            "path": str(Path(a.source).resolve()),
            "track": a.track,
            "range_sec": [a.start, end],
            "method": source,
            "threshold_db": threshold,
            "quiet_sec": pauses,
            "lines": rows,
            "possible_retake": retakes(rows),
            "pause_candidates": opts,
            "notice": "源时间秒。核听前不得把自动转写当作定稿。停顿可能包含演示、呼吸、重音。",
        },
    )
    print(
        f"{source} · {len(rows)} 句，{len(opts)} 个停顿候选，{len(retakes(rows))} 组转写近似，{len(audit['possible_restart'])} 组起音相似。{out}"
    )


if __name__ == "__main__":
    run_main(main)
