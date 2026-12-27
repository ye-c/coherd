"""守护：五查第 1 查 A/B 重跑判据 + 门禁文件集分层（契约源 roles/*.md）。

锚点用短语不复制整句：合法微调措辞不应转红，删条款 / 改语义必须转红。
只查文档正文（不解析语义），断言各份角色文档各自承载的条文片段。

    PYTHONPATH=src .venv/bin/python3 -m unittest tests.test_contract_gate_ab -q
"""

import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
ROLES = REPO / "roles"

# A 七条编号符号（序号本身是契约条文编号，缺失即条款被删）
A_ITEMS = ("①", "②", "③", "④", "⑤", "⑥", "⑦")


def _read(name: str) -> str:
    return (ROLES / name).read_text(encoding="utf-8")


def _section(doc: str, start_anchor: str, end_anchor: str) -> str:
    """取 [start_anchor, end_anchor) 片段；锚点缺失返回空串（由断言报红）。"""
    i = doc.find(start_anchor)
    if i < 0:
        return ""
    j = doc.find(end_anchor, i + len(start_anchor))
    return doc[i:] if j < 0 else doc[i:j]


class ContractGateABTest(unittest.TestCase):
    """CONTRACT.md：A 七条 / B 两条同时满足 / 5 分钟阈值 / 留痕 / 重审 / 门禁分层。"""

    def test_a_branch_has_seven_items_and_is_mandatory(self):
        doc = _read("CONTRACT.md")
        bucket = _section(doc, "**五查第 1 查 A/B 重跑判据**", "**门禁失败三类分流**")
        self.assertIn("A 必须原文复跑", bucket)
        self.assertIn("命中任一", bucket)
        for mark in A_ITEMS:
            self.assertIn(mark, bucket, mark)
        # 七条语义关键词逐条落地（锚点短语）
        for anchor in (
            "提交标识",       # ① head 不一致
            "门禁日志",       # ② 日志五要素缺失
            "跳过",           # ③ 跳过/重试/补跑
            "CORE_SCOPES",    # ④ 触及核心域 / 黄金基线 / 并发安全
            "门禁文件集",     # ⑤ 修订轮触生产路径或改了 gate 文件集
            "5 分钟",         # ⑥ 低于阈值一律 A
            "任何不确定",     # ⑦ 兜底
        ):
            self.assertIn(anchor, bucket, anchor)

    def test_b_branch_requires_both_and_is_not_default(self):
        doc = _read("CONTRACT.md")
        bucket = _section(doc, "**五查第 1 查 A/B 重跑判据**", "**门禁失败三类分流**")
        self.assertIn("B 可定向验证", bucket)
        self.assertIn("须同时满足", bucket)
        self.assertIn("直接影响的测试文件", bucket)
        self.assertIn("不是默认", bucket)
        self.assertIn("回落 A", bucket)
        # 留痕与重审
        self.assertIn("A/B + 判据 + 门禁日志路径", bucket)
        self.assertIn("rev 重审", bucket)
        self.assertIn("自动失效", bucket)

    def test_contract_declares_gate_file_set_layering(self):
        doc = _read("CONTRACT.md")
        self.assertIn("门禁文件集分层", doc)
        self.assertIn("受影响测试文件", doc)
        self.assertIn("CI 工作流承载", doc)


class ReviewerGateRefTest(unittest.TestCase):
    """reviewer.md：第 1 查只引用定义处 + 决策点就地可见，不复述 A/B 条文。"""

    def test_reviewer_points_to_definition_and_keeps_decision_points(self):
        doc = _read("reviewer.md")
        self.assertIn("确定性门禁（A/B 重跑判据）", doc)
        self.assertIn("CONTRACT §4「五查第 1 查 A/B 重跑判据」", doc)
        self.assertIn("门禁日志五要素核对", doc)
        self.assertIn("A/B + 判据 + 门禁日志路径", doc)
        # 原有门禁安全条款仍在（改条文不得删旧约束）
        self.assertIn("拒绝复合命令不构成沙箱", doc)

    def test_reviewer_does_not_restate_ab_lists(self):
        """单权威处：reviewer.md 不得复述 A/B 条文（复述即第二定义处）。"""
        doc = _read("reviewer.md")
        for marker in ("CORE_SCOPES", "A 必须原文复跑", "B 可定向验证", "5 分钟"):
            self.assertNotIn(marker, doc, marker)


class CoordinatorGateLayeringTest(unittest.TestCase):
    """coordinator.md：gate 文件集分层（新增/改动 + 受影响检索留痕）+ 全量回归 CI 承载。"""

    def test_coordinator_gate_layering_written(self):
        doc = _read("coordinator.md")
        self.assertIn("门禁文件集分层", doc)
        self.assertIn("受影响测试文件", doc)
        self.assertIn("grep -l", doc)
        self.assertIn("归 CI 承载", doc)
        self.assertIn("dispatch.md", doc)


class ExecutorGateLogTest(unittest.TestCase):
    """executor.md：交审必附门禁日志五要素。"""

    def test_executor_carries_gate_log_five_elements(self):
        doc = _read("executor.md")
        self.assertIn("门禁日志五要素", doc)
        for anchor in (
            "逐字命令",
            "测试汇总行",
            "退出码 0",
            "用时",
            "可核提交标识",
        ):
            self.assertIn(anchor, doc, anchor)
        # 交审消息模板带门禁日志路径字段
        self.assertIn("- 门禁日志:", doc)


if __name__ == "__main__":
    unittest.main()
