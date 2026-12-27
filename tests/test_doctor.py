"""coherd.doctor 单测：按需只读健康检查（issue #24，AC1–AC9）。

密闭：COHERD_CONFIG_HOME 指临时目录（reload tracker）+ 清宿主 HERDR_* env +
patch cli.subprocess（不调真 herdr）；纯函数测试注入固定 now。
"""

import importlib
import json
import os
import subprocess
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from typer.testing import CliRunner

from coherd import cli as C
from coherd import doctor as D
from coherd import tracker as T

WS = "w24"
_ENV_KEYS = (
    "HERDR_WORKSPACE_ID",
    "HERDR_SOCKET_PATH",
    "COHERD_ROLE",
    "HERDR_AGENT_NAME",
    "HERDR_PANE_ID",
)
NOW = datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc)


def _event(
    frm: str,
    to: str,
    ts: datetime,
    from_index: int | None = 1,
    to_index: int | None = 1,
) -> str:
    obj = {
        "ws": WS,
        "from": frm,
        "to": to,
        "type": "feedback",
        "msg_id": "1-abc",
        "ts": ts.isoformat(),
        "body": "x",
    }
    if from_index is not None:
        obj["from_index"] = from_index
    if to_index is not None:
        obj["to_index"] = to_index
    return json.dumps(obj, ensure_ascii=False)


def _agent(name: str, status: str = "idle") -> dict:
    return {"name": name, "agent_status": status, "agent": "pi"}


class DoctorUnitTest(unittest.TestCase):
    """纯函数 render_report：固定 now，不碰文件系统与 subprocess。"""

    def _run(self, agents, lines, **kw):
        return D.render_report(
            ws=WS, agents=agents, event_lines=lines, now=NOW, **kw
        )

    def test_stale_and_fresh_and_unknown(self):
        # AC1 / AC2：200 分钟前标 stale，5 分钟前不标；无记录标 unknown
        lines = [
            _event("executor", "reviewer", NOW - timedelta(minutes=200)),
            _event("coordinator", "reviewer", NOW - timedelta(minutes=5)),
        ]
        out = self._run(
            [
                _agent("w24-executor"),
                _agent("w24-reviewer"),
                _agent("w24-libero"),
            ],
            lines,
        )
        stale_line = next(l for l in out.splitlines() if l.strip().startswith("executor"))
        fresh_line = next(l for l in out.splitlines() if l.strip().startswith("reviewer"))
        self.assertIn("stale", stale_line)
        self.assertIn("超过 120 分钟", stale_line)
        self.assertIn("200 分钟前", stale_line)
        self.assertNotIn("stale", fresh_line)
        self.assertIn("5 分钟前", fresh_line)
        self.assertIn("libero  unknown", out)

    def test_blocked_listed_and_none(self):
        # AC3：列出 blocked 槽位；无 blocked 时明确输出无 blocked
        out = self._run([_agent("w24-executor", "blocked"), _agent("w24-reviewer")], [])
        self.assertIn("w24-executor", out.split("blocked 槽位")[1])
        out2 = self._run([_agent("w24-reviewer")], [])
        self.assertIn("无 blocked", out2)

    def test_limitation_notes_present(self):
        # AC8：三条局限性注记
        out = self._run([], [])
        self.assertIn("发送侧", out)
        self.assertIn("非实时", out)
        self.assertIn("不构成 agent 侧活性判定授权", out)

    def test_corrupt_lines_skipped(self):
        # AC7：损坏行跳过，其余记录正常统计
        lines = [
            "{not json",
            "",
            json.dumps({"from": "executor", "ts": "not-a-ts"}),
            _event("executor", "reviewer", NOW - timedelta(minutes=10)),
        ]
        out = self._run([], lines)
        self.assertIn("跳过 2 条损坏审计记录", out)
        self.assertIn("executor  最后活动", out)
        self.assertIn("10 分钟前", out)

    def test_multi_executor_indices_isolated(self):
        # AC9：两个执行者编号各自独立，不串
        lines = [
            _event("executor", "coordinator", NOW - timedelta(minutes=5), from_index=1),
            _event("executor", "coordinator", NOW - timedelta(minutes=200), from_index=2),
        ]
        out = self._run([], lines)
        l1 = next(l for l in out.splitlines() if l.strip().startswith("executor "))
        l2 = next(l for l in out.splitlines() if l.strip().startswith("executor#2"))
        self.assertIn("5 分钟前", l1)
        self.assertNotIn("stale", l1)
        self.assertIn("200 分钟前", l2)
        self.assertIn("stale", l2)

    def test_old_events_without_index_default_to_1(self):
        # D5：旧行缺 from_index/to_index 按 1
        lines = [
            _event(
                "executor",
                "reviewer",
                NOW - timedelta(minutes=3),
                from_index=None,
                to_index=None,
            )
        ]
        out = self._run([], lines)
        self.assertIn("executor  最后活动", out)
        self.assertIn("reviewer  最后活动", out)

    def test_cross_ws_and_non_slot_entities_excluded(self):
        # revise-1 / D6：其它 ws agent、裸名、user 不得进入本 ws 报告
        agents = [
            _agent("w99-libero", "blocked"),
            _agent("w22-coordinator"),
            _agent("pi"),
            _agent("w24-executor"),
        ]
        lines = [_event("coordinator", "user", NOW - timedelta(minutes=5))]
        out = self._run(agents, lines)
        self.assertNotIn("w99", out)
        self.assertNotIn("w22", out)
        self.assertNotIn("user", out)
        self.assertNotIn("pi  unknown", out)
        self.assertIn("executor  unknown", out)
        self.assertIn("coordinator  最后活动", out)
        self.assertIn("无 blocked", out)

    def test_agent_in_ws_by_workspace_id_field(self):
        # 槽位包含条件：名字 ${ws}- 前缀 或 workspace_id == ws，且 role 属契约角色
        agents = [
            {"name": "executor", "workspace_id": WS, "agent_status": "blocked"},
            {"name": "reviewer", "workspace_id": "w99", "agent_status": "blocked"},
        ]
        out = self._run(agents, [])
        self.assertIn("executor  unknown", out)
        self.assertIn("executor", out.split("blocked 槽位")[1])
        self.assertNotIn("reviewer", out)

    def test_agents_unavailable_degrades_blocked(self):
        # AC6：快照不可用 → 活动仍输出，blocked 给降级说明
        lines = [_event("executor", "reviewer", NOW - timedelta(minutes=2))]
        out = self._run([], lines, agents_available=False)
        self.assertIn("executor  最后活动", out)
        self.assertIn("blocked 不可知", out)


