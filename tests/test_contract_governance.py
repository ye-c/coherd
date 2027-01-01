"""守护: 自动上下文治理（L1 进程内自治理为主 + L2 外部兜底，issue #34）。

对应 spec `wey-20261219153311-01` AC1-AC13。一条约束一个断言，锚点用短语不复制整句
（合法微调措辞不应转红，删条款/改语义必须转红）。只查文档措辞与实现关键分支：

    PYTHONPATH=src .venv/bin/python3 -m unittest discover -s tests -q
"""

import os
import subprocess
import tempfile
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

    def test_orchestrator_governs_peer_l2(self):
        self.assertIn("自动触发者 = orchestrator", self.doc)
        self.assertIn("coordinator 不再承担 peer L2 治理", self.doc)
        self.assertIn("不得用于活性判定", self.doc)

    def test_no_hardcoded_default_thresholds_in_contract(self):
        for num in HARDCODED_NUMBERS:
            self.assertNotIn(num, self.doc, "CONTRACT 正文硬编码了定义处数值: %s" % num)

    def test_l3_breaker_notifies_user_only(self):
        self.assertIn("熔断", self.doc)
        self.assertIn("不广播 peer", self.doc)


class OrchestratorGovernanceTest(unittest.TestCase):
    """FR1/FR2: orchestrator 执行 peer L2 治理，且不豁免其进程内自动治理机制。"""

    def test_orchestrator_role_executes_peer_governance(self):
        doc = _read(ROLES / "orchestrator.md")
        self.assertIn("执行 peer L2 治理", doc)
        self.assertIn("coherd compact <peer>", doc)
        self.assertIn("不豁免其进程内自动治理机制", doc)

    def test_orchestrator_points_to_governance_doc(self):
        self.assertIn("docs/governance.md", _read(ROLES / "orchestrator.md"))


class CoordinatorFallbackTest(unittest.TestCase):
    """FR1: coordinator 仅保留自身 L1；peer L2 已移交 orchestrator；--force 仅用户显式触发。"""

    def setUp(self):
        self.doc = _read(ROLES / "coordinator.md")

    def test_compact_is_fallback_not_primary(self):
        self.assertIn("L2 外兜底", self.doc)

    def test_self_governance_covers_coordinator(self):
        self.assertIn("覆盖协调者自身", self.doc)

    def test_peer_l2_handed_over_to_orchestrator(self):
        self.assertIn("peer 上下文治理已移交 orchestrator", self.doc)
        self.assertIn("不主动调用", self.doc)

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

    def test_l2_trigger_is_user_or_orchestrator(self):
        self.assertIn("用户或 orchestrator", self.doc)

    def test_orchestrator_role_override_threshold_entry(self):
        self.assertIn("orchestrator 自动档（角色覆盖）", self.doc)
        self.assertIn("角色固定", self.doc)
        self.assertIn("含旧别名 watcher", self.doc)

    def test_orchestrator_auto_trigger_section(self):
        self.assertIn("orchestrator 自动触发", self.doc)

    def test_peer_governance_trigger_threshold_entry(self):
        self.assertIn("peer 治理触发阈值", self.doc)

    def test_peer_threshold_takes_auto_percent_large_window(self):
        self.assertIn("autoPercent` 档（大窗口默认档）", self.doc)

    def test_governance_doc_no_old_orchestrator_ban(self):
        self.assertNotIn("不执行任何治理动作", self.doc)
        self.assertNotIn("不执行任何压缩", self.doc)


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

    def test_orchestrator_role_threshold_branch_in_extension(self):
        doc = self.doc
        self.assertIn("ORCHESTRATOR_AUTO_PERCENT", doc)
        self.assertIn('role === "orchestrator"', doc)
        self.assertIn('role === "watcher"', doc)
        self.assertIn("autoThresholdPercent(config, usage.contextWindow, role)", doc)
        self.assertIn("onNewReading(state, config, usage, role)", doc)
        self.assertIn("evaluate({ ...state }, config, usage, Date.now(), role)", doc)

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



