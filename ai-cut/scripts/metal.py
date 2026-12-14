"""Offline rendering of an original local Metal shot. No arbitrary shell hooks."""

import argparse
import subprocess
import sys
import tempfile
from pathlib import Path

from common import (
    FF,
    HERE,
    SDR,
    SDR_FILTER,
    color_tags,
    input_args,
    primary,
    probe,
    protect,
    run_main,
)


def run(shader, out, w, h, rate, frames, first, still, samples, texture=None):
    if sys.platform != "darwin":
        raise ValueError("Metal 仅适用于 Mac。可替换为已渲染视频")
    if (
        min(w, h) < 16
        or max(w, h) > 8192
        or w % 2
        or h % 2
        or not (1 <= rate <= 240 and 0 <= first < frames and 1 <= samples <= 32)
    ):
        raise ValueError("尺寸、帧率或抽样参数错误")
    p = protect(out, [shader] + ([texture] if texture else []), [".png"] if still else [".mov", ".mp4"])
    p.parent.mkdir(exist_ok=True, parents=True)
    if p.exists():
        raise ValueError("目标已存在，请换输出名")
    with tempfile.TemporaryDirectory(dir=p.parent) as d:
        exe = Path(d) / "paint"
        subprocess.run(
            [
                "clang++",
                "-std=c++17",
                "-fobjc-arc",
                "-O2",
                str(HERE / "metal.mm"),
                "-framework",
                "Foundation",
                "-framework",
                "Metal",
                "-o",
                str(exe),
            ],
            check=True,
        )
        tmp = Path(d) / p.name
        atlas = []
        if texture:
            from geometry import geometry

            info = probe(texture)
            if not primary(info, "video"):
                raise ValueError("纹理需要可解码图像")
            tw, th = geometry(info)
            if not (1 <= tw <= 8192 and 1 <= th <= 8192):
                raise ValueError("单张纹理不得超过 8192 像素")
            raw = Path(d) / "atlas.rgba"
            subprocess.run(
                [
                    *FF,
                    "-xerror",
                    *input_args(texture),
                    "-map",
                    "0:V:0",
                    "-vf",
                    f"scale={tw}:{th}:flags=lanczos,format=rgba",
                    "-frames:v",
                    "1",
                    "-f",
                    "rawvideo",
                    str(raw),
                ],
                check=True,
            )
            atlas = [str(raw), str(tw), str(th)]
        n = 1 if still else frames - first
        enc = (
            ["-frames:v", "1"]
            if still
            else [
                "-vf",
                "scale=out_color_matrix=bt709:out_range=tv,format=yuv422p10le," + SDR_FILTER,
                "-c:v",
                "prores_ks",
                "-profile:v",
                "3",
            ]
            if tmp.suffix.lower() == ".mov"
            else [
                "-vf",
                "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p," + SDR_FILTER,
                "-c:v",
                "libx264",
                "-crf",
                "13",
                "-preset",
                "fast",
            ]
        )
        if not still:
            enc += ["-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709"]
        with subprocess.Popen(
            [
                str(exe),
                str(Path(shader).resolve()),
                *map(str, [w, h, rate, first, n, frames, samples]),
                *atlas,
            ],
            stdout=subprocess.PIPE,
        ) as proc:
            ff = subprocess.run(
                [
                    *FF,
                    "-f",
                    "rawvideo",
                    "-pix_fmt",
                    "rgba",
                    "-s",
                    f"{w}x{h}",
                    "-r",
                    str(rate),
                    "-i",
                    "-",
                    *enc,
                    str(tmp),
                ],
                stdin=proc.stdout,
            )
            proc.stdout.close()
            if proc.wait() != 0 or ff.returncode:
                raise ValueError("着色器或编码失败")
        if not still:
            video = primary(probe(tmp), "video")
            if int(video["nb_frames"]) != n:
                raise ValueError("帧数不符")
            if color_tags(video) != SDR:
                raise ValueError("输出色彩标记不全，请检查编码器")
        tmp.rename(p)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("shader", nargs="?")
    p.add_argument("--test", action="store_true")
    p.add_argument("--size", default="1920x1080")
    p.add_argument("--fps", type=int, default=30)
    p.add_argument("--frames", type=int, default=90)
    p.add_argument("--samples", type=int, default=1)
    p.add_argument("--texture", help="可选本地图集。提供后 shade 第三个参数为 Atlas 类型的 RGBA 纹理")
    p.add_argument("--still", type=int, help="只出指定帧 PNG，编号从 0 开始")
    p.add_argument("-o", "--out")
    a = p.parse_args()
    if a.test:
        with tempfile.TemporaryDirectory() as d:
            q = Path(d) / "test.metal"
            q.write_text("float3 shade(float2 p, Frame f){return float3(p/float2(f.w,f.h),0.75f);}")
            path = Path(d) / "test.png"
            run(q, path, 64, 36, 30, 1, 0, True, 1)
            raw = subprocess.check_output(
                [*FF, *input_args(path), "-pix_fmt", "rgb24", "-f", "rawvideo", "-"]
            )
            if len(raw) != 64 * 36 * 3 or raw[2] != 191:
                raise ValueError("实际输出像素错误")
            print("Metal OK · verified shader, device pixel, PNG round trip")
        return
    if not a.shader or not a.out:
        p.error("需要着色器与 -o 输出地址")
    run(
        a.shader,
        a.out,
        *map(int, a.size.split("x")),
        a.fps,
        a.frames,
        a.still or 0,
        a.still is not None,
        a.samples,
        a.texture,
    )
    print(a.out)


if __name__ == "__main__":
    run_main(main)
