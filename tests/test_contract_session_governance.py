"""守护: 会话治理（§9 ②b / `coherd compact`）。

一条约束一个断言，锚点用短语不复制整句（合法规格微调不应转红，删条款必须转红）：

    PYTHONPATH=src .venv/bin/python3 -m unittest tests.test_contract_session_governance -q
"""

import unittest
from pathlib import Path
from unittest import mock

from coherd import compact as C

REPO = Path(__file__).resolve().parent.parent
ROLES = REPO / "roles"


def _read_rel(*parts: str) -> str:
    return REPO.joinpath(*parts).read_text(encoding="utf-8")


class ContractClauseTest(unittest.TestCase):
    """CONTRACT.md：会话治理条款存在且挂在 §9 输入端控制下。"""

    def test_governance_clause_present(self):
        self.assertIn("会话治理交接点", _read_rel("roles", "CONTRACT.md"))

    def test_l2_trigger_and_handover_ownership(self):
        doc = _read_rel("roles", "CONTRACT.md")
        self.assertIn("自动触发者 = orchestrator", doc)
        self.assertIn("coordinator 不再承担 peer L2 治理", doc)

    def test_no_completion_notice_on_compaction(self):
        doc = _read_rel("roles", "CONTRACT.md")
        self.assertIn("压缩不是交付动作", doc)

    def test_event_driven_blind_spot_documented(self):
        doc = _read_rel("roles", "CONTRACT.md")
        self.assertIn("不会触发", doc)

    def test_one_time_ops_whitelist_includes_compact(self):
        """§12 白名单必须显式含 coherd compact，否则与 §2 通道垄断冲突。"""
        self.assertIn("coherd compact", _read_rel("roles", "CONTRACT.md"))

    def test_reload_msg_drops_standby_requirement(self):
        """会话治理重载与启动握手分离：RELOAD_MSG 不再要求上报 standby。"""
        self.assertNotIn("standby", C.RELOAD_MSG)

    def test_l2_idle_criterion_scoped_to_current_session(self):
        """issue #40: 空闲判据范围 = 对端所在 workspace 最新会话目录（非全表）。"""
        doc = _read_rel("roles", "CONTRACT.md")
        self.assertIn("对端所在 workspace", doc)
        self.assertIn("最新会话目录", doc)
        self.assertNotIn("全表", doc)


class CoordinatorDetailTest(unittest.TestCase):
    """coordinator.md：执行细节在，且通道唯一（不放开 herdr 直调）。"""

    def test_governance_section_present(self):
        self.assertIn("会话治理", _read_rel("roles", "coordinator.md"))

    def test_uses_coherd_compact(self):
        self.assertIn("coherd compact", _read_rel("roles", "coordinator.md"))

    def test_peer_governance_handed_over(self):
        doc = _read_rel("roles", "coordinator.md")
        self.assertIn("peer 上下文治理已移交 orchestrator", doc)
        self.assertIn("不主动调用", doc)

    def test_forbids_direct_herdr_prompt(self):
        doc = _read_rel("roles", "coordinator.md")
        self.assertIn("不得", doc)
        self.assertIn("herdr agent prompt", doc)


class TokenControlDocTest(unittest.TestCase):
    """docs/token-control.md：写清「为什么必须两条消息」，防后人又合并成一条。"""

    def test_documents_two_message_rationale(self):
        doc = _read_rel("docs", "token-control.md")
        self.assertIn("聚焦摘要", doc)
        self.assertIn("coherd compact", doc)


class CompactRunTest(unittest.TestCase):
    """coherd.compact.run：两条独立投递，顺序不可换。"""

    def test_two_calls_compact_before_reload(self):
        calls = []

        def fake_sender(peer, msg):
            calls.append((peer, msg))
            return True

        r = C.run("w2p-executor", sender=fake_sender)
        self.assertEqual(len(calls), 2)
        self.assertTrue(calls[0][1].startswith("/compact"))
        self.assertIn("重新加载 coherd 契约", calls[1][1])
        self.assertEqual(r["peer_agent"], "w2p-executor")
        self.assertTrue(r["ok"])

    def test_custom_focus_replaces_default_hint(self):
        calls = []
        C.run(
            "w2p-executor",
            focus="只保留在途任务",
            sender=lambda p, m: calls.append(m) or True,
        )
        self.assertEqual(calls[0], "/compact 只保留在途任务")

    def test_reload_msg_renders_peer_role_without_placeholder(self):
        calls = []
        C.run("w2p-executor", sender=lambda p, m: calls.append(m) or True)
        self.assertIn("executor.md", calls[1])
        self.assertNotIn("<role>", calls[1])

    def test_reload_skipped_when_compact_rejected(self):
        """第一次投递被拒（对端不在 herdr 中）→ 不空发第二条，且 ok=False。"""
        calls = []
        r = C.run(
            "w2p-executor",
            sender=lambda p, m: calls.append(m) or False,
        )
        self.assertEqual(len(calls), 1)
        self.assertFalse(r["ok"])
        self.assertFalse(r["accepted_reload"])

    def test_no_sleep_when_settle_zero(self):
        with mock.patch.object(C.time, "sleep") as slept:
            C.run("w2p-executor", sender=lambda p, m: True)
        slept.assert_not_called()


if __name__ == "__main__":
    unittest.main()
