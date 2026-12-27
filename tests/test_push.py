"""coherd.push 单元测试：role/ws/peer 派生、日志 append 格式、并发、送达失败仍记账。

零依赖（stdlib unittest），用临时 log_path 隔离，不触碰真实 ~/.config/coherd/events.log。
"""

import importlib
import json
import os
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from coherd import push as P
from coherd import tracker as T


def _delivered(peer: str, msg: str) -> bool:
    return True


def _tmp_log() -> tuple[Path, object]:
    d = TemporaryDirectory()
    return Path(d.name) / "events.log", d.cleanup


# 宿主 herdr 环境变量：测试不得继承（理由见 setUpModule）
HERMETIC_KEYS = (
    "HERDR_WORKSPACE_ID",
    "COHERD_ROLE",
    "HERDR_AGENT_NAME",
    "HERDR_PANE_ID",
    "HERDR_SOCKET_PATH",
)

_host_env: dict[str, str | None] = {}


def setUpModule():
    """测试密闭性：先摘掉宿主 herdr 环境，再跑任何用例。

    在 herdr pane 内跑测试时 `HERDR_SOCKET_PATH` 是设着的，`push.run` 的 ② peer 名校验
    会经 `known_peers()` 读到**真实** agent 名单（如 w2p-coordinator），于是测试里的合成名
    （w2p-reviewer / w2p-peer*）被当成错拼全名拒发。摘掉 = 测试只依赖自己设置的 env；
    需验 env 行为的用例自行设置（`EnvMixin` 负责逐例恢复）。
    """
    _host_env.update({k: os.environ.get(k) for k in HERMETIC_KEYS})
    for k in HERMETIC_KEYS:
        os.environ.pop(k, None)


def tearDownModule():
    for k, v in _host_env.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


class EnvMixin:
    """保存/恢复涉及的 env 变量。"""

    KEYS = HERMETIC_KEYS

    def setUp(self):
        self._saved = {k: os.environ.get(k) for k in self.KEYS}

    def tearDown(self):
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


class HermeticEnvTest(unittest.TestCase):
    """DoD③: 把「测试不依赖宿主 herdr 环境/真实 agent 名单」钉住——摘掉 setUpModule 隔离就红。"""

    def test_host_herdr_env_not_inherited(self):
        leaked = [k for k in HERMETIC_KEYS if k in os.environ]
        self.assertEqual([], leaked, "测试继承了宿主 herdr 环境: %s（setUpModule 应摘掉）" % leaked)

    def test_synthetic_peer_allowed_with_unreachable_socket(self):
        # 指向不存在的 socket：known_peers() 异常 → None → fail-open 放行合成 peer
        # （钉住密闭性 + 不改产品侧 fail-open 语义）
        prev = os.environ.get("HERDR_SOCKET_PATH")
        self.addCleanup(
            lambda: os.environ.__setitem__("HERDR_SOCKET_PATH", prev)
            if prev is not None
            else os.environ.pop("HERDR_SOCKET_PATH", None)
        )
        os.environ["HERDR_SOCKET_PATH"] = "/nonexistent/coherd-test.sock"
        path, cleanup = _tmp_log()
        self.addCleanup(cleanup)
        r = P.run(
            "w2p-reviewer",
            "hi",
            ws="w2p",
            role="coordinator",
            log_path=path,
            sender=_delivered,
        )
        self.assertTrue(r["accepted"])


