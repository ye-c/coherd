"""守护: 通用 tick 骨架 + 角色五项槽位 + 纯打印器 + 防漂移守卫（issue #45）。

对应 spec `wg9-20261228081442-01` AC1-AC8。一条约束一个断言，锚点用短语不整句复制；
反向注入实测转红、合法措辞微调不误红。

    PYTHONPATH=src .venv/bin/python3 -m unittest -q tests/test_contract_tick.py
"""

import os
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
ROLES = REPO / "roles"
TICK = ROLES / "tick.md"
ORCH = ROLES / "orchestrator.md"

SEGMENTS = (
    "1. 身份与写权自检",
    "2. 只读观测",
    "3. 幂等合并",
    "4. 状态机推进",
    "5. 写回",
    "6. 动作与汇报后待机",
)
SLOTS = ("观测白名单", "写面", "推进动作", "授权分级", "汇报模板")
# 十项硬约束短语锚点（label, 行为短语, 定义处节名）——一条约束一个断言
CONSTRAINTS = (
    ("单次", "自我重复触发", "定时巡检（轮询禁令的窄例外）"),
    ("幂等", "内存幂等合并", "滚动窗口、陈旧清理与写入安全"),
    ("冷却", "冷却窗口", "定时巡检（轮询禁令的窄例外）"),
    ("最小间隔", "拒绝执行该轮", "定时巡检（轮询禁令的窄例外）"),
    ("只读优先", "不做活性判定", "定时巡检（轮询禁令的窄例外）"),
    ("观测白名单", "白名单来源", "tick 槽位"),
    ("fail-closed", "只读不写、不推进", "权限与禁事"),
    ("限权消息", "不越权", "授权分级（唯一权威）"),
    ("汇报格式", "一行可核事实", "tick 槽位"),
    ("不自建定时器", "不自建周期任务", "定时巡检（轮询禁令的窄例外）"),
)
BLACKLIST = (
    "30 分钟",
    "1 小时",
    "72 小时",
    "20 条",
    "≤1 条",
    "owner_machine",
    "queue[]",
    "actions[]",
    "watch-list",
)
POINTER_RE = re.compile(r"`roles/([a-z0-9_-]+)\.md` §([^`\n。；，|]+)")
MAPPING_HEADING = "## 角色槽位指针映射表"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _headings(doc: str) -> set[str]:
    return {
        ln.lstrip("# ").strip()
        for ln in doc.splitlines()
        if ln.startswith("## ") or ln.startswith("### ")
    }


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


def _pointers(text: str) -> list[tuple[str, str]]:
    return [(doc, sec.strip()) for doc, sec in POINTER_RE.findall(text)]


def _strip_for_blacklist(text: str) -> str:
    """D9 精确剥离：仅去掉指针 span 与指针映射表整块，其余反引号内容照常受检。"""
    mapping = _section(text, MAPPING_HEADING)
    if mapping is not None:
        text = text.replace(mapping, "")
    return POINTER_RE.sub(" ", text)


def _install_in_home(home: Path) -> Path:
    """隔离 HOME + stub 依赖实跑 install.sh，返回配置面目录。"""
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
    assert res.returncode == 0, res.stdout + res.stderr
    return home / ".config" / "coherd"


def _tick_prompt(cfg: Path, role: str) -> subprocess.CompletedProcess[str]:
    env = {
        k: v for k, v in os.environ.items() if k != "COHERD_CONFIG_HOME"
    }
    env["COHERD_CONFIG_HOME"] = str(cfg)
    return subprocess.run(
        [str(REPO / "bin/coherd"), "tick-prompt", "--role", role],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )


