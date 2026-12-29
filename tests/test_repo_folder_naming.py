# -*- coding: utf-8 -*-
"""仓库名 = 仓库文件夹名。

 · 新建仓库默认在软件目录（源码仓库根 / 便携 exe 目录）下 REPOSITORY/<仓库名>/issues.db；
 · 可自选父目录（仍是 <父目录>/<仓库名>/）；
 · 路径安全（非法 / 保留 / 越界名字拒绝）、重名 / 已有目录 / 不可写拒绝且失败不留半截；
 · 已有库路径保持兼容、不迁移真实数据。

全部隔离临时目录 + 合成数据（临时 LOCALAPPDATA / BT_DATA_DIR / BT_REPOSITORY_ROOT）。
"""
from __future__ import annotations

import contextlib
import gc
import io
import json
import os
import shutil
import sys
import tempfile
import unittest.mock as mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
INDEX_HTML = os.path.join(ROOT, "adapters", "ui", "index.html")
APP_JS = os.path.join(ROOT, "adapters", "ui", "app.js")


@contextlib.contextmanager
def _env():
    keys = ["LOCALAPPDATA", "BT_DATA_DIR", "BT_REPOSITORY_ROOT", "BT_ACTOR",
            "BT_DATA_LOCK_WAIT", "BT_MIGRATION_LOCK_WAIT"]
    old = {k: os.environ.get(k) for k in keys}
    with tempfile.TemporaryDirectory(prefix="bt_repo_folder_") as root:
        os.environ["LOCALAPPDATA"] = os.path.join(root, "localappdata")
        os.makedirs(os.environ["LOCALAPPDATA"], exist_ok=True)
        os.environ["BT_DATA_DIR"] = os.path.join(root, "data")
        os.makedirs(os.environ["BT_DATA_DIR"], exist_ok=True)
        os.environ["BT_REPOSITORY_ROOT"] = os.path.join(root, "REPOSITORY")
        os.makedirs(os.environ["BT_REPOSITORY_ROOT"], exist_ok=True)
        for k in ("BT_ACTOR", "BT_DATA_LOCK_WAIT", "BT_MIGRATION_LOCK_WAIT"):
            os.environ.pop(k, None)
        try:
            yield root
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
            gc.collect()


def _j(body):
    return json.loads(body.decode("utf-8"))


def _login(api, name="alice"):
    st, body, _ct, hdr = api.post("/api/auth/login", {"name": name})
    assert st == 200, (st, body)
    return hdr["Set-Cookie"].split(";")[0]


def _fixture():
    from adapters.multi_store import MultiStore
    from adapters.user_settings import UserSettings
    from adapters.web_api import Api
    from adapters.workspaces import Workspaces

    us = UserSettings()
    us.save(user_name="alice")
    ms = MultiStore(Workspaces(), settings=us)
    ms.set_actor("alice")
    api = Api(ms)
    return ms, us, api


def test_repo_name_folder_validation_pure():
    from core.projects.model import repo_name_problem
    from core.projects.use_case import ProjectBook
    from core.projects.model import Project

    for ok in ("OOOPs", "tradetavern", "月影工坊", "A B", "v1.2", "仓库-1_2"):
        assert repo_name_problem(ok) == "", (ok, repo_name_problem(ok))
    for bad, needle in (
            ("", "不能为空"), ("   ", "不能为空"), ("x" * 41, "40"),
            ("a/b", "\\"), ("a\\b", "\\"), ("a:b", "\\"), ("a*b", "\\"),
            ("a?b", "\\"), ('a"b', "\\"), ("a<b", "\\"), ("a>b", "\\"),
            ("a|b", "\\"), ("a\nb", "\\"), ("CON", "保留"), ("con", "保留"),
            ("PRN", "保留"), ("AUX", "保留"), ("NUL", "保留"),
            ("COM1", "保留"), ("lpt9", "保留"), ("CON.txt", "保留"),
            ("abc.", "句点"), ("abc ", "空格"), (".", ".."), ("..", "..")):
        msg = repo_name_problem(bad)
        assert msg and needle in msg, (bad, msg)

    # ProjectBook.add 对非法名字直接拒绝，且不产生任何登记
    class _Repo:
        def __init__(self):
            self.calls = []
        def add_project(self, *a, **kw):
            self.calls.append((a, kw))
        def get_project(self, code):
            return None
        def list_projects(self):
            return []
    repo = _Repo()
    pb = ProjectBook(repo, lambda: "2026-12-26T12:00:00")
    for bad in ("CON", "a/b", "abc.", " abc", "abc ", "x" * 41):
        try:
            pb.add(bad)
        except ValueError as e:
            assert repo_name_problem(bad) in str(e) or "不能" in str(e), e
        else:
            raise AssertionError("应该拒绝仓库名：%r" % bad)
    assert repo.calls == []


