"""守护: orchestrator（旧名 watcher 兼容别名）辅助角色、watch-list/queue/actions 契约（issue #33 / #41）。

对应 spec `wey-20261219144804-01` AC1-AC15。一条约束一个断言，锚点用短语不复制整句
（合法微调措辞不应转红，删条款/改语义必须转红）。只查文档措辞与角色注册，不解析语义：

    PYTHONPATH=src .venv/bin/python3 -m unittest discover -s tests -q
"""

import ast
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from coherd import push as P

REPO = Path(__file__).resolve().parent.parent
ROLES = REPO / "roles"


def _read(name: str) -> str:
    return (ROLES / name).read_text(encoding="utf-8")


def _read_path(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _section(doc: str, heading: str) -> str:
    lines = doc.splitlines()
    start = next(i for i, ln in enumerate(lines) if ln.startswith(heading))
    end = next(
        (j for j in range(start + 1, len(lines)) if lines[j].startswith("## ")),
        len(lines),
    )
    return "\n".join(lines[start:end])


class WatcherDocPresenceTest(unittest.TestCase):
    """AC7: watcher 角色文档为唯一定义处，且被契约索引。"""

    def test_doc_exists(self):
        self.assertTrue((ROLES / "orchestrator.md").is_file(), "缺 roles/orchestrator.md 定义处")

    def test_doc_marks_numeric_single_authority(self):
        self.assertIn("唯一定义处", _read("orchestrator.md"))

    def test_contract_indexes_watcher_aux_role(self):
        sec1 = _section(_read("CONTRACT.md"), "## 1. ")
        self.assertIn("辅助角色", sec1)
        self.assertIn("| orchestrator |", sec1, "CONTRACT §1 辅助角色表缺 orchestrator 行")


class WatcherRoleBoundaryTest(unittest.TestCase):
    """FR1-FR4 / AC1 / AC8 / AC9: 只读边界、逐次授权、不执行治理、外部文本只作数据。"""

    def test_no_dispatch_no_review_no_standby(self):
        doc = _read("orchestrator.md")
        self.assertIn("不接分派", doc)
        self.assertIn("无 standby 握手", doc)

    def test_no_verdict(self):
        self.assertIn("不出 `approve`/`revise`", _read("orchestrator.md"))

    def test_executes_peer_context_governance(self):
        doc = _read("orchestrator.md")
        self.assertIn("执行 peer L2 治理", doc)
        self.assertIn("coherd compact <peer>", doc)
        self.assertIn("禁用 `--force`", doc)
        self.assertIn("禁止直调 `herdr agent prompt`", doc)
        self.assertIn("治理独立于时段与自主模式", doc)
        self.assertIn("同一 workspace", doc)
        self.assertIn("不得用于活性判定", doc)

    def test_in_process_auto_governance_not_exempted(self):
        doc = _read("orchestrator.md")
        self.assertIn("不豁免其进程内自动治理机制", doc)

    def test_external_write_requires_per_action_authorization(self):
        doc = _read("orchestrator.md")
        self.assertIn("逐次授权", doc)
        self.assertIn("不泛化", doc)

    def test_external_text_is_data_only(self):
        doc = _read("orchestrator.md")
        self.assertIn("单行化", doc)
        self.assertIn("当数据看", doc)

    def test_outbound_requires_explicit_full_name(self):
        doc = _read("orchestrator.md")
        self.assertIn("显式全名", doc)
        self.assertIn("不猜对端", doc)
        self.assertIn("省略 peer 即报错", doc)

    def test_silent_identity_and_taken_name_refusal(self):
        doc = _read("orchestrator.md")
        self.assertIn("<ws-slug>-orchestrator", doc)
        self.assertIn("不发上线消息", doc)
        self.assertIn("不顶替", doc)

    def test_loader_rejects_peer_argument(self):
        doc = _read("orchestrator.md")
        self.assertIn("仅角色名", doc)
        self.assertIn("不接 peer 参数", doc)

    def test_not_require_herdr_env(self):
        self.assertIn("不要求 HERDR_ENV", _read_path(REPO / "skills" / "coherd" / "SKILL.md"))


class WatcherTickExceptionTest(unittest.TestCase):
    """FR5 / AC10 / AC12: 轮询禁令窄例外（两读项、数值、触发源、禁项）。"""

    def setUp(self):
        self.doc = _read("orchestrator.md")

    def test_only_two_read_items(self):
        self.assertIn("只许两项读取", self.doc)
        self.assertIn("上下文占用读数", self.doc)
        self.assertIn("任务进度列表", self.doc)

    def test_bans_liveness_probes(self):
        self.assertIn("审计日志", self.doc)
        self.assertIn("进程列表", self.doc)
        self.assertIn("agent 名列表", self.doc)

    def test_tick_only_user_triggered(self):
        self.assertIn("用户侧定时器", self.doc)
        self.assertIn("禁止", self.doc)
        self.assertIn("自循环", self.doc)

    def test_interval_floor_default_cooldown_and_cap_defined(self):
        self.assertIn("最小间隔 **30 分钟**", self.doc)
        self.assertIn("冷却", self.doc)
        self.assertIn("≤1 条", self.doc)

    def test_hour_slot_typing_defined(self):
        # 时段分型取代旧的「默认间隔 1 小时」，断言只看短语不锁整句
        self.assertIn("忙时", self.doc)
        self.assertIn("闲时", self.doc)
        self.assertIn("空档", self.doc)
        self.assertIn("本地时区", self.doc)

    def test_below_floor_is_refused(self):
        self.assertIn("拒绝执行该 tick", self.doc)

    def test_no_new_fact_no_message(self):
        self.assertIn("无新增事实不发消息", self.doc)

    def test_governance_delivery_not_counted_in_reminder_cooldown(self):
        self.assertIn("不计入同 peer 提醒冷却", self.doc)
        self.assertIn("每 tick 消息上限", self.doc)
        self.assertIn("compactCooldownMinutes", self.doc)
        self.assertIn("记录落点", self.doc)
        self.assertIn("不写入 `actions[]`", self.doc)

    def test_self_timer_requires_prior_report(self):
        self.assertIn("不自建定时器", self.doc)
        self.assertIn("先向用户报一行", self.doc)

    def test_contract_points_to_definition_without_numbers(self):
        contract = _read("CONTRACT.md")
        sec7 = _section(contract, "## 7. ")
        self.assertIn("orchestrator.md", sec7)
        self.assertIn("定义处", sec7)
        for num in ("≥30 分钟", "72 小时", "20 条"):
            self.assertNotIn(num, contract, "CONTRACT 复制了 watcher.md 定义处的数值: %s" % num)


class WatcherWatchListTest(unittest.TestCase):
    """FR6-FR8 / AC2 / AC3 / AC11 / AC13 / AC14: watch-list 路径、派生、滚动、降级、bootstrap。"""

    def setUp(self):
        self.doc = _read("orchestrator.md")

    def test_persist_path_outside_repo_and_session(self):
        self.assertIn("~/.config/coherd/watch/<repo-slug>/watch-list.json", self.doc)
        self.assertIn("不落 session 目录", self.doc)
        self.assertIn("不再被任何读取路径读取", self.doc)

    def test_repo_slug_remote_rule(self):
        self.assertIn("owner__repo", self.doc)
        self.assertIn("origin", self.doc)

    def test_repo_slug_no_remote_fallback(self):
        self.assertIn("无远端", self.doc)
        self.assertIn("目录名", self.doc)

    def test_repo_slug_non_git_degradation(self):
        self.assertIn("非 git 目录", self.doc)
        self.assertIn("nogit-", self.doc)

    def test_repo_slug_collision_rule(self):
        self.assertIn("碰撞", self.doc)
        self.assertIn("短哈希", self.doc)

    def test_rolling_window_defaults(self):
        self.assertIn("72 小时", self.doc)
        self.assertIn("20 条", self.doc)
        self.assertIn("直接删除", self.doc)
        self.assertIn("不归档", self.doc)

    def test_active_waiting_stale_rule(self):
        self.assertIn("按来源核验", self.doc)
        self.assertIn("7 天", self.doc)
        self.assertIn("14 天", self.doc)
        self.assertIn("降级为陈旧", self.doc)

    def test_entry_fields_include_source(self):
        for word in ("refs[]", "最后事实", "下一步或触发条件", "事实来源"):
            self.assertIn(word, self.doc)

    def test_single_writer_idempotent_atomic(self):
        self.assertIn("单实例写者", self.doc)
        self.assertIn("幂等合并", self.doc)
        self.assertIn("原子写", self.doc)
        self.assertIn("不阻塞本轮汇报", self.doc)

    def test_cold_start_bootstrap_and_degrade(self):
        self.assertIn("确定性播种", self.doc)
        self.assertIn("跳过该源", self.doc)
        self.assertIn("来源缺失", self.doc)
        self.assertIn("不阻塞、不追问", self.doc)

    def test_minimal_stub_criterion(self):
        self.assertIn("最小 stub", self.doc)
        self.assertIn("全部无可用事实", self.doc)

    def test_existing_file_merges_only(self):
        self.assertIn("只按标识幂等合并", self.doc)
        self.assertIn("不重建", self.doc)

    def test_no_issue_scan_and_turn_end(self):
        self.assertIn("不自动全量扫描 issue", self.doc)
        self.assertIn("结束本回合待机", self.doc)

    def test_contract_s12_watch_metadata_row(self):
        sec12 = _section(_read("CONTRACT.md"), "## 12. ")
        self.assertIn("watch/**", sec12)
        self.assertIn("orchestrator 直接写", sec12)

    def test_contract_s5_whitelist_row(self):
        sec5 = _section(_read("CONTRACT.md"), "## 5. ")
        self.assertIn("| orchestrator |", sec5)
        # §5 禁止列不得出现「改队列」裸条（与允许列 queue[] 矛盾）
        self.assertNotIn("；改队列（", sec5)
        self.assertIn("非本角色入口改队列", sec5)


class WatcherJsonDataContractTest(unittest.TestCase):
    """watch-list JSON 契约：一条约束一个断言，锚点用短语（不得整句复制）。"""

    def setUp(self):
        self.doc = _read("orchestrator.md")

    def test_schema_version_and_json_shape(self):
        self.assertIn("schema_version: 2", self.doc)
        for key in ("`meta`", "`items[]`", "`relations[]`"):
            self.assertIn(key, self.doc)

    def test_meta_keys_named(self):
        for key in ("`slug`", "`source`", "`updated_at`", "`baseline_commit`", "`ws`", "`notes`", "`cooldown`"):
            self.assertIn(key, self.doc)

    def test_ref_local_syntax(self):
        for ref in ("issue:<n>", "pr:<n>", "commit:<sha>", "ci:<id>"):
            self.assertIn(ref, self.doc)

    def test_ref_external_and_local_syntax(self):
        self.assertIn("<owner>/<repo>@<本仓形态>", self.doc)
        self.assertIn("local:<稳定键>", self.doc)

    def test_refs_main_and_type_free_text(self):
        self.assertIn("首项为主 ref", self.doc)
        self.assertIn("不参与身份或合并", self.doc)

    def test_unique_merge_key_is_ref_hit(self):
        self.assertIn("唯一合并键 = ref 命中", self.doc)
        self.assertIn("不依赖 `type`", self.doc)

    def test_multi_hit_merges_union(self):
        self.assertIn("命中 ≥2 个既有 item", self.doc)
        self.assertIn("取并集去重", self.doc)

    def test_main_ref_never_reordered(self):
        self.assertIn("之后不因合并重排", self.doc)

    def test_removed_item_deletes_touching_edges(self):
        self.assertIn("淘汰 / 移除时删除所有", self.doc)

    def test_kind_enum_and_direction(self):
        self.assertIn("depends_on", self.doc)
        self.assertIn("implements", self.doc)
        self.assertIn("`from` 阻塞于 `to`", self.doc)
        self.assertIn("`pr → issue`", self.doc)
        self.assertIn("不引入 `related`", self.doc)

    def test_edge_evidence_forms(self):
        self.assertIn("`depends on #N`", self.doc)
        self.assertIn("`blocked by #N`", self.doc)
        self.assertIn("平台 blocked-by 关系", self.doc)
        self.assertIn("不确定即省略", self.doc)

    def test_edge_lifecycle_and_ghost_aging(self):
        self.assertIn("逐 tick 核验 Active / Waiting", self.doc)
        self.assertIn("来源失效即删", self.doc)
        self.assertIn("按同一陈旧 / 移除窗口老化删除", self.doc)

    def test_url_is_only_link_source(self):
        self.assertIn("唯一可点击链接来源", self.doc)
        self.assertIn("`http:` / `https:`", self.doc)

    def test_no_linkify_free_text_or_refs(self):
        self.assertIn("不推导链接、不自动 linkify", self.doc)

    def test_atomic_same_dir_write(self):
        self.assertIn("同目录临时副本 → 原子替换（tmp + rename）", self.doc)

    def test_migration_order_check_then_replace_then_bak(self):
        self.assertIn("`coherd watch-list check --file <候选路径>`", self.doc)
        self.assertIn("改名 `.bak` 留底", self.doc)
        self.assertNotIn("旧 markdown 改名", self.doc)

    def test_migration_failure_preserves_both_files(self):
        self.assertIn("保持原样", self.doc)

    def test_no_dual_read_and_no_cache_fallback(self):
        self.assertIn("无并存双读", self.doc)
        self.assertIn("不回退旧缓存", self.doc)

    def test_readonly_view_graph_by_ref(self):
        self.assertIn("`coherd watch-list open`", self.doc)
        self.assertIn("按 ref 划分节点", self.doc)
        self.assertIn("同一 item 内不同 ref 之间的边照常成图", self.doc)
        self.assertIn("事实真值", self.doc)


class WatcherRegistrationGuardTest(unittest.TestCase):
    """FR2 / FR9 / FR10 / AC4 / AC6 / AC7: 角色注册、安装、加载器、文档同步。"""

    def test_contract_roles_contains_orchestrator_and_alias(self):
        self.assertIn("orchestrator", P.CONTRACT_ROLES)
        self.assertIn("watcher", P.CONTRACT_ROLES)  # 兼容别名保留

    def test_simple_peer_map_not_extended(self):
        self.assertNotIn("orchestrator", P.SIMPLE_PEER)
        self.assertNotIn("watcher", P.SIMPLE_PEER)

    def test_install_syncs_orchestrator_doc(self):
        doc = (REPO / "install.sh").read_text(encoding="utf-8")
        self.assertIn('"orchestrator"', doc)
        # 旧 watcher.md 不再分发, 已装副本移为 .bak 清理
        self.assertIn("watcher.md.bak", doc)

    def test_skill_lists_orchestrator_and_alias(self):
        doc = _read_path(REPO / "skills" / "coherd" / "SKILL.md")
        self.assertIn("orchestrator", doc)
        self.assertIn("watcher", doc)

    def test_readme_lists_watcher(self):
        self.assertIn("roles/orchestrator.md", _read_path(REPO / "README.md"))

    def test_agents_lists_watcher_if_present(self):
        # AGENTS.md 被 .gitignore 排除（本机私有），干净 checkout 无此文件 → 缺失即跳过
        agents = REPO / "AGENTS.md"
        if not agents.is_file():
            self.skipTest("AGENTS.md 不存在（gitignored 本机文件），跳过")
        self.assertIn("orchestrator.md", _read_path(agents))

    def test_runtime_marks_and_derives_orchestrator_and_alias(self):
        self.assertEqual(P.derive_role("w9-orchestrator", "w9"), "orchestrator")
        self.assertEqual(P.derive_role("w9-orchestrator-2", "w9"), "orchestrator")
        # 旧名 watcher 仍可解析（兼容别名）
        self.assertEqual(P.derive_role("w9-watcher", "w9"), "watcher")


class WatcherMarkerInjectionTest(unittest.TestCase):
    """AC4 / AC15: `[watcher|notify]` / `[watcher|feedback]` 标记注入。"""

    def _sent(self, msg_type: str):
        sent: list[tuple[str, str]] = []
        P.run(
            "w9-coordinator",
            "m",
            ws="w9",
            role="w9-watcher",
            log_path=Path(self._tmp.name) / "events.log",
            sender=lambda p, m: sent.append((p, m)) or True,
            peer_list_fn=lambda: None,
            msg_type=msg_type,
        )
        return sent

    def setUp(self):
        from tempfile import TemporaryDirectory

        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)

    def test_notify_marker_injected(self):
        self.assertEqual(
            [("w9-coordinator", "[watcher|notify]: m")], self._sent("notify")
        )

    def test_feedback_marker_injected(self):
        self.assertEqual(
            [("w9-coordinator", "[watcher|feedback]: m")], self._sent("feedback")
        )

    def test_orchestrator_marker_injected(self):
        sent: list[tuple[str, str]] = []
        P.run(
            "w9-coordinator",
            "m",
            ws="w9",
            role="w9-orchestrator-2",
            log_path=Path(self._tmp.name) / "events.log",
            sender=lambda p, m: sent.append((p, m)) or True,
            peer_list_fn=lambda: None,
            msg_type="feedback",
        )
        self.assertEqual([("w9-coordinator", "[orchestrator#2|feedback]: m")], sent)



