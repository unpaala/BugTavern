# -*- coding: utf-8 -*-
"""Windows 集成（登录自动启动 + 当前用户桌面快捷方式）回归。

只用隔离替身：
 · 注册表写到 HKCU\\Software\\BugTavernTest\\run-<uuid>（测试专用子键，不碰真实 Run 项）；
 · 桌面 / 公共桌面用 BT_TEST_DESKTOP_DIR / BT_TEST_PUBLIC_DESKTOP_DIR 指到临时目录；
 · 真实 .lnk 用 Windows Shell COM 创建在临时目录里，读回校验目标 / 参数 / 工作目录 / 图标。
直接跑：python tests/test_win_integration.py
"""
from __future__ import annotations

import inspect
import os
import shutil
import subprocess
import sys
import tempfile
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)
sys.path.insert(0, ROOT)

from _isolation import isolated_env                              # noqa: E402
from adapters import win_integration as wi                            # noqa: E402

WIN = sys.platform == "win32"


def _clean_env():
    for k in ("BT_TEST_RUN_SUBKEY", "BT_TEST_STATE_SUBKEY",
              "BT_TEST_DESKTOP_DIR", "BT_TEST_PUBLIC_DESKTOP_DIR"):
        os.environ.pop(k, None)


def test_launch_spec_source_portable_paths_with_spaces_and_chinese():
    with tempfile.TemporaryDirectory() as td:
        root = os.path.join(td, "便携 安装 目录")
        os.makedirs(root)
        exe = os.path.join(root, "BugTavern.exe")
        ico = os.path.join(root, "bugtavern.ico")
        io_open(exe, b"MZ")
        io_open(ico, b"ico")
        spec = wi.launch_spec(frozen=True, install_root=root, resource_root=root, executable=exe)
        assert spec["target"] == os.path.abspath(exe)
        assert spec["args"] == [] and spec["args_str"] == ""
        assert spec["workdir"] == os.path.abspath(root)
        assert spec["icon"] == os.path.abspath(ico)
        assert spec["missing"] == []
        assert spec["command"] == subprocess.list2cmdline([os.path.abspath(exe)])
        assert spec["command"].startswith('"') and spec["command"].endswith('"')
        # 命令可被拆回目标（供启动 / 命令行识别）
        assert wi._quote_tokens(spec["command"]) == [os.path.abspath(exe)]

        # 源码模式：同目录 pythonw.exe + main.py ui，路径含空格中文
        src_root = os.path.join(td, "源码 仓库 目录")
        os.makedirs(src_root)
        main_py = os.path.join(src_root, "main.py")
        io_open(main_py, "pass")
        io_open(os.path.join(src_root, "bugtavern.ico"), b"ico")
        py_dir = os.path.join(td, "Python 环 境", "Scripts")
        os.makedirs(py_dir)
        pyw = os.path.join(py_dir, "pythonw.exe")
        io_open(pyw, b"MZ")
        s2 = wi.launch_spec(frozen=False, install_root=src_root, resource_root=src_root,
                            executable=os.path.join(py_dir, "python.exe"))
        assert s2["target"] == os.path.abspath(pyw)
        assert s2["args"] == [os.path.abspath(main_py), "ui"]
        assert s2["workdir"] == os.path.abspath(src_root)
        assert s2["icon"] == os.path.join(os.path.abspath(src_root), "bugtavern.ico")
        assert s2["missing"] == []
        assert wi._quote_tokens(s2["command"]) == [os.path.abspath(pyw), os.path.abspath(main_py), "ui"]
        assert s2["args_str"] == subprocess.list2cmdline([os.path.abspath(main_py), "ui"])
        assert '"' in s2["command"]          # 含空格必须加引号

        # 失效路径：目标 / main.py 缺失要报出来
        empty = os.path.join(td, "空 目录")
        os.makedirs(empty)
        s3 = wi.launch_spec(frozen=False, install_root=empty, resource_root=empty,
                            executable=os.path.join(empty, "python.exe"))
        assert len(s3["missing"]) >= 2
        s4 = wi.launch_spec(frozen=True, install_root=empty, resource_root=empty,
                            executable=os.path.join(empty, "BugTavern.exe"))
        assert s4["missing"] == [os.path.join(empty, "BugTavern.exe")]


def io_open(path, data):
    with open(path, "wb") as f:
        f.write(data if isinstance(data, bytes) else data.encode("utf-8"))


