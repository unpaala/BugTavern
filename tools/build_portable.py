# -*- coding: utf-8 -*-
"""BugTavern 便携版（Windows x64 onedir ZIP）可重复构建脚本（台账 #86）。

用法（在任意目录）：
    python tools/build_portable.py
    python tools/build_portable.py --python C:\\Python311\\python.exe --out D:\\build\\bt
    python tools/build_portable.py --source <导出的公开源码目录> --out <构建目录>

做什么：
  1. 在 --out 下建（或复用）一个 Python 3.11 构建 venv，按 requirements-build.txt 钉版安装
     （其中 -r requirements-desktop.txt 是便携包内置的桌面依赖）；
  2. 用 PyInstaller onedir + windowed 打出一个顶层只有 BugTavern.exe 的目录；
  3. 在顶层放入 GUIDE.md、AGENT_API.md、LICENSE、THIRD_PARTY_NOTICES.md 与 licenses/
     （第三方许可证原文 + pystray 源码 + 额外运行时许可文本）；
  4. 打成 `<out>/release/BugTavern-<version>-win-x64-portable-<commit>.zip`（ZIP 顶层只有
     BugTavern/ 一个文件夹），写 .sha256 和 .build.json（耗时 / 大小 / 版本 / 文件数）。
构建产物默认都在 temp/build-portable/（已被 .gitignore 忽略，不进仓库）。
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata as md
import json
import os
import shutil
import struct
import subprocess
import sys
import time
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP_NAME = "BugTavern"

# 随包分发的 Python 包（dist 名 → licenses/ 下的目录名）
LICENSE_PACKAGES = [
    ("pywebview", "pywebview"),
    ("pystray", "pystray"),
    ("Pillow", "Pillow"),
    ("pythonnet", "pythonnet"),
    ("clr-loader", "clr_loader"),
    ("cffi", "cffi"),
    ("pycparser", "pycparser"),
    ("bottle", "bottle"),
    ("six", "six"),
    ("typing_extensions", "typing_extensions"),
    ("setuptools", "setuptools"),
]
BUILD_ONLY_LICENSES = [("pyinstaller", "PyInstaller")]


def log(msg: str) -> None:
    print("[build] " + msg, flush=True)


def run(argv, cwd=None, env=None, capture=False, check=True, timeout=None):
    if capture:
        p = subprocess.run(argv, cwd=cwd, env=env, capture_output=True, timeout=timeout)
        if check and p.returncode != 0:
            raise SystemExit("command failed rc=%s: %s\n%s\n%s" % (
                p.returncode, subprocess.list2cmdline(argv),
                p.stdout.decode("utf-8", "replace")[-3000:], p.stderr.decode("utf-8", "replace")[-3000:]))
        return p
    p = subprocess.run(argv, cwd=cwd, env=env, timeout=timeout)
    if check and p.returncode != 0:
        raise SystemExit("command failed rc=%s: %s" % (p.returncode, subprocess.list2cmdline(argv)))
    return p


def read_version() -> str:
    ns = {}
    with open(os.path.join(ROOT, "core", "version.py"), encoding="utf-8") as f:
        exec(compile(f.read(), "core/version.py", "exec"), ns)
    return str(ns["__version__"])


def git_short_commit() -> str:
    """当前源码目录的短提交号；导出源码没有 .git 时返回空串（不向上追溯到别的仓库）。"""
    if not os.path.exists(os.path.join(ROOT, ".git")):
        return ""
    try:
        p = subprocess.run(["git", "-C", ROOT, "rev-parse", "--short", "HEAD"], capture_output=True, text=True)
        return p.stdout.strip() if p.returncode == 0 else ""
    except OSError:
        return ""


def write_version_file(path: str, version: str) -> None:
    parts = [int(x) for x in version.split(".")[:4]]
    while len(parts) < 4:
        parts.append(0)
    tup = tuple(parts)
    body = """# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers=%r, prodvers=%r, mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1,
    subtype=0x0, date=(0, 0)
  ),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'unpaala'),
      StringStruct('FileDescription', 'BugTavern - local bug and task ledger'),
      StringStruct('FileVersion', %r),
      StringStruct('InternalName', 'BugTavern'),
      StringStruct('LegalCopyright', 'Copyright (c) 2026 unpaala'),
      StringStruct('OriginalFilename', 'BugTavern.exe'),
      StringStruct('ProductName', 'BugTavern'),
      StringStruct('ProductVersion', %r)
    ])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
