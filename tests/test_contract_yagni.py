"""守护: 契约 YAGNI（过度设计）条款。

对应 tracker `wf5-20261220125241-01` 与 `wf5-20261220133413-01`：
唯一定义处（限定术语表段）、三类候选、判定含门禁、豁免定稿、coordinator 方案段、
reviewer 分段、executor/dev 最小实现行级断言、glob 自动扩展防复制扫描面（含判定与豁免句）。
"""

import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
ROLES = REPO / "roles"


def _read(name: str) -> str:
    return (ROLES / name).read_text(encoding="utf-8")


def _section(doc: str, heading: str) -> str:
    """取 `## <heading>` 起到下一个二级标题前的正文（找不到标题即失败）。"""
    lines = doc.splitlines()
    start = next(i for i, ln in enumerate(lines) if ln.startswith(heading))
    end = next(
        (j for j in range(start + 1, len(lines)) if lines[j].startswith("## ")),
        len(lines),
    )
    return "\n".join(lines[start:end])


class ContractYagniTest(unittest.TestCase):
    def test_a1_definition_exists_in_terms_section(self):
        """A1: 定义处存在（术语表段）"""
        sec0 = _section(_read("CONTRACT.md"), "## 0. 术语表")
        self.assertIn("过度设计 / YAGNI", sec0)

    def test_a2_three_candidate_signals_in_terms_section(self):
        """A2: 三类可指认物齐备（术语表段）"""
        sec0 = _section(_read("CONTRACT.md"), "## 0. 术语表")
        self.assertIn("只有一个实现的抽象", sec0)
        self.assertIn("无调用方传值的配置项", sec0)
        self.assertIn("为假想未来预留", sec0)

    def test_a3_judgement_includes_gate_and_separation_in_terms_section(self):
        """A3: 判定唯一含门禁 + 候选/判定分离（术语表段）"""
        sec0 = _section(_read("CONTRACT.md"), "## 0. 术语表")
        self.assertIn("验收标准与门禁仍全部满足", sec0)
        self.assertIn("判定只认上句", sec0)

    def test_a4_exemption_finalized_in_terms_section(self):
        """A4: 豁免定稿（术语表段）"""
        sec0 = _section(_read("CONTRACT.md"), "## 0. 术语表")
        self.assertIn("附一句理由（为何现在预留 / 何时复核）", sec0)

    def test_a5_coordinator_plan_section_requires_second_usage_point(self):
        """A5: coordinator plan 要求第二使用点（Step 2 方案段）"""
        doc = _read("coordinator.md")
        sec_spec_plan = _section(doc, "## spec 环节")
        # 截取 Step 2 方案段落（到下一个子标题或步骤如 **预审与拆票** 或 **Step 为止）
        lines = sec_spec_plan.splitlines()
        start = next(i for i, ln in enumerate(lines) if "Step 2 方案" in ln)
        end = next(
            (
                j
                for j in range(start + 1, len(lines))
                if lines[j].startswith("**Step") or lines[j].startswith("**预审与拆票") or lines[j].startswith("##")
            ),
            len(lines),
        )
        sec_step2 = "\n".join(lines[start:end])
        self.assertIn("第二使用点", sec_step2)

    def test_a6_reviewer_two_references_sectioned(self):
        """A6: reviewer 两处引用（分段断言）"""
        doc = _read("reviewer.md")
        sec_five_checks = _section(doc, "## 最小审查集执行")
        self.assertIn("CONTRACT §0「过度设计 / YAGNI」", sec_five_checks)
        self.assertIn("修法 = 删", sec_five_checks)
        self.assertIn("判定命中", sec_five_checks)

        sec_prescan = _section(doc, "## spec/plan 预审")
        self.assertIn("第二使用点", sec_prescan)

    def test_a7_executor_and_dev_minimal_implementation_line_level(self):
        """A7: 执行者最小实现（按 bullet 前缀行 '- **最小实现**：' 定位该行，同行须含漂移回流与核查人）"""
        target_prefix = "- **最小实现**："

        exec_doc = _read("executor.md")
        exec_lines = [ln for ln in exec_doc.splitlines() if ln.startswith(target_prefix)]
        self.assertEqual(len(exec_lines), 1, "executor.md 应恰有 1 行以 '- **最小实现**：' 开头")
        exec_line = exec_lines[0]
        self.assertIn("漂移回流", exec_line)
        self.assertIn("核查人", exec_line)

        dev_doc = _read("dev.md")
        dev_lines = [ln for ln in dev_doc.splitlines() if ln.startswith(target_prefix)]
        self.assertEqual(len(dev_lines), 1, "dev.md 应恰有 1 行以 '- **最小实现**：' 开头")
        dev_line = dev_lines[0]
        self.assertIn("漂移回流", dev_line)
        self.assertIn("`coherd feedback`", dev_line)
        self.assertIn("核查人", dev_line)

    def test_a8_single_authority_glob_scan_no_copying(self):
        """A8: 单权威防复制（glob 扫描面 roles/*.md + roles/templates/*.md，排除 CONTRACT.md）"""
        roles_files = list(ROLES.glob("*.md")) + list((ROLES / "templates").glob("*.md"))
        target_files = [p for p in roles_files if p.resolve() != (ROLES / "CONTRACT.md").resolve()]
        self.assertGreater(len(target_files), 5, "扫描面应覆盖所有非定义处角色与模板文档")

        forbidden_phrases = [
            "只有一个实现的抽象",
            "无调用方传值",
            "为假想未来预留",
            "删掉该物后",
            "验收标准与门禁仍全部满足",
            "显式要求预留并附一句理由",
        ]

        for file_path in target_files:
            content = file_path.read_text(encoding="utf-8")
            for phrase in forbidden_phrases:
                self.assertNotIn(
                    phrase,
                    content,
                    f"Forbidden phrase '{phrase}' copied into non-definition file: {file_path.relative_to(REPO)}",
                )

    def test_a9_simple_mode_references_without_copying(self):
        """A9: simple 侧引用不复制"""
        contract_simple = _read("CONTRACT-simple.md")
        self.assertIn("过度设计 / YAGNI", contract_simple)

        led = _read("led.md")
        self.assertIn("过度设计 / YAGNI", led)


if __name__ == "__main__":
    unittest.main()
