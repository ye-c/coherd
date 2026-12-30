"""守护: 自主运行模式契约节（§13）+ 集群形态词汇（§0）+ §12 创建变更请求（issue #46）。

一条约束一个断言，锚点用短语不整句复制；反向注入实测转红、合法措辞微调不误红。

    PYTHONPATH=src .venv/bin/python3 -m unittest -q tests/test_contract_autonomy.py
"""

import re
import shutil
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
ROLES = REPO / "roles"
CONTRACT = ROLES / "CONTRACT.md"

POINTER_DOCS = ("coordinator.md", "led.md", "orchestrator.md", "tick.md")
SHAPES = ("三槽集群", "四角色完全态", "双角色集群", "全自主完全体")
UPGRADE_TERMS = ("分配政策", "阈值数值", "停摆条件")
CONFIRM_TEMPLATE = "自主运行模式：已进入"
NO_MECHANISM = ("autonomy on", "meta.autonomy", "composite", "profile:")
POINTER_RE = re.compile(r"`roles/([A-Za-z0-9_-]+)\.md` §([^`\n。；，|]+)")
# 修订轮新条款独有锚点（只允许出现在 CONTRACT §13）
NEW_ANCHORS = ("不重试、不探测", "豁免该次开票", "不阻塞交付与下一票", "重复请求不重复开票")
ALL_ROLE_DOCS = tuple(p.name for p in sorted(ROLES.glob("*.md")))


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _section(doc: str, heading: str) -> str | None:
    lines = doc.splitlines()
    start = next((i for i, ln in enumerate(lines) if ln.startswith(heading)), None)
    if start is None:
        return None
    end = next(
        (
            j
            for j in range(start + 1, len(lines))
            if lines[j].startswith("## ") and not lines[j].startswith("### ")
        ),
        len(lines),
    )
    return "\n".join(lines[start:end])


class AutonomySectionTest(unittest.TestCase):
    """FR1-FR8: §13 存在且逐条锚点齐备（口令门控 / 三条增量 / 两档清单 / 自解）。"""

    def setUp(self):
        self.doc = _read(CONTRACT)
        self.sec = _section(self.doc, "## 13.")
        self.assertIsNotNone(self.sec, "CONTRACT 缺 ## 13. 节")

    def test_section_13_is_autonomy_mode(self):
        heading = next(
            ln for ln in self.doc.splitlines() if ln.startswith("## 13.")
        )
        self.assertIn("自主运行模式", heading)

    def test_passphrase_gate_and_exit_words(self):
        self.assertIn("无口令不推进", self.sec)
        self.assertIn("显式口令", self.sec)
        for word in ("暂停", "等我指令"):
            self.assertIn(word, self.sec, f"缺退出词: {word}")

    def test_state_loss_degrades_to_no_passphrase(self):
        self.assertIn("丢态", self.sec)
        self.assertIn("逐票请示", self.sec)
        self.assertIn("不落盘", self.sec)

    def test_confirmation_template_single_line(self):
        self.assertIn(CONFIRM_TEMPLATE, self.sec)
        self.assertIn("打断", self.sec)
        self.assertIn("不自建", self.sec)
        self.assertIn("定时器", self.sec)
        self.assertIn("不广播", self.sec)

    def test_authorization_not_generalized(self):
        self.assertIn("授权不泛化", self.sec)
        self.assertIn("逐次授权", self.sec)

    def test_three_incremental_behaviors(self):
        self.assertIn("同一 tick", self.sec)
        self.assertIn("开下一票", self.sec)
        self.assertIn("至多 1 票", self.sec)
        self.assertIn("后续票提醒", self.sec)
        self.assertIn("`queue[]` 占位", self.sec)

    def test_upgrade_two_tiers_closed_list(self):
        self.assertIn("档 A", self.sec)
        self.assertIn("暂停队列推进", self.sec)
        self.assertIn("模式保持", self.sec)
        self.assertIn("档 B", self.sec)
        self.assertIn("单票阻塞", self.sec)
        self.assertIn("其余票照常", self.sec)
        self.assertIn("清单外一律自解", self.sec)

    def test_precondition_orchestrator_and_user_timer(self):
        self.assertIn("orchestrator 已加载", self.sec)
        self.assertIn("用户侧定时器", self.sec)
        self.assertIn("不自建定时器", self.sec)

    def test_propagation_uses_existing_queue_channel(self):
        self.assertIn("转达 orchestrator", self.sec)
        self.assertIn("队列变更通知通道", self.sec)
        self.assertIn("不回 ack", self.sec)