def test_default_parent_is_software_dir_repository():
    from adapters import runtime
    from adapters.workspaces import default_repo_parent
    with _env():
        os.environ.pop("BT_REPOSITORY_ROOT", None)
        want = os.path.join(runtime.install_root(), "REPOSITORY")
        assert os.path.normcase(default_repo_parent()) == os.path.normcase(os.path.abspath(want))
        # 明确不是系统数据目录（BT_DATA_DIR / LOCALAPPDATA）
        assert os.path.normcase(os.path.abspath(default_repo_parent())) != os.path.normcase(
            os.path.abspath(os.environ["BT_DATA_DIR"]))
        # 测试 / 隔离覆盖
        override = os.path.join(os.environ["LOCALAPPDATA"], "custom-root")
        os.environ["BT_REPOSITORY_ROOT"] = override
        assert os.path.normcase(default_repo_parent()) == os.path.normcase(os.path.abspath(override))
        # 源码 / 便携形态由 runtime.install_root 动态决定
        old_root = runtime.install_root
        try:
            runtime.install_root = lambda: os.path.join(os.environ["LOCALAPPDATA"], "portable app")
            os.environ.pop("BT_REPOSITORY_ROOT", None)
            assert default_repo_parent() == os.path.join(
                os.environ["LOCALAPPDATA"], "portable app", "REPOSITORY")
        finally:
            runtime.install_root = old_root


