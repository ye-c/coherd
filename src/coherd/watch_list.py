"""watch-list 数据加载、只读 HTML 渲染与缓存写入（纯标准库）。

数据契约（schema v2）唯一定义处是 roles/orchestrator.md；本模块只消费数据，不写数据文件、不发网络请求。
展示层无脚本、无外部资源；页面内联行与关系表为事实真值，图仅作补充。
"""

from __future__ import annotations

import hashlib
import html
import json
import os
import re
import socket
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

DATA_FILE = "watch-list.json"
SECTIONS = ("active", "waiting", "done")
SECTION_LABELS = {
    "active": "活跃待办 (Active)",
    "waiting": "等待项 (Waiting)",
    "done": "近期已完成 (Done)",
}
KINDS = ("depends_on", "implements")
QUEUE_STATES = ("queued", "active", "blocked", "done")
QUEUE_MODES = ("tri", "simple")
ACTION_KINDS = ("merge", "close", "rerun")
SHA_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")
# meta.notes 超阈只向 stderr 打一行 WARN（非阻断，不设 error 开关）
NOTES_WARN_CHARS = 2048
# 启动加载摘要的 queue[] 精简字段（不载 items[]/relations[] 全量）
LOAD_TRIM_FIELDS = ("key", "ref", "state", "ws", "machine", "mode", "line", "tracker", "note")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
LINE_RE = re.compile(r"^[a-z0-9_-]+$")

# 视觉令牌与组件样式唯一取值源（已审计基线 watch-redesign.css；规则内不得散落色值）。
_STYLE = """:root{
  --paper:#F1F3EE; --surface:#FAFBF7; --band:#E8ECE4;
  --ink:#17221C; --ink-2:#3F4E45; --rule:#D5DBD3; --rule-strong:#AFBBB0;
  --accent:#B23A22; --accent-ink:#6F1F0E; --accent-soft:#F3DDD6;
  --ok:#1F6046; --ok-ink:#174A36; --ok-soft:#D8E8DD;
  --warn-ink:#5C3D00; --warn-soft:#F2E4C4;
  --link:#0F4F3A; --ghost:#6B7A70;
  --on-ink:#F1F3EE; --on-ink-2:#CFD8CB; --on-ink-accent:#F0A08B;
  --font-sans:-apple-system,BlinkMacSystemFont,"PingFang SC","Noto Sans CJK SC","Microsoft YaHei",sans-serif;
  --font-mono:"SF Mono",ui-monospace,"JetBrains Mono",Menlo,Consolas,monospace;
  --step--1:0.8rem; --step-0:1rem; --step-1:1.25rem; --step-2:1.5625rem;
  --step-3:1.9531rem; --step-4:2.4414rem; --step-5:3.0518rem; --step-6:3.8147rem;
  --sp-1:8px; --sp-2:16px; --sp-3:24px; --sp-4:32px; --sp-5:48px; --sp-6:64px;
  --radius:2px; --radius-pill:999px; --shell:1180px;
}
*,*::before,*::after{box-sizing:border-box}
html{background:var(--paper)}
body{margin:0;background:var(--paper);color:var(--ink);font-family:var(--font-sans);font-size:var(--step-0);line-height:1.6}
a{color:var(--link);text-decoration-thickness:1px;text-underline-offset:2px}
a:hover{color:var(--accent-ink)}
a:focus-visible{outline:2px solid var(--accent);outline-offset:2px;border-radius:var(--radius)}
a:disabled{color:var(--ink-2);text-decoration:none;pointer-events:none}
.wrap{max-width:var(--shell);margin:0 auto;padding:0 var(--sp-3)}
.mono{font-family:var(--font-mono);font-variant-numeric:tabular-nums}
.masthead{background:var(--ink);color:var(--on-ink);border-bottom:var(--sp-1) solid var(--accent)}
.masthead .wrap{padding-top:var(--sp-4);padding-bottom:var(--sp-4);display:grid;gap:var(--sp-3)}
.mast-kicker{margin:0;font-family:var(--font-mono);font-size:var(--step--1);color:var(--on-ink-2)}
.masthead h1{margin:0;font-size:var(--step-4);line-height:1.15;letter-spacing:-0.02em;font-weight:700}
.mast-sub{margin:0;color:var(--on-ink-2);font-size:var(--step-0);max-width:60ch}
.tally{display:flex;flex-wrap:wrap;gap:var(--sp-5);margin:0;padding:0;list-style:none;align-items:flex-end}
.tally li{display:grid;gap:2px}
.tally .num{font-family:var(--font-mono);font-variant-numeric:tabular-nums;font-size:var(--step-6);line-height:.95;letter-spacing:-0.03em;font-weight:700;color:var(--on-ink)}
.tally li.is-active .num{color:var(--on-ink-accent)}
.tally .lbl{font-size:var(--step--1);color:var(--on-ink-2)}
.stamp{margin:0;display:flex;flex-wrap:wrap;gap:var(--sp-1) var(--sp-4);font-family:var(--font-mono);font-size:var(--step--1);color:var(--on-ink-2)}
.meta-band{padding:var(--sp-4) 0 var(--sp-1);border-bottom:1px solid var(--rule)}
.meta{margin:0}
.meta-row{display:grid;grid-template-columns:minmax(104px,160px) 1fr;gap:var(--sp-2);padding:var(--sp-1) 0;border-bottom:1px solid var(--rule)}
.meta-row:last-child{border-bottom:0}
dt{margin:0;padding-top:2px;font-size:var(--step--1);font-weight:600;color:var(--ink-2)}
dd{margin:0;overflow-wrap:anywhere;white-space:pre-wrap}
.section{padding-top:var(--sp-5)}
.section-head{display:flex;align-items:baseline;gap:var(--sp-2);border-bottom:2px solid var(--rule-strong);padding-bottom:var(--sp-1);margin:0 0 var(--sp-2)}
.section-head h2{margin:0;font-size:var(--step-2);line-height:1.2;letter-spacing:-0.01em}
.section-head .count{font-family:var(--font-mono);font-variant-numeric:tabular-nums;font-size:var(--step-1);color:var(--ink-2)}
.section-head .mark{width:10px;height:10px;flex:none;border-radius:var(--radius);background:var(--accent)}
.section-head .mark.waiting{background:var(--warn-ink)}
.section-head .mark.done{background:var(--ok)}
.entry{padding:var(--sp-3) 0 var(--sp-4);border-bottom:1px solid var(--rule)}
.entry:last-of-type{border-bottom:0}
.entry-head{display:flex;flex-wrap:wrap;align-items:baseline;gap:var(--sp-1) var(--sp-2);margin-bottom:var(--sp-2)}
.refs{margin:0;font-family:var(--font-mono);font-size:var(--step-0);font-weight:700;letter-spacing:-0.01em;overflow-wrap:anywhere}
.badge{display:inline-flex;align-items:center;border-radius:var(--radius-pill);padding:1px var(--sp-1);font-size:var(--step--1);font-weight:600;line-height:1.6;white-space:nowrap}
.badge-type{background:var(--band);color:var(--ink-2)}
.badge-state{background:var(--band);color:var(--ink)}
.badge-state.done{background:var(--ok-soft);color:var(--ok-ink)}
.badge-state.waiting{background:var(--warn-soft);color:var(--warn-ink)}
.badge-stale{background:var(--accent-soft);color:var(--accent-ink)}
.facts{margin:0;display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:var(--sp-2) var(--sp-4)}
.fact{display:grid;grid-template-columns:88px 1fr;gap:var(--sp-1);align-items:baseline}
.fact-wide{grid-column:1/-1}
.deps{list-style:none;margin:var(--sp-2) 0 0;padding:0;display:flex;flex-wrap:wrap;gap:var(--sp-1) var(--sp-2)}
.deps li{display:inline-flex;gap:6px;align-items:baseline;padding:2px var(--sp-1);border-radius:var(--radius);background:var(--band);font-size:var(--step--1)}
.deps .verb{color:var(--ink-2);font-weight:600}
.deps .ref{font-family:var(--font-mono)}
.empty{margin:0;padding:var(--sp-3) 0;color:var(--ink-2);border-bottom:1px solid var(--rule)}
.table-wrap{overflow-x:auto}
table{width:100%;border-collapse:collapse;font-size:var(--step-0)}
thead th{text-align:left;font-size:var(--step--1);font-weight:600;color:var(--ink-2);background:var(--band);padding:var(--sp-1);border-bottom:2px solid var(--rule-strong);white-space:nowrap}
tbody td{padding:var(--sp-1);border-bottom:1px solid var(--rule);vertical-align:top;overflow-wrap:anywhere}
tbody tr:hover{background:var(--band)}
td.ref{font-family:var(--font-mono);white-space:nowrap}
.kind{display:inline-block;padding:1px var(--sp-1);border-radius:var(--radius-pill);font-size:var(--step--1);font-weight:600}
.kind-depends_on{background:var(--accent-soft);color:var(--accent-ink)}
.kind-implements{background:var(--ok-soft);color:var(--ok-ink)}
.legend{display:flex;flex-wrap:wrap;gap:var(--sp-1) var(--sp-3);margin:0 0 var(--sp-2);padding:0;list-style:none;font-size:var(--step--1);color:var(--ink-2)}
.legend i{display:inline-block;width:24px;height:0;border-top:2px solid;vertical-align:middle;margin-right:6px}
.legend .dep{border-color:var(--accent)}
.legend .impl{border-color:var(--ok)}
.legend .ghost{border-color:var(--ghost);border-top-style:dashed}
.legend .back{border-color:var(--ink-2);border-top-style:dashed}
.graph-note{margin:0 0 var(--sp-2);font-size:var(--step--1);color:var(--ink-2)}
.graph-wrap{overflow-x:auto;background:var(--surface);border-top:1px solid var(--rule);border-bottom:1px solid var(--rule);padding:var(--sp-3)}
.graph-wrap svg{display:block;font-family:var(--font-mono)}
.stratum{fill:var(--band)}
.node{fill:var(--surface);stroke:var(--ink);stroke-width:1.25}
.node.ghost{fill:var(--paper);stroke:var(--ghost);stroke-dasharray:5 4}
.node-label{font-family:var(--font-mono);font-size:12px;fill:var(--ink)}
.ghost-label{font-size:11px;fill:var(--ink-2)}
.edge{fill:none;stroke-width:1.5;stroke-linejoin:round}
.edge.depends_on{stroke:var(--accent)}
.edge.implements{stroke:var(--ok)}
.edge.back{stroke-dasharray:5 4}
.edge-tag-bg{fill:var(--surface)}
.edge-label,.lane-label{font-size:11px;fill:var(--ink-2)}
.arrow-depends_on{fill:var(--accent)}
.arrow-implements{fill:var(--ok)}
.foot{margin-top:var(--sp-5);padding:var(--sp-4) 0 var(--sp-5);border-top:1px solid var(--rule);color:var(--ink-2);font-size:var(--step--1)}
@media (max-width:760px){
  .wrap{padding:0 var(--sp-2)}
  .facts{grid-template-columns:1fr}
  .meta-row{grid-template-columns:1fr;gap:2px}
  .tally{gap:var(--sp-4)}
  .tally .num{font-size:var(--step-5)}
  .masthead h1{font-size:var(--step-3)}
}
"""