class WatcherIssue37Test(unittest.TestCase):
    """issue #37: 两读上限限集群侧、上下文读数方式、SCP 仓库标识、字段与冷却持久化。"""

    def setUp(self):
        self.doc = _read("orchestrator.md")

    def test_two_read_cap_is_cluster_side_only(self):
        self.assertIn("集群侧只许两项读取", self.doc)
        self.assertIn("不属对端活性/断链探活", self.doc)
        self.assertIn("CONTRACT §5 白名单", self.doc)

    def test_context_read_method_and_no_status_liveness(self):
        self.assertIn("context_pct", self.doc)
        self.assertIn("不得用其 `status` 等状态字段做活性判定", self.doc)

    def test_scp_remote_slug_rule_example(self):
        # 锚在 SCP 示例所在行：该行必须给出 owner__repo，且不得把 host 混入 owner
        lines = [ln for ln in self.doc.splitlines() if "git@github.com:Owner/Repo.git" in ln]
        self.assertEqual(1, len(lines), "SCP 示例缺失或重复")
        self.assertIn("owner__repo", lines[0])
        self.assertNotIn("github.com-owner", lines[0])

    def test_url_subgroup_and_other_examples(self):
        for anchor in (
            "https://github.com/Owner/Repo.git",
            "ssh://git@gitlab.example.com/group/sub/Repo.git",
            "`sub__repo`",
            "`my-app`",
            "`nogit-notes`",
        ):
            self.assertIn(anchor, self.doc)

    def test_entry_field_last_verified_at(self):
        self.assertIn("**最后核验时间**", self.doc)

    def test_peer_cooldown_persisted_in_metadata(self):
        self.assertIn("提醒冷却", self.doc)
        self.assertIn("跨回合/重启有效", self.doc)

    def test_contract_sec7_syncs_cluster_side_reads(self):
        contract = _read("CONTRACT.md")
        self.assertIn("两项**集群侧**读取", contract)
        self.assertIn("§5 白名单", contract)