class DerivationTest(EnvMixin, unittest.TestCase):
    def test_role_ws_peer_explicit(self):
        path, cleanup = _tmp_log()
        self.addCleanup(cleanup)
        r = P.run(
            "w2p-reviewer",
            "hi",
            ws="w2p",
            role="coordinator",
            log_path=path,
            sender=_delivered,
        )
        self.assertEqual(r["ws"], "w2p")
        self.assertEqual(r["from"], "coordinator")
        self.assertEqual(r["to"], "reviewer")  # peer agent 去 ws- 前缀

    def test_ws_from_env_lower(self):
        path, cleanup = _tmp_log()
        self.addCleanup(cleanup)
        os.environ["HERDR_WORKSPACE_ID"] = "w2P"  # 大写 → 小写短号
        os.environ.pop("COHERD_ROLE", None)
        os.environ["HERDR_AGENT_NAME"] = "w2p-executor"
        r = P.run(
            "w2p-reviewer", "m", ws=None, role=None, log_path=path, sender=_delivered
        )
        self.assertEqual(r["ws"], "w2p")
        self.assertEqual(r["from"], "executor")  # 自身 agent 名派生

    def test_role_from_copherd_role_env(self):
        path, cleanup = _tmp_log()
        self.addCleanup(cleanup)
        os.environ.pop("HERDR_AGENT_NAME", None)
        os.environ["COHERD_ROLE"] = "libero"
        r = P.run(
            "w2a-coordinator",
            "m",
            ws="w2a",
            role=None,
            log_path=path,
            sender=_delivered,
        )
        self.assertEqual(r["from"], "libero")
        self.assertEqual(r["to"], "coordinator")

    def test_missing_ws_raises(self):
        path, cleanup = _tmp_log()
        self.addCleanup(cleanup)
        for k in self.KEYS:
            os.environ.pop(k, None)
        with self.assertRaises(ValueError):
            P.run("w2p-reviewer", "m", ws=None, role="executor", log_path=path)

    def test_missing_role_raises(self):
        path, cleanup = _tmp_log()
        self.addCleanup(cleanup)
        os.environ["HERDR_WORKSPACE_ID"] = "w2p"
        os.environ.pop("COHERD_ROLE", None)
        os.environ.pop("HERDR_AGENT_NAME", None)
        # 末级 fallback 也无 socket env → 自派生无果 → raise（不撞真实 socket）
        os.environ.pop("HERDR_PANE_ID", None)
        os.environ.pop("HERDR_SOCKET_PATH", None)
        with self.assertRaises(ValueError):
            P.run("w2p-reviewer", "m", ws="w2p", role=None, log_path=path)

    def test_self_role_fn_stub_derives_role(self):
        """注入 self_role_fn（同 sender 模式）代替 agent.list fallback，零 env。"""
        path, cleanup = _tmp_log()
        self.addCleanup(cleanup)
        for k in self.KEYS:
            os.environ.pop(k, None)
        r = P.run(
            "w2t-reviewer",
            "m",
            ws="w2t",
            role=None,
            log_path=path,
            sender=_delivered,
            self_role_fn=lambda: "w2t-executor",
        )
        self.assertEqual(r["ws"], "w2t")
        self.assertEqual(r["from"], "executor")  # fallback 返回 name → derive_role
        self.assertEqual(r["to"], "reviewer")

    def test_agent_list_fallback_hits(self):
        """零 env 时 agent.list 按 pane_id 命中自身 name → 派生成功（不碰真实 socket）。"""
        path, cleanup = _tmp_log()
        self.addCleanup(cleanup)
        for k in self.KEYS:
            os.environ.pop(k, None)
        os.environ["HERDR_PANE_ID"] = "w2T:p9"
        os.environ["HERDR_SOCKET_PATH"] = "/tmp/fake.sock"
        with mock.patch.object(
            P,
            "agent_list",
            return_value=[
                {"name": "w2t-executor", "pane_id": "w2T:p9", "workspace_id": "w2t"},
                {"name": "w2t-reviewer", "pane_id": "w2T:p1", "workspace_id": "w2t"},
            ],
        ):
            r = P.run(
                "w2t-reviewer",
                "m",
                ws="w2t",
                role=None,
                log_path=path,
                sender=_delivered,
            )
        self.assertEqual(r["from"], "executor")


