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


def _field(label: str, value: object, css: str = "") -> str:
    cls = f' class="{css}"' if css else ""
    return f'<div{cls}><span class="k">{_esc(label)}</span><span class="v">{_esc(value)}</span></div>'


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
        return " · 超期未核验（超过 14 天）"
    if age > timedelta(days=7):
        return " · 陈旧（超过 7 天未核验）"
    return ""


def _inline_lines(refs: list[str], edges: list[dict]) -> list[str]:
    lines: list[str] = []
    for ref in refs:
        for edge in edges:
            other = _esc(edge["to"])
            if edge["from"] == ref:
                verb = "阻塞于" if edge["kind"] == "depends_on" else "实现"
                lines.append(f"{verb} {other}")
            if edge["to"] == ref:
                verb = "阻塞" if edge["kind"] == "depends_on" else "被实现"
                lines.append(f"{verb} {_esc(edge['from'])}")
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
    if not edges:
        return '<p class="empty">（无关系边）</p>'
    nodes = sorted({e["from"] for e in edges} | {e["to"] for e in edges})
    back = _back_edges(nodes, edges)
    edges = [e for e in edges if (e["from"], e["to"], e["kind"]) not in back]
    layer = _layers(nodes, edges, back)
    groups: dict[int, list[str]] = {}
    for node in nodes:
        groups.setdefault(layer[node], []).append(node)
    max_layer = max(groups)
    width = max(760, 240 + max(len(v) for v in groups.values()) * 220)
    height = 100 + (max_layer + 1) * 110
    positions: dict[str, tuple[int, int]] = {}
    parts = [
        f'<svg viewBox="0 0 {width} {height}" width="{width}" height="{height}" '
        'role="img" aria-label="依赖关系图">',
        '<defs><marker id="dep-arrow" viewBox="0 0 10 10" refX="9" refY="5" '
        'markerWidth="6" markerHeight="6" orient="auto-start-reverse">'
        '<path d="M 0 0 L 10 5 L 0 10 z" class="arrow"/></marker></defs>',
    ]
    for lev in sorted(groups):
        for idx, ref in enumerate(groups[lev]):
            x, y = 30 + idx * 220, 30 + lev * 110
            positions[ref] = (x, y)
            ghost = ref not in known_refs
            dash = ' stroke-dasharray="5 4"' if ghost else ""
            klass = "node ghost" if ghost else "node"
            parts.append(
                f'<rect x="{x}" y="{y}" width="180" height="52" rx="6" '
                f'class="{klass}"{dash}/>'
            )
            parts.append(f'<text x="{x + 8}" y="{y + 22}" class="node-label">{_esc(ref)}</text>')
            if ghost:
                parts.append(f'<text x="{x + 8}" y="{y + 42}" class="ghost-label">幽灵端点</text>')
    for edge in edges:
        x1, y1 = positions[edge["from"]]
        x2, y2 = positions[edge["to"]]
        parts.append(
            f'<line x1="{x1 + 180}" y1="{y1 + 26}" x2="{x2}" y2="{y2 + 26}" '
            f'class="edge" marker-end="url(#dep-arrow)"/>'
        )
        parts.append(
            f'<text x="{(x1 + 180 + x2) // 2}" y="{y1 + 20}" class="edge-label">'
            f'{_esc(edge["kind"])}</text>'
        )
    parts.append("</svg>")
    return "\n".join(parts)