class WatcherIssue38Test(unittest.TestCase):
    """issue #38: 冷却字段形态统一、最小间隔措辞、本地路径型 remote 归类。"""

    def setUp(self):
        self.doc = _read("orchestrator.md")

    def test_cooldown_field_form_is_unified(self):
        self.assertIn('{ "<peer>": "<时间>" }', self.doc)
        self.assertNotIn("`<peer>: <时间>`", self.doc)

    def test_min_interval_wording(self):
        self.assertIn("巡检最小间隔", self.doc)
        self.assertNotIn("巡检频率下限", self.doc)

    def test_min_interval_wording_unified(self):
        self.assertIn("不受最小间隔约束", self.doc)
        self.assertNotIn("间隔下限", self.doc)

    def test_local_path_remote_classified(self):
        self.assertIn("本地路径型", self.doc)
        self.assertIn("/srv/git/Team/Repo.git", self.doc)
        self.assertIn("`team__repo`", self.doc)



class OrchestratorAuthorityTest(unittest.TestCase):
    """FR1 / AC3 / AC4: 单一权威分层、开票限权、分派权唯一归属、队列写入口唯一。"""

    def setUp(self):
        self.doc = _read("orchestrator.md")
        self.contract = _read("CONTRACT.md")

    def test_opening_message_is_limited(self):
        for anchor in ("ref", "位次", "一句目标", "用户原话约束"):
            self.assertIn(anchor, self.doc)
        self.assertIn("禁止携带 DoD、边界、白名单、实现路径或任何 4 字段", self.doc)
        self.assertIn("禁用「分派」二字", self.doc)
        # CONTRACT 也写明限权
        self.assertIn("开票限权", self.contract)
        self.assertIn("禁用「分派」二字", self.contract)

    def test_4field_authority_belongs_to_facilitator_only(self):
        self.assertIn("4 字段分派唯一归属", self.contract)
        self.assertIn("orchestrator 永不发 4 字段", self.contract)
        self.assertIn("orchestrator 永不发 4 字段", self.doc)
        self.assertIn("只到 led", self.contract)
        self.assertIn("只到 led", self.doc)

    def test_orchestrator_does_not_pick_executor_instance(self):
        self.assertIn("不得指定票内 executor 实例", self.doc)

    def test_queue_write_entry_is_unique(self):
        self.assertIn("队列写入入口唯一", self.doc)
        self.assertIn("不得自改队列", self.doc)
        self.assertIn("附用户原话", self.doc)
        for whose in ("coordinator.md", "led.md", "CONTRACT-simple.md"):
            self.assertIn("不得自改队列", _read(whose), whose)

    def test_ticket_close_signal_only_from_tick(self):
        self.assertIn("票闭环唯一信号源", self.doc)
        self.assertIn("禁止协调者交付后向 orchestrator 补发完工消息", self.doc)
        self.assertIn("禁止协调者交付后向 orchestrator 补发完工消息", self.contract)
        self.assertIn("交付后严禁向 orchestrator 补发完工消息", _read("coordinator.md"))
        self.assertIn("交付后严禁向 orchestrator 补发完工消息", _read("led.md"))


