"""单测: L2 外部兜底命令层强制（空闲判据 / 冷却 / --force）+ RELOAD_MSG 去 standby。

对应 spec `wey-20261219153311-01` AC7/AC9/AC13（判据与数值定义处 docs/governance.md）。
全部用临时目录注入，不碰真实 ~/.config 与宿主 herdr env。
"""

import json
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

    def test_reload_msg_no_unconditional_standby(self):
        """压缩可能在在途任务中：重载不得无条件要求结束本回合待机。"""
        self.assertIn("继续压缩前的在途动作", C.RELOAD_MSG)
        self.assertNotIn("读完后即结束本回合待机", C.RELOAD_MSG)

    def test_two_deliveries_order_unchanged(self):
        calls = []
        r = C.run("w9-executor", sender=lambda p, m: calls.append((p, m)) or True)
        self.assertEqual(2, len(calls))
        self.assertTrue(calls[0][1].startswith("/compact"))
        self.assertEqual(C.render_reload_msg("w9-executor"), calls[1][1])
        self.assertNotIn("<role>", calls[1][1])
        self.assertIn("executor.md", calls[1][1])
        self.assertTrue(r["ok"])

    def test_rejected_compact_short_circuits(self):
        calls = []
        r = C.run("w9-executor", sender=lambda p, m: calls.append(m) or False)
        self.assertEqual(1, len(calls))
        self.assertFalse(r["ok"])


