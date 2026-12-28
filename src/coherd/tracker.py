"""tracker — coherd 任务 tracker 的读写与 YAML frontmatter 手写解析（不依赖 pyyaml）。

body 标准化约定：frontmatter 是权威 schema（11 固定字段，程序读写），frontmatter 之外的
markdown body 为自由上下文（agent 补充），解析器不校验 body。

解析器核心（_parse_frontmatter）≤15 行：按行寻 frontmatter 边界（行首精确 '---'），
逐行 split(': ') 建 dict，支持 `key: |` 块标量（缩进续行拼接）；以行首精确 '---' 判界，
故块内缩进的 '---' 永不误判为边界。
"""

from __future__ import annotations

import os
import re
import time
from datetime import datetime
from pathlib import Path

# 存储根（可用 COHERD_CONFIG_HOME 覆盖，测试隔离用；空串走缺省，与 install.sh 同语义）
CONFIG_HOME = Path(
    os.environ.get("COHERD_CONFIG_HOME") or "~/.config/coherd"
).expanduser()
SESSIONS_DIR = CONFIG_HOME / "sessions"

# frontmatter 固定字段顺序（写入即此序）
FIELDS = (
    "id",
    "ws",
    "created_at",
    "task_name",
    "status",
    "parent_id",
    "parent_spec",
    "objective",
    "dod",
    "output_path",
    "gate",
    "worktree",
)
STATUSES = ("pending", "active", "done")

# id / ws 作文件名与 id 前缀：正则防注入（阻止路径穿越/特殊字符）
ID_RE = re.compile(r"^[a-zA-Z0-9_-]+$")


def _split_blocks(text: str) -> tuple[list[str], str]:
    """按行切 frontmatter 块与正文。边界 = 首行与后继首个行首精确 '---' 的无缩进行。
    块标量续行带 2 空格缩进（见 render_frontmatter），故值内 '---' 永不误判。"""
    lines = text.splitlines()
    if not lines or lines[0] != "---":
        raise ValueError("非法 tracker: 缺少 '---' 分隔的 frontmatter")
    end = next((i for i in range(1, len(lines)) if lines[i] == "---"), None)
    if end is None:
        raise ValueError("非法 tracker: frontmatter 未闭合（缺结尾 '---'）")
    return lines[1:end], "\n".join(lines[end + 1 :])


def _flush_field(key: str, buf: list[str], marker: bool) -> str:
    """收口一个字段值。gate 的 '|' 标记后若无续行 = 值丢失，解析层直接报错。"""
    if key == "gate" and marker and not buf:
        raise ValueError("gate 非法: '|' 块标量无内容（单字标记或值丢失）")
    return "\n".join(buf)


def _parse_frontmatter(block: list[str]) -> dict[str, str]:
    """手写 frontmatter 解析：逐行 split(': ') 建 dict，支持 `|` 块标量（缩进续行拼接）。"""
    data: dict[str, str] = {}
    key, buf, marker = None, [], False
    for line in block:
        if key and (line.startswith(" ") or line.startswith("\t")):  # 块标量续行
            buf.append(line.strip())
            continue
        if ":" not in line:
            continue
        k, _, v = line.partition(":")
        k, v = k.strip(), v.strip()
        if not k or not re.match(r"^[a-zA-Z_]+$", k):
            continue
        if key:
            data[key] = _flush_field(key, buf, marker)
        key, marker = k, v == "|"
        buf = [] if marker else [v]
    if key:
        data[key] = _flush_field(key, buf, marker)
    return data


def render_frontmatter(data: dict, body: str = "") -> str:
    """渲染 frontmatter + body。多行字段用 `key: |` 块标量（一致缩进 2 空格）。body 原样附加。"""
    lines = ["---"]
    for f in FIELDS:
        v = data.get(f, "")
        if not isinstance(v, str):
            v = "" if v is None else str(v)
        if "\n" in v:
            lines.append(f"{f}: |")
            # 空行缩进 2 空格：解析端只把缩进行当续行，未缩进空行会被丢弃（值内空行丢失）。
            # 行尾空白不可避免——strip-trailing-whitespace 会退回丢值 bug，勿对 tracker 跑该类 formatter。
            lines.extend("  " + ln if ln else "  " for ln in v.splitlines())
        else:
            lines.append(f"{f}: {v}")
    lines.append("---")
    if body:
        lines.extend(["", body.rstrip()])
    return "\n".join(lines) + "\n"


def validate(data: dict) -> None:
    """校验必填字段 + 状态枚举 + 字符集。不合法即抛 ValueError。"""
    for f in (
        "id",
        "ws",
        "created_at",
        "task_name",
        "status",
        "objective",
        "dod",
        "output_path",
    ):
        if not str(data.get(f, "")).strip():
            raise ValueError(f"tracker 缺必填字段: {f}")
    if str(data.get("status", "")) not in STATUSES:
        raise ValueError(f"status 非法: {data.get('status')!r}（需 {STATUSES}）")
    if not ID_RE.match(str(data.get("id", ""))):
        raise ValueError(f"id 含非法字符: {data.get('id')!r}（需 [a-zA-Z0-9_-]）")
    gate = str(data.get("gate", ""))
    if "\n" in gate:
        raise ValueError("gate 非法: 门禁命令须单行（禁换行）")
    if gate.strip() == "|":
        raise ValueError("gate 非法: 不得为单字符块标量标记 '|'")
    parent_spec = str(data.get("parent_spec", ""))
    if parent_spec and not ID_RE.match(parent_spec):
        raise ValueError(f"parent_spec 含非法字符: {parent_spec!r}（需 [a-zA-Z0-9_-]）")
    worktree = str(data.get("worktree", ""))
    if "\n" in worktree:
        raise ValueError("worktree 非法: 须单行绝对路径")
    if worktree.strip() and not Path(worktree).is_absolute():
        raise ValueError(f"worktree 非法: 须绝对路径: {worktree!r}")


