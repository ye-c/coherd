"""守护：全自主模式 `coherd init --auto`（8 槽位 + 口令注入 + 契约显式豁免）。

一条约束一个断言；锚点用短语，反向注入实测转红。

    PYTHONPATH=src .venv/bin/python3 -m unittest -q tests/test_launcher_auto.py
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
CONFIG_DOC = REPO / "docs" / "configuration.md"
README = REPO / "README.md"
LAUNCHER = REPO / "bin" / "coherd"

AUX_ROLES = ("libero", "orchestrator", "checker")


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _section(doc: str, heading: str) -> str:
    lines = doc.splitlines()
    start = next(i for i, ln in enumerate(lines) if ln.startswith(heading))
    end = next(
        (
            j
            for j in range(start + 1, len(lines))
            if lines[j].startswith("## ") and not lines[j].startswith("### ")
        ),
        len(lines),
    )
    return "\n".join(lines[start:end])


class LauncherAutoFlagTest(unittest.TestCase):
    """CLI: --auto 解析 + 8 槽位 + 真企不引入新 CMD 配置项。"""

    def setUp(self):
        self.launcher = _read(LAUNCHER)

    def test_auto_flag_parsed(self):
        self.assertIn("--auto)", self.launcher)
        self.assertIn("AUTO=1", self.launcher)

    def test_usage_documents_auto(self):
        self.assertIn("--auto", self.launcher.split("show_usage()")[1].split("}")[0])
        self.assertIn("--auto", _read(README))

    def test_three_aux_roles_resolvable(self):
        body = self.launcher.split("resolve_cmd()")[1].split("_contract_for_role()")[0]
        for role in AUX_ROLES:
            self.assertIn(f"{role})", body, f"resolve_cmd 缺辅助角色分支: {role}")
        self.assertIn("ROLES_ALL=", self.launcher)
        roles_line = next(ln for ln in self.launcher.splitlines() if ln.startswith("ROLES_ALL="))
        for role in AUX_ROLES:
            self.assertIn(role, roles_line, f"ROLES_ALL 缺辅助角色: {role}")

    def test_no_dedicated_cmd_config_for_aux(self):
        """辅助角色仍无专属 COHERD_*_CMD 配置项（只走 --agent 覆盖 / 核心槽位回退）。"""
        for role in AUX_ROLES:
            self.assertNotIn(f"COHERD_{role.upper()}_CMD", self.launcher)
            self.assertNotIn(f"COHERD_{role.upper()}_CMD", _read(CONFIG_DOC))

    def test_aux_spawn_is_gated_by_auto(self):
        """辅助角色入 ROLE_NAMES 的分支必须包在 AUTO=1 判据里（默认仍只拉核心槽位）。"""
        spawn = self.launcher.split("ROLE_NAMES=(\"$COORD_NAME\" \"$REV_NAME\")")[1]
        gate = spawn.split("$LIBERO_NAME")[0]
        self.assertIn('if [ "$AUTO" = 1 ]', gate)

    def test_auto_implies_full_and_forbids_simple(self):
        self.assertIn("与 -s (simple 模式) 互斥", self.launcher)
        block = self.launcher.split('if [ "$AUTO" = 1 ]; then')[1].split("# full 与 simple 互斥")[0]
        self.assertIn("FULL=1", block)

    def test_passphrase_injected_in_brief(self):
        self.assertIn("--auto 显式授出自主运行口令", self.launcher)
        self.assertIn("口令已由启动器直达 orchestrator", self.launcher)

    def test_user_timer_caveat_printed(self):
        self.assertIn("tick 仍需你侧定时器", self.launcher)


class ContractAutoExemptionTest(unittest.TestCase):
    """契约：§1 显式豁免句 + 零默认口径不变 + §13 参数即口令 + checker tab 例外。"""

    def setUp(self):
        self.doc = _read(CONTRACT)
        self.sec1 = _section(self.doc, "## 1. ")
        self.sec13 = _section(self.doc, "## 13.")

    def test_sec1_declares_auto_exemption(self):
        self.assertIn("`--auto` 显式豁免", self.sec1)
        self.assertIn("用户当次显式指令", self.sec1)
        self.assertIn("8 槽位", self.sec1)

    def test_default_core_only_wording_kept(self):
        """豁免不得刷掉默认口径：未传 --auto 仍只拉核心槽位。"""
        self.assertIn("只拉起核心槽位", self.sec1)
        self.assertIn("仍只拉核心槽位", self.sec1)
        self.assertIn("不探测", self.sec1)
        self.assertIn("不等待", self.sec1)

    def test_sec13_launcher_arg_is_passphrase(self):
        self.assertIn("coherd init --auto", self.sec13)
        self.assertIn("同为用户显式口令", self.sec13)
        self.assertIn("不再走「facilitator → orchestrator 转达」条", self.sec13)

    def test_deg_table_has_auto_row(self):
        self.assertIn("`--auto` 全槽位启动", self.sec1)
        self.assertIn("不阻塞核心 loop", self.sec1)

    def test_checker_tab_exception_documented(self):
        self.assertIn("--auto` 时例外", _read(ROLES / "CONTRACT-simple.md"))
        self.assertIn("--auto` 显式豁免", _read(ROLES / "checker.md"))
        self.assertIn("--auto` 显式豁免", _read(ROLES / "CONTRACT.md"))

    def test_config_doc_documents_auto(self):
        cfg = _read(CONFIG_DOC)
        self.assertIn("全自主模式（`--auto`）", cfg)
        self.assertIn("不自建", cfg)


class AutoGatingCoverageTest(unittest.TestCase):
    """AUTO 门控必须逐处覆盖: 布局 / spawn / seq / brief / resolve, 默认路径不受影响。"""

    def setUp(self):
        self.launcher = _read(LAUNCHER)

    def test_layout_branch_gated(self):
        """布局段的 AUTO 分支必须真建 libero/orchestrator/checker 三个 tab (不能只靠全文巧遇)。"""
        seg = self.launcher.split('elif [ "$AUTO" = 1 ]; then\n  # 全自主模式')[1]
        seg = seg.split('elif [ "$FULL" = 1 ]; then')[0]
        for role, var in (("libero", "LIBERO_PANE"), ("orchestrator", "ORCH_PANE"), ("checker", "CHECKER_PANE")):
            self.assertIn(f'{var}="$(TAB {role})"', seg, f"AUTO 布局段缺 {role} tab")

    def test_seq_roles_append_gated(self):
        seg = self.launcher.split('_seq_roles+=("led" "dev")')[1]
        gate = seg.split("$LIBERO_NAME")[0]
        self.assertIn('if [ "$AUTO" = 1 ]', gate)

    def test_brief_passphrase_append_gated(self):
        seg = self.launcher.split("全自主模式 (--auto): 启动参数")[1]
        self.assertIn('if [ "$AUTO" = 1 ]', seg.split("coordinator|led)")[0])

    def test_aux_cmd_resolution_called_only_under_auto(self):
        seg = self.launcher.split('if [ "$AUTO" = 1 ]; then\n    LIBERO_CMD=')[1].split("fi")[0]
        for var in ("resolve_cmd libero", "resolve_cmd orchestrator", "resolve_cmd checker"):
            self.assertIn(var, seg)

    def test_aux_failure_degrades_not_dies(self):
        seg = self.launcher.split("start_roles() {")[1]
        self.assertIn("ROLE_AUX", seg)
        self.assertIn("辅助角色", seg)
        self.assertIn("不阻塞核心 loop", seg)

    def test_core_failure_still_dies(self):
        """降级只对 aux: 核心槽位失败分支必须仍是 die。"""
        seg = self.launcher.split("start_roles() {")[1]
        self.assertIn('die "启动 ${ROLE_NAMES[$i]} 失败', seg)
        self.assertIn('die "识别 ${ROLE_NAMES[$i]} 超时', seg)

    def test_aux_failure_registered_for_brief_filter(self):
        """降级要登记到全局 ROLE_DEAD, brief 阶段据此过滤 (否则空等 2×BRIEF_GRACE)。"""
        self.assertIn("AUX_DEAD_COUNT=$((AUX_DEAD_COUNT + 1))", self.launcher)
        self.assertIn('if [ "$AUX_DEAD_COUNT" != 0 ]; then', self.launcher)
        seg = self.launcher.split('if [ "$AUX_DEAD_COUNT" != 0 ]; then')[1].split("_n_roles=")[0]
        self.assertIn("ROLE_DEAD[$_ki]", seg)
        self.assertIn("brief 跳过已降级的辅助角色", self.launcher)

    def test_aux_blocked_skipped_without_waiting_deadline(self):
        """aux 卡 blocked 立即判死跳过 (不等共享 deadline)。"""
        seg = self.launcher.split('        # aux 卡在 blocked')[1].split("fi\n      fi")[0]
        self.assertIn("dead[$i]=1", seg)
        self.assertIn("ROLE_DEAD[$i]=1", seg)

    def test_aux_pane_run_retry_capped(self):
        """aux pane run 失败重试 3 次即判死, 不占满 deadline。"""
        self.assertIn("重试 ${tries[$i]} 次", self.launcher)
        self.assertIn('-ge 3', self.launcher)

    def test_orchestrator_brief_requires_confirm_line(self):
        seg = self.launcher.split("orchestrator)      _boot=")[1].split(";;")[0]
        self.assertIn("确认模板", seg)
        self.assertIn("不自建定时器", seg)


class ContractAutoReviewFixTest(unittest.TestCase):
    """ck review 修正: 非写死 8 / 默认限定 / 三收件人 / 定时器前置明说。"""

    def setUp(self):
        self.doc = _read(CONTRACT)
        self.sec1 = _section(self.doc, "## 1. ")
        self.sec13 = _section(self.doc, "## 13. ")
        self.simple = _read(ROLES / "CONTRACT-simple.md")

    def test_slot_count_parametrized(self):
        self.assertIn("默认 8 槽位", self.sec1)
        self.assertIn("7+N", self.sec1)

    def test_exemption_scope_includes_tab(self):
        self.assertIn("启动时拉起及其承载 tab", self.sec1)

    def test_aux_start_failure_is_warn_only(self):
        self.assertIn("只 WARN 跳过、不终止启动", self.sec1)

    def test_three_passphrase_recipients(self):
        self.assertIn("共 3 份", self.sec13)
        self.assertIn("不再走「facilitator → orchestrator 转达」条", self.sec13)

    def test_timer_precondition_not_covered_by_auto(self):
        self.assertIn("不满足用户侧定时器前置", self.sec13)

    def test_simple_contract_drops_zero_launcher_change_claim(self):
        self.assertNotIn("启动器零改动", self.simple)
        self.assertIn("默认不拉起", self.simple)

    def test_role_table_default_qualified(self):
        self.assertIn("未传 `--auto` 时启动器不拉起", self.sec1)

    def test_auto_row_next_to_full_open_row(self):
        rows = [ln for ln in self.sec1.splitlines() if ln.startswith("| ")]
        idx_auto = next(i for i, r in enumerate(rows) if "`--auto` 全槽位启动" in r)
        idx_full = next(i for i, r in enumerate(rows) if r.startswith("| 全开或部分上线"))
        self.assertEqual(idx_auto, idx_full + 1)


class AutoReverseInjectionTest(unittest.TestCase):
    """反向注入: 删豁免句 / 删口令句 / 删 CLI 开关 → 对应守护转红。"""

    def _mutated(self, rel_path: str, needle: str) -> Path:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        shutil.copytree(REPO / "roles", root / "roles")
        for rel in ("bin", "docs", "README.md"):
            src = REPO / rel
            dst = root / rel
            if src.is_dir():
                shutil.copytree(src, dst)
            else:
                shutil.copy2(src, dst)
        target = root / rel_path
        text = _read(target)
        self.assertIn(needle, text, f"注入前提锚点不存在: {needle}")
        target.write_text(text.replace(needle, ""), encoding="utf-8")
        return root

    def _guard_must_fail(self, root: Path, cls: type, method: str) -> None:
        mod = sys.modules[__name__]
        with (
            mock.patch.object(mod, "REPO", root),
            mock.patch.object(mod, "ROLES", root / "roles"),
            mock.patch.object(mod, "CONTRACT", root / "roles" / "CONTRACT.md"),
            mock.patch.object(mod, "CONFIG_DOC", root / "docs" / "configuration.md"),
            mock.patch.object(mod, "README", root / "README.md"),
            mock.patch.object(mod, "LAUNCHER", root / "bin" / "coherd"),
        ):
            case = cls(method)
            case.setUp()
            with self.assertRaises(AssertionError):
                getattr(case, method)()

    def test_removing_sec1_exemption_fails(self):
        root = self._mutated("roles/CONTRACT.md", "`--auto` 显式豁免")
        self._guard_must_fail(root, ContractAutoExemptionTest, "test_sec1_declares_auto_exemption")

    def test_removing_sec13_passphrase_clause_fails(self):
        root = self._mutated("roles/CONTRACT.md", "同为用户显式口令")
        self._guard_must_fail(root, ContractAutoExemptionTest, "test_sec13_launcher_arg_is_passphrase")

    def test_removing_auto_flag_parse_fails(self):
        root = self._mutated("bin/coherd", "--auto)    AUTO=1; shift ;;")
        self._guard_must_fail(root, LauncherAutoFlagTest, "test_auto_flag_parsed")

    def test_removing_aux_gate_fails(self):
        root = self._mutated("bin/coherd", 'if [ "$AUTO" = 1 ]; then\n    ROLE_NAMES+=')
        self._guard_must_fail(root, LauncherAutoFlagTest, "test_aux_spawn_is_gated_by_auto")

    def test_removing_layout_aux_tab_fails(self):
        root = self._mutated("bin/coherd", 'CHECKER_PANE="$(TAB checker)"')
        self._guard_must_fail(root, AutoGatingCoverageTest, "test_layout_branch_gated")

    def test_removing_slot_count_param_fails(self):
        root = self._mutated("roles/CONTRACT.md", "默认 8 槽位")
        self._guard_must_fail(root, ContractAutoReviewFixTest, "test_slot_count_parametrized")

    def test_removing_three_recipients_fails(self):
        root = self._mutated("roles/CONTRACT.md", "共 3 份")
        self._guard_must_fail(root, ContractAutoReviewFixTest, "test_three_passphrase_recipients")

    def test_removing_aux_dead_filter_fails(self):
        root = self._mutated("bin/coherd", 'if [ "$AUX_DEAD_COUNT" != 0 ]; then')
        self._guard_must_fail(root, AutoGatingCoverageTest, "test_aux_failure_registered_for_brief_filter")


if __name__ == "__main__":
    unittest.main()
