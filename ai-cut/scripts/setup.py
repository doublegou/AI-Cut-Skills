"""首次配置 AI Cut。--plan 只读，交互选择后安装，--yes 接受已展示的配置。"""
import argparse
import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import runtime as rt
from common import run_main, save
from downloads import download, install_archive, sha, tool_executable

CHOICES = {"tiny": "快速检查流程", "base": "低占用，粗听", "small": "日常转写",
           "medium": "多语言精校", "large-v3-turbo": "中文口播，兼顾速度与精度", "large-v3": "精校，耗时更长"}


def recommended(ram_gib, free_gib):
    if free_gib < 6 or ram_gib < 8:
        return "base"
    if ram_gib < 16:
        return "small"
    return "large-v3-turbo"


def profile():
    paths = ("requirements.txt", "package.json", "package-lock.json", "assets/tools.json",
             "assets/check.jsx", "assets/check_blender.py")
    return {k: sha(rt.SKILL / k) for k in paths}


def uv_path():
    return rt.BIN / ("uv" + rt.EXE)


def python_ready():
    if not (rt.PYTHON.is_file() and uv_path().is_file()):
        return False
    # Version metadata is cheap. Loading Torch and the full model is reserved for a real check.
    program = """import sys,importlib.metadata as pkg
if sys.version_info[:2] != (3,11): sys.exit(1)
for row in sys.argv[1:]:
    key,version = row.split('==')
    if pkg.version(key).split('+')[0] != version: sys.exit(1)
print('ok')"""
    pins = [v.strip() for v in (rt.SKILL / "requirements.txt").read_text(encoding="utf-8").splitlines()
            if v.strip() and not v.startswith("#")]
    return rt.capture([rt.PYTHON, "-I", "-B", "-c", program, *pins]) == "ok"


def weight_stamp(path):
    try:
        stat = path.stat()
        return [stat.st_size, stat.st_mtime_ns] if path.is_file() else None
    except OSError:
        return None


def node_ok():
    version = rt.capture(["node", "--version"])
    return bool(re.match(r"^v(2[2-9]|[3-9]\d)\.", version) and shutil.which("npm"))


def ff_ok():
    if not rt.capture(["ffprobe", "-version"]):
        return False
    encoders = rt.capture(["ffmpeg", "-hide_banner", "-encoders"]).split()
    filters = rt.capture(["ffmpeg", "-hide_banner", "-filters"]).split()
    return (all(k in encoders for k in ("libx264", "aac", "png", "prores_ks"))
            and all(k in filters for k in ("blackdetect", "ebur128", "freezedetect", "silencedetect"))
            and "setts" in rt.capture(["ffmpeg", "-hide_banner", "-bsfs"]).split())


def npm_ready():
    if not rt.cli().is_file():
        return False
    for name in ("package.json", "package-lock.json"):
        f = rt.MOTION / name
        if not f.is_file() or sha(f) != sha(rt.SKILL / name):
            return False
    try:
        versions = json.loads((rt.SKILL / "package.json").read_text(encoding="utf-8"))["dependencies"]
        for name, version in versions.items():
            present = rt.MOTION / "node_modules" / name / "package.json"
            if json.loads(present.read_text(encoding="utf-8"))["version"] != version:
                return False
    except (OSError, KeyError, ValueError):
        return False
    return True


def model_cache(key, source=None):
    filename = key + ".pt"
    return next((p for p in (rt.MODELS / filename, source,
                              Path(os.getenv("XDG_CACHE_HOME", Path.home() / ".cache")) / "whisper" / filename)
                 if p and p.is_file() and p.name == filename), None)


