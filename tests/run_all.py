# -*- coding: utf-8 -*-
"""全量测试入口：从父进程开始隔离 LOCALAPPDATA / 用户目录 / 数据路径。

用法：python tests/run_all.py

 · 父进程先把 LOCALAPPDATA / APPDATA / USERPROFILE / HOME 指到临时目录，清掉
 BT_DATA_DIR / BT_REPOSITORY_ROOT / BT_ACTOR / BT_WEBVIEW2_LOG，再逐个跑 tests/test_*.py；
 · 临时目录里放外层「模拟真实默认目录」哨兵（文本哨兵 + 已有的哨兵 TT 库），
 跑之前 / 全部跑完后各算一次内容哈希：任何新增 / 改动都判失败；
 · 源码根 REPOSITORY/ 也做前后比对（测试必须用 BT_REPOSITORY_ROOT 隔离，不能生成它）。
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from _isolation import make_outer_sentinel, snapshot_tree         # noqa: E402


def _diff(before: dict, after: dict) -> list[str]:
    out = []
    for k in sorted(set(before) | set(after)):
        if before.get(k) != after.get(k):
            out.append("%s: %s -> %s" % (
                k,
                "absent" if k not in before else str(before[k])[:12],
                "absent" if k not in after else str(after[k])[:12]))
    return out


def main() -> int:
    tests = sorted(f for f in os.listdir(HERE)
                   if f.startswith("test_") and f.endswith(".py"))
    if not tests:
        print("没有找到 tests/test_*.py", file=sys.stderr)
        return 1
    with tempfile.TemporaryDirectory(prefix="bt_run_all_") as outer:
        os.makedirs(os.path.join(outer, "localappdata"))
        os.makedirs(os.path.join(outer, "roaming"))
        os.makedirs(os.path.join(outer, "home"))
        make_outer_sentinel(outer)
        saved = {k: os.environ.get(k) for k in (
            "LOCALAPPDATA", "APPDATA", "USERPROFILE", "HOME", "BT_DATA_DIR",
            "BT_REPOSITORY_ROOT", "BT_ACTOR", "BT_WEBVIEW2_LOG", "PYTHONUTF8")}
        os.environ["LOCALAPPDATA"] = os.path.join(outer, "localappdata")
        os.environ["APPDATA"] = os.path.join(outer, "roaming")
        os.environ["USERPROFILE"] = os.path.join(outer, "home")
        os.environ["HOME"] = os.path.join(outer, "home")
        os.environ["PYTHONUTF8"] = "1"
        for k in ("BT_DATA_DIR", "BT_REPOSITORY_ROOT", "BT_ACTOR", "BT_WEBVIEW2_LOG"):
            os.environ.pop(k, None)
        repo_root = os.path.join(ROOT, "REPOSITORY")
        outer_before = snapshot_tree(outer)
        repo_before = snapshot_tree(repo_root)
        started = time.time()
        failed = []
        seen_outer_leaks = set()
        seen_repo_leaks = set()
        for name in tests:
            t0 = time.time()
            try:
                r = subprocess.run(
                    [sys.executable, os.path.join(HERE, name)], cwd=ROOT,
                    env=dict(os.environ), capture_output=True, text=True,
                    encoding="utf-8", errors="replace", timeout=300)
                out = (r.stdout or "") + (r.stderr or "")
                rc = r.returncode
            except subprocess.TimeoutExpired as e:
                out = "TIMEOUT %s" % (e,)
                rc = 124
            tail = [ln for ln in out.strip().splitlines() if ln.strip()]
            status = "OK" if rc == 0 else "FAIL(%d)" % rc
            print("%-4s %-34s %5.1fs  %s" % (
                status, name, time.time() - t0, tail[-1] if tail else ""))
            # 每个直接运行的子进程跑完立刻查外层哨兵（新增/改动的路径归到该脚本）
            outer_now = _diff(outer_before, snapshot_tree(outer))
            new_outer = [x for x in outer_now if x not in seen_outer_leaks]
            if new_outer:
                seen_outer_leaks.update(new_outer)
                print("     外层模拟真实目录被改动：" + "；".join(new_outer))
                failed.append(name)
            repo_now = _diff(repo_before, snapshot_tree(repo_root))
            new_repo = [x for x in repo_now if x not in seen_repo_leaks]
            if new_repo:
                seen_repo_leaks.update(new_repo)
                print("     源码根 REPOSITORY/ 被改动：" + "；".join(new_repo))
                if name not in failed:
                    failed.append(name)
            if rc != 0:
                failed.append(name)
                print("\n".join("    " + ln for ln in tail[-15:]))
        outer_after = snapshot_tree(outer)
        repo_after = snapshot_tree(repo_root)
        leaked = _diff(outer_before, outer_after)
        repo_leaked = _diff(repo_before, repo_after)
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        elapsed = time.time() - started
        failed = list(dict.fromkeys(failed))
        print("\n%d/%d 脚本通过，用时 %.1fs" % (len(tests) - len(failed), len(tests), elapsed))
        if failed:
            print("失败脚本：" + "、".join(failed))
        if leaked:
            print("外层模拟真实目录被改动（测试隔离失败）：")
            for ln in leaked:
                print("  " + ln)
        if repo_leaked:
            print("源码根 REPOSITORY/ 被改动（测试应隔离 BT_REPOSITORY_ROOT）：")
            for ln in repo_leaked:
                print("  " + ln)
        return 1 if (failed or leaked or repo_leaked) else 0


if __name__ == "__main__":
    raise SystemExit(main())