class Issue37DocsSyncTest(unittest.TestCase):
    """issue #37: L1/L2 边界口径、激活如实、L2 完成确认/fail-safe/force 标记。"""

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

    def test_l2_wait_completion_default_and_fail_safe_documented(self):
        doc = _read(DOCS / "governance.md")
        self.assertIn("type=compaction", doc)
        self.assertIn("90000 ms", doc)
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


class Issue39FixesTest(unittest.TestCase):
    """issue #39: 截断/预检/增量/90s/空闲判据范围收敛/旧状态不迁移/文档自洽。"""

    def setUp(self):
        self.gov = _read(DOCS / "governance.md")
        self.contract = _read(ROLES / "CONTRACT.md")
        self.coord = _read(ROLES / "coordinator.md")
        self.tok = _read(DOCS / "token-control.md")
        self.cli = _read(REPO / "src" / "coherd" / "cli.py")
        self.compact = _read(REPO / "src" / "coherd" / "compact.py")

    def test_scope_phrase_in_contract(self):
        self.assertIn("对端所在 workspace", self.contract)

    def test_scope_phrase_in_coordinator(self):
        self.assertIn("对端所在 workspace", self.coord)

    def test_scope_phrase_in_token_control(self):
        self.assertIn("对端所在 workspace", self.tok)

    def test_scope_phrase_in_governance_doc(self):
        self.assertIn("对端所在 workspace", self.gov)

    def test_scope_phrase_in_compact_source(self):
        self.assertIn("对端所在 workspace", self.compact)

    def test_no_current_workspace_ambiguity(self):
        for name, doc in (
            ("CONTRACT", self.contract),
            ("coordinator", self.coord),
            ("token-control", self.tok),
            ("governance", self.gov),
            ("compact.py", self.compact),
        ):
            with self.subTest(doc=name):
                self.assertNotIn("当前 workspace 当前会话目录", doc)

    def test_governance_scope_narrower_than_task_list(self):
        self.assertIn("更窄", self.gov)
        self.assertIn("最新会话目录", self.gov)
        self.assertNotIn("口径一致", self.gov)

    def test_compact_source_no_task_list_consistency_claim(self):
        self.assertNotIn("口径一致", self.compact)

    def test_target_ws_precedence_documented(self):
        self.assertIn("对端名派生优先", self.gov)
        self.assertIn("不得覆盖对端 ws", self.gov)

    def test_getsize_precheck_documented(self):
        self.assertIn("可读/可取大小", self.gov)

    def test_no_whole_table_wording_in_docs(self):
        for name, doc in (
            ("CONTRACT", self.contract),
            ("coordinator", self.coord),
            ("token-control", self.tok),
            ("governance", self.gov),
            ("compact.py", self.compact),
        ):
            with self.subTest(doc=name):
                self.assertNotIn("全表", doc)
                self.assertNotIn("全局任务进度列表", doc)

    def test_default_timeout_90s_documented(self):
        self.assertIn("90000 ms", self.gov)
        self.assertNotIn("30000 ms", self.gov)

    def test_timeout_may_still_complete_documented(self):
        self.assertIn("超时后压缩可能仍会完成", self.gov)

    def test_wait_boundaries_three_legal_ways(self):
        self.assertIn("三类合法方式", self.gov)
        self.assertNotIn("需等待边界只允许宿主等待空闲原语或用户直接触发", self.gov)

    def test_truncation_unconfirmed_documented(self):
        self.assertIn("截断即无法确认", self.gov)
        self.assertIn("不回退文件头重扫", self.gov)

    def test_incremental_scan_documented(self):
        self.assertIn("增量读取", self.gov)
        self.assertIn("半行留待下轮续读", self.gov)

    def test_grace_is_empirical_and_budget_bounded_documented(self):
        self.assertIn("经验值", self.gov)
        self.assertIn("宽限受剩余超时预算截断", self.gov)

    def test_precheck_before_send_documented(self):
        self.assertIn("路径预检（发送前）", self.gov)
        self.assertIn("无法取得或读取对端 pi 会话记录文件（未发送 /compact）", self.gov)

    def test_no_socket_fallback_to_herdr_cli_documented(self):
        self.assertIn("回退宿主 `herdr agent list` CLI", self.gov)

    def test_timeout_message_distinct_from_precheck_documented(self):
        self.assertIn("与「已发送但超时」区分", self.gov)
        self.assertIn("未确认对端压缩完成", self.cli)

    def test_old_state_not_migrated_documented(self):
        self.assertIn("旧状态文件不迁移", self.gov)

    def test_cli_settle_help_consistent(self):
        self.assertIn("不保证确认压缩完成", self.cli)
        self.assertNotIn("等对端空闲后再投重载", self.cli)

    def test_cli_precheck_message_present(self):
        self.assertIn("无法取得或读取对端 pi 会话记录文件", self.cli)



