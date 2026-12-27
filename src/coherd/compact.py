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
命令层强制空闲判据（对端所在 workspace（由对端名派生）最新会话目录任务进度无 pending/active，或用户显式 --force）与同 peer 冷却
（记录落 `~/.config/coherd/governance/compact-state.json`）；数值与判据定义处见 docs/governance.md。
本条属于 §12「一次性运维动作」：不产生工作区 diff，只治理 peer 进程自身的上下文。
"""

from __future__ import annotations

import json
import os
import subprocess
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
    "读完后继续压缩前的在途动作，确无在途动作时才结束本回合待机。"
    "本消息只是会话治理重载，不是任务分派。"
)

# 压缩指令：聚焦提示只决定摘要保留什么，不产生后续动作（见模块 docstring）。
COMPACT_MSG = "/compact 会话治理：保留角色身份、在途任务、未闭环的 DoD 与 verdict"

# 外部兜底同 peer 冷却分钟数（定义处 docs/governance.md §3 compactCooldownMinutes）
COMPACT_COOLDOWN_MINUTES = 30

# 第二条重载前确认对端压缩完成的有界超时（毫秒）与轮询间隔（定义处 docs/governance.md §8）
COMPACT_WAIT_DONE_TIMEOUT_MS = 90000
COMPACT_POLL_INTERVAL_S = 0.2
# 检测到 compaction 条目后的极短宽限（秒）：让宿主完成事件派发并清压缩状态再投第二条
COMPACT_CONFIRM_GRACE_S = 0.3

# 角色词汇（用于把重载模板里的 <role> 替换为对端实际角色名）
ROLE_WORDS = ("coordinator", "executor", "reviewer", "libero", "orchestrator", "watcher", "led", "dev", "checker")


def role_of(peer_agent: str | None) -> str | None:
    """从对端 agent 名取角色名（**从末段往前**找角色词，避免工作区名含角色词误判）。

    例：`w9-executor-2` → executor；`dev-executor` → executor（而非 dev）；取不到返回 None。
    """
    if not peer_agent:
        return None
    for part in reversed(peer_agent.split("-")):
        if part in ROLE_WORDS:
            return part
    return None


def render_reload_msg(peer_agent: str | None) -> str:
    """按对端实际角色名渲染重载文本（<role> 占位符替换；无法解析回退「角色」）。"""
    return RELOAD_MSG.replace("<role>", role_of(peer_agent) or "角色")


def _pi_session_value(agents: list, peer_agent: str) -> str | None:
    """从 agents 列表定位对端并取 pi 会话记录路径；非 pi 类型一律不认（避免白等超时）。"""
    for a in agents:
        if not (isinstance(a, dict) and a.get("name") == peer_agent):
            continue
        sess = a.get("agent_session")
        if not isinstance(sess, dict):
            return None
        agent_type = sess.get("agent") or a.get("agent") or sess.get("kind") or a.get("kind")
        if agent_type != "pi":
            return None
        v = sess.get("value")
        return v if isinstance(v, str) and v else None
    return None


def _agent_list_via_cli() -> list:
    """无 HERDR_SOCKET_PATH 时回退宿主 CLI：`herdr agent list`（{"result":{"agents":[...]}}）。"""
    try:
        proc = subprocess.run(
            ["herdr", "agent", "list"], capture_output=True, text=True, timeout=10
        )
        if proc.returncode != 0:
            return []
        raw = json.loads(proc.stdout or "{}")
    except Exception:  # noqa: BLE001 — 任何异常都等于取不到名单
        return []
    if not isinstance(raw, dict):
        return []
    return (raw.get("result") or {}).get("agents") or []


def peer_session_path(peer_agent: str) -> str | None:
    """取对端 pi 会话记录文件路径（agent_session.value）；仅接受 pi 类型会话，取不到 None。

    有 `HERDR_SOCKET_PATH` → 直连 agent.list；无该 env（普通 shell 调用 L2）→ 回退
    `herdr agent list` CLI 查询（取不到/非 pi → None，由调用方发送前预检拒绝）。
    """
    sock = os.environ.get("HERDR_SOCKET_PATH")
    if sock:
        try:
            from .client import agent_list

            agents = agent_list(sock)
        except Exception:  # noqa: BLE001 — 任何异常都等于取不到路径
            return None
    else:
        agents = _agent_list_via_cli()
    return _pi_session_value(agents, peer_agent)


def _scan_compaction(
    session_path: str, start_offset: int, scan_pos: int
) -> tuple[bool, int, bool]:
    """增量扫描 start_offset 之后新增段的 `type=compaction` 条目。

    返回 `(found, next_scan_pos, ok)`：仅读取上次已消费完整行之后的新字节，末尾不完整
    半行留待下轮续读（scan_pos 单调推进，不重复读旧段）；`ok=False` = 截断/轮转
    （文件大小 < start_offset）或偏移记录失败/读取失败 → 无法确认（不得回退文件头重扫）。
    """
    if start_offset < 0:
        return False, scan_pos, False
    try:
        size = os.path.getsize(session_path)
    except OSError:
        return False, scan_pos, False
    if size < start_offset:
        return False, scan_pos, False  # 截断/轮转：旧内容可能已丢失，判无法确认
    if scan_pos < start_offset or scan_pos > size:
        scan_pos = start_offset  # 仅在新段内回退（不会触及 start_offset 之前旧内容）
    try:
        with open(session_path, "rb") as f:
            f.seek(scan_pos)
            data = f.read()
    except OSError:
        return False, scan_pos, False
    last_nl = data.rfind(b"\n")
    if last_nl == -1:
        return False, scan_pos, True  # 只有半行，等补全
    complete = data[: last_nl + 1]
    next_pos = scan_pos + len(complete)
    for raw in complete.decode("utf-8", errors="replace").splitlines():
        raw = raw.strip()
        if not raw:
            continue
        try:
            obj = json.loads(raw)
        except ValueError:
            continue
        if isinstance(obj, dict) and obj.get("type") == "compaction":
            return True, next_pos, True
    return False, next_pos, True


def wait_compact_entry(
    session_path: str | None,
    start_offset: int = 0,
    *,
    timeout_ms: int = COMPACT_WAIT_DONE_TIMEOUT_MS,
    poll_interval: float = COMPACT_POLL_INTERVAL_S,
    grace_s: float = COMPACT_CONFIRM_GRACE_S,
    now_fn: Callable[[], float] = time.monotonic,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> bool:
    """等对端 pi 会话 jsonl 新增 `type=compaction` 条目（确定性落盘判据，有界超时）。

    - 只看 `start_offset` 之后的新增段：发送前已有的旧 compaction 条目/旧 idle 状态都不算；
    - 增量扫描（`_scan_compaction`）：仅读上次已消费完整行之后的新字节，半行下轮续读；
    - 截断/轮转（大小回退到 `start_offset` 之下）或偏移记录失败（<0）→ 未确认 False，
      不回退文件头重扫；
    - 不看 agent 状态（idle / done 均可接收，不存在排除 done 的误超时）；
    - 检出条目后再睡极短宽限（`grace_s`，经验值默认 0.3s）让宿主完成事件派发并清压缩
      状态；宽限受剩余超时预算截断（总等待不超过 `timeout_ms`）；
    - 无会话文件（非 pi / 无会话）或超时 → False（无法确认完成）。
    """
    if not session_path or start_offset < 0:
        return False
    deadline = now_fn() + timeout_ms / 1000.0
    scan_pos = start_offset
    while True:
        found, scan_pos, ok = _scan_compaction(session_path, start_offset, scan_pos)
        if not ok:
            return False
        if found:
            grace = min(grace_s, max(0.0, deadline - now_fn()))
            if grace > 0:
                sleep_fn(grace)
            return True
        remaining = deadline - now_fn()
        if remaining <= 0:
            return False
        sleep_fn(min(poll_interval, remaining))


def make_compact_done_waiter(
    peer_agent: str,
    *,
    timeout_ms: int = COMPACT_WAIT_DONE_TIMEOUT_MS,
    poll_interval: float = COMPACT_POLL_INTERVAL_S,
    grace_s: float = COMPACT_CONFIRM_GRACE_S,
    session_path_fn: Callable[[str], str | None] = peer_session_path,
    now_fn: Callable[[], float] = time.monotonic,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> Callable[[str], bool]:
    """构造「确认对端压缩完成」等待回调。

    在 `/compact` 发送**前**记录对端会话文件当前大小作为偏移；回调被调用时只等该偏移之后
    新增的 `type=compaction` 条目（有界超时）。无会话文件 → 回调立即 False（无法确认）；
    偏移记录失败（getsize 抛错）→ 置 -1 同样判无法确认（不回退文件头重扫）。
    """
    session_path = session_path_fn(peer_agent)
    start_offset = -1
    if session_path:
        try:
            start_offset = os.path.getsize(session_path)
        except OSError:
            start_offset = -1

    def _wait(_peer_agent: str) -> bool:
        return wait_compact_entry(
            session_path,
            start_offset,
            timeout_ms=timeout_ms,
            poll_interval=poll_interval,
            grace_s=grace_s,
            now_fn=now_fn,
            sleep_fn=sleep_fn,
        )

    return _wait


def _state_file(config_home: Path | str | None = None) -> Path:
    root = Path(config_home) if config_home is not None else T.CONFIG_HOME
    return root / "governance" / "compact-state.json"


def ws_from_peer(peer_agent: str | None) -> str | None:
    """从对端 agent 名派生目标 workspace 短号（协议 `${ws}-<role>[-<n>]`，ws 可含 `-`）。

    从右找角色词（同 role_of 逆序逻辑）定位其下标 i；ws = 角色词左侧部分（`-` 连接）。
    例：`wez-executor` → wez；`w1-x-executor-2` → w1-x；`dev-executor` → dev；
    无角色词或无 ws 前缀（角色词在首位 / 仅有角色名）→ None。
    """
    if not peer_agent:
        return None
    parts = peer_agent.split("-")
    for i in range(len(parts) - 1, -1, -1):
        if parts[i] in ROLE_WORDS:
            return "-".join(parts[:i]).lower() or None
    return None


def _ws_from_peer_or_env(peer_agent: str | None, ws: str | None = None) -> str | None:
    """目标 ws：对端名派生优先（env/显式 ws 仅作无法派生时回退，不得覆盖对端 ws）。"""
    peer_ws = ws_from_peer(peer_agent)
    if peer_ws:
        return peer_ws
    raw = ws or os.environ.get("HERDR_WORKSPACE_ID", "") or (peer_agent or "").split("-")[0]
    raw = raw.strip().lower()
    return raw or None


def has_inflight_tasks(
    sessions_dir: Path | str | None = None, ws: str | None = None
) -> bool:
    """空闲判据：**对端所在 workspace（由对端名派生）最新会话目录**的任务进度是否仍有 pending/active。

    范围仅该 ws 最新 session 目录，**比 `coherd task list --ws <ws>`（扫描该 ws 全部 session）更窄**：
    其他 ws 与同 ws 旧 session 的残留**不计**（task list 仍会显示）；无该会话目录 → 视为无在途。
    `ws` 应由调用方经 `_ws_from_peer_or_env` 派生（对端名优先）；仍缺则保守回退全局扫描。
    **解析/读取失败 fail-safe**：损坏的 tracker 不得当作「无在途」放行，一律视为阻断
    （返回 True，除非用户 --force）。
    """
    root = Path(sessions_dir) if sessions_dir is not None else T.SESSIONS_DIR
    if not root.is_dir():
        return False
    ws_norm = (ws or os.environ.get("HERDR_WORKSPACE_ID", "")).strip().lower()
    if ws_norm:
        if not T.ID_RE.match(ws_norm):
            return False
        cands = [p for p in root.glob(f"{ws_norm}-*/") if p.is_dir()]
        if not cands:
            return False
        tracks = sorted(sorted(cands)[-1].glob("*.task.md"))
    else:
        tracks = sorted(root.glob("*/*.task.md"))  # 保守回退（调用方应派生 ws）
    for track in tracks:
        try:
            data = T.load(track)
        except (ValueError, OSError):
            return True  # fail-safe: 无法解析 → 视为在途阻断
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
    force: bool = False,
) -> None:
    """记录同 peer 最近成功压缩时间（含 --force 用户显式触发标记）；写失败不阻塞（best-effort）。"""
    try:
        state = read_compact_state(config_home)
        state[peer_agent] = {
            "last_compact_at": time.time() if now is None else now,
            "force": bool(force),
        }
        path = _state_file(config_home)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    except (OSError, TypeError, ValueError):
        pass


def check_allowed(
    peer_agent: str,
    *,
    force: bool = False,
    ws: str | None = None,
    sessions_dir: Path | str | None = None,
    config_home: Path | str | None = None,
    now: float | None = None,
) -> str | None:
    """外部兜底命令层检查：返回拒绝原因（None = 放行）。

    - `force=True`（用户显式触发）→ 越过空闲判据与冷却检查；
    - 否则先查**对端所在 workspace（由对端名派生）最新会话目录**的任务进度（有在途 → 拒；
      比 `coherd task list` 扫描该 ws 全部 session 更窄、旧 session 残留不计），
      再查同 peer 冷却（窗口内 → 拒）；ws 对端名派生优先，env/显式 ws 仅回退。
    """
    if force:
        return None
    ws_norm = _ws_from_peer_or_env(peer_agent, ws)
    if has_inflight_tasks(sessions_dir, ws_norm):
        return (
            "对端所在 workspace 最新会话目录的任务进度列表仍有 pending/active 任务或存在无法解析的任务记录"
            "（空闲判据不满足/fail-safe 阻断）；等闭环后重试，或由用户显式加 --force 越过"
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
    reload_msg: str | None = None,
    settle: float = 0.0,
    wait_compact_done: Callable[[str], bool] | None = None,
) -> dict:
    """① 发 `/compact` ② 再发契约重载消息。两条独立投递，顺序不可换。

    - `focus`：摘要聚焦提示，缺省用 COMPACT_MSG 的默认提示。
    - `reload_msg`：重载文本；缺省按对端 agent 名渲染（`<role>` 替换为实际角色名）。
    - `wait_compact_done`：确认对端压缩完成的回调（如 `make_compact_done_waiter`：等对端
      会话 jsonl 新增 compaction 条目，有界超时）；提供时确认成功才投第二条；返回 False
      （超时/无法确认）→ 不投第二条，`timed_out=True`、`ok=False`（不谎报成功）。
    - `settle`：两次投递之间的间隔秒数（`--settle` 显式覆盖：固定等待，不保证确认完成）。
    - 返回两次投递的 accepted 状态，`ok` 表示两条都被收下。
    """
    if reload_msg is None:
        reload_msg = render_reload_msg(peer_agent)
    compact_msg = f"/compact {focus}" if focus else COMPACT_MSG
    accepted_compact = sender(peer_agent, compact_msg)
    # 第一次被拒（多半对端不在 herdr 托管中）→ 第二条也必失败，不空发
    accepted_reload = False
    timed_out = False
    if accepted_compact:
        if wait_compact_done is not None:
            if not wait_compact_done(peer_agent):
                timed_out = True
        if not timed_out:
            if settle > 0:
                time.sleep(settle)
            accepted_reload = sender(peer_agent, reload_msg)
    return {
        "peer_agent": peer_agent,
        "compact_msg": compact_msg,
        "reload_msg": reload_msg,
        "accepted_compact": accepted_compact,
        "accepted_reload": accepted_reload,
        "timed_out": timed_out,
        "ok": accepted_compact and accepted_reload,
    }