class AppendFormatTest(unittest.TestCase):
    def test_event_line_fields(self):
        ev = P.make_event(
            "w2p",
            "coordinator",
            "reviewer",
            "m1",
            ts="2026-08-27T00:00:00Z",
            body="原始正文",
        )
        line = P.event_line(ev)
        self.assertEqual(json.loads(line), ev)
        # 字段序追加 body 于末尾：ws,from,to,from_index,to_index,type,msg_id,ts,body
        self.assertEqual(
            list(ev.keys()),
            ["ws", "from", "to", "from_index", "to_index", "type", "msg_id", "ts", "body"],
        )
        # body = 未经标记前缀的原始正文
        self.assertEqual(ev["body"], "原始正文")
        # 缺省期待回执
        self.assertEqual(ev["type"], "feedback")

    def test_append_writes_single_json_line(self):
        path, cleanup = _tmp_log()
        self.addCleanup(cleanup)
        P.append_event(path, '{"op":"send"}')
        P.append_event(path, '{"op":"send","n":2}')
        lines = [l for l in path.read_text(encoding="utf-8").splitlines() if l]
        self.assertEqual(len(lines), 2)
        self.assertEqual(json.loads(lines[0])["op"], "send")
        self.assertEqual(json.loads(lines[1])["n"], 2)


class DeliveryTest(unittest.TestCase):
    def test_delivery_failure_still_logs(self):
        path, cleanup = _tmp_log()
        self.addCleanup(cleanup)
        r = P.run(
            "w2p-reviewer",
            "m",
            ws="w2p",
            role="executor",
            log_path=path,
            sender=lambda p, m: False,
        )
        self.assertFalse(r["accepted"])
        lines = [l for l in path.read_text(encoding="utf-8").splitlines() if l]
        self.assertEqual(len(lines), 1)  # 送达失败日志行不丢
        self.assertEqual(json.loads(lines[0])["type"], "feedback")

    def test_delivery_success_passes_peer_msg(self):
        path, cleanup = _tmp_log()
        self.addCleanup(cleanup)
        seen = {}

        def sender(peer, msg):
            seen["peer"], seen["msg"] = peer, msg
            return True

        r = P.run(
            "w2p-reviewer",
            "ok",
            ws="w2p",
            role="coordinator",
            log_path=path,
            sender=sender,
        )
        self.assertTrue(r["accepted"])
        self.assertEqual(seen["peer"], "w2p-reviewer")
        self.assertEqual(seen["msg"], "[coordinator|feedback]: ok")
        self.assertEqual(r["log_path"], str(path))