class WatchListError(Exception):
    """面向用户的清晰错误（CLI 直接打印文案，不抛裸栈）。"""


def _watch_root() -> Path:
    return Path.home() / ".config" / "coherd" / "watch"


def _check_slug(slug: str) -> None:
    if not SLUG_RE.match(slug):
        raise WatchListError(f"非法仓库标识: {slug!r}（只允许小写字母、数字、. _ -）")


def data_path(slug: str) -> Path:
    """规范数据文件路径（只读消费；不存在由 load_watch_list 明确报错）。"""
    _check_slug(slug)
    return _watch_root() / slug / DATA_FILE


def cache_path(slug: str) -> Path:
    """只读页面缓存路径（不落 repo / session / 数据目录）。"""
    _check_slug(slug)
    return Path.home() / ".cache" / "coherd" / "watch" / f"{slug}.html"


def _git_out(repo: Path, args: list[str]) -> str | None:
    try:
        r = subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode != 0:
        return None
    return r.stdout.strip() or None


def _is_git(repo: Path) -> bool:
    return _git_out(repo, ["rev-parse", "--is-inside-work-tree"]) == "true"


def _git_remote(repo: Path) -> str | None:
    url = _git_out(repo, ["remote", "get-url", "origin"])
    if url:
        return url
    remotes = _git_out(repo, ["remote"])
    if remotes:
        first = remotes.splitlines()[0].strip()
        if first:
            return _git_out(repo, ["remote", "get-url", first])
    return None


def _sanitize(part: str) -> str:
    return re.sub(r"[^a-z0-9._-]", "-", part.lower())


def _slug_from_remote(url: str) -> str:
    if "://" not in url and ":" in url and not url.startswith("/"):
        path = url.split(":", 1)[1]  # SCP 式 [user@]host:path
    elif "://" in url:
        try:
            path = urlsplit(url).path
        except ValueError as e:
            raise WatchListError(f"远端 URL 畸形，无法派生仓库标识: {url!r}（{e}）") from e
    else:
        path = url  # 本地路径型 remote（file:// 已走上一分支）
    if path.endswith(".git"):
        path = path[:-4]
    segments = [seg for seg in path.split("/") if seg]
    parts = [_sanitize(seg) for seg in segments[-2:]]
    return "__".join(parts) if parts else "repo"


