"""coherd.cli — coherd task CLI 入口（new / list / show / status）。

滑坡护栏：CLI 只做文件 CRUD + 格式校验，永不做角色决策（无 dispatch/review）。
不绑特定 agent CLI（pi/omp/claude）——coherd typer 是数据管理工具，不是 agent 编排引擎。
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import typer

from . import compact as _compact
from . import context as _context
from . import diff as _diff
from . import doctor as _doctor
from . import push as _push
from . import tracker as T
from . import watch_list as W
from .id_gen import next_id

app = typer.Typer(
    name="coherd", help="coherd 多 agent 协作集群：任务管理 CLI", no_args_is_help=True
)

_BODY_HELP = (
    "消息正文（只写 body，禁含 [<role>|...] 前缀——CLI 自动注入）。"
    "传 `-` 从 stdin 读，避免 shell 求值正文里的反引号 / $ / ! / 方括号"
)

task_app = typer.Typer(
    help="任务管理（tracker CRUD，不做角色决策）", no_args_is_help=True
)
app.add_typer(task_app, name="task")

watch_list_app = typer.Typer(
    help="watch-list 只读查看（数据契约见 roles/orchestrator.md）", no_args_is_help=True
)
app.add_typer(watch_list_app, name="watch-list")


def _fatal(msg: str) -> None:
    typer.echo(f"错误: {msg}", err=True)
    raise typer.Exit(code=1)


def _read_body(msg: str | None, body_file: str | None) -> str:
    """解析 body 三源（positional msg / `-`=stdin / --body-file），互斥且拒空。

    走 stdin/file 是为了绕开 shell：body 作为 argv 时反引号、$、!、方括号会被
    shell 求值替换，被吞的往往是路径与正则（历史 events.log 中 30+ 条实测重发）。
    归一化只剥末尾单个换行（heredoc/echo 惯例），其余字节原样保留。
    """
    if msg is not None and body_file is not None:
        _fatal("body 源互斥：positional msg 与 --body-file 只能给一个（stdin 用 `-`）")
    if msg is None and body_file is None:
        _fatal(
            "缺 body：给 positional msg、`-`（stdin）或 --body-file <path>"
            "（simple 模式省略 peer 时，正文只能用 `-` / --body-file，不要占用 peer 位）"
        )
    if body_file is not None:
        if body_file == "-":
            raw = sys.stdin.read()
        else:
            try:
                raw = Path(body_file).read_text(encoding="utf-8")
            except OSError as e:
                _fatal(f"读 --body-file 失败: {body_file}: {e}")
                return ""  # 不可达（_fatal 已 Exit），供类型收窄
    else:
        raw = sys.stdin.read() if msg == "-" else msg
    body = raw.removesuffix("\n")
    if not body.strip():
        _fatal("body 为空（仅空白）：stdin / 文件需含实际正文")
    return body


_PEER_HELP = (
    "对端 herdr agent 全名，如 w2p-reviewer；simple 模式（led↔dev 唯一对端）可省略，"
    "此时正文只能走 `-`（stdin）或 --body-file"
)


def _split_peer(
    peer_agent: str | None, msg: str | None, body_file: str | None
) -> tuple[str | None, str | None]:
    """peer 位为 `-` 时恒不视为 peer。

    `-` 是 stdin 惯用形，不可能是 agent 名；正文源优先级 msg > body_file > stdin。
    """
    if peer_agent != "-":
        return peer_agent, msg
    if msg is not None or body_file is not None:
        return None, msg
    return None, "-"


@app.command(name="feedback")
def feedback(
    peer_agent: str = typer.Argument(None, help=_PEER_HELP),
    msg: str = typer.Argument(None, help=_BODY_HELP),
    ws: str = typer.Option(
        None, "--ws", help="自身 ws 短号（缺省取 HERDR_WORKSPACE_ID 小写）"
    ),
    role: str = typer.Option(
        None, "--role", help="自身 role（缺省从 COHERD_ROLE / agent 名派生）"
    ),
    body_file: str = typer.Option(
        None, "--body-file", help="从文件读 body；`-` = stdin（与 positional msg 互斥）"
    ),
) -> None:
    """feedback 类型标记：CLI 只注入一次前缀（`[<role>|feedback]: `）；正文带前缀将被拒绝。

    命令名即语义（=标记名），无缺省值陷阱；送达失败不丢审计行。
    body 可走 stdin / --body-file，避免 shell 求值吞正文。
    """
    peer_agent, msg = _split_peer(peer_agent, msg, body_file)
    body = _read_body(msg, body_file)
    try:
        r = _push.run(peer_agent, body, ws=ws, role=role, msg_type="feedback")
    except ValueError as e:
        _fatal(str(e))
    else:
        if r["accepted"]:
            typer.echo(
                f"[feedback] 已投递 {r['from_display']} -> {r['to_display']} ({r['msg_id']}) 记于 {r['log_path']}"
            )
        else:
            typer.echo(
                f"[feedback] 送达失败 {r['from_display']} -> {r['to_display']} ({r['msg_id']}) "
                f"- 已写 events.log（type=feedback），请用 `coherd feedback` 重发",
                err=True,
            )


@app.command(name="notify")
def notify(
    peer_agent: str = typer.Argument(None, help=_PEER_HELP),
    msg: str = typer.Argument(None, help=_BODY_HELP),
    ws: str = typer.Option(
        None, "--ws", help="自身 ws 短号（缺省取 HERDR_WORKSPACE_ID 小写）"
    ),
    role: str = typer.Option(
        None, "--role", help="自身 role（缺省从 COHERD_ROLE / agent 名派生）"
    ),
    body_file: str = typer.Option(
        None, "--body-file", help="从文件读 body；`-` = stdin（与 positional msg 互斥）"
    ),
) -> None:
    """notify 类型标记：CLI 只注入一次前缀（`[<role>|notify]: `）；正文带前缀将被拒绝。

    命令名即语义；丢包自兜：accepted 假 → 非零退出提示转 feedback 重发。
    body 可走 stdin / --body-file，避免 shell 求值吞正文。
    """
    peer_agent, msg = _split_peer(peer_agent, msg, body_file)
    body = _read_body(msg, body_file)
    try:
        r = _push.run(peer_agent, body, ws=ws, role=role, msg_type="notify")
    except ValueError as e:
        _fatal(str(e))
    else:
        if r["accepted"]:
            typer.echo(
                f"[notify] 已投递 {r['from_display']} -> {r['to_display']} ({r['msg_id']}) 记于 {r['log_path']}"
            )
        else:
            typer.echo(
                f"[notify] 送达失败 {r['from_display']} -> {r['to_display']} ({r['msg_id']}) "
                f"- 已写 events.log（type=notify）无回执义务，改用 `coherd feedback` 重发",
                err=True,
            )
            raise typer.Exit(code=1)


@app.command(name="compact")
def compact_cmd(
    peer_agent: str = typer.Argument(
        ..., help="对端 herdr agent 全名，如 w2p-executor（必填，不猜）"
    ),
    focus: str = typer.Option(
        None, "--focus", help="摘要聚焦提示（缺省用内置提示）；只影响摘要保留什么，不产生后续动作"
    ),
    settle: float | None = typer.Option(
        None,
        "--settle",
        help="显式覆盖确认等待：两次投递间固定 sleep 指定秒数（不保证确认压缩完成；缺省改为确认对端压缩完成后再投重载，有界超时）",
    ),
    force: bool = typer.Option(
        False,
        "--force",
        help="显式用户触发：越过空闲判据与冷却检查（仅用户显式使用，agent 不得代为添加）",
    ),
) -> None:
    """会话治理 L2 外部兜底：先发 `/compact`，压缩后再发一条契约重载消息（两条独立投递）。

    `/compact <文本>` 的文本只是摘要聚焦提示，不会让对端压缩后去读契约（pi docs/compaction.md），
    故必须拆成两条。封装在 CLI 内，peer 通信通道仍唯一（CONTRACT §2），无需契约开直调 herdr 的口子。
    默认强制空闲判据（对端所在 workspace（由对端名派生）最新会话目录任务进度无 pending/active，
    比 task list 扫描该 ws 全部 session 更窄、旧 session 残留不计）与同 peer 冷却（定义处
    docs/governance.md），`--force` 仅用户显式触发可越过。属 §12 一次性运维动作：不产生工作区 diff。
    """
    known = _push.known_peers()
    env_ws = _push.ws_from_env()
    if known and env_ws and peer_agent.startswith(f"{env_ws}-") and peer_agent not in known:
        _fatal(
            f"未知 peer agent: {peer_agent!r}（不在 herdr agent list 中）"
            " — 用 `herdr agent list` 查全名，本次未投递"
        )
    # 空闲判据 ws 由对端名派生优先（_ws_from_peer_or_env），不传调用方 env ws（跨 ws 修正）
    reason = _compact.check_allowed(peer_agent, force=force)
    if reason:
        _fatal(f"[compact] 拒绝：{reason}")
    if settle is None:
        # 缺省：发送前预检对端 pi 会话记录路径（无 HERDR_SOCKET_PATH 时回退 herdr CLI），
        # 取不到则**不发送**第一条（避免已压未重载的半程状态）；有路径再投 /compact 并
        # 确认真实压缩完成（对端 pi 会话 jsonl 新增 compaction 条目，有界超时）后投第二条
        session_path = _compact.peer_session_path(peer_agent)
        # 预检要能记录起始偏移：路径非空 + 文件大小可取（getsize 成功）；否则发送前拒绝，
        # 避免「已发 /compact 未发重载」半程状态与误称超时
        try:
            if not session_path:
                raise OSError("no session path")
            os.path.getsize(session_path)
        except OSError:
            _fatal(
                f"[compact] 无法取得或读取对端 pi 会话记录文件（未发送 /compact）：{peer_agent} "
                "非 pi 会话 / 无会话记录文件 / 文件不可读或大小不可取，或 herdr agent 查询失败；"
                "可加 --settle <秒> 显式覆盖确认等待（固定 sleep，不保证确认压缩完成）"
            )
        r = _compact.run(
            peer_agent,
            focus=focus,
            wait_compact_done=_compact.make_compact_done_waiter(
                peer_agent, session_path_fn=lambda _p: session_path
            ),
        )
    else:
        r = _compact.run(peer_agent, focus=focus, settle=settle)
    if r["ok"]:
        _compact.record_compact(peer_agent, force=force)
        marker = "（用户显式触发 --force）" if force else ""
        typer.echo(f"[compact] 已投递 {peer_agent}：/compact + 契约重载两条{marker}")
    else:
        # 第一条失败即中止（第二条未发），文案须区分「未发」与「发了但失败」，否则误导排查
        if r.get("timed_out"):
            msg = (
                "[compact] 未确认对端压缩完成"
                f"（等待会话记录新增 compaction 条目超时，默认 {_compact.COMPACT_WAIT_DONE_TIMEOUT_MS // 1000}s；"
                "会话记录被截断/轮转或压缩失败亦无法确认）"
                "：/compact 已投递但契约重载未发（不报成功、未记冷却；"
                "超时后压缩可能仍会完成，可随后补发契约重载，或用 --settle <秒> 显式覆盖等待）"
            )
        elif not r["accepted_compact"]:
            msg = "[compact] /compact 未投递（对端多半不在 herdr 托管中，第二条契约重载未发）"
        else:
            msg = "[compact] /compact 已投递但契约重载失败（对端压缩后可能未重读契约，需人工补救）"
        typer.echo(f"{msg} — {peer_agent}；先用 `herdr agent list` 核对全名", err=True)
        raise typer.Exit(code=1)


@task_app.command()
def new(
    task_name: str = typer.Option(
        ..., "--task-name", "-t", help="任务名（只入 struct，不作文件名）"
    ),
    objective: str = typer.Option(
        ..., "--objective", "-o", help="目标：做什么 + 为什么"
    ),
    dod: str = typer.Option(..., "--dod", "-d", help="可验证的完成定义，逐条"),
    output: str = typer.Option(
        ..., "--output", "--output-path", help="产出物路径/结构"
    ),
    ws: str = typer.Option(
        None,
        "--ws",
        help="herdr workspace 短号（作 id 前缀 + frontmatter ws 字段；缺省取 HERDR_WORKSPACE_ID 小写）",
    ),
    status: str = typer.Option("pending", "--status", help=f"初始状态（{T.STATUSES}）"),
    body: str = typer.Option("", "--body", help="可选 markdown 正文（缺省留空）"),
    parent_spec: str = typer.Option(
        "", "--parent-spec", help="上游 spec id（FK 追溯，见 CONTRACT §3；缺省空串）"
    ),
    gate: str = typer.Option(
        "", "--gate", help="可选单行门禁命令（reviewer 先跑；缺省空串）"
    ),
    worktree: str = typer.Option(
        "", "--worktree", help="可选本票工作根绝对路径（非空则门禁/审查以此目录为准；缺省空串 = 仓库根）"
    ),
) -> None:
    """生成新 tracker 到 session 目录平铺 ~/.config/coherd/sessions/<session>/<id>.task.md（无 session 目录自动自建），打印路径。"""
    if status not in T.STATUSES:
        _fatal(f"status 非法: {status!r}（需 {T.STATUSES}）")
    ws = ws or _push.ws_from_env()
    if not ws:
        _fatal("无法派生 ws：未提供 --ws 且 HERDR_WORKSPACE_ID 未设置")
    now = datetime.now(timezone.utc)
    try:
        for seq in range(1, 21):
            task_id = next_id(ws, now, seq)
            if T.id_taken(task_id):
                continue
            data = {
                "id": task_id,
                "ws": ws,
                "created_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "task_name": task_name,
                "status": status,
                "parent_id": "",
                "parent_spec": parent_spec,
                "objective": objective,
                "dod": dod,
                "output_path": output,
                "gate": gate,
                "worktree": worktree,
            }
            try:
                p = T.write_new(data, body)
                break
            except FileExistsError:
                continue
        else:
            _fatal("同秒序号耗尽（20 次）：请稍后重试")
    except ValueError as e:
        _fatal(str(e))
    else:
        typer.echo(f"已创建 tracker: {p}")


@task_app.command(name="list")
def list_cmd(
    ws: str = typer.Option(
        None,
        "--ws",
        help="按 workspace 过滤（缺省取 HERDR_WORKSPACE_ID 小写 = 当前集群）",
    ),
    status: str = typer.Option(None, "--status", help=f"按状态过滤（{T.STATUSES}）"),
    all_ws: bool = typer.Option(
        False, "--all", help="跨全部 workspace 枚举（缺省只列当前 ws）"
    ),
) -> None:
    """列 tracker 摘要（id / status / 建日 / task_name）。

    缺省作用域 = 当前 ws（HERDR_WORKSPACE_ID），避免集群内拿到别的 ws 的历史噪音；
    缺省视图只列 pending/active 明细，done 折成一行计数（归档用 --status done / --all）。
    头部恒打印 scope + 各态计数：折叠与作用域都必须可见，禁静默截断。
    """
    if status is not None and status not in T.STATUSES:
        _fatal(f"status 非法: {status!r}（需 {T.STATUSES}）")
    # 作用域解析优先级：显式 --ws > --all > env 派生（派生不到则不限，头部标明）
    if ws is not None:
        scope, scope_note = ws, f"ws={ws}（--ws）"
    elif all_ws:
        scope, scope_note = None, "all（--all）"
    else:
        scope = _push.ws_from_env()
        scope_note = f"ws={scope}" if scope else "all（HERDR_WORKSPACE_ID 未设置）"
    if not T.SESSIONS_DIR.is_dir():
        typer.echo("无 tracker（sessions 目录不存在）")
        return
    rows: list[dict] = []
    bad: list[str] = []
    invalid: list[str] = []
    for p in sorted(T.SESSIONS_DIR.glob("*/*.task.md")):
        # 非法 tracker 告警必须与本次作用域同步：别的 ws 的坏文件不占本集群的 context
        in_scope = scope is None or p.parent.name.startswith(f"{scope}-")
        try:
            data = T.load(p)
        except ValueError:
            if in_scope:
                bad.append(p.name)
            continue
        if not T.id_matches_filename(p, data):
            if in_scope:
                bad.append(p.name)
            continue
        try:
            T.validate(data)
        except ValueError as e:
            # 字段不合规≠不可消费：仍列出（跳过会漏真实在办票），只点名告警
            if in_scope:
                invalid.append(f"{p.name}: {e}")
        if scope is not None and data.get("ws") != scope:
            continue
        rows.append(data)
    if bad:
        # 聚合为一行：逐个文件报警在大历史树上会吃掉上千字节 context（见 task list 载荷优化）
        head = bad[:3] + ([f"…共 {len(bad)}"] if len(bad) > 3 else [])
        typer.echo(
            f"警告: 跳过 {len(bad)} 个非法 tracker（frontmatter 损坏或 id 与文件名不符）: "
            + "，".join(head),
            err=True,
        )
    counts = {s: 0 for s in T.STATUSES}
    for d in rows:
        s = d.get("status", "")
        if s in counts:
            counts[s] += 1
    typer.echo(
        f"scope: {scope_note}  " + "  ".join(f"{s}={counts[s]}" for s in T.STATUSES)
    )
    # 缺省视图折叠 done（归档靠 --status done），显式 --status 则给全量明细
    if status is None:
        shown = [r for r in rows if r.get("status") != "done"]
    else:
        shown = [r for r in rows if r.get("status") == status]
    if not shown:
        typer.echo("无匹配 tracker" if status is not None else "无进行中 tracker")
    # 按 id（ws-YYYYMMDD-序号）字典序 = 按日期 + 序号
    for d in sorted(shown, key=lambda x: x.get("id", "")):
        typer.echo(
            f"{d.get('id', '?'):<22} {d.get('status', '?'):<8} "
            f"{str(d.get('created_at', ''))[:10]}  {d.get('task_name', '')}"
        )
    if status is None and counts["done"]:
        typer.echo(
            f"… done {counts['done']} 条已折叠（coherd task list --status done"
            f"{' --all' if all_ws else ''} 查看归档）"
        )
    if invalid:
        head = invalid[:3] + ([f"…共 {len(invalid)}"] if len(invalid) > 3 else [])
        typer.echo(
            f"警告: {len(invalid)} 个 tracker 字段不合规（仍列出，未按契约 4 字段落盘）: "
            + "；".join(head),
            err=True,
        )


@task_app.command(name="show")
def show(
    task_id: str = typer.Argument(..., help="tracker id，如 w2c-20260826-001"),
) -> None:
    """打印完整 tracker（含 frontmatter 与正文 body）。"""
    try:
        data = T.find_tracker(task_id)
    except (FileNotFoundError, ValueError) as e:
        _fatal(str(e))
    else:
        typer.echo(T.render_frontmatter(data, data.get("_body", "")))
        typer.echo(f"# 文件: {data['_path']}")


@task_app.command(name="status")
def status(
    task_id: str = typer.Argument(..., help="tracker id，如 w2c-20260826-001"),
    new_status: str = typer.Option(..., "--set", "-s", help=f"新状态（{T.STATUSES}）"),
) -> None:
    """更新 tracker 状态并落回 frontmatter（非法值拒绝，ID 不存在报错）。"""
    if new_status not in T.STATUSES:
        _fatal(f"status 非法: {new_status!r}（需 {T.STATUSES}）")
    try:
        T.set_status(task_id, new_status)
    except (FileNotFoundError, ValueError) as e:
        _fatal(str(e))
    typer.echo(f"{task_id} -> {new_status}")


@app.command(name="status")
def status_cmd() -> None:
    """各 peer 状态快照（JSON 行：name / status / cwd / agent / context_pct / pane_id）。

    context_pct = 上次模型请求上下文 / 模型窗口 × 100（1 位小数），缺数据给 null；
    是上一回合结束时的读数，非此刻实时值。仅按需快照，禁用于轮询探活。
    """
    agents: list[dict] = []
    try:
        out = subprocess.run(
            ["herdr", "agent", "list"], capture_output=True, text=True, timeout=10
        )
        if out.returncode == 0:
            data = json.loads(out.stdout or "{}")
            agents = ((data.get("result") or {}).get("agents")) or []
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        pass
    for row in _context.status_rows(agents):
        typer.echo(json.dumps(row, ensure_ascii=False, separators=(",", ":")))
    typer.echo(
        "coherd: 警告: 该命令不可用于轮询，违反契约（进度查询请用 coherd task list）",
        err=True,
    )


@app.command(name="doctor")
def doctor_cmd(
    ws: str = typer.Option(
        None, "--ws", help="ws 短号（缺省取 HERDR_WORKSPACE_ID 小写）"
    ),
) -> None:
    """按需只读健康检查：各槽位最近活动（>120 分钟标 stale）+ blocked 槽位 + 局限性注记。

    只读当前 ws 最新会话审计日志与 herdr agent list 快照；不写文件、不发消息、
    不起后台进程。数据缺失分块降级、退出码 0（ws 派生不到时非零报错）。
    仅供人工排查，不构成 agent 侧活性判定授权（CONTRACT §7）。
    """
    resolved = ws or _push.ws_from_env()
    if not resolved:
        _fatal("无法派生 ws：未提供 --ws 且 HERDR_WORKSPACE_ID 未设置")
        return
    notes: list[str] = []
    event_lines: list[str] = []
    try:
        session = T.glob_session_dir(resolved)
    except ValueError as e:
        _fatal(str(e))
        return
    if session is None:
        notes.append(f"降级: 无会话目录（ws={resolved}），槽位活动无审计日志可读")
    else:
        log = session / "events.log"
        try:
            event_lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            notes.append(f"降级: 会话目录无审计日志（{log}）")
    agents: list[dict] = []
    agents_available = False
    try:
        out = subprocess.run(
            ["herdr", "agent", "list"], capture_output=True, text=True, timeout=10
        )
        if out.returncode == 0:
            data = json.loads(out.stdout or "{}")
            rows = (data.get("result") or {}).get("agents") or []
            agents = [a for a in rows if isinstance(a, dict)]
            agents_available = True
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        pass
    if not agents_available:
        notes.append(
            "降级: 状态快照不可用（herdr agent list 失败/超时），blocked 部分不可知"
        )
    typer.echo(
        _doctor.render_report(
            ws=resolved,
            agents=agents,
            event_lines=event_lines,
            now=datetime.now(timezone.utc),
            notes=notes,
            agents_available=agents_available,
        )
    )


@app.command(name="diff")
def diff_cmd(
    task_id: str = typer.Argument(
        ..., help="tracker id（取其 parent_spec 对应的方案白名单）"
    ),
    paths: bool = typer.Option(
        False,
        "--paths",
        help="显式声明输出路径分类报表（缺省亦输出该报表，本开关为显式冗余项）",
    ),
    base: str = typer.Option(
        None, "--base", help="比对基准版本；缺省比对工作区未提交改动（含未跟踪叶子文件）"
    ),
    executor: str = typer.Option(
        None, "--executor", help="执行者标签（如 exec-1）；方案含多个标签时必填"
    ),
) -> None:
    """核验改动面：输出「白名单内 / 他人域内 / 白名单外」三组事实（不含任何审查判定）。

    只读：不写工作树、不暂存、不切分支；退出码只反映命令是否执行成功（有越界文件也退 0）。
    """
    _ = paths  # 路径分类是唯一输出模式，--paths 为显式冗余项（spec FR1）
    try:
        result = _diff.collect(task_id, base=base, executor=executor)
    except ValueError as e:
        _fatal(str(e))
    else:
        typer.echo(_diff.render_report(task_id, result), nl=False)


def _now_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# 通用 tick 骨架（roles/tick.md）与角色五项槽位的只读校验（FR6 / D2 / D9）
_TICK_DOC = "tick.md"
_TICK_SEGMENTS = (
    "1. 身份与写权自检",
    "2. 只读观测",
    "3. 幂等合并",
    "4. 状态机推进",
    "5. 写回",
    "6. 动作与汇报后待机",
)
_TICK_SLOTS = ("观测白名单", "写面", "推进动作", "授权分级", "汇报模板")
_ROLE_NAME_RE = re.compile(r"^[a-z][a-z0-9_-]*$")
_POINTER_RE = re.compile(r"`roles/([a-z0-9_-]+)\.md` §([^`\n。；，|]+)")


def _headings(doc: str) -> set[str]:
    """收集二级与三级标题文本（用于 D9 指针目标存在性核验）。"""
    return {
        ln.lstrip("# ").strip()
        for ln in doc.splitlines()
        if ln.startswith("## ") or ln.startswith("### ")
    }


def _section_text(doc: str, heading: str) -> str | None:
    """取二级节正文（止于下一个同级二级节，含其内部三级小节）。"""
    lines = doc.splitlines()
    start = next((i for i, ln in enumerate(lines) if ln.startswith(heading)), None)
    if start is None:
        return None
    end = next(
        (
            j
            for j in range(start + 1, len(lines))
            if lines[j].startswith("## ") and not lines[j].startswith("### ")
        ),
        len(lines),
    )
    return "\n".join(lines[start:end])


def _tick_pointers(line: str) -> list[tuple[str, str]]:
    return [(doc, sec.strip()) for doc, sec in _POINTER_RE.findall(line)]


@app.command(name="tick-prompt")
def tick_prompt(
    role: str = typer.Option(..., "--role", help="角色名（如 orchestrator）；只读校验其五项槽位与骨架指针"),
) -> None:
    """纯打印一行 tick 启动引用句并校验角色槽位指针；不输出展开全文、不写文件、不做角色决策。

    缺文件 / 缺指针 / 目标节不存在 / 六段顺序异常 → 非零退出（fail-closed）。
    """
    if not _ROLE_NAME_RE.match(role):
        _fatal(f"角色名非法: {role!r}")
    cfg = T.CONFIG_HOME
    tick_path = cfg / _TICK_DOC
    role_path = cfg / f"{role}.md"
    for p in (tick_path, role_path):
        if not p.is_file():
            _fatal(f"缺文件: {p}")
    tick_doc = tick_path.read_text(encoding="utf-8")
    role_doc = role_path.read_text(encoding="utf-8")
    positions = [tick_doc.find(f"### {seg}") for seg in _TICK_SEGMENTS]
    if any(i < 0 for i in positions):
        _fatal("通用骨架六段不完整")
    if positions != sorted(positions):
        _fatal("通用骨架六段顺序错乱")
    slot_sec = _section_text(role_doc, "## tick 槽位")
    if slot_sec is None:
        _fatal(f"角色文档缺槽位节: {role_path} (## tick 槽位)")
    docs = {"tick": tick_doc, role: role_doc}
    for slot in _TICK_SLOTS:
        rows = [
            ln
            for ln in slot_sec.splitlines()
            if ln.startswith("|") and slot in ln and _POINTER_RE.search(ln)
        ]
        if not rows:
            _fatal(f"槽位缺指针: {slot}")
        ptrs = _tick_pointers(rows[0])
        has_def = any(d == role and s for d, s in ptrs)
        has_skel = any(d == "tick" and s in _TICK_SEGMENTS for d, s in ptrs)
        if not (has_def and has_skel):
            _fatal(f"槽位指针不完整: {slot}")
    for ln in slot_sec.splitlines():
        for d, s in _tick_pointers(ln):
            if d not in docs:
                _fatal(f"指针目标文档不存在: roles/{d}.md")
            if s not in _headings(docs[d]):
                _fatal(f"指针目标节不存在: roles/{d}.md §{s}")
    typer.echo(f"按 {tick_path} 执行一次 {role} tick")


@watch_list_app.command(name="open")
def watch_list_open(
    slug: str = typer.Option(None, "--slug", help="仓库标识（缺省由当前目录派生）"),
) -> None:
    """生成单文件只读页面并尝试打开；headless 仍以退出码 0 打印页面路径。"""
    try:
        target = W.generate_page(slug or W.derive_slug(Path.cwd()), _now_stamp())
    except W.WatchListError as e:
        _fatal(str(e))
        return
    try:
        W.try_open(target)
    except OSError:
        pass  # 无浏览器 / 无图形环境：页面已生成，仍以退出码 0 打印路径
    typer.echo(str(target))


@watch_list_app.command(name="check")
def watch_list_check(
    slug: str = typer.Option(None, "--slug", help="仓库标识（缺省由当前目录派生）"),
    file: str = typer.Option(
        None, "--file", help="只读校验候选数据文件（与 --slug 互斥，不写任何文件）"
    ),
) -> None:
    """只做加载校验，与 open 共用同一校验；--file 用于迁移前机检候选。"""
    if slug is not None and file is not None:
        _fatal("--slug 与 --file 互斥：只能给一个（本次未读取/写入任何文件）")
        return
    try:
        path = (
            Path(file)
            if file is not None
            else W.data_path(slug or W.derive_slug(Path.cwd()))
        )
        data = W.load_watch_list(path)
    except W.WatchListError as e:
        _fatal(str(e))
        return
    warn = W.notes_warn((data.get("meta") or {}).get("notes"))
    if warn:
        typer.echo(warn, err=True)
    typer.echo(f"ok: {path}")


@watch_list_app.command(name="load")
def watch_list_load(
    slug: str = typer.Option(
        None, "--slug", help="仓库标识（缺省由当前目录派生；派生失败/非 git 由加载方静默跳过）"
    ),
    json_out: bool = typer.Option(
        False, "--json", help="输出结构化 JSON（status + 摘要字段；含 queue 精简字段）"
    ),
) -> None:
    """启动用只读摘要：status ∈ ok|missing|v1|invalid，四状态均 exit 0，零写盘。

    只读校验并输出 queue 摘要（queue_count / next_ref / owner_machine / mirror /
    notes_warn / error）；真 IO 异常才非零。不写任何文件，不改变 check 行为。
    """
    try:
        path = W.data_path(slug or W.derive_slug(Path.cwd()))
    except W.WatchListError as e:
        _fatal(str(e))
        return
    try:
        summary = W.load_summary(path)
    except OSError as e:
        _fatal(f"读取 watch-list 失败: {e}")
        return
    if json_out:
        typer.echo(json.dumps(summary, ensure_ascii=False))
    else:
        err = f" error={summary['error']}" if summary.get("error") else ""
        typer.echo(
            f"status={summary['status']} queue_count={summary['queue_count']} "
            f"next_ref={summary['next_ref'] or '-'} "
            f"owner_machine={summary['owner_machine'] or '-'} "
            f"mirror={'true' if summary['mirror'] else 'false'} "
            f"notes_warn={'yes' if summary['notes_warn'] else 'no'}{err}"
        )
    if summary.get("notes_warn"):
        typer.echo(summary["notes_warn"], err=True)


@watch_list_app.command(name="migrate")
def watch_list_migrate(
    file: str = typer.Option(
        ..., "--file", help="待迁移的 v1 watch-list.json（仅 v1；原文件先备份 .bak 再原子替换）"
    ),
    owner_machine: str = typer.Option(
        ..., "--owner-machine", help="本机唯一写者短名（必填不猜；取 hostname -s 小写）"
    ),
) -> None:
    """v1 → v2 机械迁移：补空 queue[]/actions[] 与 meta.owner_machine，其余字段保真。

    队列语义填充仍归 orchestrator / 人工；已是 v2 幂等提示 exit 0；坏数据/其它版本报错不动原文件。
    """
    try:
        r = W.migrate_watch_list(Path(file), owner_machine)
    except W.WatchListError as e:
        _fatal(str(e))
        return
    if r["status"] == "already_v2":
        typer.echo(f"已是 v2，无需迁移: {r['path']}")
    else:
        typer.echo(
            f"已迁移 v1 → v2: {r['path']}（备份 {r['backup']}）；"
            "queue[]/actions[] 已置空——语义填充归 orchestrator/人工"
        )
    if r.get("notes_warn"):
        typer.echo(r["notes_warn"], err=True)


if __name__ == "__main__":
    app()