class PeerValidationTest(EnvMixin, unittest.TestCase):
    """peer 名校验：只抓"错拼全名"，不抓"非 agent 名"。

    校验范围与命名空间同构——集群 agent 全名恒为 `${ws}-${role}`；裸名（`user` /
    `@用户` / `chace-user` / `pi`）只可能是 standalone agent 或交付收件人，无法从
    agent list 判定，一律放行（CONTRACT 要求 coordinator 以 notify 交付给用户）。
    铁律 fail-open：拿不到名单（None 或空）一律放行。
    """

    def _run(self, peer: str, peer_list_fn=None):
        path, cleanup = _tmp_log()
        self.addCleanup(cleanup)
        r = P.run(
            peer,
            "m",
            ws="w2p",
            role="executor",
            log_path=path,
            sender=_delivered,
            peer_list_fn=peer_list_fn,
        )
        return r, path

    def test_misspelled_full_name_rejected_without_log(self):
        path, cleanup = _tmp_log()
        self.addCleanup(cleanup)
        with self.assertRaises(ValueError) as ctx:
            P.run(
                "w2p-reviewerr",
                "m",
                ws="w2p",
                role="executor",
                log_path=path,
                sender=_delivered,
                peer_list_fn=lambda: ["w2p-reviewer"],
            )
        msg = str(ctx.exception)
        self.assertIn("w2p-reviewerr", msg)
        self.assertIn("herdr agent list", msg)
        self.assertIn("仅 `w2p-` 前缀", msg)  # 拒绝文案说明校验范围
        self.assertFalse(path.exists())  # 拒发不写日志

    def test_known_peer_passes(self):
        r, path = self._run("w2p-reviewer", peer_list_fn=lambda: ["w2p-reviewer", "x"])
        self.assertTrue(r["accepted"])
        self.assertEqual(len(path.read_text(encoding="utf-8").splitlines()), 1)

    def test_bare_name_user_passes_with_nonempty_list(self):
        """交付收件人 `user` 不在 list，但无 ws 前缀 → 放行（否则交付路径被打断）。"""
        r, _ = self._run("user", peer_list_fn=lambda: ["w2p-reviewer"])
        self.assertTrue(r["accepted"])

    def test_bare_at_alias_passes(self):
        r, _ = self._run("@用户", peer_list_fn=lambda: ["w2p-reviewer"])
        self.assertTrue(r["accepted"])

    def test_bare_alias_and_standalone_pass(self):
        for peer in ("chace-user", "pi"):
            r, _ = self._run(peer, peer_list_fn=lambda: ["w2p-reviewer"])
            self.assertTrue(r["accepted"], peer)

    def test_empty_list_fails_open(self):
        r, _ = self._run("w2p-reviewer", peer_list_fn=list)
        self.assertTrue(r["accepted"])

    def test_none_list_fails_open(self):
        r, _ = self._run("w2p-reviewer", peer_list_fn=lambda: None)
        self.assertTrue(r["accepted"])

    def test_no_socket_env_fails_open_via_default(self):
        for k in self.KEYS:
            os.environ.pop(k, None)
        r, _ = self._run("w2p-reviewer")  # 默认 known_peers：无 HERDR_SOCKET_PATH → None
        self.assertTrue(r["accepted"])

    def test_default_impl_empty_agent_list_fails_open(self):
        os.environ["HERDR_SOCKET_PATH"] = "/tmp/fake.sock"
        with mock.patch.object(P, "agent_list", return_value=[]):
            r, _ = self._run("w2p-reviewer")
        self.assertTrue(r["accepted"])

    def test_default_impl_rejects_misspelled_full_name(self):
        os.environ["HERDR_SOCKET_PATH"] = "/tmp/fake.sock"
        with (
            mock.patch.object(P, "agent_list", return_value=[{"name": "w2p-reviewer"}]),
            self.assertRaises(ValueError),
        ):
            self._run("w2p-reviewerr")


class ConcurrencyTest(unittest.TestCase):
    def test_concurrent_appends_no_overwrite_no_corruption(self):
        path, cleanup = _tmp_log()
        self.addCleanup(cleanup)
        n = 60
        errs = []

        def worker(i):
            try:
                P.run(
                    f"w2p-peer{i % 3}",
                    "m",
                    ws="w2p",
                    role="executor",
                    log_path=path,
                    sender=_delivered,
                )
            except Exception as e:  # noqa: BLE001
                errs.append(e)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errs, [])
        lines = [l for l in path.read_text(encoding="utf-8").splitlines() if l]
        self.assertEqual(len(lines), n)  # 无丢失无覆盖
        ids = set()
        for l in lines:
            ev = json.loads(l)
            self.assertEqual(ev["type"], "feedback")
            self.assertTrue(ev["msg_id"])
            ids.add(ev["msg_id"])
        self.assertEqual(len(ids), n)  # msg_id 全唯一