def derive_slug(repo_dir: Path) -> str:
    """按 roles/orchestrator.md「仓库标识派生规则」推导 slug（含碰撞短哈希）。"""
    repo = Path(repo_dir).resolve()
    remote = _git_remote(repo)
    if remote:
        raw_source = remote
        base = _slug_from_remote(remote)
    elif _is_git(repo):
        raw_source = str(repo)
        base = _sanitize(repo.name)
    else:
        raw_source = str(repo)
        base = f"nogit-{_sanitize(repo.name)}"

    existing_file = _watch_root() / base / DATA_FILE
    if existing_file.is_file():
        try:
            existing = json.loads(existing_file.read_text(encoding="utf-8"))
            source = existing.get("meta", {}).get("source")
        except (OSError, ValueError, AttributeError):
            source = None
        if isinstance(source, str) and source != raw_source:
            base = f"{base}-{hashlib.sha256(raw_source.encode('utf-8')).hexdigest()[:8]}"
    return base


def _valid_local_ref(ref: str) -> bool:
    """FR3 本仓形态：issue/pr 编号、commit sha、ci 标识。"""
    if ":" not in ref:
        return False
    kind, body = ref.split(":", 1)
    if kind in ("issue", "pr"):
        return body.isdigit()
    if kind == "commit":
        return bool(re.fullmatch(r"[0-9a-fA-F]{7,40}", body))
    if kind == "ci":
        return bool(body) and "/" not in body and "@" not in body
    return False


def _valid_ref(ref: object) -> bool:
    """FR3 三语法：本仓 / 外仓 owner/repo@本仓形态 / local:稳定键。"""
    if not isinstance(ref, str) or not ref:
        return False
    if ref.startswith("local:"):
        return bool(ref.split(":", 1)[1])
    if "@" in ref:
        owner_repo, inner = ref.split("@", 1)
        if owner_repo.count("/") != 1 or not all(owner_repo.split("/")):
            return False
        return _valid_local_ref(inner)
    return _valid_local_ref(ref)


def _read_raw_json(p: Path) -> tuple[dict, str]:
    """读 JSON 原始文本并解析为顶层对象；缺失 / 读失败 / 损坏 → WatchListError。"""
    if not p.is_file():
        raise WatchListError(f"数据文件不存在: {p}（不回退旧 markdown / .bak / 旧缓存）")
    try:
        raw = p.read_text(encoding="utf-8")
    except OSError as e:
        raise WatchListError(f"读取数据文件失败: {p}: {e}") from e
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        raise WatchListError(
            f"数据 JSON 损坏: {p}: {e.msg}（行 {e.lineno} 列 {e.colno}）"
        ) from e
    if not isinstance(data, dict):
        raise WatchListError(f"数据结构不合规: {p}: 顶层须为对象")
    return data, raw


def notes_warn(notes: object) -> str | None:
    """meta.notes 超阈提示（仅 WARN 文案；None = 不告警）。"""
    if isinstance(notes, str) and len(notes) > NOTES_WARN_CHARS:
        return (
            f"WARN: meta.notes 长度 {len(notes)} 字符 > {NOTES_WARN_CHARS}"
            "（仅提醒未阻断）；建议人工把队列状态迁入 queue[] 后压缩 notes"
        )
    return None


def load_watch_list(path: Path) -> dict:
    """校验并加载数据文件；缺失 / 损坏 / 版本不符 → WatchListError。"""
    p = Path(path)
    data, _raw = _read_raw_json(p)
    version = data.get("schema_version")
    if isinstance(version, bool) or version != 2:
        raise WatchListError(
            f"schema_version 不符（需 2，不做 v1 双读；v1 迁移运行 "
            f"coherd watch-list migrate --file <path> --owner-machine <name>，"
            f"步骤见 roles/orchestrator.md「校验与一次性迁移」节）: {p} (got {version!r})"
        )
    for key, expected in (
        ("meta", dict),
        ("items", list),
        ("relations", list),
        ("queue", list),
        ("actions", list),
    ):
        if key not in data:
            raise WatchListError(f"数据结构不合规: {p}: 缺 {key}")
        if not isinstance(data[key], expected):
            raise WatchListError(f"数据结构不合规: {p}: {key} 类型错误")
    meta = data["meta"]
    for key in ("slug", "source", "updated_at", "baseline_commit", "ws", "notes"):
        if not isinstance(meta.get(key), str):
            raise WatchListError(f"数据结构不合规: {p}: meta.{key} 缺失或类型错误")
    if not isinstance(meta.get("owner_machine"), str) or not meta["owner_machine"].strip():
        raise WatchListError(
            f"数据结构不合规: {p}: meta.owner_machine 缺失或须为非空字符串"
        )
    if not isinstance(meta.get("cooldown"), dict):
        raise WatchListError(f"数据结构不合规: {p}: meta.cooldown 缺失或类型错误")
    for i, item in enumerate(data["items"]):
        where = f"{p}: items[{i}]"
        if not isinstance(item, dict):
            raise WatchListError(f"数据结构不合规: {where}: 须为对象")
        refs = item.get("refs")
        if (
            not isinstance(refs, list)
            or not refs
            or not all(isinstance(r, str) and r for r in refs)
        ):
            raise WatchListError(f"数据结构不合规: {where}: refs[] 须为非空字符串数组")
        for ref in refs:
            if not _valid_ref(ref):
                raise WatchListError(f"数据结构不合规: {where}: refs 非法 ref: {ref!r}")
        if item.get("section") not in SECTIONS:
            raise WatchListError(f"数据结构不合规: {where}: section 须为 active/waiting/done")
        for key in ("type", "state", "last_fact", "next", "source", "last_verified_at"):
            if not isinstance(item.get(key), str):
                raise WatchListError(f"数据结构不合规: {where}: 缺 {key} 或类型错误")
        if "url" in item and not isinstance(item["url"], str):
            raise WatchListError(f"数据结构不合规: {where}: url 须为字符串")
    for i, rel in enumerate(data["relations"]):
        where = f"{p}: relations[{i}]"
        if not isinstance(rel, dict):
            raise WatchListError(f"数据结构不合规: {where}: 须为对象")
        for key in ("from", "to", "kind", "source", "last_verified_at"):
            value = rel.get(key)
            if not isinstance(value, str) or not value:
                raise WatchListError(f"数据结构不合规: {where}: 缺 {key}")
        for key in ("from", "to"):
            if not _valid_ref(rel[key]):
                raise WatchListError(f"数据结构不合规: {where}: {key} 非法 ref: {rel[key]!r}")
        if rel["kind"] not in KINDS:
            raise WatchListError(f"数据结构不合规: {where}: kind 须为 depends_on/implements")
    _validate_queue(p, data["queue"])
    _validate_actions(p, data["actions"])
    return data