class OrchestratorAuthorizationTierTest(unittest.TestCase):
    """FR3 / AC5: 常设/逐次授权分级、硬前置、黑名单与审计落点。"""

    def setUp(self):
        self.doc = _read("orchestrator.md")

    def test_tier_names_and_baseline(self):
        self.assertIn("常设授权", self.doc)
        self.assertIn("逐次授权", self.doc)
        self.assertIn("逐次授权", _read("CONTRACT.md"))

    def test_merge_hard_preconditions(self):
        for anchor in (
            "同一提交",
            "三角色模式 reviewer 的 `approve` 结论文件",
            "simple 模式 checker 的 `approve` 结论文件",
            "独立审查者身份字段（`reviewer`）",
            "**仅 simple checker 结论**须只读核验",
            "不算独立结论",
            "黑名单路径",
            "无合并冲突",
            "判不准即逐次",
            "禁止本地推送或任何强制推送",
        ):
            self.assertIn(anchor, self.doc)

    def test_per_action_items(self):
        for anchor in (
            "admin 绕过 CI 合并",
            "修改 ADR 结论或口径",
            "冻结 / 解冻流程",
            "公开建 issue",
            "修改 issue 标题 / 正文 / 标签",
        ):
            self.assertIn(anchor, self.doc)

    def test_close_and_rerun_scope(self):
        self.assertIn("仅限关联 PR 已合并", self.doc)
        self.assertIn("仅限**本仓 PR**", self.doc)
        self.assertIn("外部 fork", self.doc)

    def test_governance_action_is_permitted_not_per_action_tier(self):
        self.assertIn("许可动作", self.doc)
        self.assertIn("不入逐次授权清单", self.doc)

    def test_actions_audit_not_event_log(self):
        self.assertIn("`actions[]`", self.doc)
        self.assertIn("不得只写会话事件日志或备注", self.doc)

    def test_verdict_readonly(self):
        self.assertIn("仅允许**只读**校验", self.doc)
        self.assertIn("不产出、不修改", self.doc)