def plan(args):
    host, old = rt.platform_info(), rt.settings()
    rec = recommended(host["ram_GiB"], host["free_GiB"])
    key = args.model or old.get("model") or rec
    if key not in CHOICES:
        key = rec
    use_blender = args.blender == "install" if args.blender else old.get("blender", True)
    backend = args.torch or old.get("torch", "auto")
    if backend not in ("auto", "cpu", "cu132"):
        backend = "auto"
    available = {"python": python_ready(), "ffmpeg": ff_ok(),
                 "node": node_ok(), "remotion": npm_ready(), "chrome": bool(rt.browser()),
                 "blender": bool(rt.blender())}
    options = [{"name": k, "size_MB": rt.MODELS_MB[k], "use": label, "local": bool(model_cache(k, args.weights))}
               for k, label in CHOICES.items()]
    checked = {"edit", "qc", "asr", "remotion"} | ({"blender"} if use_blender else set())
    if host["metal"]:
        checked.add("metal")
    stamp = weight_stamp(rt.MODELS / (key + ".pt"))
    complete = (host["supported"] and checked.issubset(old.get("verified", []))
                and all(v for k, v in available.items() if k != "blender" or use_blender)
                and old.get("files") == profile() and old.get("model") == key
                and old.get("blender") == use_blender and old.get("torch") == backend
                and stamp is not None and old.get("weight") == stamp)
    return dict(home=str(rt.HOME), host=host, found=available, models=options, recommended=rec,
                model=key, blender=bool(use_blender), torch=backend, ready=complete,
                blender_device="cpu" if old.get("blender_device") == "cpu" else "auto")


def summary(p):
    host = p["host"]
    print(f"AI Cut  ·  {host['system']} {host['arch']}  ·  内存 {host['ram_GiB']:g} GiB"
          f"  ·  可用空间 {host['free_GiB']:g} GiB")
    print(f"图形设备  {host['gpu'] or '未识别'}\n用户目录  {p['home']}")
    for key, ok in p["found"].items():
        state = "已找到" if ok else "需要配置"
        if key == "blender" and not p["blender"]:
            state = "本次跳过"
        print(f"  {key:10}  {state}")
    print("\nWhisper  ·  只配置选中的一款权重")
    for i, m in enumerate(p["models"], 1):
        name = m["name"]
        print(f"  {i}  {name:16} {m['size_MB']:4} MB  {m['use']}"
              + ("  · 推荐" if name == p["recommended"] else "")
              + ("  · 本地有文件" if m["local"] else ""))
    b = "启用" if p["blender"] else "跳过"
    print(f"\n当前选择  {p['model']}  ·  Blender {b}  ·  PyTorch {p['torch']}")
    if not p["host"]["supported"]:
        print("当前自动配置适配 Apple Silicon Mac 和 Windows x64")
    elif p["ready"]:
        print("上次已通过试运行。可用 doctor --smoke 再验证")
    else:
        missing = [k for k, ok in p["found"].items() if not ok and (k != "blender" or p["blender"])]
        if missing:
            print("待补齐  " + "、".join(missing) + "。模型大小未包含这些依赖，请为解压与缓存留足空间。")
        else:
            print("将核对本地依赖与模型，完成试运行。")
    sys.stdout.flush()


def choose(p, args):
    if not args.model and not args.weights:
        options = list(CHOICES)
        value = input(f"选择 Whisper 编号或名称 [回车用 {p['model']}] ").strip()
        if value:
            if value.isdigit() and 1 <= int(value) <= len(options):
                value = options[int(value)-1]
            if value not in CHOICES:
                raise ValueError("不支持的模型，已取消")
            p["model"] = value
    if not args.blender:
        value = input("启用 Blender 3D 渲染？" + ("[Y/n] " if p["blender"] else "[y/N] ")).strip().lower()
        if value:
            if value not in ("y", "yes", "n", "no"):
                raise ValueError("请输入 y 或 n，已取消")
            p["blender"] = value in ("y", "yes")
    b = "启用" if p["blender"] else "跳过"
    return input(f"Whisper {p['model']}，Blender {b}。开始配置？[y/N] ").strip().lower() in ("y", "yes")


def step(n, label):
    print(f"\n[{n}/6] {label}", flush=True)


def torch_options(requested, installed, previous):
    # PEP 440 allows both 2.x+cpu and 2.x+cuNNN to satisfy the same base version.
    # When switching builds, force only this distribution to be resolved again.
    flags = ["--torch-backend", requested]
    mismatch = (previous in ("cpu", "cu132") if requested == "auto"
                else installed.partition("+")[2] != requested)
    if installed and mismatch:
        flags.extend(["--reinstall-package", "torch"])
    return flags