class LogPathTest(unittest.TestCase):
    """无 log_path 的日志路径决策：有 session 目录 → per-session；冷启动无 → 全局兜底。
    仿 test_tracker：COHERD_CONFIG_HOME 指临时目录 + reload(T)/reload(P) 隔离，
    使 push.DEFAULT_LOG 与 tracker.SESSIONS_DIR 均指向临时根，不触真实 ~/.config。"""

    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        os.environ["COHERD_CONFIG_HOME"] = self._tmp.name
        importlib.reload(T)
        importlib.reload(P)
        self.addCleanup(self._restore_env)

    def _restore_env(self):
        os.environ.pop("COHERD_CONFIG_HOME", None)
        importlib.reload(T)
        importlib.reload(P)

    def _log_lines(self, path: Path) -> list[dict]:
        return [
            json.loads(l)
            for l in path.read_text(encoding="utf-8").splitlines()
            if l
        ]

    def test_no_log_path_writes_session_events_log(self):
        """有 session 目录（任意内容，无需 task.md 的纯讨论/评审 session 亦可）→ 写 session/events.log。"""
        session = T.session_dir_for("w9p", create=True)
        r = P.run(
            "w9p-reviewer", "原始正文", ws="w9p", role="executor", sender=_delivered
        )
        self.assertEqual(r["log_path"], str(session / "events.log"))
        ev = self._log_lines(session / "events.log")
        self.assertEqual(len(ev), 1)
        self.assertEqual(ev[0]["body"], "原始正文")  # 未带标记前缀
        self.assertNotIn("executor|feedback", ev[0]["body"])
        self.assertFalse(P.DEFAULT_LOG.exists())  # 有 session 目录时不写全局

    def test_no_log_path_cold_start_falls_back_global(self):
        """冷启动无 session 目录 → 回退全局 DEFAULT_LOG，且不自建空 session 目录。"""
        before = set(T.SESSIONS_DIR.glob("w9q-*/")) if T.SESSIONS_DIR.is_dir() else set()
        r = P.run("w9q-reviewer", "hi", ws="w9q", role="executor", sender=_delivered)
        self.assertEqual(r["log_path"], str(P.DEFAULT_LOG))
        ev = self._log_lines(P.DEFAULT_LOG)
        self.assertEqual(len(ev), 1)
        self.assertEqual(ev[0]["body"], "hi")
        # 防目录爆炸：未自建空 session 目录
        after = set(T.SESSIONS_DIR.glob("w9q-*/")) if T.SESSIONS_DIR.is_dir() else set()
        self.assertEqual(before, after)



class PrefixGuardTest(EnvMixin, unittest.TestCase):
    """契约防线：正文自造前缀必须被拒，agent 只写 body。

    CLI 注入 `[<role>|<type>]: ` 是私有实现，agent 手写导致重复
    （如 `[x|feedback]: [x|feedback]: ...`）。检测 `[role]` / `[role|type]`
    开头的正文一律拒绝，交还调用方不再注入。
    """

    def _run(self, body: str) -> list[str]:
        path, cleanup = _tmp_log()
        self.addCleanup(cleanup)
        errs = []
        try:
            P.run(
                "w2p-reviewer",
                body,
                ws="w2p",
                role="coordinator",
                log_path=path,
                sender=_delivered,
            )
        except ValueError as e:
            errs.append(str(e))
        return errs


    def test_rejects_hash_prefix(self):
        # AC8: 拒绝带 # 的前缀
        errs = self._run("[executor#2|notify]: 正文")
        self.assertEqual(len(errs), 1)
        self.assertIn("勿手写", errs[0])

    def test_rejects_coordinator_role_prefix(self):
        errs = self._run("[coordinator]: 分派 x")
        self.assertEqual(len(errs), 1)
        self.assertIn("勿手写", errs[0])

    def test_rejects_role_type_prefix(self):
        errs = self._run("[coordinator|feedback]: 交审 x")
        self.assertEqual(len(errs), 1)

    def test_rejects_leading_whitespace_prefix(self):
        errs = self._run("   [reviewer|notify]: hi")
        self.assertEqual(len(errs), 1)

    def test_allows_plain_body(self):
        path, cleanup = _tmp_log()
        self.addCleanup(cleanup)
        r = P.run(
            "w2p-reviewer",
            "交审 x\n- DoD 自检: pass",
            ws="w2p",
            role="executor",
            log_path=path,
            sender=_delivered,
        )
        self.assertTrue(r["accepted"])


