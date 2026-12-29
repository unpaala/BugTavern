# -*- coding: utf-8 -*-
"""数据目录迁移的发布前改写、只读校验、迟来侧车与 HTTP 幂等恢复。

覆盖：
 1. 改内部仓库路径时硬退出（改在未发布的临时 system.db 上）→ 目标无 system.db、旧源仍可读；
 重试（legacy 恢复默认 / 自定义目标）成功，目标库与卡片完整；
 2. 发布后只读校验期间硬退出 → 目标带未完成标记不参与解析，重试回滚后成功；
 3. 发布 system.db 后在首次打开前出现同名私有 -wal/-shm/-journal → 判冲突、不删除、原样保留，
 源保持活动，移除外来侧车后可重试；恢复默认路径同理；
 4. 提交后硬退出 → 真实 HTTP /api/data_dir/restore 进入幂等补清理（不再提前 400），
 旧自定义源清理、新进程读卡成功；普通已默认状态再次请求仍 400。

全部隔离临时目录 + 合成数据，不碰真实数据 / 服务。
"""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from test_data_dir_migration_safety import _isolated, _seed, _seed_legacy, _write  # noqa: E402


def _fresh() -> tuple[str, bool, str]:
    code = ("from adapters import data_dir as d; from pathlib import Path; import json; "
            "p=Path(d.resolve_data_dir()); "
            "print(json.dumps([str(p),(p/'system.db').is_file(),d.data_dir_info()['mode']]))")
    out = subprocess.check_output([sys.executable, "-c", code], cwd=ROOT, text=True)
    p, hasdb, mode = json.loads(out)
    return p, hasdb, mode


def _card(project="A", item_id=1, actor="alice") -> int:
    return subprocess.run([sys.executable, "main.py", "--as", actor, "show", str(item_id),
                           "-p", project], cwd=ROOT, capture_output=True, text=True).returncode


def _deny(run) -> str:
    try:
        run()
    except ValueError as ex:
        return str(ex)
    raise AssertionError("预期 ValueError，但调用成功")


def _has_sys(path: str) -> bool:
    return os.path.isfile(os.path.join(path, "system.db"))


def _card_direct(data_dir: str, project: str = "A") -> int:
    import sqlite3
    p = os.path.join(data_dir, "projects", project, "issues.db")
    if not os.path.isfile(p):
        return 1
    c = sqlite3.connect("file:" + p.replace("\\", "/") + "?mode=ro&immutable=1", uri=True)
    try:
        n = c.execute("SELECT COUNT(*) FROM items").fetchone()[0]
        return 0 if n >= 1 else 1
    except Exception:
        return 1
    finally:
        c.close()


def _leftover_temps(target: str) -> list[str]:
    out = []
    for dp, _dn, fn in os.walk(target):
        for n in fn:
            if ".bt-tmp-" in n or (n.startswith(".bt-marker-") and n.endswith(".tmp")):
                out.append(os.path.join(dp, n))
    return out


_CRASH_REWRITE = r"""
import os
from adapters import data_dir as d
orig = d._rewrite_project_paths
def cut(*a):
    orig(*a)
    os._exit(97)
d._rewrite_project_paths = cut
d.restore_default()
"""

_CRASH_REWRITE_CUSTOM = r"""
import os, sys
from adapters import data_dir as d
orig = d._rewrite_project_paths
def cut(*a):
    orig(*a)
    os._exit(97)
d._rewrite_project_paths = cut
d.migrate_data_dir(sys.argv[1])
"""

_CRASH_VERIFY = r"""
import os
from adapters import data_dir as d
orig = d._verify_migration
def cut(*a):
    orig(*a)
    os._exit(96)
d._verify_migration = cut
d.restore_default()
"""

_CRASH_SWITCHED = r"""
import os
from adapters import data_dir as d
def stop(stage, info):
    if stage == "switched":
        os._exit(97)
d.restore_default(_sync=stop)
"""


