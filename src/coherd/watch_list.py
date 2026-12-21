"""watch-list 数据加载、只读 HTML 渲染与缓存写入（纯标准库）。

数据契约唯一定义处是 roles/watcher.md；本模块只消费数据，不写数据文件、不发网络请求。
展示层无脚本、无外部资源；页面内联行与关系表为事实真值，图仅作补充。
"""

from __future__ import annotations

import hashlib
import html
import json
import os
import re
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
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")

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
.graph-wrap{overflow-x:auto;background:var(--surface);border-top:1px solid var(--rule);border-bottom:1px solid var(--rule);padding:var(--sp-3)}
.graph-wrap svg{display:block;font-family:var(--font-mono)}
.node{fill:var(--surface);stroke:var(--ink);stroke-width:1.25}
.node.ghost{fill:var(--paper);stroke:var(--ghost);stroke-dasharray:5 4}
.node-label{font-family:var(--font-mono);font-size:12px;fill:var(--ink)}
.ghost-label{font-size:11px;fill:var(--ink-2)}
.edge{fill:none;stroke-width:1.5}
.edge.depends_on{stroke:var(--accent)}
.edge.implements{stroke:var(--ok)}
.edge-label{font-size:11px;fill:var(--ink-2)}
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
    """按 roles/watcher.md「仓库标识派生规则」推导 slug（含碰撞短哈希）。"""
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


def load_watch_list(path: Path) -> dict:
    """校验并加载数据文件；缺失 / 损坏 / 版本不符 → WatchListError。"""
    p = Path(path)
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
    version = data.get("schema_version")
    if isinstance(version, bool) or version != 1:
        raise WatchListError(f"schema_version 不符（需 1）: {p}")
    for key, expected in (("meta", dict), ("items", list), ("relations", list)):
        if key not in data:
            raise WatchListError(f"数据结构不合规: {p}: 缺 {key}")
        if not isinstance(data[key], expected):
            raise WatchListError(f"数据结构不合规: {p}: {key} 类型错误")
    meta = data["meta"]
    for key in ("slug", "source", "updated_at", "baseline_commit", "ws", "notes"):
        if not isinstance(meta.get(key), str):
            raise WatchListError(f"数据结构不合规: {p}: meta.{key} 缺失或类型错误")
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
    return data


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


def _render_svg(edges: list[dict], known_refs: set[str]) -> str:
    """静态分层图：节点按 ref，幽灵虚线，回边只断图不断事实。"""
    if not edges:
        return '<p class="empty">暂无关系边</p>'
    nodes = sorted({e["from"] for e in edges} | {e["to"] for e in edges})
    back = _back_edges(nodes, edges)
    edges = [e for e in edges if (e["from"], e["to"], e["kind"]) not in back]
    layer = _layers(nodes, edges, back)
    groups: dict[int, list[str]] = {}
    for node in nodes:
        groups.setdefault(layer[node], []).append(node)
    node_w = {n: min(280, max(140, len(n) * 8 + 24)) for n in nodes}
    node_h, gap_x, gap_y, margin = 40, 72, 24, 24
    row_w = {
        lev: sum(node_w[n] for n in refs) + gap_x * (len(refs) - 1)
        for lev, refs in groups.items()
    }
    width = margin * 2 + max(row_w.values())
    height = margin * 2 + (max(groups) + 1) * node_h + max(groups) * gap_y
    positions: dict[str, tuple[int, int]] = {}
    parts = [
        f'<svg viewBox="0 0 {width} {height}" width="{width}" height="{height}" '
        'role="img" aria-label="依赖关系图">',
        '<defs>',
    ]
    for kind, css in (("depends_on", "depends_on"), ("implements", "implements")):
        parts.append(
            f'<marker id="arrow-{kind}" viewBox="0 0 10 10" refX="9" refY="5" '
            f'markerWidth="6" markerHeight="6" orient="auto-start-reverse">'
            f'<path d="M 0 0 L 10 5 L 0 10 z" class="arrow-{css}"/></marker>'
        )
    parts.append("</defs>")
    for lev in sorted(groups):
        x = margin
        y = margin + lev * (node_h + gap_y)
        for ref in groups[lev]:
            w = node_w[ref]
            positions[ref] = (x, y)
            klass = "node ghost" if ref not in known_refs else "node"
            parts.append(
                f'<rect x="{x}" y="{y}" width="{w}" height="{node_h}" class="{klass}"/>'
            )
            parts.append(
                f'<text x="{x + w // 2}" y="{y + 16}" text-anchor="middle" '
                f'class="node-label">{_esc(ref)}</text>'
            )
            if ref not in known_refs:
                parts.append(
                    f'<text x="{x + w // 2}" y="{y + 31}" text-anchor="middle" '
                    'class="ghost-label">幽灵端点</text>'
                )
            x += w + gap_x
    edge_label = {"depends_on": "依赖", "implements": "实现"}
    for edge in edges:
        x1, y1 = positions[edge["from"]]
        x2, y2 = positions[edge["to"]]
        start = x1 + node_w[edge["from"]]
        parts.append(
            f'<line x1="{start}" y1="{y1 + node_h // 2}" x2="{x2}" '
            f'y2="{y2 + node_h // 2}" class="edge {edge["kind"]}" '
            f'marker-end="url(#arrow-{edge["kind"]})"/>'
        )
        parts.append(
            f'<text x="{(start + x2) // 2}" y="{y1 + node_h // 2 - 5}" '
            f'class="edge-label">{edge_label[edge["kind"]]}</text>'
        )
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
        '<ul class="legend"><li><i class="dep"></i>依赖</li>'
        '<li><i class="impl"></i>实现</li><li><i class="ghost"></i>幽灵端点</li></ul>',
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
