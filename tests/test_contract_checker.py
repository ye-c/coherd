"""守护：simple 模式可选辅助审查角色 checker（spec wg8-20261227230534-01 AC1–AC9）。

一条约束一个断言焦点、短语锚点（整句微调不误红，删条款即转红）；类名全仓唯一。
    PYTHONPATH=src .venv/bin/python3 -m unittest tests.test_contract_checker -q
"""

import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
ROLES = REPO / "roles"
SKILL = REPO / "skills" / "coherd" / "SKILL.md"
CONFIG_DOC = REPO / "docs" / "configuration.md"
GOVERNANCE_DOC = REPO / "docs" / "governance.md"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _role(name: str) -> str:
    return _read(ROLES / name)


class CheckerOfflineDefaultGuardTest(unittest.TestCase):
    """AC1/FR7: 默认离线；唯一的启动器豁免是 `--auto` 显式参数，且仍无专属 CMD 配置项。"""

    def test_launcher_only_spawns_checker_via_auto_flag(self):
        """checker 只能经 --auto 被拉起: 有 auto 开关 + resolve/brief 分支, 且仍无专属 CMD 配置项。"""
        text = _read(REPO / "bin" / "coherd")
        self.assertIn("--auto)", text)
        self.assertIn('cmd="${COHERD_REVIEWER_CMD:-}"', text)
        self.assertIn('CHECKER_PANE="$(TAB checker)"', text)
        self.assertIn('$HOME/.config/coherd/checker.md', text)
        self.assertNotIn("COHERD_CHECKER_CMD", text)

    def test_default_offline_declared(self):
        for name in ("CONTRACT-simple.md", "checker.md"):
            with self.subTest(name=name):
                self.assertIn("默认离线", _role(name))

    def test_no_launcher_cmd_config(self):
        self.assertIn("无启动器 CMD", _read(CONFIG_DOC))
        self.assertNotIn("COHERD_CHECKER_CMD", _read(CONFIG_DOC))


class CheckerLoaderGuardTest(unittest.TestCase):
    """AC2: 八选一、同 workspace 单实例、主动单向 standby、失败报错停。"""

    def test_eight_choices(self):
        text = _read(SKILL)
        self.assertIn("八选一", text)
        self.assertIn("checker", text.split("## 触发方式")[1].split("## 别名")[0])

    def test_requires_herdr_env_in_led_workspace(self):
        text = _read(SKILL)
        self.assertIn("HERDR_ENV=1", text)
        self.assertIn("所在 workspace", text)

    def test_single_instance_no_index_and_name_taken_stops(self):
        text = _read(SKILL)
        self.assertIn("<slug>-checker", text)
        self.assertIn("不尝试 `-2`", text)
        self.assertIn("无 `-n`", text)

    def test_reads_simple_contract_not_reviewer(self):
        text = _read(SKILL)
        self.assertIn("CONTRACT-simple.md + ~/.config/coherd/checker.md", text)
        self.assertIn("不读 reviewer.md", text)

    def test_active_standby_to_led(self):
        self.assertIn('coherd notify <slug>-led "standby"', _read(SKILL))

    def test_standby_failure_stops(self):
        self.assertIn("失败报错停止加载", _read(SKILL))

    def test_no_peer_arg_and_no_real_standalone(self):
        text = _read(SKILL)
        self.assertIn("无真 standalone", text)
        self.assertIn("不接 peer 参数", text)