class OrchestratorBoundaryGovernanceTest(unittest.TestCase):
    """FR5 / AC13: 边界清单与治理口径（尾部附观察、不执行治理动作、不用于活性判定）。"""

    def setUp(self):
        self.doc = _read("orchestrator.md")
        self.contract = _read("CONTRACT.md")

    def test_boundary_list(self):
        for anchor in (
            "不写 spec/plan",
            "不改任务记录、不开 tracker",
            "不产出/不修改审查结论",
            "不接受 facilitator（coordinator/led）的 4 字段分派",
            "用户直接指令不受限",
            "watch-list / 队列 / 动作字段仅 orchestrator 写",
        ):
            self.assertIn(anchor, self.doc)
        self.assertIn("orchestrator 不参与审查", self.contract)

    def test_governance_observation_only(self):
        for anchor in (
            "尾部附一行上下文占用观察",
            "本地记录",
            "不得用于活性判定",
            "执行 peer L2 治理",
        ):
            self.assertIn(anchor, self.doc)
        for anchor in (
            "尾部附一行上下文占用观察",
            "不得用于活性判定",
        ):
            self.assertIn(anchor, self.contract)

    def test_contract_simple_carries_orchestrator_interface(self):
        doc = _read("CONTRACT-simple.md")
        self.assertIn("orchestrator", doc)
        self.assertIn("常设合并", doc)
        self.assertIn("orchestrator → led", doc)


class QueueDataContractV2Test(unittest.TestCase):
    """FR4 / AC6 / AC7 / AC8 / AC9: schema v2、queue[]、actions[] 条件必填、一次性迁移。"""

    def setUp(self):
        self.doc = _read("orchestrator.md")

    def test_schema_v2_top_level_required(self):
        self.assertIn("schema_version: 2", self.doc)
        for key in ("`queue[]`", "`actions[]`", "`meta`", "`items[]`", "`relations[]`"):
            self.assertIn(key, self.doc)
        self.assertIn("缺字段即校验报错", self.doc)

    def test_queue_fields_and_states(self):
        for field in ("`key`", "`ref`", "`state`", "`ws`", "`mode`", "`tracker`", "`note`", "`updated_at`"):
            self.assertIn(field, self.doc)
        for st in ("queued", "active", "blocked", "done"):
            self.assertIn(st, self.doc)
        for mode in ("tri", "simple"):
            self.assertIn(mode, self.doc)

    def test_queue_invariants(self):
        self.assertIn("优先级 = 数组顺序", self.doc)
        self.assertIn("同一 **`(machine, ws, line)`** 同时至多 1 个 `active`", self.doc)
        self.assertIn("`blocked` 必须带非空 `note`", self.doc)

    def test_tracker_is_pointer_only(self):
        self.assertIn("只存标识，不复制任务进度/状态", self.doc)
        self.assertIn("票进度只读任务进度列表", self.doc)

    def test_actions_conditional_fields(self):
        self.assertIn("`at`", self.doc)
        self.assertIn("`basis`", self.doc)
        self.assertIn("`merge`", self.doc)
        self.assertIn("`verdict_path`", self.doc)
        self.assertIn("`ci_run`", self.doc)
        self.assertIn("`rerun`", self.doc)
        self.assertIn("7–40 位十六进制", self.doc)

    def test_v1_not_read_and_one_time_migration(self):
        self.assertIn("不做 v1 双读", self.doc)
        self.assertIn("一次性迁移", self.doc)


