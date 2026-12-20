"""守护: 自动上下文治理（L1 进程内自治理为主 + L2 外部兜底，issue #34）。

对应 spec `wey-20261219153311-01` AC1-AC13。一条约束一个断言，锚点用短语不复制整句
（合法微调措辞不应转红，删条款/改语义必须转红）。只查文档措辞与实现关键分支：

    PYTHONPATH=src .venv/bin/python3 -m unittest discover -s tests -q
"""

import unittest
from pathlib import Path

from coherd import compact as C

REPO = Path(__file__).resolve().parent.parent
ROLES = REPO / "roles"
DOCS = REPO / "docs"
EXT = REPO / "extensions" / "coherd-governance.ts"

# 默认阈值数字只在 docs/governance.md 定义；CONTRACT 正文不得出现这些硬编码值
HARDCODED_NUMBERS = ("60%", "55%", "40%", "75%", "35000", "128000")


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _contract() -> str:
    return _read(ROLES / "CONTRACT.md")


class ContractLayeringTest(unittest.TestCase):
    """FR1/FR9 / AC1-AC4: 公共契约 §9 ②b 分层（L1 主 / L2 兜底 / L3 熔断）与关键约束。"""

    def setUp(self):
        self.doc = _contract()

    def test_l1_self_governance_is_main_path(self):
        self.assertIn("L1 进程内自治理为主", self.doc)

    def test_safe_boundary_gate_in_contract(self):
        self.assertIn("安全边界", self.doc)

    def test_stuck_does_not_compact(self):
        self.assertIn("卡住", self.doc)
        self.assertIn("不压", self.doc)

    def test_back_to_back_uses_new_reading_only(self):
        self.assertIn("新读数", self.doc)

    def test_reading_lag_not_used_as_verification(self):
        self.assertIn("读数滞后", self.doc)

    def test_contract_points_to_governance_doc(self):
        self.assertIn("docs/governance.md", self.doc)

    def test_blind_spot_sentence_is_scoped_to_l2(self):
        # 「不会触发」保留，但限定为 L2 盲区（由 L1 覆盖）
        self.assertIn("不会触发", self.doc)
        self.assertIn("该盲区由 L1", self.doc)

    def test_external_fallback_enforced_by_command_layer(self):
        self.assertIn("命令层强制", self.doc)

    def test_force_is_user_explicit_trigger(self):
        self.assertIn("--force", self.doc)
        self.assertIn("用户显式", self.doc)

    def test_watcher_does_not_govern(self):
        self.assertIn("watcher 不执行治理", self.doc)

    def test_no_hardcoded_default_thresholds_in_contract(self):
        for num in HARDCODED_NUMBERS:
            self.assertNotIn(num, self.doc, "CONTRACT 正文硬编码了定义处数值: %s" % num)

    def test_l3_breaker_notifies_user_only(self):
        self.assertIn("熔断", self.doc)
        self.assertIn("不广播 peer", self.doc)


class WatcherGovernanceTest(unittest.TestCase):
    """FR9: watcher 不执行治理，但声明不豁免其进程内自动治理机制。"""

    def test_watcher_role_initiates_no_governance(self):
        doc = _read(ROLES / "watcher.md")
        self.assertIn("watcher 角色本身不发起任何治理动作", doc)

    def test_watcher_not_exempt_from_in_process_mechanism(self):
        self.assertIn("不豁免其进程内自动治理机制", _read(ROLES / "watcher.md"))

    def test_watcher_points_to_governance_doc(self):
        self.assertIn("docs/governance.md", _read(ROLES / "watcher.md"))


class CoordinatorFallbackTest(unittest.TestCase):
    """FR9 / AC9: coordinator 对 peer 的外部压缩降为兜底，--force 仅用户显式触发。"""

    def setUp(self):
        self.doc = _read(ROLES / "coordinator.md")

    def test_compact_is_fallback_not_primary(self):
        self.assertIn("L2 外兜底", self.doc)

    def test_self_governance_covers_coordinator(self):
        self.assertIn("覆盖协调者自身", self.doc)

    def test_force_only_user_explicit(self):
        self.assertIn("`--force` 仅用户显式触发", self.doc)

    def test_no_status_polling_for_idle(self):
        self.assertIn("不得用状态读数轮询等空闲", self.doc)

    def test_tracker_done_coupling_documented(self):
        self.assertIn("--set done", self.doc)

    def test_coordinator_points_to_governance_doc(self):
        self.assertIn("docs/governance.md", self.doc)


