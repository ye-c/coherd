"""coherd.tracker 单元测试：session 目录平铺布局（sessions/<ws>-<ts>-<pid>/<id>.task.md 等）。

零依赖（stdlib unittest），用 COHERD_CONFIG_HOME 指向临时目录 + importlib.reload(T)
隔离，不触碰真实 ~/.config/coherd/sessions/。
"""

import importlib
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from coherd import tracker as T

WS = "w37"

# 宿主 herdr pane 内跑测试会泄漏 HERDR_WORKSPACE_ID，使 `coherd task list` 缺省作用域变成宿主 ws
# （本仓已踩两次同型：PR #21 / #25）。模块级摘净，tearDownModule 还原原值。
_SAVED_ENV: dict[str, str | None] = {}


def setUpModule():
    for k in ("HERDR_WORKSPACE_ID",):
        _SAVED_ENV[k] = os.environ.pop(k, None)


def tearDownModule():
    for k, v in _SAVED_ENV.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


def make_data(
    task_id: str,
    status: str = "pending",
    ws: str = WS,
    gate: str | None = None,
    worktree: str | None = None,
) -> dict:
    return {
        "id": task_id,
        "ws": ws,
        "created_at": "2026-08-28T00:00:00Z",
        "task_name": f"任务-{task_id}",
        "status": status,
        "parent_id": "",
        "objective": "目标",
        "dod": "DoD",
        "output_path": "out.md",
        **({"gate": gate} if gate is not None else {}),
        **({"worktree": worktree} if worktree is not None else {}),
    }


class SessionsDirMixin:
    """把 SESSIONS_DIR 经 COHERD_CONFIG_HOME 指向临时目录（reload 生效），测试隔离。"""

    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        os.environ["COHERD_CONFIG_HOME"] = self._tmp.name
        importlib.reload(T)
        self.sessions = T.SESSIONS_DIR
        self.addCleanup(self._restore_env)

    def _restore_env(self):
        os.environ.pop("COHERD_CONFIG_HOME", None)
        importlib.reload(T)


class LayoutTest(SessionsDirMixin, unittest.TestCase):
    def test_write_new_flat_session_dir(self):
        p = T.write_new(make_data("w37-20260828084854"))
        # 平铺: session 目录下 <id>.task.md；无固定 task.md / 无 <ws>/<id>.md 分桶
        self.assertEqual(p.name, "w37-20260828084854.task.md")
        self.assertTrue(p.parent.name.startswith("w37-"))
        self.assertTrue(p.is_file())
        self.assertFalse((p.parent / "task.md").exists())
        self.assertFalse((self.sessions / WS / "w37-20260828084854.md").exists())

    def test_session_dir_for_creates_tmp_subdir(self):
        p = T.session_dir_for("w99", create=True)
        self.assertTrue((p / "tmp").is_dir())

    def test_write_new_reuses_latest_session(self):
        p1 = T.write_new(make_data("w37-20260828084854"))
        p2 = T.write_new(make_data("w37-20260828091158"))
        self.assertEqual(p1.parent, p2.parent)

    def test_write_new_dup_raises(self):
        d = make_data("w37-20260828084854")
        T.write_new(d)
        with self.assertRaises(FileExistsError):
            T.write_new(d)

    def test_find_tracker_cross_id(self):
        T.write_new(make_data("w37-20260828084854", ws="w37"))
        T.write_new(make_data("w2c-202608260001", ws="w2c"))
        d1 = T.find_tracker("w37-20260828084854")
        d2 = T.find_tracker("w2c-202608260001")
        self.assertEqual(d1["ws"], "w37")
        self.assertEqual(d2["ws"], "w2c")
        self.assertEqual(Path(d1["_path"]).name, "w37-20260828084854.task.md")

    def test_find_tracker_missing_raises(self):
        with self.assertRaises(FileNotFoundError):
            T.find_tracker("w37-19700101000000")

    def test_load_ws_from_frontmatter(self):
        d = make_data("w37-20260828084854", ws="w2c")
        p = T.write_new(d)
        data = T.load(p)
        # _ws 从 frontmatter ws 字段读，不再从目录名取
        self.assertEqual(data["_ws"], "w2c")

    def test_set_status_roundtrip(self):
        T.write_new(make_data("w37-20260828084854"))
        T.set_status("w37-20260828084854", "done")
        data = T.find_tracker("w37-20260828084854")
        self.assertEqual(data["status"], "done")

    def test_set_status_invalid_raises(self):
        T.write_new(make_data("w37-20260828084854"))
        with self.assertRaises(ValueError):
            T.set_status("w37-20260828084854", "bogus")

    def test_archive_removed(self):
        self.assertFalse(hasattr(T, "ARCHIVE_DIR"))


