# -*- coding: utf-8 -*-
"""☆外部：本机用户偏好（用户名 + 全局用户池 + 注入模板等）。落在配置目录 `settings.json`。

口径（2026-12-03 用户）：设置里可任意改用户名并长期保存；新建卡片的作者、
界面上改卡片的修改人，都记这个名字。Agent 走 CLI/HTTP 时显式传 `--as agent:名字`，
不会混成用户的名字。

台账 #84（2026-12-20 用户）：用户名系统改成**全局用户池** ——
  · `members` = 用户池 [{name, kind}]，kind 是 user（普通用户）/ agent（AI Agent）；
  · `user_name`（我的用户名）一定是池子里的普通用户：不能删、不能改成 AI Agent；
  · 用户名框只决定「我是池子里的谁」（不在池里就建一位普通用户），不动任何卡片；
    给一个人改名要去用户管理里改（所有仓库成员 + 卡片指派一起换）。
  规则在 core/projects/members.py，这里只管存盘。
台账 #85（2026-12-21 用户）：界面语言 `locale`（zh-CN / zh-TW / en）也存这里 ——
  读的时候宽容（认不出的值回落简体，不改盘），存的时候严格（只收三个规范码）；规则在 core/locales.py。
"""
from __future__ import annotations

import contextlib
import json
import os
import tempfile
import threading
import time

from .workspaces import config_dir

from core.projects import members as member_rules
from core.locales import DEFAULT_LOCALE, check_locale, normalize_locale
from core.projects.catalog import clean_custom_templates

_MAX_TEMPLATE = 4000
_MAX_DIR = 500

# 同一进程里可能有多个 UserSettings 指向同一个文件（HTTP 多线程 / 测试 / CLI），
# 读改写必须串行，否则会互相覆盖字段、抢同一个 .tmp 文件。
_LOCKS_GUARD = threading.Lock()
_LOCKS: dict[str, threading.RLock] = {}


def _path_lock(path: str) -> threading.RLock:
    key = os.path.normcase(os.path.abspath(path))
    with _LOCKS_GUARD:
        lock = _LOCKS.get(key)
        if lock is None:
            lock = _LOCKS[key] = threading.RLock()
        return lock


@contextlib.contextmanager
def _file_lock(path: str):
    """跨进程互斥（Windows msvcrt 字节锁；其它平台 fcntl）。锁文件常驻配置目录，不删。"""
    lock_path = path + ".lock"
    os.makedirs(os.path.dirname(os.path.abspath(lock_path)), exist_ok=True)
    f = open(lock_path, "a+b")
    locked = False
    try:
        if os.name == "nt":
            import msvcrt
            if os.path.getsize(lock_path) == 0:
                f.write(b"0")
                f.flush()
            deadline = time.monotonic() + 10.0
            while True:
                try:
                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                    locked = True
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError("settings lock timeout")
                    time.sleep(0.005)
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_EX)
            locked = True
        yield
    finally:
        try:
            if locked:
                if os.name == "nt":
                    import msvcrt
                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(f.fileno(), fcntl.LOCK_UN)
        finally:
            f.close()


def _replace_retry(src: str, dst: str):
    """Windows 上杀软 / 外部读句柄可能短暂挡住 os.replace；短暂重试，仍失败再抛。"""
    delay = 0.01
    for i in range(12):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if i == 11:
                raise
            time.sleep(delay)
            delay = min(delay * 1.8, 0.15)