class OrchestratorCrossDocContractGuardTest(unittest.TestCase):
    """跨文档守卫：辅助角色例外、双轴字段与不变量、install 迁移指路、verdict head、notes WARN、§10 旧名注记。"""

    def setUp(self):
        self.doc = _read(ROLES / "orchestrator.md")
        self.simple = _read(ROLES / "CONTRACT-simple.md")
        self.contract = _read(ROLES / "CONTRACT.md")
        self.reviewer = _read(ROLES / "reviewer.md")
        self.install = _read(REPO / "install.sh")

    def test_contract_simple_orchestrator_exception_no_bare_contradiction(self):
        self.assertIn("orchestrator 例外", self.simple)
        self.assertNotIn("辅助角色不进本模式", self.simple)

    def test_two_axis_fields_and_invariant(self):
        self.assertIn("`owner_machine`", self.doc)
        self.assertIn("| `machine` |", self.doc)
        self.assertIn("(machine, ws, line)", self.doc)
        self.assertIn("只读镜像模式", self.doc)
        self.assertNotIn("同 ws ≤1 active", self.doc)
        self.assertNotIn("非跨仓库 / 跨机", self.doc)

    def test_install_warning_points_to_migrate_command(self):
        self.assertIn("watch-list migrate --file", self.install)
        self.assertIn("--owner-machine", self.install)
        self.assertIn("watcher.md.bak", self.install)

    def test_reviewer_head_and_historical_rule(self):
        self.assertIn("结论文件必填被审 head SHA", self.reviewer)
        self.assertIn("历史结论缺 `head` 字段视为无 SHA 依据", self.reviewer)

    def test_notes_warn_contract(self):
        self.assertIn("超 2048 字符", self.doc)
        self.assertIn("不设 error 开关", self.doc)

    def test_contract_s10_watcher_legacy_note(self):
        self.assertIn("libero/orchestrator.md（旧名 watcher）", self.contract)