def python_env(p):
    uv = uv_path()
    if not uv.exists():
        uv = tool_executable("uv")
    env = dict(os.environ, UV_PYTHON_INSTALL_DIR=str(rt.HOME / "python"), UV_NO_CONFIG="1",
               UV_SYSTEM_CERTS="true", UV_HTTP_TIMEOUT="120", UV_NO_MODIFY_PATH="1",
               UV_PYTHON_PREFERENCE="only-managed")
    if not rt.PYTHON.is_file():
        subprocess.run([uv, "venv", "--python", "3.11", str(rt.VENV)], env=env, check=True)
    else:
        print("  复用", rt.PYTHON, flush=True)
    install = [uv, "pip", "install", "--python", rt.PYTHON, "-r", rt.SKILL / "requirements.txt"]
    if rt.WIN:
        installed = rt.capture([rt.PYTHON, "-I", "-B", "-c",
                                "from importlib.metadata import version;print(version('torch'))"])
        opts = torch_options(p["torch"], installed, rt.settings().get("torch"))
        rc = subprocess.run([*install, *opts], env=env).returncode
        if rc and p["torch"] == "auto":
            print("  自动选择不可用，改用 Windows 通用构建", flush=True)
            subprocess.run(install, env=env, check=True)
        elif rc:
            hint = "请检查驱动或改用 --torch cpu" if p["torch"] == "cu132" else "请检查网络及上面的安装提示"
            raise RuntimeError(f"PyTorch {p['torch']} 安装失败，{hint}")
    else:
        subprocess.run(install, env=env, check=True)
    subprocess.run([uv, "pip", "check", "--python", rt.PYTHON], env=env, check=True)


def install_font():
    script = "import sys;sys.path.insert(0,sys.argv[1]);from visual import font;print(font(None,36,400).getTypeface().getFamilyName())"
    if not rt.capture([rt.PYTHON, "-c", script, rt.SKILL / "scripts"], 60):
        download("https://raw.githubusercontent.com/notofonts/noto-cjk/Sans2.004/Sans/OTF/SimplifiedChinese/NotoSansCJKsc-Regular.otf",
                 "2c76254f6fc379fddfce0a7e84fb5385bb135d3e399294f6eeb6680d0365b74b",
                 rt.HOME / "fonts/NotoSansCJKsc-Regular.otf")


def npm_ci():
    npm = Path(shutil.which("npm")).resolve()
    local_cli = Path(shutil.which("node")).resolve().parent / "node_modules/npm/bin/npm-cli.js"
    launcher = ["node", local_cli] if rt.WIN and local_cli.is_file() else [npm]
    cmd = [*launcher, "ci", "--ignore-scripts", "--include=optional", "--no-audit",
           "--no-fund", "--loglevel=http", "--no-progress", "--color=false"]
    count, last = 0, 0
    print("  npm 按锁文件安装 React、Remotion、Three.js", flush=True)
    with subprocess.Popen(cmd, cwd=rt.MOTION, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          encoding="utf-8", errors="replace") as proc:
        for line in proc.stdout:
            if line.startswith("npm http"):
                count += 1
                if time.monotonic() - last >= 3:
                    print(f"  npm 已处理 {count} 次网络或缓存请求", flush=True)
                    last = time.monotonic()
            elif line.strip():
                print("  " + line.strip(), flush=True)
        if proc.wait():
            raise RuntimeError(f"npm 未成功安装，退出码 {proc.returncode}。请检查上面的提示。")


def javascript(force=False):
    if not node_ok():
        install_archive("node")
        os.environ["PATH"] = rt.env_path()
        if not node_ok():
            raise ValueError("Node 或 npm 不可用")
    if force or not npm_ready():
        rt.MOTION.mkdir(mode=0o700, exist_ok=True)
        for filename in ("package.json", "package-lock.json"):
            shutil.copyfile(rt.SKILL / filename, rt.MOTION / filename)
        # Package scripts are not needed for our locked renderer.
        npm_ci()
    else:
        print("  复用已匹配的前端依赖", flush=True)
    if not rt.browser():
        subprocess.run(["node", rt.cli(), "browser", "ensure"], cwd=rt.MOTION, check=True)
    if not rt.browser():
        raise RuntimeError("未找到渲染用浏览器，可用 REMOTION_BROWSER_EXECUTABLE 指定 Chrome")


