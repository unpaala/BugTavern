# -*- coding: utf-8 -*-
"""图片缩略图随窄容器等比缩小。

 390×760 宽模式下 150px 图片缩略图越出 92px 内框；应随容器等比缩小、不裁切、不隐藏溢出，
 桌面原尺寸（最大 150×120）与点击查看保持不变。

说明：
 · 图片缩略图按容器宽度等比缩小（保持原比例，不裁切），不用 overflow:hidden 掩盖；
 · 时间线无横向滚动条，文字完整换行且不越界；
 · 桌面 / 宽屏保持原尺寸（300×200 图缩略为 150×100），点击缩略图仍打开软件内看图；
 · 覆盖 390 普通 / 宽模式、480（普通 / 宽）、900 与 1400 桌面。

验证：源码 CSS 检查 +（有 node + Edge 时）真实 WebUI 布局实测，全部隔离临时数据。
"""
from __future__ import annotations

import gc
import io
import os
import re
import shutil
import struct
import sys
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)
sys.path.insert(0, ROOT)

from _isolation import isolated_env                               # noqa: E402
from _ui_layout_common import (edge_path, make_base_fixture,     # noqa: E402
                               run_ui_driver)

UI = os.path.join(ROOT, "adapters", "ui")
STYLE_CSS = os.path.join(UI, "style.css")
DRIVER = os.path.join(HERE, "_ui_thumb_driver.js")

IMG_W, IMG_H = 300, 200
COMMENT_TEXT = "看图 300×200"
VIEW_LABELS = [
    "desktop-1400x900", "desktop-1400x900-wide", "mid-900x600",
    "mid-480x760", "mid-480x760-wide", "narrow-390x760", "narrow-390x760-wide",
]


def _rules(css, selector):
    pat = r"(?m)^%s\s*\{([^}]*)\}" % re.escape(selector)
    return [m.group(1) for m in re.finditer(pat, css)]


def _png_bytes(w=IMG_W, h=IMG_H):
    """生成带边框 / 十字线的有效 PNG（300×200），便于在截图里看出裁切或变形。"""
    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xffffffff))
    rows = []
    for y in range(h):
        row = bytearray([0])
        for x in range(w):
            border = x < 12 or x >= w - 12 or y < 12 or y >= h - 12
            cross = abs(x - w // 2) < 8 or abs(y - h // 2) < 8
            if border:
                r, g, b = 220, 70, 50
            elif cross:
                r, g, b = 240, 201, 78
            else:
                r, g, b = (x * 255) // w, (y * 255) // h, 120
            row += bytes((r, g, b))
        rows.append(bytes(row))
    raw = b"".join(rows)
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw))
            + chunk(b"IEND", b""))


def test_css_thumbnail_scales_with_container_without_crop_or_hiding():
    css = io.open(STYLE_CSS, encoding="utf-8").read()
    assert css.count("/*") == css.count("*/")
    assert css.count("{") == css.count("}")

    att = _rules(css, ".att")[0]
    img = _rules(css, ".att-img")[0]
    wrap = _rules(css, ".att-wrap")[0]
    # 缩略图容器在桌面最多 152px（150px 图 + 2px 边框），窄容器交给 100% 收缩
    assert "max-width:min(152px,100%)" in att, att
    assert "overflow" not in att, "不能用溢出隐藏掩盖越界：%s" % att
    # 图片不再只认死 150px：按容器 100% 等比缩小，最大 150×120（父容器封顶）且不裁切
    assert "max-width:100%" in img, img
    assert "max-height:120px" in img, img
    assert "object-fit:contain" in img, img
    assert "overflow" not in img, "不能用溢出隐藏掩盖越界：%s" % img
    assert "flex-wrap:wrap" in wrap and "min-width:0" in wrap and "max-width:100%" in wrap
    assert "overflow:hidden" not in wrap, wrap


