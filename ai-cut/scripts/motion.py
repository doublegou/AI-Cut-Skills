"""Render one trusted, self-contained Remotion entry using AI Cut's pinned modules."""
import argparse
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import runtime as rt
from common import primary, probe, protect, run_main


def render(entry, composition, out, still=None, public=None):
    entry = Path(entry).resolve(strict=True)
    if not entry.is_file() or entry.suffix.lower() not in (".jsx", ".tsx", ".js", ".ts"):
        raise ValueError("需要包含 registerRoot 的单文件 JSX 或 TSX")
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9-]*", composition):
        raise ValueError("合成 ID 无效")
    if still is not None and still < 0:
        raise ValueError("试帧编号从 0 开始")
    out = protect(out, [entry], [".png"] if still is not None else [".mov", ".mp4"])
    if out.exists():
        raise ValueError("输出已存在，请换文件名")
    browser = rt.browser()
    if not (browser and rt.cli().is_file()):
        raise ValueError("请运行 cut setup 配置本地 Remotion 和浏览器")
    opts = ["--browser-executable=" + browser, "--log=error"]
    if public:
        public = Path(public).resolve(strict=True)
        if not public.is_dir() or out.is_relative_to(public):
            raise ValueError("请指定独立的公开素材目录，输出放在该目录之外")
        opts += ["--public-dir=" + str(public)]
    if still is not None:
        opts += ["--frame=" + str(still)]
    else:
        opts += ["--concurrency=1", "--color-space=bt709", "--muted"]
        if out.suffix.lower() == ".mov":
            opts += ["--codec=prores", "--prores-profile=4444", "--image-format=png",
                     "--pixel-format=yuva444p10le"]
        else:
            opts += ["--codec=h264", "--crf=14"]
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=rt.MOTION, prefix="shot-") as src, \
            tempfile.TemporaryDirectory(dir=out.parent) as dst:
        # The file is staged below node_modules' parent. No package.json, config or other
        # project code is pulled in from the source folder. Keep the private entry ephemeral.
        tmp = Path(src) / ("entry" + entry.suffix)
        shutil.copyfile(entry, tmp)
        result = Path(dst) / ("shot" + out.suffix)
        cmd = ["node", rt.cli(), "still" if still is not None else "render", tmp, composition, result, *opts]
        subprocess.run(cmd, check=True, cwd=rt.MOTION)
        video = primary(probe(result), "video")
        if not video or (still is None and int(video.get("nb_frames", 0)) <= 0):
            raise ValueError("Remotion 未输出可用帧")
        result.rename(out)
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("entry")
    p.add_argument("composition")
    p.add_argument("-o", "--out", required=True)
    p.add_argument("--still", type=int, help="试渲帧号，从 0 开始。PNG")
    p.add_argument("--public", help="仅含本镜所需授权素材的本地目录")
    args = p.parse_args()
    print(render(args.entry, args.composition, args.out, args.still, args.public))


if __name__ == "__main__":
    run_main(main)