class ShapeVocabularyTest(unittest.TestCase):
    """FR9: §0 术语表四词 + 文档词汇声明；§1 有指针。"""

    def setUp(self):
        self.doc = _read(CONTRACT)
        self.glossary = _section(self.doc, "## 0. ")
        self.assertIsNotNone(self.glossary)

    def test_four_shape_terms_in_glossary(self):
        for term in SHAPES:
            rows = [ln for ln in self.glossary.splitlines() if ln.startswith("| ") and term in ln]
            self.assertTrue(rows, f"术语表缺形态词: {term}")

    def test_shape_words_are_doc_only(self):
        self.assertIn("形态词为文档词汇", self.doc)
        self.assertIn("不入命令/配置/记录结构", self.glossary)

    def test_role_table_points_to_shapes(self):
        sec = _section(self.doc, "## 1. ")
        self.assertIn("集群形态词汇", sec)

    def test_no_new_enum_mechanism(self):
        for token in NO_MECHANISM:
            self.assertNotIn(token, self.doc, f"不得引入新机制枚举: {token}")


class CreateChangeRequestPermissionTest(unittest.TestCase):
    """FR10: §12 一次性运维动作含创建变更请求，限 head = 已审结论 head。"""

    def setUp(self):
        self.s12 = _section(_read(CONTRACT), "## 12. ")
        self.assertIsNotNone(self.s12)

    def test_create_pr_in_one_time_ops(self):
        self.assertIn("创建变更请求", self.s12)
        self.assertIn("合并已审 PR", self.s12)

    def test_create_pr_scoped_to_reviewed_head(self):
        line = next(ln for ln in self.s12.splitlines() if "创建变更请求" in ln)
        self.assertIn("已审", line)
        self.assertIn("head", line)


class PointerAndNoDuplicateTest(unittest.TestCase):
    """FR11 / D9: 四份角色文档各加指针且可解析；非 CONTRACT 文档不复述清单或模板。"""

    def test_role_docs_point_to_contract_13(self):
        for name in POINTER_DOCS:
            text = _read(ROLES / name)
            ptrs = POINTER_RE.findall(text)
            self.assertTrue(
                any(doc == "CONTRACT" and sec.startswith("13.") for doc, sec in ptrs),
                f"{name} 缺 CONTRACT §13 指针",
            )

    def test_tick_pointer_resolves_to_autonomy_heading(self):
        headings = {
            ln.lstrip("# ").strip()
            for ln in _read(CONTRACT).splitlines()
            if ln.startswith("## ")
        }
        ptrs = POINTER_RE.findall(_read(ROLES / "tick.md"))
        target = next(sec for doc, sec in ptrs if doc == "CONTRACT" and sec.startswith("13."))
        self.assertIn(target, headings, f"tick.md 指针目标节不存在: CONTRACT §{target}")
        self.assertTrue(target.startswith("13. 自主运行模式"))

    def test_no_duplicated_list_or_template_outside_contract(self):
        for name in POINTER_DOCS:
            text = _read(ROLES / name)
            self.assertNotIn(CONFIRM_TEMPLATE, text, f"{name} 复制了确认模板串")
            for term in UPGRADE_TERMS:
                self.assertNotIn(term, text, f"{name} 复制了升级清单词: {term}")


def _sentence_with(text: str, needle: str) -> str:
    for line in text.splitlines():
        if needle in line:
            return next((s for s in line.split("。") if needle in s), line)
    raise AssertionError(f"缺原句子串: {needle}")


