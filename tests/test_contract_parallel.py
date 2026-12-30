"""守护: 并行扇出前的共享面冻结与并行判定准则。

对应 spec `way-20261120043614-01` AC1-AC5（措辞型纪律机检化, 见 spec D6）。
只做文档措辞断言, 不解析语义:

    PYTHONPATH=src python3 -m unittest discover -s tests -p 'test_contract*.py'
"""

import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
ROLES = REPO / "roles"

CONTRACT = ROLES / "CONTRACT.md"
COORDINATOR = ROLES / "coordinator.md"
PLAN_TEMPLATE = ROLES / "templates" / "plan.template.md"
EXECUTOR = ROLES / "executor.md"

# 判据四锚点: 只在唯一权威处出现, 其余位置复述即判红
JUDGE_ANCHORS = ("不看对方产出", "独立跑完", "交集", "停扇出")


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _section(path: Path, heading_prefix: str) -> str:
    """取某个 `## ` 二级标题到下一个 `## ` 之间的正文。"""
    lines = _text(path).splitlines()
    out, hit = [], False
    for line in lines:
        if line.startswith("## "):
            if hit:
                break
            hit = line.startswith(heading_prefix)
            continue
        if hit:
            out.append(line)
    assert hit, "未找到小节: %s" % heading_prefix
    return "\n".join(out)


class SharedSurfaceDefinitionTest(unittest.TestCase):
    """AC1: 契约 §3 含共享面定义 + 并行判据(步骤+默认值) + 冻结三动作 + 白名单局限。"""

    def setUp(self):
        self.sec3 = _section(CONTRACT, "## 3. ")

    def test_ac1_definition_is_marked_as_the_single_authority(self):
        self.assertIn("共享面", self.sec3)
        self.assertIn("本术语定义处", self.sec3)
        self.assertIn("共同依赖", self.sec3)

    def test_ac1_whitelist_cannot_express_dependencies(self):
        self.assertIn("文件白名单", self.sec3)
        self.assertIn("表达不了共享面", self.sec3)

    def test_ac1_parallel_judgement_anchors(self):
        for anchor in JUDGE_ANCHORS[:3]:  # 不看对方产出 / 独立跑完 / 交集
            self.assertIn(anchor, self.sec3, "并行判据缺锚点: %s" % anchor)
        self.assertIn("最小判定步骤", self.sec3)

    def test_ac1_default_is_serial(self):
        self.assertIn("列不全", self.sec3)
        self.assertIn("判串行", self.sec3)

    def test_ac1_freeze_three_actions(self):
        for word in ("定稿", "只读", "停扇出", "重新定稿", "重新扇出"):
            self.assertIn(word, self.sec3, "冻结三动作缺: %s" % word)


class CoordinatorDutyTest(unittest.TestCase):
    """AC2: 协调者文档有拆票并行判定与扇出前定稿、变更停扇出。"""

    def setUp(self):
        self.text = _text(COORDINATOR)

    def test_ac2_parallel_judgement_and_ownership(self):
        # AC2 原文只要求「扇出前定稿 / 窗口内只读 / 变更即停扇出」三项; 「重新扇出」属 §3 三动作
        # （AC9 已收为纯引用），此处不守。
        for word in ("并行判定", "扇出前", "定稿", "只读", "停扇出"):
            self.assertIn(word, self.text, "协调者侧缺编排动作: %s" % word)

    def test_ac2_default_value_repeated_for_decision_maker(self):
        self.assertIn("判串行", self.text)

    def test_ac9_three_actions_not_restated(self):
        # AC9: 三动作序列已收为纯引用, 协调者侧不得再写出步骤名
        for word in ("重新定稿", "重新扇出"):
            self.assertNotIn(word, self.text, "协调者文档复述了 §3 三动作: %s" % word)


class FreezeListCarrierTest(unittest.TestCase):
    """AC3: 契约硬要求列冻结清单; 模板只有一行提示、无独立小节。"""

    def test_ac3_contract_mandates_freeze_list(self):
        sec3 = _section(CONTRACT, "## 3. ")
        self.assertIn("必须列共享面冻结清单", sec3)
        self.assertIn("多执行者", sec3)

    def test_ac3_template_has_one_line_hint(self):
        text = _text(PLAN_TEMPLATE)
        self.assertIn("共享面冻结清单", text)
        self.assertIn("单执行者免填", text)

    def test_ac3_template_has_no_standalone_section(self):
        headings = [ln for ln in _text(PLAN_TEMPLATE).splitlines() if re.match(r"^#{1,6} ", ln)]
        self.assertFalse(
            [h for h in headings if "共享面" in h],
            "模板不得为冻结清单新增独立小节: %s" % headings,
        )


