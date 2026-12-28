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


if __name__ == "__main__":
    unittest.main()