class GateFieldTest(SessionsDirMixin, unittest.TestCase):
    """gate：可选单行门禁命令（不进必填集；格式校验；改状态路径保真）。"""

    TID = "w37-20260828084854"

    def test_gate_roundtrip(self):
        gate = "env -u HERDR_ENV uv run --with pytest pytest -q"
        T.write_new(make_data(self.TID, gate=gate))
        self.assertEqual(T.find_tracker(self.TID)["gate"], gate)

    def test_legacy_record_without_gate_valid(self):
        d = make_data(self.TID)
        self.assertNotIn("gate", d)
        T.validate(d)  # 旧记录缺 gate 合法
        data = T.load(T.write_new(d))
        self.assertEqual(data["gate"], "")

    def test_gate_with_newline_rejected(self):
        with self.assertRaises(ValueError):
            T.write_new(make_data(self.TID, gate="pytest -q\nruff check ."))

    def test_gate_block_marker_rejected(self):
        with self.assertRaises(ValueError):
            T.validate(make_data(self.TID, gate="|"))

    def test_fields_order_stable(self):
        self.assertEqual(
            T.FIELDS,
            (
                "id",
                "ws",
                "created_at",
                "task_name",
                "status",
                "parent_id",
                "parent_spec",
                "objective",
                "dod",
                "output_path",
                "gate",
                "worktree",
            ),
        )

    def test_gate_pipe_marker_in_file_raises_on_load(self):
        """F2 回归：手改文件为 'gate: |'（无续行）→ load 报错，不静默丢值。"""
        p = T.write_new(make_data(self.TID, gate="pytest -q"))
        raw = p.read_text(encoding="utf-8")
        p.write_text(raw.replace("gate: pytest -q\n", "gate: |\n", 1), encoding="utf-8")
        with self.assertRaises(ValueError):
            T.load(p)

    def test_gate_empty_value_still_parses(self):
        """合法空 gate（'gate: ' 无标记）不误伤。"""
        p = T.write_new(make_data(self.TID))
        self.assertEqual(T.load(p)["gate"], "")

    def test_parent_spec_nonempty_validated(self):
        with self.assertRaises(ValueError):
            T.validate(make_data(self.TID) | {"parent_spec": "../evil"})
        T.validate(make_data(self.TID) | {"parent_spec": ""})
        T.validate(make_data(self.TID) | {"parent_spec": "w6c-20260101000000"})

    def test_set_status_preserves_single_line_gate(self):
        gate = "env -u HERDR_ENV -u HERDR_SOCKET_PATH uv run --with pytest pytest -q"
        T.write_new(make_data(self.TID, gate=gate))
        T.set_status(self.TID, "done")
        data = T.find_tracker(self.TID)
        self.assertEqual(data["gate"], gate)
        raw = Path(data["_path"]).read_text(encoding="utf-8")
        self.assertIn(f"gate: {gate}\n", raw)  # 逐字节不变，未被块标量改写

    def test_set_status_preserves_pathological_multiline_gate(self):
        """手写非法含换行值绕过 validate：set_status 后解析值等价（空行不丢不并）。"""
        p = T.write_new(make_data(self.TID))
        raw = p.read_text(encoding="utf-8")
        pathological = "pytest -q\n\nruff check ."
        raw = raw.replace(
            "gate: \n",
            "gate: |\n  pytest -q\n  \n  ruff check .\n",
            1,
        )
        p.write_text(raw, encoding="utf-8")
        self.assertEqual(T.load(p)["gate"], pathological)
        T.set_status(self.TID, "active")
        data = T.find_tracker(self.TID)
        self.assertEqual(data["gate"], pathological)
        self.assertEqual(data["status"], "active")