class CheckerRoleDocGuardTest(unittest.TestCase):
    """AC2/AC3/AC7: checker.md 身份、审查、可核结论、权界与待机。"""

    def test_rename_and_single_instance_no_index(self):
        text = _role("checker.md")
        self.assertIn("<ws>-checker", text)
        self.assertIn("不接受 `<ws>-checker-<n>`", text)

    def test_active_one_time_standby_and_failure(self):
        text = _role("checker.md")
        self.assertIn('coherd notify <ws>-led "standby"', text)
        self.assertIn("送达失败报错", text)

    def test_five_checks_and_ab_definition_pointer(self):
        text = _role("checker.md")
        self.assertIn("五查", text)
        self.assertIn("CONTRACT.md` §4「五查第 1 查 A/B 重跑判据」", text)
        self.assertIn("定义处不复述", text)

    def test_gate_failure_three_routes(self):
        text = _role("checker.md")
        self.assertIn("环境性失败", text)
        self.assertIn("门禁定义错误", text)
        self.assertIn("代码性失败", text)
        self.assertIn("不计返工轮次", text)

    def test_verdict_frontmatter_identity_and_head(self):
        text = _role("checker.md")
        for anchor in (
            "`kind: verdict`",
            "`verdict`",
            "`created_at`",
            "`reviewer: <ws>-checker`",
            "`head`",
        ):
            with self.subTest(anchor=anchor):
                self.assertIn(anchor, text)

    def test_verdict_body_head_and_ab_log(self):
        text = _role("checker.md")
        self.assertIn("一行 `head: <SHA>`", text)
        self.assertIn("A/B + 判据 + 门禁日志路径", text)

    def test_collision_next_second_then_refuse_and_notify(self):
        text = _role("checker.md")
        self.assertIn("下一可用秒戳", text)
        self.assertIn("不覆盖既有文件", text)
        self.assertIn("拒绝写入", text)
        self.assertIn("coherd notify <ws>-led` 单向报错", text)

    def test_boundaries_and_idle(self):
        text = _role("checker.md")
        self.assertIn("给 dev 发任何消息", text)
        self.assertIn("GIT_OPTIONAL_LOCKS=0", text)
        self.assertIn("待机 = 本回合结束", text)


class CheckerMutualAwarenessGuardTest(unittest.TestCase):
    """AC8: simple 契约 / led / dev / 三角色契约分界互知。"""

    def test_simple_contract_declares_checker(self):
        text = _role("CONTRACT-simple.md")
        self.assertIn("辅助角色 checker", text)
        self.assertIn("显式全名警示", text)
        self.assertIn("checker standby", text)

    def test_led_request_wait_and_downgrade(self):
        text = _role("led.md")
        self.assertIn("可选 checker 复核入口", text)
        self.assertIn("事件驱动等待", text)
        self.assertIn("推翻 checker 的 `revise`", text)
        self.assertIn("不自改、不重试、不卡死", text)
        self.assertIn("不向 checker 补发完工知会", text)

    def test_dev_still_only_talks_to_led(self):
        text = _role("dev.md")
        self.assertIn("所有交互对象只有 led 一个", text)
        self.assertIn("checker 不直连 dev", text)
        self.assertIn("revise 仍只来自 led", text)

    def test_contract_cross_ref(self):
        self.assertIn("定义处 `CONTRACT-simple.md` + `checker.md`", _role("CONTRACT.md"))

    def test_reviewer_boundary(self):
        self.assertIn("checker 独立成文", _role("reviewer.md"))


class CheckerDelegationEffectGuardTest(unittest.TestCase):
    """AC4/AC5/AC6/D5/D6: 结论效力 additive，默认降级不变。"""

    def test_simple_r1_and_r6_checker_exception(self):
        text = _role("CONTRACT-simple.md")
        self.assertIn("R1 默认无独立第二意见", text)
        self.assertIn("`reviewer` 身份字段（`<ws>-checker`）可核且 `head` 可核的 `approve` 结论文件", text)

    def test_led_r6_checker_exception(self):
        self.assertIn("checker 出具、`reviewer` 身份字段（`<ws>-checker`）可核且 `head` 可核的 `approve` 结论文件", _role("led.md"))

    def test_orchestrator_additive_and_simple_only_identity(self):
        text = _role("orchestrator.md")
        self.assertIn("simple 模式 checker 的 `approve` 结论文件", text)
        self.assertIn("simple 模式 led 自审**不算独立结论**", text)
        self.assertIn("**仅 simple checker 结论**须只读核验独立审查者身份字段（`reviewer`）", text)
        self.assertIn("三角色模式不增身份字段要求", text)
        self.assertIn("缺字段 / 不符 / 判不准即逐次", text)

    def test_led_standby_no_ack(self):
        self.assertIn("不回执、不数齐、不等待、不轮询", _role("led.md"))

    def test_checker_result_is_one_way_notify(self):
        self.assertIn("不产生 led 回执义务", _role("checker.md"))