def _validate_queue(p: Path, queue: list[dict]) -> None:
    """queue[] 校验（v2）：必填字段、state/mode 枚举、ref 合法、可选 line 格式、同 (machine,ws,line) 至多 1 active、同 (machine,ws) 多 active 必带非空 line、blocked 必带非空 note。"""
    active_keys: set[tuple[str, str, str]] = set()
    active_by_ws: dict[tuple[str, str], list[str]] = {}
    for i, item in enumerate(queue):
        where = f"{p}: queue[{i}]"
        if not isinstance(item, dict):
            raise WatchListError(f"数据结构不合规: {where}: 须为对象")
        for key in ("key", "ref", "state", "ws", "mode", "machine", "updated_at"):
            value = item.get(key)
            if not isinstance(value, str) or not value:
                raise WatchListError(f"数据结构不合规: {where}: 缺 {key} 或须为非空字符串")
        if not _valid_ref(item["ref"]):
            raise WatchListError(f"数据结构不合规: {where}: ref 非法 ref: {item['ref']!r}")
        if item["state"] not in QUEUE_STATES:
            raise WatchListError(
                f"数据结构不合规: {where}: state 须为 queued/active/blocked/done"
            )
        if item["mode"] not in QUEUE_MODES:
            raise WatchListError(
                f"数据结构不合规: {where}: mode 须为 tri/simple"
            )
        for key in ("tracker", "note"):
            if key in item and not isinstance(item[key], str):
                raise WatchListError(f"数据结构不合规: {where}: {key} 须为字符串")
        if "line" in item:
            line_val = item["line"]
            if not isinstance(line_val, str) or not LINE_RE.match(line_val):
                raise WatchListError(
                    f"数据结构不合规: {where}: line 须为非空小写字母/数字/下划线/连字符: {line_val!r}"
                )
        line = item.get("line", "")
        if item["state"] == "blocked" and not (item.get("note") or "").strip():
            raise WatchListError(f"数据结构不合规: {where}: blocked 必带非空 note")
        if item["state"] == "active":
            active_key = (item["machine"], item["ws"], line)
            if active_key in active_keys:
                raise WatchListError(
                    f"数据结构不合规: {where}: 隔离单元 "
                    f"(machine={item['machine']}, ws={item['ws']}, line={line!r}) "
                    "同时至多 1 个 active"
                )
            active_keys.add(active_key)
            active_by_ws.setdefault((item["machine"], item["ws"]), []).append(line)
    for (machine, ws), lines in active_by_ws.items():
        if len(lines) > 1 and any(not ln for ln in lines):
            raise WatchListError(
                f"数据结构不合规: (machine={machine}, ws={ws}) 同 ws 多 active "
                "必须各带非空 line（隔离单元不变量）"
            )


def _validate_actions(p: Path, actions: list[dict]) -> None:
    """actions[] 校验（v2）：基础字段 + 按 action 类型条件必填 + sha 格式。"""
    required_by_kind = {
        "merge": ("sha", "verdict_path", "ci_run"),
        "close": (),
        "rerun": ("sha", "ci_run"),
    }
    for i, a in enumerate(actions):
        where = f"{p}: actions[{i}]"
        if not isinstance(a, dict):
            raise WatchListError(f"数据结构不合规: {where}: 须为对象")
        for key in ("at", "action", "ref", "basis"):
            value = a.get(key)
            if not isinstance(value, str) or not value:
                raise WatchListError(f"数据结构不合规: {where}: 缺 {key} 或须为非空字符串")
        if a["action"] not in ACTION_KINDS:
            raise WatchListError(
                f"数据结构不合规: {where}: action 须为 merge/close/rerun"
            )
        if not _valid_ref(a["ref"]):
            raise WatchListError(f"数据结构不合规: {where}: ref 非法 ref: {a['ref']!r}")
        for key in ("sha", "verdict_path", "ci_run"):
            if key in a and not isinstance(a[key], str):
                raise WatchListError(f"数据结构不合规: {where}: {key} 须为字符串")
        for key in required_by_kind[a["action"]]:
            if not a.get(key, ""):
                raise WatchListError(
                    f"数据结构不合规: {where}: action={a['action']} 必填 {key}"
                )
        sha = a.get("sha", "")
        if sha and not SHA_RE.match(sha):
            raise WatchListError(
                f"数据结构不合规: {where}: sha 须为 7–40 位十六进制: {sha!r}"
            )


def migrate_watch_list(path: Path, owner_machine: str) -> dict:
    """v1 → v2 机械迁移：保真 meta/items/relations 与 notes，补空 queue[]/actions[] 与 meta.owner_machine。

    顺序：构造候选 → 临时文件校验通过 → 原文件备份 `.bak`（覆盖式）→ 原子替换。
    仅接受 v1；已是 v2 → 幂等提示不写；其它版本/坏 JSON/校验失败/写失败 → 原文件不动。
    """
    p = Path(path)
    if not isinstance(owner_machine, str) or not owner_machine.strip():
        raise WatchListError("--owner-machine 必填非空（不猜 hostname；取本机 hostname -s 小写短名）")
    data, raw = _read_raw_json(p)
    version = data.get("schema_version")
    if isinstance(version, bool) or version not in (1, 2):
        raise WatchListError(
            f"仅支持 v1 迁移（版本 {version!r} 不支持；原文件未改动）: {p}"
        )
    if version == 2:
        load_watch_list(p)  # 已是 v2：校验通过即幂等提示，不写任何文件
        notes = (data.get("meta") or {}).get("notes")
        return {
            "status": "already_v2",
            "path": str(p),
            "backup": None,
            "notes_warn": notes_warn(notes),
        }
    new = dict(data)
    new["schema_version"] = 2
    meta = dict(data.get("meta") or {})
    meta["owner_machine"] = owner_machine.strip()
    new["meta"] = meta
    new["queue"] = []
    new["actions"] = []
    new_text = json.dumps(new, ensure_ascii=False, indent=2) + "\n"
    # 先写临时候选并过 v2 完整校验（失败不动原文件）
    tmp = p.with_name(f".{p.name}.{os.getpid()}.migrate.tmp")
    try:
        try:
            tmp.write_text(new_text, encoding="utf-8")
        except OSError as e:
            raise WatchListError(f"迁移写临时候选失败（原文件未改动）: {p}: {e}") from e
        try:
            load_watch_list(tmp)
        except WatchListError:
            raise
        # 备份先行（覆盖式 .bak），再原子替换；写失败原文件保持
        bak = p.with_name(p.name + ".bak")
        try:
            atomic_write(bak, raw)
        except OSError as e:
            raise WatchListError(f"迁移备份 .bak 失败（原文件未改动）: {bak}: {e}") from e
        try:
            atomic_write(p, new_text)
        except OSError as e:
            raise WatchListError(
                f"迁移原子替换失败（原文件保持，备份在 {bak}）: {p}: {e}"
            ) from e
    finally:
        if tmp.exists():
            tmp.unlink()
    notes = meta.get("notes")
    return {
        "status": "migrated",
        "path": str(p),
        "backup": str(bak),
        "notes_warn": notes_warn(notes),
    }