def test_http_create_default_folder_name_equals_repo_and_custom_parent():
    with _env() as root:
        ms, _us, api = _fixture()
        ck = _login(api, "alice")
        repo_root = os.environ["BT_REPOSITORY_ROOT"]

        st, body = api.handle("/api/settings", headers={"Cookie": ck})
        assert st == 200 and _j(body)["default_repo_parent"] == repo_root, body

        # 1) 只输入仓库名：建在软件目录 REPOSITORY/<仓库名>/issues.db（文件夹名 = 仓库名）
        st, body = api.post("/api/project", {"name": "OOOPs"}, headers={"Cookie": ck})
        assert st == 200, (st, body)
        d = _j(body)
        want_folder = os.path.join(repo_root, "OOOPs")
        assert d["db"] == os.path.join(want_folder, "issues.db"), d
        assert d["folder"] == want_folder, d
        assert os.path.isfile(d["db"])
        assert os.path.basename(d["folder"]) == "OOOPs"
        assert ms.ws_row("OOOPs")["db"] == d["db"]
        # 附件落在同一仓库文件夹的 attachments/ 下
        st, body = api.post("/api/item", {
            "project": "OOOPs", "title": "带附件卡", "kind": "Bug", "owner": "alice",
            "files": [{"name": "a.txt", "mime": "text/plain",
                       "data": "aGVsbG8="}],
        }, headers={"Cookie": ck})
        assert st == 200, (st, body)
        item = _j(body)
        assert os.path.isfile(os.path.join(want_folder, "attachments", "1", "01_a.txt"))

        # 2) 自选父目录：<父目录>/<仓库名>/issues.db（父目录不存在会自动建）
        custom = os.path.join(root, "my_repos")
        st, body = api.post("/api/project", {"name": "Alpha", "parent": custom},
                            headers={"Cookie": ck})
        assert st == 200, (st, body)
        da = _j(body)
        assert da["db"] == os.path.join(custom, "Alpha", "issues.db"), da
        assert os.path.isfile(da["db"])
        assert os.path.basename(da["folder"]) == "Alpha"

        # 3) 同样支持 repo_parent / parent_dir 别名
        st, body = api.post("/api/project", {"name": "Beta", "repo_parent": custom},
                            headers={"Cookie": ck})
        assert st == 200 and _j(body)["db"] == os.path.join(custom, "Beta", "issues.db"), body

        # 4) 已有库兼容：旧布局库（数据目录下）路径原样保留、不迁移
        old_dir = os.path.join(os.environ["BT_DATA_DIR"], "projects", "Legacy")
        from core.projects.model import Project
        ms.add_project(Project(code="Legacy", name="Legacy"), db_path=old_dir, creator="alice")
        old_db = os.path.join(old_dir, "issues.db")
        assert os.path.isfile(old_db)
        st, body = api.handle("/api/projects", headers={"Cookie": ck})
        rows = {r["code"]: r for r in _j(body)}
        assert rows["Legacy"]["db"] == os.path.abspath(old_db), rows["Legacy"]
        assert rows["OOOPs"]["db"] == os.path.join(want_folder, "issues.db")
        assert rows["Alpha"]["db"] == os.path.join(custom, "Alpha", "issues.db")

        # 5) 操作日志记下实际库路径
        logs = ms.list_admin_log(limit=100)
        added = {}
        for e in logs:
            if e["action"] == "project.add":
                ch = e["changes"]
                if isinstance(ch, str):
                    ch = json.loads(ch)
                added[e["target"]] = ch
        assert added["OOOPs"]["db"] == os.path.join(want_folder, "issues.db")
        assert added["Alpha"]["db"] == os.path.join(custom, "Alpha", "issues.db")
        ms.clear_cache()