def test_managed_command_recognition():
    """只认精确命令 + 归属记录，拒绝 basename / 参数猜测。"""
    with tempfile.TemporaryDirectory() as td:
        app = os.path.join(td, "应 用 目 录")
        os.makedirs(app)
        exe = os.path.join(app, "BugTavern.exe")
        ico = os.path.join(app, "bugtavern.ico")
        io_open(exe, b"MZ")
        io_open(ico, b"ico")
        spec = wi.launch_spec(frozen=True, install_root=app, resource_root=app, executable=exe)
        assert wi._is_managed_command(spec["command"], spec=spec)
        rec = r'"D:\旧 位置\BugTavern.exe"'
        assert wi._is_managed_command(rec, spec=spec, recorded=rec)
        # 同名 exe 带额外参数 / 别的目录同名 exe / 任意 python main.py ui 都不算
        assert not wi._is_managed_command(spec["command"] + " --tray", spec=spec)
        assert not wi._is_managed_command(r'"C:\别 处\BugTavern.exe"', spec=spec)
        assert not wi._is_managed_command(
            r'"C:\Python\pythonw.exe" "C:\A B\main.py" ui', spec=spec)
        assert not wi._is_managed_command(r'C:\Python\python.exe C:\x\main.py ui', spec=spec)
        assert not wi._is_managed_command(r'C:\Windows\notepad.exe', spec=spec)
        assert not wi._is_managed_command(r'"C:\Python\pythonw.exe" "C:\x\other.py"', spec=spec)
        # 源码形态：只有与当前 launch_spec 命令逐字相同才认
        src = os.path.join(td, "源 码")
        os.makedirs(src)
        io_open(os.path.join(src, "main.py"), "pass")
        io_open(os.path.join(src, "bugtavern.ico"), b"ico")
        pydir = os.path.join(td, "Py 环 境")
        os.makedirs(pydir)
        io_open(os.path.join(pydir, "pythonw.exe"), b"MZ")
        s2 = wi.launch_spec(frozen=False, install_root=src, resource_root=src,
                            executable=os.path.join(pydir, "python.exe"))
        assert wi._is_managed_command(s2["command"], spec=s2)
        assert not wi._is_managed_command(s2["command"] + " --x", spec=s2)
        assert not wi._is_managed_command(s2["command"], spec=spec)
        assert not wi._is_managed_command("")
        assert not wi._is_managed_command(None)


def _reg_delete_tree(root):
    """删除测试专用的注册表子树（只用于 Software\\BugTavernTest\\run-<uuid>）。"""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, root, 0, winreg.KEY_ALL_ACCESS) as k:
            while True:
                try:
                    sub = winreg.EnumKey(k, 0)
                except OSError:
                    break
                _reg_delete_tree(root + "\\" + sub)
    except OSError:
        return
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, root)
    except OSError:
        pass