class GovernanceDocAuthorityTest(unittest.TestCase):
    """FR3-FR8 / AC10-AC11: 参考文档为唯一定义处，含默认参数/配置/启停/退化/双重重载/无 UI 通道。"""

    def setUp(self):
        self.doc = _read(DOCS / "governance.md")

    def test_doc_declares_single_authority(self):
        self.assertIn("单一权威定义处", self.doc)

    def test_spec_numbers_marked_initial_suggestion(self):
        self.assertIn("初始建议起点", self.doc)

    def test_default_params_defined(self):
        for key in ("softPercent", "autoPercent", "minTokens", "backstopPercent", "hysteresisMargin"):
            self.assertIn(key, self.doc)

    def test_window_tiers_documented(self):
        self.assertIn("小窗口更早", self.doc)
        self.assertIn("autoPercentSmallWindow", self.doc)

    def test_stuck_criterion_defined(self):
        self.assertIn("卡住判据", self.doc)
        self.assertIn("toolResults", self.doc)

    def test_back_to_back_new_reading_only(self):
        self.assertIn("只用新读数", self.doc)
        self.assertIn("不得计数", self.doc)

    def test_breaker_and_cap_documented(self):
        self.assertIn("熔断", self.doc)
        self.assertIn("maxPerSession", self.doc)

    def test_focus_template_and_reload_in_doc(self):
        self.assertIn("角色焦点指令", self.doc)
        self.assertIn("会话治理重载（不是任务分派）", self.doc)

    def test_config_path_and_keys_documented(self):
        self.assertIn("governance.json", self.doc)

    def test_enable_disable_tuning_documented(self):
        self.assertIn("停用", self.doc)
        self.assertIn("调参", self.doc)

    def test_audit_and_no_ui_channel_documented(self):
        self.assertIn("audit.jsonl", self.doc)
        self.assertIn("无 UI 可见通道", self.doc)

    def test_state_writes_do_not_block(self):
        self.assertIn("写入失败不阻塞", self.doc)

    def test_idle_criterion_in_doc(self):
        self.assertIn("无 `pending` / `active`", self.doc)

    def test_double_reload_redundancy_documented(self):
        self.assertIn("双重重载", self.doc)
        self.assertIn("不做跨进程去重", self.doc)

    def test_degraded_path_documented(self):
        self.assertIn("退化", self.doc)
        self.assertIn("L0", self.doc)

    def test_install_and_uninstall_documented(self):
        self.assertIn("PI_CODING_AGENT_DIR", self.doc)
        self.assertIn("卸载", self.doc)

    def test_tracker_done_coupling_note(self):
        self.assertIn("--set done", self.doc)


class CompactReloadTest(unittest.TestCase):
    """AC7/AC9: RELOAD_MSG 不再要求 standby。"""

    def test_reload_msg_no_standby(self):
        self.assertNotIn("standby", C.RELOAD_MSG)

    def test_reload_msg_not_dispatch(self):
        self.assertIn("不是任务分派", C.RELOAD_MSG)


class ExtensionWiringGuardTest(unittest.TestCase):
    """FR10 / AC12: 扩展关键分支与安装/检查入口存在（删除关键分支/入口 → 转红）。"""

    def setUp(self):
        self.doc = _read(EXT)

    def test_extension_file_exists(self):
        self.assertTrue(EXT.is_file())

    def test_activation_guard_branch(self):
        self.assertIn("resolveActivation", self.doc)
        self.assertIn("不激活", self.doc)

    def test_safe_boundary_gate_in_wiring(self):
        self.assertIn("isSafeBoundary", self.doc)

    def test_compaction_uses_focus_template(self):
        self.assertIn("FOCUS_TEMPLATE", self.doc)
        self.assertIn("ctx.compact({", self.doc)

    def test_reload_triggered_actively_with_send_user_message(self):
        self.assertIn("pi.sendUserMessage(renderReloadText(role)", self.doc)

    def test_overflow_retry_uses_follow_up(self):
        self.assertIn('deliverAs: "followUp"', self.doc)
        self.assertIn("willRetry", self.doc)

    def test_new_reading_back_to_back_branch(self):
        self.assertIn("onNewReading", self.doc)
        self.assertIn("breakerOpen", self.doc)

    def test_stuck_branch(self):
        self.assertIn("recordTurnProgress", self.doc)

    def test_stuck_gate_blocks_compaction_in_evaluate(self):
        # 卡住不压：evaluate 内有 stuck 门（删门 → 转红）
        self.assertIn("stuckCount >= config.stuckTurns) return", self.doc)

    def test_turn_end_returns_when_stuck(self):
        self.assertIn("if (p.stuck) return;", self.doc)

    def test_agent_settled_skips_when_stuck(self):
        self.assertIn("// 卡住不压\n", self.doc)
        self.assertIn("if (state.stuckCount >= config.stuckTurns) return;", self.doc)

    def test_failed_event_recorded_and_notified(self):
        self.assertIn("session_compact_failed", self.doc)
        self.assertIn("notifyUser", self.doc)

    def test_no_runtime_third_party_import(self):
        lines = [ln for ln in self.doc.splitlines() if ln.startswith("import ")]
        self.assertTrue(all("import type" in ln or "node:" in ln for ln in lines), lines)


