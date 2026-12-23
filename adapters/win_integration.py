# -*- coding: utf-8 -*-
"""☆外部：Windows 桌面集成（当前用户登录自动启动 + 当前用户桌面快捷方式）。

台账 #86 续（2026-12-23 用户定）：
  · 只在受信桌面壳（adapters/gui.py 的 JS 桥）里调用，只接受固定动作 / 布尔开关，
    不接受页面传入的命令或路径；HTTP API 不暴露。
  · 自动启动：HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run 的 `BugTavern` 值，
    按当前运行形态（源码 / 便携）生成带正确引号的启动命令；写后读回真实状态；
    关闭只删除由本软件管理的那一项（值名是 BugTavern 且命令是 BugTavern 自身）。
  · 桌面快捷方式：用 Windows Shell 的 IShellLinkW + IPersistFile 创建真实 .lnk；
    先只读检查系统已知文件夹里的「当前用户桌面」（跟随重定向）与「公共桌面」，已有就不动；
    缺失才在当前用户桌面创建 `BugTavern.lnk`，用临时文件 + 非覆盖改名避免撞车，并读回校验。
  · 测试替身（只由测试 harness 设环境变量，界面 / HTTP 无法触达）：BT_TEST_RUN_SUBKEY、
    BT_TEST_DESKTOP_DIR、BT_TEST_PUBLIC_DESKTOP_DIR —— 把注册表子键 / 两个桌面指到隔离位置，
    不碰用户真实启动项与真实桌面。
"""
from __future__ import annotations

import ctypes
import os
import re
import subprocess
import sys
import time

from adapters import runtime

RUN_SUBKEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "BugTavern"
# 归属证据：本软件写下启动项时，另在本软件自己的注册表位置记下当时写入的精确命令。
# 只有「当前精确命令」或「与这份记录逐字相同」的项才算本软件管理；其余一律冲突、保留不动。
STATE_SUBKEY = r"Software\BugTavern\Integration"
STATE_COMMAND_VALUE = "AutostartCommand"
SHORTCUT_NAME = "BugTavern.lnk"
SHORTCUT_DESC = "BugTavern"

FOLDERID_DESKTOP = "{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}"
FOLDERID_PUBLIC_DESKTOP = "{C4AA340D-F20F-4863-AFEF-F87EF2E6BA25}"
_CLSID_SHELL_LINK = "{00021401-0000-0000-C000-000000000046}"
_IID_ISHELLLINKW = "{000214F9-0000-0000-C000-000000000046}"
_IID_IPERSISTFILE = "{0000010b-0000-0000-C000-000000000046}"


# ---------- 启动命令（源码 / 便携；含空格中文路径正确加引号） ----------

def launch_spec(frozen=None, install_root=None, resource_root=None, executable=None) -> dict:
    """当前运行的启动规格：目标、参数、工作目录、图标、命令行（注册表 / 快捷方式共用）。

    可传参数用于测试受控替身路径（纯计算，不写盘）。
    """
    is_frozen = runtime.is_frozen() if frozen is None else bool(frozen)
    root = os.path.abspath(install_root or runtime.install_root())
    resource = os.path.abspath(resource_root or runtime.resource_root())
    if is_frozen:
        target = os.path.abspath(executable or runtime.exe_path() or os.path.join(root, "BugTavern.exe"))
        args = []
    else:
        exe_arg = os.path.abspath(executable or sys.executable)
        exe_dir = os.path.dirname(exe_arg)
        cands = [os.path.join(exe_dir, "pythonw.exe"),
                 os.path.join(root, ".venv", "Scripts", "pythonw.exe")]
        target = next((p for p in cands if os.path.isfile(p)), cands[0])
        args = [os.path.join(root, "main.py"), "ui"]
    icon = ""
    for cand in (os.path.join(resource, "bugtavern.ico"), os.path.join(resource, "bt.ico"),
                 os.path.join(root, "bugtavern.ico"), target):
        if os.path.isfile(cand):
            icon = cand
            break
    if not icon:
        icon = target
    check_paths = [target] + ([] if is_frozen else [args[0]])
    missing = [p for p in check_paths if not os.path.isfile(p)]
    command = subprocess.list2cmdline([target] + args)
    args_str = subprocess.list2cmdline(args) if args else ""
    return {
        "frozen": is_frozen,
        "target": target,
        "args": list(args),
        "args_str": args_str,
        "workdir": root,
        "icon": icon,
        "icon_index": 0,
        "command": command,
        "missing": missing,
    }


