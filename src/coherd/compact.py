"""coherd.compact — 会话治理：给 peer 发 `/compact` + 契约重载两条独立消息。

为什么是**两条**独立投递而不是一条：
  pi 的 `/compact [instructions]` 中 texts 只是**摘要聚焦提示**，不是压缩后的后续指令
  （pi docs/compaction.md）。因此 `/compact 重载coherd契约` 不会让对端压缩后去读契约文件，
  摘要里只是出现契约字样。必须压缩完成后再发一条普通消息让其重读契约。

为什么封装在 CLI 里而不是让 agent 直接 `herdr agent prompt`：
  CONTRACT §2 规定 peer 通信唯一合法通道是 `coherd feedback` / `coherd notify`；
  `roles/coordinator.md` 严禁 agent 绕过协议直调 `herdr agent prompt`。把 `/compact`
  封进 CLI 就无需为会话治理在契约里开一个「直调 herdr」的口子——通道仍唯一。

本条属于 §12「一次性运维动作」：不产生工作区 diff，只治理 peer 进程自身的上下文。
"""

from __future__ import annotations

import time
from collections.abc import Callable

from .push import Sender, send_prompt

# 压缩后的契约重载指令：明确「读哪些文件 + 读完做什么」，避免对端压缩后无目标漂移。
RELOAD_MSG = (
    "重新加载 coherd 契约：读 ~/.config/coherd/CONTRACT.md 与你自己角色的 "
    "~/.config/coherd/<role>.md 正文，恢复角色身份与条款记忆；"
    "读完后 coherd notify <ws>-coordinator \"standby\"，随即转 idle 待机。"
    "本消息只是会话治理，不是任务分派。"
)

# 压缩指令：聚焦提示只决定摘要保留什么，不产生后续动作（见模块 docstring）。
COMPACT_MSG = "/compact 会话治理：保留角色身份、在途任务、未闭环的 DoD 与 verdict"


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