def id_taken(task_id: str) -> bool:
    """判定标识是否在工作区任一会话目录已被占用。"""
    if not ID_RE.match(task_id):
        raise ValueError(f"task id 含非法字符: {task_id!r}（需 [a-zA-Z0-9_-]）")
    return any(SESSIONS_DIR.glob(f"*/{task_id}.task.md"))


def tracker_path(task_id: str) -> Path:
    """tracker 文件路径：session 目录平铺 <id>.task.md，跨 session 目录搜索（同 ws 先后多 session 均可达）。
    id 走 ID_RE 防注入；找不到抛 FileNotFoundError。"""
    if not ID_RE.match(task_id):
        raise ValueError(f"task id 含非法字符: {task_id!r}（需 [a-zA-Z0-9_-]）")
    matches = sorted(SESSIONS_DIR.glob(f"*/{task_id}.task.md"))
    if not matches:
        raise FileNotFoundError(f"tracker 不存在: {task_id}")
    return matches[-1]


def glob_session_dir(ws: str) -> Path | None:
    """按 ws 定位最新 session 目录：glob sessions/<ws>-*/，判定 = 目录名匹配 <ws>-* 且为目录，
    即记 session（无 task.md 的纯讨论/评审 session 同样计入），按名排序取最新。ws 走 ID_RE 防注入。无 → None。"""
    if not ID_RE.match(ws):
        raise ValueError(f"ws 含非法字符: {ws!r}（需 [a-zA-Z0-9_-]）")
    if not SESSIONS_DIR.is_dir():
        return None
    cands = [p for p in SESSIONS_DIR.glob(f"{ws}-*/") if p.is_dir()]
    return sorted(cands)[-1] if cands else None


def session_dir_for(ws: str, create: bool = False) -> Path:
    """解析 ws 的 session 目录：有合格者 → 最新；无且 create → 加锁复查后原子自建 sessions/<ws>-<本地ts>-<pid>。

    同一 ws 任一时刻至多一条活跃 session 目录；并发自建经独占锁串行化，拿不到锁有界重试后 fail-closed 报错（不静默另建）。
    """
    session = glob_session_dir(ws)
    if session is not None:
        if create:
            (session / "tmp").mkdir(parents=True, exist_ok=True)
        return session
    if not create:
        raise FileNotFoundError(f"无 session 目录（ws={ws}）: {SESSIONS_DIR}")
    SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
    lock = SESSIONS_DIR / f".{ws}.session.lock"
    fd = None
    for _ in range(100):
        try:
            fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            break
        except FileExistsError:
            time.sleep(0.05)
    if fd is None:
        raise OSError(f"无法取得 session 自建锁（fail-closed，未另建目录）: {lock}")
    try:
        session = glob_session_dir(ws)
        if session is None:
            ts = datetime.now().strftime("%Y%m%d%H%M%S")
            session = SESSIONS_DIR / f"{ws}-{ts}-{os.getpid()}"
            session.mkdir(parents=True, exist_ok=True)
        (session / "tmp").mkdir(parents=True, exist_ok=True)
        return session
    finally:
        os.close(fd)
        try:
            lock.unlink()
        except FileNotFoundError:
            pass


def write_new(data: dict, body: str = "") -> Path:
    """写新 tracker 到 session 目录平铺 <id>.task.md（无 session 目录自动自建）。

    独占创建（O_EXCL）保证并发建票不覆盖既有文件，已存在即抛 FileExistsError 由 CLI 递增 seq 重试。
    """
    validate(data)
    session = session_dir_for(data["ws"], create=True)
    p = session / f"{data['id']}.task.md"
    text = render_frontmatter(data, body)
    try:
        fd = os.open(str(p), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
    except FileExistsError:
        raise FileExistsError(f"tracker 已存在: {p}") from None
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    return p


def load(track: Path) -> dict:
    """读 tracker 文件 + 解析 frontmatter，附加 _path / _ws（frontmatter ws 字段）/ _body。"""
    text = track.read_text(encoding="utf-8")
    block, body = _split_blocks(text)
    data = _parse_frontmatter(block)
    data["_body"] = body.strip()
    data["_path"] = str(track)
    data["_ws"] = data.get("ws", "")
    return data


def find_tracker(task_id: str) -> dict:
    """按 id 定位 tracker：session 目录平铺 <id>.task.md（跨 session 搜索）。不存在抛 FileNotFoundError。"""
    if not ID_RE.match(task_id):
        raise FileNotFoundError(f"非法 task id: {task_id!r}")
    p = tracker_path(task_id)
    if not p.is_file():
        raise FileNotFoundError(f"tracker 不存在: {task_id}")
    return load(p)


def id_matches_filename(track: Path, data: dict) -> bool:
    """tracker 不变量：文件名 `<id>.task.md` 的 stem 必须等于 frontmatter `id`。

    两者脱钩时 `task show <id>` / `tracker_path(id)` 按 id 找文件名必失败，
    故视为非法 tracker（与 frontmatter 损坏同类处理）。
    """
    return data.get("id", "") == track.name[: -len(".task.md")]


def set_status(task_id: str, status: str, body: str = "") -> None:
    """更新 tracker 状态落 frontmatter（保留原 body）。非法 status / ID 不存在均抛错。"""
    if status not in STATUSES:
        raise ValueError(f"status 非法: {status!r}（需 {STATUSES}）")
    data = find_tracker(task_id)
    data["status"] = status
    Path(data["_path"]).write_text(
        render_frontmatter(data, body if body else data.get("_body", "")),
        encoding="utf-8",
    )
