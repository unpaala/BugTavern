# -*- coding: utf-8 -*-
"""☆外部：Microsoft Edge WebView2 运行时检测与经同意的按需安装（台账 #86，2026-12-22）。

口径：
  · 桌面窗口启动前先查 WebView2 Runtime 是否已装（微软文档口径：注册表 pv 存在且 > 0.0.0.0；
    per-machine 两处 + per-user 一处）；
  · 没装时用**独立于 WebView2 的原生 Win32 对话框**（MessageBoxW）说明组件、发布方（Microsoft）、
    官方下载地址、安装目的与「按当前用户安装、不请求管理员权限」；默认按钮是「否」；
  · 用户明确同意（点「是」）之前**零下载、零安装**；拒绝或取消直接退出；
  · 同意后只从微软官方 HTTPS 链接下载 Evergreen Bootstrapper；下载后复验最终 URL 仍是
    HTTPS + 微软域名；用 Windows Authenticode（PowerShell Get-AuthenticodeSignature）校验
    签名有效且签发者为 Microsoft Corporation；
  · 以普通用户直接运行安装程序 `/silent /install`（微软文档：不提权 = 按用户安装；
    绝不 runas / 静默提权）；完成后复检注册表，通过则自动继续；
  · 断网 / 签名不符 / 安装失败 / 复检失败：原生对话框给「重试」与「取消（退出）」两个出口。
本模块不依赖 pywebview（检测在导入 webview 之前做；提示是纯 user32）。
"""
from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import tempfile
import time
import urllib.parse
import urllib.request

from core.locales import normalize_locale
from core.version import __version__

# 微软官方 Evergreen Bootstrapper 链接（learn.microsoft.com/en-us/microsoft-edge/webview2/concepts/distribution）
BOOTSTRAPPER_URL = "https://go.microsoft.com/fwlink/p/?LinkId=2124703"
ALLOWED_DOWNLOAD_DOMAINS = ("microsoft.com", "windowsupdate.com")
MAX_DOWNLOAD_BYTES = 100 * 1024 * 1024
WEBVIEW2_CLIENT_GUID = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"

TITLE = "BugTavern"
IDYES, IDNO, IDCANCEL, IDRETRY = 6, 7, 2, 4
MB_YESNO = 0x00000004
MB_RETRYCANCEL = 0x00000005
MB_ICONQUESTION = 0x00000020
MB_ICONERROR = 0x00000010
MB_DEFBUTTON2 = 0x00000100
MB_SETFOREGROUND = 0x00010000

