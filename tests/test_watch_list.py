"""watch-list 数据化与只读查看页单测（AC1-AC13）。

测试密闭：HOME 用 tempdir + patch Path.home，绝不碰真实 watch 数据 / 缓存；
宿主 herdr 环境在 setUpModule 摘净、tearDownModule 还原（有/无宿主 env 两态同绿）。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from typer.testing import CliRunner

from coherd import cli as C
from coherd import watch_list as W

REPO = Path(__file__).resolve().parent.parent
HERMETIC_KEYS = (
    "HERDR_WORKSPACE_ID",
    "HERDR_PANE_ID",
    "HERDR_SOCKET_PATH",
    "HERDR_AGENT_NAME",
    "COHERD_ROLE",
)
_host_env: dict[str, str | None] = {}


def setUpModule():
    _host_env.update({k: os.environ.get(k) for k in HERMETIC_KEYS})
    for key in HERMETIC_KEYS:
        os.environ.pop(key, None)


def tearDownModule():
    for key, value in _host_env.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value


def sample_data() -> dict:
    return {
        "schema_version": 2,
        "meta": {
            "slug": "owner__repo",
            "source": "git@github.com:Owner/Repo.git",
            "updated_at": "2026-12-20T00:00:00Z",
            "baseline_commit": "abc1234",
            "ws": "wfa",
            "owner_machine": "devbox",
            "notes": "备注 <b>粗体</b>",
            "cooldown": {"wfa-coordinator": "2026-12-19T00:00:00Z"},
        },
        "items": [
            {
                "refs": ["issue:301", "pr:329"],
                "type": "issue/PR",
                "state": "OPEN",
                "section": "active",
                "url": "https://github.com/owner/repo/pull/329",
                "last_fact": '<img src=x onerror=alert(1)> 结束 </script>',
                "next": "see http://example.test/next",
                "source": "gh issue list",
                "last_verified_at": "2026-12-20T00:00:00Z",
            },
            {
                "refs": ["issue:302"],
                "type": "issue",
                "state": "OPEN",
                "section": "waiting",
                "url": "javascript:alert(1)",
                "last_fact": "等前置",
                "next": "",
                "source": "gh issue list",
                "last_verified_at": "2026-12-10T00:00:00Z",
            },
            {
                "refs": ["local:refresh"],
                "type": "生产刷新",
                "state": "done",
                "section": "done",
                "url": "data:text/html,x",
                "last_fact": "完成",
                "next": "",
                "source": "catalog",
                "last_verified_at": "2026-12-19T00:00:00Z",
            },
        ],
        "relations": [
            {
                "from": "issue:302",
                "to": "issue:301",
                "kind": "depends_on",
                "source": "issue body: blocked by #301",
                "last_verified_at": "2026-12-20T00:00:00Z",
            },
            {
                "from": "pr:329",
                "to": "issue:301",
                "kind": "implements",
                "source": "PR body: closes #301",
                "last_verified_at": "2026-12-20T00:00:00Z",
            },
            {
                "from": "issue:301",
                "to": "pr:329",
                "kind": "depends_on",
                "source": "comment: depends on PR #329",
                "last_verified_at": "2026-12-20T00:00:00Z",
            },
            {
                "from": "issue:302",
                "to": "issue:999",
                "kind": "depends_on",
                "source": "comment: depends on #999",
                "last_verified_at": "2026-12-20T00:00:00Z",
            },
            {
                "from": "issue:301",
                "to": "pr:329",
                "kind": "depends_on",
                "source": "duplicate edge",
                "last_verified_at": "2026-12-20T00:00:00Z",
            },
        ],
        "queue": [
            {
                "key": "t1",
                "ref": "issue:301",
                "state": "active",
                "ws": "wfa",
                "mode": "tri",
                "machine": "devbox",
                "tracker": "wfa-20261220000000-01",
                "note": "",
                "updated_at": "2026-12-20T00:00:00Z",
            },
            {
                "key": "t2",
                "ref": "pr:329",
                "state": "queued",
                "ws": "wfa",
                "mode": "simple",
                "machine": "devbox",
                "updated_at": "2026-12-20T00:00:00Z",
            },
            {
                "key": "t3",
                "ref": "issue:302",
                "state": "blocked",
                "ws": "wfb",
                "mode": "tri",
                "machine": "box2",
                "note": "等外部输入",
                "updated_at": "2026-12-20T00:00:00Z",
            },
        ],
        "actions": [
            {
                "at": "2026-12-20T00:00:00Z",
                "action": "merge",
                "ref": "pr:329",
                "basis": "独立审查通过且 CI 同 SHA",
                "sha": "abc1234",
                "verdict_path": "/tmp/verdict.md",
                "ci_run": "ci:1",
            },
            {
                "at": "2026-12-20T00:00:00Z",
                "action": "close",
                "ref": "issue:301",
                "basis": "关联 PR 已合并",
                "sha": "",
                "verdict_path": "",
                "ci_run": "",
            },
            {
                "at": "2026-12-20T00:00:00Z",
                "action": "rerun",
                "ref": "pr:329",
                "basis": "重跑本仓门禁",
                "sha": "abc1234",
                "verdict_path": "",
                "ci_run": "ci:2",
            },
        ],
    }


def write_json(path: Path, data: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def init_repo(path: Path, remote: str | None) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(path)], check=True, capture_output=True)
    if remote:
        subprocess.run(
            ["git", "-C", str(path), "remote", "add", "origin", remote],
            check=True,
            capture_output=True,
        )
    return path


class HomeMixin:
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        patcher = mock.patch.object(Path, "home", return_value=self.home)
        patcher.start()
        self.addCleanup(patcher.stop)

    def canonical(self, slug: str = "owner__repo") -> Path:
        return W.data_path(slug)

    def cwd_repo(self) -> Path:
        """供 CLI 缺省 --slug 派生用的临时仓库（remote → owner__repo）。"""
        return init_repo(self.home / "repo", "git@github.com:Owner/Repo.git")


class HermeticEnvTest(unittest.TestCase):
    """AC13: 宿主 herdr env 不得泄漏进测试进程（摘掉隔离即红）。"""

    def test_host_herdr_env_not_inherited(self):
        self.assertEqual([], [k for k in HERMETIC_KEYS if k in os.environ])


class DeriveSlugTest(HomeMixin, unittest.TestCase):
    """AC8: 规范夹具全集 + 碰撞读 meta.source。"""

    def test_scp_remote(self):
        repo = init_repo(self.home / "repo1", "git@github.com:Owner/Repo.git")
        self.assertEqual("owner__repo", W.derive_slug(repo))

    def test_https_remote(self):
        repo = init_repo(self.home / "repo2", "https://github.com/Owner/Repo.git")
        self.assertEqual("owner__repo", W.derive_slug(repo))

    def test_ssh_subgroup_remote(self):
        repo = init_repo(
            self.home / "repo3", "ssh://git@gitlab.example.com/group/sub/Repo.git"
        )
        self.assertEqual("sub__repo", W.derive_slug(repo))

    def test_local_path_remote(self):
        repo = init_repo(self.home / "repo4", "/srv/git/Team/Repo.git")
        self.assertEqual("team__repo", W.derive_slug(repo))

    def test_no_remote_uses_dir_name(self):
        repo = init_repo(self.home / "My App", None)
        self.assertEqual("my-app", W.derive_slug(repo))

    def test_non_git_dir_prefixed(self):
        repo = self.home / "Notes"
        repo.mkdir()
        self.assertEqual("nogit-notes", W.derive_slug(repo))

    def test_collision_uses_meta_source_and_short_hash(self):
        init_repo(self.home / "a", "git@github.com:Owner/Repo.git")
        write_json(
            self.canonical(),
            {"meta": {"source": "git@github.com:Owner/Repo.git"}},
        )
        repo = init_repo(self.home / "b", "https://github.com/Owner/Repo.git")
        expected = "owner__repo-" + hashlib.sha256(
            b"https://github.com/Owner/Repo.git"
        ).hexdigest()[:8]
        self.assertEqual(expected, W.derive_slug(repo))

    def test_same_source_is_not_collision(self):
        source = "git@github.com:Owner/Repo.git"
        init_repo(self.home / "a", source)
        write_json(self.canonical(), {"meta": {"source": source}})
        self.assertEqual("owner__repo", W.derive_slug(self.home / "a"))

    def test_malformed_remote_does_not_raise_bare_valueerror(self):
        repo = init_repo(self.home / "bad", "http://[bad")
        with self.assertRaises(W.WatchListError) as ctx:
            W.derive_slug(repo)
        self.assertIn("畸形", str(ctx.exception))


class LoadTest(HomeMixin, unittest.TestCase):
    """AC2 / AC3: 缺失、损坏、版本不符、结构不合规均清晰报错。"""

    def test_load_valid(self):
        path = write_json(self.home / "candidate.json", sample_data())
        self.assertEqual(2, W.load_watch_list(path)["schema_version"])

    def test_missing_file_has_clear_error_without_fallback(self):
        with self.assertRaises(W.WatchListError) as ctx:
            W.load_watch_list(self.canonical())
        self.assertIn("数据文件不存在", str(ctx.exception))
        self.assertIn("不回退", str(ctx.exception))

    def test_broken_json_has_clear_error(self):
        path = self.home / "bad.json"
        path.write_text("{not json", encoding="utf-8")
        with self.assertRaises(W.WatchListError) as ctx:
            W.load_watch_list(path)
        self.assertIn("JSON 损坏", str(ctx.exception))

    def test_wrong_schema_version_has_clear_error(self):
        data = sample_data()
        data["schema_version"] = 3
        with self.assertRaises(W.WatchListError) as ctx:
            W.load_watch_list(write_json(self.home / "v3.json", data))
        self.assertIn("schema_version", str(ctx.exception))

    def test_v1_file_reports_version_mismatch_no_dual_read(self):
        # AC8: v1 旧数据明确报版本不符（不做 v1 双读）
        data = sample_data()
        data["schema_version"] = 1
        with self.assertRaises(W.WatchListError) as ctx:
            W.load_watch_list(write_json(self.home / "v1.json", data))
        self.assertIn("schema_version", str(ctx.exception))
        self.assertIn("需 2", str(ctx.exception))
        self.assertIn("不做 v1 双读", str(ctx.exception))
        # v1 报错加迁移指路（文档 + migrate 命令）
        self.assertIn("orchestrator.md", str(ctx.exception))
        self.assertIn("watch-list migrate", str(ctx.exception))

    def test_missing_field_has_clear_error(self):
        data = sample_data()
        del data["items"][0]["refs"]
        with self.assertRaises(W.WatchListError) as ctx:
            W.load_watch_list(write_json(self.home / "nofield.json", data))
        self.assertIn("refs[]", str(ctx.exception))

    def test_bad_kind_has_clear_error(self):
        data = sample_data()
        data["relations"][0]["kind"] = "related"
        with self.assertRaises(W.WatchListError) as ctx:
            W.load_watch_list(write_json(self.home / "kind.json", data))
        self.assertIn("kind", str(ctx.exception))

    def test_missing_meta_key_has_clear_error_with_location(self):
        data = sample_data()
        del data["meta"]["notes"]
        with self.assertRaises(W.WatchListError) as ctx:
            W.load_watch_list(write_json(self.home / "no-notes.json", data))
        self.assertIn("meta.notes", str(ctx.exception))

    def test_missing_item_field_has_clear_error_with_location(self):
        data = sample_data()
        del data["items"][0]["state"]
        with self.assertRaises(W.WatchListError) as ctx:
            W.load_watch_list(write_json(self.home / "no-state.json", data))
        self.assertIn("items[0]", str(ctx.exception))
        self.assertIn("state", str(ctx.exception))

    def test_invalid_item_ref_has_clear_error(self):
        data = sample_data()
        data["items"][0]["refs"][0] = "issue:abc"
        with self.assertRaises(W.WatchListError) as ctx:
            W.load_watch_list(write_json(self.home / "bad-ref.json", data))
        self.assertIn("refs", str(ctx.exception))

    def test_invalid_relation_endpoint_has_clear_error(self):
        data = sample_data()
        data["relations"][0]["to"] = "not-a-ref"
        with self.assertRaises(W.WatchListError) as ctx:
            W.load_watch_list(write_json(self.home / "bad-to.json", data))
        self.assertIn("relations[0]", str(ctx.exception))
        self.assertIn("to", str(ctx.exception))


class QueueValidationTest(HomeMixin, unittest.TestCase):
    """AC6 / AC7 / AC9: queue[] v2 校验（必填/枚举/ref/不变量）。"""

    def _load(self, data: dict):
        return W.load_watch_list(write_json(self.home / "q.json", data))

    def _assert_err(self, data: dict, needle: str):
        with self.assertRaises(W.WatchListError) as ctx:
            self._load(data)
        self.assertIn(needle, str(ctx.exception))
        return str(ctx.exception)

    def test_missing_top_level_queue_or_actions_is_error(self):
        for key in ("queue", "actions", "meta", "items", "relations"):
            data = sample_data()
            del data[key]
            self._assert_err(data, f"缺 {key}")

    def test_queue_required_fields(self):
        for field in ("key", "ref", "state", "ws", "mode", "machine", "updated_at"):
            data = sample_data()
            del data["queue"][0][field]
            msg = self._assert_err(data, field)
            self.assertIn("queue[0]", msg)

    def test_queue_empty_list_is_legal(self):
        data = sample_data()
        data["queue"] = []
        self.assertEqual([], self._load(data)["queue"])

    def test_queue_state_enum(self):
        data = sample_data()
        data["queue"][0]["state"] = "running"
        self._assert_err(data, "state")

    def test_queue_mode_enum(self):
        data = sample_data()
        data["queue"][0]["mode"] = "both"
        self._assert_err(data, "mode")

    def test_queue_invalid_ref(self):
        data = sample_data()
        data["queue"][0]["ref"] = "not-a-ref"
        self._assert_err(data, "ref")

    def test_blocked_requires_non_empty_note(self):
        for note in (None, "", "   "):
            data = sample_data()
            if note is None:
                del data["queue"][2]["note"]
            else:
                data["queue"][2]["note"] = note
            self._assert_err(data, "blocked")

    def test_same_ws_two_active_is_error(self):
        data = sample_data()
        extra = dict(data["queue"][0])
        extra["key"] = "t1b"
        data["queue"].append(extra)
        msg = self._assert_err(data, "active")
        self.assertIn("wfa", msg)

    def test_different_ws_two_active_is_legal(self):
        data = sample_data()
        extra = dict(data["queue"][0])
        extra["key"] = "t1b"
        extra["ws"] = "wfb"
        data["queue"].append(extra)
        self.assertEqual(4, len(self._load(data)["queue"]))

    def test_cross_machine_same_ws_two_active_is_legal(self):
        # 双机 (machine, ws) 两轴互不误伤
        data = sample_data()
        extra = dict(data["queue"][0])
        extra["key"] = "t1b"
        extra["machine"] = "box2"
        data["queue"].append(extra)
        self.assertEqual(4, len(self._load(data)["queue"]))

    def test_missing_machine_is_error(self):
        data = sample_data()
        del data["queue"][0]["machine"]
        self._assert_err(data, "machine")


class QueueLineTest(HomeMixin, unittest.TestCase):
    """FR1 / AC1–AC3: 可选 line 一等命名空间与 (machine, ws, line) 隔离单元不变量。"""

    def _load(self, data: dict):
        return W.load_watch_list(write_json(self.home / "q-line.json", data))

    def _assert_err(self, data: dict, needle: str):
        with self.assertRaises(W.WatchListError) as ctx:
            self._load(data)
        self.assertIn(needle, str(ctx.exception))
        return str(ctx.exception)

    def _second_active(self, data: dict, **overrides):
        extra = dict(data["queue"][0])
        extra.update({"key": "t1b", "ref": "issue:302"})
        extra.update(overrides)
        data["queue"].append(extra)
        return data

    def test_same_ws_two_lines_active_is_legal(self):
        data = self._second_active(sample_data(), line="led")
        data["queue"][0]["line"] = "coord"
        self.assertEqual(4, len(self._load(data)["queue"]))

    def test_same_line_two_active_is_error(self):
        data = self._second_active(sample_data(), line="coord")
        data["queue"][0]["line"] = "coord"
        msg = self._assert_err(data, "隔离单元")
        self.assertIn("coord", msg)

    def test_same_ws_two_active_missing_line_is_error(self):
        data = self._second_active(sample_data(), line="led")
        msg = self._assert_err(data, "隔离单元")
        self.assertIn("wfa", msg)

    def test_legacy_without_line_is_legal(self):
        data = sample_data()
        loaded = self._load(data)
        self.assertNotIn("line", loaded["queue"][0])
        summary = W.load_summary(write_json(self.home / "q-line.json", data))
        self.assertEqual("ok", summary["status"])
        self.assertIn("line", W.LOAD_TRIM_FIELDS)
        self.assertNotIn("line", summary["queue"][0])

    def test_invalid_line_rejected(self):
        for bad in ("", "ABC", "a/b", "a b", 123):
            data = sample_data()
            data["queue"][0]["line"] = bad
            self._assert_err(data, "line")

    def test_meta_owner_machine_required(self):
        for bad in (None, "", "   ", 123):
            data = sample_data()
            if bad is None:
                del data["meta"]["owner_machine"]
            else:
                data["meta"]["owner_machine"] = bad
            self._assert_err(data, "owner_machine")

    def test_optional_tracker_and_note_must_be_strings(self):
        data = sample_data()
        data["queue"][0]["tracker"] = 123
        self._assert_err(data, "tracker")
        data = sample_data()
        data["queue"][0]["note"] = ["x"]
        self._assert_err(data, "note")


class ActionsValidationTest(HomeMixin, unittest.TestCase):
    """AC6 / AC7: actions[] 基础字段 + 按动作类型条件必填 + sha 格式。"""

    def _load(self, data: dict):
        return W.load_watch_list(write_json(self.home / "a.json", data))

    def _assert_err(self, data: dict, needle: str):
        with self.assertRaises(W.WatchListError) as ctx:
            self._load(data)
        self.assertIn(needle, str(ctx.exception))
        return str(ctx.exception)

    def test_three_action_types_legal(self):
        self.assertEqual(3, len(self._load(sample_data())["actions"]))

    def test_base_fields_required(self):
        for field in ("at", "action", "ref", "basis"):
            data = sample_data()
            del data["actions"][0][field]
            msg = self._assert_err(data, field)
            self.assertIn("actions[0]", msg)

    def test_action_enum(self):
        data = sample_data()
        data["actions"][0]["action"] = "push"
        self._assert_err(data, "action")

    def test_action_ref_invalid(self):
        data = sample_data()
        data["actions"][0]["ref"] = "bogus"
        self._assert_err(data, "ref")

    def test_merge_requires_sha_verdict_ci(self):
        for field in ("sha", "verdict_path", "ci_run"):
            data = sample_data()
            del data["actions"][0][field]
            msg = self._assert_err(data, "merge")
            self.assertIn(field, msg)

    def test_rerun_requires_sha_and_ci_verdict_optional(self):
        for field in ("sha", "ci_run"):
            data = sample_data()
            del data["actions"][2][field]
            msg = self._assert_err(data, "rerun")
            self.assertIn(field, msg)
        data = sample_data()
        del data["actions"][2]["verdict_path"]
        self.assertEqual(3, len(self._load(data)["actions"]))

    def test_close_base_fields_only_legal(self):
        data = sample_data()
        data["actions"][1] = {
            "at": "2026-12-20T00:00:00Z",
            "action": "close",
            "ref": "issue:301",
            "basis": "已修",
        }
        self.assertEqual(3, len(self._load(data)["actions"]))

    def test_sha_format_when_non_empty(self):
        for bad in ("abc", "zzzzzzz", "a" * 41, "abc 1234"):
            data = sample_data()
            data["actions"][0]["sha"] = bad
            self._assert_err(data, "sha")
        data = sample_data()
        data["actions"][0]["sha"] = "A" * 40
        self.assertEqual(3, len(self._load(data)["actions"]))

    def test_close_empty_sha_legal_but_invalid_nonempty_sha_error(self):
        data = sample_data()
        data["actions"][1]["sha"] = "bad"
        self._assert_err(data, "sha")
        data = sample_data()
        data["actions"][1]["sha"] = "abc1234"
        self.assertEqual(3, len(self._load(data)["actions"]))

    def test_actions_empty_list_is_legal(self):
        data = sample_data()
        data["actions"] = []
        self.assertEqual([], self._load(data)["actions"])



class RenderTest(unittest.TestCase):
    """AC4 / AC5 / AC6: 安全、链接协议、关系三呈现、图按 ref。"""

    def setUp(self):
        self.data = sample_data()
        self.html = W.render_html(self.data, "2026-12-21T00:00:00Z")

    def _deps(self):
        return set(
            re.findall(
                r'<span class="verb">([^<]+)</span> <span class="ref">([^<]+)</span>',
                self.html,
            )
        )

    def _style(self) -> str:
        return re.search(r"<style>(.*?)</style>", self.html, re.S).group(1)

    def test_no_script_and_no_external_resource(self):
        self.assertNotIn("<script", self.html)
        self.assertNotIn("<img", self.html)
        self.assertNotIn("<img src", self.html)
        self.assertNotIn("</script>", self.html)
        self.assertNotIn("@import", self.html)

    def test_metadata_and_three_sections(self):
        for text in (
            "页面生成时间",
            "更新时间",
            "基线提交",
            "当前集群",
            "活跃待办 (Active)",
            "等待项 (Waiting)",
            "近期已完成 (Done)",
        ):
            self.assertIn(text, self.html)

    def test_escaped_text_everywhere(self):
        self.assertIn("&lt;img src=x onerror=alert(1)&gt;", self.html)
        self.assertIn("&lt;/script&gt;", self.html)
        self.assertIn("&lt;b&gt;", self.html)

    def test_only_item_url_http_becomes_link_with_rel(self):
        self.assertIn('href="https://github.com/owner/repo/pull/329"', self.html)
        self.assertIn('rel="noopener noreferrer"', self.html)

    def test_non_http_url_not_clickable(self):
        self.assertNotIn("javascript:alert(1)</a>", self.html)
        self.assertNotIn('href="javascript:', self.html)
        self.assertNotIn('href="data:', self.html)

    def test_free_text_and_refs_not_linkified(self):
        self.assertNotIn('href="http://example.test/next"', self.html)
        self.assertEqual(1, self.html.count("href="))

    def test_inline_relation_semantics(self):
        for pair in (
            ("阻塞于", "issue:301"),
            ("阻塞", "issue:302"),
            ("实现", "issue:301"),
            ("被实现", "pr:329"),
        ):
            self.assertIn(pair, self._deps())

    def test_relation_table_contains_facts(self):
        for text in ("关系表", "depends_on", "implements", "issue body: blocked by #301", "issue:999"):
            self.assertIn(text, self.html)

    def test_graph_nodes_by_ref_not_item(self):
        self.assertIn("分层依赖图", self.html)
        self.assertIn("<svg", self.html)
        for ref in ("issue:301", "pr:329", "issue:302", "issue:999"):
            self.assertIn(f">{ref}</text>", self.html)
        self.assertIn("stroke-dasharray", self.html)  # 幽灵虚线

    def test_graph_no_self_loop_and_deduped_edges(self):
        edges = re.findall(
            r'<path d="([^"]+)" class="edge ([a-z_]+)( back)?"', self.html
        )
        self.assertEqual(4, len(edges))  # 去重后 4 条边全在图里
        self.assertEqual(1, sum(1 for _, _, back in edges if back))  # 回边虚线保留
        for d, _, _ in edges:
            start = re.match(r"M ([\d.-]+) ([\d.-]+)", d)
            end = re.search(r"L ([\d.-]+) ([\d.-]+)$", d)
            self.assertTrue(start and end, "边路径必须是可绘制折线")
            self.assertNotEqual(start.groups(), end.groups(), "同 item 内 ref 边被压成自环")
        rows = re.findall(r'<tr><td class="ref">', self.html)
        self.assertEqual(4, len(rows))  # 5 条输入边去重后 4 行

    def test_cycle_and_ghost_do_not_hide_facts(self):
        self.assertIn(("阻塞", "issue:302"), self._deps())
        self.assertIn("issue:999", self.html)
        self.assertIn("幽灵端点", self.html)

    def test_stale_marks(self):
        self.assertIn("陈旧（超过 7 天未核验）", self.html)

    def test_malformed_url_is_plain_text_not_link(self):
        data = sample_data()
        data["items"][0]["url"] = "http://[bad"
        rendered = W.render_html(data, "2026-12-21T00:00:00Z")
        self.assertNotIn("<a ", rendered)
        self.assertIn("http://[bad", rendered)

    def test_ac1_tally_counts_match_data(self):
        for section in W.SECTIONS:
            count = len([i for i in self.data["items"] if i["section"] == section])
            self.assertIn(f'<span class="num">{count}</span>', self.html)
        self.assertIn("关系边 4", self.html)  # 5 条输入边去重后 4
        self.assertIn("2026-12-21T00:00:00Z", self.html)
        self.assertIn("2026-12-20T00:00:00Z", self.html)

    def test_ac2_all_meta_fields_labelled(self):
        for label, value in (
            ("页面生成时间", "2026-12-21T00:00:00Z"),
            ("仓库标识", "owner__repo"),
            ("来源", "git@github.com:Owner/Repo.git"),
            ("更新时间", "2026-12-20T00:00:00Z"),
            ("基线提交", "abc1234"),
            ("当前集群", "wfa"),
            ("备注", "备注 &lt;b&gt;粗体&lt;/b&gt;"),
            ("提醒冷却", "cooldown"),
        ):
            self.assertIn(f"<dt>{label}</dt>", self.html)
            if value != "cooldown":
                self.assertIn(f"<dd>{value}</dd>", self.html)

    def test_ac3_entry_fields_badges_and_empty_state(self):
        for text in (
            '<p class="refs">issue:301 / pr:329</p>',
            '<span class="badge badge-type">issue/PR</span>',
            '<span class="badge badge-state">OPEN</span>',
            "<dt>最后事实</dt>",
            "<dt>下一步/触发</dt>",
            "<dt>来源</dt>",
            "<dt>最后核验时间</dt>",
            '<ul class="deps">',
            '<span class="badge badge-stale">陈旧（超过 7 天未核验）</span>',
        ):
            self.assertIn(text, self.html)
        empty = W.render_html({**self.data, "items": [], "relations": []}, "2026-12-21T00:00:00Z")
        self.assertEqual(3, empty.count("本区暂无条目"))

    def test_ac4_relation_table_columns_and_kind_badges(self):
        for col in ("from", "kind", "to", "source", "last_verified_at"):
            self.assertIn(f"<th>{col}</th>", self.html)
        self.assertIn('<span class="kind kind-depends_on">depends_on</span>', self.html)
        self.assertIn('<span class="kind kind-implements">implements</span>', self.html)
        self.assertIn('<div class="table-wrap">', self.html)

    def test_ac5_graph_legend_and_ghost_node(self):
        for text in ('<i class="dep"></i>依赖', '<i class="impl"></i>实现', '<i class="ghost"></i>幽灵端点'):
            self.assertIn(text, self.html)
        self.assertIn('class="node ghost"', self.html)
        self.assertIn('class="edge depends_on"', self.html)
        self.assertIn('id="arrow-implements"', self.html)

    def test_ac6_tokens_not_scattered(self):
        style = self._style()
        self.assertIn(":root{", style)
        root_end = style.index("}")
        root, rest = style[:root_end], style[root_end + 1 :]
        self.assertIn("--paper:", root)
        self.assertIn("--accent:", root)
        self.assertEqual([], re.findall(r"#[0-9a-fA-F]{3,8}", rest))

    def test_ac7_states_and_no_slop_tells(self):
        style = self._style()
        for rule in ("a:hover", "a:focus-visible", "a:disabled"):
            self.assertIn(rule, style)
        for tell in ("box-shadow", "gradient", "backdrop-filter"):
            self.assertNotIn(tell, style)
        self.assertEqual([], re.findall(r"<(?:script|link|img|iframe)\b", self.html))

    def test_ac8_responsive_and_scroll_containers(self):
        style = self._style()
        self.assertIn("@media (max-width:760px)", style)
        self.assertIn(".table-wrap{overflow-x:auto}", style)
        self.assertIn(".graph-wrap{overflow-x:auto", style)


class AtomicWriteTest(HomeMixin, unittest.TestCase):
    """AC1 / AC6 / AC7: 缓存原子写、旧缓存不被覆盖、失败不留半写。"""

    def test_atomic_write_replaces_old_cache(self):
        target = self.home / "cache" / "owner__repo.html"
        target.parent.mkdir(parents=True)
        target.write_text("old", encoding="utf-8")
        W.atomic_write(target, "new")
        self.assertEqual("new", target.read_text(encoding="utf-8"))
        self.assertEqual([], [p.name for p in target.parent.glob("*.tmp")])

    def test_failed_write_keeps_old_cache(self):
        target = self.home / "cache" / "owner__repo.html"
        target.parent.mkdir(parents=True)
        target.write_text("old", encoding="utf-8")
        with mock.patch.object(W.os, "replace", side_effect=OSError("boom")):
            with self.assertRaises(OSError):
                W.atomic_write(target, "new")
        self.assertEqual("old", target.read_text(encoding="utf-8"))
        self.assertEqual([], [p.name for p in target.parent.glob(".*.tmp")])

    def test_generate_page_writes_cache_without_touching_data(self):
        data_file = write_json(self.canonical(), sample_data())
        before = data_file.read_bytes()
        with mock.patch.object(W, "try_open", return_value=False):
            target = W.generate_page("owner__repo", "2026-12-21T00:00:00Z")
        self.assertTrue(target.is_file())
        self.assertIn("<svg", target.read_text(encoding="utf-8"))
        self.assertEqual(before, data_file.read_bytes())

def v1_data() -> dict:
    data = sample_data()
    data["schema_version"] = 1
    del data["meta"]["owner_machine"]
    del data["queue"]
    del data["actions"]
    return data


class MigrateTest(HomeMixin, unittest.TestCase):
    """v1 → v2 机械迁移（保真/幂等/坏数据不动/先 .bak 后原子替换/写失败不替换）。"""

    def _v1_file(self, notes: str = "历史备注") -> Path:
        data = v1_data()
        data["meta"]["notes"] = notes
        return write_json(self.home / "watch-list.json", data)

    def test_v1_migrates_to_v2_preserving_fields(self):
        path = self._v1_file("旧备注内容")
        original = path.read_bytes()
        r = W.migrate_watch_list(path, "devbox")
        self.assertEqual("migrated", r["status"])
        migrated = W.load_watch_list(path)
        self.assertEqual(2, migrated["schema_version"])
        self.assertEqual("devbox", migrated["meta"]["owner_machine"])
        self.assertEqual([], migrated["queue"])
        self.assertEqual([], migrated["actions"])
        self.assertEqual("旧备注内容", migrated["meta"]["notes"])
        self.assertEqual(v1_data()["items"], migrated["items"])
        self.assertEqual(v1_data()["relations"], migrated["relations"])
        # 先备份 .bak, 内容 = 原文件字节
        bak = path.with_name(path.name + ".bak")
        self.assertTrue(bak.is_file())
        self.assertEqual(original, bak.read_bytes())
        self.assertNotEqual(original, path.read_bytes())

    def test_v2_is_idempotent_and_does_not_write(self):
        path = write_json(self.home / "watch-list.json", sample_data())
        before = path.read_bytes()
        r = W.migrate_watch_list(path, "devbox")
        self.assertEqual("already_v2", r["status"])
        self.assertEqual(before, path.read_bytes())
        self.assertFalse(path.with_name(path.name + ".bak").exists())

    def test_v3_and_bad_json_rejected_without_touching_file(self):
        path = self._v1_file()
        data = v1_data()
        data["schema_version"] = 3
        write_json(path, data)
        before = path.read_bytes()
        with self.assertRaises(W.WatchListError):
            W.migrate_watch_list(path, "devbox")
        self.assertEqual(before, path.read_bytes())
        self.assertFalse(path.with_name(path.name + ".bak").exists())

        bad = self.home / "bad.json"
        bad.write_text("{broken", encoding="utf-8")
        before_bad = bad.read_bytes()
        with self.assertRaises(W.WatchListError):
            W.migrate_watch_list(bad, "devbox")
        self.assertEqual(before_bad, bad.read_bytes())

    def test_invalid_v1_content_rejected_before_backup(self):
        data = v1_data()
        data["items"][0]["refs"] = ["issue:abc"]
        path = write_json(self.home / "watch-list.json", data)
        before = path.read_bytes()
        with self.assertRaises(W.WatchListError):
            W.migrate_watch_list(path, "devbox")
        self.assertEqual(before, path.read_bytes())
        self.assertFalse(path.with_name(path.name + ".bak").exists())

    def test_owner_machine_required_non_empty(self):
        path = self._v1_file()
        for bad in ("", "   "):
            with self.assertRaises(W.WatchListError) as ctx:
                W.migrate_watch_list(path, bad)
            self.assertIn("owner-machine", str(ctx.exception))
        self.assertEqual(1, json.loads(path.read_text(encoding="utf-8"))["schema_version"])

    def test_write_failure_keeps_original(self):
        path = self._v1_file()
        original = path.read_bytes()
        real = W.atomic_write
        calls: list[Path] = []

        def flaky(target, text):
            calls.append(Path(target))
            if Path(target) == path:
                raise OSError("disk full")
            real(target, text)

        with mock.patch.object(W, "atomic_write", side_effect=flaky):
            with self.assertRaises(W.WatchListError):
                W.migrate_watch_list(path, "devbox")
        self.assertEqual(original, path.read_bytes())
        # 备份先行: .bak 已落且等于原文件
        self.assertEqual(original, path.with_name(path.name + ".bak").read_bytes())
        # 顺序: 先 .bak 备份, 再对原路径原子替换(失败)
        self.assertEqual([path.with_name(path.name + ".bak"), path], calls)


class NotesWarnTest(HomeMixin, unittest.TestCase):
    """meta.notes > 2048 字符仅 stderr 一行 WARN, exit 0, 不写文件。"""

    def setUp(self):
        super().setUp()
        self.runner = CliRunner()

    def _check_file(self, notes: str):
        data = sample_data()
        data["meta"]["notes"] = notes
        path = write_json(self.home / "candidate.json", data)
        before = path.read_bytes()
        res = self.runner.invoke(C.app, ["watch-list", "check", "--file", str(path)])
        self.assertEqual(0, res.exit_code, res.output)
        self.assertEqual(before, path.read_bytes())
        return res

    def test_notes_2048_no_warn(self):
        res = self._check_file("x" * 2048)
        self.assertNotIn("WARN", res.output)

    def test_notes_2049_warns_without_blocking(self):
        res = self._check_file("x" * 2049)
        self.assertIn("WARN", res.output)
        self.assertIn("notes", res.output)
        self.assertIn("ok:", res.output)

    def test_notes_warn_via_slug_check(self):
        data = sample_data()
        data["meta"]["notes"] = "y" * 2049
        write_json(self.canonical(), data)
        res = self.runner.invoke(C.app, ["watch-list", "check", "--slug", "owner__repo"])
        self.assertEqual(0, res.exit_code, res.output)
        self.assertIn("WARN", res.output)
        self.assertIn("notes", res.output)

    def test_notes_score_warn_on_migrate(self):
        data = v1_data()
        data["meta"]["notes"] = "z" * 2049
        path = write_json(self.home / "watch-list.json", data)
        res = self.runner.invoke(
            C.app,
            ["watch-list", "migrate", "--file", str(path), "--owner-machine", "devbox"],
        )
        self.assertEqual(0, res.exit_code, res.output)
        self.assertIn("WARN", res.output)
        self.assertIn("notes", res.output)



class LoadSummaryTest(HomeMixin, unittest.TestCase):
    """FR7 / AC17-AC20: 启动只读摘要（四状态 + 摘要字段 + 零写盘 + 真 IO 异常抛出）。"""

    def _summary(self, path: Path, hostname: str = "devbox"):
        return W.load_summary(path, hostname=hostname)

    def test_ok_status_and_summary_fields(self):
        path = write_json(self.home / "watch-list.json", sample_data())
        r = self._summary(path, hostname="devbox")
        self.assertEqual("ok", r["status"])
        self.assertEqual(3, r["queue_count"])
        self.assertEqual("issue:301", r["next_ref"])
        self.assertEqual("devbox", r["owner_machine"])
        self.assertFalse(r["mirror"])
        self.assertIsNone(r["notes_warn"])
        self.assertIsNone(r["error"])
        # queue 精简字段（不载 items/relations 全量）
        self.assertEqual(3, len(r["queue"]))
        self.assertNotIn("items", r)
        self.assertNotIn("relations", r)
        for item in r["queue"]:
            self.assertTrue(set(item) <= set(W.LOAD_TRIM_FIELDS))
        data = sample_data()
        data["queue"][0]["line"] = "coord"
        path = write_json(self.home / "line-summary.json", data)
        self.assertEqual("coord", self._summary(path)["queue"][0]["line"])

    def test_mirror_true_when_hostname_differs(self):
        path = write_json(self.home / "watch-list.json", sample_data())
        r = self._summary(path, hostname="otherbox")
        self.assertTrue(r["mirror"])
        self.assertEqual("devbox", r["owner_machine"])

    def test_next_ref_skips_done(self):
        data = sample_data()
        data["queue"][0]["state"] = "done"
        data["queue"][1]["state"] = "queued"
        path = write_json(self.home / "watch-list.json", data)
        self.assertEqual("pr:329", self._summary(path)["next_ref"])

    def test_missing_status(self):
        r = self._summary(self.home / "absent.json")
        self.assertEqual("missing", r["status"])
        self.assertEqual(0, r["queue_count"])
        self.assertIsNone(r["next_ref"])
        self.assertIsNone(r["error"])

    def test_v1_status(self):
        path = write_json(self.home / "v1.json", v1_data())
        r = self._summary(path)
        self.assertEqual("v1", r["status"])
        self.assertEqual(0, r["queue_count"])
        self.assertIn("migrate", r["error"])
        self.assertIn("v1", r["error"])

    def test_invalid_bad_json_and_bad_v2(self):
        bad = self.home / "bad.json"
        bad.write_text("{broken", encoding="utf-8")
        r = self._summary(bad)
        self.assertEqual("invalid", r["status"])
        self.assertIn("JSON 损坏", r["error"])
        data = sample_data()
        del data["meta"]["owner_machine"]
        path = write_json(self.home / "no-owner.json", data)
        r2 = self._summary(path)
        self.assertEqual("invalid", r2["status"])
        self.assertIn("owner_machine", r2["error"])

    def test_notes_warn_in_summary(self):
        data = sample_data()
        data["meta"]["notes"] = "x" * 2049
        path = write_json(self.home / "notes.json", data)
        r = self._summary(path)
        self.assertEqual("ok", r["status"])
        self.assertIn("notes", r["notes_warn"])

    def test_load_is_zero_write(self):
        path = write_json(self.home / "watch-list.json", sample_data())
        sib = path.with_name("watch-list.json.bak")
        before = {str(q): q.read_bytes() for q in self.home.rglob("*") if q.is_file()}
        self._summary(path)
        self.assertEqual(before, {str(q): q.read_bytes() for q in self.home.rglob("*") if q.is_file()})
        self.assertFalse(sib.exists())
        self.assertFalse(W.cache_path("owner__repo").exists())

    def test_real_io_error_propagates(self):
        path = write_json(self.home / "watch-list.json", sample_data())
        with mock.patch.object(Path, "read_text", side_effect=OSError("io boom")):
            with self.assertRaises(OSError):
                self._summary(path)


class LoadSummaryCliTest(HomeMixin, unittest.TestCase):
    """AC17 / AC20: watch-list load CLI（文本首 token status= / --json / --slug / exit 0 / check 不变）。"""

    def setUp(self):
        super().setUp()
        self.runner = CliRunner()

    def _invoke(self, *args: str):
        return self.runner.invoke(C.app, ["watch-list", "load", *args])

    def test_text_first_token_status_and_zero_write(self):
        data = sample_data()
        data["meta"]["owner_machine"] = W._local_hostname()
        write_json(self.canonical(), data)
        before = self.canonical().read_bytes()
        res = self._invoke("--slug", "owner__repo")
        self.assertEqual(0, res.exit_code, res.output)
        self.assertTrue(res.output.split()[0] == "status=ok", res.output)
        self.assertIn("queue_count=3", res.output)
        self.assertIn("next_ref=issue:301", res.output)
        self.assertIn("mirror=false", res.output)
        self.assertIn("notes_warn=no", res.output)
        self.assertEqual(before, self.canonical().read_bytes())
        self.assertFalse(W.cache_path("owner__repo").exists())

    def test_json_mode_structure(self):
        data = sample_data()
        data["meta"]["owner_machine"] = W._local_hostname()
        write_json(self.canonical(), data)
        res = self._invoke("--slug", "owner__repo", "--json")
        self.assertEqual(0, res.exit_code, res.output)
        import json as _json

        obj = _json.loads(res.stdout.strip().splitlines()[0])
        self.assertEqual("ok", obj["status"])
        self.assertEqual(3, obj["queue_count"])
        self.assertEqual("issue:301", obj["next_ref"])
        self.assertFalse(obj["mirror"])
        self.assertIsNone(obj["notes_warn"])
        self.assertEqual(3, len(obj["queue"]))

    def test_missing_exit_zero(self):
        res = self._invoke("--slug", "owner__repo")
        self.assertEqual(0, res.exit_code, res.output)
        self.assertTrue(res.output.split()[0] == "status=missing", res.output)

    def test_v1_exit_zero_with_migrate_hint(self):
        write_json(self.canonical(), v1_data())
        before = self.canonical().read_bytes()
        res = self._invoke("--slug", "owner__repo")
        self.assertEqual(0, res.exit_code, res.output)
        self.assertTrue(res.output.split()[0] == "status=v1", res.output)
        self.assertIn("migrate", res.output)
        self.assertEqual(before, self.canonical().read_bytes())

    def test_invalid_exit_zero_no_traceback(self):
        self.canonical().parent.mkdir(parents=True)
        self.canonical().write_text("{broken", encoding="utf-8")
        before = self.canonical().read_bytes()
        res = self._invoke("--slug", "owner__repo")
        self.assertEqual(0, res.exit_code, res.output)
        self.assertTrue(res.output.split()[0] == "status=invalid", res.output)
        self.assertIn("JSON 损坏", res.output)
        self.assertNotIn("Traceback", res.output)
        self.assertEqual(before, self.canonical().read_bytes())

    def test_mirror_true_in_cli_output(self):
        data = sample_data()
        data["meta"]["owner_machine"] = "definitely-not-" + W._local_hostname()
        write_json(self.canonical(), data)
        res = self._invoke("--slug", "owner__repo")
        self.assertEqual(0, res.exit_code, res.output)
        self.assertIn("mirror=true", res.output)

    def test_notes_warn_emitted_as_warn_line(self):
        data = sample_data()
        data["meta"]["owner_machine"] = W._local_hostname()
        data["meta"]["notes"] = "n" * 2049
        write_json(self.canonical(), data)
        res = self._invoke("--slug", "owner__repo")
        self.assertEqual(0, res.exit_code, res.output)
        self.assertIn("notes_warn=yes", res.output)
        self.assertIn("WARN", res.output)

    def test_missing_slug_derives_from_cwd(self):
        repo = self.cwd_repo()
        write_json(W.data_path("owner__repo"), sample_data())
        with mock.patch.object(Path, "cwd", return_value=repo):
            res = self._invoke()
        self.assertEqual(0, res.exit_code, res.output)
        self.assertTrue(res.output.split()[0] == "status=ok", res.output)

    def test_real_io_error_nonzero_no_traceback(self):
        with mock.patch.object(W, "load_summary", side_effect=OSError("io boom")):
            res = self._invoke("--slug", "owner__repo")
        self.assertNotEqual(0, res.exit_code)
        self.assertIn("读取 watch-list 失败", res.output)
        self.assertNotIn("Traceback", res.output)

    def test_check_behavior_unchanged(self):
        # load 新增不改变 check：v1 仍非零、ok 仍 exit 0
        write_json(self.canonical(), v1_data())
        res_v1 = self.runner.invoke(C.app, ["watch-list", "check", "--slug", "owner__repo"])
        self.assertNotEqual(0, res_v1.exit_code)
        write_json(self.canonical(), sample_data())
        res_ok = self.runner.invoke(C.app, ["watch-list", "check", "--slug", "owner__repo"])
        self.assertEqual(0, res_ok.exit_code, res_ok.output)



class CliTest(HomeMixin, unittest.TestCase):
    """AC1 / AC2 / AC3 / AC7 / AC11 / AC12: open/check CLI 行为。"""

    def setUp(self):
        super().setUp()
        self.runner = CliRunner()

    def test_open_success_prints_path_and_page(self):
        write_json(self.canonical(), sample_data())
        with (
            mock.patch.object(W, "try_open", return_value=False),
            mock.patch.object(Path, "cwd", return_value=self.cwd_repo()),
        ):
            result = self.runner.invoke(C.app, ["watch-list", "open"])
        self.assertEqual(0, result.exit_code, result.output)
        self.assertIn(str(W.cache_path("owner__repo")), result.output)
        self.assertIn("关系表", W.cache_path("owner__repo").read_text(encoding="utf-8"))

    def test_open_headless_still_exits_zero(self):
        write_json(self.canonical(), sample_data())
        with (
            mock.patch.object(W, "try_open", side_effect=OSError("no browser")),
            mock.patch.object(Path, "cwd", return_value=self.cwd_repo()),
        ):
            result = self.runner.invoke(C.app, ["watch-list", "open"])
        self.assertEqual(0, result.exit_code, result.output)
        self.assertIn("watch/owner__repo.html", result.output)

    def test_open_missing_data_is_nonzero_without_traceback(self):
        result = self.runner.invoke(C.app, ["watch-list", "open", "--slug", "owner__repo"])
        self.assertNotEqual(0, result.exit_code)
        self.assertIn("数据文件不存在", result.output)
        self.assertNotIn("Traceback", result.output)
        self.assertFalse(W.cache_path("owner__repo").exists())

    def test_open_broken_data_is_nonzero_without_partial_page(self):
        self.canonical().parent.mkdir(parents=True)
        self.canonical().write_text("{bad", encoding="utf-8")
        result = self.runner.invoke(C.app, ["watch-list", "open", "--slug", "owner__repo"])
        self.assertNotEqual(0, result.exit_code)
        self.assertIn("JSON 损坏", result.output)
        self.assertFalse(W.cache_path("owner__repo").exists())

    def test_check_file_legal_is_readonly(self):
        canonical = write_json(self.canonical(), sample_data())
        old_md = self.canonical().parent / "watch-list.md"
        old_md.write_text("old", encoding="utf-8")
        candidate = write_json(self.home / "candidate.json", sample_data())
        before = (canonical.read_bytes(), old_md.read_bytes(), candidate.read_bytes())
        result = self.runner.invoke(C.app, ["watch-list", "check", "--file", str(candidate)])
        self.assertEqual(0, result.exit_code, result.output)
        self.assertEqual(before, (canonical.read_bytes(), old_md.read_bytes(), candidate.read_bytes()))
        self.assertFalse(W.cache_path("owner__repo").exists())

    def test_check_file_illegal_preserves_canonical_and_old_md(self):
        canonical = write_json(self.canonical(), sample_data())
        old_md = self.canonical().parent / "watch-list.md"
        old_md.write_text("old", encoding="utf-8")
        bad = self.home / "bad.json"
        bad.write_text("{}", encoding="utf-8")
        before = (canonical.read_bytes(), old_md.read_bytes(), bad.read_bytes())
        result = self.runner.invoke(C.app, ["watch-list", "check", "--file", str(bad)])
        self.assertNotEqual(0, result.exit_code)
        self.assertIn("schema_version", result.output)
        self.assertIn("orchestrator.md", result.output)
        self.assertNotIn("Traceback", result.output)
        self.assertEqual(before, (canonical.read_bytes(), old_md.read_bytes(), bad.read_bytes()))

    def test_check_file_v2_candidate_missing_queue_fails_cleanly(self):
        # AC7 / 迁移候选: 缺 queue 的候选文件校验失败, 原数据/旧 md 保持原样
        canonical = write_json(self.canonical(), sample_data())
        old_md = self.canonical().parent / "watch-list.md"
        old_md.write_text("old", encoding="utf-8")
        cand = sample_data()
        del cand["queue"]
        candidate = write_json(self.home / "candidate.json", cand)
        before = (canonical.read_bytes(), old_md.read_bytes(), candidate.read_bytes())
        result = self.runner.invoke(C.app, ["watch-list", "check", "--file", str(candidate)])
        self.assertNotEqual(0, result.exit_code)
        self.assertIn("queue", result.output)
        self.assertNotIn("Traceback", result.output)
        self.assertEqual(before, (canonical.read_bytes(), old_md.read_bytes(), candidate.read_bytes()))

    def test_check_file_v1_old_data_reports_version_mismatch(self):
        # AC8: v1 旧数据经 check --file 明确报版本不符
        v1 = sample_data()
        v1["schema_version"] = 1
        candidate = write_json(self.home / "v1.json", v1)
        result = self.runner.invoke(C.app, ["watch-list", "check", "--file", str(candidate)])
        self.assertNotEqual(0, result.exit_code)
        self.assertIn("schema_version", result.output)
        self.assertIn("orchestrator.md", result.output)
        self.assertNotIn("Traceback", result.output)

    def test_migrate_cli_v1_to_v2_and_v2_idempotent(self):
        data = v1_data()
        path = write_json(self.home / "watch-list.json", data)
        res = self.runner.invoke(
            C.app,
            ["watch-list", "migrate", "--file", str(path), "--owner-machine", "devbox"],
        )
        self.assertEqual(0, res.exit_code, res.output)
        self.assertIn("已迁移 v1 → v2", res.output)
        self.assertIn("queue[]/actions[] 已置空", res.output)
        self.assertEqual(2, json.loads(path.read_text(encoding="utf-8"))["schema_version"])
        self.assertTrue(path.with_name(path.name + ".bak").is_file())
        res2 = self.runner.invoke(
            C.app,
            ["watch-list", "migrate", "--file", str(path), "--owner-machine", "devbox"],
        )
        self.assertEqual(0, res2.exit_code, res2.output)
        self.assertIn("已是 v2", res2.output)

    def test_migrate_cli_bad_json_nonzero_no_traceback(self):
        path = self.home / "bad.json"
        path.write_text("{broken", encoding="utf-8")
        before = path.read_bytes()
        res = self.runner.invoke(
            C.app,
            ["watch-list", "migrate", "--file", str(path), "--owner-machine", "devbox"],
        )
        self.assertNotEqual(0, res.exit_code)
        self.assertIn("JSON 损坏", res.output)
        self.assertNotIn("Traceback", res.output)
        self.assertEqual(before, path.read_bytes())

    def test_migrate_cli_requires_owner_machine(self):
        path = write_json(self.home / "v1.json", v1_data())
        res = self.runner.invoke(C.app, ["watch-list", "migrate", "--file", str(path)])
        self.assertNotEqual(0, res.exit_code)

    def test_check_slug_and_file_are_mutually_exclusive(self):
        with (
            mock.patch.object(W, "load_watch_list", side_effect=AssertionError("不该读")),
            mock.patch.object(W, "derive_slug", side_effect=AssertionError("不该派生")),
            mock.patch.object(W, "data_path", side_effect=AssertionError("不该取路径")),
        ):
            result = self.runner.invoke(
                C.app,
                ["watch-list", "check", "--slug", "owner__repo", "--file", str(self.home / "x.json")],
            )
        self.assertNotEqual(0, result.exit_code)
        self.assertIn("互斥", result.output)

    def test_check_slug_success(self):
        write_json(self.canonical(), sample_data())
        result = self.runner.invoke(C.app, ["watch-list", "check", "--slug", "owner__repo"])
        self.assertEqual(0, result.exit_code, result.output)
        self.assertIn("ok:", result.output)

    def test_open_malformed_url_still_generates_page(self):
        data = sample_data()
        data["items"][0]["url"] = "http://[bad"
        write_json(self.canonical(), data)
        with (
            mock.patch.object(W, "try_open", return_value=False),
            mock.patch.object(Path, "cwd", return_value=self.cwd_repo()),
        ):
            result = self.runner.invoke(C.app, ["watch-list", "open"])
        self.assertEqual(0, result.exit_code, result.output)
        self.assertNotIn("Traceback", result.output)
        page = W.cache_path("owner__repo").read_text(encoding="utf-8")
        self.assertNotIn("<a ", page)
        self.assertIn("等前置", page)

    def test_open_malformed_remote_reports_clearly(self):
        bad_repo = init_repo(self.home / "bad", "http://[bad")
        with mock.patch.object(Path, "cwd", return_value=bad_repo):
            result = self.runner.invoke(C.app, ["watch-list", "open"])
        self.assertNotEqual(0, result.exit_code)
        self.assertIn("畸形", result.output)
        self.assertNotIn("Traceback", result.output)


class WrapperRoutingTest(HomeMixin, unittest.TestCase):
    """AC10: bin/coherd 路由 watch-list，watch 仍废弃报错，既有命令不受影响。"""

    def _run(self, *args: str) -> subprocess.CompletedProcess[str]:
        env = dict(os.environ, HOME=str(self.home))
        return subprocess.run(
            [str(REPO / "bin" / "coherd"), *args],
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
            check=False,
        )

    def test_watch_list_check_routed(self):
        candidate = write_json(self.home / "candidate.json", sample_data())
        result = self._run("watch-list", "check", "--file", str(candidate))
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertIn("ok:", result.stdout)

    def test_watch_still_deprecated_error(self):
        result = self._run("watch")
        self.assertNotEqual(0, result.returncode)
        self.assertIn("watch", result.stderr + result.stdout)

    def test_existing_task_command_unaffected(self):
        result = self._run("task", "list", "--ws", "no-such-ws")
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertTrue("scope:" in result.stdout or "无 tracker" in result.stdout)


if __name__ == "__main__":
    unittest.main()
