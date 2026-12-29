# -*- coding: utf-8 -*-
"""公开源码导出白名单回归（README 截图）。

只导出三语 README 引用的 8 张已审 assets/readme PNG；
assets/readme 下其它文件、其它目录与顶层文件都不得误入。
直接跑：python tests/test_export_whitelist.py
"""
from __future__ import annotations

import os
import re
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "tools"))

import export_public_source as exp                                     # noqa: E402

APPROVED_SCREENSHOTS = {
    "assets/readme/bakery-row-17.png",
    "assets/readme/bakery-row-17-zh.png",
    "assets/readme/midnight-walks-24.png",
    "assets/readme/midnight-walks-24-zh.png",
    "assets/readme/quick-note-31.png",
    "assets/readme/quick-note-31-zh.png",
    "assets/readme/workbench-overview.png",
    "assets/readme/workbench-overview-zh.png",
}
README_FILES = ("README.md", "README.SC.md", "README.TC.md")
LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")
IMG_TAG_RE = re.compile(r'<img[^>]+src="([^"]+)"')


def _write(path: str, data: bytes) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


def _readme_images(text: str) -> list[str]:
    found = LINK_RE.findall(text) + IMG_TAG_RE.findall(text)
    return [t for t in found
            if t.split("#", 1)[0].lower().endswith((".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg"))]


def test_whitelist_includes_only_approved_readme_screenshots():
    files = exp.collect_files(ROOT)
    readme_assets = {p for p in files if p.startswith("assets/readme/")}
    assert readme_assets == APPROVED_SCREENSHOTS
    assert set(exp.README_SCREENSHOTS) == APPROVED_SCREENSHOTS
    assert "assets/logomark.png" in files
    assert "AGENTS.md" not in files
    for rel in APPROVED_SCREENSHOTS:
        with open(os.path.join(ROOT, rel), "rb") as f:
            assert f.read(8) == b"\x89PNG\r\n\x1a\n", rel


def test_all_readme_image_links_are_exported():
    files = set(exp.collect_files(ROOT))
    for name in README_FILES:
        text = open(os.path.join(ROOT, name), encoding="utf-8").read()
        images = _readme_images(text)
        assert len(images) == 5, (name, images)
        assert sum(1 for t in images if t in APPROVED_SCREENSHOTS) == 4, (name, images)
        assert images.count("assets/logomark.png") == 1, (name, images)
        for target in images:
            assert target in files, (name, target)


def test_unlisted_assets_and_files_are_skipped():
    with tempfile.TemporaryDirectory() as tmp:
        _write(os.path.join(tmp, "main.py"), b"print('ok')\n")
        _write(os.path.join(tmp, "README.md"), b"# ok\n")
        _write(os.path.join(tmp, "assets", "logomark.png"), b"png")
        _write(os.path.join(tmp, "assets", "private.png"), b"secret")
        _write(os.path.join(tmp, "assets", "readme", "extra.png"), b"secret")
        _write(os.path.join(tmp, "assets", "readme", "notes.txt"), b"secret")
        _write(os.path.join(tmp, "assets", "readme", "bakery-row-17-copy.png"), b"secret")
        _write(os.path.join(tmp, "tools", "secret.py"), b"secret")
        _write(os.path.join(tmp, "core", "__init__.py"), b"")
        _write(os.path.join(tmp, "core", "cached.pyc"), b"secret")
        _write(os.path.join(tmp, "core", "settings.json"), b"{}")
        _write(os.path.join(tmp, "AGENTS.md"), b"private")
        _write(os.path.join(tmp, "temp", "x.md"), b"private")
        _write(os.path.join(tmp, "docs", "x.md"), b"private")
        for rel in APPROVED_SCREENSHOTS:
            _write(os.path.join(tmp, rel), b"approved")

        files = set(exp.collect_files(tmp))
        assert {p for p in files if p.startswith("assets/readme/")} == APPROVED_SCREENSHOTS
        assert "assets/logomark.png" in files
        assert "core/__init__.py" in files
        for forbidden in ("assets/private.png", "assets/readme/extra.png",
                          "assets/readme/notes.txt", "assets/readme/bakery-row-17-copy.png",
                          "tools/secret.py", "core/cached.pyc", "core/settings.json",
                          "AGENTS.md", "temp/x.md", "docs/x.md"):
            assert forbidden not in files, forbidden


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("✓", name)
    print("全部通过")