def _local_hostname() -> str:
    """本机主机名短名（小写，与 meta.owner_machine 字面比较）。"""
    return socket.gethostname().split(".")[0].lower()


def load_summary(path: Path, *, hostname: str | None = None) -> dict:
    """启动用只读摘要（不写任何文件；复用 load_watch_list 校验，不复制校验逻辑）。

    status ∈ ok | missing | v1 | invalid；真 IO 异常（读取失败等）向上抛出。
    """
    p = Path(path)
    host = (hostname if hostname is not None else _local_hostname()).lower()
    base = {
        "status": "missing",
        "path": str(p),
        "queue_count": 0,
        "next_ref": None,
        "owner_machine": None,
        "mirror": False,
        "notes_warn": None,
        "error": None,
        "queue": [],
    }
    if not p.is_file():
        return base
    try:
        raw = p.read_text(encoding="utf-8")
    except OSError:
        raise  # 真 IO 异常抛出（CLI 层转非零）
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        return {
            **base,
            "status": "invalid",
            "error": f"数据 JSON 损坏: {p}: {e.msg}（行 {e.lineno} 列 {e.colno}）",
        }
    if not isinstance(data, dict):
        return {**base, "status": "invalid", "error": f"数据结构不合规: {p}: 顶层须为对象"}
    version = data.get("schema_version")
    if not isinstance(version, bool) and version == 1:
        return {
            **base,
            "status": "v1",
            "error": (
                f"schema_version 不符（需 2，不做 v1 双读；旧 watcher v1 遗留）: {p} "
                "(got 1)；迁移: coherd watch-list migrate --file <path> --owner-machine <本机 hostname -s>"
            ),
        }
    try:
        validated = load_watch_list(p)
    except WatchListError as e:
        return {**base, "status": "invalid", "error": str(e)}
    meta = validated["meta"]
    owner = meta["owner_machine"]
    items = validated["queue"]
    queue = [{k: it[k] for k in LOAD_TRIM_FIELDS if k in it} for it in items]
    nxt = next((it["ref"] for it in items if it["state"] != "done"), None)
    return {
        "status": "ok",
        "path": str(p),
        "queue_count": len(items),
        "next_ref": nxt,
        "owner_machine": owner,
        "mirror": host != owner,
        "notes_warn": notes_warn(meta.get("notes")),
        "error": None,
        "queue": queue,
    }