class IdleCriterionTest(unittest.TestCase):
    """AC7: 空闲判据 = 当前 ws 最新会话目录任务进度无 pending/active；force 越过。"""

    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.sessions = Path(self._tmp.name) / "sessions"
        self.home = Path(self._tmp.name) / "cfg"
        # 宿主 env 摘净：HERDR_WORKSPACE_ID 清空 → ws 由对端名前缀派生（测试密闭）
        p = mock.patch.dict(os.environ, {"HERDR_WORKSPACE_ID": ""})
        p.start()
        self.addCleanup(p.stop)

    def test_inflight_pending_or_active_detected(self):
        _tracker(self.sessions / "w9-1", "w9-1", "pending")
        self.assertTrue(C.has_inflight_tasks(self.sessions, "w9"))

    def test_all_done_passes(self):
        _tracker(self.sessions / "w9-1", "w9-1", "done")
        _tracker(self.sessions / "w9-2", "w9-2", "done")
        self.assertFalse(C.has_inflight_tasks(self.sessions, "w9"))

    def test_empty_sessions_dir_passes(self):
        self.assertFalse(C.has_inflight_tasks(self.sessions, "w9"))

    def test_old_ws_residue_does_not_block_current_ws(self):
        # 历史旧 ws 残留 pending/active 不计（修复全局扫描永久阻断）
        _tracker(self.sessions / "w0-old", "w0-old", "pending")
        _tracker(self.sessions / "w0-old", "w0-old2", "active")
        _tracker(self.sessions / "w9-new", "w9-new", "done")
        self.assertFalse(C.has_inflight_tasks(self.sessions, "w9"))
        self.assertIsNone(
            C.check_allowed("w9-executor", ws="w9", sessions_dir=self.sessions, config_home=self.home)
        )

    def test_older_same_ws_session_residue_does_not_block_latest(self):
        _tracker(self.sessions / "w9-20260101000000-1", "w9-20260101000000-1", "pending")
        _tracker(self.sessions / "w9-20261220000000-1", "w9-20261220000000-1", "done")
        self.assertFalse(C.has_inflight_tasks(self.sessions, "w9"))

    def test_latest_current_ws_session_inflight_blocks(self):
        _tracker(self.sessions / "w9-20260101000000-1", "w9-20260101000000-1", "done")
        _tracker(self.sessions / "w9-20261220000000-1", "w9-20261220000000-1", "active")
        self.assertTrue(C.has_inflight_tasks(self.sessions, "w9"))

    def test_no_current_ws_session_dir_passes(self):
        _tracker(self.sessions / "w0-old", "w0-old", "pending")
        self.assertFalse(C.has_inflight_tasks(self.sessions, "w9"))

    def test_malformed_tracker_fails_safe_blocks(self):
        # fail-safe: 当前会话目录损坏 tracker 不得当作「无在途」放行 → 视为阻断
        d = self.sessions / "w9-1"
        d.mkdir(parents=True)
        (d / "broken.task.md").write_text("not a frontmatter", encoding="utf-8")
        self.assertTrue(C.has_inflight_tasks(self.sessions, "w9"))
        reason = C.check_allowed("w9-executor", sessions_dir=self.sessions, config_home=self.home)
        self.assertIsNotNone(reason)
        self.assertIn("fail-safe", reason)

    def test_ws_from_peer_forms(self):
        self.assertEqual("wez", C.ws_from_peer("wez-executor"))
        self.assertEqual("w1-x", C.ws_from_peer("w1-x-executor-2"))
        self.assertEqual("dev", C.ws_from_peer("dev-executor"))
        self.assertEqual("wez", C.ws_from_peer("wez-coordinator"))
        self.assertIsNone(C.ws_from_peer("executor"))
        self.assertIsNone(C.ws_from_peer("weird-name"))

    def test_peer_ws_beats_env_and_explicit(self):
        # 跨 ws 修正：环境/调用方 ws 不得覆盖对端 ws（反向注入 env 优先 → 本用例转红）
        with mock.patch.dict(os.environ, {"HERDR_WORKSPACE_ID": "WEY"}):
            self.assertEqual("wez", C._ws_from_peer_or_env("wez-executor", ws="wey"))

    def test_env_and_explicit_fallback_when_no_peer_ws(self):
        with mock.patch.dict(os.environ, {"HERDR_WORKSPACE_ID": "WEY"}):
            self.assertEqual("wey", C._ws_from_peer_or_env("weird-name"))
            self.assertEqual("w1", C._ws_from_peer_or_env("weird-name", ws="w1"))

    def test_cross_ws_checks_target_ws_not_caller(self):
        # env 调用方=wey（干净），目标对端 wez 最新有 pending → 拒绝
        _tracker(self.sessions / "wey-20261220000000-1", "wey-20261220000000-1", "done")
        _tracker(self.sessions / "wez-20261220000000-1", "wez-20261220000000-1", "pending")
        with mock.patch.dict(os.environ, {"HERDR_WORKSPACE_ID": "wey"}):
            reason = C.check_allowed("wez-executor", sessions_dir=self.sessions, config_home=self.home)
        self.assertIsNotNone(reason)
        self.assertIn("pending/active", reason)

    def test_cross_ws_ignores_caller_ws_residue(self):
        # 调用方 wey 最新有在途，但目标 wez 干净 → 放行（不查调用方 ws）
        _tracker(self.sessions / "wey-20261220000000-1", "wey-20261220000000-1", "pending")
        _tracker(self.sessions / "wez-20261220000000-1", "wez-20261220000000-1", "done")
        with mock.patch.dict(os.environ, {"HERDR_WORKSPACE_ID": "wey"}):
            self.assertIsNone(C.check_allowed("wez-executor", sessions_dir=self.sessions, config_home=self.home))

    def test_cross_ws_old_session_residue_ignored(self):
        _tracker(self.sessions / "wez-20260101000000-1", "wez-20260101000000-1", "active")
        _tracker(self.sessions / "wez-20261220000000-1", "wez-20261220000000-1", "done")
        _tracker(self.sessions / "wey-20261220000000-1", "wey-20261220000000-1", "done")
        with mock.patch.dict(os.environ, {"HERDR_WORKSPACE_ID": "wey"}):
            self.assertIsNone(C.check_allowed("wez-executor", sessions_dir=self.sessions, config_home=self.home))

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
        p = mock.patch.dict(os.environ, {"HERDR_WORKSPACE_ID": ""})
        p.start()
        self.addCleanup(p.stop)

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
            mock.patch.dict(os.environ, {"HERDR_WORKSPACE_ID": "", "HERDR_SOCKET_PATH": ""}),
        ):
            p.start()
            self.addCleanup(p.stop)
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.sess_file = Path(self._tmp.name) / "sess.jsonl"
        self.sess_file.write_text("", encoding="utf-8")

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
            C, "peer_session_path", return_value=str(self.sess_file)
        ), mock.patch.object(
            C, "make_compact_done_waiter", return_value=lambda peer: True
        ), mock.patch.object(C, "run", return_value=fake), mock.patch.object(
            C, "record_compact"
        ) as rec:
            res = self._invoke(["w9-executor"])
        self.assertEqual(0, res.exit_code)
        rec.assert_called_once_with("w9-executor", force=False)

    def test_not_ok_does_not_record_cooldown(self):
        fake = {"ok": False, "accepted_compact": True, "accepted_reload": False}
        with mock.patch.object(C, "check_allowed", return_value=None), mock.patch.object(
            C, "peer_session_path", return_value=str(self.sess_file)
        ), mock.patch.object(
            C, "make_compact_done_waiter", return_value=lambda peer: True
        ), mock.patch.object(C, "run", return_value=fake), mock.patch.object(C, "record_compact") as rec:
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
        ), mock.patch.object(C, "peer_session_path", return_value=str(self.sess_file)), mock.patch.object(
            C, "make_compact_done_waiter", return_value=lambda peer: True
        ), mock.patch.object(C, "run", return_value=fake), mock.patch.object(C, "record_compact") as rec:
            res = self._invoke(["w9-executor", "--force"])
        self.assertEqual(0, res.exit_code)
        rec.assert_called_once_with("w9-executor", force=True)
        self.assertIn("用户显式触发 --force", res.output)