class RevisionRoundTest(unittest.TestCase):
    """预审修订轮：旁路复审 / 下一票请求 / 方案讨论 / 禁广播收窄 / 防复制。"""

    def setUp(self):
        self.doc = _read(CONTRACT)
        self.sec = _section(self.doc, "## 13.")
        self.assertIsNotNone(self.sec)

    def test_libero_bypass_review_clause(self):
        for anchor in (
            "coherd feedback",
            "投递失败",
            "非零退出",
            "送达失败",
            "继续推进",
            "不重试",
            "不探测",
            "无 approve/revise 权",
            "不作合并前置",
            "discuss-",
        ):
            self.assertIn(anchor, self.sec, f"§13 旁路复审缺: {anchor}")

    def test_next_ticket_request_clause(self):
        for anchor in (
            "--set done",
            "单点",
            "任务进度列表为权威",
            "事件触发",
            "豁免该次开票的同 peer 冷却",
            "不受定时最小间隔",
            "≤1 票",
            "≤1 active",
            "重复请求不重复开票",
            "去重凭据",
            "不新增字段",
        ):
            self.assertIn(anchor, self.sec, f"§13 下一票请求缺: {anchor}")
        self.assertLess(self.sec.index("先"), self.sec.index("--set done"))
        after_done = self.sec[self.sec.index("--set done") :]
        self.assertIn("再", after_done)

    def test_plan_discussion_default_allowed(self):
        for anchor in ("默认可由", "讨论定稿", "simple", "不替代预审"):
            self.assertIn(anchor, self.sec, f"§13 方案讨论缺: {anchor}")

    def test_no_completion_notice_clause_kept_with_exception(self):
        cases = (
            (_section(self.doc, "## 3. "), "禁止协调者交付后向 orchestrator 补发完工消息"),
            (_section(self.doc, "## 2. "), "严禁向 executor / reviewer / libero 补发完工知会"),
            (_read(ROLES / "orchestrator.md"), "禁止协调者交付后向 orchestrator 补发完工消息"),
            (_read(ROLES / "coordinator.md"), "交付后严禁向 orchestrator 补发完工消息"),
            (_read(ROLES / "led.md"), "交付后严禁向 orchestrator 补发完工消息"),
            (_read(ROLES / "CONTRACT-simple.md"), "禁止 led 交付后向 orchestrator 补发完工消息"),
        )
        for text, needle in cases:
            self.assertIsNotNone(text)
            self.assertIn(needle, text)
            self.assertIn("下一票请求", _sentence_with(text, needle))

    def test_four_role_shape_row_names_docs(self):
        row = next(
            ln
            for ln in _read(CONTRACT).splitlines()
            if ln.startswith("| 四角色完全态 ")
        )
        self.assertIn("libero.md", row)
        self.assertIn("coordinator.md", row)
        self.assertIn("§8", row)

    def test_new_anchors_only_in_contract_section_13(self):
        self.assertIsNotNone(self.sec)
        for name in ALL_ROLE_DOCS:
            if name == "CONTRACT.md":
                continue
            text = _read(ROLES / name)
            for anchor in NEW_ANCHORS:
                self.assertNotIn(anchor, text, f"{name} 复制了新条款细则: {anchor}")

    def test_tick_constraint_10_abstract_with_pointer(self):
        line = next(
            ln
            for ln in _read(ROLES / "tick.md").splitlines()
            if "**不自建定时器**" in ln
        )
        self.assertIn("不自建周期任务", line)
        self.assertIn("`roles/orchestrator.md` §定时巡检（轮询禁令的窄例外）", line)
        self.assertNotIn("触发源仅为用户侧定时器", line)

    def test_libero_exception_clause(self):
        text = _read(ROLES / "libero.md")
        self.assertIn("不算主动消息", text)
        self.assertIn("`feedback`", text)
        self.assertIn("discuss-", text)
        self.assertIn("仅响应 coordinator 旁路复审与用户调派", text)
        self.assertNotIn("（coordinator / led）显式调派", text)
        self.assertIn("simple 线（含全开形态内 led 线）不投递", text)

    def test_orchestrator_trigger_source_keeps_exception(self):
        text = _read(ROLES / "orchestrator.md")
        needle = "仅用户侧定时器或用户显式指令触发一次 tick"
        self.assertIn(needle, text)
        self.assertIn("不算定时触发", _sentence_with(text, needle))

    def test_orchestrator_cooldown_sentence_keeps_exception(self):
        text = _read(ROLES / "orchestrator.md")
        needle = "同一 peer 在冷却窗口内不重发"
        self.assertIn(needle, text)
        self.assertIn("下一票请求", _sentence_with(text, needle))

    def test_no_new_commands_or_fields(self):
        for token in ("autonomy", "next-ticket", "next_request"):
            self.assertNotIn(token, self.doc)