def test_autostart_registry_isolated_subkey():
    if not WIN:
        return
    import winreg
    parent = r"Software\BugTavernTest"
    sub = parent + r"\run-" + uuid.uuid4().hex[:10]
    os.environ["BT_TEST_RUN_SUBKEY"] = sub
    old_spec = wi.launch_spec
    try:
        st = wi.autostart_status()
        assert st["ok"] and st["supported"] and st["state"] == "off" and not st["registered"]
        assert st["expected_target"] and st["target_exists"] is True

        r = wi.set_autostart(True)
        assert r["ok"] and r["status"]["state"] == "on" and r["status"]["enabled"]
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, sub) as k:
            raw, typ = winreg.QueryValueEx(k, wi.RUN_VALUE)
        spec = wi.launch_spec()
        assert raw == spec["command"] and typ == winreg.REG_SZ
        assert wi.autostart_status()["matches_current"] is True
        rec, rerr = wi._read_recorded_command(wi._state_subkey())
        assert rerr is None and rec == spec["command"]

        # 只收布尔值
        assert wi.set_autostart("C:\\evil.exe")["error"] == "bad_request"
        assert wi.set_autostart(1)["error"] == "bad_request"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, sub) as k:
            assert winreg.QueryValueEx(k, wi.RUN_VALUE)[0] == spec["command"]
        assert wi._read_recorded_command(wi._state_subkey())[0] == spec["command"]

        r = wi.set_autostart(False)
        assert r["ok"] and r["status"]["state"] == "off" and not r["status"]["registered"]
        assert wi._read_recorded_command(wi._state_subkey())[0] is None

        # 本软件登记过的旧位置（归属记录逐字相同）→ stale；可被新位置开启覆盖，也可关闭移除
        with tempfile.TemporaryDirectory() as td:
            app = os.path.join(td, "新 位 置")
            os.makedirs(app)
            exe = os.path.join(app, "BugTavern.exe")
            ico = os.path.join(app, "bugtavern.ico")
            io_open(exe, b"MZ")
            io_open(ico, b"ico")
            moved = wi.launch_spec(frozen=True, install_root=app, resource_root=app, executable=exe)
        assert raw != moved["command"]
        assert wi.set_autostart(True)["ok"]
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, sub) as k:
            assert winreg.QueryValueEx(k, wi.RUN_VALUE)[0] == spec["command"]
        wi.launch_spec = lambda: dict(moved)
        st = wi.autostart_status()
        assert st["state"] == "stale" and st["managed"] and st["recorded_matches"], st
        assert not st["matches_current"]
        assert st["registered_target"] == r"C:\旧 位置\BugTavern.exe" or st["registered_target"]
        # 旧项属于本软件 → 开启时用新精确命令覆盖并更新归属记录
        r = wi.set_autostart(True)
        assert r["ok"] and r["status"]["state"] == "on"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, sub) as k:
            assert winreg.QueryValueEx(k, wi.RUN_VALUE)[0] == moved["command"]
        assert wi._read_recorded_command(wi._state_subkey())[0] == moved["command"]
        # 换回旧 spec 看：登记过的新命令仍是 stale（归属证据），关闭能删掉
        wi.launch_spec = old_spec
        st = wi.autostart_status()
        assert st["state"] == "stale" and st["managed"] and st["recorded_matches"], st
        assert wi.set_autostart(False)["ok"]
        assert wi.autostart_status()["state"] == "off"
        assert wi._read_recorded_command(wi._state_subkey())[0] is None

        # 同名但不是本软件管理的项：不覆盖、不删除（不认 basename / 参数猜测 / 无证据旧路径）
        foreigners = [
            r'"C:\Windows\notepad.exe"',
            r'"C:\别 处\BugTavern.exe"',
            r'"C:\别 处\BugTavern.exe" --tray',
            r'"C:\Python\pythonw.exe" "C:\x\main.py" ui',
            r'C:\Python\python.exe C:\x\main.py ui',
            r'"C:\旧 位置\BugTavern.exe"',   # 没有归属记录 → 不能当作自己的旧项
        ]
        for foreign in foreigners:
            with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, sub, 0, winreg.KEY_SET_VALUE) as k:
                winreg.SetValueEx(k, wi.RUN_VALUE, 0, winreg.REG_SZ, foreign)
            st = wi.autostart_status()
            assert st["state"] == "conflict" and not st["managed"], (foreign, st)
            assert wi.set_autostart(True)["error"] == "foreign_value", foreign
            assert wi.set_autostart(False)["error"] == "foreign_value", foreign
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, sub) as k:
                assert winreg.QueryValueEx(k, wi.RUN_VALUE)[0] == foreign
            assert wi._read_recorded_command(wi._state_subkey())[0] is None
    finally:
        wi.launch_spec = old_spec
        _clean_env()
        _reg_delete_tree(sub)
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, parent)
        except OSError:
            pass

def test_desktop_shortcut_real_lnk_in_isolated_dirs():
    if not WIN:
        return
    # COM / Shell 在自定义 LOCALAPPDATA 下会建 Shell 缓存目录 —— 用本测试自己的临时
    # 环境包住，避免落到外层模拟真实目录。
    with isolated_env():
        _desktop_shortcut_real_lnk_impl()