def render_html(data: dict, generated_at: str) -> str:
    """生成单文件只读页面：全部外部文本转义，仅 item.url 可成链接。"""
    meta = data["meta"]
    edges = _dedupe_edges(data["relations"])
    known_refs = {ref for item in data["items"] for ref in item["refs"]}
    out: list[str] = [
        "<!doctype html>",
        '<html lang="zh-CN"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        "<title>watch-list 只读查看页</title>",
        "<style>",
        "body{font-family:system-ui,-apple-system,sans-serif;margin:0 auto;padding:24px;"
        "max-width:1100px;color:#1b1b1b;line-height:1.5}",
        "h1{font-size:1.6rem;margin:0 0 12px}h2{font-size:1.15rem;margin:24px 0 8px}",
        ".meta{display:grid;grid-template-columns:max-content 1fr;gap:2px 12px;"
        "background:#f6f6f6;padding:12px;border-radius:6px}",
        ".meta .k,.field .k{color:#555;font-weight:600}.field{display:flex;gap:8px}"
        ".field .v{white-space:pre-wrap;overflow-wrap:anywhere}",
        "article{border:1px solid #ddd;border-radius:6px;padding:12px;margin:8px 0}",
        ".inline{border-left:3px solid #666;padding-left:8px;margin:6px 0}",
        "table{border-collapse:collapse;width:100%}th,td{border:1px solid #ddd;"
        "padding:4px 8px;text-align:left;vertical-align:top;overflow-wrap:anywhere}",
        "svg{max-width:100%;height:auto}.node{fill:#fff;stroke:#333}.ghost{stroke-dasharray:5 4;"
        "stroke:#888}.node-label,.edge-label,.ghost-label{font-size:11px;fill:#222}",
        ".edge{stroke:#444;stroke-width:1.5}.arrow{fill:#444}.empty{color:#777}",
        "a{color:#0645ad}a:focus-visible{outline:2px solid #0645ad;outline-offset:2px}",
        "</style></head><body>",
        "<h1>watch-list 只读查看页</h1>",
        '<div class="meta">',
        _field("页面生成时间", generated_at),
    ]
    for label, key in (
        ("仓库标识", "slug"),
        ("来源", "source"),
        ("更新时间", "updated_at"),
        ("基线提交", "baseline_commit"),
        ("当前集群", "ws"),
        ("备注", "notes"),
        ("提醒冷却", "cooldown"),
    ):
        out.append(_field(label, meta.get(key, "")))
    out.append("</div>")

    for section in SECTIONS:
        out.append(f"<h2>{_esc(SECTION_LABELS[section])}</h2>")
        items = [i for i in data["items"] if i.get("section") == section]
        if not items:
            out.append('<p class="empty">（空）</p>')
        for item in items:
            refs = item["refs"]
            out.append("<article>")
            out.append(_field("类型", item.get("type", "")))
            out.append(_field("引用标识", " / ".join(refs)))
            out.append(_field("状态", item.get("state", "")))
            url = item.get("url")
            safe = _safe_url(url)
            if safe:
                out.append(
                    f'<div class="field"><span class="k">链接</span>'
                    f'<span class="v"><a href="{_esc(safe)}" '
                    f'rel="noopener noreferrer">{_esc(safe)}</a></span></div>'
                )
            elif url:
                out.append(_field("链接（非 http/https，不成链接）", url))
            out.append(_field("最后事实", item.get("last_fact", "")))
            out.append(_field("下一步/触发", item.get("next", "")))
            out.append(_field("来源", item.get("source", "")))
            out.append(
                _field(
                    "最后核验时间",
                    f'{item.get("last_verified_at", "")}'
                    f'{_stale_mark(item.get("last_verified_at", ""), generated_at)}',
                )
            )
            for line in _inline_lines(refs, edges):
                out.append(f'<div class="inline">{line}</div>')
            out.append("</article>")

    out.append("<h2>关系表</h2>")
    out.append("<table><thead><tr><th>from</th><th>kind</th><th>to</th>"
               "<th>source</th><th>last_verified_at</th></tr></thead><tbody>")
    for edge in edges:
        out.append(
            "<tr><td>"
            + "</td><td>".join(
                _esc(edge[key])
                for key in ("from", "kind", "to", "source", "last_verified_at")
            )
            + "</td></tr>"
        )
    out.append("</tbody></table>")
    out.append("<h2>分层依赖图（按 ref；幽灵虚线，环断边）</h2>")
    out.append(_render_svg(edges, known_refs))
    out.append("</body></html>")
    return "\n".join(out)


def generate_page(slug: str, generated_at: str) -> Path:
    """open 的唯一路径：加载 → 渲染 → 原子写缓存；不写数据、不回退旧缓存。"""
    path = data_path(slug)
    data = load_watch_list(path)
    target = cache_path(slug)
    atomic_write(target, render_html(data, generated_at))
    return target