class InstallAndCheckEntryTest(unittest.TestCase):
    """FR10 / AC11 / AC12: 安装脚本装扩展（遵循 PI_CODING_AGENT_DIR）、单行检查入口存在。"""

    def test_install_sh_installs_extension(self):
        doc = _read(REPO / "install.sh")
        self.assertIn("coherd-governance.ts", doc)

    def test_install_sh_respects_pi_coding_agent_dir(self):
        self.assertIn("PI_CODING_AGENT_DIR", _read(REPO / "install.sh"))

    def test_install_sh_backup_bak_semantics(self):
        self.assertIn(".bak", _read(REPO / "install.sh"))

    def test_check_sh_runs_unittest_smoke_bun(self):
        doc = _read(REPO / "tests" / "check.sh")
        self.assertIn("unittest discover", doc)
        self.assertIn("run_smoke.sh", doc)
        self.assertIn("bun test extensions/", doc)

    def test_readme_links_governance_doc(self):
        self.assertIn("docs/governance.md", _read(REPO / "README.md"))

    def test_agents_links_governance_doc_if_present(self):
        # AGENTS.md 被 .gitignore 排除（本机私有），干净 checkout 无此文件 → 缺失即跳过
        agents = REPO / "AGENTS.md"
        if not agents.is_file():
            self.skipTest("AGENTS.md 不存在（gitignored 本机文件），跳过")
        self.assertIn("docs/governance.md", _read(agents))


if __name__ == "__main__":
    unittest.main()


class Issue37DocsSyncTest(unittest.TestCase):
    """issue #37: L1/L2 边界口径、激活如实、L2 等待空闲/fail-safe/force 标记。"""

    def test_contract_l1_gate_excludes_global_tracker(self):
        doc = _contract()
        self.assertIn("不读全局任务记录", doc)
        self.assertNotIn("有在途任务不压", doc)

    def test_governance_doc_l1_l2_boundary(self):
        doc = _read(DOCS / "governance.md")
        self.assertIn("不读全局任务记录", doc)
        self.assertIn("不阻断 L1", doc)

    def test_coordinator_clarifies_l1_self_compact_while_waiting(self):
        doc = _read(ROLES / "coordinator.md")
        self.assertIn("不读全局任务记录", doc)

    def test_activation_scope_is_truthful(self):
        doc = _read(DOCS / "governance.md")
        self.assertIn("不校验该会话是否加载过角色契约", doc)
        self.assertIn("命名巧合", doc)

    def test_l2_wait_idle_default_and_fail_safe_documented(self):
        doc = _read(DOCS / "governance.md")
        self.assertIn("type=compaction", doc)
        self.assertIn("30000 ms", doc)
        self.assertIn("fail-safe", doc)

    def test_l2_force_marker_and_reload_render_documented(self):
        doc = _read(DOCS / "governance.md")
        self.assertIn("显式用户触发标记", doc)
        self.assertIn("按对端 agent 名中的角色名替换", doc)

    def test_context_agent_home_env_documented(self):
        self.assertIn("PI_CODING_AGENT_DIR", _read(DOCS / "governance.md"))


class Issue38FixesTest(unittest.TestCase):
    """issue #38: L2 完成判据文档、可观测性如实、原型键自有检查、状态短哈希、硬底档等待读数门。"""

    def setUp(self):
        self.gov = _read(DOCS / "governance.md")
        self.ext = _read(EXT)

    def test_l2_wait_uses_compaction_entry_not_current_state(self):
        self.assertIn("当前态匹配", self.gov)
        self.assertIn("agent_session.value", self.gov)
        self.assertIn("idle 与 done 均视为可接收", self.gov)

    def test_l2_settle_override_limitation_documented(self):
        self.assertIn("不保证确认压缩完成", self.gov)

    def test_reload_failure_observability_is_honest(self):
        self.assertIn("异步拒绝由宿主", self.gov)
        self.assertIn("不可观测", self.gov)

    def test_two_reload_texts_sources_documented(self):
        self.assertIn("renderReloadText(role)", self.gov)
        self.assertIn("render_reload_msg(peer)", self.gov)

    def test_prototype_keys_guarded_by_has_own_property(self):
        self.assertIn("Object.prototype.hasOwnProperty.call(DEFAULT_CONFIG, k)", self.ext)

    def test_state_file_short_hash_documented(self):
        self.assertIn("短哈希后缀", self.gov)
        self.assertIn("sha256", self.ext)

    def test_backstop_waiting_new_reading_gate_documented(self):
        self.assertIn("不再次触发硬底档", self.gov)
        self.assertIn("if (s.awaitingNewReading) return", self.ext)

    def test_reload_render_function_reused_in_wiring(self):
        self.assertIn("pi.sendUserMessage(renderReloadText(role)", self.ext)