def _quote_tokens(cmd: str) -> list[str]:
    """粗略拆 Windows 命令行（只用于识别启动项是否本软件写的，不执行）。"""
    out = []
    for m in re.finditer(r'"([^"]*)"|(\S+)', cmd or ""):
        out.append(m.group(1) if m.group(1) is not None else m.group(2))
    return out


def _is_managed_command(cmd, spec: dict | None = None, recorded: str | None = None) -> bool:
    """启动项是否由本软件管理：只认精确命令，不做 basename / 参数猜测。

    · 与当前 launch_spec 的命令行逐字相同 → 本软件当前项；
    · 与开启时记下的归属证据（recorded）逐字相同 → 本软件登记过的旧项（用于移动目录后的 stale）；
    · 其它任何命令（包括同名 exe 带额外参数、任意 python main.py ui）都不是本软件。
    """
    if not cmd or not isinstance(cmd, str):
        return False
    if recorded and isinstance(recorded, str) and cmd == recorded:
        return True
    if spec is None:
        spec = launch_spec()
    return bool(spec and cmd == spec.get("command"))


def _registered_target(cmd):
    toks = _quote_tokens(cmd or "")
    return toks[0] if toks else ""


# ---------- 登录自动启动（HKCU\\...\\Run） ----------

def _run_subkey() -> str:
    return os.environ.get("BT_TEST_RUN_SUBKEY") or RUN_SUBKEY


def _state_subkey() -> str:
    env = os.environ.get("BT_TEST_STATE_SUBKEY")
    if env:
        return env
    run_test = os.environ.get("BT_TEST_RUN_SUBKEY")
    if run_test:
        # 测试只设了替代 Run 子键时，归属记录也放进该隔离根下，绝不写真实 HKCU\Software\BugTavern
        return run_test + r"\State"
    return STATE_SUBKEY


def _winreg():
    if sys.platform != "win32":
        return None
    try:
        import winreg
        return winreg
    except ImportError:
        return None


def _read_run_value(subkey: str):
    wr = _winreg()
    try:
        with wr.OpenKey(wr.HKEY_CURRENT_USER, subkey, 0, wr.KEY_READ) as k:
            val, _typ = wr.QueryValueEx(k, RUN_VALUE)
            return str(val), None
    except FileNotFoundError:
        return None, None
    except OSError as e:
        return None, ("read_failed", str(e))


def _read_recorded_command(subkey: str):
    wr = _winreg()
    try:
        with wr.OpenKey(wr.HKEY_CURRENT_USER, subkey, 0, wr.KEY_READ) as k:
            val, _typ = wr.QueryValueEx(k, STATE_COMMAND_VALUE)
            return str(val), None
    except FileNotFoundError:
        return None, None
    except OSError as e:
        return None, ("state_read_failed", str(e))


def _write_recorded_command(subkey: str, cmd: str):
    wr = _winreg()
    try:
        with wr.CreateKeyEx(wr.HKEY_CURRENT_USER, subkey, 0, wr.KEY_SET_VALUE) as k:
            wr.SetValueEx(k, STATE_COMMAND_VALUE, 0, wr.REG_SZ, cmd)
        return None
    except OSError as e:
        return ("state_write_failed", str(e))


def _delete_recorded_command(subkey: str):
    wr = _winreg()
    try:
        with wr.OpenKey(wr.HKEY_CURRENT_USER, subkey, 0, wr.KEY_SET_VALUE) as k:
            wr.DeleteValue(k, STATE_COMMAND_VALUE)
        return None
    except FileNotFoundError:
        return None
    except OSError as e:
        return ("state_delete_failed", str(e))