class SimplePeerDefaultTest(EnvMixin, unittest.TestCase):
    """simple 模式默认对端：省略 peer 时按自身 role 反推唯一对端（led↔dev）。

    三角色模式对端多义（coordinator 对 exec/reviewer/libero），不得猜——必须报错。
    """

    def _run(self, role: str, peer_agent: str | None):
        path, cleanup = _tmp_log()
        self.addCleanup(cleanup)
        r = P.run(
            peer_agent,
            "m",
            ws="w2p",
            role=role,
            log_path=path,
            sender=_delivered,
            peer_list_fn=lambda: None,  # fail-open：不碰真实 herdr agent list
        )
        return r, path

    def test_led_defaults_to_dev(self):
        r, path = self._run("led", None)
        self.assertEqual(r["peer_agent"], "w2p-dev")
        self.assertEqual(r["to"], "dev")
        self.assertEqual(len(path.read_text(encoding="utf-8").splitlines()), 1)

    def test_dev_defaults_to_led(self):
        r, _ = self._run("dev", None)
        self.assertEqual(r["peer_agent"], "w2p-led")
        self.assertEqual(r["to"], "led")

    def test_empty_peer_also_defaults(self):
        r, _ = self._run("led", "")
        self.assertEqual(r["peer_agent"], "w2p-dev")

    def test_explicit_peer_wins_over_default(self):
        r, _ = self._run("led", "w2p-reviewer")
        self.assertEqual(r["to"], "reviewer")

    def test_three_role_without_peer_raises(self):
        for role in ("coordinator", "executor", "reviewer", "libero"):
            with self.assertRaises(ValueError) as ctx:
                self._run(role, None)
            self.assertIn("缺 peer", str(ctx.exception))

    def test_three_role_error_writes_no_log(self):
        path, cleanup = _tmp_log()
        self.addCleanup(cleanup)
        with self.assertRaises(ValueError):
            P.run(
                None,
                "m",
                ws="w2p",
                role="coordinator",
                log_path=path,
                sender=_delivered,
                peer_list_fn=lambda: None,
            )
        self.assertFalse(path.exists())


class WatcherRoleTest(EnvMixin, unittest.TestCase):
    """orchestrator 为合法协作角色、watcher 为兼容别名（AC4/AC15）：标记注入 + 角色派生 + 省略 peer 报错不猜对端。"""

    def _sent(self, role: str, peer_agent: str | None, msg_type: str):
        sent: list[tuple[str, str]] = []
        path, cleanup = _tmp_log()
        self.addCleanup(cleanup)
        r = P.run(
            peer_agent,
            "m",
            ws="w9",
            role=role,
            log_path=path,
            sender=lambda p, m: sent.append((p, m)) or True,
            peer_list_fn=lambda: None,
            msg_type=msg_type,
        )
        return r, sent

    def test_watcher_notify_marker_injected(self):
        r, sent = self._sent("w9-watcher", "w9-coordinator", "notify")
        self.assertEqual([("w9-coordinator", "[watcher|notify]: m")], sent)
        self.assertEqual(r["from"], "watcher")

    def test_watcher_feedback_marker_injected(self):
        r, sent = self._sent("w9-watcher", "w9-coordinator", "feedback")
        self.assertEqual([("w9-coordinator", "[watcher|feedback]: m")], sent)
        self.assertEqual(r["from"], "watcher")

    def test_watcher_role_derived_from_agent_name(self):
        self.assertEqual(P.derive_role("w9-watcher", "w9"), "watcher")

    def test_orchestrator_marker_and_role(self):
        r, sent = self._sent("w9-orchestrator", "w9-coordinator", "feedback")
        self.assertEqual([("w9-coordinator", "[orchestrator|feedback]: m")], sent)
        self.assertEqual(r["from"], "orchestrator")
        r2, sent2 = self._sent("w9-orchestrator-2", "w9-coordinator", "notify")
        self.assertEqual([("w9-coordinator", "[orchestrator#2|notify]: m")], sent2)
        self.assertEqual(r2["from"], "orchestrator")

    def test_orchestrator_role_derived_from_agent_name(self):
        self.assertEqual(P.derive_role("w9-orchestrator", "w9"), "orchestrator")
        self.assertEqual(P.derive_role("w9-orchestrator-2", "w9"), "orchestrator")

    def test_watcher_without_peer_raises_no_guess(self):
        path, cleanup = _tmp_log()
        self.addCleanup(cleanup)
        with self.assertRaises(ValueError) as ctx:
            P.run(
                None,
                "m",
                ws="w9",
                role="watcher",
                log_path=path,
                sender=_delivered,
                peer_list_fn=lambda: None,
            )
        self.assertIn("缺 peer", str(ctx.exception))
        self.assertFalse(path.exists())


