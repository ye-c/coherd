"""单测: L2 外部兜底命令层强制（空闲判据 / 冷却 / --force）+ RELOAD_MSG 去 standby。

对应 spec `wey-20261219153311-01` AC7/AC9/AC13（判据与数值定义处 docs/governance.md）。
全部用临时目录注入，不碰真实 ~/.config 与宿主 herdr env。
"""

import os
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from coherd import cli
from coherd import compact as C
from coherd import push as P
from coherd import tracker as T


def _tracker(session_dir: Path, task_id: str, status: str) -> Path:
    session_dir.mkdir(parents=True, exist_ok=True)
    path = session_dir / f"{task_id}.task.md"
    data = {
        "id": task_id,
        "ws": "w9",
        "created_at": "2026-12-19T00:00:00Z",
        "task_name": "t",
        "status": status,
        "parent_id": "",
        "parent_spec": "",
        "objective": "o",
        "dod": "d",
        "output_path": "p",
        "gate": "",
    }
    path.write_text(T.render_frontmatter(data), encoding="utf-8")
    return path


class ReloadMsgTest(unittest.TestCase):
    """AC7/AC9: 重载消息不含 standby 要求，语义为会话治理重载。"""

    def test_reload_msg_has_no_standby_requirement(self):
        self.assertNotIn("standby", C.RELOAD_MSG)

    def test_reload_msg_keeps_contract_reload_and_not_dispatch(self):
        self.assertIn("重新加载 coherd 契约", C.RELOAD_MSG)
        self.assertIn("不是任务分派", C.RELOAD_MSG)

    def test_two_deliveries_order_unchanged(self):
        calls = []
        r = C.run("w9-executor", sender=lambda p, m: calls.append((p, m)) or True)
        self.assertEqual(2, len(calls))
        self.assertTrue(calls[0][1].startswith("/compact"))
        self.assertEqual(C.RELOAD_MSG, calls[1][1])
        self.assertTrue(r["ok"])

    def test_rejected_compact_short_circuits(self):
        calls = []
        r = C.run("w9-executor", sender=lambda p, m: calls.append(m) or False)
        self.assertEqual(1, len(calls))
        self.assertFalse(r["ok"])


class IdleCriterionTest(unittest.TestCase):
    """AC9: 空闲判据 = 全局任务进度列表无 pending/active；force 越过。"""

    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.sessions = Path(self._tmp.name) / "sessions"
        self.home = Path(self._tmp.name) / "cfg"

    def test_inflight_pending_or_active_detected(self):
        _tracker(self.sessions / "w9-1", "w9-1", "pending")
        self.assertTrue(C.has_inflight_tasks(self.sessions))

    def test_all_done_passes(self):
        _tracker(self.sessions / "w9-1", "w9-1", "done")
        _tracker(self.sessions / "w9-2", "w9-2", "done")
        self.assertFalse(C.has_inflight_tasks(self.sessions))

    def test_empty_sessions_dir_passes(self):
        self.assertFalse(C.has_inflight_tasks(self.sessions))

    def test_malformed_tracker_skipped_not_blocking(self):
        d = self.sessions / "w9-1"
        d.mkdir(parents=True)
        (d / "broken.task.md").write_text("not a frontmatter", encoding="utf-8")
        self.assertFalse(C.has_inflight_tasks(self.sessions))

    def test_refuses_when_inflight_without_force(self):
        _tracker(self.sessions / "w9-1", "w9-1", "active")
        reason = C.check_allowed("w9-executor", sessions_dir=self.sessions, config_home=self.home)
        self.assertIsNotNone(reason)
        self.assertIn("pending/active", reason)

    def test_passes_when_no_inflight(self):
        _tracker(self.sessions / "w9-1", "w9-1", "done")
        self.assertIsNone(C.check_allowed("w9-executor", sessions_dir=self.sessions, config_home=self.home))

    def test_force_bypasses_idle_check(self):
        _tracker(self.sessions / "w9-1", "w9-1", "pending")
        self.assertIsNone(
            C.check_allowed("w9-executor", force=True, sessions_dir=self.sessions, config_home=self.home)
        )