def test_crash_during_project_rewrite_recovers_and_retries_restore():
    from adapters import data_dir as dd
    with _isolated() as root:
        legacy = dd.legacy_default_data_dir()
        _seed_legacy(legacy)
        target = dd.default_data_dir()
        old_repo = os.path.join(legacy, "projects", "A", "issues.db")
        new_repo = os.path.join(target, "projects", "A", "issues.db")
        rc = subprocess.run([sys.executable, "-c", _CRASH_REWRITE], cwd=ROOT).returncode
        assert rc == 97
        assert _fresh()[:2] == (legacy, True) and _card_direct(legacy) == 0
        assert os.path.isfile(new_repo), "目标非 system.db 文件已先发布"
        assert not _has_sys(target), "改写发生在未发布的临时 system.db 上"
        assert os.path.isfile(dd._marker_path(target))
        assert any(os.path.basename(p).startswith(".system.db.bt-tmp-")
                   for p in os.listdir(target))
        dd.restore_default()
        assert _fresh()[:2] == (target, True) and _card() == 0
        assert os.path.isfile(new_repo) and not os.path.exists(old_repo)
        assert not _has_sys(legacy) and not os.path.isfile(dd._marker_path(target))
        assert not _leftover_temps(target)
        c = sqlite3.connect(os.path.join(target, "system.db"))
        try:
            rows = dict(c.execute("SELECT code, db FROM projects").fetchall())
        finally:
            c.close()
        assert os.path.normcase(os.path.abspath(rows["A"])) == os.path.normcase(new_repo)


def test_crash_during_project_rewrite_custom_target_recovers_and_retries():
    from adapters import data_dir as dd
    with _isolated() as root:
        src = _seed()
        target = dd.resolve_target_dir(os.path.join(root, "remote"))
        new_repo = os.path.join(target, "projects", "A", "issues.db")
        rc = subprocess.run([sys.executable, "-c", _CRASH_REWRITE_CUSTOM, target],
                            cwd=ROOT).returncode
        assert rc == 97
        assert _fresh()[:2] == (src, True) and _card_direct(src) == 0
        assert os.path.isfile(new_repo) and not _has_sys(target)
        ptr = json.load(open(dd.location_file(), encoding="utf-8"))
        assert os.path.normcase(ptr["data_dir"]) == os.path.normcase(src)
        dd.migrate_data_dir(target)
        assert _fresh()[:2] == (target, True) and _card() == 0
        assert os.path.isfile(new_repo) and not _has_sys(src)
        assert not _leftover_temps(target)


def test_crash_after_publish_during_readonly_verify_recovers():
    from adapters import data_dir as dd
    with _isolated() as root:
        legacy = dd.legacy_default_data_dir()
        _seed_legacy(legacy)
        target = dd.default_data_dir()
        rc = subprocess.run([sys.executable, "-c", _CRASH_VERIFY], cwd=ROOT).returncode
        assert rc == 96
        # 已发布 system.db 但校验未完成：目标不得参与解析，旧源仍活动
        assert _has_sys(target) and os.path.isfile(dd._marker_path(target))
        assert _fresh()[:2] == (legacy, True) and _card_direct(legacy) == 0
        dd.restore_default()
        assert _fresh()[:2] == (target, True) and _card() == 0
        assert not _has_sys(legacy) and not os.path.isfile(dd._marker_path(target))
        assert not _leftover_temps(target)


def _late_sidecars(target: str) -> dict[str, bytes]:
    want = {}
    for suf in ("wal", "shm", "journal"):
        p = os.path.join(target, "system.db-" + suf)
        data = ("foreign:" + suf).encode("ascii")
        with open(p, "wb") as f:
            f.write(data)
        want[p] = data
    return want