class InstallScriptBehaviorTest(unittest.TestCase):
    """安装行为测试：临时 HOME + stub herdr/jq/uv 实跑 install.sh，验证清理/镜像/幂等/v1 警告。"""

    def _run(self, home: Path):
        stub = home / "stub"
        stub.mkdir(exist_ok=True)
        for name in ("herdr", "jq", "uv"):
            exe = stub / name
            exe.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
            exe.chmod(0o755)
        env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("COHERD_CONFIG_HOME", "PI_CODING_AGENT_DIR")
        }
        env["HOME"] = str(home)
        env["PI_CODING_AGENT_DIR"] = str(home / "pi")
        env["PATH"] = f"{stub}:{os.environ.get('PATH', '')}"
        return subprocess.run(
            ["bash", str(REPO / "install.sh")],
            capture_output=True,
            text=True,
            env=env,
            timeout=120,
        )

    def _seed(self, home: Path) -> Path:
        cfg = home / ".config" / "coherd"
        cfg.mkdir(parents=True)
        (cfg / "watcher.md").write_text("old watcher doc\n", encoding="utf-8")
        (cfg / "CONTRACT.md").write_text("old contract\n", encoding="utf-8")
        wl1 = cfg / "watch" / "owner__repo"
        wl1.mkdir(parents=True)
        (wl1 / "watch-list.json").write_text('{"schema_version": 1}\n', encoding="utf-8")
        wl2 = cfg / "watch" / "other__repo"
        wl2.mkdir(parents=True)
        (wl2 / "watch-list.json").write_text('{"schema_version": 2}\n', encoding="utf-8")
        return cfg

    def test_install_cleans_legacy_mirrors_and_warns_v1(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            cfg = self._seed(home)
            res = self._run(home)
            self.assertEqual(0, res.returncode, res.stdout + res.stderr)
            # 旧 watcher.md 主文件清理, 内容留底 .bak
            self.assertFalse((cfg / "watcher.md").exists())
            self.assertEqual(
                "old watcher doc\n", (cfg / "watcher.md.bak").read_text(encoding="utf-8")
            )
            # v1 数据打印迁移警告(只警告不改数据), v2 数据不警告
            out = res.stdout + res.stderr
            self.assertIn("owner__repo/watch-list.json", out)
            self.assertIn("schema_version 1", out)
            self.assertNotIn("other__repo/watch-list.json", out)
            self.assertEqual(
                '{"schema_version": 1}\n',
                (cfg / "watch" / "owner__repo" / "watch-list.json").read_text(encoding="utf-8"),
            )
            # 镜像一致: roles/*.md 与安装副本逐文件相同
            for f in sorted(ROLES.glob("*.md")):
                self.assertEqual(
                    f.read_text(encoding="utf-8"),
                    (cfg / f.name).read_text(encoding="utf-8"),
                    f.name,
                )
            # 幂等: 二次运行成功, .bak 不堆叠, 镜像仍一致
            res2 = self._run(home)
            self.assertEqual(0, res2.returncode, res2.stdout + res2.stderr)
            self.assertFalse((cfg / "watcher.md").exists())
            self.assertEqual(
                ["watcher.md.bak"],
                sorted(p.name for p in cfg.glob("watcher.md*")),
            )
            self.assertEqual(
                "old watcher doc\n", (cfg / "watcher.md.bak").read_text(encoding="utf-8")
            )
            for f in sorted(ROLES.glob("*.md")):
                self.assertEqual(
                    f.read_text(encoding="utf-8"),
                    (cfg / f.name).read_text(encoding="utf-8"),
                    f.name,
                )


class DynamicFocusGuardTest(unittest.TestCase):
    """issue #47: 动态 focus 起草与治理口径同步守护。"""

    def setUp(self):
        self.gov = _read(DOCS / "governance.md")
        self.ext = _read(EXT)

    def test_dynamic_focus_config_key_documented_and_implemented(self):
        self.assertIn("dynamicFocus", self.gov)
        self.assertIn("dynamicFocus", self.ext)

    def test_dynamic_focus_default_false(self):
        self.assertIn("dynamicFocus: false", self.ext)

    def test_mixed_focus_and_static_skeleton_preserved(self):
        self.assertIn("静态骨架", self.gov)
        self.assertIn("FOCUS_TEMPLATE", self.ext)
        self.assertIn("renderFocusInstructions", self.ext)

    def test_drafting_budget_and_timeout_documented(self):
        self.assertIn("8000", self.gov)
        self.assertIn("32000", self.gov)
        self.assertIn("1500", self.gov)
        self.assertIn("10 秒", self.gov)

    def test_audit_focus_fields_documented_and_implemented(self):
        self.assertIn("focus_source", self.gov)
        self.assertIn("draft_ms", self.gov)
        self.assertIn("input_chars", self.gov)
        self.assertIn("truncated", self.gov)
        self.assertIn("fail_reason", self.gov)
        self.assertIn("draft_discarded", self.gov)
        self.assertIn("focus_source", self.ext)
        self.assertIn("draft_discarded", self.ext)

    def test_l1_drafting_does_not_read_global_task_records(self):
        self.assertIn("不读全局任务记录", self.gov)


if __name__ == "__main__":
    unittest.main()