def _desktop_shortcut_real_lnk_impl():
    with tempfile.TemporaryDirectory() as td:
        user_dir = os.path.join(td, "重定向 桌面 目录")
        public_dir = os.path.join(td, "公共 桌面 目录")
        os.makedirs(user_dir)
        os.makedirs(public_dir)
        os.environ["BT_TEST_DESKTOP_DIR"] = user_dir
        os.environ["BT_TEST_PUBLIC_DESKTOP_DIR"] = public_dir
        old_spec = wi.launch_spec
        try:
            # 默认走 Known Folder 分支：用替身 _known_folder 验证（不触发真实 Shell 向外层 LOCALAPPDATA 写缓存）
            for k in ("BT_TEST_DESKTOP_DIR", "BT_TEST_PUBLIC_DESKTOP_DIR"):
                os.environ.pop(k, None)
            real_known = wi._known_folder
            wi._known_folder = lambda fid: (user_dir if fid == wi.FOLDERID_DESKTOP
                                            else public_dir)
            try:
                ru, rp = wi.desktop_dirs()
            finally:
                wi._known_folder = real_known
            assert os.path.normcase(ru) == os.path.normcase(user_dir), ru
            assert os.path.normcase(rp) == os.path.normcase(public_dir), rp
            assert os.path.isabs(ru) and os.path.isabs(rp), (ru, rp)
            assert os.path.isdir(ru) and os.path.isdir(rp)
            os.environ["BT_TEST_DESKTOP_DIR"] = user_dir
            os.environ["BT_TEST_PUBLIC_DESKTOP_DIR"] = public_dir

            c = wi.desktop_shortcut_check()
            assert c["ok"] and c["exists"] is False and c["locations"] == []
            assert c["user_dir"] == os.path.abspath(user_dir)

            # 用「便携形态」的替身路径（含空格中文）创建真实 .lnk
            app_dir = os.path.join(td, "便携 应用 目录")
            os.makedirs(app_dir)
            exe = os.path.join(app_dir, "BugTavern.exe")
            ico = os.path.join(app_dir, "bugtavern.ico")
            pyw = os.path.join(app_dir, "pythonw.exe")
            io_open(exe, b"MZ")
            io_open(ico, b"ico")
            io_open(pyw, b"MZ")
            fake = {
                "frozen": True, "target": exe, "args": [], "args_str": "",
                "workdir": app_dir, "icon": ico, "icon_index": 0,
                "command": subprocess.list2cmdline([exe]), "missing": [],
            }
            wi.launch_spec = lambda: dict(fake)
            r = wi.create_desktop_shortcut()
            assert r["ok"], r
            lnk = os.path.join(user_dir, "BugTavern.lnk")
            assert r["path"] == lnk and os.path.isfile(lnk)
            assert not [f for f in os.listdir(user_dir) if f.endswith(".tmp.lnk")]
            ver = wi.verify_shortcut(lnk, fake)
            assert ver["ok"], ver
            assert ver["checks"] == {"target": True, "arguments": True, "working_dir": True, "icon": True}
            assert os.path.normcase(ver["actual"]["target"]) == os.path.normcase(exe)
            assert os.path.normcase(ver["actual"]["working_dir"]) == os.path.normcase(app_dir)
            assert os.path.normcase(ver["actual"]["icon"]) == os.path.normcase(ico)
            before = open(lnk, "rb").read()

            # 已存在：不重复创建、不覆盖
            c2 = wi.desktop_shortcut_check()
            assert c2["exists"] and [x["scope"] for x in c2["locations"]] == ["user"]
            assert c2["locations"][0]["kind"] == "managed" and not c2["has_conflict"]
            r2 = wi.create_desktop_shortcut()
            assert r2["ok"] is False and r2["error"] == "exists"
            assert open(lnk, "rb").read() == before
            assert sorted(os.listdir(user_dir)) == ["BugTavern.lnk"]

            # 公共桌面已有：即使当前用户桌面没有也不创建
            os.remove(lnk)
            io_open(os.path.join(public_dir, "BugTavern.lnk"), b"public-placeholder")
            c3 = wi.desktop_shortcut_check()
            assert c3["exists"] and [x["scope"] for x in c3["locations"]] == ["public"]
            assert c3["locations"][0]["kind"] == "conflict" and c3["has_conflict"]
            r3 = wi.create_desktop_shortcut()
            assert r3["ok"] is False and r3["error"] == "exists" and r3["has_conflict"]
            assert not os.path.exists(lnk), "公共桌面已有快捷方式时不能往用户桌面再建"
            # 两处都有：都列出来
            io_open(lnk, b"user-placeholder")
            c4 = wi.desktop_shortcut_check()
            assert sorted(x["scope"] for x in c4["locations"]) == ["public", "user"]
            assert c4["has_conflict"]
            # 同名占位文件不覆盖
            r4 = wi.create_desktop_shortcut()
            assert r4["error"] == "exists" and open(lnk, "rb").read() == b"user-placeholder"

            # 不同名字但指向 BugTavern 的快捷方式也算已有（不重复创建）
            os.remove(lnk)
            os.remove(os.path.join(public_dir, "BugTavern.lnk"))
            renamed = os.path.join(public_dir, "虫子酒馆 快捷方式.lnk")
            io_open(renamed, before)
            c5 = wi.desktop_shortcut_check()
            assert c5["exists"] and any(x["path"] == renamed for x in c5["locations"]), c5
            assert not c5["has_conflict"]
            r5b = wi.create_desktop_shortcut()
            assert r5b["ok"] is False and r5b["error"] == "exists"
            assert not os.path.exists(lnk), "其它名字的 BugTavern 快捷方式已存在时也不能再建"
            os.remove(renamed)

            # 同名但属于别家程序（精确字段不匹配）→ conflict，保留原文并阻止创建
            other_dir = os.path.join(td, "别 家 程 序")
            os.makedirs(other_dir)
            other_exe = os.path.join(other_dir, "BugTavern.exe")
            io_open(other_exe, b"MZ")
            os.makedirs(os.path.join(td, "别家 ico"), exist_ok=True)
            other_ico = os.path.join(td, "别家 ico", "other.ico")
            io_open(other_ico, b"ico")
            foreign_spec = {
                "frozen": True, "target": other_exe, "args": ["--tray"],
                "args_str": "--tray", "workdir": other_dir, "icon": other_ico,
                "icon_index": 0, "command": subprocess.list2cmdline([other_exe, "--tray"]),
                "missing": [],
            }
            wi._save_shell_link(lnk, foreign_spec)
            foreign_bytes = open(lnk, "rb").read()
            c6 = wi.desktop_shortcut_check()
            assert c6["exists"] and c6["has_conflict"], c6
            assert c6["locations"][0]["kind"] == "conflict"
            r6 = wi.create_desktop_shortcut()
            assert r6["ok"] is False and r6["error"] == "exists" and r6["has_conflict"]
            assert open(lnk, "rb").read() == foreign_bytes
            os.remove(lnk)

            # 不同名字、目标 basename 同叫 BugTavern.exe（带额外参数）或 python main.py ui
            # 的别家快捷方式 → 不能误判成已有
            foreign_lnk = os.path.join(public_dir, "别家程序.lnk")
            wi._save_shell_link(foreign_lnk, foreign_spec)
            py_foreign_spec = {
                "frozen": False, "target": pyw, "args": [os.path.join(td, "别家", "main.py"), "ui"],
                "args_str": subprocess.list2cmdline([os.path.join(td, "别家", "main.py"), "ui"]),
                "workdir": other_dir, "icon": pyw, "icon_index": 0,
                "command": "x", "missing": [],
            }
            py_foreign_lnk = os.path.join(public_dir, "别家脚本.lnk")
            wi._save_shell_link(py_foreign_lnk, py_foreign_spec)
            c7 = wi.desktop_shortcut_check()
            assert c7["ok"] and not c7["exists"] and c7["locations"] == [], c7
            assert not wi._shortcut_points_to_bugtavern(
                {"target": other_exe, "arguments": "--tray", "working_dir": other_dir,
                 "icon": other_ico, "icon_index": 0}, fake)
            assert not wi._shortcut_points_to_bugtavern(
                {"target": pyw, "arguments": subprocess.list2cmdline(
                    [os.path.join(td, "别家", "main.py"), "ui"]),
                 "working_dir": other_dir, "icon": pyw, "icon_index": 0}, fake)
            os.remove(foreign_lnk)
            os.remove(py_foreign_lnk)

            # 源码形态 spec + 缺失目标：创建前拒绝
            bad = dict(fake, target=os.path.join(app_dir, "missing.exe"),
                       missing=[os.path.join(app_dir, "missing.exe")])
            wi.launch_spec = lambda: dict(bad)
            r5 = wi.create_desktop_shortcut()
            assert r5["ok"] is False and r5["error"] == "target_missing"
            assert not os.path.exists(lnk)
            assert not os.listdir(user_dir)
        finally:
            wi.launch_spec = old_spec
            _clean_env()