def _write_run_value(subkey: str, value: str):
    wr = _winreg()
    try:
        with wr.CreateKeyEx(wr.HKEY_CURRENT_USER, subkey, 0, wr.KEY_SET_VALUE) as k:
            wr.SetValueEx(k, RUN_VALUE, 0, wr.REG_SZ, value)
        return None
    except OSError as e:
        return ("write_failed", str(e))


def _delete_run_value(subkey: str):
    wr = _winreg()
    try:
        with wr.OpenKey(wr.HKEY_CURRENT_USER, subkey, 0, wr.KEY_SET_VALUE) as k:
            wr.DeleteValue(k, RUN_VALUE)
        return None
    except FileNotFoundError:
        return None
    except OSError as e:
        return ("delete_failed", str(e))


def autostart_status() -> dict:
    """读注册表真实状态（不靠缓存）：off / on / stale / target_missing / conflict。"""
    if sys.platform != "win32" or _winreg() is None:
        return {"ok": False, "supported": False, "error": "unsupported", "state": "unsupported"}
    spec = launch_spec()
    cmd, err = _read_run_value(_run_subkey())
    if err:
        return {"ok": False, "supported": True, "error": err[0], "detail": err[1],
                "state": "error", "expected_target": spec["target"],
                "target_exists": not spec["missing"], "missing": spec["missing"]}
    recorded, rerr = _read_recorded_command(_state_subkey())
    if rerr:
        return {"ok": False, "supported": True, "error": rerr[0], "detail": rerr[1],
                "state": "error", "expected_target": spec["target"],
                "target_exists": not spec["missing"], "missing": spec["missing"]}
    target_exists = not spec["missing"]
    registered = cmd is not None
    matches = registered and cmd == spec["command"]
    recorded_matches = registered and bool(recorded) and cmd == recorded
    managed = registered and _is_managed_command(cmd, spec=spec, recorded=recorded)
    reg_target = _registered_target(cmd) if registered else ""
    reg_target_exists = bool(reg_target and os.path.isfile(reg_target))
    if not registered:
        state = "off"
    elif matches:
        state = "on" if target_exists else "target_missing"
    elif not managed:
        state = "conflict"
    else:
        state = "stale"
    return {
        "ok": True,
        "supported": True,
        "state": state,
        "registered": registered,
        "enabled": state == "on",
        "matches_current": matches,
        "recorded_matches": recorded_matches,
        "managed": managed,
        "target_exists": target_exists,
        "expected_target": spec["target"],
        "registered_target": reg_target,
        "registered_target_exists": reg_target_exists if registered else False,
        "missing": spec["missing"],
    }


