"""Shared locations. Importing this module never creates files or downloads anything."""
import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]
WIN = sys.platform == "win32"
SYSTEM = {"darwin": "macOS", "win32": "Windows"}.get(sys.platform, sys.platform)
DEFAULT_HOME = (Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local") / "AI-Cut"
                if WIN else Path.home() / "Library/Application Support/AI Cut")
HOME = Path(os.environ.get("AICUT_HOME") or DEFAULT_HOME).expanduser().resolve()
BIN = HOME / "bin"
NODE = HOME / "node"
VENV = HOME / "venv"
PYTHON = VENV / ("Scripts/python.exe" if WIN else "bin/python")
MOTION = HOME / "motion"
MODELS = HOME / "models"
STATE = HOME / "state.json"
EXE = ".exe" if WIN else ""
MODELS_MB = {"tiny": 76, "base": 145, "small": 484, "medium": 1534,
             "large-v3-turbo": 1618, "large-v3": 3087}


def supported(system, machine):
    return (system, machine.lower()) in {("darwin", "arm64"), ("win32", "amd64"), ("win32", "x86_64")}


def settings():
    try:
        data = json.loads(STATE.read_text(encoding="utf-8"))
        if data.get("schema") != 1 or data.get("model") not in MODELS_MB:
            return {}
        if (not isinstance(data.get("blender"), bool) or data.get("torch") not in ("auto", "cpu", "cu132")
                or not isinstance(data.get("verified"), list)
                or not all(x in ("edit", "qc", "asr", "remotion", "blender", "metal") for x in data["verified"])):
            return {}
        return data
    except (OSError, ValueError, AttributeError, TypeError):
        return {}


def selected_model():
    name = os.environ.get("AICUT_MODEL") or settings().get("model")
    if name and name in MODELS_MB:
        return MODELS / (name + ".pt")
    return next((MODELS / (key + ".pt") for key in ["large-v3-turbo", "base", *MODELS_MB]
                 if (MODELS / (key + ".pt")).is_file()), MODELS / "large-v3-turbo.pt")


def env_path():
    # Add only private executables, never the user's project or ambient node_modules.
    bins = [BIN, NODE if WIN else NODE / "bin"]
    paths = [str(p) for p in bins if p.is_dir()] + os.environ.get("PATH", "").split(os.pathsep)
    return os.pathsep.join(dict.fromkeys(p for p in paths if p))


def activate():
    os.environ.update(PATH=env_path(), PYTHONUTF8="1", PYTHONNOUSERSITE="1",
                      PYTHONDONTWRITEBYTECODE="1", NoDefaultCurrentDirectoryInExePath="1")
    os.environ.pop("PYTHONPATH", None)
    os.environ.pop("PYTHONHOME", None)


def find_executable(candidates):
    for candidate in candidates:
        if candidate and Path(candidate).is_file() and os.access(candidate, os.X_OK):
            return str(Path(candidate).resolve())


def browser(root=MOTION):
    candidates = [os.environ.get("REMOTION_BROWSER_EXECUTABLE")]
    if WIN:
        for key in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
            if os.environ.get(key):
                candidates.append(Path(os.environ[key]) / "Google/Chrome/Application/chrome.exe")
    else:
        for parent in (Path("/Applications"), Path.home() / "Applications"):
            for name in ("Google Chrome", "Chromium"):
                candidates.append(parent / f"{name}.app/Contents/MacOS/{name}")
        candidates.extend(shutil.which(k) for k in ("chromium", "google-chrome"))
    if (root / "node_modules/.remotion").is_dir():
        candidates.extend((root / "node_modules/.remotion").rglob("chrome-headless-shell" + EXE))
    return find_executable(candidates)


def blender():
    candidates = [os.environ.get("AICUT_BLENDER"), shutil.which("blender")]
    if WIN:
        apps = Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Blender Foundation"
        candidates.extend(sorted(apps.glob("Blender */blender.exe"), reverse=True))
        candidates.append(HOME / "blender/blender.exe")
    else:
        for apps in (Path("/Applications"), Path.home() / "Applications", HOME / "blender"):
            candidates.extend(sorted(apps.glob("Blender*.app/Contents/MacOS/Blender"), reverse=True))
    return find_executable(candidates)


def cli(root=MOTION):
    # Running node directly avoids cmd.exe interpreting paths or arguments on Windows.
    return root / "node_modules/@remotion/cli/remotion-cli.js"


def capture(cmd, timeout=15):
    try:
        p = subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace", timeout=timeout)
        return p.stdout.strip() if p.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def metal_available():
    """Hosted Mac VMs can ship an SDK but have no usable GPU."""
    if (sys.platform != "darwin" or not shutil.which("clang++")
            or not capture(["xcode-select", "-p"]) or not capture(["xcrun", "--show-sdk-path"])):
        return False
    program = """import ctypes
metal=ctypes.CDLL("/System/Library/Frameworks/Metal.framework/Metal")
metal.MTLCreateSystemDefaultDevice.restype=ctypes.c_void_p
print(int(bool(metal.MTLCreateSystemDefaultDevice())))"""
    return capture([sys.executable, "-I", "-B", "-c", program]) == "1"


def platform_info():
    memory, gpu = 0, ""
    if WIN:
        import ctypes
        status = (ctypes.c_ulonglong * 8)()
        status[0] = ctypes.sizeof(status)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            memory = int(status[1])
        if shutil.which("nvidia-smi"):
            gpu = capture(["nvidia-smi", "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader"])
        if not gpu:
            gpu = capture(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                           "(Get-CimInstance Win32_VideoController).Name"])
    elif sys.platform == "darwin":
        memory = int(capture(["sysctl", "-n", "hw.memsize"]) or 0)
        gpu = capture(["sysctl", "-n", "machdep.cpu.brand_string"])
    folder = HOME
    while not folder.exists() and folder != folder.parent:
        folder = folder.parent
    return dict(system=SYSTEM, arch=platform.machine(), supported=supported(sys.platform, platform.machine()),
                ram_GiB=round(memory / 2**30, 1), gpu=gpu, metal=metal_available(),
                free_GiB=round(shutil.disk_usage(folder).free / 2**30, 1))
