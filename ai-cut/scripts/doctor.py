"""Check tools relevant to this job without auto-installing or running project code."""

import argparse
import importlib.metadata as packages
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import runtime as rt
from common import (
    FF,
    HERE,
    SDR,
    SDR_FILTER,
    color_tags,
    input_args,
    primary,
    probe,
    read,
    run_main,
)


def attempt(cmd, timeout=30):
    try:
        p = subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace", timeout=timeout)
        return p.returncode == 0, (p.stdout if not p.returncode else p.stderr).strip()
    except (OSError, subprocess.SubprocessError) as e:
        return False, str(e)


def remotion(root):
    versions = {}
    nm = root / "node_modules"
    for name in [
        "react",
        "react-dom",
        "remotion",
        "@remotion/cli",
        "@remotion/renderer",
        "@remotion/bundler",
        "three",
    ]:
        path = nm / name / "package.json"
        versions[name] = read(path).get("version") if path.is_file() else None
    browser = rt.browser(root)
    ok, node = attempt(["node", "--version"])
    ok = bool(
        ok
        and browser
        and all(versions.values())
        and len(set(list(versions.values())[2:-1])) == 1
        and versions["react"] == versions["react-dom"]
        and rt.cli(root).is_file()
    )
    return ok, {
        "root": str(root),
        "versions": versions,
        "node": node,
        "localBrowser": browser,
        "cli": str(rt.cli(root)),
    }


def test_frame(name, tmp):
    # Use trusted, packaged fixtures only. Never run third-party project configs here.
    out = tmp / (name + ".png")
    if name == "remotion":
        args = [HERE / "motion.py", rt.SKILL / "assets/check.jsx", "Signal", "--still", "6"]
    else:
        args = [HERE / "blender.py", rt.SKILL / "assets/check_blender.py", "--still", "1",
                "--size", "192x108", "--samples", "2"]
    cmd = [sys.executable, "-B", *args, "-o", out]
    options = ("auto", "cpu") if name == "blender" else (None,)
    reason = None
    for device in options:
        out.unlink(missing_ok=True)
        flags = ["--device", device] if device else []
        ok, msg = attempt([*cmd, *flags], 300)
        if ok and out.is_file():
            raw = subprocess.check_output([*FF, *input_args(out), "-pix_fmt", "rgb24", "-f", "rawvideo", "-"])
            i = (54 * 192 + 96) * 3
            good = (len(raw) == 192 * 108 * 3 and raw[0] < 45 and raw[i] > 220
                    and raw[i+1] < 150 and raw[-3] < 45)
            if good:
                engine = next((v for v in msg.splitlines() if "AI Cut Cycles device =" in v), "Three.js WebGL")
                result = {"still": engine + " 192×108 像素核对通过"}
                if reason:
                    result.update(fallback="cpu", previousFailure=reason)
                return True, result
            msg = "画幅或像素与预期不符"
        error = msg[-700:] or "没有输出检查帧"
        if device == "auto":
            reason = error
    return False, {"still": error, **({"previousFailure": reason} if reason else {})}