def set_autostart(enabled) -> dict:
    """开启 / 关闭当前用户登录自动启动；只收布尔值。写后读回核对。"""
    if not isinstance(enabled, bool):
        return {"ok": False, "error": "bad_request"}
    wr = _winreg()
    if sys.platform != "win32" or wr is None:
        return {"ok": False, "error": "unsupported"}
    subkey = _run_subkey()
    state_key = _state_subkey()
    spec = launch_spec()
    cmd, err = _read_run_value(subkey)
    if err:
        return {"ok": False, "error": err[0], "detail": err[1]}
    recorded, rerr = _read_recorded_command(state_key)
    if rerr:
        return {"ok": False, "error": rerr[0], "detail": rerr[1]}
    owned = cmd is not None and _is_managed_command(cmd, spec=spec, recorded=recorded)
    if enabled:
        if spec["missing"]:
            return {"ok": False, "error": "target_missing", "missing": spec["missing"]}
        if cmd is not None and not owned:
            return {"ok": False, "error": "foreign_value",
                    "registered_target": _registered_target(cmd)}
        werr = _write_run_value(subkey, spec["command"])
        if werr:
            return {"ok": False, "error": werr[0], "detail": werr[1]}
        merr = _write_recorded_command(state_key, spec["command"])
        if merr:
            # 归属记录没写成功 → 回滚启动项，避免留下无法确认归属的项
            if cmd is None:
                _delete_run_value(subkey)
            else:
                _write_run_value(subkey, cmd)
            return {"ok": False, "error": merr[0], "detail": merr[1]}
        st = autostart_status()
        if not st.get("ok") or st.get("state") != "on":
            return {"ok": False, "error": "readback_mismatch", "status": st}
        return {"ok": True, "status": st}
    # 关闭：只移除本软件管理的项（精确当前命令或开启时记下的归属命令）
    if cmd is None:
        derr = _delete_recorded_command(state_key)
        if derr:
            return {"ok": False, "error": derr[0], "detail": derr[1],
                    "status": autostart_status()}
        return {"ok": True, "status": autostart_status()}
    if not owned:
        return {"ok": False, "error": "foreign_value",
                "registered_target": _registered_target(cmd), "status": autostart_status()}
    derr = _delete_run_value(subkey)
    if derr:
        return {"ok": False, "error": derr[0], "detail": derr[1]}
    serr = _delete_recorded_command(state_key)
    if serr:
        return {"ok": False, "error": serr[0], "detail": serr[1],
                "status": autostart_status()}
    st = autostart_status()
    if not st.get("ok") or st.get("registered"):
        return {"ok": False, "error": "readback_mismatch", "status": st}
    return {"ok": True, "status": st}


# ---------- Windows 已知文件夹 / 桌面快捷方式 ----------

class _GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_uint32), ("Data2", ctypes.c_uint16),
                ("Data3", ctypes.c_uint16), ("Data4", ctypes.c_ubyte * 8)]


def _guid_struct(text: str):
    ole32 = ctypes.windll.ole32
    ole32.CLSIDFromString.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(_GUID)]
    ole32.CLSIDFromString.restype = ctypes.c_long
    g = _GUID()
    hr = ole32.CLSIDFromString(ctypes.c_wchar_p(text), ctypes.byref(g))
    if hr != 0:
        raise OSError("CLSIDFromString failed: %s (%r)" % (text, hr))
    return g


def _known_folder(folder_id: str) -> str:
    shell32 = ctypes.windll.shell32
    ole32 = ctypes.windll.ole32
    g = _guid_struct(folder_id)
    pw = ctypes.c_wchar_p()
    shell32.SHGetKnownFolderPath.argtypes = [ctypes.POINTER(_GUID), ctypes.c_uint32,
                                             ctypes.c_void_p, ctypes.POINTER(ctypes.c_wchar_p)]
    shell32.SHGetKnownFolderPath.restype = ctypes.c_long
    hr = shell32.SHGetKnownFolderPath(ctypes.byref(g), 0, None, ctypes.byref(pw))
    if hr != 0:
        raise OSError("SHGetKnownFolderPath failed: %s (0x%08x)" % (folder_id, hr & 0xffffffff))
    try:
        return ctypes.wstring_at(pw)
    finally:
        ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
        ole32.CoTaskMemFree(ctypes.cast(pw, ctypes.c_void_p))


def desktop_dirs():
    """(当前用户桌面, 公共桌面) —— 用系统 Known Folder（跟随重定向）；测试可用环境变量替身。"""
    user = os.environ.get("BT_TEST_DESKTOP_DIR") or _known_folder(FOLDERID_DESKTOP)
    public = os.environ.get("BT_TEST_PUBLIC_DESKTOP_DIR") or _known_folder(FOLDERID_PUBLIC_DESKTOP)
    return os.path.abspath(user), os.path.abspath(public)


def _shortcut_matches_spec(got: dict, spec: dict | None) -> bool:
    """只认完整精确匹配：目标 / 参数 / 工作目录 / 图标（含序号）都要与当前启动规格一致。

    不能只看 exe 名字或 python main.py ui —— 其它目录的同名程序、带额外参数的调用
    都不是本软件创建的快捷方式。
    """
    if not spec:
        return False
    return bool(
        _norm_path(got.get("target") or "") == _norm_path(spec.get("target") or "")
        and (got.get("arguments") or "") == (spec.get("args_str") or "")
        and _norm_path(got.get("working_dir") or "") == _norm_path(spec.get("workdir") or "")
        and _norm_path(got.get("icon") or "") == _norm_path(spec.get("icon") or "")
        and int(got.get("icon_index") or 0) == int(spec.get("icon_index") or 0)
    )