def test_gui_bridge_accepts_no_paths_or_commands():
    from adapters import gui
    api = gui.GuiApi()
    for name in ("autostart_status", "set_autostart", "desktop_shortcut_check",
                 "create_desktop_shortcut"):
        assert callable(getattr(api, name)), name
    # 只收布尔值 / 无参数 —— 页面不能传命令或路径
    sig = inspect.signature(gui.GuiApi.set_autostart)
    assert list(sig.parameters) == ["self", "enabled"], sig
    assert len(inspect.signature(gui.GuiApi.desktop_shortcut_check).parameters) == 1
    assert len(inspect.signature(gui.GuiApi.create_desktop_shortcut).parameters) == 1
    assert len(inspect.signature(gui.GuiApi.autostart_status).parameters) == 1
    # 传字符串 / 路径一律拒绝
    for bad in ("C:\\x\\evil.exe", "cmd /c calc", True + 1, 1, None, ["a"]):
        r = api.set_autostart(bad)
        assert r["error"] == "bad_request", (bad, r)
    # HTTP API 不暴露这两个集成（只留给桌面壳桥）
    from adapters.web_api import Api as WebApi
    src = open(os.path.join(ROOT, "adapters", "web_api.py"), encoding="utf-8").read()
    assert "autostart" not in src and "desktop_shortcut" not in src and "win_integration" not in src


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("✓", name)
    if not WIN:
        print("（非 Windows，平台相关用例已跳过）")
    print("全部通过")