def model(key, src):
    url = rt.capture([rt.PYTHON, "-c", "import sys,whisper;print(whisper._MODELS[sys.argv[1]])", key], 120)
    if not url.endswith("/" + key + ".pt"):
        raise ValueError("无法读取 Whisper 官方权重地址，请检查 Python 环境")
    expected = url.split("/")[-2]
    dest = rt.MODELS / (key + ".pt")
    rt.MODELS.mkdir(mode=0o700, exist_ok=True)
    if src and (not src.is_file() or src.name != dest.name or sha(src) != expected):
        raise ValueError(f"--weights 需要校验匹配的 {dest.name}")
    candidate = src or model_cache(key)
    if candidate and candidate.resolve() != dest.resolve() and sha(candidate) == expected:
        with tempfile.TemporaryDirectory(dir=rt.MODELS) as d:
            tmp = Path(d) / dest.name
            shutil.copyfile(candidate, tmp)
            if sha(tmp) != expected:
                raise ValueError("权重复制后校验失败")
            tmp.replace(dest)
        print("  已复制并核对本地模型", flush=True)
    else:
        download(url, expected, dest)
    return dest


def validate(p, weights):
    need = ["edit", "qc", "asr", "remotion"]
    if p["blender"]:
        need.append("blender")
    if p["host"]["metal"]:
        need.append("metal")
    result = subprocess.run([rt.PYTHON, "-B", rt.SKILL / "scripts/doctor.py", "--smoke", "--progress",
                             "--need", *need, "--model", weights, "--target", rt.HOME],
                            stdout=subprocess.PIPE, encoding="utf-8", errors="replace",
                            env={**os.environ, "AICUT_TORCH": p["torch"]})
    if not result.stdout:
        raise RuntimeError("未收到实测结果")
    report = json.loads(result.stdout)
    for name in dict.fromkeys(["encode", "font", *need]):
        check = report["tools"].get(name, {})
        detail = check.get("detail", "")
        if check.get("ok"):
            extra = detail.get("still", detail.get("inference", "")) if isinstance(detail, dict) else ""
            print(f"  {name}  ✓ {extra}".rstrip())
            if name == "blender":
                p["blender_device"] = detail.get("fallback", "auto")
                if p["blender_device"] == "cpu":
                    print("  Blender 自动设备试渲失败，CPU 已通过，后续默认用 CPU。重新配置时将重试加速。")
        else:
            print(f"  {name}  未通过  {detail}")
    if result.returncode or report["requiredIssues"]:
        raise RuntimeError("未通过 " + ", ".join(report["requiredIssues"]) + "，处理后重跑 setup")
    if sys.platform == "darwin" and "metal" not in need:
        print("  未检测到 Metal 设备或 Apple 开发工具。原生着色器待验证，可用 doctor --need metal --smoke 单测")
    return need


def guard_home():
    # npm ci removes its target's node_modules. Never run it over a user's own project.
    if (rt.HOME == rt.SKILL or rt.SKILL in rt.HOME.parents or rt.HOME in rt.SKILL.parents
            or rt.HOME == Path.home() or rt.HOME.parent == rt.HOME):
        raise ValueError("请把 AICUT_HOME 指向技能以外的专用目录")
    for name in ("motion", "bin", "node", "python", "venv", "models", "blender", "downloads", "fonts", "state.json", ".setup.lock"):
        target = rt.HOME / name
        if target.is_symlink() or target.resolve().parent != rt.HOME:
            raise ValueError(f"安装目录不能指向其他位置 {target}")
    manifest = rt.MOTION / "package.json"
    if rt.MOTION.exists() and any(rt.MOTION.iterdir()):
        if (not manifest.is_file() or manifest.is_symlink()
                or json.loads(manifest.read_text(encoding="utf-8")).get("name") != "ai-cut-motion"
                or (rt.MOTION / "package-lock.json").is_symlink() or (rt.MOTION / "node_modules").is_symlink()):
            raise ValueError(f"为保护现有项目，未写入 {rt.MOTION}。请指定另一专用目录")
    if rt.VENV.is_dir() and any(rt.VENV.iterdir()) and not rt.STATE.exists() and not uv_path().is_file():
        raise ValueError("目录含其他 Python 环境，请指定另一 AICUT_HOME")
    rt.HOME.mkdir(mode=0o700, parents=True, exist_ok=True)


