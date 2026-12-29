# -*- coding: utf-8 -*-
"""BugTavern 公开源码导出（无 Git 历史、白名单拷贝）与本地发布材料生成。

用法（在仓库根目录运行）：
 python tools/export_public_source.py --out D:\\bt-release
 python tools/export_public_source.py --out D:\\bt-release --build-portable

做什么：
 1. 只按白名单读取当前工作树的源码 / 测试 / 资源 / 文档 / 构建脚本，不复制 .git、
 运行数据、日志、配置、缓存、临时目录；
 2. 在新的空目录中生成 source/，由 GitHub 按公开标签提供源码下载。
 3. 指定 --build-portable 时，从导出源码构建便携包，在 release/ 放 ZIP 和
 SHA256SUMS.txt，批次根目录放 RELEASE_NOTES.md。
"""
from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP_NAME = "BugTavern"

README_SCREENSHOTS = [
    "assets/readme/bakery-row-17.png",
    "assets/readme/bakery-row-17-zh.png",
    "assets/readme/midnight-walks-24.png",
    "assets/readme/midnight-walks-24-zh.png",
    "assets/readme/quick-note-31.png",
    "assets/readme/quick-note-31-zh.png",
    "assets/readme/workbench-overview.png",
    "assets/readme/workbench-overview-zh.png",
]

# 白名单：只导出这些顶层文件与目录（目录内跳过缓存 / 运行产物 / 隐藏 Git 目录）
INCLUDE_FILES = [
    ".gitignore",
    "LICENSE",
    "README.md",
    "README.TC.md",
    "README.SC.md",
    "GUIDE.md",
    "THIRD_PARTY_NOTICES.md",
    "AGENT_API.md",
    "ARCHITECTURE.md",
    "main.py",
    "bt.cmd",
    "requirements-build.txt",
    "requirements-desktop.txt",
    "assets/logomark.png",
    *README_SCREENSHOTS,
    "bugtavern.ico",
    "tools/build_portable.py",
    "tools/export_public_source.py",
    "tools/launch.vbs",
    "tools/launch_ui.cmd",
    "tools/make_icon.py",
]
INCLUDE_DIRS = [
    "core",
    "adapters",
    "tests",
    "packaging/portable",
]
SKIP_DIR_NAMES = {"__pycache__", ".git", ".venv", ".pytest_cache", "temp", "data",
                  "build", "dist", "out"}
SKIP_FILE_SUFFIXES = (".pyc", ".pyo", ".tmp", ".log", ".db", ".sqlite", ".sqlite3",
                      ".bak", ".orig", ".rej")
SKIP_FILE_NAMES = {"settings.json", "workspaces.json", "read_markers.json",
                   "index.db", "bugtavern.db"}
FIXED_ZIP_TIME = (2026, 1, 1, 0, 0, 0)


def read_version(root: str) -> str:
    ns = {}
    with open(os.path.join(root, "core", "version.py"), encoding="utf-8") as f:
        exec(compile(f.read(), "core/version.py", "exec"), ns)
    return str(ns["__version__"])


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def collect_files(root: str) -> list[str]:
    """返回白名单内的相对路径（POSIX 风格），按路径排序。"""
    out = []
    for rel in INCLUDE_FILES:
        fp = os.path.join(root, rel.replace("/", os.sep))
        if os.path.isfile(fp):
            out.append(rel)
    for rel_dir in INCLUDE_DIRS:
        base = os.path.join(root, rel_dir.replace("/", os.sep))
        if not os.path.isdir(base):
            continue
        for dp, dn, fns in os.walk(base):
            dn[:] = sorted(d for d in dn if d not in SKIP_DIR_NAMES)
            for fn in sorted(fns):
                if fn in SKIP_FILE_NAMES or fn.lower().endswith(SKIP_FILE_SUFFIXES):
                    continue
                full = os.path.join(dp, fn)
                rel = os.path.relpath(full, root).replace("\\", "/")
                out.append(rel)
    return sorted(set(out))


def stage_source(root: str, dest: str, files: list[str]) -> None:
    os.makedirs(dest, exist_ok=True)
    for rel in files:
        src = os.path.join(root, rel.replace("/", os.sep))
        dst = os.path.join(dest, rel.replace("/", os.sep))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copyfile(src, dst)


