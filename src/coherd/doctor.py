"""coherd.doctor — `coherd doctor` 按需只读健康检查的纯逻辑（issue #24）。

全部接受显式参数（agents / event_lines / now / notes），不读环境、不写任何文件：
  - 审计日志事件行解析（跳过损坏行）
  - 按 (role, index) 统计各槽位最近活动时间；无记录 unknown；超 120 分钟标 stale
  - 从 herdr agent list 快照列 blocked 槽位
  - 输出固定三条局限性注记（发送侧审计 / 非实时 / 仅供人工）
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

from .push import CONTRACT_ROLES, parse_agent_name

# 静默阈值固定 120 分钟（spec D1：沿用 docs/activity.md 软判据，不加配置项）
DEFAULT_SILENCE_MINUTES = 120


def _as_index(value: object) -> int:
    """槽位编号：正整数原样，缺省/非法按 1（旧事件行无 index 字段，spec D5）。"""
    if isinstance(value, int) and not isinstance(value, bool) and value >= 1:
        return value
    return 1


def _parse_ts(value: object) -> datetime | None:
    """UTC ISO8601 时间戳解析；非法或缺省返回 None。"""
    if not isinstance(value, str) or not value:
        return None
    raw = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def parse_events(lines: list[str]) -> tuple[list[dict], int]:
    """解析审计日志行；返回 (有效事件, 损坏行数)。损坏行跳过不崩溃。"""
    events: list[dict] = []
    bad = 0
    for raw in lines:
        if not raw.strip():
            continue
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            bad += 1
            continue
        if not isinstance(obj, dict):
            bad += 1
            continue
        ts = _parse_ts(obj.get("ts"))
        frm = obj.get("from") if isinstance(obj.get("from"), str) else ""
        to = obj.get("to") if isinstance(obj.get("to"), str) else ""
        if ts is None or not (frm or to):
            bad += 1
            continue
        events.append(
            {
                "from": frm,
                "from_index": _as_index(obj.get("from_index")),
                "to": to,
                "to_index": _as_index(obj.get("to_index")),
                "ts": ts,
            }
        )
    return events, bad


def _slot_display(role: str, index: int) -> str:
    return role if index == 1 else f"{role}#{index}"


def _slot_of_agent(a: dict, ws: str) -> tuple[str, int] | None:
    """herdr agent list 全局快照中的 agent → 本 ws 槽位 key；非本 ws / 非契约角色返回 None。"""
    name = a.get("name")
    if not isinstance(name, str) or not name:
        return None
    if not (name.startswith(f"{ws}-") or a.get("workspace_id") == ws):
        return None
    ident = parse_agent_name(name, ws)
    if ident.role not in CONTRACT_ROLES:
        return None
    return ident.role, ident.index


def _blocked_names(agents: list[dict], ws: str) -> list[str]:
    names: list[str] = []
    for a in agents:
        if not isinstance(a, dict) or a.get("agent_status") != "blocked":
            continue
        if _slot_of_agent(a, ws) is None:
            continue
        name = a.get("name")
        if isinstance(name, str) and name:
            names.append(name)
    return sorted(names)


def render_report(
    *,
    ws: str,
    agents: list[dict],
    event_lines: list[str],
    now: datetime,
    notes: list[str] | tuple[str, ...] = (),
    agents_available: bool = True,
) -> str:
    """生成人类可读的健康检查报告文本（含三条固定局限性注记与降级说明）。"""
    lines = [f"coherd doctor (ws={ws})"]
    lines.extend(notes)
    events, bad = parse_events(event_lines)
    if bad:
        lines.append(f"降级: 跳过 {bad} 条损坏审计记录")

    # 按 (role, index) 统计各槽位最近活动时间（发送方与接收方均算）
    last: dict[tuple[str, int], datetime] = {}
    for ev in events:
        for side, idx in (("from", ev["from_index"]), ("to", ev["to_index"])):
            name = ev[side]
            if not name or name not in CONTRACT_ROLES:
                continue
            key = (name, idx)
            if key not in last or ev["ts"] > last[key]:
                last[key] = ev["ts"]

    # 槽位集合 = 审计日志出现过的角色编号 ∪ 状态快照 agent 名单
    slots = set(last)
    for a in agents:
        if not isinstance(a, dict):
            continue
        key = _slot_of_agent(a, ws)
        if key is not None:
            slots.add(key)

    lines.append(f"槽位最近活动（阈值 {DEFAULT_SILENCE_MINUTES} 分钟，超时标 stale）:")
    if not slots:
        lines.append("  (无槽位记录)")
    for role, idx in sorted(slots):
        disp = _slot_display(role, idx)
        ts = last.get((role, idx))
        if ts is None:
            lines.append(f"  {disp}  unknown（无记录）")
            continue
        mins = max(0, int((now - ts).total_seconds() // 60))
        stamp = ts.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        if mins > DEFAULT_SILENCE_MINUTES:
            lines.append(
                f"  {disp}  stale: 最后活动 {stamp}"
                f"（{mins} 分钟前，超过 {DEFAULT_SILENCE_MINUTES} 分钟）"
            )
        else:
            lines.append(f"  {disp}  最后活动 {stamp}（{mins} 分钟前）")

    lines.append("blocked 槽位（状态快照近似）:")
    if not agents_available:
        lines.append("  (状态快照不可用，blocked 不可知)")
    else:
        blocked = _blocked_names(agents, ws)
        if blocked:
            lines.extend(f"  {n}" for n in blocked)
        else:
            lines.append("  (无 blocked)")

    lines.extend(
        [
            "局限性注记:",
            "  - 审计日志只有发送侧记录，不含送达结果（accepted 不落盘）",
            "  - 读数为快照，非实时",
            "  - 仅供人工按需排查，不构成 agent 侧活性判定授权（活性判定归用户）",
        ]
    )
    return "\n".join(lines)
