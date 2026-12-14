"""Render a reviewed .blend or a trusted bpy script as a still, SDR movie or alpha layer."""
import argparse
import json
import os
import sys
import subprocess
import tempfile
from pathlib import Path

import runtime as rt
from common import FF, HERE, SDR_FILTER, primary, probe, protect, run_main


def render(source, out, width, height, fps, count, first=1, still=None, samples=32, device="auto"):
    exe = rt.blender()
    if not exe:
        raise ValueError("未找到 Blender，请先用 cut setup --blender install 或设置 AICUT_BLENDER")
    path = Path(source).resolve(strict=True)
    if not path.is_file() or path.suffix.lower() not in (".blend", ".py"):
        raise ValueError("需要已检查的 .blend 文件或可信的 Blender Python 脚本")
    if not (16 <= width <= 8192 and 16 <= height <= 8192 and width % 2 == height % 2 == 0
            and 1 <= fps <= 240 and 1 <= count <= 100000 and 1 <= samples <= 4096 and first >= 0
            and (still is None or first <= still < first + count)):
        raise ValueError("尺寸需为偶数，请核对帧号、总帧数、帧率及采样数")
    dest = protect(out, [path], [".png"] if still is not None else [".mov", ".mp4"])
    if dest.exists():
        raise ValueError("输出已存在，请换文件名")
    dest.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as d:
        folder = Path(d)
        alpha = dest.suffix.lower() == ".mov"
        options = dict(width=width, height=height, fps=fps, count=count, first=first, still=still,
                       samples=samples, device=device, folder=str(folder), alpha=alpha)
        cmd = [exe, "--background", "--factory-startup", "--disable-autoexec", "--python-exit-code", "1"]
        cmd += ["--python", path] if path.suffix.lower() == ".py" else [path]
        cmd += ["--python", HERE / "blender_driver.py", "--", json.dumps(options, ensure_ascii=False)]
        env = os.environ.copy()
        if sys.platform == "darwin" and device in ("auto", "metal"):
            # Cycles 4.5 can abort inside NSURL when accessing a Metal shader archive.
            # Keep Metal enabled and only bypass this cache inside the child process.
            env.setdefault("CYCLES_METAL_DISABLE_BINARY_ARCHIVES", "1")
        subprocess.run(cmd, cwd=folder, check=True, env=env)
        if still is not None:
            result = folder / "still.png"
        else:
            result = folder / ("clip" + dest.suffix)
            encoding = (["-c:v", "prores_ks", "-profile:v", "4", "-pix_fmt", "yuva444p10le"] if alpha else
                        ["-c:v", "libx264", "-crf", "14", "-pix_fmt", "yuv420p"])
            subprocess.run([*FF, "-xerror", "-framerate", str(fps), "-start_number", str(first),
                            "-i", "frame%06d.png", "-frames:v", str(count),
                            "-vf", "scale=out_color_matrix=bt709:out_range=tv," + SDR_FILTER,
                            *encoding, "-colorspace", "bt709", "-color_trc", "bt709",
                            "-color_primaries", "bt709", result], check=True, cwd=folder)
        video = primary(probe(result), "video")
        if not video or (video["width"], video["height"]) != (width, height):
            raise ValueError("Blender 输出尺寸不符")
        if still is None and int(video.get("nb_frames", 0)) != count:
            raise ValueError("Blender 输出帧数不符")
        result.rename(dest)
    return dest


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("source", help="已检查的 .blend 或可信 bpy 脚本")
    p.add_argument("-o", "--out", required=True)
    p.add_argument("--size", default="1920x1080")
    p.add_argument("--fps", type=int, default=30)
    p.add_argument("--frames", type=int, default=90)
    p.add_argument("--first", type=int, default=1)
    p.add_argument("--still", type=int, help="Blender 试帧编号，默认首帧为 1")
    p.add_argument("--samples", type=int, default=32)
    default = "cpu" if rt.settings().get("blender_device") == "cpu" else "auto"
    p.add_argument("--device", choices=["auto", "cpu", "metal", "cuda", "optix", "hip", "oneapi"], default=default)
    a = p.parse_args()
    width, height = map(int, a.size.split("x"))
    print(render(a.source, a.out, width, height, a.fps, a.frames, a.first, a.still, a.samples, a.device))


if __name__ == "__main__":
    run_main(main)