class ConfigHomeParseTest(unittest.TestCase):
    """COHERD_CONFIG_HOME 解析归一：空串走缺省、~ 展开为绝对路径（与 install.sh 同语义）。"""

    def setUp(self):
        self._prev = os.environ.get("COHERD_CONFIG_HOME")

    def tearDown(self):
        if self._prev is None:
            os.environ.pop("COHERD_CONFIG_HOME", None)
        else:
            os.environ["COHERD_CONFIG_HOME"] = self._prev
        importlib.reload(T)

    def _reload(self, value: str | None) -> Path:
        if value is None:
            os.environ.pop("COHERD_CONFIG_HOME", None)
        else:
            os.environ["COHERD_CONFIG_HOME"] = value
        importlib.reload(T)
        return T.CONFIG_HOME

    def test_empty_string_falls_back_to_default(self):
        got = self._reload("")
        self.assertEqual(got, Path("~/.config/coherd").expanduser())
        self.assertTrue(got.is_absolute())
        self.assertEqual(T.SESSIONS_DIR, got / "sessions")

    def test_tilde_expands_to_absolute_home(self):
        got = self._reload("~/cfg")
        self.assertEqual(got, Path.home() / "cfg")
        self.assertTrue(got.is_absolute())

    def test_unset_uses_default(self):
        got = self._reload(None)
        self.assertEqual(got, Path("~/.config/coherd").expanduser())


class TaskNewWsDefaultTest(SessionsDirMixin, unittest.TestCase):
    """`coherd task new` 的 --ws 缺省取 HERDR_WORKSPACE_ID 小写（与 feedback/notify 一致）。"""

    KEYS = ("HERDR_WORKSPACE_ID",)

    def setUp(self):
        super().setUp()
        self._saved = {k: os.environ.get(k) for k in self.KEYS}
        self.addCleanup(self._restore_env_keys)

    def _restore_env_keys(self):
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def _new(self, args: list[str]):
        from typer.testing import CliRunner

        from coherd import cli

        try:
            runner = CliRunner(mix_stderr=False)
        except TypeError:
            runner = CliRunner()
        return runner.invoke(cli.app, ["task", "new", *args])

    def _base(self) -> list[str]:
        return [
            "--task-name", "t", "-o", "o", "-d", "d", "--output", "out.md",
        ]

    def test_ws_from_env_lowercased(self):
        os.environ["HERDR_WORKSPACE_ID"] = "W37B"
        res = self._new(self._base())
        self.assertEqual(res.exit_code, 0, res.output)
        created = sorted(self.sessions.glob("*/w37b-*.task.md"))
        self.assertEqual(len(created), 1)
        self.assertIn("ws: w37b", created[0].read_text(encoding="utf-8"))

    def test_explicit_ws_wins_over_env(self):
        os.environ["HERDR_WORKSPACE_ID"] = "W37B"
        res = self._new([*self._base(), "--ws", "w2c"])
        self.assertEqual(res.exit_code, 0, res.output)
        self.assertEqual(len(sorted(self.sessions.glob("*/w2c-*.task.md"))), 1)

    def test_no_ws_no_env_fails(self):
        os.environ.pop("HERDR_WORKSPACE_ID", None)
        res = self._new(self._base())
        self.assertNotEqual(res.exit_code, 0)
        self.assertEqual(list(self.sessions.glob("*/**/*.task.md")), [])