def _shortcut_points_to_bugtavern(got: dict, spec: dict | None) -> bool:
    return _shortcut_matches_spec(got, spec)


def _existing_shortcuts(user_dir: str, public_dir: str, spec: dict | None = None) -> list[dict]:
    out = []
    for scope, d in (("user", user_dir), ("public", public_dir)):
        fp = os.path.join(d, SHORTCUT_NAME)
        if os.path.exists(fp):
            # 同名快捷方式无论内容如何都保留：内容精确匹配才算本软件管理的；
            # 读不出 / 不是本软件创建的 → conflict，明确提示，绝不覆盖或当作自己的项。
            kind = "conflict"
            reason = "read_failed"
            if os.path.isfile(fp):
                try:
                    got = _read_shell_link(fp)
                    if _shortcut_matches_spec(got, spec):
                        kind = "managed"
                        reason = ""
                    else:
                        reason = "not_managed"
                except Exception:                  # noqa: BLE001
                    pass
            else:
                reason = "not_a_file"
            loc = {"scope": scope, "path": fp, "kind": kind}
            if reason:
                loc["reason"] = reason
            out.append(loc)
            continue
        # 同名没有：只把完整精确匹配当前启动规格的改名副本算作已有；
        # 不再凭 exe basename / main.py ui 猜测，避免误判其它程序的快捷方式。
        if not spec:
            continue
        try:
            names = sorted(os.listdir(d))
        except OSError:
            continue
        for nm in names[:400]:
            low = nm.lower()
            if not low.endswith(".lnk") or low == SHORTCUT_NAME.lower() or nm.startswith(".BugTavern-"):
                continue
            p = os.path.join(d, nm)
            if not os.path.isfile(p):
                continue
            try:
                got = _read_shell_link(p)
            except Exception:                      # noqa: BLE001
                continue
            if _shortcut_matches_spec(got, spec):
                out.append({"scope": scope, "path": p, "kind": "managed"})
                break
    return out


def desktop_shortcut_check() -> dict:
    """只读检测：当前用户桌面 / 公共桌面是否已有 BugTavern 快捷方式。"""
    if sys.platform != "win32":
        return {"ok": False, "error": "unsupported"}
    try:
        user_dir, public_dir = desktop_dirs()
    except OSError as e:
        return {"ok": False, "error": "desktop_lookup_failed", "detail": str(e)}
    try:
        spec = launch_spec()
    except Exception:                              # noqa: BLE001
        spec = None
    locs = _existing_shortcuts(user_dir, public_dir, spec)
    conflicts = [x for x in locs if x.get("kind") == "conflict"]
    return {"ok": True, "exists": bool(locs), "locations": locs,
            "has_conflict": bool(conflicts), "conflicts": conflicts,
            "user_dir": user_dir, "public_dir": public_dir}


# ---- COM: IShellLinkW + IPersistFile（纯 ctypes，不执行外部命令） ----

_HR = ctypes.c_long


def _vcall(ptr, idx: int, restype, argtypes, *args):
    pp = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))
    vtable = pp.contents
    fn = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtable[idx])
    return fn(ptr, *args)


def _check_hr(hr, what: str):
    if hr is not None and hr < 0:
        raise OSError("%s failed: 0x%08x" % (what, hr & 0xffffffff))


def _co_init():
    ole32 = ctypes.windll.ole32
    ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    ole32.CoInitializeEx.restype = ctypes.c_long
    hr = ole32.CoInitializeEx(None, 0x2)           # COINIT_APARTMENTTHREADED
    return hr in (0, 1), hr


def _co_uninit(did_init: bool):
    if did_init:
        ctypes.windll.ole32.CoUninitialize()


