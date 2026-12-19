"""coherd.compact — 会话治理 L2 外部兜底：给 peer 发 `/compact` + 契约重载两条独立消息。

为什么是**两条**独立投递而不是一条：
  pi 的 `/compact [instructions]` 中 texts 只是**摘要聚焦提示**，不是压缩后的后续指令
  （pi docs/compaction.md）。因此 `/compact 重载coherd契约` 不会让对端压缩后去读契约文件，
  摘要里只是出现契约字样。必须压缩完成后再发一条普通消息让其重读契约。

为什么封装在 CLI 里而不是让 agent 直接 `herdr agent prompt`：
  CONTRACT §2 规定 peer 通信唯一合法通道是 `coherd feedback` / `coherd notify`；
  `roles/coordinator.md` 严禁 agent 绕过协议直调 `herdr agent prompt`。把 `/compact`
  封进 CLI 就无需为会话治理在契约里开一个「直调 herdr」的口子——通道仍唯一。

L1 进程内自治理为主路径（`extensions/coherd-governance.ts`），本模块是 L2 兜底：
命令层强制空闲判据（全局任务进度列表无 pending/active，或用户显式 --force）与同 peer 冷却
（记录落 `~/.config/coherd/governance/compact-state.json`）；数值与判据定义处见 docs/governance.md。
本条属于 §12「一次性运维动作」：不产生工作区 diff，只治理 peer 进程自身的上下文。
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from pathlib import Path

from . import tracker as T
from .push import Sender, send_prompt

# 压缩后的契约重载指令：明确「读哪些文件 + 读完做什么」，避免对端压缩后无目标漂移。
# 与启动握手分离：只重读契约，不要求上线确认/回执（不能出现 standby 要求）。
RELOAD_MSG = (
    "重新加载 coherd 契约：读 ~/.config/coherd/CONTRACT.md 与你自己角色的 "
    "~/.config/coherd/<role>.md 正文，恢复角色身份与条款记忆；"
    "读完后即结束本回合待机。本消息只是会话治理重载，不是任务分派。"
)

# 压缩指令：聚焦提示只决定摘要保留什么，不产生后续动作（见模块 docstring）。
COMPACT_MSG = "/compact 会话治理：保留角色身份、在途任务、未闭环的 DoD 与 verdict"

# 外部兜底同 peer 冷却分钟数（定义处 docs/governance.md §3 compactCooldownMinutes）
COMPACT_COOLDOWN_MINUTES = 30


def _state_file(config_home: Path | str | None = None) -> Path:
    root = Path(config_home) if config_home is not None else T.CONFIG_HOME
    return root / "governance" / "compact-state.json"


def has_inflight_tasks(sessions_dir: Path | str | None = None) -> bool:
    """空闲判据（全局保守）：任务进度列表是否仍有 pending/active tracker。

    tracker 记录态即判据（见 docs/governance.md §8）；读取/解析失败的单条跳过不阻塞。
    """
    root = Path(sessions_dir) if sessions_dir is not None else T.SESSIONS_DIR
    if not root.is_dir():
        return False
    for track in sorted(root.glob("*/*.task.md")):
        try:
            data = T.load(track)
        except (ValueError, OSError):
            continue
        if str(data.get("status", "")) in ("pending", "active"):
            return True
    return False


def read_compact_state(config_home: Path | str | None = None) -> dict:
    """读冷却记录；缺失/损坏一律当空表（不阻塞）。"""
    try:
        raw = json.loads(_state_file(config_home).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def in_cooldown(
    peer_agent: str,
    *,
    config_home: Path | str | None = None,
    now: float | None = None,
    cooldown_minutes: float = COMPACT_COOLDOWN_MINUTES,
) -> bool:
    """同 peer 是否在冷却窗口内。"""
    rec = read_compact_state(config_home).get(peer_agent)
    if not isinstance(rec, dict):
        return False
    last = rec.get("last_compact_at")
    if not isinstance(last, (int, float)):
        return False
    cur = time.time() if now is None else now
    return (cur - last) < cooldown_minutes * 60


def record_compact(
    peer_agent: str,
    *,
    config_home: Path | str | None = None,
    now: float | None = None,
) -> None:
    """记录同 peer 最近成功压缩时间；写失败不阻塞（best-effort）。"""
    try:
        state = read_compact_state(config_home)
        state[peer_agent] = {"last_compact_at": time.time() if now is None else now}
        path = _state_file(config_home)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    except (OSError, TypeError, ValueError):
        pass


def check_allowed(
    peer_agent: str,
    *,
    force: bool = False,
    sessions_dir: Path | str | None = None,
    config_home: Path | str | None = None,
    now: float | None = None,
) -> str | None:
    """外部兜底命令层检查：返回拒绝原因（None = 放行）。

    - `force=True`（用户显式触发）→ 越过空闲判据与冷却检查；
    - 否则先查全局任务进度列表（有空闲判据不满足 → 拒），再查同 peer 冷却（窗口内 → 拒）。
    """
    if force:
        return None
    if has_inflight_tasks(sessions_dir):
        return (
            "任务进度列表仍有 pending/active 任务（空闲判据不满足）；"
            "等闭环后重试，或由用户显式加 --force 越过"
        )
    if in_cooldown(peer_agent, config_home=config_home, now=now):
        return (
            f"同一目标 {peer_agent} 在冷却窗口内（{COMPACT_COOLDOWN_MINUTES} 分钟）；"
            "冷却过后再试，或由用户显式加 --force 越过"
        )
    return None


def run(
    peer_agent: str,
    *,
    focus: str | None = None,
    sender: Sender = send_prompt,
    reload_msg: str = RELOAD_MSG,
    settle: float = 0.0,
) -> dict:
    """① 发 `/compact` ② 再发契约重载消息。两条独立投递，顺序不可换。

    - `focus`：摘要聚焦提示，缺省用 COMPACT_MSG 的默认提示。
    - `settle`：两次投递之间的间隔秒数（缺省 0 = 不等）。`herdr agent prompt` 只是把文本
      放进对端输入框，压缩是否完成不由本函数保证；需要确定性时由调用方带 `--wait` 语义
      的送达器或非零 settle 自行控制。
    - 返回两次投递的 accepted 状态，`ok` 表示两条都被收下。
    """
    compact_msg = f"/compact {focus}" if focus else COMPACT_MSG
    accepted_compact = sender(peer_agent, compact_msg)
    # 第一次被拒（多半对端不在 herdr 托管中）→ 第二条也必失败，不空发
    accepted_reload = False
    if accepted_compact:
        if settle > 0:
            time.sleep(settle)
        accepted_reload = sender(peer_agent, reload_msg)
    return {
        "peer_agent": peer_agent,
        "compact_msg": compact_msg,
        "reload_msg": reload_msg,
        "accepted_compact": accepted_compact,
        "accepted_reload": accepted_reload,
        "ok": accepted_compact and accepted_reload,
    }