class SessionDirTest(SessionsDirMixin, unittest.TestCase):
    """glob_session_dir: 目录名匹配 <ws>-* 即 session（放宽判定）/ 排除旧裸名目录。"""

    def test_glob_latest_qualified_session(self):
        T.write_new(make_data("w37-20260828084854"))
        first = T.glob_session_dir("w37")
        # 后续第二个启动的 session → 取最新（远未来夹具，避免撞墙钟，同 test_diff.py 约定）
        later = self.sessions / "w37-20990101000000-99999"
        later.mkdir(parents=True)
        (later / "w37-20990101000000.task.md").write_text(
            (first / "w37-20260828084854.task.md").read_text(), encoding="utf-8"
        )
        self.assertEqual(T.glob_session_dir("w37"), later)
        self.assertNotEqual(first, later)

    def test_glob_counts_legacy_format_dir(self):
        """放宽判定：仅 task.md 固定名、无 *.task.md 平铺文件的旧格式目录（匹配 <ws>-*）同样计入。"""
        legacy = self.sessions / "w37-20260828132220"
        legacy.mkdir(parents=True)
        (legacy / "task.md").write_text("x", encoding="utf-8")
        self.assertEqual(T.glob_session_dir("w37"), legacy)

    def test_glob_excludes_bare_name_dirs(self):
        """目录名不含 <ws>- 前缀（旧裸名目录式 w2y/w32 等）不计入。"""
        T.write_new(make_data("w37-20260828084854"))
        (self.sessions / "w2y").mkdir(parents=True)
        self.assertIsNone(T.glob_session_dir("w2y"))

    def test_find_tracker_across_sessions(self):
        """老 session 任务在最新 session 存在时仍可达（跨 session 搜索）。"""
        p1 = T.write_new(make_data("w37-20260828084854"))
        later = self.sessions / "w37-20990101000000-99999"
        later.mkdir(parents=True)
        (later / "w37-20990101000000.task.md").write_text(
            (p1.parent / p1.name).read_text(), encoding="utf-8"
        )
        # 老 session 的历史任务（模拟存量）
        old = p1.parent / "w37-20150101000000.task.md"
        old.write_text((p1.parent / p1.name).read_text(), encoding="utf-8")
        data = T.find_tracker("w37-20150101000000")
        self.assertEqual(data["_path"], str(old))


    def _runner(self):
        from typer.testing import CliRunner

        from coherd import cli

        try:
            return CliRunner(mix_stderr=False), cli.app  # 新 typer/click
        except TypeError:
            return CliRunner(), cli.app  # 旧 typer 不支持 mix_stderr

    def _output(self, res) -> str:
        """合并 stdout/stderr（旧 typer 无独立 stderr 缓冲）。"""
        out = res.stdout
        try:
            out += res.stderr
        except AttributeError:
            pass
        return out

    def test_list_flat_glob_and_ws_filter(self):
        T.write_new(make_data("w37-20260828084854", ws="w37"))
        T.write_new(make_data("w37-20260828091158", ws="w37", status="done"))
        T.write_new(make_data("w2c-202608260001", ws="w2c"))
        runner, app = self._runner()
        res = runner.invoke(app, ["task", "list", "--ws", "w37"])
        self.assertEqual(res.exit_code, 0, res.stdout + res.stderr)
        self.assertIn("w37-20260828084854", res.stdout)
        self.assertNotIn("w2c-202608260001", res.stdout)
        # 缺省视图折叠 done 明细，只给计数（归档用 --status done）
        self.assertNotIn("w37-20260828091158", res.stdout)
        self.assertIn("done 1 条已折叠", res.stdout)

    def test_list_status_filter(self):
        T.write_new(make_data("w37-20260828084854", ws="w37"))
        T.write_new(make_data("w37-20260828091158", ws="w37", status="done"))
        runner, app = self._runner()
        res = runner.invoke(app, ["task", "list", "--status", "done"])
        self.assertEqual(res.exit_code, 0, res.stdout + res.stderr)
        self.assertIn("w37-20260828091158", res.stdout)
        self.assertNotIn("w37-20260828084854", res.stdout)

    def test_list_skips_malformed_with_warning(self):
        p = T.write_new(make_data("w37-20260828084854"))
        bad = p.parent / "w37-malformed.task.md"
        bad.write_text("no frontmatter here", encoding="utf-8")
        runner, app = self._runner()
        res = runner.invoke(app, ["task", "list"])
        self.assertEqual(res.exit_code, 0, self._output(res))
        self.assertIn("w37-20260828084854", res.stdout)
        self.assertIn("警告", self._output(res))

    def test_new_creates_session_dir_when_none(self):
        runner, app = self._runner()
        res = runner.invoke(
            app,
            [
                "task",
                "new",
                "--task-name",
                "t1",
                "--objective",
                "o",
                "--dod",
                "d",
                "--output",
                "out.md",
                "--ws",
                "w37",
            ],
        )
        self.assertEqual(res.exit_code, 0, res.stdout + res.stderr)
        self.assertIn("已创建 tracker", res.stdout)
        self.assertIsNotNone(T.glob_session_dir("w37"))

    def test_show_and_status_cli(self):
        T.write_new(make_data("w37-20260828084854"))
        runner, app = self._runner()
        res = runner.invoke(app, ["task", "show", "w37-20260828084854"])
        self.assertEqual(res.exit_code, 0, res.stdout + res.stderr)
        self.assertIn(".task.md", res.stdout)
        res2 = runner.invoke(
            app, ["task", "status", "w37-20260828084854", "--set", "active"]
        )
        self.assertEqual(res2.exit_code, 0, res2.stdout + res2.stderr)
        data = T.find_tracker("w37-20260828084854")
        self.assertEqual(data["status"], "active")

    def test_new_with_gate_option(self):
        runner, app = self._runner()
        gate = "env -u HERDR_ENV uv run --with pytest pytest -q"
        res = runner.invoke(
            app,
            [
                "task",
                "new",
                "--task-name",
                "t1",
                "--objective",
                "o",
                "--dod",
                "d",
                "--output",
                "out.md",
                "--ws",
                "w37",
                "--gate",
                gate,
            ],
        )
        self.assertEqual(res.exit_code, 0, res.stdout + res.stderr)
        tracks = list(T.glob_session_dir("w37").glob("*.task.md"))
        self.assertEqual(len(tracks), 1)
        self.assertEqual(T.load(tracks[0])["gate"], gate)

    def test_new_with_worktree_option(self):
        runner, app = self._runner()
        wt = "/tmp/repo-led"
        res = runner.invoke(
            app,
            [
                "task", "new", "--task-name", "t1", "--objective", "o",
                "--dod", "d", "--output", "out.md", "--ws", "w37",
                "--worktree", wt,
            ],
        )
        self.assertEqual(res.exit_code, 0, res.stdout + res.stderr)
        tracks = list(T.glob_session_dir("w37").glob("*.task.md"))
        self.assertEqual(len(tracks), 1)
        self.assertEqual(T.load(tracks[0])["worktree"], wt)

    def test_new_gate_newline_rejected(self):
        runner, app = self._runner()
        res = runner.invoke(
            app,
            [
                "task",
                "new",
                "--task-name",
                "t1",
                "--objective",
                "o",
                "--dod",
                "d",
                "--output",
                "out.md",
                "--ws",
                "w37",
                "--gate",
                "pytest -q\nruff check .",
            ],
        )
        self.assertNotEqual(res.exit_code, 0)

    def test_ac5_cross_session_dir_taken(self):
        from unittest.mock import patch
        # 造 A 会话目录 (包含 -01)
        sess_a = self.sessions / "w37-20260101000000-111"
        sess_a.mkdir(parents=True)
        (sess_a / "w37-20261120000000-01.task.md").write_text("dummy", encoding="utf-8")
        
        # 造一个更晚的 B 会话目录，作为 CLI 的写入目标
        sess_b = self.sessions / "w37-20261120000000-222"
        sess_b.mkdir(parents=True)
        
        runner, app = self._runner()
        with patch("coherd.cli.datetime") as mock_dt:
            from datetime import datetime, timezone
            mock_dt.now.return_value = datetime(2026, 11, 20, 0, 0, 0, tzinfo=timezone.utc)
            # cli 的 `session_dir_for` 会挑最新的 B 作为写入目标。
            # 但是 A 里已经有 -01 了。应该拿到 -02，而且要落在 B 里。
            res = runner.invoke(app, ["task", "new", "--task-name", "t", "--objective", "o", "--dod", "d", "--output", "out.md", "--ws", "w37"])
            self.assertEqual(res.exit_code, 0, res.stdout + res.stderr)
            
            # 确认落在 B 里，且为 -02
            self.assertTrue((sess_b / "w37-20261120000000-02.task.md").exists())

    def test_ac4_five_concurrent_creates(self):
        from unittest.mock import patch
        sess_b = self.sessions / "w37-20261120000000-222"
        sess_b.mkdir(parents=True)

        runner, app = self._runner()
        with patch("coherd.cli.datetime") as mock_dt:
            from datetime import datetime, timezone
            mock_dt.now.return_value = datetime(2026, 11, 20, 0, 0, 0, tzinfo=timezone.utc)
            
            for _ in range(5):
                res = runner.invoke(app, ["task", "new", "--task-name", "t", "--objective", "o", "--dod", "d", "--output", "out.md", "--ws", "w37"])
                self.assertEqual(res.exit_code, 0, res.stdout + res.stderr)
            
            tracks = sorted([p.name for p in sess_b.glob("w37-20261120000000-*.task.md")])
            self.assertEqual(tracks, [
                "w37-20261120000000-01.task.md",
                "w37-20261120000000-02.task.md",
                "w37-20261120000000-03.task.md",
                "w37-20261120000000-04.task.md",
                "w37-20261120000000-05.task.md"
            ])

    def test_ac6_exhaustion(self):
        from unittest.mock import patch
        sess_a = self.sessions / "w37-20260101000000-111"
        sess_a.mkdir(parents=True)
        for i in range(1, 21):
            (sess_a / f"w37-20261120000000-{i:02d}.task.md").write_text("dummy", encoding="utf-8")
        
        runner, app = self._runner()
        with patch("coherd.cli.datetime") as mock_dt:
            from datetime import datetime, timezone
            mock_dt.now.return_value = datetime(2026, 11, 20, 0, 0, 0, tzinfo=timezone.utc)
            res = runner.invoke(app, ["task", "new", "--task-name", "t", "--objective", "o", "--dod", "d", "--output", "out.md", "--ws", "w37"])
            self.assertNotEqual(res.exit_code, 0)
            self.assertIn("同秒序号耗尽（20 次）", res.stdout + res.stderr)
            all_tracks = list(self.sessions.glob("*/w37-20261120000000-*.task.md"))
            self.assertEqual(len(all_tracks), 20)

    def test_ac9_task_list_alignment(self):
        T.write_new(make_data("was-20261120003153-01", ws="was", status="pending"))
        runner, app = self._runner()
        res = runner.invoke(app, ["task", "list", "--ws", "was"])
        self.assertEqual(res.exit_code, 0)
        self.assertRegex(res.stdout, r"was-20261120003153-01\s+pending\s+2026")