def speech_smoke(path):
    # Keep Torch memory and warnings out of the parent JSON report.
    program = """import sys
sys.path.insert(0, sys.argv[1])
import numpy as np, torch, voice
device = voice.choose_device(torch, sys.argv[3])
voice.transcribe(np.zeros(16000, dtype=np.float32), sys.argv[2], 0, 'zh', '', device)
print(device)"""
    backend = os.getenv("AICUT_TORCH", rt.settings().get("torch", "auto"))
    device = {"cpu": "cpu", "cu132": "cuda"}.get(backend, "auto")
    ok, result = attempt([sys.executable, "-B", "-c", program, HERE, path, device], 300)
    return ok, {"model": path.name, "verified": ok, "inference": result[-500:]}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--need", nargs="+", choices=["asr", "edit", "qc", "metal", "remotion", "blender"], default=None)
    p.add_argument("--project", type=Path, default=rt.MOTION)
    p.add_argument("--target", type=Path, default=Path.cwd())
    p.add_argument("--model", type=Path, help="核验指定的本地 Whisper 权重")
    p.add_argument("--smoke", action="store_true", help="短编码/解码及字形测试，Metal 可用时做一帧设备验证")
    p.add_argument("--progress", action="store_true", help="将实际检查阶段写入标准错误，标准输出仍为 JSON")
    a = p.parse_args()

    def progress(label):
        if a.progress:
            print("  正在检查 " + label, file=sys.stderr, flush=True)

    config = rt.settings()
    if a.need is None:
        a.need = config.get("verified") or ["edit", "qc", "asr", "remotion", "blender"]
    checks = {}

    def record(k, ok, detail):
        checks[k] = {"ok": bool(ok), "detail": detail}

    record(
        "python", sys.version_info >= (3, 11), [sys.executable, sys.version.split()[0], platform.machine()]
    )
    here = a.target.resolve()
    while not here.exists() and here != here.parent:
        here = here.parent
    record(
        "target",
        here.is_dir() and os.access(here, os.W_OK),
        [str(here), f"{shutil.disk_usage(here).free / 2**30:.1f} GiB free"],
    )
    for tool in ("ffmpeg", "ffprobe"):
        ok, out = attempt([tool, "-version"])
        record(tool, ok, out.splitlines()[0] if out else "")
    filters = attempt(["ffmpeg", "-hide_banner", "-filters"])[1]
    encoders = attempt(["ffmpeg", "-hide_banner", "-encoders"])[1]
    bsfs = attempt(["ffmpeg", "-hide_banner", "-bsfs"])[1]
    need = [k for k in ["libx264", "aac", "png"] if k not in encoders.split()] + [
        k
        for k in ["scale", "fps", "settb", "setpts", "setparams", "aresample", "drawbox", "select", "crop"]
        if k not in filters.split()
    ]
    if "setts" not in bsfs.split():
        need.append("setts")
    record("encode", not need, need or "H.264 / AAC")
    missing = [s for s in ("blackdetect", "ebur128", "freezedetect", "silencedetect") if s not in filters]
    record("qc", not missing, missing or "视频检测 / EBU R128")
    libs = {}
    for name in ["numpy", "scipy", "pillow", "skia-python", "soundfile", "pyyaml", "openai-whisper", "torch"]:
        try:
            libs[name] = packages.version(name)
        except packages.PackageNotFoundError:
            libs[name] = None
    record("edit", all(list(libs.values())[:6]), libs)
    if not libs["numpy"]:
        record("qc", False, "缺少 numpy")
    files = [a.model or rt.selected_model()]
    model = [p.name for p in files if p.is_file() and p.stat().st_size > 10000000]
    record(
        "asr",
        libs["openai-whisper"] and libs["torch"] and model,
        model or "使用外部 SRT 或 --model 指定校验通过的本地权重",
    )
    record(
        "metal",
        rt.metal_available() and "prores_ks" in encoders.split(),
        "macOS + Metal + clang++ + prores_ks",
    )
    try:
        ok, details = remotion(a.project.resolve())
    except (AttributeError, ValueError, TypeError, OSError) as err:
        ok, details = False, {"root": str(a.project), "error": str(err)[:300]}
    record("remotion", ok, details)
    binary = rt.blender()
    info = rt.capture([binary, "--version"]) if binary else ""
    record("blender", bool(info), {"exe": binary, "version": info.splitlines()[0] if info else None})
    if a.smoke:
        with tempfile.TemporaryDirectory() as td:
            if "asr" in a.need and checks["asr"]["ok"]:
                progress("Whisper 权重与本地推理")
                record("asr", *speech_smoke(files[0]))
            for name in ("remotion", "blender"):
                if name not in a.need or not checks[name]["ok"]:
                    continue
                try:
                    if name == "remotion" and a.project.resolve() != rt.MOTION.resolve():
                        raise ValueError("外部项目只检查版本，不运行外部代码")
                    progress("Remotion 和 Three.js WebGL" if name == "remotion" else "Blender Cycles，首次编译可能较慢")
                    ok, details = test_frame(name, Path(td))
                except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as err:
                    ok, details = False, {"still": str(err)}
                record(name, ok, {**checks[name]["detail"], **details})
            progress("声画编码、解码、响度与中文字体")
            f = Path(td) / "smoke.mp4"
            ok, msg = attempt(
                [
                    *FF,
                    "-f",
                    "lavfi",
                    "-i",
                    "color=size=320x180:rate=30:duration=0.6",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=frequency=510:sample_rate=48000",
                    "-ac",
                    "2",
                    "-t",
                    "0.6",
                    "-vf",
                    "format=yuv420p," + SDR_FILTER,
                    "-c:v",
                    "libx264",
                    "-c:a",
                    "aac",
                    str(f),
                ]
            )
            if ok:
                try:
                    ok, msg = attempt([*FF, "-xerror", *input_args(f), "-f", "null", "-"])
                    if ok:
                        tags = color_tags(primary(probe(f), "video"))
                        ok, msg = tags == SDR, {"format": "H.264 / AAC", "tags": tags}
                except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as err:
                    ok, msg = False, str(err)[-400:]
            if checks["encode"]["ok"]:
                record("encode", ok, msg or checks["encode"]["detail"])
            if "qc" in a.need and checks["qc"]["ok"] and (not f.is_file() or not ok):
                record("qc", False, "编解码测试未通过，无法验证响度与黑场检测")
            if "qc" in a.need and checks["qc"]["ok"] and f.is_file():
                try:
                    from qc import ff_metrics

                    m = ff_metrics(f, True, 0.25)
                    measured = all(
                        m.get(k) is not None for k in ("integrated_lufs", "true_peak_dbtp")
                    ) and bool(m["black_at"])
                    record(
                        "qc",
                        measured,
                        {
                            "test_lufs": m["integrated_lufs"],
                            "test_true_peak": m["true_peak_dbtp"],
                            "black": m["black_at"],
                        },
                    )
                except (OSError, ImportError, RuntimeError, ValueError, subprocess.SubprocessError) as err:
                    record("qc", False, str(err)[-400:])
            if checks["edit"]["ok"]:
                ok, msg = attempt(
                    [
                        sys.executable,
                        "-B",
                        "-c",
                        "import sys;sys.path.insert(0,sys.argv[1]);import numpy,scipy.signal,PIL,soundfile,skia,yaml;"
                        "from visual import font;f=font(None,36,400).getTypeface();"
                        "assert f.unicharToGlyph(ord('剪'));print(f.getFamilyName())",
                        HERE,
                    ]
                )
                record("font", ok, msg[-300:])
            if "metal" in a.need and checks["metal"]["ok"] and (HERE / "metal.py").exists():
                progress("Metal 原生着色器")
                ok, msg = attempt([sys.executable, "-B", str(HERE / "metal.py"), "--test"])
                record("metal", ok, msg[-400:])
    required = {"python", "ffmpeg", "ffprobe", "target", *a.need}
    if "edit" in required:
        required.add("encode")
        if "font" in checks:
            required.add("font")
    bad = sorted(k for k in required if not checks[k]["ok"])
    print(json.dumps({"requiredIssues": bad, "home": str(rt.HOME), "tools": checks}, ensure_ascii=False, indent=2))
    if bad:
        raise SystemExit(1)


if __name__ == "__main__":
    run_main(main)
