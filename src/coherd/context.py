"""coherd.context — 从 pi 会话 jsonl 推导 peer 上下文占用百分比（context_pct）。

只取一个读数：会话 jsonl 中**最后一条** assistant usage 的 totalTokens ÷ 模型
contextWindow × 100。口径要点（issue #32）：
  - totalTokens 是上一次模型请求时的上下文长度，不是此刻实时值；空闲 agent 停在
    上一回合结束时的值，压缩后需下一次请求才反映。
  - 会话文件含全量历史（可达 14 MB），只读尾部若干字节；文件体积 ≠ 上下文。
  - provider + modelId 精确匹配窗口：同一 modelId 在多 provider 窗口可不同（1214 变体）。
    精确未命中时仅在全部 provider 窗口唯一时回落；否则 null（不猜常数）。
"""

from __future__ import annotations

import json
import os
from pathlib import Path

# 只读尾部：最后一条 usage 必在尾部（含大 tool 输出的极端行也远小于 1 MB）
TAIL_BYTES = 1024 * 1024
# agent 配置目录遵循 PI_CODING_AGENT_DIR（未设用默认 ~/.pi/agent），与 install.sh / 扩展同源
PI_AGENT_HOME = Path.home() / ".pi" / "agent"


def agent_home() -> Path:
    """返回当前 agent 配置目录：PI_CODING_AGENT_DIR 优先（支持 ~ 展开），否则默认 ~/.pi/agent。"""
    env = os.environ.get("PI_CODING_AGENT_DIR")
    if env:
        return Path(env).expanduser()
    return Path.home() / ".pi" / "agent"


def _tail_lines(path: Path, max_bytes: int = TAIL_BYTES) -> list[str]:
    """读文件尾部若干字节并按行切分；首行被截断则丢弃（避免半行 JSON 误判）。"""
    try:
        with path.open("rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - max_bytes))
            data = f.read()
    except OSError:
        return []
    lines = data.decode("utf-8", errors="replace").splitlines()
    if size > max_bytes and lines:
        lines = lines[1:]
    return lines


def _last_usage(path: Path) -> tuple[int, str, str] | None:
    """尾部最后一条 message usage → (totalTokens, provider, model)；无则 None。

    model/provider 缺省时回落到时间上不晚于该 message 的最近 model_change 事件。
    """
    total: int | None = None
    provider = model = ""
    for line in reversed(_tail_lines(path)):
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        typ = obj.get("type")
        if total is None and typ == "message":
            msg = obj.get("message")
            if not isinstance(msg, dict):
                continue
            usage = msg.get("usage")
            if not isinstance(usage, dict):
                continue
            tt = usage.get("totalTokens")
            if isinstance(tt, int) and not isinstance(tt, bool):
                total = tt
                provider = msg.get("provider") or ""
                model = msg.get("model") or ""
                if provider and model:
                    break
        elif total is not None and typ == "model_change":
            if not model:
                model = obj.get("modelId") or ""
            if not provider:
                provider = obj.get("provider") or ""
            break
    if total is None:
        return None
    return total, provider, model


def load_windows(home: Path | None = None) -> dict[tuple[str, str], int]:
    """加载 (provider, modelId) → contextWindow；自定义 models.json 覆盖内置 store。

    home 缺省按 agent_home()（遵循 PI_CODING_AGENT_DIR，未设 ~/.pi/agent）。
    """
    if home is None:
        home = agent_home()
    windows: dict[tuple[str, str], int] = {}

    def _add(provider: str, models: object) -> None:
        if not isinstance(models, list):
            return
        for m in models:
            if not isinstance(m, dict):
                continue
            mid, cw = m.get("id"), m.get("contextWindow")
            if isinstance(mid, str) and isinstance(cw, int) and cw > 0:
                windows[(provider, mid)] = cw

    # 内置 store: {provider: {models: [...]}}
    try:
        store = json.loads((home / "models-store.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        store = {}
    if isinstance(store, dict):
        for prov, cfg in store.items():
            if isinstance(cfg, dict):
                _add(prov, cfg.get("models"))

    # 用户自定义: {providers: {name: {models: [...]}}}（后加载，覆盖同名）
    try:
        custom = json.loads((home / "models.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        custom = {}
    providers = custom.get("providers") if isinstance(custom, dict) else None
    if isinstance(providers, dict):
        for prov, cfg in providers.items():
            if isinstance(cfg, dict):
                _add(prov, cfg.get("models"))
    return windows


def resolve_window(
    windows: dict[tuple[str, str], int], provider: str, model: str
) -> int | None:
    """按 provider+modelId 取窗口；缺 provider 命中时仅在全 provider 唯一时回落。"""
    if not model:
        return None
    hit = windows.get((provider, model))
    if hit:
        return hit
    cands = {cw for (_, m), cw in windows.items() if m == model}
    return cands.pop() if len(cands) == 1 else None


def context_pct(session_path: str | None, windows: dict[tuple[str, str], int]) -> float | None:
    """会话文件 → 上下文占用百分比（1 位小数）；任何缺项给 None，不抛错。"""
    if not session_path:
        return None
    usage = _last_usage(Path(session_path))
    if usage is None:
        return None
    total, provider, model = usage
    window = resolve_window(windows, provider, model)
    if not window:
        return None
    return round(total / window * 100, 1)


def status_rows(
    agents: list[dict], windows: dict[tuple[str, str], int] | None = None
) -> list[dict]:
    """herdr agent list 的 agents → coherd status 输出行（追加 context_pct，形如 "47.7%"）。"""
    if windows is None:
        windows = load_windows()
    rows: list[dict] = []
    for a in agents:
        if not isinstance(a, dict):
            continue
        sess = a.get("agent_session")
        sess_path = sess.get("value") if isinstance(sess, dict) else None
        pct = context_pct(sess_path, windows)
        rows.append(
            {
                "name": a.get("name"),
                "status": a.get("agent_status"),
                "cwd": a.get("cwd"),
                "agent": a.get("agent"),
                "context_pct": None if pct is None else f"{pct:.1f}%",
                "pane_id": a.get("pane_id"),
            }
        )
    return rows