def _new_shell_link():
    ole32 = ctypes.windll.ole32
    ole32.CoCreateInstance.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32,
                                       ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    ole32.CoCreateInstance.restype = ctypes.c_long
    clsid = _guid_struct(_CLSID_SHELL_LINK)
    iid = _guid_struct(_IID_ISHELLLINKW)
    ptr = ctypes.c_void_p()
    hr = ole32.CoCreateInstance(ctypes.byref(clsid), None, 1, ctypes.byref(iid),
                                ctypes.byref(ptr))
    _check_hr(hr, "CoCreateInstance(ShellLink)")
    if not ptr.value:
        raise OSError("CoCreateInstance returned null")
    return ptr


def _query_interface(ptr, iid_text: str):
    iid = _guid_struct(iid_text)
    out = ctypes.c_void_p()
    hr = _vcall(ptr, 0, _HR, [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)],
                ctypes.byref(iid), ctypes.byref(out))
    _check_hr(hr, "QueryInterface")
    if not out.value:
        raise OSError("QueryInterface returned null")
    return out


def _release(ptr):
    try:
        if ptr and ptr.value:
            _vcall(ptr, 2, ctypes.c_ulong, [])
    except Exception:                              # noqa: BLE001
        pass


def _save_shell_link(path: str, spec: dict):
    did_init, hr0 = _co_init()
    if hr0 not in (0, 1) and hr0 != 0x80010106:    # RPC_E_CHANGED_MODE 也可继续用 COM
        raise OSError("CoInitializeEx failed: 0x%08x" % (hr0 & 0xffffffff))
    link = None
    pf = None
    try:
        link = _new_shell_link()
        for idx, val in ((20, spec["target"]), (9, spec["workdir"]),
                         (11, spec["args_str"]), (7, SHORTCUT_DESC),
                         (17, spec["icon"])):
            if idx == 17:
                hr = _vcall(link, 17, _HR, [ctypes.c_wchar_p, ctypes.c_int],
                            val, int(spec.get("icon_index") or 0))
            else:
                hr = _vcall(link, idx, _HR, [ctypes.c_wchar_p], val)
            _check_hr(hr, "IShellLinkW set #%d" % idx)
        # GetPath 里相对路径解析用不到，但 ShowCmd 设成正常窗口
        _check_hr(_vcall(link, 15, _HR, [ctypes.c_int], 1), "SetShowCmd")
        pf = _query_interface(link, _IID_IPERSISTFILE)
        _check_hr(_vcall(pf, 6, _HR, [ctypes.c_wchar_p, ctypes.c_int], path, 1),
                  "IPersistFile.Save")
    finally:
        _release(pf)
        _release(link)
        _co_uninit(did_init)


def _read_shell_link(path: str) -> dict:
    did_init, hr0 = _co_init()
    if hr0 not in (0, 1) and hr0 != 0x80010106:
        raise OSError("CoInitializeEx failed: 0x%08x" % (hr0 & 0xffffffff))
    link = None
    pf = None
    try:
        link = _new_shell_link()
        pf = _query_interface(link, _IID_IPERSISTFILE)
        _check_hr(_vcall(pf, 5, _HR, [ctypes.c_wchar_p, ctypes.c_int], path, 0),
                  "IPersistFile.Load")
        buf = ctypes.create_unicode_buffer(32768)
        _check_hr(_vcall(link, 3, _HR, [ctypes.c_wchar_p, ctypes.c_int, ctypes.c_int],
                         buf, 32768, 0), "GetPath")
        target = buf.value
        buf2 = ctypes.create_unicode_buffer(32768)
        _check_hr(_vcall(link, 10, _HR, [ctypes.c_wchar_p, ctypes.c_int], buf2, 32768),
                  "GetArguments")
        args = buf2.value
        buf3 = ctypes.create_unicode_buffer(32768)
        _check_hr(_vcall(link, 8, _HR, [ctypes.c_wchar_p, ctypes.c_int], buf3, 32768),
                  "GetWorkingDirectory")
        workdir = buf3.value
        buf4 = ctypes.create_unicode_buffer(32768)
        icon_idx = ctypes.c_int(0)
        _check_hr(_vcall(link, 16, _HR, [ctypes.c_wchar_p, ctypes.c_int,
                                         ctypes.POINTER(ctypes.c_int)],
                         buf4, 32768, ctypes.byref(icon_idx)), "GetIconLocation")
        return {"target": target, "arguments": args, "working_dir": workdir,
                "icon": buf4.value, "icon_index": int(icon_idx.value)}
    finally:
        _release(pf)
        _release(link)
        _co_uninit(did_init)