class CooldownTest(unittest.TestCase):
    """AC9: 同 peer 冷却期内拒绝，过期放行，force 越过，写失败不阻塞。"""

    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.sessions = Path(self._tmp.name) / "sessions"
        self.home = Path(self._tmp.name) / "cfg"

    def test_record_then_in_cooldown(self):
        now = 1_800_000_000.0
        C.record_compact("w9-executor", config_home=self.home, now=now)
        self.assertTrue(C.in_cooldown("w9-executor", config_home=self.home, now=now + 60))

    def test_expired_passes(self):
        now = 1_800_000_000.0
        C.record_compact("w9-executor", config_home=self.home, now=now)
        later = now + C.COMPACT_COOLDOWN_MINUTES * 60 + 1
        self.assertFalse(C.in_cooldown("w9-executor", config_home=self.home, now=later))

    def test_cooldown_refuses_without_force(self):
        now = time.time()
        C.record_compact("w9-executor", config_home=self.home, now=now)
        reason = C.check_allowed("w9-executor", sessions_dir=self.sessions, config_home=self.home, now=now + 10)
        self.assertIsNotNone(reason)
        self.assertIn("冷却", reason)

    def test_force_bypasses_cooldown(self):
        now = time.time()
        C.record_compact("w9-executor", config_home=self.home, now=now)
        self.assertIsNone(
            C.check_allowed("w9-executor", force=True, sessions_dir=self.sessions, config_home=self.home, now=now + 10)
        )

    def test_write_failure_does_not_raise(self):
        # config_home 指向一个普通文件下（无法建子目录）→ 写失败但不抛
        blocker = Path(self._tmp.name) / "blocker"
        blocker.write_text("x", encoding="utf-8")
        C.record_compact("w9-executor", config_home=blocker)
        self.assertIsNone(C.check_allowed("w9-executor", sessions_dir=self.sessions, config_home=blocker))

    def test_corrupt_state_file_treated_as_empty(self):
        gov = self.home / "governance"
        gov.mkdir(parents=True)
        (gov / "compact-state.json").write_text("{broken", encoding="utf-8")
        self.assertFalse(C.in_cooldown("w9-executor", config_home=self.home))


class CliEnforcementTest(unittest.TestCase):
    """AC9: 命令层强制——拒绝非零退出不投递；ok 才写冷却；--force 越过检查。"""

    def _invoke(self, args: list[str]):
        from typer.testing import CliRunner

        try:
            runner = CliRunner(mix_stderr=False)
        except TypeError:
            runner = CliRunner()
        return runner.invoke(cli.app, ["compact", *args])

    def setUp(self):
        for p in (
            mock.patch.object(P, "known_peers", lambda: None),
            mock.patch.object(P, "ws_from_env", lambda: None),
        ):
            p.start()
            self.addCleanup(p.stop)

    def test_refusal_exits_nonzero_and_does_not_send(self):
        with mock.patch.object(C, "check_allowed", return_value="有在途任务") as chk, mock.patch.object(
            C, "run"
        ) as run:
            res = self._invoke(["w9-executor"])
        self.assertNotEqual(0, res.exit_code)
        self.assertIn("有在途任务", res.output)
        run.assert_not_called()
        chk.assert_called_once_with("w9-executor", force=False)

    def test_ok_records_cooldown(self):
        fake = {"ok": True, "accepted_compact": True, "accepted_reload": True}
        with mock.patch.object(C, "check_allowed", return_value=None), mock.patch.object(
            C, "run", return_value=fake
        ), mock.patch.object(C, "record_compact") as rec:
            res = self._invoke(["w9-executor"])
        self.assertEqual(0, res.exit_code)
        rec.assert_called_once_with("w9-executor")

    def test_not_ok_does_not_record_cooldown(self):
        fake = {"ok": False, "accepted_compact": True, "accepted_reload": False}
        with mock.patch.object(C, "check_allowed", return_value=None), mock.patch.object(
            C, "run", return_value=fake
        ), mock.patch.object(C, "record_compact") as rec:
            res = self._invoke(["w9-executor"])
        self.assertNotEqual(0, res.exit_code)
        rec.assert_not_called()

    def test_force_flag_passed_and_bypasses_checks(self):
        _tmp = TemporaryDirectory()
        self.addCleanup(_tmp.cleanup)
        sessions = Path(_tmp.name) / "sessions"
        _tracker(sessions / "w9-1", "w9-1", "pending")
        fake = {"ok": True, "accepted_compact": True, "accepted_reload": True}
        with mock.patch.object(T, "SESSIONS_DIR", sessions), mock.patch.object(
            T, "CONFIG_HOME", Path(_tmp.name) / "cfg"
        ), mock.patch.object(C, "run", return_value=fake), mock.patch.object(C, "record_compact") as rec:
            res = self._invoke(["w9-executor", "--force"])
        self.assertEqual(0, res.exit_code)
        rec.assert_called_once_with("w9-executor")


if __name__ == "__main__":
    unittest.main()