def release_notes(version: str, portable_zip: str, digest: str) -> str:
    name = os.path.basename(portable_zip)
    size = os.path.getsize(portable_zip)
    return f"""# BugTavern {version}

Track bugs, ideas and design changes on your own computer. Keep screenshots,
files and decisions on the same card, then hand it to a coding agent or
pick it up yourself. No account or hosted service is required.

## Get started on Windows x64

1. Download `{name}` ({size:,} bytes). The Source code archives are for developers.
2. Extract the entire folder and double-click `BugTavern.exe`. Python is included.
3. Save a username in Settings, create a repository and add your first card.
   See `GUIDE.md` next to the executable for setup, backups and troubleshooting.

Tested on Windows 11 x64. If Microsoft Edge WebView2 is missing, BugTavern
asks before downloading the installer from Microsoft and checks its signature.

## Highlights

- Switch between English, Simplified Chinese and Traditional Chinese.
- Assign work to an agent using the built-in project instructions and member
  prompts. If a card needs your input, the instructions tell the agent to
  return it to you and continue with the next available card.
- Choose whether to start at sign-in or create a desktop shortcut.

For existing projects, refresh the managed instructions and copy the new
member prompts. Merge the changes yourself if you use a custom template.

## Verify your download

Run `Get-FileHash -Algorithm SHA256 "{name}"` in PowerShell from the download
folder. Compare the result with `SHA256SUMS.txt` or the value below.

`{digest}`

BugTavern is released under the MIT License. See `LICENSE`,
`THIRD_PARTY_NOTICES.md` and `licenses/` in the portable package.
"""


def stage_release(out: str, version: str, built_zip: str) -> None:
    rel_root = os.path.join(out, "release")
    zip_name = os.path.basename(built_zip)
    os.makedirs(rel_root)
    portable_zip = os.path.join(rel_root, zip_name)
    shutil.copyfile(built_zip, portable_zip)
    digest = sha256_file(portable_zip)
    with open(os.path.join(rel_root, "SHA256SUMS.txt"), "w", encoding="utf-8", newline="\n") as f:
        f.write("%s  %s\n" % (digest, zip_name))
    with open(os.path.join(out, "RELEASE_NOTES.md"), "w", encoding="utf-8", newline="\n") as f:
        f.write(release_notes(version, portable_zip, digest))
    print("release: %s" % rel_root)


def main() -> int:
    ap = argparse.ArgumentParser(description="Export a history-free public source tree and release files")
    ap.add_argument("--out", required=True, help="output directory managed by this script")
    ap.add_argument("--build-portable", action="store_true",
                    help="also build the portable ZIP from the exported source tree")
    ap.add_argument("--python", default=sys.executable,
                    help="Python 3.11 x64 used to create the portable build venv")
    ap.add_argument("--skip-install", action="store_true",
                    help="passed through to tools/build_portable.py")
    a = ap.parse_args()

    out = os.path.abspath(a.out)
    source_root = os.path.join(out, "source")
    if os.path.exists(out) and os.listdir(out):
        ap.error("--out must be a new or empty directory")
    version = read_version(ROOT)
    files = collect_files(ROOT)
    stage_source(ROOT, source_root, files)
    print("source: %s (%d files)" % (source_root, len(files)))
    if not a.build_portable:
        return 0

    build_root = os.path.join(ROOT, "temp", "public-portable")
    cmd = [a.python, os.path.join(source_root, "tools", "build_portable.py"),
           "--source", source_root, "--out", build_root, "--python", a.python]
    if a.skip_install:
        cmd.append("--skip-install")
    print("building portable from exported source: %s" % source_root)
    # 在开发仓库内导出时，也不要把父仓库的私有提交号带入包名。
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", GIT_CEILING_DIRECTORIES=out)
    p = subprocess.run(cmd, cwd=source_root, env=env)
    if p.returncode != 0:
        return p.returncode
    name = f"{APP_NAME}-{version}-win-x64-portable.zip"
    stage_release(out, version, os.path.join(build_root, "release", name))
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