class MultiInstanceTest(EnvMixin, unittest.TestCase):
    def test_ac7_multi_instance_full_delivery(self):
        path, cleanup = _tmp_log()
        self.addCleanup(cleanup)
        seen = {}
        def sender(peer, msg):
            seen["peer"], seen["msg"] = peer, msg
            return True
        os.environ["HERDR_AGENT_NAME"] = "w2p-executor-2"
        os.environ.pop("COHERD_ROLE", None)
        r = P.run(
            "w2p-reviewer",
            "ok",
            ws="w2p",
            role=None,
            log_path=path,
            sender=sender,
            msg_type="notify"
        )
        self.assertTrue(r["accepted"])
        self.assertEqual(seen["msg"], "[executor#2|notify]: ok")
        self.assertEqual(r["from"], "executor")
        self.assertEqual(r["to"], "reviewer")
        ev = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(ev["from_index"], 2)
        self.assertEqual(ev["to_index"], 1)

    def test_ac8_sharp_prefix_rejected(self):
        path, cleanup = _tmp_log()
        self.addCleanup(cleanup)
        with self.assertRaises(ValueError) as ctx:
            P.run(
                "w2p-reviewer",
                "[executor#2|notify]: hi",
                ws="w2p",
                role="executor",
                log_path=path,
                sender=_delivered,
            )
        self.assertIn("勿手写", str(ctx.exception))
        self.assertFalse(path.exists())

    def test_ac11_explicit_role_normalized(self):
        path, cleanup = _tmp_log()
        self.addCleanup(cleanup)
        seen = {}
        def sender(peer, msg):
            seen["peer"], seen["msg"] = peer, msg
            return True
        r = P.run(
            "w2p-reviewer",
            "ok",
            ws="w2p",
            role="executor-2",
            log_path=path,
            sender=sender,
        )
        self.assertEqual(seen["msg"], "[executor#2|feedback]: ok")
        self.assertEqual(r["from"], "executor")
        ev = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(ev["from_index"], 2)

    def test_ac12_run_returns_display(self):
        path, cleanup = _tmp_log()
        self.addCleanup(cleanup)
        os.environ["HERDR_AGENT_NAME"] = "w2p-executor-2"
        os.environ.pop("COHERD_ROLE", None)
        r = P.run(
            "w2p-reviewer",
            "msg",
            ws="w2p",
            role=None,
            log_path=path,
            sender=_delivered,
        )
        self.assertEqual(r["from_display"], "executor#2")
        self.assertEqual(r["to_display"], "reviewer")

    def test_ac13_old_event_line_can_be_parsed(self):
        # 旧行（无 from_index / to_index）真写进 log 再读回：写读闭环，不是字符串解析
        path, cleanup = _tmp_log()
        self.addCleanup(cleanup)
        old_line = '{"ws": "w2p", "from": "executor", "to": "reviewer", "type": "feedback", "msg_id": "1", "ts": "2026-11-20T00:00:00Z", "body": "hi"}'
        P.append_event(path, old_line)
        lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln]
        self.assertEqual(len(lines), 1)
        ev = json.loads(lines[0])
        # 既有 7 字段原样读出
        self.assertEqual(
            sorted(ev),
            ["body", "from", "msg_id", "to", "ts", "type", "ws"],
        )
        self.assertEqual(ev["from"], "executor")
        self.assertEqual(ev["ts"], "2026-11-20T00:00:00Z")
        # 新字段缺失：.get 得缺省，不抛 KeyError
        self.assertIsNone(ev.get("from_index"))
        self.assertIsNone(ev.get("to_index"))

if __name__ == "__main__":
    unittest.main()