class TaskListScopeTest(SessionsDirMixin, unittest.TestCase):
    """`coherd task list` 缺省作用域 = 当前 ws（HERDR_WORKSPACE_ID）+ done 折叠。

    HERDR_WORKSPACE_ID 必须摘净后再在用例内显式赋值：宿主 pane 内跑测试泄漏该变量会让
    「缺省不限」用例假红（同型事故见 PR #21 / #25）。
    """

    KEY = "HERDR_WORKSPACE_ID"

    def setUp(self):
        super().setUp()
        self._saved = os.environ.get(self.KEY)
        os.environ.pop(self.KEY, None)
        self.addCleanup(self._restore_lazy)

    def _restore_lazy(self):
        if self._saved is None:
            os.environ.pop(self.KEY, None)
        else:
            os.environ[self.KEY] = self._saved

    def _list(self, *args: str):
        from typer.testing import CliRunner

        from coherd import cli

        try:
            runner = CliRunner(mix_stderr=False)
        except TypeError:
            runner = CliRunner()
        return runner.invoke(cli.app, ["task", "list", *args])

    def _seed(self):
        T.write_new(make_data("w99-20261120000000-01", ws="w99", status="pending"))
        T.write_new(make_data("w99-20261120000000-02", ws="w99", status="done"))
        T.write_new(make_data("w88-20261120000000-01", ws="w88", status="active"))

    def test_default_scope_is_env_ws(self):
        self._seed()
        os.environ[self.KEY] = "W99"
        res = self._list()
        self.assertEqual(res.exit_code, 0, res.output)
        self.assertIn("w99-20261120000000-01", res.stdout)
        self.assertNotIn("w88-20261120000000-01", res.stdout)
        self.assertIn("scope: ws=w99", res.stdout)

    def test_explicit_ws_and_all_widen_scope(self):
        self._seed()
        os.environ[self.KEY] = "W99"
        by_flag = self._list("--ws", "w88")
        self.assertEqual(by_flag.exit_code, 0, by_flag.output)
        self.assertIn("w88-20261120000000-01", by_flag.stdout)
        self.assertNotIn("w99-20261120000000-01", by_flag.stdout)
        all_ws = self._list("--all")
        self.assertEqual(all_ws.exit_code, 0, all_ws.output)
        self.assertIn("w88-20261120000000-01", all_ws.stdout)
        self.assertIn("w99-20261120000000-01", all_ws.stdout)

    def test_no_env_falls_back_to_all_and_says_so(self):
        self._seed()
        res = self._list()
        self.assertEqual(res.exit_code, 0, res.output)
        self.assertIn("w88-20261120000000-01", res.stdout)
        self.assertIn("scope: all", res.stdout)

    def test_done_folded_by_default(self):
        self._seed()
        os.environ[self.KEY] = "W99"
        res = self._list()
        self.assertIn("done=1", res.stdout)
        self.assertNotIn("w99-20261120000000-02", res.stdout)
        self.assertIn("done 1 条已折叠", res.stdout)

    def test_tracker_bad_files_warned_in_one_line(self):
        """非法 tracker（frontmatter 损坏 / id 与文件名不符）聚合成一行告警，不逐文件刷屏。"""
        os.environ[self.KEY] = "W99"
        sess = self.sessions / "w99-20261120000000-777"
        sess.mkdir(parents=True)
        (sess / "w99-20261120000000-09.task.md").write_text("dummy", encoding="utf-8")
        T.write_new(make_data("w99-20261120000000-10", ws="w99"))
        mismatch = sess / "w99-20261120000000-11.task.md"
        mismatch.write_text(
            T.render_frontmatter(make_data("w99-other-id", ws="w99")), encoding="utf-8"
        )
        res = self._list()
        self.assertEqual(res.exit_code, 0, res.output)
        err = getattr(res, "stderr", "")
        self.assertEqual(err.count("非法 tracker"), 1, err)
        self.assertIn("跳过 2 个非法 tracker", err)
        self.assertNotIn("w99-20261120000000-11", res.stdout)

    def test_field_invalid_tracker_still_listed_with_one_line_warning(self):
        """字段不合规（缺必填）→ 仍列出（跳过会漏真实在办票）+ 聚合成一行告警。"""
        os.environ[self.KEY] = "W99"
        sess = self.sessions / "w99-20261120000000-888"
        sess.mkdir(parents=True)
        data = make_data("w99-20261120000000-07", ws="w99")
        del data["output_path"]
        (sess / "w99-20261120000000-07.task.md").write_text(
            T.render_frontmatter(data), encoding="utf-8"
        )
        res = self._list()
        self.assertEqual(res.exit_code, 0, res.output)
        self.assertIn("w99-20261120000000-07", res.stdout)
        err = getattr(res, "stderr", "")
        self.assertEqual(err.count("字段不合规"), 1, err)
        self.assertNotIn("跳过", err)  # 不合规走「仍列出」分支，不走「跳过」分支

    def test_clean_tree_warns_nothing(self):
        os.environ[self.KEY] = "W99"
        T.write_new(make_data("w99-20261120000000-01", ws="w99"))
        res = self._list()
        self.assertEqual(getattr(res, "stderr", ""), "")

    def test_status_done_still_lists_detail(self):
        self._seed()
        os.environ[self.KEY] = "W99"
        res = self._list("--status", "done")
        self.assertEqual(res.exit_code, 0, res.output)
        self.assertIn("w99-20261120000000-02", res.stdout)
        self.assertNotIn("已折叠", res.stdout)