class WaitCompactDoneTest(unittest.TestCase):
    """FR1/AC1-AC3: L2 以「会话 jsonl 新增 compaction 条目」为确定性完成判据（不用当前态匹配）。"""

    def _sess(self, d: Path, lines: list[str], name: str = "sess.jsonl") -> Path:
        p = d / name
        p.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return p

    def _run(self, **kw):
        calls = []
        kwargs = dict(sender=lambda p, m: calls.append(m) or True)
        kwargs.update(kw)
        r = C.run("w9-executor", **kwargs)
        return r, calls

    def test_old_compaction_entry_before_offset_does_not_count(self):
        with TemporaryDirectory() as tmp:
            p = self._sess(Path(tmp), [json.dumps({"type": "message"}), json.dumps({"type": "compaction", "summary": "old"})])
            offset = p.stat().st_size
            clock = {"t": 0.0}
            ok = C.wait_compact_entry(
                str(p), offset, timeout_ms=1000, poll_interval=0.2,
                now_fn=lambda: clock.__setitem__("t", clock["t"] + 5.0) or clock["t"],
                sleep_fn=lambda s: None,
            )
            self.assertFalse(ok)  # 发送前已有的旧 compaction 条目不算；未新增 → 超时 False

    def test_immediate_idle_peer_does_not_pass_old_trap(self):
        # 旧实现 wait_peer_idle 对「当前 idle」立即 True；新等待器不因对端空闲（无新条目）放行
        with TemporaryDirectory() as tmp:
            p = self._sess(Path(tmp), [json.dumps({"type": "message"})])
            clock = {"t": 0.0}
            slept = []
            waiter = C.make_compact_done_waiter(
                "w9-executor", timeout_ms=1000, poll_interval=0.2,
                session_path_fn=lambda peer: str(p),
                now_fn=lambda: clock.__setitem__("t", clock["t"] + 0.3) or clock["t"],
                sleep_fn=lambda s: slept.append(s),
            )
            self.assertFalse(waiter("w9-executor"))
            self.assertGreater(len(slept), 0)  # 确实等待过而不是立即放行

    def test_new_compaction_entry_after_offset_confirms(self):
        with TemporaryDirectory() as tmp:
            p = self._sess(Path(tmp), [json.dumps({"type": "message"})])
            offset = p.stat().st_size
            with p.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"type": "compaction", "summary": "new"}) + "\n")
            clock = {"t": 0.0}
            slept = []
            ok = C.wait_compact_entry(
                str(p), offset, timeout_ms=1000,
                now_fn=lambda: clock.__setitem__("t", clock["t"] + 0.01) or clock["t"],
                sleep_fn=lambda s: slept.append(s),
            )
            self.assertTrue(ok)
            self.assertIn(C.COMPACT_CONFIRM_GRACE_S, slept)  # 检测到条目后留极短宽限再投递

    def test_waits_through_polls_until_entry_appears(self):
        with TemporaryDirectory() as tmp:
            p = self._sess(Path(tmp), [json.dumps({"type": "message"})])
            clock = {"t": 0.0, "polls": 0}
            def fake_sleep(_s):
                clock["t"] += 0.2
                clock["polls"] += 1
                if clock["polls"] >= 2:
                    with p.open("a", encoding="utf-8") as f:
                        f.write(json.dumps({"type": "compaction"}) + "\n")
            ok = C.wait_compact_entry(
                str(p), p.stat().st_size, timeout_ms=5000, poll_interval=0.2,
                now_fn=lambda: clock["t"], sleep_fn=fake_sleep,
            )
            self.assertTrue(ok)
            self.assertGreaterEqual(clock["polls"], 2)

    def test_done_peer_still_confirmed_via_session_entry(self):
        # 判据不看 agent 状态：idle/done 均可接收，不存在因排除 done 导致的误超时
        with TemporaryDirectory() as tmp:
            p = self._sess(Path(tmp), [json.dumps({"type": "compaction"})])
            self.assertTrue(C.wait_compact_entry(str(p), 0, now_fn=lambda: 0.0, sleep_fn=lambda s: None))
            # 不再依赖 herdr agent wait（当前态匹配）
            src = Path(C.__file__).read_text(encoding="utf-8")
            self.assertNotIn("wait_peer_idle", src)
            self.assertNotIn('"wait"', src)

    def test_no_session_path_fails_immediately_without_waiting(self):
        slept = []
        waiter = C.make_compact_done_waiter(
            "w9-executor", session_path_fn=lambda peer: None,
            now_fn=lambda: 0.0, sleep_fn=lambda s: slept.append(s),
        )
        self.assertFalse(waiter("w9-executor"))
        self.assertEqual([], slept)

    def test_peer_session_path_from_agent_list(self):
        agents = [
            {
                "name": "w9-executor",
                "agent": "pi",
                "agent_session": {"kind": "path", "value": "/tmp/s.jsonl"},
            }
        ]
        with mock.patch.dict(os.environ, {"HERDR_SOCKET_PATH": "/tmp/fake.sock"}), mock.patch(
            "coherd.client.agent_list", return_value=agents
        ):
            self.assertEqual("/tmp/s.jsonl", C.peer_session_path("w9-executor"))
            self.assertIsNone(C.peer_session_path("w9-reviewer"))

    def test_non_pi_session_rejected(self):
        for kind in ("codex", "omp"):
            agents = [
                {
                    "name": "w9-executor",
                    "agent": kind,
                    "agent_session": {"kind": "path", "value": "/tmp/s.jsonl"},
                }
            ]
            with mock.patch.dict(os.environ, {"HERDR_SOCKET_PATH": "/tmp/fake.sock"}), mock.patch(
                "coherd.client.agent_list", return_value=agents
            ):
                self.assertIsNone(C.peer_session_path("w9-executor"))

    def test_no_socket_env_falls_back_to_herdr_cli(self):
        out = json.dumps(
            {
                "result": {
                    "agents": [
                        {
                            "name": "w9-executor",
                            "agent": "pi",
                            "agent_session": {"kind": "path", "value": "/tmp/cli.jsonl"},
                        }
                    ]
                }
            }
        )
        with mock.patch.dict(os.environ, {"HERDR_SOCKET_PATH": ""}), mock.patch.object(
            C.subprocess, "run", return_value=mock.Mock(returncode=0, stdout=out)
        ) as run:
            self.assertEqual("/tmp/cli.jsonl", C.peer_session_path("w9-executor"))
        self.assertEqual(["herdr", "agent", "list"], run.call_args[0][0])

    def test_no_socket_env_cli_failure_returns_none(self):
        with mock.patch.dict(os.environ, {"HERDR_SOCKET_PATH": ""}), mock.patch.object(
            C.subprocess, "run", side_effect=FileNotFoundError
        ):
            self.assertIsNone(C.peer_session_path("w9-executor"))
        with mock.patch.dict(os.environ, {"HERDR_SOCKET_PATH": ""}), mock.patch.object(
            C.subprocess, "run", return_value=mock.Mock(returncode=1, stdout="")
        ):
            self.assertIsNone(C.peer_session_path("w9-executor"))

    def test_truncated_file_with_old_compaction_not_confirmed(self):
        # 截断/轮转（size < start_offset）→ 未确认 False，不得回退文件头重扫旧条目
        with TemporaryDirectory() as tmp:
            p = self._sess(
                Path(tmp),
                [
                    json.dumps({"type": "message"}),
                    json.dumps({"type": "compaction", "summary": "old"}),
                    json.dumps({"type": "pad", "x": "y" * 80}),
                ],
            )
            offset = p.stat().st_size
            p.write_text(
                json.dumps({"type": "message"}) + "\n" + json.dumps({"type": "compaction", "summary": "old"}) + "\n",
                encoding="utf-8",
            )
            self.assertLess(p.stat().st_size, offset)
            clock = {"t": 0.0}
            ok = C.wait_compact_entry(
                str(p), offset, timeout_ms=1000, grace_s=0,
                now_fn=lambda: clock.__setitem__("t", clock["t"] + 0.5) or clock["t"],
                sleep_fn=lambda s: None,
            )
            self.assertFalse(ok)

    def test_offset_record_failure_unconfirmed(self):
        slept = []
        waiter = C.make_compact_done_waiter(
            "w9-executor",
            session_path_fn=lambda peer: "/nonexistent/cohered/s.jsonl",
            timeout_ms=500,
            grace_s=0,
            now_fn=lambda: 0.0,
            sleep_fn=lambda s: slept.append(s),
        )
        self.assertFalse(waiter("w9-executor"))
        self.assertEqual([], slept)

    def test_scan_compaction_incremental_and_half_line(self):
        with TemporaryDirectory() as tmp:
            p = self._sess(Path(tmp), [json.dumps({"type": "message"})])
            start = p.stat().st_size
            msg2 = json.dumps({"type": "message", "n": 2})
            comp = json.dumps({"type": "compaction", "summary": "new"})
            with p.open("a", encoding="utf-8") as f:
                f.write(msg2 + "\n" + comp[:10])  # 完整行 + 半行
            found, pos1, ok1 = C._scan_compaction(str(p), start, start)
            self.assertFalse(found)
            self.assertTrue(ok1)
            # 只消费完整行，半行留待下轮（scan_pos 推进到半行之前）
            self.assertEqual(start + len(msg2) + 1, pos1)
            with p.open("a", encoding="utf-8") as f:
                f.write(comp[10:] + "\n")
            found2, pos2, ok2 = C._scan_compaction(str(p), start, pos1)
            self.assertTrue(found2)
            self.assertTrue(ok2)
            self.assertEqual(p.stat().st_size, pos2)

    def test_wait_loop_scan_pos_advances_incrementally(self):
        # 反向注入「每轮从 start_offset 重读」→ seen 两次相等 → 本用例转红
        with TemporaryDirectory() as tmp:
            p = self._sess(Path(tmp), [json.dumps({"type": "message"})])
            start = p.stat().st_size
            msg2 = json.dumps({"type": "message", "n": 2})
            with p.open("a", encoding="utf-8") as f:
                f.write(msg2 + "\n")
            clock = {"t": 0.0}
            added = {"done": False}
            def fake_sleep(s):
                clock["t"] += s
                if not added["done"]:
                    added["done"] = True
                    with p.open("a", encoding="utf-8") as f:
                        f.write(json.dumps({"type": "compaction"}) + "\n")
            orig = C._scan_compaction
            seen: list[int] = []
            def wrapper(path, start_offset, scan_pos):
                seen.append(scan_pos)
                return orig(path, start_offset, scan_pos)
            with mock.patch.object(C, "_scan_compaction", side_effect=wrapper):
                ok = C.wait_compact_entry(
                    str(p), start, timeout_ms=5000, poll_interval=0.1, grace_s=0,
                    now_fn=lambda: clock["t"], sleep_fn=fake_sleep,
                )
            self.assertTrue(ok)
            self.assertGreaterEqual(len(seen), 2)
            self.assertGreater(seen[-1], seen[0])

    def test_grace_bounded_by_remaining_budget(self):
        with TemporaryDirectory() as tmp:
            p = self._sess(Path(tmp), [json.dumps({"type": "compaction"})])
            clock = {"t": 0.0}
            def sleep(s):
                clock["t"] += s
            ok = C.wait_compact_entry(
                str(p), 0, timeout_ms=100, poll_interval=0.05, grace_s=0.3,
                now_fn=lambda: clock["t"], sleep_fn=sleep,
            )
            self.assertTrue(ok)
            self.assertLessEqual(clock["t"], 0.1 + 1e-9)  # 宽限截到剩余预算，不超超时

    def test_timeout_does_not_send_reload_and_not_ok(self):
        r, calls = self._run(wait_compact_done=lambda p: False)
        self.assertEqual(1, len(calls))  # 只发了 /compact
        self.assertFalse(r["ok"])
        self.assertTrue(r["timed_out"])
        self.assertFalse(r["accepted_reload"])

    def test_wait_success_sends_reload_once(self):
        seen = []
        r, calls = self._run(wait_compact_done=lambda p: seen.append(p) or True)
        self.assertEqual(["w9-executor"], seen)
        self.assertEqual(2, len(calls))
        self.assertTrue(r["ok"])
        self.assertFalse(r["timed_out"])

    def test_default_wait_timeout_is_90s(self):
        self.assertEqual(90000, C.COMPACT_WAIT_DONE_TIMEOUT_MS)
        self.assertGreater(C.COMPACT_POLL_INTERVAL_S, 0)
        self.assertGreater(C.COMPACT_CONFIRM_GRACE_S, 0)

    def test_record_compact_force_flag_persisted(self):
        with TemporaryDirectory() as tmp:
            C.record_compact("w9-executor", config_home=tmp, now=1.0, force=True)
            state = C.read_compact_state(tmp)
            self.assertTrue(state["w9-executor"]["force"])

    def test_render_reload_msg_role_substitution(self):
        msg = C.render_reload_msg("w9-executor-2")
        self.assertIn("executor.md", msg)
        self.assertNotIn("<role>", msg)
        self.assertIn("角色.md", C.render_reload_msg("opaque-name"))

    def test_role_of_takes_last_segment(self):
        # 工作区名含角色词（dev-executor）不误判：取末段真实角色
        self.assertEqual("executor", C.role_of("dev-executor"))
        self.assertEqual("executor", C.role_of("w9-executor-2"))
        self.assertIn("executor.md", C.render_reload_msg("dev-executor"))