def atomic_write(path: Path, text: str) -> None:
    """同目录临时文件 + os.replace：失败不覆盖旧缓存、不留半写文件。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, target)
    finally:
        if tmp.exists():
            tmp.unlink()


def try_open(path: Path) -> bool:
    """尽量用系统默认方式打开；headless / 找不到命令 / 非零一律静默失败。"""
    system = sys.platform
    if system == "darwin":
        cmd = "open"
    elif system.startswith("linux"):
        cmd = "xdg-open"
    else:
        return False
    try:
        r = subprocess.run(
            [cmd, str(path)], capture_output=True, text=True, timeout=10, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0


def _esc(value: object) -> str:
    return html.escape(str(value), quote=True)


def _kv(label: str, value: object, css: str) -> str:
    """台账行：标签 + 值（外部文本统一转义）。"""
    return f'<div class="{css}"><dt>{_esc(label)}</dt><dd>{_esc(value)}</dd></div>'


def _badge(text: str, css: str) -> str:
    return f'<span class="badge {css}">{_esc(text)}</span>'


def _section_items(data: dict) -> dict[str, list[dict]]:
    """分区聚合唯一口径：报头计数与分区头计数共用（第二使用点）。"""
    return {s: [i for i in data["items"] if i.get("section") == s] for s in SECTIONS}


def _safe_url(value: object) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    url = value.strip()
    try:
        parts = urlsplit(url)
    except ValueError:
        return None  # 畸形 URL 只作纯文本，绝不成链接
    if parts.scheme.lower() in ("http", "https") and parts.netloc:
        return url
    return None


def _dedupe_edges(relations: list[dict]) -> list[dict]:
    seen: set[tuple[str, str, str]] = set()
    edges: list[dict] = []
    for rel in relations:
        key = (rel["from"], rel["to"], rel["kind"])
        if key not in seen:
            seen.add(key)
            edges.append(rel)
    return edges


def _parse_time(value: str) -> datetime | None:
    try:
        return datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return None


def _stale_mark(value: object, generated_at: str) -> str:
    verified = _parse_time(value) if isinstance(value, str) else None
    generated = _parse_time(generated_at)
    if verified is None or generated is None:
        return ""
    try:
        age = generated - verified
    except TypeError:
        return ""
    if age > timedelta(days=14):
        return "超期未核验（超过 14 天）"
    if age > timedelta(days=7):
        return "陈旧（超过 7 天未核验）"
    return ""


def _inline_lines(refs: list[str], edges: list[dict]) -> list[tuple[str, str]]:
    """内联关系事实：返回 (动作词, 对端 ref)，全字段仍由渲染处转义。"""
    lines: list[tuple[str, str]] = []
    for ref in refs:
        for edge in edges:
            if edge["from"] == ref:
                verb = "阻塞于" if edge["kind"] == "depends_on" else "实现"
                lines.append((verb, edge["to"]))
            if edge["to"] == ref:
                verb = "阻塞" if edge["kind"] == "depends_on" else "被实现"
                lines.append((verb, edge["from"]))
    return lines


def _back_edges(nodes: list[str], edges: list[dict]) -> set[tuple[str, str, str]]:
    """DFS 找环上的回边；只在图中断开，关系表 / 内联行仍保留事实。"""
    adjacency: dict[str, list[dict]] = {n: [] for n in nodes}
    for edge in edges:
        adjacency.setdefault(edge["from"], []).append(edge)
    state: dict[str, int] = {n: 0 for n in nodes}
    back: set[tuple[str, str, str]] = set()

    def visit(node: str) -> None:
        state[node] = 1
        for edge in adjacency.get(node, []):
            nxt = edge["to"]
            if state.get(nxt) == 1:
                back.add((edge["from"], nxt, edge["kind"]))
            elif state.get(nxt) == 0:
                visit(nxt)
        state[node] = 2

    for node in nodes:
        if state[node] == 0:
            visit(node)
    return back


def _layers(
    nodes: list[str], edges: list[dict], back: set[tuple[str, str, str]]
) -> dict[str, int]:
    """断环后的最长路径分层。"""
    layer = {n: 0 for n in nodes}
    for _ in range(len(nodes) + 1):
        changed = False
        for edge in edges:
            if (edge["from"], edge["to"], edge["kind"]) in back:
                continue
            if layer[edge["to"]] < layer[edge["from"]] + 1:
                layer[edge["to"]] = layer[edge["from"]] + 1
                changed = True
        if not changed:
            break
    return layer


NODE_H = 44
NODE_MIN_W = 132
NODE_MAX_W = 264
GRAPH_MARGIN = 24
LANE_STEP = 18
KIND_LABELS = {"depends_on": "依赖", "implements": "实现"}


def _node_width(ref: str) -> int:
    return max(NODE_MIN_W, min(NODE_MAX_W, len(ref) * 8 + 32))


def _fit_text(ref: str, width: int) -> str:
    limit = max(1, (width - 16) // 8)
    return ref if len(ref) <= limit else ref[: limit - 1] + "…"


def _spread(count: int, span: int, step: int = 14) -> list[float]:
    """端口均匀摊开，返回相对中心的偏移，避免同节点多边重叠。"""
    if count <= 1:
        return [0.0] * max(count, 1)
    gap = min(span, step * (count - 1)) / (count - 1)
    return [(i - (count - 1) / 2) * gap for i in range(count)]


def _rounded_path(points: list[tuple[float, float]], r: float = 6.0) -> str:
    """正交折线 + 圆角，便于阅读分支走向。"""
    pts: list[tuple[float, float]] = []
    for p in points:
        if not pts or abs(p[0] - pts[-1][0]) > 0.01 or abs(p[1] - pts[-1][1]) > 0.01:
            pts.append(p)
    d = [f"M {pts[0][0]:.1f} {pts[0][1]:.1f}"]
    for i in range(1, len(pts) - 1):
        p0, p1, p2 = pts[i - 1], pts[i], pts[i + 1]
        v1x, v1y = p1[0] - p0[0], p1[1] - p0[1]
        v2x, v2y = p2[0] - p1[0], p2[1] - p1[1]
        l1, l2 = abs(v1x) + abs(v1y), abs(v2x) + abs(v2y)
        rr = min(r, l1 / 2, l2 / 2)
        bx, by = p1[0] - v1x * rr / l1, p1[1] - v1y * rr / l1
        ax, ay = p1[0] + v2x * rr / l2, p1[1] + v2y * rr / l2
        d.append(f"L {bx:.1f} {by:.1f}")
        d.append(f"Q {p1[0]:.1f} {p1[1]:.1f} {ax:.1f} {ay:.1f}")
    d.append(f"L {pts[-1][0]:.1f} {pts[-1][1]:.1f}")
    return " ".join(d)


def _barycenter(neighbors: list[str], order: dict[str, int]) -> float:
    vals = [order[n] for n in neighbors if n in order]
    return sum(vals) / len(vals) if vals else float("inf")


def _order_layers(
    groups: dict[int, list[str]], dag_edges: list[dict]
) -> dict[int, list[str]]:
    """重心排序减少交叉：先自顶向下，再自底向上两轮。"""
    preds: dict[str, list[str]] = {}
    succs: dict[str, list[str]] = {}
    for edge in dag_edges:
        succs.setdefault(edge["from"], []).append(edge["to"])
        preds.setdefault(edge["to"], []).append(edge["from"])
    order = {n: i for lev in groups for i, n in enumerate(groups[lev])}
    levels = sorted(groups)
    for _ in range(2):
        for lev in levels[1:]:
            groups[lev].sort(key=lambda n: (_barycenter(preds.get(n, []), order), n))
            for i, n in enumerate(groups[lev]):
                order[n] = i
        for lev in reversed(levels[:-1]):
            groups[lev].sort(key=lambda n: (_barycenter(succs.get(n, []), order), n))
            for i, n in enumerate(groups[lev]):
                order[n] = i
    return groups


def _render_svg(edges: list[dict], known_refs: set[str]) -> str:
    """静态分层图：上层指向下层，长边/回边走右侧通道，事实不丢。"""
    if not edges:
        return '<p class="empty">暂无关系边</p>'
    nodes = sorted({e["from"] for e in edges} | {e["to"] for e in edges})
    back = _back_edges(nodes, edges)
    dag_edges = [e for e in edges if (e["from"], e["to"], e["kind"]) not in back]
    layer = _layers(nodes, dag_edges, set())
    groups: dict[int, list[str]] = {}
    for node in nodes:
        groups.setdefault(layer[node], []).append(node)
    groups = _order_layers(groups, dag_edges)
    levels = sorted(groups)
    node_w = {n: _node_width(n) for n in nodes}
    gap_x = 28
    row_w = {
        lev: sum(node_w[n] for n in groups[lev]) + gap_x * (len(groups[lev]) - 1)
        for lev in levels
    }
    content_w = max(320, max(row_w.values()))

    def _is_back(e: dict) -> bool:
        return (e["from"], e["to"], e["kind"]) in back

    def _is_long(e: dict) -> bool:
        return not _is_back(e) and layer[e["to"]] > layer[e["from"]] + 1

    lane_edges = sorted(
        [e for e in edges if _is_back(e) or _is_long(e)],
        key=lambda e: (e["from"], e["to"], e["kind"]),
    )
    lane_of = {id(e): i for i, e in enumerate(lane_edges)}
    adj_edges = [e for e in dag_edges if layer[e["to"]] == layer[e["from"]] + 1]

    # 每条边只从上/下边出入，靠间隙通道换列，避免直线穿过同层节点。
    side_of: dict[int, tuple[str, str]] = {}
    for e in edges:
        lu, lv = layer[e["from"]], layer[e["to"]]
        if _is_back(e):
            side_of[id(e)] = ("top" if lu > 0 else "bottom", "top" if lv > 0 else "bottom")
        else:
            side_of[id(e)] = ("bottom", "top")
    sides: dict[tuple[str, str], list[tuple[dict, str]]] = {}
    for e in edges:
        src_side, dst_side = side_of[id(e)]
        sides.setdefault((e["from"], src_side), []).append((e, "src"))
        sides.setdefault((e["to"], dst_side), []).append((e, "dst"))
    port_off: dict[tuple[int, str], float] = {}
    for (node, _side), items in sides.items():
        items.sort(key=lambda it: (it[0]["from"], it[0]["to"], it[0]["kind"], it[1]))
        for (e, role), off in zip(items, _spread(len(items), node_w[node] - 28)):
            port_off[(id(e), role)] = off

    pos_x: dict[str, int] = {}
    for lev in levels:
        x = GRAPH_MARGIN + (content_w - row_w[lev]) // 2
        for ref in groups[lev]:
            pos_x[ref] = x
            x += node_w[ref] + gap_x

    lane_start = GRAPH_MARGIN + content_w + 28
    lane_count = len(lane_edges)
    if lane_count:
        width = lane_start + (lane_count - 1) * LANE_STEP + 36 + GRAPH_MARGIN
    else:
        width = GRAPH_MARGIN * 2 + content_w

    def _lane_x(e: dict) -> int:
        return lane_start + lane_of[id(e)] * LANE_STEP

    def _src_x(e: dict) -> float:
        return pos_x[e["from"]] + node_w[e["from"]] / 2 + port_off[(id(e), "src")]

    def _dst_x(e: dict) -> float:
        return pos_x[e["to"]] + node_w[e["to"]] / 2 + port_off[(id(e), "dst")]

    def _lane_gaps(e: dict) -> tuple[int, int]:
        lu, lv = layer[e["from"]], layer[e["to"]]
        if _is_back(e):
            return (lu - 1 if lu > 0 else 0), (lv - 1 if lv > 0 else 0)
        return lu, lv - 1

    # 每个层间隙的水平段共用通道池：相邻边 + 长边/回边进出段。
    channels: dict[int, list[tuple[tuple, tuple[int, str]]]] = {}
    for e in adj_edges:
        sx, tx = _src_x(e), _dst_x(e)
        key = (min(sx, tx), max(sx, tx), e["from"], e["to"], e["kind"])
        channels.setdefault(layer[e["from"]], []).append((key, (id(e), "adj")))
    for e in lane_edges:
        src_gap, dst_gap = _lane_gaps(e)
        sx, tx, lx = _src_x(e), _dst_x(e), _lane_x(e)
        key_s = (min(sx, lx), max(sx, lx), e["from"], e["to"], e["kind"], "src")
        key_d = (min(lx, tx), max(lx, tx), e["from"], e["to"], e["kind"], "dst")
        channels.setdefault(src_gap, []).append((key_s, (id(e), "src")))
        channels.setdefault(dst_gap, []).append((key_d, (id(e), "dst")))

    gap_after = {
        lev: max(64, 24 * len(channels.get(lev, [])) + 28) for lev in levels[:-1]
    }
    row_y: dict[int, int] = {}
    y = GRAPH_MARGIN
    for lev in levels:
        row_y[lev] = y
        y += NODE_H + gap_after.get(lev, 0)
    content_h = y + GRAPH_MARGIN
    pos = {ref: (pos_x[ref], row_y[layer[ref]]) for ref in nodes}

    channel_y: dict[tuple[int, str], float] = {}
    for lev, items in channels.items():
        items.sort(key=lambda it: it[0])
        top = row_y[lev] + NODE_H
        gap = gap_after[lev]
        for i, (_, key) in enumerate(items):
            channel_y[key] = top + gap * (i + 1) / (len(items) + 1)

    def _edge_title(e: dict) -> str:
        return (
            f'{e["from"]} → {e["to"]}（{KIND_LABELS[e["kind"]]}）'
            f'来源：{e["source"]} · 核验：{e["last_verified_at"]}'
        )

    def _tag(x: float, y0: float, label: str, anchor: str) -> str:
        w = len(label) * 11 + 8
        rx = x - w / 2 if anchor == "middle" else x - 4
        return (
            f'<rect x="{rx:.1f}" y="{y0 - 9:.1f}" width="{w}" height="16" '
            'rx="2" class="edge-tag-bg"/>'
            f'<text x="{x:.1f}" y="{y0 + 4:.1f}" text-anchor="{anchor}" '
            f'class="edge-label">{_esc(label)}</text>'
        )

    parts = [
        f'<svg viewBox="0 0 {width} {content_h}" width="{width}" height="{content_h}" '
        'role="img" aria-label="分层依赖图">',
        "<defs>",
    ]
    for kind in ("depends_on", "implements"):
        parts.append(
            f'<marker id="arrow-{kind}" viewBox="0 0 10 10" refX="9" refY="5" '
            f'markerWidth="6" markerHeight="6" orient="auto-start-reverse">'
            f'<path d="M 0 0 L 10 5 L 0 10 z" class="arrow-{kind}"/></marker>'
        )
    parts.append("</defs>")
    for idx, lev in enumerate(levels):
        if idx % 2 == 1:
            parts.append(
                f'<rect x="{GRAPH_MARGIN - 8}" y="{row_y[lev] - 8}" '
                f'width="{content_w + 16}" height="{NODE_H + 16}" '
                'rx="2" class="stratum"/>'
            )

    tags: list[str] = []
    for e in adj_edges:
        u, v = pos[e["from"]], pos[e["to"]]
        sx, tx = _src_x(e), _dst_x(e)
        cy = channel_y[(id(e), "adj")]
        d = _rounded_path([(sx, u[1] + NODE_H), (sx, cy), (tx, cy), (tx, v[1])])
        parts.append(
            f'<path d="{d}" class="edge {e["kind"]}" '
            f'marker-end="url(#arrow-{e["kind"]})"><title>{_esc(_edge_title(e))}</title></path>'
        )
        label = KIND_LABELS[e["kind"]]
        if abs(tx - sx) >= 34:
            tags.append(_tag((sx + tx) / 2, cy, label, "middle"))
        else:
            tags.append(_tag(max(sx, tx) + 10, cy, label, "start"))

    for e in lane_edges:
        u, v = pos[e["from"]], pos[e["to"]]
        src_side, dst_side = side_of[id(e)]
        sx, tx, lx = _src_x(e), _dst_x(e), _lane_x(e)
        sy = channel_y[(id(e), "src")]
        dy = channel_y[(id(e), "dst")]
        start = (sx, u[1] if src_side == "top" else u[1] + NODE_H)
        end = (tx, v[1] if dst_side == "top" else v[1] + NODE_H)
        points = [start, (sx, sy), (lx, sy), (lx, dy), (tx, dy), end]
        is_back = _is_back(e)
        cls = f'edge {e["kind"]}' + (" back" if is_back else "")
        d = _rounded_path(points)
        parts.append(
            f'<path d="{d}" class="{cls}" '
            f'marker-end="url(#arrow-{e["kind"]})"><title>{_esc(_edge_title(e))}</title></path>'
        )
        if is_back:
            midy = (sy + dy) / 2
            tags.append(
                f'<g transform="rotate(-90 {lx:.1f} {midy:.1f})">'
                f'<rect x="{lx - 15:.1f}" y="{midy - 8:.1f}" width="30" height="16" '
                'rx="2" class="edge-tag-bg"/>'
                f'<text x="{lx:.1f}" y="{midy + 4:.1f}" text-anchor="middle" '
                'class="lane-label">回边</text></g>'
            )
        elif abs(lx - tx) >= 34:
            tags.append(_tag((lx + tx) / 2, dy, KIND_LABELS[e["kind"]], "middle"))
        else:
            tags.append(_tag(lx + 10, dy, KIND_LABELS[e["kind"]], "start"))

    for lev in levels:
        for ref in groups[lev]:
            x, y0 = pos[ref]
            w = node_w[ref]
            known = ref in known_refs
            klass = "node" if known else "node ghost"
            tip = ref if known else f"{ref}（幽灵端点：本页无对应条目）"
            parts.append(f'<g><title>{_esc(tip)}</title>')
            parts.append(
                f'<rect x="{x}" y="{y0}" width="{w}" height="{NODE_H}" '
                f'class="{klass}"/>'
            )
            if known:
                parts.append(
                    f'<text x="{x + w // 2}" y="{y0 + 27}" text-anchor="middle" '
                    f'class="node-label">{_esc(_fit_text(ref, w))}</text></g>'
                )
            else:
                parts.append(
                    f'<text x="{x + w // 2}" y="{y0 + 19}" text-anchor="middle" '
                    f'class="node-label">{_esc(_fit_text(ref, w))}</text>'
                    f'<text x="{x + w // 2}" y="{y0 + 34}" text-anchor="middle" '
                    'class="ghost-label">幽灵端点</text></g>'
                )

    parts.extend(tags)
    parts.append("</svg>")
    return "\n".join(parts)


def render_html(data: dict, generated_at: str) -> str:
    """生成单文件只读页面：全部外部文本转义，仅 item.url 可成链接。"""
    meta = data["meta"]
    edges = _dedupe_edges(data["relations"])
    known_refs = {ref for item in data["items"] for ref in item["refs"]}
    grouped = _section_items(data)
    slug = meta.get("slug", "")
    updated = meta.get("updated_at", "")
    out: list[str] = [
        "<!doctype html>",
        '<html lang="zh-CN"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        "<title>watch-list 只读查看页</title>",
        "<style>",
        _STYLE,
        "</style></head><body>",
        '<header class="masthead"><div class="wrap">',
        f'<p class="mast-kicker mono">{_esc(slug)}</p>',
        "<h1>watch-list</h1>",
        '<p class="mast-sub">仓库观察台账：活跃待办、等待项与近期已完成的只读快照。</p>',
        '<ul class="tally">',
    ]
    for section in SECTIONS:
        active = ' class="is-active"' if section == "active" else ""
        out.append(
            f'<li{active}><span class="num">{len(grouped[section])}</span>'
            f'<span class="lbl">{_esc(SECTION_LABELS[section])}</span></li>'
        )
    out.extend([
        "</ul>",
        '<p class="stamp">'
        f'<span>页面生成时间 {_esc(generated_at)}</span>'
        f'<span>数据更新时间 {_esc(updated)}</span>'
        f'<span>关系边 {len(edges)}</span></p>',
        "</div></header>",
        '<main class="wrap">',
        '<section class="meta-band" aria-label="元数据"><dl class="meta">',
        _kv("页面生成时间", generated_at, "meta-row"),
        _kv("仓库标识", slug, "meta-row"),
        _kv("来源", meta.get("source", ""), "meta-row"),
        _kv("更新时间", updated, "meta-row"),
        _kv("基线提交", meta.get("baseline_commit", ""), "meta-row"),
        _kv("当前集群", meta.get("ws", ""), "meta-row"),
        _kv("备注", meta.get("notes", ""), "meta-row"),
        _kv("提醒冷却", meta.get("cooldown", ""), "meta-row"),
        "</dl></section>",
    ])

    for section in SECTIONS:
        mark = "mark" + (f" {section}" if section in ("waiting", "done") else "")
        out.append(
            f'<section class="section"><div class="section-head">'
            f'<span class="{mark}"></span><h2>{_esc(SECTION_LABELS[section])}</h2>'
            f'<span class="count">{len(grouped[section])}</span></div>'
        )
        if not grouped[section]:
            out.append('<p class="empty">本区暂无条目</p></section>')
            continue
        for item in grouped[section]:
            refs = item["refs"]
            stale = _stale_mark(item.get("last_verified_at", ""), generated_at)
            state_css = "badge-state" + (f" {section}" if section in ("waiting", "done") else "")
            out.extend([
                '<article class="entry"><header class="entry-head">',
                f'<p class="refs">{_esc(" / ".join(refs))}</p>',
                _badge(item.get("type", ""), "badge-type"),
                _badge(item.get("state", ""), state_css),
            ])
            if stale:
                out.append(_badge(stale, "badge-stale"))
            out.append("</header><dl class=\"facts\">")
            out.append(_kv("最后事实", item.get("last_fact", ""), "fact fact-wide"))
            out.append(_kv("下一步/触发", item.get("next", ""), "fact"))
            out.append(_kv("来源", item.get("source", ""), "fact"))
            out.append(_kv("最后核验时间", item.get("last_verified_at", ""), "fact"))
            url = item.get("url")
            safe = _safe_url(url)
            if safe:
                out.append(
                    '<div class="fact"><dt>链接</dt><dd>'
                    f'<a href="{_esc(safe)}" rel="noopener noreferrer">{_esc(safe)}</a>'
                    "</dd></div>"
                )
            elif url:
                out.append(_kv("链接（非 http/https，不成链接）", url, "fact"))
            out.append("</dl>")
            deps = _inline_lines(refs, edges)
            if deps:
                out.append('<ul class="deps">')
                for verb, ref in deps:
                    out.append(
                        f'<li><span class="verb">{_esc(verb)}</span> '
                        f'<span class="ref">{_esc(ref)}</span></li>'
                    )
                out.append("</ul>")
            out.append("</article>")
        out.append("</section>")

    out.extend([
        '<section class="section"><div class="section-head">'
        f'<h2>关系表</h2><span class="count">{len(edges)}</span></div>',
        '<div class="table-wrap"><table><thead><tr><th>from</th><th>kind</th><th>to</th>'
        "<th>source</th><th>last_verified_at</th></tr></thead><tbody>",
    ])
    if not edges:
        out.append('<tr><td colspan="5">暂无关系边</td></tr>')
    for edge in edges:
        out.append(
            f'<tr><td class="ref">{_esc(edge["from"])}</td>'
            f'<td><span class="kind kind-{_esc(edge["kind"])}">'
            f'{_esc(edge["kind"])}</span></td>'
            f'<td class="ref">{_esc(edge["to"])}</td>'
            f'<td>{_esc(edge["source"])}</td>'
            f'<td>{_esc(edge["last_verified_at"])}</td></tr>'
        )
    out.extend([
        "</tbody></table></div></section>",
        '<section class="section"><div class="section-head">'
        f'<h2>分层依赖图</h2><span class="count">{len(edges)}</span></div>',
        '<p class="graph-note">自上而下分层：箭头从 from 指向 to；'
        '跨层边与环上回边走右侧通道，悬停可看来源与核验时间。</p>',
        '<ul class="legend"><li><i class="dep"></i>依赖</li>'
        '<li><i class="impl"></i>实现</li><li><i class="ghost"></i>幽灵端点</li>'
        '<li><i class="back"></i>回边（环）</li></ul>',
        '<div class="graph-wrap">' + _render_svg(edges, known_refs) + "</div></section>",
        '<footer class="foot">只读快照：数据以 watch-list.json 为准，由 coherd watch-list 生成。</footer>',
        "</main></body></html>",
    ])
    return "\n".join(out)


def generate_page(slug: str, generated_at: str) -> Path:
    """open 的唯一路径：加载 → 渲染 → 原子写缓存；不写数据、不回退旧缓存。"""
    path = data_path(slug)
    data = load_watch_list(path)
    target = cache_path(slug)
    atomic_write(target, render_html(data, generated_at))
    return target