class UserSettings:
    def __init__(self, path: str | None = None):
        self.path = path or os.path.join(config_dir(), "settings.json")
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)

    def _load_unlocked(self) -> tuple[dict, bool]:
        """读盘（调用方已持锁）。返回 (数据, 文件是否可读)；文件不存在 / 解析失败按空配置。"""
        empty = {"user_name": "", "members": [], "ledger_template": "", "last_attach_dir": "",
                 "type_templates": [], "locale": DEFAULT_LOCALE}
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
            tpls = data.get("type_templates")
            # 台账 #75：自定义卡片类型模板（全局，最多 64 个；默认模板不存这里）
            if not isinstance(tpls, list):
                tpls = []
            tpls = [t for t in tpls if isinstance(t, dict)
                    and isinstance(t.get("types"), list)]
            uname = str(data.get("user_name") or "").strip()
            return {"user_name": uname,
                    # 台账 #84：全局用户池。读的时候就把不合法的条目丢掉，
                    # 用户名那位一定在池子里、且是普通用户（手改坏过也不至于起不来）
                    "members": member_rules.to_dicts(
                        member_rules.normalize_pool(data.get("members"), uname)),
                    "ledger_template": str(data.get("ledger_template") or ""),
                    "last_attach_dir": str(data.get("last_attach_dir") or "").strip(),
                    # 台账 #85：界面语言；旧配置没有 / 手改坏了都回落简体，这里不写盘
                    "locale": normalize_locale(data.get("locale")),
                    "type_templates": tpls}, True
        except FileNotFoundError:
            return empty, False
        except Exception:                        # noqa: BLE001  配置坏了不能让程序起不来
            return empty, False

    def load(self) -> dict:
        with _path_lock(self.path):
            return self._load_unlocked()[0]

    def save(self, **kw) -> dict:
        with _path_lock(self.path), _file_lock(self.path):
            return self._save_locked(**kw)

    def _save_locked(self, **kw) -> dict:
        data = self._load_unlocked()[0]
        new_name = None
        if "user_name" in kw:
            new_name = str(kw.get("user_name") or "").strip()
        if "members" in kw:
            # 台账 #84：整份用户池换掉（池子里增删 / 改名 / 改类型都走这里）
            pool = member_rules.normalize_pool(kw.get("members"))
        else:
            pool = member_rules.normalize_pool(data.get("members"))
            if new_name is not None:
                # 只改用户名 = 切换「我是池子里的谁」：不在池子里就建一位普通用户
                pool = member_rules.set_self(pool, new_name)
        if new_name is not None:
            data["user_name"] = new_name
        me = ""
        if data["user_name"]:
            try:
                me = member_rules.clean_member_name(data["user_name"])   # 与成员名同一口径
            except ValueError:
                if new_name is not None:
                    raise                         # 新填的用户名不合法 → 拒绝，文件不动
                me = ""                          # 老配置里的怪用户名：原样留着，只是不进池子
        if me:
            hit = member_rules.find_user(pool, me)
            if hit is None:
                raise ValueError("「%s」是我的用户名，不能从用户池里删掉（要换名字就先改用户名）" % me)
            if hit.kind != member_rules.KIND_USER:
                raise ValueError("「%s」是我的用户名，必须是普通用户，不能改成 AI Agent" % me)
        data["members"] = member_rules.to_dicts(pool)
        if "ledger_template" in kw:
            # 2026-12-06 #20：AGENTS.md 注入模板；空 = 用内置默认
            tpl = str(kw.get("ledger_template") or "").replace("\r\n", "\n").replace("\r", "\n")
            if len(tpl) > _MAX_TEMPLATE:
                raise ValueError("注入模板不要超过 %d 字" % _MAX_TEMPLATE)
            bad = [ch for ch in tpl if ord(ch) < 32 and ch not in "\n\t"]
            if bad:
                raise ValueError("注入模板不能含控制字符（换行除外）")
            data["ledger_template"] = tpl.strip("\n")
        if "last_attach_dir" in kw:
            # 2026-12-08 #45：附件选择框记住上一次的目录
            d = str(kw.get("last_attach_dir") or "").strip()
            if len(d) > _MAX_DIR:
                raise ValueError("目录路径不要超过 %d 字" % _MAX_DIR)
            data["last_attach_dir"] = d
        if "locale" in kw:
            # 台账 #85：界面语言，只收 zh-CN / zh-TW / en（空 / None = 恢复默认）；别的抛错、文件不动
            data["locale"] = check_locale(kw.get("locale"))
        if "type_templates" in kw:
            # 台账 #75：自定义卡片类型模板（默认模板内置，不落这里）
            data["type_templates"] = clean_custom_templates(kw.get("type_templates"))
        folder = os.path.dirname(os.path.abspath(self.path))
        os.makedirs(folder, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".settings-", suffix=".tmp", dir=folder)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            _replace_retry(tmp, self.path)
        except BaseException:
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass
            raise
        return data

    def user_name(self) -> str:
        return self.load()["user_name"]