_TEXT = {
    "zh-CN": {
        "title": "BugTavern · 需要 Microsoft Edge WebView2 运行时",
        "consent": (
            "BugTavern 的桌面窗口需要「Microsoft Edge WebView2 运行时」，这台电脑上还没有安装。\n\n"
            "· 组件：Microsoft Edge WebView2 Runtime（Evergreen Bootstrapper）\n"
            "· 发布方：Microsoft Corporation（微软官方）\n"
            "· 下载地址：{url}（微软官方 HTTPS 链接）\n"
            "· 安装目的：只安装 WebView2 运行时，供 BugTavern 显示桌面窗口；\n"
            "  按当前用户安装，不请求管理员权限，不修改系统设置。\n\n"
            "点「是」：从微软官方下载，校验数字签名有效且由 Microsoft 发布后安装，装好会自动继续。\n"
            "点「否」：不联网、不下载、不安装，直接退出。"),
        "fail_title": "BugTavern · WebView2 安装未完成",
        "fail": (
            "WebView2 运行时还没有装好：\n{reason}\n\n"
            "可以点「重试」再试一次（重新下载 / 校验 / 安装），或点「取消」退出 BugTavern。\n"
            "BugTavern 不会请求管理员权限，也不会安装其它组件。"),
    },
    "zh-TW": {
        "title": "BugTavern · 需要 Microsoft Edge WebView2 執行階段",
        "consent": (
            "BugTavern 的桌面視窗需要「Microsoft Edge WebView2 執行階段」，這台電腦上尚未安裝。\n\n"
            "· 元件：Microsoft Edge WebView2 Runtime（Evergreen Bootstrapper）\n"
            "· 發行者：Microsoft Corporation（微軟官方）\n"
            "· 下載網址：{url}（微軟官方 HTTPS 連結）\n"
            "· 安裝目的：只安裝 WebView2 執行階段，供 BugTavern 顯示桌面視窗；\n"
            "  以目前使用者安裝，不要求系統管理員權限，不修改系統設定。\n\n"
            "按「是」：從微軟官方下載，驗證數位簽章有效且由 Microsoft 發行後安裝，完成後會自動繼續。\n"
            "按「否」：不連網、不下載、不安裝，直接結束。"),
        "fail_title": "BugTavern · WebView2 安裝未完成",
        "fail": (
            "WebView2 執行階段尚未安裝完成：\n{reason}\n\n"
            "可以按「重試」再試一次（重新下載 / 驗證 / 安裝），或按「取消」結束 BugTavern。\n"
            "BugTavern 不會要求系統管理員權限，也不會安裝其他元件。"),
    },
    "en": {
        "title": "BugTavern · Microsoft Edge WebView2 Runtime required",
        "consent": (
            "BugTavern's desktop window needs the Microsoft Edge WebView2 Runtime, which is not installed on this PC.\n\n"
            "· Component: Microsoft Edge WebView2 Runtime (Evergreen Bootstrapper)\n"
            "· Publisher: Microsoft Corporation\n"
            "· Download URL: {url} (official Microsoft HTTPS link)\n"
            "· Purpose: install only the WebView2 Runtime so BugTavern can show its desktop window;\n"
            "  installed for the current user, no administrator rights requested, no system settings changed.\n\n"
            "Yes: download from Microsoft, verify the signature is valid and issued by Microsoft, install, then continue automatically.\n"
            "No: no network access, no download, no installation; BugTavern exits."),
        "fail_title": "BugTavern · WebView2 installation not finished",
        "fail": (
            "The WebView2 Runtime is still not available:\n{reason}\n\n"
            "Choose Retry to try again (download / verify / install), or Cancel to exit BugTavern.\n"
            "BugTavern never requests administrator rights and installs nothing else."),
    },
}


def _strings(locale) -> dict:
    code = normalize_locale(locale)
    return _TEXT.get(code) or _TEXT["zh-CN"]


def _append_log(msg: str) -> None:
    """便携版把引导过程写用户目录 logs/webview2.log；任何失败都吞掉。"""
    try:
        from adapters import runtime
        if not runtime.is_frozen() and not os.environ.get("BT_WEBVIEW2_LOG"):
            return
        d = runtime.log_dir()
        with open(os.path.join(d, "webview2.log"), "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S") + " [webview2] " + str(msg) + "\n")
    except Exception:                              # noqa: BLE001
        pass


# ---------------- 检测 ----------------
def _registry_paths():
    import winreg
    return (
        (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\EdgeUpdate\Clients" + "\\" + WEBVIEW2_CLIENT_GUID),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients" + "\\" + WEBVIEW2_CLIENT_GUID),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\EdgeUpdate\Clients" + "\\" + WEBVIEW2_CLIENT_GUID),
    )


def installed_version() -> str:
    """已安装的 WebView2 Runtime 版本；没装返回空串（按微软文档：pv 非空且不是 0.0.0.0）。"""
    try:
        import winreg
    except ImportError:
        return ""
    for root, path in _registry_paths():
        try:
            with winreg.OpenKey(root, path) as k:
                pv, _typ = winreg.QueryValueEx(k, "pv")
        except OSError:
            continue
        pv = str(pv or "").strip()
        if pv and pv != "0.0.0.0":
            return pv
    # 开发/测试可用微软自己的环境变量指向固定版本运行时
    folder = os.environ.get("WEBVIEW2_BROWSER_EXECUTABLE_FOLDER") or ""
    if folder:
        for name in ("msedgewebview2.exe", "msedge.exe"):
            if os.path.isfile(os.path.join(folder, name)):
                return "env"
    return ""


def is_installed() -> bool:
    return bool(installed_version())


