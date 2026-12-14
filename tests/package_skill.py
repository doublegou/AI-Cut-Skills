"""Build and verify a single portable Agent Skill from reviewed text sources only."""
import argparse
import hashlib
import os
import re
import tempfile
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SKILL = REPO / "ai-cut"
EXECUTABLE = {"cut", "scripts/start.sh"}
REFERENCES = "assets camera direction editorial engine finish review setup sound"
SCRIPTS = """
align blender blender_driver board common compare contact doctor downloads evidence geometry junction
legibility metal motion pointer probe qc render response rhythm rough runtime scopes setup sheet sound
study sync timeline visual voice
"""
# New files require an explicit review before they are released.
SOURCES = {
    "SKILL.md", "agents/openai.yaml", "cut", "requirements.txt", "package.json", "package-lock.json",
    "assets/check.jsx", "assets/check_blender.py", "assets/tools.json",
    "scripts/metal.mm", "scripts/start.sh", "scripts/start.ps1",
    *("references/" + name + ".md" for name in REFERENCES.split()),
    *("scripts/" + name + ".py" for name in SCRIPTS.split()),
}


def read_sources(folder):
    if folder.is_symlink():
        raise ValueError("技能目录应为实际文件夹")
    data = {}
    for name in sorted(SOURCES):
        path = folder / name
        if path.is_symlink() or path.resolve() != folder.resolve() / name or not path.is_file():
            raise ValueError("缺少源码或路径包含链接 " + name)
        content = path.read_bytes().decode("utf-8").replace("\r\n", "\n")
        if any(marker in content for marker in ("\0", "/Users/", "/private/var/folders/", "C:\\Users\\", "BEGIN PRIVATE KEY")):
            raise ValueError("发现二进制内容、私人路径或密钥 " + name)
        data["ai-cut/" + name] = content.encode("utf-8")
    return data


def version(data):
    header = data["ai-cut/SKILL.md"].decode("utf-8").split("---", 2)[1]
    match = re.search(r'^\s*version:\s*"(\d+\.\d+\.\d+)"\s*$', header, re.M)
    if not match or not re.search(r"^name:\s*ai-cut\s*$", header, re.M):
        raise ValueError("需要 ai-cut 的版本与名称")
    return match[1]


def checksum(archive):
    return hashlib.sha256(archive.read_bytes()).hexdigest() + "  " + archive.name + "\n"


def build(out, source=SKILL):
    files = read_sources(source)
    out.mkdir(exist_ok=True, parents=True)
    archive = out / ("ai-cut-" + version(files) + ".zip")
    with tempfile.TemporaryDirectory(dir=out) as temp:
        draft = Path(temp) / archive.name
        with zipfile.ZipFile(draft, mode="w") as z:
            for name, raw in files.items():
                info = zipfile.ZipInfo(name, (2020, 1, 1, 0, 0, 0))
                info.create_system = 3
                mode = 0o755 if name.split("/", 1)[1] in EXECUTABLE else 0o644
                info.external_attr = (0o100000 | mode) << 16
                z.writestr(info, raw, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
        digest = draft.with_suffix(".zip.sha256")
        digest.write_bytes(checksum(draft).encode("ascii"))
        verify(draft, source)
        os.replace(draft, archive)
        os.replace(digest, archive.with_suffix(".zip.sha256"))
    return archive


def verify(archive, source=SKILL, extract_to=None):
    data = read_sources(source)
    if archive.name != "ai-cut-" + version(data) + ".zip":
        raise ValueError("版本不一致")
    if archive.with_suffix(".zip.sha256").read_text(encoding="ascii") != checksum(archive):
        raise ValueError("压缩包 SHA-256 不一致")
    with zipfile.ZipFile(archive) as z:
        if z.namelist() != list(data):
            raise ValueError("压缩包的文件清单不一致")
        for name, raw in data.items():
            info = z.getinfo(name)
            mode = 0o755 if name.split("/", 1)[1] in EXECUTABLE else 0o644
            if info.external_attr >> 16 != (0o100000 | mode) or info.file_size != len(raw) or z.read(name) != raw:
                raise ValueError("文件内容或权限不一致 " + name)
        if extract_to is not None:
            root = extract_to / "ai-cut"
            root.mkdir(exist_ok=False, parents=True)
            z.extractall(extract_to)
            for item in EXECUTABLE:
                (root / item).chmod(0o755)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=REPO / "dist")
    parser.add_argument("--check", type=Path, help="核对已构建的 ZIP 和相邻的校验文件")
    parser.add_argument("--extract-to", type=Path, help="核对通过后提取到新目录")
    args = parser.parse_args()
    archive = args.check or build(args.out)
    verify(archive, extract_to=args.extract_to)
    print(f"{archive}  {len(SOURCES)} files  {archive.stat().st_size} bytes")
    print(checksum(archive).strip())


if __name__ == "__main__":
    main()