def _norm_path(p: str) -> str:
    return os.path.normcase(os.path.normpath(p)) if p else ""


def verify_shortcut(path: str, spec: dict | None = None) -> dict:
    """读回 .lnk 核对启动目标 / 参数 / 工作目录 / 图标；不修改文件。"""
    spec = spec or launch_spec()
    try:
        got = _read_shell_link(path)
    except Exception as e:                         # noqa: BLE001
        return {"ok": False, "error": "read_failed", "detail": str(e)}
    checks = {
        "target": _norm_path(got["target"]) == _norm_path(spec["target"]),
        "arguments": (got["arguments"] or "") == (spec["args_str"] or ""),
        "working_dir": _norm_path(got["working_dir"]) == _norm_path(spec["workdir"]),
        "icon": (_norm_path(got["icon"]) == _norm_path(spec["icon"])
                 and int(got["icon_index"]) == int(spec.get("icon_index") or 0)),
    }
    exact = _shortcut_matches_spec(got, spec)
    assert exact == all(checks.values())
    return {"ok": all(checks.values()), "checks": checks, "actual": got,
            "expected": {"target": spec["target"], "arguments": spec["args_str"],
                         "working_dir": spec["workdir"], "icon": spec["icon"],
                         "icon_index": spec.get("icon_index") or 0}}


def create_desktop_shortcut() -> dict:
    """在当前用户桌面创建 BugTavern.lnk（无参数；存在就不创建不覆盖）。"""
    if sys.platform != "win32":
        return {"ok": False, "error": "unsupported"}
    pre = desktop_shortcut_check()
    if not pre.get("ok"):
        return pre
    if pre.get("exists"):
        return {"ok": False, "error": "exists", "locations": pre.get("locations", []),
                "has_conflict": bool(pre.get("has_conflict")),
                "user_dir": pre.get("user_dir", ""), "public_dir": pre.get("public_dir", "")}
    spec = launch_spec()
    if spec["missing"]:
        return {"ok": False, "error": "target_missing", "missing": spec["missing"]}
    user_dir = pre["user_dir"]
    if not os.path.isdir(user_dir):
        return {"ok": False, "error": "desktop_missing", "user_dir": user_dir}
    dest = os.path.join(user_dir, SHORTCUT_NAME)
    tmp = os.path.join(user_dir, ".BugTavern-%d-%d.tmp.lnk" % (os.getpid(), time.time_ns()))
    try:
        _save_shell_link(tmp, spec)
        ver = verify_shortcut(tmp, spec)
        if not ver.get("ok"):
            return {"ok": False, "error": "verify_failed", "verification": ver}
        try:
            os.rename(tmp, dest)                  # 目标已存在会失败，不覆盖
        except FileExistsError:
            return {"ok": False, "error": "exists",
                    "locations": [{"scope": "user", "path": dest}],
                    "user_dir": user_dir, "public_dir": pre.get("public_dir", "")}
        except OSError as e:
            return {"ok": False, "error": "create_failed", "detail": str(e)}
    except Exception as e:                         # noqa: BLE001
        return {"ok": False, "error": "create_failed", "detail": str(e)}
    finally:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
    ver = verify_shortcut(dest, spec)
    if not ver.get("ok"):
        try:
            os.remove(dest)
        except OSError:
            pass
        return {"ok": False, "error": "verify_failed", "verification": ver}
    return {"ok": True, "path": dest, "verification": ver,
            "locations": [{"scope": "user", "path": dest}]}