class CliWaitAndForceTest(unittest.TestCase):
    """AC7: CLI 默认确认真实压缩完成；超时非零退出不写冷却；--settle 覆盖；--force 打标。"""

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
            mock.patch.dict(os.environ, {"HERDR_WORKSPACE_ID": "", "HERDR_SOCKET_PATH": ""}),
        ):
            p.start()
            self.addCleanup(p.stop)
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.sess_file = Path(self._tmp.name) / "sess.jsonl"
        self.sess_file.write_text("", encoding="utf-8")

    def test_default_prechecks_path_and_passes_waiter(self):
        fake = {"ok": True, "accepted_compact": True, "accepted_reload": True}
        sentinel = lambda peer: True  # noqa: E731
        with mock.patch.object(C, "check_allowed", return_value=None), mock.patch.object(
            C, "peer_session_path", return_value=str(self.sess_file)
        ) as pre, mock.patch.object(
            C, "make_compact_done_waiter", return_value=sentinel
        ), mock.patch.object(C, "run", return_value=fake) as run, mock.patch.object(C, "record_compact"):
            res = self._invoke(["w9-executor"])
        self.assertEqual(0, res.exit_code)
        pre.assert_called_once_with("w9-executor")
        self.assertIs(run.call_args.kwargs.get("wait_compact_done"), sentinel)

    def test_precheck_failure_does_not_send_and_message_not_timeout(self):
        with mock.patch.object(C, "check_allowed", return_value=None), mock.patch.object(
            C, "peer_session_path", return_value=None
        ), mock.patch.object(C, "run") as run, mock.patch.object(C, "record_compact") as rec:
            res = self._invoke(["w9-executor"])
        self.assertNotEqual(0, res.exit_code)
        run.assert_not_called()  # 发送前预检失败：绝不先发 /compact
        rec.assert_not_called()
        self.assertIn("无法取得或读取对端 pi 会话记录文件", res.output)
        self.assertIn("未发送", res.output)
        self.assertIn("--settle", res.output)
        self.assertNotIn("超时", res.output)

    def test_precheck_getsize_failure_does_not_send(self):
        # 路径存在但文件不存在/不可取大小（getsize 抛 OSError）→ 发送前拒绝，不调 run
        missing = str(Path(self._tmp.name) / "missing-sess.jsonl")
        with mock.patch.object(C, "check_allowed", return_value=None), mock.patch.object(
            C, "peer_session_path", return_value=missing
        ), mock.patch.object(C, "run") as run, mock.patch.object(C, "record_compact") as rec:
            res = self._invoke(["w9-executor"])
        self.assertNotEqual(0, res.exit_code)
        run.assert_not_called()
        rec.assert_not_called()
        self.assertIn("无法取得或读取对端 pi 会话记录文件", res.output)
        self.assertIn("未发送", res.output)
        self.assertNotIn("超时", res.output)

    def test_timeout_exits_nonzero_and_does_not_record(self):
        fake = {"ok": False, "accepted_compact": True, "accepted_reload": False, "timed_out": True}
        with mock.patch.object(C, "check_allowed", return_value=None), mock.patch.object(
            C, "peer_session_path", return_value=str(self.sess_file)
        ), mock.patch.object(
            C, "make_compact_done_waiter", return_value=lambda peer: False
        ), mock.patch.object(C, "run", return_value=fake), mock.patch.object(C, "record_compact") as rec:
            res = self._invoke(["w9-executor"])
        self.assertNotEqual(0, res.exit_code)
        self.assertIn("未确认对端压缩完成", res.output)
        self.assertIn("--settle", res.output)
        self.assertIn("90s", res.output)
        self.assertIn("可能仍会完成", res.output)
        rec.assert_not_called()

    def test_settle_option_overrides_wait(self):
        fake = {"ok": True, "accepted_compact": True, "accepted_reload": True}
        with mock.patch.object(C, "check_allowed", return_value=None), mock.patch.object(
            C, "peer_session_path"
        ) as pre, mock.patch.object(C, "run", return_value=fake) as run, mock.patch.object(
            C, "record_compact"
        ):
            res = self._invoke(["w9-executor", "--settle", "0.5"])
        self.assertEqual(0, res.exit_code)
        pre.assert_not_called()  # 显式固定等待覆盖：不做路径预检
        self.assertIsNone(run.call_args.kwargs.get("wait_compact_done"))
        self.assertEqual(0.5, run.call_args.kwargs.get("settle"))


if __name__ == "__main__":
    unittest.main()