class TickSkeletonStructureTest(unittest.TestCase):
    """FR2 / FR4 / FR5: 六段有序、写回三段分界、十项硬约束逐条锚点。"""

    def test_six_segments_ordered(self):
        lines = [
            ln.lstrip("# ").strip()
            for ln in _read(TICK).splitlines()
            if re.match(r"^### [1-6]\. ", ln)
        ]
        self.assertEqual(list(SEGMENTS), lines)

    def test_writeback_three_stage_boundary(self):
        sec = _section(_read(TICK), "### 5. 写回")
        self.assertIsNotNone(sec)
        self.assertIn("写前校验 → 原子写 → 写后校验", sec)
        self.assertLess(sec.index("写前校验"), sec.index("原子写"))
        self.assertLess(sec.index("原子写"), sec.index("写后校验"))

    def _assert_constraint(self, label: str, phrase: str, section: str) -> None:
        sec = _section(_read(TICK), "## 十项硬约束")
        self.assertIsNotNone(sec)
        line = next((ln for ln in sec.splitlines() if f"**{label}**" in ln), None)
        self.assertIsNotNone(line, f"缺硬约束: {label}")
        self.assertIn(phrase, line)
        self.assertIn(("orchestrator", section), _pointers(line))

    def test_constraint_01_single_run(self):
        self._assert_constraint(*CONSTRAINTS[0])

    def test_constraint_02_idempotent_merge(self):
        self._assert_constraint(*CONSTRAINTS[1])

    def test_constraint_03_cooldown(self):
        self._assert_constraint(*CONSTRAINTS[2])

    def test_constraint_04_min_interval(self):
        self._assert_constraint(*CONSTRAINTS[3])

    def test_constraint_05_readonly_first(self):
        self._assert_constraint(*CONSTRAINTS[4])

    def test_constraint_06_watch_whitelist(self):
        self._assert_constraint(*CONSTRAINTS[5])

    def test_constraint_07_fail_closed(self):
        self._assert_constraint(*CONSTRAINTS[6])

    def test_constraint_08_scoped_messages(self):
        self._assert_constraint(*CONSTRAINTS[7])

    def test_constraint_09_report_format(self):
        self._assert_constraint(*CONSTRAINTS[8])

    def test_constraint_10_no_self_timer(self):
        self._assert_constraint(*CONSTRAINTS[9])


class TickPointerConsistencyTest(unittest.TestCase):
    """FR3 / FR8 / D9: 指针双向一致、目标节存在、事实源收录。"""

    def test_all_skeleton_pointers_resolve(self):
        for doc, sec in _pointers(_read(TICK)):
            target = ROLES / f"{doc}.md"
            self.assertTrue(target.is_file(), f"指针目标文档不存在: {target}")
            self.assertIn(sec, _headings(_read(target)), f"指针目标节不存在: {doc} §{sec}")

    def test_mapping_table_points_to_slot_section(self):
        mapping = _section(_read(TICK), MAPPING_HEADING)
        self.assertIsNotNone(mapping)
        self.assertIn(("orchestrator", "tick 槽位"), _pointers(mapping))

    def test_slot_section_returns_to_skeleton(self):
        slot_sec = _section(_read(ORCH), "## tick 槽位")
        self.assertIsNotNone(slot_sec, "orchestrator.md 缺 ## tick 槽位")
        for slot in SLOTS:
            rows = [
                ln
                for ln in slot_sec.splitlines()
                if ln.startswith("|") and slot in ln and POINTER_RE.search(ln)
            ]
            self.assertTrue(rows, f"槽位缺指针: {slot}")
            ptrs = _pointers(rows[0])
            if slot == "观测白名单":
                self.assertIn(("tick", "2. 只读观测"), ptrs)
            self.assertTrue(any(d == "tick" and s in SEGMENTS for d, s in ptrs), slot)
            self.assertTrue(any(d == "orchestrator" and s for d, s in ptrs), slot)
        for doc, sec in _pointers(slot_sec):
            self.assertIn(sec, _headings(_read(ROLES / f"{doc}.md")))

    def test_contract_s10_lists_tick_doc(self):
        sec = _section(_read(ROLES / "CONTRACT.md"), "## 10. ")
        self.assertIn("tick.md", sec)


class TickBlacklistTest(unittest.TestCase):
    """FR4 / AC3 / D9: 精确剥离后零边界数值、零角色专属 token；反引号不设后门。"""

    def test_blacklist_zero_hits_after_exact_strip(self):
        stripped = _strip_for_blacklist(_read(TICK))
        for token in BLACKLIST:
            self.assertNotIn(token, stripped, f"通用骨架残留禁词: {token}")

    def test_backtick_wrapped_violation_still_hits(self):
        sample = "示例 `30 分钟` 与 `owner_machine` 及 `roles/tick.md` §1. 身份与写权自检"
        stripped = _strip_for_blacklist(sample)
        self.assertIn("30 分钟", stripped)
        self.assertIn("owner_machine", stripped)


