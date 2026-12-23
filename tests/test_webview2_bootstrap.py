# -*- coding: utf-8 -*-
"""#86：WebView2 缺失时的「说明 → 同意 → 下载 → 校验 → 安装 → 复检」流程测试。

全部用注入的假探测器 / 假对话框 / 假下载器 / 假校验器 / 假安装器模拟，
不联网、不弹真实对话框、不碰本机注册表与真实 WebView2 环境。
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from adapters import webview2                                           # noqa: E402


def _fake_file(created):
    def _mk():
        d = tempfile.mkdtemp(prefix="bt_wv2_fake_")
        p = os.path.join(d, "MicrosoftEdgeWebView2Setup.exe")
        with open(p, "wb") as f:
            f.write(b"fake-bootstrapper")
        created.append(p)
        return p
    return _mk


def test_installed_short_circuits_without_prompt_or_network():
    calls = []
    ok = webview2.ensure_runtime(
        detect=lambda: True,
        prompt_consent=lambda: calls.append("consent") or True,
        download=lambda: calls.append("download"),
        verify=lambda p: calls.append("verify"),
        install=lambda p: calls.append("install"),
        prompt_fail=lambda r: calls.append("fail") or False,
        log=calls.append)
    assert ok is True and calls == [], calls


def test_refusal_means_zero_download_zero_install():
    calls = []
    ok = webview2.ensure_runtime(
        "zh-CN",
        detect=lambda: False,
        prompt_consent=lambda: calls.append("consent") or False,
        download=lambda: calls.append("download"),
        verify=lambda p: calls.append("verify"),
        install=lambda p: calls.append("install"),
        prompt_fail=lambda r: calls.append("fail") or False,
        log=calls.append)
    assert ok is False
    assert calls[0] == "consent" and "download" not in calls and "verify" not in calls and "install" not in calls
    assert any("declined" in str(c) for c in calls)


def test_consent_then_download_verify_install_and_recheck_success():
    created = []
    state = {"detect": 0}
    seen = []

    def detect():
        state["detect"] += 1
        return state["detect"] > 1                    # 首次没装；装完后复检通过

    def verify(p):
        assert os.path.isfile(p), "verify 时文件应存在"
        seen.append(("verify", p))

    def install(p):
        assert os.path.isfile(p), "install 时文件应存在"
        seen.append(("install", p))

    ok = webview2.ensure_runtime(
        "en",
        detect=detect,
        prompt_consent=lambda: (seen.append(("consent",)), True)[1],
        download=_fake_file(created),
        verify=verify, install=install,
        prompt_fail=lambda r: seen.append(("fail", r)) or False,
        log=lambda m: None)
    assert ok is True
    assert [x[0] for x in seen] == ["consent", "verify", "install"], seen
    assert created and not os.path.exists(os.path.dirname(created[0])), "安装后临时目录应清理"


def test_network_failure_offers_retry_and_succeeds_second_time():
    created = []
    attempts = {"download": 0, "fail": []}
    state = {"detect": 0}

    def download():
        attempts["download"] += 1
        if attempts["download"] == 1:
            raise RuntimeError("网络下载失败（URLError: offline）")
        return _fake_file(created)()

    def detect():
        state["detect"] += 1
        return state["detect"] > 1

    consents = []
    ok = webview2.ensure_runtime(
        detect=detect,
        prompt_consent=lambda: consents.append(1) or True,
        download=download,
        verify=lambda p: None, install=lambda p: None,
        prompt_fail=lambda reason: attempts["fail"].append(reason) or True,
        log=lambda m: None)
    assert ok is True
    assert len(consents) == 1, "重试不应再次弹同意框"
    assert attempts["download"] == 2 and len(attempts["fail"]) == 1 and "网络下载失败" in attempts["fail"][0]


def test_signature_failure_then_exit():
    calls = []
    created = []
    ok = webview2.ensure_runtime(
        "zh-CN",
        detect=lambda: False,
        prompt_consent=lambda: True,
        download=_fake_file(created),
        verify=lambda p: (_ for _ in ()).throw(RuntimeError("数字签名无效或不受信任（HashMismatch）")),
        install=lambda p: calls.append("install"),
        prompt_fail=lambda reason: calls.append(("fail", reason)) or False,
        log=lambda m: None)
    assert ok is False
    assert "install" not in calls, "校验失败绝不能运行安装程序"
    assert any(isinstance(c, tuple) and "数字签名" in c[1] for c in calls)
    assert created and not os.path.exists(os.path.dirname(created[0]))


def test_install_failure_then_retry_recheck_failure_then_cancel():
    created = []
    attempt = {"install": 0, "fail": []}
    state = {"detect": 0}

    def install(p):
        attempt["install"] += 1
        if attempt["install"] == 1:
            raise RuntimeError("安装程序返回错误码 1")

    def detect():
        state["detect"] += 1
        return state["detect"] > 2          # 前两次都不通过（含安装后复检）；第三次才通过

    ok = webview2.ensure_runtime(
        detect=detect,
        prompt_consent=lambda: True,
        download=_fake_file(created),
        verify=lambda p: None, install=install,
        prompt_fail=lambda reason: attempt["fail"].append(reason) or True,
        log=lambda m: None)
    assert ok is True
    assert attempt["install"] == 3             # 安装失败重试一次；复检失败后再完整重试一次
    assert len(attempt["fail"]) == 2
    assert "安装程序返回错误码" in attempt["fail"][0] and "复检" in attempt["fail"][1]


def test_recheck_failure_then_cancel_does_not_loop_forever():
    created = []
    fails = []
    ok = webview2.ensure_runtime(
        "zh-CN",
        detect=lambda: False,
        prompt_consent=lambda: True,
        download=_fake_file(created),
        verify=lambda p: None, install=lambda p: None,
        prompt_fail=lambda reason: fails.append(reason) or False,
        log=lambda m: None)
    assert ok is False and len(fails) == 1 and "复检" in fails[0]


def test_download_host_allowlist_and_text_keys():
    assert webview2._host_allowed("go.microsoft.com")
    assert webview2._host_allowed("msedge.sf.dl.delivery.mp.microsoft.com")
    assert not webview2._host_allowed("evil-microsoft.com")
    assert not webview2._host_allowed("example.com")
    for lang in ("zh-CN", "zh-TW", "en"):
        s = webview2._strings(lang)
        assert all(k in s for k in ("title", "consent", "fail_title", "fail"))
        txt = s["consent"].format(url=webview2.BOOTSTRAPPER_URL)
        assert webview2.BOOTSTRAPPER_URL in txt and "https://" in txt
        assert "Microsoft" in txt


if __name__ == "__main__":
    test_installed_short_circuits_without_prompt_or_network()
    print("✓ test_installed_short_circuits_without_prompt_or_network")
    test_refusal_means_zero_download_zero_install()
    print("✓ test_refusal_means_zero_download_zero_install")
    test_consent_then_download_verify_install_and_recheck_success()
    print("✓ test_consent_then_download_verify_install_and_recheck_success")
    test_network_failure_offers_retry_and_succeeds_second_time()
    print("✓ test_network_failure_offers_retry_and_succeeds_second_time")
    test_signature_failure_then_exit()
    print("✓ test_signature_failure_then_exit")
    test_install_failure_then_retry_recheck_failure_then_cancel()
    print("✓ test_install_failure_then_retry_recheck_failure_then_cancel")
    test_recheck_failure_then_cancel_does_not_loop_forever()
    print("✓ test_recheck_failure_then_cancel_does_not_loop_forever")
    test_download_host_allowlist_and_text_keys()
    print("✓ test_download_host_allowlist_and_text_keys")
