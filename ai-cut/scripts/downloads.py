"""Pinned tools, resumable downloads and private installation. Called only by setup."""
import hashlib
import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from runtime import BIN, EXE, HOME, NODE, SKILL, WIN


def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(2**20), b""):
            h.update(block)
    return h.hexdigest()


def progress(label, done, total):
    size = f"{done / 2**20:.1f} MiB"
    if total:
        pct = 100.0 if done == total else min(99.9, 100 * done / total)
        size = f"{pct:5.1f}%  {done / 2**20:.1f} / {total / 2**20:.1f} MiB"
    print(f"  {label}  {size}", flush=True)


def download(url, expected, dest):
    """Never promote partial, rejected or truncated data to a usable binary or weight."""
    if not url.startswith("https://") or not re.fullmatch("[a-f0-9]{64}", expected):
        raise ValueError("下载地址或 SHA-256 无效")
    dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    if dest.is_symlink() or part.is_symlink():
        raise ValueError(f"下载路径不能是软链接 {dest}")
    if dest.is_file() and sha(dest) == expected:
        print(f"  复用 {dest.name}，SHA-256 已核对", flush=True)
        return dest
    attempts, then, known_size, furthest = 0, 0, None, 0
    if part.exists() and sha(part) == expected:
        os.replace(part, dest)
        return dest
    while True:
        start = part.stat().st_size if part.exists() else 0
        # Bounded ranges prevent large model and DMG transfers being silently cut off by proxies.
        end = start + 16 * 2**20 - 1
        headers = {"Accept-Encoding": "identity", "User-Agent": "AI-Cut/1.1", "Range": f"bytes={start}-{end}"}
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=90) as src:
                if not src.geturl().startswith("https://"):
                    raise ValueError("下载重定向必须使用 HTTPS")
                if src.status == 206:
                    match = re.fullmatch(r"bytes ([0-9]+)-([0-9]+)/([0-9]+)", src.headers.get("Content-Range", ""))
                    if not match:
                        raise IOError("缺少有效的文件范围")
                    begin, stop, total = map(int, match.groups())
                    if begin != start or not start <= stop < total or known_size not in (None, total):
                        part.unlink(missing_ok=True)
                        known_size = None
                        raise IOError("服务端返回了错误的文件范围")
                    known_size = total
                    limit = stop + 1
                elif src.status == 200:
                    start = 0
                    total = limit = int(src.headers.get("Content-Length", 0))
                else:
                    raise IOError(f"HTTP {src.status}")
                done = start
                with part.open("ab" if start else "wb") as f:
                    for block in iter(lambda: src.read(1024 * 512), b""):
                        f.write(block)
                        done += len(block)
                        if (not total or done < total) and time.monotonic() - then >= 2:
                            progress(dest.name, done, total)
                            then = time.monotonic()
                if limit and done != limit:
                    raise IOError("下载中断")
                if done < total:
                    # A cache may return the first range for every request. Bound retries
                    # even if a restart at byte zero succeeds each time.
                    if done > furthest:
                        attempts, furthest = 0, done
                    continue
            if sha(part) != expected:
                part.unlink(missing_ok=True)
                raise ValueError(f"{dest.name} 的 SHA-256 不符，未使用该文件")
            progress(dest.name, done, total)
            os.replace(part, dest)
            return dest
        except (OSError, http.client.HTTPException) as err:
            if isinstance(err, urllib.error.HTTPError) and err.code == 416:
                part.unlink(missing_ok=True)
                known_size = None
            attempts += 1
            if attempts >= 3:
                raise RuntimeError(f"未能下载 {dest.name}，重跑 setup 可续传。{err}") from err
            print(f"  {dest.name} 第 {attempts} 次下载中断，准备重试", flush=True)
            time.sleep(2**(attempts - 1))


def fetch(tool):
    entry = json.loads((SKILL / "assets/tools.json").read_text(encoding="utf-8"))[sys.platform][tool]
    url, expected = entry
    print("  下载并核验", url.rsplit("/", 1)[-1], flush=True)
    return download(url, expected, HOME / "downloads" / url.rsplit("/", 1)[-1])


def tool_executable(name):
    dest = BIN / (name + EXE)
    BIN.mkdir(parents=True, exist_ok=True)
    src = fetch(name)
    with tempfile.TemporaryDirectory(dir=BIN) as d:
        tmp = Path(d) / dest.name
        if name == "uv":
            with zipfile.ZipFile(src) as archive:
                member, = [m for m in archive.namelist() if m.endswith("/scripts/" + dest.name)]
                with archive.open(member) as inp, tmp.open("wb") as out:
                    shutil.copyfileobj(inp, out)
        else:
            shutil.copyfile(src, tmp)
        tmp.chmod(0o755)
        tmp.replace(dest)
    src.unlink()
    return dest


def install_archive(tool):
    src = fetch(tool)
    dest = NODE if tool == "node" else HOME / "blender"
    with tempfile.TemporaryDirectory(dir=HOME) as d:
        d = Path(d)
        if src.suffix == ".dmg":
            mount = d / "volume"
            mount.mkdir()
            # Recent macOS has diskutil image, older releases still use hdiutil.
            help_text = subprocess.run(["diskutil", "image", "attach", "--help"], stdout=subprocess.PIPE,
                                       stderr=subprocess.STDOUT, timeout=20).stdout
            if b"--mountPoint" in help_text and b"--nobrowse" in help_text:
                attach = ["diskutil", "image", "attach", "--readOnly", "--nobrowse", "--mountPoint"]
                detach = ["diskutil", "eject"]
            else:
                attach = ["hdiutil", "attach", "-readonly", "-nobrowse", "-mountpoint"]
                detach = ["hdiutil", "detach"]
            print("  正在从只读镜像复制 Blender", flush=True)
            subprocess.run([*attach, mount, src], check=True, timeout=180, stdout=subprocess.DEVNULL)
            try:
                item = d / "app"
                item.mkdir()
                subprocess.run(["ditto", mount / "Blender.app", item / "Blender.app"],
                               check=True, timeout=300)
            finally:
                subprocess.run([*detach, mount], check=True, timeout=90, stdout=subprocess.DEVNULL)
        elif WIN:
            with zipfile.ZipFile(src) as archive:
                archive.extractall(d)
            item, = d.glob(tool + "-*")
        else:
            # Fixed SHA-256 of the official Node archive. Preserve its npm symlink.
            with tarfile.open(src) as archive:
                if hasattr(tarfile, "data_filter"):
                    archive.extractall(d, filter="data")
                else:
                    archive.extractall(d)
            item, = d.glob("node-*")
        if dest.exists():
            raise ValueError(f"已有工具目录不完整，请检查后重试 {dest}")
        item.rename(dest)
    src.unlink()