class DecisionEscalationTest(unittest.TestCase):
    """档 C 决策回流（自主模式）：收敛阶梯 / 禁阻塞提问 / orch 三选一裁决。"""

    def setUp(self):
        self.doc = _read(CONTRACT)
        self.sec = _section(self.doc, "## 13.")
        self.assertIsNotNone(self.sec, "CONTRACT 缺 ## 13. 节")
        self.coord = _read(ROLES / "coordinator.md")
        self.orch = _read(ROLES / "orchestrator.md")

    def test_ladder_search_optional_then_discuss_then_escalate(self):
        row = next(ln for ln in self.sec.splitlines() if "决策收敛阶梯" in ln)
        for anchor in ("非强制检索", "与 reviewer 讨论收敛", "档 C 上报 orchestrator 裁决"):
            self.assertIn(anchor, row, f"收敛阶梯缺: {anchor}")
        self.assertLess(row.index("非强制检索"), row.index("档 C 上报 orchestrator 裁决"))

    def test_asking_user_to_block_is_banned(self):
        row = next(ln for ln in self.sec.splitlines() if "决策收敛阶梯" in ln)
        self.assertIn("禁止以向用户发问", row)
        self.assertIn("挂起推进", row)

    def test_tier_c_row_in_closed_list(self):
        rows = [ln for ln in self.sec.splitlines() if ln.strip().startswith("| 档 C ")]
        self.assertTrue(rows, "升级封闭清单缺档 C 行")
        self.assertIn("上报 orchestrator 裁决", rows[0])
        self.assertIn("其余票照常", rows[0])

    def test_tier_c_request_channel(self):
        row = next(ln for ln in self.sec.splitlines() if "决策求助与 orch 裁决" in ln)
        for anchor in ("coherd notify <ws>-orchestrator", "分歧点", "已尝试手段", "不等待"):
            self.assertIn(anchor, row, f"档 C 求助通道缺: {anchor}")

    def test_orch_three_way_verdict(self):
        row = next(ln for ln in self.sec.splitlines() if "决策求助与 orch 裁决" in ln)
        for anchor in ("反馈用户", "判 blocked", "改安排下一票", "给出决策", "决策清单 Dn"):
            self.assertIn(anchor, row, f"orch 三选一缺: {anchor}")

    def test_tier_a_request_confined_to_user_report(self):
        row = next(ln for ln in self.sec.splitlines() if "决策求助与 orch 裁决" in ln)
        self.assertIn("只能选 ①", row)
        self.assertIn("不代写 spec/plan", row)

    def test_tier_c_request_failure_falls_back_to_user(self):
        row = next(ln for ln in self.sec.splitlines() if "决策求助与 orch 裁决" in ln)
        self.assertIn("送达失败", row)
        self.assertIn("不静默卡死", row)

    def test_coordinator_step0_waives_user_confirmation(self):
        self.assertIn("自主模式豁免用户确认", self.coord)
        line = next(ln for ln in self.coord.splitlines() if "自主模式豁免用户确认" in ln)
        self.assertIn("不得以向用户发问", line)
        self.assertIn("§13", line)

    def test_orchestrator_accepts_tier_c_requests(self):
        self.assertIn("**档 C 决策求助受理（自主模式）**", self.orch)
        line = next(
            ln for ln in self.orch.splitlines() if ln.startswith("- **档 C 决策求助受理")
        )
        for anchor in ("反馈用户", "判 blocked", "不转移审查判定权"):
            self.assertIn(anchor, line, f"orch 受理条缺: {anchor}")
        self.assertIn("决策求助", self.orch.split("## 环节命令映射")[1])