class WindowChangeRoutingTest(unittest.TestCase):
    """AC4: 窗口内需改共享面 = 漂移回流(需回执) + 不得自改; §4 侧只留一句指针、不复述判据。"""

    def setUp(self):
        self.sec4 = _section(CONTRACT, "## 4. ")

    def test_ac4_drift_channel_is_the_only_way(self):
        self.assertIn("共享面", self.sec4)
        self.assertIn("不得自改", self.sec4)
        self.assertIn("本通道", self.sec4)

    def test_ac4_no_judgement_restatement_in_section4(self):
        for anchor in JUDGE_ANCHORS:
            self.assertNotIn(
                anchor,
                self.sec4,
                "§4 复述了 §3 的判据锚点「%s」= 第二处权威" % anchor,
            )


class NewCheckpointGuardTest(unittest.TestCase):
    """AC7/AC8/AC10/AC11: 每条新增可机检约束各自带牙（一条约束一个断言，锚点用短语）。"""

    def test_ac8_prescreen_checkpoints_guarded(self):
        sec4 = _section(CONTRACT, "## 4. ")
        self.assertIn("共享面冻结清单齐备", sec4)
        self.assertIn("必抛预审，不得跳过", sec4)

    def test_ac7_glossary_index_guarded(self):
        self.assertIn("共享面 / 并行判定", _section(CONTRACT, "## 0. "))

    def test_ac10_multi_executor_must_plan(self):
        self.assertIn("一律产方案", _section(CONTRACT, "## 3. "))
        self.assertIn("N≥2 除外", _text(COORDINATOR))

    def test_ac11_notation_variant_absent(self):
        paths = sorted(list(ROLES.glob("*.md")) + list(ROLES.glob("templates/*.md")))
        for path in paths:
            self.assertNotIn(
                "N ≥ 2", path.read_text(encoding="utf-8"), "%s 用了变体写法" % path.name
            )


class SingleExecutorExemptionTest(unittest.TestCase):
    """AC5: 三处改动点均明示 N=1 无负担; 执行者文档不被加重。"""

    def test_ac5_n1_stated_in_all_three_places(self):
        self.assertIn("N=1", _section(CONTRACT, "## 3. "))
        self.assertIn("单执行者跳过", _text(COORDINATOR))
        self.assertIn("单执行者免填", _text(PLAN_TEMPLATE))

    def test_ac5_executor_doc_not_burdened(self):
        text = _text(EXECUTOR)
        self.assertNotIn("并行判定", text)
        self.assertNotIn("共享面冻结", text)


class WhitelistSliceColumnTest(unittest.TestCase):
    """守护: 方案白名单按执行者切片显式规范为表格「归属」列。

    锤点必须带列特征: 旧版 §3 已有「按文件归属切片」「方案白名单按执行者切片」,
    模板 §3 末尾冻结清单行也已有「单执行者免填」——用宽短语会命中旧文本而无牙。
    """

    def test_contract_sec3_whitelist_slice_column(self):
        sec3 = _section(CONTRACT, "## 3. ")
        self.assertIn("「归属」列", sec3)
        self.assertIn("按执行者切片", sec3)
        self.assertIn("N=1 免填", sec3)

    def test_plan_template_whitelist_ownership_column(self):
        sec3 = _section(PLAN_TEMPLATE, "## 3. ")
        self.assertTrue(
            any("归属" in ln and ln.startswith("|") for ln in sec3.splitlines()),
            "plan.template.md 白名单表格表头缺「归属」列",
        )
        hint = [ln for ln in sec3.splitlines() if "「归属」列" in ln and not ln.startswith("|")]
        self.assertTrue(hint, "白名单说明行缺「归属」列填报提示")
        self.assertIn("exec-1", hint[0])
        self.assertIn("单执行者免填", hint[0])