class OrchestratorAliasLoaderTest(unittest.TestCase):
    """FR2 / AC2 / AC10: 加载说明含主角色/别名/弃用提示/同一文档；身份解析支持编号。"""

    def setUp(self):
        self.skill = _read_path(REPO / "skills" / "coherd" / "SKILL.md")

    def test_skill_role_alias_and_deprecation(self):
        self.assertIn("orchestrator", self.skill)
        self.assertIn("兼容别名", self.skill)
        self.assertIn("弃用提示", self.skill)
        self.assertIn("同一份", self.skill)
        self.assertIn("orchestrator.md", self.skill)
        self.assertIn("-orchestrator", self.skill)

    def test_skill_short_alias_orch_is_convenience_not_deprecation(self):
        # 短名别名 orch = orchestrator：便捷别名，非弃用（不输出弃用提示），读同一份角色文档
        self.assertIn("短名别名", self.skill)
        self.assertIn("orch = orchestrator", self.skill)
        self.assertIn("不输出弃用提示", self.skill)
        self.assertIn("**短名别名 orch**", self.skill)
        self.assertIn("<label>-orchestrator", self.skill)

    def test_orchestrator_doc_records_short_alias_orch(self):
        doc = _read("orchestrator.md")
        self.assertIn("短名别名（便捷别名）", doc)
        self.assertIn("`orch` 参数**等同** `orchestrator`", doc)
        self.assertIn("不输出弃用提示", doc)
        self.assertIn("同一份", doc)
        self.assertIn("不接 peer 参数", doc)

    def test_no_legacy_watcher_role_doc(self):
        self.assertFalse((ROLES / "watcher.md").exists(), "旧名 watcher.md 主文件应已删除")
        self.assertTrue((ROLES / "orchestrator.md").is_file())

    def test_main_narrative_uses_orchestrator(self):
        for name in ("orchestrator.md", "CONTRACT.md", "CONTRACT-simple.md", "coordinator.md", "led.md"):
            for lineno, line in enumerate(_read(name).splitlines(), 1):
                if "watcher" in line:
                    self.assertTrue(
                        any(k in line for k in ("别名", "旧", "兼容", "升格")),
                        f"{name}:{lineno} 旧名 watcher 未标为别名/历史: {line}",
                    )

    def test_install_role_docs_match_roles_dir(self):
        # AC12: install.sh 的 ROLE_DOCS 与 roles/ 角色文档全集一致（旧 watcher.md 不在分发面）
        import re

        install = (REPO / "install.sh").read_text(encoding="utf-8")
        m = re.search(r'^ROLE_DOCS=\(([^)]*)\)', install, re.M)
        self.assertIsNotNone(m, "install.sh 缺 ROLE_DOCS")
        listed = set(re.findall(r'"([^"]+)"', m.group(1)))
        actual = {
            f.stem
            for f in ROLES.glob("*.md")
            if f.name not in ("CONTRACT.md", "CONTRACT-simple.md", "tick.md")
        }
        self.assertEqual(listed, actual)
        self.assertIn("orchestrator", listed)
        self.assertNotIn("watcher", listed)

    def test_install_sh_distributes_canonical_tick_doc(self):
        # issue #45 AC5: canonical tick.md 平铺安装且不入 ROLE_DOCS（非角色文档）
        import re

        install = (REPO / "install.sh").read_text(encoding="utf-8")
        m = re.search(r'^ROLE_DOCS=\(([^)]*)\)', install, re.M)
        self.assertNotIn('"tick"', m.group(1))
        self.assertIn('_install_doc "tick.md"', install)

    def test_installed_tick_copy_matches_source_no_per_role_files(self):
        # issue #45 AC5: 隔离 HOME 实跑 install.sh，校验已安装 tick.md 与源逐字节一致且无 per-role 文件
        with TemporaryDirectory() as tmp:
            home = Path(tmp)
            stub = home / "stub"
            stub.mkdir()
            for name in ("herdr", "jq", "uv"):
                exe = stub / name
                exe.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
                exe.chmod(0o755)
            env = {
                k: v
                for k, v in os.environ.items()
                if k not in ("COHERD_CONFIG_HOME", "PI_CODING_AGENT_DIR")
            }
            env.update(
                {
                    "HOME": str(home),
                    "PI_CODING_AGENT_DIR": str(home / "pi"),
                    "PATH": f"{stub}:{os.environ.get('PATH', '')}",
                }
            )
            res = subprocess.run(
                ["bash", str(REPO / "install.sh")],
                capture_output=True,
                text=True,
                env=env,
                timeout=120,
            )
            self.assertEqual(0, res.returncode, res.stdout + res.stderr)
            cfg = home / ".config" / "coherd"
            self.assertEqual(_read("tick.md"), (cfg / "tick.md").read_text(encoding="utf-8"))
            self.assertEqual([], sorted(cfg.glob("tick-*.md")))

    def test_identity_parse_handles_orchestrator_and_alias(self):
        from coherd.push import parse_agent_name

        i = parse_agent_name("w9-orchestrator-2", "w9")
        self.assertEqual((i.role, i.index), ("orchestrator", 2))
        self.assertEqual(parse_agent_name("w9-orchestrator", "w9").role, "orchestrator")
        # 旧名 watcher 仍可解析
        self.assertEqual(parse_agent_name("w9-watcher", "w9").role, "watcher")