class TickInstallAndRouteTest(unittest.TestCase):
    """FR6 / AC5 / AC8 / D2: 平铺安装一致、路由可用、纯打印一行、fail-closed。"""

    def test_install_sh_distributes_tick_flat(self):
        install = _read(REPO / "install.sh")
        self.assertIn('_install_doc "tick.md"', install)
        m = re.search(r"^ROLE_DOCS=\(([^)]*)\)", install, re.M)
        self.assertIsNotNone(m)
        self.assertNotIn('"tick"', m.group(1))

    def test_installed_copy_matches_source_no_per_role_files(self):
        with TemporaryDirectory() as tmp:
            cfg = _install_in_home(Path(tmp))
            self.assertEqual(_read(TICK), _read(cfg / "tick.md"))
            self.assertEqual([], sorted(cfg.glob("tick-*.md")))

    def test_bash_n_bin_coherd(self):
        res = subprocess.run(
            ["bash", "-n", str(REPO / "bin/coherd")],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(0, res.returncode, res.stderr)

    def test_tick_prompt_prints_single_reference_line(self):
        with TemporaryDirectory() as tmp:
            cfg = _install_in_home(Path(tmp))
            before = {p.name: p.read_bytes() for p in cfg.glob("*.md")}
            res = _tick_prompt(cfg, "orchestrator")
            self.assertEqual(0, res.returncode, res.stderr)
            self.assertEqual(
                [f"按 {cfg / 'tick.md'} 执行一次 orchestrator tick"],
                res.stdout.splitlines(),
            )
            after = {p.name: p.read_bytes() for p in cfg.glob("*.md")}
            self.assertEqual(before, after, "tick-prompt 不得写任何文件")

    def test_tick_prompt_fail_closed_on_missing_slot_section(self):
        with TemporaryDirectory() as tmp:
            cfg = _install_in_home(Path(tmp))
            orch_cfg = cfg / "orchestrator.md"
            orch_cfg.write_text(
                _read(orch_cfg).replace("## tick 槽位", "## 槽位已删"), encoding="utf-8"
            )
            res = _tick_prompt(cfg, "orchestrator")
            self.assertNotEqual(0, res.returncode, "缺槽位节应非零退出")
            self.assertEqual("", res.stdout.strip())


class TickSyntheticRoleFixtureTest(unittest.TestCase):
    """AC7: 新角色仅补五项槽位即可复用骨架，不改 roles/tick.md。"""

    def test_new_role_five_slots_reuse_skeleton_unchanged(self):
        with TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "cfg"
            cfg.mkdir()
            shutil.copy2(TICK, cfg / "tick.md")
            rows = "\n".join(
                f"| {slot} | `roles/newrole.md` §边界 | `roles/tick.md` §{seg} |"
                for slot, seg in zip(
                    SLOTS,
                    (
                        "2. 只读观测",
                        "5. 写回",
                        "4. 状态机推进",
                        "6. 动作与汇报后待机",
                        "6. 动作与汇报后待机",
                    ),
                )
            )
            (cfg / "newrole.md").write_text(
                "## 边界\n\n## tick 槽位\n\n"
                "| 槽位 | 定义处指针 | 骨架段指针 |\n| --- | --- | --- |\n"
                + rows
                + "\n",
                encoding="utf-8",
            )
            tick_before = (cfg / "tick.md").read_bytes()
            res = _tick_prompt(cfg, "newrole")
            self.assertEqual(0, res.returncode, res.stderr)
            self.assertEqual(
                [f"按 {cfg / 'tick.md'} 执行一次 newrole tick"], res.stdout.splitlines()
            )
            self.assertEqual(tick_before, (cfg / "tick.md").read_bytes())


class TickReverseInjectionTest(unittest.TestCase):
    """AC6: 删指针/条款、抄禁词（含反引号）、改节名/安装/事实源 → 对应守卫转红；合法微调不误红。"""

    def _mutated_root(self, rel_path: str, needle: str, replacement: str = "") -> Path:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        shutil.copytree(ROLES, root / "roles")
        (root / "bin").mkdir()
        for name in ("install.sh", "bin/coherd"):
            shutil.copy2(REPO / name, root / name)
        target = root / rel_path
        text = _read(target)
        self.assertIn(needle, text)
        target.write_text(text.replace(needle, replacement), encoding="utf-8")
        return root

    def _guard(self, root: Path, cls: type, method: str, should_fail: bool) -> None:
        mod = sys.modules[__name__]
        with (
            mock.patch.object(mod, "REPO", root),
            mock.patch.object(mod, "ROLES", root / "roles"),
            mock.patch.object(mod, "TICK", root / "roles/tick.md"),
            mock.patch.object(mod, "ORCH", root / "roles/orchestrator.md"),
        ):
            case = cls(method)
            case.setUp()
            if should_fail:
                with self.assertRaises(AssertionError):
                    getattr(case, method)()
            else:
                getattr(case, method)()

    def test_removing_slot_pointer_fails_guard(self):
        root = self._mutated_root(
            "roles/orchestrator.md", "`roles/tick.md` §2. 只读观测"
        )
        self._guard(root, TickPointerConsistencyTest, "test_slot_section_returns_to_skeleton", True)

    def test_removing_constraint_clause_fails_guard(self):
        root = self._mutated_root("roles/tick.md", "不自我重复触发")
        self._guard(root, TickSkeletonStructureTest, "test_constraint_01_single_run", True)

    def test_removing_segment_fails_guard(self):
        root = self._mutated_root("roles/tick.md", "### 3. 幂等合并")
        self._guard(root, TickSkeletonStructureTest, "test_six_segments_ordered", True)

    def test_injecting_boundary_number_fails_guard(self):
        root = self._mutated_root(
            "roles/tick.md", "确认本次调用的角色身份与写权判据", "确认本次调用的角色身份与写权判据（30 分钟）"
        )
        self._guard(root, TickBlacklistTest, "test_blacklist_zero_hits_after_exact_strip", True)

    def test_injecting_backtick_number_fails_guard(self):
        root = self._mutated_root(
            "roles/tick.md", "确认本次调用的角色身份与写权判据", "确认本次调用的角色身份与写权判据（`30 分钟`）"
        )
        self._guard(root, TickBlacklistTest, "test_blacklist_zero_hits_after_exact_strip", True)

    def test_injecting_role_specific_token_fails_guard(self):
        root = self._mutated_root(
            "roles/tick.md", "确认本次调用的角色身份与写权判据", "确认本次调用的角色身份与写权判据（owner_machine）"
        )
        self._guard(root, TickBlacklistTest, "test_blacklist_zero_hits_after_exact_strip", True)

    def test_renaming_role_heading_without_pointer_fails_guard(self):
        root = self._mutated_root("roles/orchestrator.md", "## 权限与禁事", "## 写权边界")
        self._guard(root, TickPointerConsistencyTest, "test_all_skeleton_pointers_resolve", True)

    def test_removing_contract_fact_source_fails_guard(self):
        root = self._mutated_root("roles/CONTRACT.md", "+ tick.md（通用 tick 骨架）")
        self._guard(root, TickPointerConsistencyTest, "test_contract_s10_lists_tick_doc", True)

    def test_removing_install_doc_fails_guard(self):
        root = self._mutated_root("install.sh", '_install_doc "tick.md"')
        self._guard(root, TickInstallAndRouteTest, "test_install_sh_distributes_tick_flat", True)

    def test_legal_wording_tweak_does_not_fail_guard(self):
        root = self._mutated_root(
            "roles/tick.md",
            "不做活性判定、轮询或读审计日志与进程表",
            "不做活性判定、轮询，也不读审计日志与进程表",
        )
        self._guard(root, TickSkeletonStructureTest, "test_six_segments_ordered", False)
        self._guard(root, TickBlacklistTest, "test_blacklist_zero_hits_after_exact_strip", False)


if __name__ == "__main__":
    unittest.main()