class CheckerOptionBScopeGuardTest(unittest.TestCase):
    """R1 定案 B：三角色零改动，身份字段核验仅作用 simple checker；§2 措辞消歧义。"""

    def test_reviewer_doc_has_no_new_identity_field_requirement(self):
        text = _role("reviewer.md")
        self.assertNotIn("reviewer: <ws>-reviewer", text)
        self.assertIn("checker 独立成文", text)

    def test_orchestrator_preserves_three_role_head_baseline(self):
        self.assertIn("保持既有 head / 结论文件判据", _role("orchestrator.md"))

    def test_simple_contract_row_disambiguated(self):
        self.assertIn("三角色审查结论回流", _role("CONTRACT-simple.md"))


class CheckerAutonomyMandatoryGuardTest(unittest.TestCase):
    """自主运行模式 + checker 已知在线 → 每票必提请 checker 复核（覆盖 R1 默认自审）。"""

    def test_simple_contract_mandates_checker_when_online(self):
        text = _role("CONTRACT-simple.md")
        self.assertIn("自主运行模式下的强制复核", text)
        self.assertIn("checker 已知在线", text)
        self.assertIn("每票必须", text)
        self.assertIn("不得以自审结论交付或请求常设合并", text)

    def test_online_detection_is_standby_not_probing(self):
        text = _role("CONTRACT-simple.md")
        self.assertIn("standby", text)
        self.assertIn("视为离线", text)
        self.assertIn("视为已离线", text)

    def test_led_mandates_checker_when_online(self):
        text = _role("led.md")
        self.assertIn("自主运行模式强制复核", text)
        self.assertIn("每票必提请 checker 复核", text)
        self.assertIn("不得以自审结论交付或请求常设合并", text)

    def test_contract_autonomy_points_to_simple_rule(self):
        text = _role("CONTRACT.md")
        self.assertIn("checker 已知在线时每票必提请按票复核", text)
        self.assertIn("`CONTRACT-simple.md` §4", text)


class CheckerVocabularyGuardTest(unittest.TestCase):
    """AC9/D8: 分发、身份、压缩、治理词表一致；SIMPLE_PEER 不动。"""

    def test_install_role_docs_include_checker(self):
        import re

        install = _read(REPO / "install.sh")
        m = re.search(r'^ROLE_DOCS=\(([^)]*)\)', install, re.M)
        self.assertIsNotNone(m)
        self.assertIn('"checker"', m.group(1))

    def test_push_contract_roles_include_checker(self):
        from coherd.push import CONTRACT_ROLES

        self.assertIn("checker", CONTRACT_ROLES)

    def test_push_simple_peer_excludes_checker(self):
        from coherd.push import SIMPLE_PEER

        self.assertEqual(SIMPLE_PEER, {"led": "dev", "dev": "led"})

    def test_compact_role_words_include_checker(self):
        from coherd.compact import ROLE_WORDS

        self.assertIn("checker", ROLE_WORDS)

    def test_governance_extension_roles_include_checker(self):
        self.assertIn('"checker"', _read(REPO / "extensions" / "coherd-governance.ts"))

    def test_governance_doc_enum_includes_checker(self):
        self.assertIn("dev, checker}", _read(GOVERNANCE_DOC))

    def test_roles_dir_subset_contract_roles(self):
        from coherd.push import CONTRACT_ROLES

        # tick.md 为 canonical 通用骨架平铺文档，非角色文档（issue #45 AC5）
        doc_roles = {
            p.stem
            for p in ROLES.glob("*.md")
            if not p.stem.startswith("CONTRACT") and p.stem != "tick"
        }
        self.assertTrue(doc_roles.issubset(CONTRACT_ROLES))