class TrackerFilenameInvariantTest(SessionsDirMixin, unittest.TestCase):
    """文件名 stem 必须等于 frontmatter id——脱钩则 task show <id> 定位必失败。"""

    def test_matching_id_accepted(self):
        p = T.write_new(make_data("w37-20260828084854"))
        self.assertTrue(T.id_matches_filename(p, T.load(p)))

    def test_mismatched_id_rejected(self):
        p = T.write_new(make_data("w37-20260828084854"))
        data = T.load(p)
        data["id"] = "w37-other"
        self.assertFalse(T.id_matches_filename(p, data))


class WorktreeAndAtomicityTest(SessionsDirMixin, unittest.TestCase):
    """FR7 / FR9 / FR10 / AC6–AC8: 可选 worktree 字段 + 原子建票 + 单活跃 session 目录自建串行化。"""

    TID = "w37-20260828084854"

    def test_worktree_roundtrip_and_set_status_preserves(self):
        wt = "/srv/worktrees/coherd-coord"
        T.write_new(make_data(self.TID, worktree=wt))
        self.assertEqual(T.find_tracker(self.TID)["worktree"], wt)
        T.set_status(self.TID, "active")
        self.assertEqual(T.find_tracker(self.TID)["worktree"], wt)
        self.assertIn(f"worktree: {wt}\n", Path(T.find_tracker(self.TID)["_path"]).read_text(encoding="utf-8"))

    def test_legacy_without_worktree_is_empty(self):
        p = T.write_new(make_data(self.TID))
        self.assertEqual(T.load(p)["worktree"], "")

    def test_invalid_worktree_rejected(self):
        for bad in ("relative/path", "/a/b\nc", " /rel", 123):
            with self.assertRaises(ValueError):
                T.validate(make_data(self.TID, worktree=bad))

    def test_write_new_exclusive_never_overwrites(self):
        d = make_data(self.TID)
        p = T.write_new(d)
        before = p.read_text(encoding="utf-8")
        with self.assertRaises(FileExistsError):
            T.write_new(d | {"task_name": "clobber"})
        self.assertEqual(before, p.read_text(encoding="utf-8"))

    def test_concurrent_write_new_distinct_ids_no_clobber(self):
        from concurrent.futures import ThreadPoolExecutor

        ids = [f"w37-2026082808485{i}" for i in range(1, 6)]
        with ThreadPoolExecutor(max_workers=5) as pool:
            paths = list(pool.map(lambda tid: T.write_new(make_data(tid)), ids))
        self.assertEqual(len(set(paths)), 5)
        self.assertEqual(sorted(p.name for p in paths), sorted(f"{tid}.task.md" for tid in ids))
        for tid in ids:
            self.assertEqual(T.find_tracker(tid)["id"], tid)

    def test_concurrent_session_dir_for_creates_single_directory(self):
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=6) as pool:
            dirs = list(pool.map(lambda _: T.session_dir_for("w99", create=True), range(6)))
        self.assertEqual(1, len(set(dirs)))
        self.assertEqual(1, len([p for p in self.sessions.iterdir() if p.is_dir()]))
        self.assertFalse(list(self.sessions.glob(".*.session.lock")))


if __name__ == "__main__":
    unittest.main()