class MultiLineAndFullOpenSpecTest(unittest.TestCase):
    """守护 spec w2b-20261228142500-01 AC1–AC15 与施工期 nit 5 条的文档落点。"""

    def setUp(self):
        self.c = _text(CONTRACT)
        self.o = _text(ROLES / "orchestrator.md")
        self.coord = _text(COORDINATOR)
        self.led = _text(ROLES / "led.md")
        self.rev = _text(ROLES / "reviewer.md")
        self.simple = _text(ROLES / "CONTRACT-simple.md")
        self.exe = _text(EXECUTOR)
        self.dev = _text(ROLES / "dev.md")

    def test_glossary_terms_and_shape_word(self):
        sec0 = _section(CONTRACT, "## 0. ")
        for term in ("line / 线", "本票工作根", "主线基线", "全开集群"):
            self.assertIn(term, sec0)
        self.assertIn("全开集群", _section(CONTRACT, "## 1. "))

    def test_workroot_single_authority_and_review_adaptation(self):
        sec3 = _section(CONTRACT, "## 3. ")
        self.assertIn("**本票工作根（唯一定义处）**", sec3)
        self.assertIn("**主线基线（唯一定义处）**", sec3)
        self.assertIn("merge-base(<主线分支当前 tip>, <head>)", sec3)
        self.assertIn("`--worktree <绝对路径>`", sec3)
        for doc in (self.simple, self.rev, self.coord, self.led, self.exe, self.dev, _text(PLAN_TEMPLATE)):
            self.assertIn("本票工作根", doc)
        self.assertIn("verdict `head` 仍记待合并提交", self.rev)
        self.assertIn("自动失效", _section(CONTRACT, "## 4. "))

    def test_line_invariant_and_orchestrator_rules(self):
        self.assertIn("`(machine, ws, line)`", self.o)
        self.assertIn("同 ws 多 active 必带非空 `line`", self.o)
        self.assertIn("缺省按 `mode` 映射", self.o)
        self.assertIn("置 `active` 前由 orchestrator 补齐", self.o)
        self.assertIn("同 mode 双 line 属契约禁止、由 orchestrator 自守，不做 CLI 校验", self.o)
        self.assertIn("line 不进 agent 名", self.o)
        self.assertIn("不进开票正文", self.o)
        # nit 1: FR14 状态转换顺序
        self.assertIn("禁止出现「active 且空 tracker」瞬时态", self.o)
        self.assertIn("收到 facilitator 开票回执 / 开工 ack", self.o)
        self.assertNotIn("同机同工作区", self.c + self.o)

    def test_autonomy_multiline_and_pointer(self):
        sec13 = _section(CONTRACT, "## 13. ")
        for anchor in (
            "不队头阻塞",
            "并行判据（自裁）",
            "facilitator 精筛",
            "并行 active 指针",
            "1 条 tri 线 + 1 条 simple 线",
            "隔离单元 `(machine, ws, line)`",
        ):
            self.assertIn(anchor, sec13)
        for doc in (self.coord, self.led):
            self.assertIn("queue[].tracker", doc)
            self.assertIn("<spec_id>.plan.md", doc)
            # nit 2: 先落盘本线 plan 再读同 ws 他线 plan
            self.assertIn("先落盘", doc)
            self.assertIn("../<repo>-<line>", doc)
            self.assertIn("line/<line>/<任务标识>", doc)
            self.assertIn("worktree remove", doc)
            self.assertIn("<tmp>/<line>/", doc)

    def test_single_active_session_and_license(self):
        sec3 = _section(CONTRACT, "## 3. ")
        self.assertIn("至多一条活跃 session 目录", sec3)
        self.assertIn("旧目录转归档", sec3)
        self.assertIn("复用最新目录不自建第二目录", sec3)
        self.assertIn("worktree remove", _section(CONTRACT, "## 12. "))
        self.assertIn("worktree remove", _section(ROLES / "CONTRACT-simple.md", "## 11. "))
        self.assertIn("整 ws 保守", _text(REPO / "docs" / "governance.md"))

    def test_full_open_mode_documentation(self):
        conf = _text(REPO / "docs" / "configuration.md")
        readme = _text(REPO / "README.md")
        for doc in (conf, readme):
            self.assertIn("-f/--full", doc)
            self.assertIn("-s", doc)
        self.assertIn("互斥", conf)
        self.assertIn("CONTRACT-simple.md", conf)
        self.assertIn("--worktree", readme)
        # AC12 / nit 5 与 launcher 新建目录口径
        self.assertIn("新集群启动/重建允许新建最新目录", _section(CONTRACT, "## 3. "))


class Issue49GateAndTmpTest(unittest.TestCase):
    """issue #49 FR3/FR4 (P8) / FR5 (P9): CONTRACT 门禁取自分支树与长跑产物落盘纪律。"""

    def setUp(self):
        self.doc = _text(CONTRACT)

    def test_fr3_gate_from_branch_tree(self):
        self.assertIn("取自分支树", self.doc)

    def test_fr4_rebase_recounts_rounds(self):
        sec = _section(CONTRACT, "## 4. ").split("门禁执行边界", 1)[-1]
        self.assertIn("计入", sec)

    def test_fr5_tmp_not_delivery_face(self):
        self.assertIn("临时区非交付面", self.doc)


if __name__ == "__main__":
    unittest.main()
