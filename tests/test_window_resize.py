# -*- coding: utf-8 -*-
"""#38：无边框窗口贴边拉伸的几何计算（纯函数，不真开窗口）。"""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from adapters.gui import resized_rect                                # noqa: E402


def test_edges_move_the_right_side():
    base = (100, 80, 900, 600)
    assert resized_rect(base, "e", 50, 0) == (100, 80, 950, 600)
    assert resized_rect(base, "s", 0, 40) == (100, 80, 900, 640)
    assert resized_rect(base, "w", -50, 0) == (50, 80, 950, 600)
    assert resized_rect(base, "n", 0, -40) == (100, 40, 900, 640)


def test_corners_move_both_axes():
    base = (100, 80, 900, 600)
    assert resized_rect(base, "nw", -30, -20) == (70, 60, 930, 620)
    assert resized_rect(base, "se", 30, 20) == (100, 80, 930, 620)


def test_min_size_keeps_outer_edge_in_place():
    base = (100, 80, 900, 600)
    # 从左边继续往右拖：宽度不小于 900，右边界保持 1000
    assert resized_rect(base, "w", 200, 0, 900, 600) == (100, 80, 900, 600)
    # 从左上角同时拖：宽 / 高都不小于下限，右下边界保持
    assert resized_rect(base, "nw", 200, 200, 900, 600) == (100, 80, 900, 600)
    # 从右边往左拖：同样不会小于下限
    assert resized_rect(base, "e", -200, 0, 900, 600) == (100, 80, 900, 600)


def test_unknown_direction_changes_nothing():
    base = (100, 80, 900, 600)
    assert resized_rect(base, "", 50, 50) == base


if __name__ == "__main__":
    test_edges_move_the_right_side()
    print("✓ test_edges_move_the_right_side")
    test_corners_move_both_axes()
    print("✓ test_corners_move_both_axes")
    test_min_size_keeps_outer_edge_in_place()
    print("✓ test_min_size_keeps_outer_edge_in_place")
    test_unknown_direction_changes_nothing()
    print("✓ test_unknown_direction_changes_nothing")