def test_real_browser_thumbnail_fits_every_viewport_and_click_still_works():
    if not shutil.which("node") or not edge_path():
        print("（没装 node 或 Edge，UI 浏览器实测跳过）")
        return
    with isolated_env(data_dir=True, repo_root=True) as root:
        ms, board = make_base_fixture()
        try:
            card = board.create("Demo", "390 宽模式图片缩略图边界回归", kind="Bug",
                                actor="alice", owner="alice", description="缩略图窄容器适配")
            metas = ms.add_attachments(card.id, [
                {"name": "shot.png", "mime": "image/png", "data": _png_bytes()}],
                actor="alice", project="Demo")
            board.comment(card.id, COMMENT_TEXT, actor="alice",
                          attachments=metas, project="Demo")
            extra = None
            shot_dir = os.environ.get("BT_SHOT_DIR")
            if shot_dir:
                extra = {"BT_SHOT_DIR": shot_dir,
                         "BT_SHOT_PREFIX": os.environ.get("BT_SHOT_PREFIX", "after")}
            got = run_ui_driver("thumb", ms, root, driver=DRIVER, extra_env=extra)
        finally:
            try:
                ms._cache.clear()
            except Exception:                         # noqa: BLE001
                pass
            gc.collect()

    views = got["views"]
    assert [v["label"] for v in views] == VIEW_LABELS, [v["label"] for v in views]
    expected_flat = COMMENT_TEXT.replace("\n", "")

    for v in views:
        label = v["label"]
        img, att, wrap, cmt, tl = v["img"], v["att"], v["wrap"], v["cmt"], v["tl"]

        # 图片真实加载（300×200）
        assert img["complete"] is True, (label, img)
        assert (img["naturalWidth"], img["naturalHeight"]) == (IMG_W, IMG_H), (label, img)

        # 图片 / 缩略图按钮完整落在附件容器、记录框与时间线内容盒内
        for name, rect in (("img", img), ("att", att)):
            assert rect["left"] >= wrap["left"] - 1, (label, name, rect, wrap)
            assert rect["right"] <= wrap["right"] + 1, (label, name, rect, wrap)
            assert rect["left"] >= v["comment"]["left"] - 1, (label, name, rect, v["comment"])
            assert rect["right"] <= v["comment"]["right"] + 1, (label, name, rect, v["comment"])
            assert rect["left"] >= tl["left"] - 1, (label, name, rect, tl)
            assert rect["right"] <= tl["right"] + 1, (label, name, rect, tl)
        assert img["width"] <= wrap["width"] + 0.5, (label, img["width"], wrap["width"])
        assert att["width"] <= wrap["width"] + 0.5, (label, att["width"], wrap["width"])

        # 等比缩放，不裁切、不变形
        assert img["width"] > 0 and img["height"] > 0, (label, img)
        got_ratio = img["width"] / img["height"]
        want_ratio = IMG_W / IMG_H
        assert abs(got_ratio - want_ratio) < 0.02, (label, got_ratio, want_ratio)
        assert img["width"] <= IMG_W + 0.5 and img["height"] <= IMG_H + 0.5, (label, img)
        assert img["style"]["objectFit"] == "contain", (label, img["style"])
        assert img["style"]["overflowX"] != "hidden", (label, img["style"])
        assert att["style"]["overflowX"] != "hidden", (label, att["style"])
        assert wrap["style"]["overflowX"] != "hidden", (label, wrap["style"])

        # 时间线 / 页面均无横向滚动，无任何元素越出时间线内容盒
        assert tl["scrollWidth"] <= tl["clientWidth"], (
            "%s 时间线出现横向滚动：clientWidth=%s scrollWidth=%s"
            % (label, tl["clientWidth"], tl["scrollWidth"]))
        assert tl["maxScrollLeft"] == 0, "%s 还能横向滚动：%s" % (label, tl["maxScrollLeft"])
        assert v["bad"] == [], "%s 有元素越出时间线：%s" % (label, v["bad"])
        doc = v["doc"]
        # 台账主体容器不被缩略图撑宽；900+ 整页无横滚（更窄视口顶栏 / 列宽的既有页面溢出不在本卡范围）
        assert doc["wrapScrollWidth"] <= doc["wrapClientWidth"], (label, doc)
        assert img["right"] <= min(tl["right"], doc["clientWidth"]) + 1, (label, img, tl, doc)
        if v["viewport"]["w"] >= 900:
            assert doc["scrollWidth"] <= doc["clientWidth"], (label, doc)

        # 文字完整保留并换行在框内
        assert cmt["text"] == expected_flat, (label, len(cmt["text"]), len(expected_flat))
        assert cmt["overflowWrap"] == "anywhere", (label, cmt)
        assert cmt["whiteSpace"] == "pre-wrap", (label, cmt)
        assert cmt["left"] >= tl["left"] - 1 and cmt["right"] <= tl["right"] + 1, (label, cmt)

        # 桌面 / 480 / 900 / 390 普通模式保持原缩略尺寸 150×100；390 宽模式等比缩小到容器内
        if label == "narrow-390x760-wide":
            assert img["width"] < 150, (label, img)
            assert abs(img["width"] - (wrap["width"] - 2)) <= 1.2, (
                label, img["width"], wrap["width"])
        else:
            assert abs(img["width"] - 150) <= 0.6, (label, img["width"])
            assert abs(img["height"] - 100) <= 0.6, (label, img["height"])

        # 点击缩略图仍打开软件内看图并显示原图，关闭正常
        clk = v["click"]
        assert clk["before"]["viewerHidden"] is True, (label, clk)
        assert clk["open"]["hidden"] is False, (label, clk)
        assert clk["open"]["src"] == clk["before"]["url"], (label, clk)
        assert clk["open"]["naturalWidth"] == IMG_W, (label, clk)
        assert clk["closed"] is True, (label, clk)

    # 便于时留证（设置 BT_SHOT_DIR / BT_SHOT_PREFIX 时由驱动写 PNG）
    if got.get("shots"):
        print("截图：" + "；".join(got["shots"]))


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("✓", name)
    print("全部通过")