def test_http_create_rejections_duplicate_path_safety_unwritable_and_cleanup():
    with _env() as root:
        ms, _us, api = _fixture()
        ck = _login(api, "alice")
        repo_root = os.environ["BT_REPOSITORY_ROOT"]

        # 非法名字 / 路径越界
        for bad in ("CON", "CON.txt", "a/b", "a\\b", "a:b", "x.", "..", ".", "x ", " x", "x" * 41):
            st, body = api.post("/api/project", {"name": bad}, headers={"Cookie": ck})
            assert st == 400, (bad, st, body)
            assert _j(body)["error"], body
        assert os.listdir(repo_root) == [], "非法名字不能留下任何目录"

        # 重名仓库
        st, _ = api.post("/api/project", {"name": "Dup"}, headers={"Cookie": ck})
        assert st == 200
        st, body = api.post("/api/project", {"name": "Dup"}, headers={"Cookie": ck})
        assert st == 400 and "已存在" in _j(body)["error"], (st, body)

        # 目标文件夹已存在（空目录 / 有旧库 / 普通文件）都拒绝且不覆盖
        empty_dir = os.path.join(repo_root, "EmptyDir")
        os.makedirs(empty_dir)
        st, body = api.post("/api/project", {"name": "EmptyDir"}, headers={"Cookie": ck})
        assert st == 400 and ("占用" in _j(body)["error"] or "存在" in _j(body)["error"]), body
        assert os.listdir(empty_dir) == []

        taken = os.path.join(repo_root, "Taken")
        os.makedirs(taken)
        taken_db = os.path.join(taken, "issues.db")
        with open(taken_db, "wb") as f:
            f.write(b"existing-db")
        st, body = api.post("/api/project", {"name": "Taken"}, headers={"Cookie": ck})
        assert st == 400 and "导入已有仓库" in _j(body)["error"], body
        assert open(taken_db, "rb").read() == b"existing-db", "已有库不能动"

        file_target = os.path.join(repo_root, "FileTarget")
        with open(file_target, "w", encoding="utf-8") as f:
            f.write("x")
        st, body = api.post("/api/project", {"name": "FileTarget"}, headers={"Cookie": ck})
        assert st == 400, body
        assert open(file_target, encoding="utf-8").read() == "x"

        # 父目录是文件 → 不可用
        parent_file = os.path.join(root, "not_a_dir")
        with open(parent_file, "w", encoding="utf-8") as f:
            f.write("x")
        st, body = api.post("/api/project", {"name": "UnderFile", "parent": parent_file},
                            headers={"Cookie": ck})
        assert st == 400 and "不可用" in _j(body)["error"], body

        # 同时给 db（旧式）和 parent → 拒绝
        st, body = api.post("/api/project", {"name": "Both", "db": os.path.join(root, "x.db"),
                                             "parent": repo_root}, headers={"Cookie": ck})
        assert st == 400 and "不能同时" in _j(body)["error"], body

        # 不可写 / 建库失败：模拟 PermissionError，报错清晰且不留半截目录、不登记、不记日志
        n_logs = len(ms.list_admin_log(limit=500))
        with mock.patch("adapters.multi_store.SqliteStore", side_effect=PermissionError("denied")):
            st, body = api.post("/api/project", {"name": "NoWrite"}, headers={"Cookie": ck})
        assert st == 400, (st, body)
        err = _j(body)["error"]
        assert "不可写" in err or "没有写入权限" in err, err
        assert not os.path.exists(os.path.join(repo_root, "NoWrite")), "失败不能留下新建文件夹"
        assert ms.ws_row("NoWrite") is None
        assert len(ms.list_admin_log(limit=500)) == n_logs, "失败操作不能写管理员日志"

        # os.makedirs 失败（权限 / 不可用）同样不留目录
        real_makedirs = os.makedirs

        def _deny_newp(path, *a, **kw):
            if "newp" in str(path):
                raise PermissionError("denied")
            return real_makedirs(path, *a, **kw)

        with mock.patch("adapters.multi_store.os.makedirs", side_effect=_deny_newp):
            st, body = api.post("/api/project", {"name": "NoMkdir", "parent": os.path.join(root, "newp")},
                                headers={"Cookie": ck})
        assert st == 400 and ("不可写" in _j(body)["error"] or "不可用" in _j(body)["error"]), body
        assert not os.path.exists(os.path.join(root, "newp", "NoMkdir"))
        assert ms.ws_row("NoMkdir") is None
        ms.clear_cache()