def test_late_private_sqlite_sidecars_conflict_and_are_preserved():
    from adapters import data_dir as dd
    with _isolated() as root:
        src = _seed()
        dst = os.path.join(root, "remote", "BugTavern_System")
        made: dict[str, bytes] = {}

        def late(stage, info):
            if stage == "copied_file" and info.get("rel") == "system.db":
                made.update(_late_sidecars(dst))

        msg = _deny(lambda: dd.migrate_data_dir(dst, _sync=late))
        assert "侧车" in msg and "冲突" in msg, msg
        for p, data in made.items():
            assert os.path.isfile(p), p
            with open(p, "rb") as f:
                assert f.read() == data
        assert not _has_sys(dst)
        assert not os.path.isfile(dd._marker_path(dst))
        assert _fresh()[:2] == (src, True) and _card() == 0
        # 新进程读源后，目标里的外来侧车仍原样保留
        for p, data in made.items():
            with open(p, "rb") as f:
                assert f.read() == data
        for p in made:
            os.remove(p)
        dd.migrate_data_dir(dst)
        assert _fresh()[:2] == (dst, True) and _card() == 0


def test_restore_late_private_sqlite_sidecars_conflict_and_are_preserved():
    from adapters import data_dir as dd
    with _isolated() as root:
        src = _seed()
        custom = dd.resolve_target_dir(os.path.join(root, "custom"))
        dd.migrate_data_dir(custom)
        default = dd.default_data_dir()
        made: dict[str, bytes] = {}

        def late(stage, info):
            if stage == "copied_file" and info.get("rel") == "system.db":
                made.update(_late_sidecars(default))

        msg = _deny(lambda: dd.restore_default(_sync=late))
        assert "侧车" in msg and "冲突" in msg, msg
        for p, data in made.items():
            with open(p, "rb") as f:
                assert f.read() == data
        assert not _has_sys(default)
        assert os.path.isfile(dd.location_file())
        assert _fresh()[:2] == (custom, True) and _card() == 0
        for p in made:
            os.remove(p)
        dd.restore_default()
        assert _fresh()[:2] == (default, True) and _card() == 0
        assert not os.path.exists(custom)


def test_http_restore_finishes_committed_cleanup_and_new_process_reads():
    from adapters import data_dir as dd
    from adapters.multi_store import MultiStore
    from adapters.web_api import Api
    with _isolated() as root:
        default = dd.default_data_dir()
        _seed()
        custom = dd.resolve_target_dir(os.path.join(root, "remote"))
        dd.migrate_data_dir(custom)
        rc = subprocess.run([sys.executable, "-c", _CRASH_SWITCHED], cwd=ROOT).returncode
        assert rc == 97
        assert _fresh()[:2] == (default, True) and _card() == 0
        assert _has_sys(custom), "提交后硬退出：旧源清理未完成"
        assert dd.pending_committed_cleanup() is True

        api = Api(MultiStore())
        st, body = api.post("/api/data_dir/restore", {},
                            headers={"X-BT-Actor": "alice"})
        assert st == 200, (st, body)
        data = json.loads(body.decode("utf-8"))
        assert data.get("ok") is True and data["data_dir"]["mode"] == "default", data
        assert not _has_sys(custom) and not os.path.exists(custom)
        assert _has_sys(default)
        ptr = json.load(open(dd.location_file(), encoding="utf-8"))
        assert os.path.normcase(ptr["data_dir"]) == os.path.normcase(default)
        assert not os.path.isfile(dd._marker_path(default))
        assert dd.pending_committed_cleanup() is False
        assert _fresh()[:2] == (default, True) and _card() == 0
        # 正常已默认状态再次请求仍按原说明 400
        st2, body2 = api.post("/api/data_dir/restore", {},
                              headers={"X-BT-Actor": "alice"})
        assert st2 == 400, (st2, body2)
        assert "已经是默认" in json.loads(body2.decode("utf-8"))["error"]


if __name__ == "__main__":
    tests = [v for k, v in list(globals().items()) if k.startswith("test_") and callable(v)]
    failed = 0
    for fn in tests:
        try:
            fn()
            print("✓", fn.__name__)
        except Exception as e:                       # noqa: BLE001
            import traceback
            failed += 1
            print("✗", fn.__name__, "->", type(e).__name__, e)
            traceback.print_exc()
    print("%d/%d 通过" % (len(tests) - failed, len(tests)))
    sys.exit(1 if failed else 0)