class CheckerReverseInjectionGuardTest(unittest.TestCase):
    """反向注入：删约束副本后真实守卫必须转红（副本落 TMPDIR / session tmp）。"""

    def _mutated_root(self, rel_path: str, needle: str) -> Path:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        for rel in ("roles", "skills", "src", "extensions", "docs", "bin", "install.sh"):
            src = REPO / rel
            dst = root / rel
            if src.is_dir():
                shutil.copytree(src, dst)
            else:
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
        target = root / rel_path
        text = _read(target)
        self.assertIn(needle, text)
        target.write_text(text.replace(needle, ""), encoding="utf-8")
        return root

    def _guard_must_fail(self, root: Path, test_cls: type, method: str) -> None:
        mod = sys.modules[__name__]
        with (
            mock.patch.object(mod, "REPO", root),
            mock.patch.object(mod, "ROLES", root / "roles"),
            mock.patch.object(mod, "SKILL", root / "skills" / "coherd" / "SKILL.md"),
        ):
            case = test_cls(method)
            case.setUp()
            with self.assertRaises(AssertionError):
                getattr(case, method)()

    def test_removing_verdict_head_fails_guard(self):
        root = self._mutated_root("roles/checker.md", "`reviewer: <ws>-checker`")
        self._guard_must_fail(root, CheckerRoleDocGuardTest, "test_verdict_frontmatter_identity_and_head")

    def test_removing_standby_from_skill_fails_guard(self):
        root = self._mutated_root("skills/coherd/SKILL.md", 'coherd notify <slug>-led "standby"')
        self._guard_must_fail(root, CheckerLoaderGuardTest, "test_active_standby_to_led")

    def test_removing_default_offline_fails_guard(self):
        root = self._mutated_root("roles/checker.md", "默认离线")
        self._guard_must_fail(root, CheckerOfflineDefaultGuardTest, "test_default_offline_declared")

    def test_removing_checker_from_install_fails_guard(self):
        root = self._mutated_root("install.sh", '"checker"')
        self._guard_must_fail(root, CheckerVocabularyGuardTest, "test_install_role_docs_include_checker")

    def test_removing_led_downgrade_fails_guard(self):
        root = self._mutated_root("roles/led.md", "不自改、不重试、不卡死")
        self._guard_must_fail(root, CheckerMutualAwarenessGuardTest, "test_led_request_wait_and_downgrade")

    def test_removing_simple_identity_from_orchestrator_fails_guard(self):
        root = self._mutated_root("roles/orchestrator.md", "**仅 simple checker 结论**须只读核验独立审查者身份字段（`reviewer`）")
        self._guard_must_fail(root, CheckerDelegationEffectGuardTest, "test_orchestrator_additive_and_simple_only_identity")

    def test_removing_autonomy_mandate_from_simple_contract_fails_guard(self):
        root = self._mutated_root("roles/CONTRACT-simple.md", "不得以自审结论交付或请求常设合并")
        self._guard_must_fail(
            root,
            CheckerAutonomyMandatoryGuardTest,
            "test_simple_contract_mandates_checker_when_online",
        )

    def test_removing_autonomy_mandate_from_led_fails_guard(self):
        root = self._mutated_root("roles/led.md", "每票必提请 checker 复核")
        self._guard_must_fail(
            root,
            CheckerAutonomyMandatoryGuardTest,
            "test_led_mandates_checker_when_online",
        )

    def test_removing_autonomy_pointer_from_contract_fails_guard(self):
        root = self._mutated_root("roles/CONTRACT.md", "checker 已知在线时每票必提请按票复核")
        self._guard_must_fail(
            root,
            CheckerAutonomyMandatoryGuardTest,
            "test_contract_autonomy_points_to_simple_rule",
        )


if __name__ == "__main__":
    unittest.main()