@contextlib.contextmanager
def install_lock():
    with (rt.HOME / ".setup.lock").open("a+b") as lock:
        try:
            if rt.WIN:
                import msvcrt
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as err:
            raise RuntimeError("未取得安装锁，请检查是否已在另一个窗口配置 AI Cut") from err
        # Closing this file releases the OS lock even after an interrupted setup.
        yield


def install(p, args):
    if not p["host"]["supported"]:
        raise ValueError("目前自动配置仅覆盖 macOS arm64 与 Windows x64")
    if p["torch"] == "cu132" and not rt.WIN:
        raise ValueError("CUDA 构建仅供 Windows NVIDIA 设备选择")
    guard_home()
    with install_lock():
        run_install(p, args)


def run_install(p, args):
    os.environ["PATH"] = rt.env_path()
    step(1, "Python 3.11 和剪辑、转写依赖")
    python_env(p)
    os.environ["PATH"] = rt.env_path()
    step(2, "FFmpeg、ffprobe 和中文字体")
    if not ff_ok():
        for k in ("ffmpeg", "ffprobe"):
            tool_executable(k)
    if not ff_ok():
        raise RuntimeError("FFmpeg 需要 libx264、setts 与配套 ffprobe")
    install_font()
    step(3, "Node、Remotion、Three.js 和渲染浏览器")
    javascript(args.repair)
    step(4, "Whisper 权重  " + p["model"])
    weights = model(p["model"], args.weights)
    step(5, "Blender")
    if p["blender"] and not rt.blender():
        install_archive("blender")
    else:
        print("  " + (str(rt.blender()) if p["blender"] else "按选择跳过"))
    step(6, "试转写、试渲染、编码回读与审片")
    need = validate(p, weights)
    save(rt.STATE, dict(schema=1, model=p["model"], blender=p["blender"], torch=p["torch"],
                        blender_device=p.get("blender_device", "auto") if p["blender"] else "auto",
                        files=profile(), weight=weight_stamp(weights), verified=need))
    print("\nAI Cut 已就绪  ·  " + str(rt.HOME))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--plan", action="store_true", help="只检测本机和给出推荐，无写入、无下载")
    mode.add_argument("--yes", action="store_true", help="按指定选择或默认推荐安装")
    parser.add_argument("--json", action="store_true", help="配合 --plan，供 Codex 读取")
    parser.add_argument("--model", choices=CHOICES)
    parser.add_argument("--weights", type=Path, help="复用已有官方 .pt 文件")
    parser.add_argument("--blender", choices=["install", "skip"])
    parser.add_argument("--torch", choices=["auto", "cpu", "cu132"])
    parser.add_argument("--repair", action="store_true", help="根据锁文件重建私有前端环境")
    args = parser.parse_args()
    if args.json and not args.plan:
        parser.error("--json 仅配合 --plan 使用")
    if args.weights and not args.model:
        if args.weights.stem not in CHOICES:
            parser.error("无法识别权重名称")
        args.model = args.weights.stem
    p = plan(args)
    if args.json:
        print(json.dumps(p, ensure_ascii=False, indent=2))
        return
    summary(p)
    if args.plan:
        return
    if not args.yes:
        if not sys.stdin.isatty():
            parser.error("非交互环境请先查看 --plan，按用户的选择加 --yes 运行")
        if not choose(p, args):
            print("已取消，未安装")
            return
    install(p, args)


if __name__ == "__main__":
    run_main(main)