class AutonomyReverseInjectionTest(unittest.TestCase):
    """反向注入: 删条款 / 抄清单 → 对应守卫转红；合法微调不误红。"""

    def _mutated_root(self, rel_path: str, needle: str, replacement: str = "") -> Path:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        shutil.copytree(ROLES, root / "roles")
        target = root / rel_path
        text = _read(target)
        self.assertIn(needle, text)
        target.write_text(text.replace(needle, replacement), encoding="utf-8")
        return root

    def _guard(self, root: Path, cls: type, method: str, should_fail: bool) -> None:
        mod = sys.modules[__name__]
        with (
            mock.patch.object(mod, "ROLES", root / "roles"),
            mock.patch.object(mod, "CONTRACT", root / "roles/CONTRACT.md"),
        ):
            case = cls(method)
            case.setUp()
            if should_fail:
                with self.assertRaises(AssertionError):
                    getattr(case, method)()
            else:
                getattr(case, method)()

    def test_removing_passphrase_gate_fails(self):
        root = self._mutated_root("roles/CONTRACT.md", "无口令不推进")
        self._guard(root, AutonomySectionTest, "test_passphrase_gate_and_exit_words", True)

    def test_removing_single_ticket_cap_fails(self):
        root = self._mutated_root("roles/CONTRACT.md", "至多 1 票")
        self._guard(root, AutonomySectionTest, "test_three_incremental_behaviors", True)

    def test_copying_template_into_role_doc_fails(self):
        root = self._mutated_root(
            "roles/coordinator.md", "不复述。", f"不复述。{CONFIRM_TEMPLATE}"
        )
        self._guard(root, PointerAndNoDuplicateTest, "test_no_duplicated_list_or_template_outside_contract", True)

    def test_removing_create_pr_fails(self):
        root = self._mutated_root("roles/CONTRACT.md", "平台侧创建变更请求（PR/MR，限 head = 已审结论 head 的分支）、")
        self._guard(root, CreateChangeRequestPermissionTest, "test_create_pr_in_one_time_ops", True)

    def test_removing_pointer_fails(self):
        root = self._mutated_root(
            "roles/tick.md",
            "用户口令授权的自主运行模式语义见 `roles/CONTRACT.md` §13. 自主运行模式（用户口令授权）。",
        )
        self._guard(root, PointerAndNoDuplicateTest, "test_role_docs_point_to_contract_13", True)

    def test_legal_wording_tweak_does_not_fail(self):
        root = self._mutated_root(
            "roles/CONTRACT.md",
            "不广播、不追问、不二次确认",
            "不广播也不追问，不做二次确认",
        )
        self._guard(root, AutonomySectionTest, "test_confirmation_template_single_line", False)

    def test_removing_search_optional_fails(self):
        root = self._mutated_root("roles/CONTRACT.md", "**非强制检索**")
        self._guard(root, DecisionEscalationTest, "test_ladder_search_optional_then_discuss_then_escalate", True)

    def test_removing_ask_ban_fails(self):
        root = self._mutated_root("roles/CONTRACT.md", "**禁止以向用户发问 / 等待确认的方式挂起推进**")
        self._guard(root, DecisionEscalationTest, "test_asking_user_to_block_is_banned", True)

    def test_removing_tier_c_row_fails(self):
        root = self._mutated_root("roles/CONTRACT.md", "| 档 C |")
        self._guard(root, DecisionEscalationTest, "test_tier_c_row_in_closed_list", True)

    def test_removing_orch_third_option_fails(self):
        root = self._mutated_root("roles/CONTRACT.md", "改安排下一票")
        self._guard(root, DecisionEscalationTest, "test_orch_three_way_verdict", True)

    def test_removing_coord_step0_waiver_fails(self):
        root = self._mutated_root("roles/coordinator.md", "**自主模式豁免用户确认**")
        self._guard(root, DecisionEscalationTest, "test_coordinator_step0_waives_user_confirmation", True)

    def test_removing_orch_tier_c_bullet_fails(self):
        root = self._mutated_root("roles/orchestrator.md", "- **档 C 决策求助受理（自主模式）**：")
        self._guard(root, DecisionEscalationTest, "test_orchestrator_accepts_tier_c_requests", True)


