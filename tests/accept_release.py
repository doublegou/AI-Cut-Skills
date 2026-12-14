"""Install an extracted candidate in a fresh user directory and run the suite on it."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from package_skill import REPO, verify


def run(archive, scratch):
    if sys.platform not in ("darwin", "win32"):
        raise RuntimeError("请在 macOS arm64 或 Windows x64 上执行系统验收")
    verify(archive, extract_to=scratch)
    skill = scratch / "ai-cut"
    home = scratch / "独立环境"
    win = sys.platform == "win32"
    start = (["pwsh", "-NoLogo", "-NoProfile", "-NonInteractive", "-File", skill / "scripts/start.ps1"]
             if win else ["sh", skill / "scripts/start.sh"])
    env = {k: v for k, v in os.environ.items() if not k.startswith("AICUT_")}
    env.update(PYTHONUTF8="1", AICUT_HOME=str(home), AICUT_TEST_SKILL=str(skill))

    def check_plan(expected):
        data = json.loads(subprocess.check_output([*start, "setup", "--plan", "--json"],
                                                   cwd=scratch, env=env, encoding="utf-8-sig"))
        if data["ready"] != expected or (not expected and home.exists()):
            raise RuntimeError("只读检测或就绪状态不符合预期")
        if expected and not (data["model"] == "tiny" and data["blender"] and data["torch"] == "cpu"):
            raise RuntimeError("重启后没有保持安装选择")

    check_plan(False)
    subprocess.run([*start, "setup", "--yes", "--model", "tiny", "--torch", "cpu", "--blender", "install"],
                   cwd=scratch, env=env, check=True)
    check_plan(True)
    py = home / ("venv/Scripts/python.exe" if win else "venv/bin/python")
    node = home / ("node" if win else "node/bin")
    env["PATH"] = os.pathsep.join([str(home / "bin"), str(node), env["PATH"]])
    subprocess.run([py, "-B", "-X", "utf8", "-m", "unittest", "discover", "-s", REPO / "tests", "-v"],
                   cwd=scratch, env=env, check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="ai-cut QA ") as temp:
        run(args.archive.resolve(), Path(temp))