class DoctorCliTest(unittest.TestCase):
    """CLI 层：临时 COHERD_CONFIG_HOME + fake herdr，验证端到端行为与只读性。"""

    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self._saved = {k: os.environ.get(k) for k in _ENV_KEYS}
        for k in _ENV_KEYS:
            os.environ.pop(k, None)
        os.environ["COHERD_CONFIG_HOME"] = str(self.tmp)
        importlib.reload(T)
        self.addCleanup(self._restore)
        self.sessions = T.SESSIONS_DIR
        self.runner = CliRunner()
        self.herdr_calls: list[list[str]] = []
        self.set_agents([])

    def _restore(self):
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        os.environ.pop("COHERD_CONFIG_HOME", None)
        importlib.reload(T)

    def set_agents(self, agents: list[dict]) -> None:
        payload = json.dumps({"result": {"agents": agents}})
        def fake_run(cmd, **kw):
            self.herdr_calls.append(cmd)
            return mock.Mock(returncode=0, stdout=payload, stderr="")

        p = mock.patch.object(C.subprocess, "run", side_effect=fake_run)
        p.start()
        self.addCleanup(p.stop)

    def _session(self, ws: str = WS, name: str = "w24-20261227152941-548254") -> Path:
        d = self.sessions / name
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _doctor(self, *args: str):
        return self.runner.invoke(C.app, ["doctor", *args])

    def test_stale_fresh_and_limitations_via_cli(self):
        # AC1 / AC2 / AC8：CLI 端到端
        sess = self._session()
        now = datetime.now(timezone.utc)
        (sess / "events.log").write_text(
            "\n".join(
                [
                    _event("executor", "reviewer", now - timedelta(minutes=200)),
                    _event("coordinator", "reviewer", now - timedelta(minutes=5)),
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        self.set_agents([_agent("w24-executor"), _agent("w24-reviewer")])
        res = self._doctor("--ws", WS)
        self.assertEqual(res.exit_code, 0, res.output)
        self.assertIn("stale", res.output)
        self.assertIn("超过 120 分钟", res.output)
        self.assertIn("发送侧", res.output)
        self.assertIn("非实时", res.output)
        self.assertIn("不构成 agent 侧活性判定授权", res.output)

    def test_readonly_no_side_effects(self):
        # AC4：不写文件/不发消息/不增日志行/不建后台进程
        sess = self._session()
        log = sess / "events.log"
        content = _event("executor", "reviewer", datetime.now(timezone.utc)) + "\n"
        log.write_text(content, encoding="utf-8")
        before = {
            str(p): (p.stat().st_mtime_ns, p.read_bytes())
            for p in self.tmp.rglob("*")
            if p.is_file()
        }
        self.set_agents([_agent("w24-executor")])
        res = self._doctor("--ws", WS)
        self.assertEqual(res.exit_code, 0, res.output)
        after = {
            str(p): (p.stat().st_mtime_ns, p.read_bytes())
            for p in self.tmp.rglob("*")
            if p.is_file()
        }
        self.assertEqual(before, after)
        # 只调 herdr agent list（只读），不发 prompt
        self.assertEqual(self.herdr_calls, [["herdr", "agent", "list"]])

    def test_no_session_dir_degrades(self):
        # AC5：无会话目录 → 降级说明 + 退出码 0，blocked 仍可见，且不新建目录
        self.set_agents([_agent("w24-executor", "blocked")])
        res = self._doctor("--ws", WS)
        self.assertEqual(res.exit_code, 0, res.output)
        self.assertIn("降级", res.output)
        self.assertIn("无会话目录", res.output)
        self.assertIn("w24-executor", res.output)
        self.assertFalse(self.sessions.exists())

    def test_no_events_log_degrades(self):
        # AC5：会话目录存在但无审计日志
        self._session()
        self.set_agents([_agent("w24-executor", "blocked")])
        res = self._doctor("--ws", WS)
        self.assertEqual(res.exit_code, 0, res.output)
        self.assertIn("降级", res.output)
        self.assertIn("无审计日志", res.output)
        self.assertIn("w24-executor", res.output)

    def test_herdr_unavailable_degrades(self):
        # AC6：herdr 不可用 → 活动仍输出，blocked 降级，退出码 0
        sess = self._session()
        (sess / "events.log").write_text(
            _event("executor", "reviewer", datetime.now(timezone.utc)) + "\n",
            encoding="utf-8",
        )
        with mock.patch.object(C.subprocess, "run", side_effect=OSError("no herdr")):
            res = self._doctor("--ws", WS)
        self.assertEqual(res.exit_code, 0, res.output)
        self.assertIn("executor  最后活动", res.output)
        self.assertIn("blocked 不可知", res.output)

    def test_herdr_nonzero_returncode_degrades(self):
        # AC6 变体：命令失败（非零退出）也算不可用
        with mock.patch.object(
            C.subprocess, "run"
        ) as fake_run:
            fake_run.return_value = mock.Mock(returncode=1, stdout="", stderr="err")
            res = self._doctor("--ws", WS)
        self.assertEqual(res.exit_code, 0, res.output)
        self.assertIn("blocked 不可知", res.output)

    def test_corrupt_log_lines_via_cli(self):
        # AC7：坏行跳过，其余正常
        sess = self._session()
        (sess / "events.log").write_text(
            "{broken\n"
            + _event("executor", "reviewer", datetime.now(timezone.utc))
            + "\n",
            encoding="utf-8",
        )
        self.set_agents([_agent("w24-executor")])
        res = self._doctor("--ws", WS)
        self.assertEqual(res.exit_code, 0, res.output)
        self.assertIn("跳过 1 条损坏审计记录", res.output)
        self.assertIn("executor  最后活动", res.output)

    def test_ws_option_selects_single_workspace(self):
        # D6 / DoD6：--ws 指定单个 ws，不串其它 ws
        now = datetime.now(timezone.utc)
        s24 = self._session(WS, "w24-20261227152941-548254")
        (s24 / "events.log").write_text(
            _event("executor", "reviewer", now) + "\n", encoding="utf-8"
        )
        s99 = self._session("w99", "w99-20261227152941-548254")
        (s99 / "events.log").write_text(
            json.dumps(
                {
                    "ws": "w99",
                    "from": "libero",
                    "to": "coordinator",
                    "from_index": 1,
                    "to_index": 1,
                    "type": "notify",
                    "msg_id": "2-def",
                    "ts": now.isoformat(),
                    "body": "y",
                }
            )
            + "\n",
            encoding="utf-8",
        )
        self.set_agents([_agent("w99-libero")])
        res = self._doctor("--ws", "w99")
        self.assertEqual(res.exit_code, 0, res.output)
        self.assertIn("coherd doctor (ws=w99)", res.output)
        self.assertIn("libero  最后活动", res.output)
        self.assertNotIn("executor", res.output)

    def test_cross_ws_blocked_not_listed_via_cli(self):
        # revise-1：--ws 过滤下外 ws 的 blocked agent 不泄漏
        self._session()
        self.set_agents(
            [
                _agent("w99-libero", "blocked"),
                _agent("w22-coordinator", "blocked"),
                _agent("w24-executor", "blocked"),
            ]
        )
        res = self._doctor("--ws", WS)
        self.assertEqual(res.exit_code, 0, res.output)
        self.assertIn("w24-executor", res.output)
        self.assertNotIn("w99", res.output)
        self.assertNotIn("w22", res.output)

    def test_non_utf8_bytes_degrade_not_crash(self):
        # revise-2：events.log 非 UTF-8 字节不崩溃，退出码 0，正常事件仍统计
        sess = self._session()
        good = _event("executor", "reviewer", datetime.now(timezone.utc))
        (sess / "events.log").write_bytes(b"\xff\xfe\n" + good.encode("utf-8") + b"\n")
        self.set_agents([_agent("w24-executor")])
        res = self._doctor("--ws", WS)
        self.assertEqual(res.exit_code, 0, res.output)
        self.assertIn("跳过 1 条损坏审计记录", res.output)
        self.assertIn("executor  最后活动", res.output)

    def test_ws_from_env_default(self):
        # DoD6：缺省取 HERDR_WORKSPACE_ID 小写
        self.set_agents([])
        os.environ["HERDR_WORKSPACE_ID"] = "W24"
        res = self._doctor()
        self.assertEqual(res.exit_code, 0, res.output)
        self.assertIn("coherd doctor (ws=w24)", res.output)

    def test_missing_ws_errors_nonzero(self):
        # DoD1：ws 派生不到时清晰报错非零
        self.set_agents([])
        res = self._doctor()
        self.assertNotEqual(res.exit_code, 0)
        self.assertIn("无法派生 ws", res.output)


class DoctorLauncherTest(unittest.TestCase):
    """launcher 路由回归（w24-20261227074555-01）：经 bin/coherd 调用 doctor 不被误当 REPO cd。"""

    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.root = Path(__file__).resolve().parents[1]
        self.bin = self.root / "bin" / "coherd"
        self.config = self.tmp / "config"
        sess = self.config / "sessions" / "w24-20261227152941-548254"
        sess.mkdir(parents=True)
        (sess / "events.log").write_text(
            _event("executor", "reviewer", datetime.now(timezone.utc)) + "\n",
            encoding="utf-8",
        )
        # fake herdr：必须前置 PATH，避免误调宿主真 herdr
        fake_bin = self.tmp / "bin"
        fake_bin.mkdir()
        herdr = fake_bin / "herdr"
        herdr.write_text(
            '#!/usr/bin/env bash\n'
            'printf \'%s\' \'{"result":{"agents":[{"name":"w24-executor","agent_status":"blocked"}]}}\'\n',
            encoding="utf-8",
        )
        herdr.chmod(0o755)
        self.env = {k: v for k, v in os.environ.items() if k not in _ENV_KEYS}
        self.env["COHERD_CONFIG_HOME"] = str(self.config)
        self.env["PATH"] = f"{fake_bin}:{os.environ.get('PATH', '')}"

    def test_doctor_routed_through_launcher(self):
        # DoD1/2：bin/coherd doctor --ws w24 退出码 0 且有 doctor 报告输出
        res = subprocess.run(
            [str(self.bin), "doctor", "--ws", "w24"],
            capture_output=True,
            text=True,
            env=self.env,
            timeout=60,
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("coherd doctor (ws=w24)", res.stdout)
        self.assertIn("w24-executor", res.stdout)
        self.assertIn("executor  最后活动", res.stdout)
        # 未被误当 REPO 路径 cd（cwd 错误会出现在 stderr）
        self.assertNotIn("doctor", res.stderr)


if __name__ == "__main__":
    unittest.main()