def test_cli_parent_default_and_legacy_db():
    from adapters import cli
    from adapters.user_settings import UserSettings

    def run(argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli.main(argv)
        return rc, out.getvalue(), err.getvalue()

    with _env() as root:
        UserSettings().save(user_name="alice")
        repo_root = os.environ["BT_REPOSITORY_ROOT"]

        rc, out, err = run(["--json", "project", "add", "CLI-New"])
        assert rc == 0, (rc, out, err)
        d = json.loads(out)
        assert d["db"] == os.path.join(repo_root, "CLI-New", "issues.db"), d
        assert os.path.isfile(d["db"])

        custom = os.path.join(root, "cli_parent")
        rc, out, err = run(["--json", "project", "add", "CLI-Custom", "--parent", custom])
        assert rc == 0, (rc, out, err)
        assert json.loads(out)["db"] == os.path.join(custom, "CLI-Custom", "issues.db")

        # 旧式 --db 显式路径仍兼容
        old_dir = os.path.join(root, "legacy_dir")
        rc, out, err = run(["project", "add", "CLI-Old", "--db", old_dir])
        assert rc == 0, (rc, out, err)
        assert os.path.isfile(os.path.join(old_dir, "issues.db"))

        # --db 与 --parent 不能同时给
        rc, out, err = run(["project", "add", "Both", "--db", old_dir, "--parent", custom])
        assert rc != 0 and "不能同时" in err, (rc, out, err)

        # 非法 / 保留名拒绝
        rc, out, err = run(["project", "add", "CON"])
        assert rc != 0 and "保留" in err, (rc, out, err)
        rc, out, err = run(["project", "add", "x/y"])
        assert rc != 0, (rc, out, err)

        # 重名目录拒绝
        rc, out, err = run(["project", "add", "CLI-Custom", "--parent", custom])
        assert rc != 0 and "已存在" in err, (rc, out, err)


def test_repo_folder_target_root_parent_regression():
    """"""
    from adapters.multi_store import MultiStore

    if os.name == "nt":
        # 只在内存里模拟盘根存在 / 目标不存在，绝不向真实 C:\ D:\ 写文件
        root_dirs = {"c:\\", "d:\\"}

        def _is_root(path):
            return os.path.normcase(path) in root_dirs

        with mock.patch("adapters.multi_store.os.path.exists", side_effect=_is_root), \
                mock.patch("adapters.multi_store.os.path.isdir", side_effect=_is_root), \
                mock.patch("adapters.multi_store.os.path.lexists", return_value=False):
            for raw, want_parent in (("C:/", "C:\\"), ("C:\\", "C:\\"), ("c:/", "c:\\"),
                                     ("D:/", "D:\\"), ("D:\\", "D:\\")):
                parent, folder = MultiStore._repo_folder_target("RootRepo", raw)
                assert parent == want_parent, (raw, parent)
                assert folder == os.path.join(want_parent, "RootRepo"), (raw, folder)
                assert os.path.dirname(folder) == want_parent
                assert os.path.basename(folder) == "RootRepo"

            # 根目录父路径下仍拒绝越界 / 非法名字
            for bad in ("../Escape", "..\\Escape", "a/b", "a\\b", "CON", "x."):
                try:
                    MultiStore._repo_folder_target(bad, "D:/")
                except ValueError:
                    pass
                else:
                    raise AssertionError("根目录父路径应拒绝非法/越界仓库名：%r" % bad)

            # 根目录下已有同名目录（无论空目录还是旧库）仍拒绝
            with mock.patch("adapters.multi_store.os.path.lexists", return_value=True):
                try:
                    MultiStore._repo_folder_target("Existing", "D:/")
                except ValueError as e:
                    assert "占用" in str(e) or "已存在" in str(e), e
                else:
                    raise AssertionError("根目录下已有同名目录应拒绝")
    else:
        root_dir = os.path.abspath(os.sep)
        with mock.patch("adapters.multi_store.os.path.exists", side_effect=lambda p: p == root_dir), \
                mock.patch("adapters.multi_store.os.path.isdir", side_effect=lambda p: p == root_dir), \
                mock.patch("adapters.multi_store.os.path.lexists", return_value=False):
            parent, folder = MultiStore._repo_folder_target("RootRepo", root_dir)
            assert parent == root_dir and folder == os.path.join(root_dir, "RootRepo")

    # 普通目录真实建库（隔离临时目录）；重名 / 已有目录 / 旧库兼容 / 越界拒绝
    from core.projects.model import Project
    with _env() as root:
        ms, _us, api = _fixture()
        ck = _login(api, "alice")
        parent_dir = os.path.join(root, "normal_parent")

        st, body = api.post("/api/project", {"name": "Ordinary", "parent": parent_dir},
                            headers={"Cookie": ck})
        assert st == 200, (st, body)
        d = _j(body)
        want_folder = os.path.join(parent_dir, "Ordinary")
        assert d["folder"] == want_folder, d
        assert d["db"] == os.path.join(want_folder, "issues.db"), d
        assert os.path.isfile(d["db"])

        # 重名项目
        st, body = api.post("/api/project", {"name": "Ordinary", "parent": parent_dir},
                            headers={"Cookie": ck})
        assert st == 400 and "已存在" in _j(body)["error"], (st, body)

        # 同名空目录不覆盖
        empty_dir = os.path.join(parent_dir, "EmptyTaken")
        os.makedirs(empty_dir)
        st, body = api.post("/api/project", {"name": "EmptyTaken", "parent": parent_dir},
                            headers={"Cookie": ck})
        assert st == 400 and ("占用" in _j(body)["error"] or "存在" in _j(body)["error"]), body
        assert os.listdir(empty_dir) == []

        # 同名旧库目录不覆盖、不迁移，提示走导入
        old_taken = os.path.join(parent_dir, "OldTaken")
        os.makedirs(old_taken)
        old_taken_db = os.path.join(old_taken, "issues.db")
        with open(old_taken_db, "wb") as f:
            f.write(b"existing-db")
        st, body = api.post("/api/project", {"name": "OldTaken", "parent": parent_dir},
                            headers={"Cookie": ck})
        assert st == 400 and "导入已有仓库" in _j(body)["error"], (st, body)
        assert open(old_taken_db, "rb").read() == b"existing-db"

        # 拒绝路径越界 / 非法名（父目录下一层之外一律拒绝，且不留目录）
        before = set(os.listdir(parent_dir))
        for bad in ("../Escape", "..\\Escape", "a/b", "a\\b", "CON", "x."):
            st, body = api.post("/api/project", {"name": bad, "parent": parent_dir},
                                headers={"Cookie": ck})
            assert st == 400, (bad, st, body)
        assert set(os.listdir(parent_dir)) == before
        assert not os.path.exists(os.path.join(root, "Escape"))

        # 旧库兼容：显式 db_path 原样保留，不与新父目录模式混用
        legacy_dir = os.path.join(root, "legacy_old")
        ms.add_project(Project(code="LegacyOld", name="LegacyOld"), db_path=legacy_dir, creator="alice")
        legacy_db = os.path.join(legacy_dir, "issues.db")
        assert os.path.isfile(legacy_db)
        st, body = api.handle("/api/projects", headers={"Cookie": ck})
        rows = {r["code"]: r for r in _j(body)}
        assert rows["LegacyOld"]["db"] == os.path.abspath(legacy_db), rows["LegacyOld"]
        assert rows["Ordinary"]["db"] == os.path.join(want_folder, "issues.db")
        assert rows["Ordinary"]["folder"] == want_folder
        ms.clear_cache()


def test_ui_source_contracts_for_repo_folder():
    html = open(INDEX_HTML, encoding="utf-8").read()
    js = open(APP_JS, encoding="utf-8").read()

    p0 = html.index('<form id="projForm" class="sheet sheet-fixed">')
    p1 = html.index("</form>", p0)
    form = html[p0:p1]
    assert 'name="name"' in form
    assert 'name="parent"' in form
    assert 'name="db"' not in form, "新建仓库不再直接填库文件路径，只填父目录（文件夹名 = 仓库名）"
    assert 'id="projPathPreview"' in form
    assert form.index("<h2") < form.index('<div class="sheet-body">') < form.index("</div>\n    <div class=\"actions\">")

    assert "function updateProjPathPreview()" in js
    assert "state.defaultRepoParent" in js
    assert "default_repo_parent" in js
    sub = js[js.index("async function submitProject("):js.index("/* ---------- 导入已有文件夹")]
    assert "parent:" in sub and "db:" not in sub, "界面提交 parent，让后端按 <parent>/<name> 建库"
    pick = js[js.index("async function pickDir("):js.index("function agentsPathOf(")]
    assert 'querySelector(\'[name="parent"]\')' in pick
    # 重开回到顶部并聚焦名字框
    op = js[js.index("function openProject()"):js.index("function closeProject()")]
    assert 'resetSheetScroll' in op or "sheet-body" in op
    assert "preventScroll: true" in op


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    failed = 0
    for fn in fns:
        try:
            fn()
            print("✓", fn.__name__)
        except Exception as e:                      # noqa: BLE001
            import traceback
            failed += 1
            print("✗", fn.__name__, "->", type(e).__name__, e)
            traceback.print_exc()
    print("\n%d/%d 通过" % (len(fns) - failed, len(fns)))
    sys.exit(1 if failed else 0)