# ---------------- 原生对话框（不依赖 WebView2） ----------------
def _message_box(text: str, title: str, flags: int) -> int:
    try:
        u32 = ctypes.windll.user32
        u32.MessageBoxW.restype = ctypes.c_int
        u32.MessageBoxW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint]
        return int(u32.MessageBoxW(None, text, title, flags))
    except Exception:                              # noqa: BLE001
        return IDNO


def ask_consent(locale) -> bool:
    """原生是/否对话框；默认按钮「否」。只有明确点「是」才返回 True。"""
    s = _strings(locale)
    btn = _message_box(s["consent"].format(url=BOOTSTRAPPER_URL), s["title"],
                       MB_YESNO | MB_ICONQUESTION | MB_DEFBUTTON2 | MB_SETFOREGROUND)
    return btn == IDYES


def ask_retry(locale, reason: str) -> bool:
    """失败后：重试返回 True；取消/关闭返回 False。"""
    s = _strings(locale)
    btn = _message_box(s["fail"].format(reason=reason), s["fail_title"],
                       MB_RETRYCANCEL | MB_ICONERROR | MB_DEFBUTTON2 | MB_SETFOREGROUND)
    return btn == IDRETRY


# ---------------- 下载 / 校验 / 安装 ----------------
def _host_allowed(host: str) -> bool:
    host = (host or "").lower().rstrip(".")
    return any(host == d or host.endswith("." + d) for d in ALLOWED_DOWNLOAD_DOMAINS)


def download_bootstrapper(url: str = BOOTSTRAPPER_URL, timeout: int = 30) -> str:
    """从微软官方 HTTPS 下载 Evergreen Bootstrapper 到临时目录，返回 exe 路径；失败抛 RuntimeError。"""
    req = urllib.request.Request(url, headers={"User-Agent": "BugTavern/" + __version__})
    tmpd = tempfile.mkdtemp(prefix="BugTavern-webview2-")
    dest = os.path.join(tmpd, "MicrosoftEdgeWebView2Setup.exe")
    try:
        try:
            resp = urllib.request.urlopen(req, timeout=timeout)
        except Exception as e:                     # noqa: BLE001
            raise RuntimeError("网络下载失败（%s: %s）" % (type(e).__name__, e))
        with resp:
            final = resp.geturl()
            parsed = urllib.parse.urlparse(final)
            if parsed.scheme.lower() != "https":
                raise RuntimeError("下载地址不是 HTTPS：%s" % final)
            if not _host_allowed(parsed.hostname or ""):
                raise RuntimeError("下载来源不是微软官方域名：%s" % (parsed.hostname or ""))
            total = 0
            with open(dest, "wb") as f:
                while True:
                    try:
                        chunk = resp.read(65536)
                    except Exception as e:         # noqa: BLE001
                        raise RuntimeError("下载中断（%s: %s）" % (type(e).__name__, e))
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > MAX_DOWNLOAD_BYTES:
                        raise RuntimeError("下载文件超过大小上限（%d 字节）" % MAX_DOWNLOAD_BYTES)
                    f.write(chunk)
        if total <= 0 or not os.path.isfile(dest):
            raise RuntimeError("下载结果为空")
        return dest
    except Exception:
        shutil.rmtree(tmpd, ignore_errors=True)
        raise


_PS_VERIFY = (
    "$ErrorActionPreference = 'Stop';"
    "$s = Get-AuthenticodeSignature -LiteralPath $env:BT_SIG_FILE;"
    "if (-not $s -or $s.Status -ne 'Valid' -or -not $s.SignerCertificate) {"
    "  Write-Output ('STATUS:' + [string]$s.Status); exit 3 }"
    "$subj = [string]$s.SignerCertificate.Subject;"
    "if ($subj -match 'O=Microsoft Corporation' -or $subj -match 'CN=Microsoft Corporation') {"
    "  Write-Output 'OK'; exit 0 }"
    "Write-Output ('PUBLISHER:' + $subj); exit 4"
)