class NodeMissingAndShapeSlotTableTest(unittest.TestCase):
    """守护 spec w2b-20261228150253-01 AC1–AC8：形态词小表 / 节点缺失降级表 / simple×libero 三处收口。"""

    def setUp(self):
        self.doc = _read(CONTRACT)
        self.sec0 = _section(self.doc, "## 0. ")
        self.sec1 = _section(self.doc, "## 1. ")
        self.sec13 = _section(self.doc, "## 13.")
        self.simple = _read(ROLES / "CONTRACT-simple.md")
        self.libero = _read(ROLES / "libero.md")
        self.checker = _read(ROLES / "checker.md")
        self.orch = _read(ROLES / "orchestrator.md")

        def _after(sec: str, marker: str) -> str:
            return sec[sec.index(marker) :]

        self.small = _after(self.sec0, "**形态词 × 槽位构成**")
        self.deg = _after(self.sec1, "节点缺失与最小可跑组合")

    def _table_rows(self, block: str) -> list[list[str]]:
        rows = []
        for ln in block.splitlines():
            if not ln.startswith("| ") or ln.startswith("| ---"):
                continue
            cells = [c.strip().strip("`") for c in ln.strip("|").split("|")]
            if cells[0] in ("形态词", "场景"):
                continue
            rows.append(cells)
        return rows

    def _deg_row(self, needle: str) -> list[str]:
        rows = [r for r in self._table_rows(self.deg) if len(r) == 4 and needle in r[0]]
        self.assertTrue(rows, f"降级表缺场景行: {needle}")
        return rows[0]

    def test_ac1_shape_slot_table_exists_and_five_rows(self):
        self.assertIn("| 形态词 | 槽位构成 | 说明 |", self.small)
        rows = self._table_rows(self.small)
        self.assertEqual(5, len(rows), f"形态词小表应为 5 行: {rows}")
        for word in ("三槽集群", "四角色完全态", "双角色集群", "全自主完全体", "全开集群"):
            self.assertTrue(any(word in r[0] for r in rows), f"小表缺形态词行: {word}")

    def test_ac1_full_open_row_wording(self):
        row = next(r for r in self._table_rows(self.small) if "全开集群" in r[0])
        text = " ".join(row)
        for anchor in (
            "libero / orchestrator 预留既有空 tab（不 spawn）",
            "checker 无 tab",
            "可选手动加载",
            "≠",
            "启动器只拉核心槽位",
        ):
            self.assertIn(anchor, text, f"全开行缺: {anchor}")
        self.assertIn("模式轴", next(r for r in self._table_rows(self.small) if "全自主完全体" in r[0])[2])
    def test_ac1_old_shape_rows_converged_to_pointer(self):
        # 小表之前（术语表内）的 5 行形态词行：保留可读定义 + 指向小表，去成员清单/冲突措辞
        glossary = self.sec0[: self.sec0.index("**形态词 × 槽位构成**")]
        for word in ("三槽集群（tri）", "四角色完全态", "双角色集群（simple）", "全自主完全体", "全开集群"):
            row = next(
                ln for ln in glossary.splitlines() if ln.startswith(f"| {word} |")
            )
            self.assertIn("槽位构成", row, f"旧行缺小表指针: {word}")
            self.assertIn("小表", row)
            for banned in ("在线", "一键装配全槽位", "集群形态词"):
                self.assertNotIn(banned, row, f"旧行残留矛盾措辞 [{banned}]: {word}")
        self.assertIn("形态词为文档词汇", self.doc)

    def test_ac2_degradation_table_shape_and_tiers(self):
        self.assertIn("| 场景 | 最小或降级语义 | 上报用户档位 | 定义处指针 |", self.deg)
        rows = [r for r in self._table_rows(self.deg) if len(r) == 4 and r[0] != "场景"]
        self.assertGreaterEqual(len(rows), 10)
        for row in rows:
            self.assertIn(row[2], ("记一行继续", "notify 用户并降级", "阻塞上报用户", "—（不适用）"))
            self.assertTrue(row[3], f"行缺定义处指针: {row[0]}")
        for needle in (
            "最小 tri",
            "缺核心槽位",
            "reviewer",
            "最小 simple",
            "缺 checker",
            "无 orchestrator",
            "缺 libero",
            "orchestrator 写权",
            "全开或部分上线",
            "触发源澄清",
        ):
            self._deg_row(needle)
        # 基线 / 触发源行档位 —（不适用）
        for needle in ("最小 tri", "最小 simple", "无 orchestrator", "全开或部分上线", "触发源澄清"):
            self.assertEqual("—（不适用）", self._deg_row(needle)[2], f"基线行档位错: {needle}")
        self.assertIn("不直连用户", self.deg)
        for role in ("executor", "reviewer", "dev", "checker"):
            line = next(ln for ln in self.deg.splitlines() if "不直连用户" in ln)
            self.assertIn(role, line)

    def test_ac2_core_missing_no_fallback(self):
        row = self._deg_row("缺核心槽位")
        self.assertIn("无降级、不可运行", row[1])
        self.assertEqual("阻塞上报用户", row[2])

    def test_ac3_tri_missing_reviewer_rules(self):
        row = self._deg_row("缺 reviewer")
        text = " ".join(row)
        for anchor in (
            "禁止无声明静默自审",
            "拒发或送达失败",
            "输出含『送达失败』",
            "用户 / 协调者明示",
            "禁探测 / 轮询 / 读 agent list 判离线",
            "①加载 reviewer",
            "②显式切 simple",
            "§9 ④",
            "不属用户选择项",
        ):
            self.assertIn(anchor, text, f"tri 缺 reviewer 行缺: {anchor}")
        self.assertEqual("阻塞上报用户", row[2])

    def test_ac4_no_orchestrator_baseline(self):
        row = self._deg_row("无 orchestrator")
        self.assertIn("用户直驱基线", row[1])
        self.assertIn("用户 ↔ facilitator", row[1])
        self.assertIn("上报用户直管队列", row[1])
        self.assertIn("§3", row[1])
        self.assertIn("不自建定时器", row[1])
        self.assertEqual("—（不适用）", row[2])

    def test_ac5_simple_libero_three_places_consistent(self):
        self.assertIn("仅 tri coordinator", self.sec13)
        self.assertIn("simple 线（含全开形态内 led 线）", self.sec13)
        self.assertIn("不投递 libero、不产生投递失败记录", self.sec13)
        self.assertIn("全开形态下 libero 可由用户手动加载在线，但 simple 线仍不投递", self.sec13)
        self.assertIn("仅响应 coordinator 旁路复审与用户调派", self.libero)
        self.assertIn("simple 线（含全开形态内 led 线）不投递", self.libero)
        self.assertNotIn("facilitator（coordinator / led）", self.libero)
        self.assertIn("simple 模式无 libero 槽位", self.simple)
        self.assertIn("`CONTRACT.md` §1「节点缺失与最小可跑组合」", self.simple)

    def test_ac6_aux_role_pointer_lines(self):
        for name, text in (("libero", self.libero), ("checker", self.checker), ("orchestrator", self.orch)):
            self.assertIn("位置与交互指针", text, f"{name}.md 缺位置与交互指针行")
        for main_role in ("coordinator", "executor", "reviewer", "led", "dev"):
            self.assertNotIn("位置与交互指针", _read(ROLES / f"{main_role}.md"))

    def test_ac7_single_mapping_authority_kept(self):
        self.assertIn("环节→命令映射（D10，唯一权威）", self.doc)
        self.assertIn("## 2. 通信协议与环节→命令映射", self.simple)
        # 新增两类表不得自称命令映射权威
        self.assertNotIn("唯一权威", self.small)
        self.assertNotIn("唯一权威映射表", self.deg)

    def test_ac8_launcher_core_only_clause(self):
        self.assertIn("只拉起核心槽位", self.sec1)
        self.assertIn("当前：libero / orchestrator / checker", self.sec1)
        self.assertIn("不探测", self.sec1)
        self.assertIn("不等待", self.sec1)
        self.assertIn("核心 loop 不因辅助离线阻塞", self.sec1)
        for doc in (self.doc, self.simple, self.libero, self.checker, self.orch):
            self.assertNotIn("及未来扩展", doc)


class Issue49CoordinatorClausesTest(unittest.TestCase):
    """issue #49 FR1 (P1a) / FR9 (P5): coordinator.md 的线清理双条件与窗口冻结。"""

    def setUp(self):
        self.coord = _read(ROLES / "coordinator.md")

    def test_fr1_line_clear_and_merged_readings(self):
        for anchor in ("线清空", "已合并 ≠ 可清", "禁按命名模式"):
            self.assertIn(anchor, self.coord, f"FR1 缺失锚点: {anchor}")

    def test_fr9_window_frozen_snapshot(self):
        for anchor in ("标定日", "数据指纹"):
            self.assertIn(anchor, self.coord, f"FR9 缺失锚点: {anchor}")


if __name__ == "__main__":
    unittest.main()