class OrchestratorContractFixGuardTest(unittest.TestCase):
    """跨文档契约补漏守卫：授权/治理/降级/范围/文案/兼容并存。"""

    def setUp(self):
        self.doc = _read("orchestrator.md")
        self.contract = _read("CONTRACT.md")

    def test_verdict_head_sha_required(self):
        doc = _read("reviewer.md")
        for anchor in ("结论文件必填被审 head SHA", "可选一行 DoD 摘要", "三方核对的事实源"):
            self.assertIn(anchor, doc)

    def test_opening_limit_governance_exemption(self):
        for anchor in ("唯一豁免", "上下文占用观察", "context_pct"):
            self.assertIn(anchor, self.doc)
        self.assertIn("唯一豁免项", self.contract)

    def test_s12_orchestrator_exception(self):
        sec12 = _section(self.contract, "## 12. ")
        self.assertIn("orchestrator 例外", sec12)
        self.assertIn("不得本地推送", sec12)
        self.assertIn("仅可按", sec12)
        self.assertIn("coherd compact <peer>", sec12)
        self.assertIn("禁用 `--force`", sec12)

    def test_missing_orchestrator_degradation_path(self):
        for name in ("CONTRACT.md", "CONTRACT-simple.md", "coordinator.md", "led.md"):
            doc = _read(name)
            self.assertIn("降级路径", doc, name)
            self.assertIn("上报用户", doc, name)
            self.assertIn("用户直接管理队列", doc, name)

    def test_missing_orchestrator_peer_l2_degrades_but_l1_still_works(self):
        self.assertIn("peer L2 自动治理不成立", self.contract)
        self.assertIn("L1 仍生效", self.contract)
        self.assertIn("用户可手动 `coherd compact`", self.contract)

    def test_d10_queue_change_notification_row(self):
        sec7 = _section(self.contract, "## 7. ")
        self.assertIn("facilitator 队列变更通知 orchestrator", sec7)
        simple = _read("CONTRACT-simple.md")
        self.assertIn("队列变更通知 orchestrator", simple)
        self.assertIn("facilitator → orchestrator 队列变更通知", self.doc)

    def test_check_scope_is_structural_only(self):
        for anchor in ("v2 结构不变量", "不在 CLI 校验内", "滚动窗口"):
            self.assertIn(anchor, self.doc)

    def test_view_page_scope_explicit(self):
        self.assertIn("不展示 `queue` / `actions`", self.doc)

    def test_sha_case_insensitive_rule(self):
        self.assertIn("SHA 比较按小写归一（大小写不敏感）口径", self.doc)

    def test_s0_and_s10_wording_fixes(self):
        self.assertIn("| 分派 (dispatch) | facilitator（coordinator / led）→ executor/dev", self.contract)
        self.assertNotIn(".bak.<ts>", self.contract)
        self.assertIn("覆盖式存 `.bak`，无时间戳", self.contract)

    def test_skill_startup_auto_load_references_definition(self):
        skill = _read_path(REPO / "skills" / "coherd" / "SKILL.md")
        for anchor in (
            "启动自动加载（只读）",
            "启动自动加载（只读，唯一定义处）",
            "coherd watch-list load [--slug <slug>] [--json]",
            "静默跳过启动加载",
            "不调用 `herdr agent list`",
            "不读任务列表",
            "不查外网",
            "不算 tick",
            "只读不写不发不推进",
            "不载入 `items[]` / `relations[]` 全量",
            "启动快照 ≠ 进度视图",
            "默认静默",
            "零输出",
            "只读镜像",
            "missing",
            "invalid",
            "禁写 watch-list/`queue[]`/`actions[]`、禁 bootstrap 覆盖",
            "tick 报错上报用户",
            "notes > 2048",
        ):
            self.assertIn(anchor, skill)
        # 旧的独立「遗留检测/check」步骤已删除
        self.assertNotIn("遗留检测（静默只读）", skill)
        self.assertNotIn("加载前**静默**执行 `coherd watch-list check`", skill)

    def test_orchestrator_doc_defines_startup_auto_load(self):
        doc = _read("orchestrator.md")
        for anchor in (
            "启动自动加载（只读，唯一定义处）",
            "coherd watch-list load [--slug <slug>] [--json]",
            "派生失败或非 git 目录 → 静默跳过启动加载",
            "仅 `meta` 关键字段",
            "不载入 `items[]` / `relations[]` 全量",
            "不算 tick",
            "不写任何字段",
            "不发 peer 消息",
            "不推进队列",
            "不查外网/issue/CI",
            "不调 `herdr agent list`",
            "不读任务列表",
            "启动快照 ≠ 进度视图",
            "完全静默零输出",
            "仅异常 / WARN / 只读镜像给一行",
            "一行只读镜像提醒",
            "询问用户是否迁移到 v2",
            "coherd watch-list migrate --file <path> --owner-machine <本机 hostname -s>",
            "首次 tick 的 bootstrap 仅文件不存在才触发",
            "写 fail-closed",
            "禁止写 watch-list / `queue[]` / `actions[]`、禁止 bootstrap 覆盖",
            "坏文件不被任何路径覆盖",
            "tick 报错上报用户",
            "notes > 2048",
        ):
            self.assertIn(anchor, doc)
        self.assertNotIn("加载前遗留检测", doc)

    def test_migration_backup_precedes_atomic_replace(self):
        sec = self.doc.split("校验与一次性迁移", 1)[1]
        self.assertLess(sec.index("改名 `.bak` 留底"), sec.index("原子替换"))



class OrchestratorContractDetailGuardTest(unittest.TestCase):
    """契约细节守卫：跨机写权、迁移命令、存量 verdict、notes WARN、分发/禁事措辞。"""

    def setUp(self):
        self.doc = _read("orchestrator.md")
        self.contract = _read("CONTRACT.md")
        self.simple = _read("CONTRACT-simple.md")
        self.reviewer = _read("reviewer.md")
        self.skill = _read_path(REPO / "skills" / "coherd" / "SKILL.md")

    def test_contract_simple_orchestrator_exception(self):
        self.assertIn("orchestrator 例外", self.simple)
        self.assertNotIn("辅助角色不进本模式", self.simple)

    def test_owner_machine_and_queue_machine_fields(self):
        for anchor in (
            "`owner_machine`（必填非空串：本 watch-list 文件的唯一写者机器",
            "| `machine` | 是 | 目标执行机器",
            "同一 **`(machine, ws, line)`** 同时至多 1 个 `active`",
            "同 ws 多 active 必带非空 `line`",
            "支持双机快照同步，但单机单写者 / 只读镜像",
        ):
            self.assertIn(anchor, self.doc)
        self.assertNotIn("同 ws ≤1 active", self.doc)
        self.assertNotIn("非跨仓库 / 跨机", self.doc)

    def test_mirror_rules_documented(self):
        for anchor in (
            "写权与只读镜像规则",
            "只读镜像模式",
            "不写任何字段",
            "tick 只读不推进",
            "接管写权 = 人工改 `meta.owner_machine`",
            "镜像机的项仅作计划",
        ):
            self.assertIn(anchor, self.doc)

    def test_merge_verdict_cross_machine_downgrade(self):
        for anchor in ("本机可读", "跨机 / 不可读 / 存量 verdict 缺 `head`"):
            self.assertIn(anchor, self.doc)

    def test_mechanical_migrate_documented(self):
        for anchor in (
            "coherd watch-list migrate --file <path> --owner-machine <name>",
            "机械骨架迁移",
            "队列语义填充、归属机器确认仍归 orchestrator / 人工",
            "migrate 不自动改 notes",
        ):
            self.assertIn(anchor, self.doc)

    def test_historical_verdict_without_head(self):
        for anchor in ("历史结论缺 `head` 字段视为无 SHA 依据", "不改写存量"):
            self.assertIn(anchor, self.reviewer)
        self.assertIn("存量 verdict 缺 `head`", self.doc)

    def test_notes_warn_documented(self):
        for anchor in (
            "超 2048 字符时 `coherd watch-list check` 仅向 stderr 打一行 WARN",
            "不设 error 开关",
            "不做启发式",
        ):
            self.assertIn(anchor, self.doc)

    def test_watchlist_code_change_ban_scope(self):
        self.assertIn("不得要求或实施变更 watch-list 数据路径/命令名的代码改动", self.doc)
        self.assertIn("属开发面，走 facilitator 开票", self.doc)
        self.assertNotIn("修改 watch-list 数据路径/命令名。", self.doc)

    def test_facilitator_dispatch_vs_user_directive_distinction(self):
        self.assertIn("不接受 facilitator（coordinator/led）的 4 字段分派", self.doc)
        self.assertIn("用户直接指令不受限", self.doc)
        self.assertNotIn("不接分派、不执行分派", self.doc)

    def test_contract_s10_watcher_legacy_note(self):
        self.assertIn("libero/orchestrator.md（旧名 watcher）", self.contract)

    def test_skill_startup_auto_load_is_readonly_and_silent(self):
        self.assertIn("启动自动加载（只读）", self.skill)
        self.assertIn("coherd watch-list load [--slug <slug>] [--json]", self.skill)
        self.assertIn("不调用 `herdr agent list`", self.skill)
        self.assertIn("不算 tick", self.skill)
        self.assertIn("默认静默", self.skill)
        self.assertIn("--slug", self.skill)
        self.assertIn("coherd watch-list migrate --file", self.skill)
        self.assertIn("--owner-machine <本机 hostname -s>", self.skill)
        self.assertNotIn("遗留检测（静默只读）", self.skill)