def verify_signature(path: str, timeout: int = 45) -> None:
    """Authenticode 校验：签名有效（Windows 信任链）且签发者为 Microsoft Corporation；否则抛 RuntimeError。"""
    if os.name != "nt":
        raise RuntimeError("只能在 Windows 上校验签名")
    env = dict(os.environ)
    env["BT_SIG_FILE"] = os.path.abspath(path)
    try:
        p = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                            "-Command", _PS_VERIFY],
                           env=env, capture_output=True, timeout=timeout,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception as e:                         # noqa: BLE001
        raise RuntimeError("无法运行数字签名校验（%s: %s）" % (type(e).__name__, e))
    out = p.stdout.decode("utf-8", "replace").strip() or p.stdout.decode("mbcs", "replace").strip()
    if p.returncode == 0 and out.endswith("OK"):
        return
    if p.returncode == 3:
        raise RuntimeError("数字签名无效或不受信任（%s）" % (out.splitlines()[-1] if out else "未知状态"))
    if p.returncode == 4:
        raise RuntimeError("数字签名有效，但发布者不是 Microsoft Corporation（%s）" % (out.splitlines()[-1] if out else "未知发布者"))
    raise RuntimeError("数字签名校验失败（退出码 %s）" % p.returncode)


def run_installer(path: str, timeout: int = 600) -> None:
    """以普通用户运行 Evergreen Bootstrapper（不提权）；微软文档：非提权即按当前用户安装。"""
    try:
        p = subprocess.run([path, "/silent", "/install"], timeout=timeout,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        raise RuntimeError("安装程序超时（%d 秒）" % timeout)
    except Exception as e:                         # noqa: BLE001
        raise RuntimeError("安装程序无法启动（%s: %s）" % (type(e).__name__, e))
    if p.returncode != 0:
        raise RuntimeError("安装程序返回错误码 %d" % int(p.returncode))


def ensure_runtime(locale=None, *, detect=None, prompt_consent=None, download=None,
                   verify=None, install=None, prompt_fail=None, log=None) -> bool:
    """桌面窗口启动前调用：已装返回 True；没装则走「说明→同意→下载→校验→安装→复检」。

    所有外部动作都可注入（测试用假实现模拟拒绝 / 断网 / 签名错 / 安装失败 / 成功复检），
    默认使用真实实现。拒绝或取消返回 False（调用方退出，不继续开窗口）。
    """
    log = log or _append_log
    detect = detect or is_installed
    prompt_consent = prompt_consent or (lambda: ask_consent(locale))
    download = download or download_bootstrapper
    verify = verify or verify_signature
    install = install or run_installer
    prompt_fail = prompt_fail or (lambda reason: ask_retry(locale, reason))

    try:
        if detect():
            return True
    except Exception as e:                         # noqa: BLE001
        log("detect failed: %r" % (e,))
    if not prompt_consent():
        log("user declined / cancelled; zero download, zero install")
        return False
    while True:
        downloaded = None
        try:
            downloaded = download()
            log("downloaded bootstrapper")
            verify(downloaded)
            log("signature ok (valid, Microsoft publisher)")
            install(downloaded)
            log("installer finished")
        except Exception as e:                     # noqa: BLE001
            reason = str(e) or type(e).__name__
            log("attempt failed: " + reason)
            if prompt_fail(reason):
                continue
            log("user chose to exit after failure")
            return False
        finally:
            if downloaded:
                shutil.rmtree(os.path.dirname(os.path.abspath(downloaded)), ignore_errors=True)
        try:
            ok = bool(detect())
        except Exception as e:                     # noqa: BLE001
            log("recheck failed: %r" % (e,))
            ok = False
        if ok:
            log("recheck ok; continuing startup")
            return True
        reason = "安装程序已结束，但复检没有发现 WebView2 运行时（可检查网络后重试）。"
        if locale and normalize_locale(locale) == "en":
            reason = "The installer finished, but the WebView2 Runtime was still not detected on recheck."
        elif locale and normalize_locale(locale) == "zh-TW":
            reason = "安裝程式已結束，但重新檢查仍未偵測到 WebView2 執行階段。"
        log("recheck still missing")
        if prompt_fail(reason):
            continue
        log("user chose to exit after failed recheck")
        return False