""" % (tup, tup, version, version)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(body)


def copy_licenses(site: str, dest_root: str, build_py: callable) -> None:
    """从构建 venv 收集第三方许可证原文；并复制 pystray 源码（LGPLv3）与额外许可文本。"""
    dest = os.path.join(dest_root, "licenses")
    os.makedirs(dest, exist_ok=True)
    names = [n for n, _ in LICENSE_PACKAGES + BUILD_ONLY_LICENSES]
    code = (
        "import json, importlib.metadata as md\n"
        "names = %r\n"
        "out = {}\n"
        "for n in names:\n"
        "    try:\n"
        "        d = md.distribution(n)\n"
        "        out[n] = {'version': d.version, 'files': [str(f) for f in (d.files or [])]}\n"
        "    except Exception:\n"
        "        pass\n"
        "print(json.dumps(out))\n" % (names,))
    meta = json.loads(build_py(code))
    for dist_name, folder in LICENSE_PACKAGES + BUILD_ONLY_LICENSES:
        info = meta.get(dist_name)
        if not info:
            continue
        target = os.path.join(dest, "%s-%s" % (folder, info["version"]))
        os.makedirs(target, exist_ok=True)
        for rel in info["files"]:
            low = rel.lower().replace("\\", "/")
            if ("licen" in low or "copying" in low or low.endswith("/authors.md")) and "dist-info/" in low:
                src = os.path.join(site, rel.replace("/", os.sep))
                if os.path.isfile(src):
                    shutil.copyfile(src, os.path.join(target, os.path.basename(rel)))
    # pystray 源码（LGPLv3 对应源码）
    info = meta.get("pystray")
    if info:
        src_dir = os.path.join(site, "pystray")
        if os.path.isdir(src_dir):
            out = os.path.join(dest, "sources", "pystray")
            os.makedirs(out, exist_ok=True)
            for dp, dn, fns in os.walk(src_dir):
                dn[:] = [x for x in dn if x != "__pycache__"]
                for fn in fns:
                    if fn.endswith((".py", ".txt", ".md")):
                        rel = os.path.relpath(os.path.join(dp, fn), src_dir)
                        dst = os.path.join(out, rel)
                        os.makedirs(os.path.dirname(dst), exist_ok=True)
                        shutil.copyfile(os.path.join(dp, fn), dst)
            for name in ("COPYING", "COPYING.LGPL"):
                p = os.path.join(site, "pystray-%s.dist-info" % info["version"], name)
                if os.path.isfile(p):
                    shutil.copyfile(p, os.path.join(out, name))
    # Python 运行时的 LICENSE.txt（取自构建解释器的 base_prefix）
    py_ver = build_py("import sys; print('%d.%d.%d' % sys.version_info[:3]); print(sys.base_prefix)")
    lines = py_ver.strip().splitlines()
    if len(lines) >= 2:
        lic = os.path.join(lines[1], "LICENSE.txt")
        if os.path.isfile(lic):
            td = os.path.join(dest, "Python-%s" % lines[0])
            os.makedirs(td, exist_ok=True)
            shutil.copyfile(lic, os.path.join(td, "LICENSE.txt"))
    extra = os.path.join(ROOT, "packaging", "portable", "licenses_extra")
    if os.path.isdir(extra):
        te = os.path.join(dest, "extra")
        os.makedirs(te, exist_ok=True)
        for fn in sorted(os.listdir(extra)):
            if os.path.isfile(os.path.join(extra, fn)):
                shutil.copyfile(os.path.join(extra, fn), os.path.join(te, fn))


def make_zip(stage_parent: str, zip_path: str) -> int:
    """把 stage_parent/BugTavern 整个目录打进 ZIP（顶层只有 BugTavern/）。返回文件数。"""
    count = 0
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        base = os.path.join(stage_parent, APP_NAME)
        for dp, dn, fns in os.walk(base):
            dn.sort()
            for fn in sorted(fns):
                full = os.path.join(dp, fn)
                rel = os.path.relpath(full, stage_parent).replace("\\", "/")
                z.write(full, rel)
                count += 1
    return count


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def copy_public_docs(source_root: str, app_dir: str) -> None:
    """Ship the same documentation that readers see in the source tree."""
    for name in ("GUIDE.md", "AGENT_API.md", "LICENSE", "THIRD_PARTY_NOTICES.md"):
        shutil.copyfile(os.path.join(source_root, name), os.path.join(app_dir, name))


def main() -> int:
    global ROOT
    ap = argparse.ArgumentParser(description="Build the BugTavern Windows x64 portable ZIP")
    ap.add_argument("--python", default=sys.executable, help="Python 3.11 x64 used to create the build venv")
    ap.add_argument("--out", default=os.path.join(ROOT, "temp", "build-portable"), help="output directory (ignored by git)")
    ap.add_argument("--source", default="", help="build from this source directory (e.g. exported public source); default: this repository")
    ap.add_argument("--skip-install", action="store_true", help="reuse the existing build venv without pip install")
    a = ap.parse_args()
    if a.source:
        ROOT = os.path.abspath(a.source)
        if not os.path.isfile(os.path.join(ROOT, "main.py")):
            raise SystemExit("--source 不是 BugTavern 源码目录（找不到 main.py）：" + ROOT)

    t_start = time.time()
    out = os.path.abspath(a.out)
    os.makedirs(out, exist_ok=True)
    logdir = os.path.join(out, "logs")
    os.makedirs(logdir, exist_ok=True)
    build_log = open(os.path.join(logdir, "build.log"), "w", encoding="utf-8", newline="\n")

    def note(msg):
        line = "[%s] %s" % (time.strftime("%H:%M:%S"), msg)
        build_log.write(line + "\n"); build_log.flush()
        log(msg)

    def build_py(code: str) -> str:
        p = run([venv_py, "-c", code], capture=True, check=True)
        return p.stdout.decode("utf-8", "replace")

    version = read_version()
    commit = git_short_commit()
    note("BugTavern portable build %s (%s) -> %s" % (
        version, ("commit " + commit) if commit else "source export", out))

    # 1) build venv
    venv = os.path.join(out, "venv")
    venv_py = os.path.join(venv, "Scripts", "python.exe")
    if not os.path.isfile(venv_py):
        note("creating build venv: " + venv)
        run([a.python, "-m", "venv", venv], timeout=300)
    pyinfo = build_py("import struct, sys; print('%d.%d' % sys.version_info[:2]); print(struct.calcsize('P')*8); print(sys.version.split()[0])")
    pver, bits, fullver = pyinfo.strip().splitlines()[:3]
    if pver != "3.11" or bits != "64":
        raise SystemExit("需要 Python 3.11 x64 来构建便携版，当前是 %s / %s 位" % (pver, bits))
    note("build python: %s x%s (%s)" % (fullver, bits, venv_py))
    if not a.skip_install:
        note("pip install -r requirements-build.txt")
        t = time.time()
        p = run([venv_py, "-m", "pip", "install", "--disable-pip-version-check", "-r",
                 os.path.join(ROOT, "requirements-build.txt")], capture=True, timeout=900)
        build_log.write(p.stdout.decode("utf-8", "replace")[-4000:] + "\n" + p.stderr.decode("utf-8", "replace")[-2000:] + "\n")
        note("pip install done in %.1fs" % (time.time() - t))
    site = build_py("import sysconfig; print(sysconfig.get_paths()['purelib'])").strip()
    meta = build_py("import PyInstaller, importlib.metadata as m; print(PyInstaller.__version__); print(m.version('pywebview'))").strip().splitlines()
    pyi_ver = meta[0] if meta else "?"
    note("PyInstaller %s, bundled pywebview %s" % (pyi_ver, meta[1] if len(meta) > 1 else "?"))

    # 2) PyInstaller onedir build
    dist = os.path.join(out, "dist")
    work = os.path.join(out, "work")
    spec = os.path.join(out, "spec")
    for d in (dist, work, spec):
        shutil.rmtree(d, ignore_errors=True)
    vf = os.path.join(out, "version_info.txt")
    write_version_file(vf, version)
    cmd = [
        venv_py, "-m", "PyInstaller", "--noconfirm", "--clean", "--onedir", "--windowed",
        "--name", APP_NAME,
        "--icon", os.path.join(ROOT, "bugtavern.ico"),
        "--version-file", vf,
        "--distpath", dist, "--workpath", work, "--specpath", spec,
        "--paths", ROOT,
        "--add-data", os.path.join(ROOT, "adapters", "ui") + ";adapters/ui",
        "--add-data", os.path.join(ROOT, "bugtavern.ico") + ";.",
        "--add-data", os.path.join(ROOT, "assets") + ";assets",
        "--hidden-import", "webview.platforms.winforms",
        "--hidden-import", "webview.platforms.edgechromium",
        "--hidden-import", "pystray._win32",
        "--collect-submodules", "webview",
        "--collect-submodules", "clr_loader",
        "--collect-submodules", "pythonnet",
        os.path.join(ROOT, "main.py"),
    ]
    note("PyInstaller starting (onedir/windowed)")
    t = time.time()
    p = run(cmd, cwd=ROOT, capture=True, timeout=900)
    build_log.write(p.stdout.decode("utf-8", "replace")[-6000:] + "\n" + p.stderr.decode("utf-8", "replace")[-3000:] + "\n")
    pyi_secs = time.time() - t
    note("PyInstaller done in %.1fs" % pyi_secs)

    # 3) stage: exe + _internal + top-level docs + licenses
    stage_parent = os.path.join(out, "stage")
    shutil.rmtree(stage_parent, ignore_errors=True)
    os.makedirs(stage_parent)
    app_dir = os.path.join(stage_parent, APP_NAME)
    shutil.copytree(os.path.join(dist, APP_NAME), app_dir)
    copy_public_docs(ROOT, app_dir)
    copy_licenses(site, app_dir, build_py)
    note("staged app dir: " + app_dir)

    # 4) zip + checksums + manifest
    rel_dir = os.path.join(out, "release")
    os.makedirs(rel_dir, exist_ok=True)
    zip_name = "BugTavern-%s-win-x64-portable%s.zip" % (
        version, ("-" + commit) if commit else "")
    zip_path = os.path.join(rel_dir, zip_name)
    t = time.time()
    nfiles = make_zip(stage_parent, zip_path)
    zip_secs = time.time() - t
    size = os.path.getsize(zip_path)
    digest = sha256_file(zip_path)
    with open(zip_path + ".sha256", "w", encoding="utf-8", newline="\n") as f:
        f.write("%s  %s\n" % (digest, zip_name))
    total = time.time() - t_start
    manifest = {
        "name": zip_name, "sha256": digest, "size_bytes": size,
        "version": version, "python": fullver, "pyinstaller": pyi_ver,
        "files": nfiles, "timings_secs": {"pyinstaller": round(pyi_secs, 1), "zip": round(zip_secs, 1), "total": round(total, 1)},
        "built_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    if commit:
        manifest["commit"] = commit
    with open(os.path.join(rel_dir, zip_name + ".build.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    note("ZIP: %s" % zip_path)
    note("SHA256: %s  size=%d bytes  files=%d  total=%.1fs" % (digest, size, nfiles, total))
    build_log.close()
    print(json.dumps(manifest, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())