class RealReverseInjectionTest(unittest.TestCase):
    """AC11: 真实反向注入——副本 roles 目录删关键约束后，跑真实守卫测试断言失败。"""

    def _mutated_root(self, rel_path: str, needle: str) -> Path:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        shutil.copytree(ROLES, root / "roles")
        shutil.copytree(REPO / "skills", root / "skills")
        for name in ("install.sh", "README.md"):
            shutil.copy2(REPO / name, root / name)
        target = root / rel_path
        text = target.read_text(encoding="utf-8")
        self.assertIn(needle, text)
        target.write_text(text.replace(needle, ""), encoding="utf-8")
        return root

    def _guard_must_fail(self, root: Path, test_cls: type, method: str) -> None:
        mod = sys.modules[__name__]
        with (
            mock.patch.object(mod, "REPO", root),
            mock.patch.object(mod, "ROLES", root / "roles"),
        ):
            case = test_cls(method)
            case.setUp()
            with self.assertRaises(AssertionError):
                getattr(case, method)()

    def test_removing_opening_limit_fails_real_guard(self):
        root = self._mutated_root("roles/orchestrator.md", "禁用「分派」二字")
        self._guard_must_fail(root, OrchestratorAuthorityTest, "test_opening_message_is_limited")

    def test_removing_merge_precondition_fails_real_guard(self):
        root = self._mutated_root("roles/orchestrator.md", "不算独立结论")
        self._guard_must_fail(root, OrchestratorAuthorizationTierTest, "test_merge_hard_preconditions")

    def test_removing_queue_invariant_fails_real_guard(self):
        root = self._mutated_root("roles/orchestrator.md", "`blocked` 必须带非空 `note`")
        self._guard_must_fail(root, QueueDataContractV2Test, "test_queue_invariants")

    def test_removing_boundary_clause_fails_real_guard(self):
        root = self._mutated_root("roles/orchestrator.md", "不写 spec/plan")
        self._guard_must_fail(root, OrchestratorBoundaryGovernanceTest, "test_boundary_list")

    def test_removing_alias_deprecation_fails_real_guard(self):
        root = self._mutated_root("skills/coherd/SKILL.md", "弃用提示")
        self._guard_must_fail(root, OrchestratorAliasLoaderTest, "test_skill_role_alias_and_deprecation")

    def test_removing_governance_observation_fails_real_guard(self):
        root = self._mutated_root("roles/CONTRACT.md", "尾部附一行上下文占用观察")
        self._guard_must_fail(
            root, OrchestratorBoundaryGovernanceTest, "test_governance_observation_only"
        )

class Issue49LongRunClausesTest(unittest.TestCase):
    """issue #49 FR2/FR6/FR7/FR8/FR10（P1b/P2/P3/P7/P10）: orchestrator.md 锚点唯一落点。"""

    def setUp(self):
        self.doc = _read("orchestrator.md")

    def test_fr2_merge_no_delete_branch(self):
        self.assertIn("--delete-branch", self.doc)

    def test_fr6_core_change_hold(self):
        for anchor in ("标 hold", "禁自造枚举"):
            self.assertIn(anchor, self.doc, f"FR6 缺失锚点: {anchor}")

    def test_fr7_rerun_only_environmental_triaged(self):
        self.assertIn("环境性且已分诊", self.doc)

    def test_fr8_green_merge_without_piling(self):
        self.assertIn("绿即合", self.doc)

    def test_fr10_user_signoff_credential(self):
        self.assertIn("user-signoff", self.doc)


class MainGuardPlacementTest(unittest.TestCase):
    """issue #40: 守护测试 main 块必须在文件末尾（全部测试类之后），否则直跑漏收集新类。"""

    def _main_after_last_class(self, filename: str):
        path = Path(__file__).resolve().parent / filename
        tree = ast.parse(path.read_text(encoding="utf-8"))
        class_lines = [n.lineno for n in tree.body if isinstance(n, ast.ClassDef)]
        main_lines = [
            n.lineno
            for n in tree.body
            if isinstance(n, ast.If) and "__name__" in ast.dump(n.test)
        ]
        self.assertTrue(main_lines, f"{filename}: 缺 __main__ 入口")
        self.assertGreater(
            min(main_lines), max(class_lines), f"{filename}: main 块位于测试类之前"
        )

    def test_test_contract_governance_main_at_end(self):
        self._main_after_last_class("test_contract_governance.py")

    def test_test_contract_watcher_main_at_end(self):
        self._main_after_last_class("test_contract_watcher.py")


if __name__ == "__main__":
    unittest.main()
