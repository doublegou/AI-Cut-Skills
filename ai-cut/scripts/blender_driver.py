"""Runs inside Blender's own Python after the reviewed scene is loaded."""
import json
import sys
from pathlib import Path

import bpy


def device(scene, requested):
    scene.cycles.device = "CPU"
    if requested == "cpu":
        return "CPU"
    prefs = bpy.context.preferences.addons["cycles"].preferences
    choices = ["METAL"] if sys.platform == "darwin" else ["OPTIX", "CUDA", "HIP", "ONEAPI"]
    for kind in choices if requested == "auto" else [requested.upper()]:
        try:
            prefs.compute_device_type = kind
            prefs.refresh_devices()
            if any(d.type == kind for d in prefs.devices):
                for d in prefs.devices:
                    d.use = d.type == kind
                scene.cycles.device = "GPU"
                return kind
        except (TypeError, RuntimeError, AttributeError):
            continue
    if requested != "auto":
        raise RuntimeError("Cycles device unavailable: " + requested)
    return "CPU"


def main():
    opt = json.loads(sys.argv[sys.argv.index("--") + 1])
    folder = Path(opt["folder"])
    scene = bpy.context.scene
    if not scene.camera:
        raise RuntimeError("A scene camera is required")
    r = scene.render
    r.engine = "CYCLES"
    scene.cycles.samples = opt["samples"]
    print("AI Cut Cycles device =", device(scene, opt["device"]), flush=True)
    r.resolution_percentage = 100
    r.resolution_x, r.resolution_y = opt["width"], opt["height"]
    r.fps, r.fps_base = opt["fps"], 1.0
    r.use_border = False
    r.use_file_extension = True
    r.image_settings.file_format = "PNG"
    r.image_settings.color_depth = "16"
    r.image_settings.compression = 15
    if opt["alpha"]:
        r.film_transparent = True
    r.image_settings.color_mode = "RGBA" if r.film_transparent else "RGB"
    scene.frame_start = opt["first"]
    scene.frame_end = opt["first"] + opt["count"] - 1
    scene.frame_step = 1
    if opt["still"] is not None:
        scene.frame_set(opt["still"])
        r.filepath = str(folder / "still.png")
        bpy.ops.render.render(write_still=True)
    else:
        r.filepath = str(folder / "frame######")
        bpy.ops.render.render(animation=True)


if __name__ == "__main__":
    main()
