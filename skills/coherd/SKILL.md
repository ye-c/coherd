---
name: coherd
description: 把当前 agent 加载为 coherd 协作集群的某个角色(coordinator / executor / reviewer / libero / orchestrator / led / dev / checker), 或单独加载某角色职责。用于在任意 pane 手动让 agent 快速具备协作角色。第一个参数八选一(coordinator|executor|reviewer|libero|orchestrator|led|dev|checker; 短名别名 orch = orchestrator); 仅角色名 = standalone 单 agent 模式; 角色名后跟 peer agent 名 = cluster 集群模式(读公共契约 + 对应 per-role 文档执行完整契约)。led/dev 属 simple 双角色模式, 公共契约是 CONTRACT-simple.md; 省略 peer 时按本 workspace slug 自动配对(见「手动配对」)。checker 为 simple 模式按需加载的独立辅助审查角色(默认离线、单实例、不接 peer 参数、须在 led 所在 workspace 加载并主动单向 standby led)。orchestrator 为手动加载的队列权威辅助角色, 仅角色名加载(不接 peer 参数); 短名别名 orch 为便捷别名(等同 orchestrator, 不输出弃用提示, 读同一份 orchestrator 角色文档); 旧名 watcher 仅作兼容别名(加载前输出一行弃用提示指向 orchestrator, 读同一份 orchestrator 角色文档)。
---

# coherd — 角色加载器

## 触发方式

- pi: /skill:coherd <role> [peer...]
- Claude Code: /coherd <role> [peer...]
- 其他 agent CLI (omp/codex/opencode…) 无 slash 命令: 直接喂 bootstrap prompt, 见「手动配对」。
- <role> 八选一: coordinator | executor | reviewer | libero | orchestrator | led | dev | checker（短名别名: orch = orchestrator；兼容别名: watcher = orchestrator）

## 别名（orch / watcher → orchestrator）

- 角色正式名为 `orchestrator`。
- **短名别名 `orch`（便捷别名，非弃用）**：`orch` 参数**等同** `orchestrator`；**不输出弃用提示**；读**同一份** `~/.config/coherd/orchestrator.md`；rename 仍为 `<label>-orchestrator`；仅角色名、不接 peer 参数。
- **兼容别名 `watcher`**：旧名 `watcher` 仅为加载参数级别的**兼容别名**：`watcher` 参数等同 `orchestrator`。
- **加载前输出一行弃用提示**指向新名 `orchestrator`（仅 `watcher` 别名需要），然后读**同一份** `~/.config/coherd/orchestrator.md`（两者读同一角色文档路径）。

## 双模式

- 无参数 → 提示: Usage: /skill:coherd <coordinator|executor|reviewer|libero|orchestrator|orch|led|dev|checker> [peer...]
- 无 peer 参数 → standalone: 只加载该角色职责, 不涉及 peer 通信协议。**led/dev 例外**: 省略 peer 即按本 workspace slug 配对(见「手动配对」), 不是孤角色。**orchestrator（含别名 watcher / 短名别名 orch）例外**: 不接 peer 参数, 带了 peer 参数即报错停止加载(不做对端推断)。**checker 例外**: 无真 standalone, 不接 peer 参数, 须在 `<ws>-led` 所在 workspace 的 herdr pane 加载(见「加载守卫」与 cluster 步骤 0)。
- 有 peer 参数(如 w9-executor w9-reviewer) → cluster: 加载完整契约, 读公共契约(~/.config/coherd/CONTRACT.md; **led/dev/checker 读 CONTRACT-simple.md**)的公共章节 + 自身角色 per-role 文档执行。**checker 不支持 peer 参数**: 带 peer 参数报错停止加载。

## 加载守卫(上下文判定)

- 先检测: 用 test "${HERDR_ENV:-}" = 1 判断——HERDR_ENV=1 表示当前在 herdr 管理的集群 pane 内。
- coordinator / executor / reviewer / led / dev: 需 HERDR_ENV=1; 否则报错并停止加载, 提示起集群或改加载 libero。
- **led / dev 特例**: 无 HERDR_ENV 时不得静默降级为“全能 agent”——simple 模式靠 led↔dev 两独立实例分离写/审(CONTRACT-simple §1 I1), 单实例既写又审即破铁律。报错时说明: 需在第二个 herdr pane 起对位角色。
- libero: standalone 无 HERDR_ENV 要求, 脱离集群也成立(面向你, 被动响应)。带 peer 参数走 cluster 需 HERDR_ENV=1, 否则报错提示改 standalone 或进集群。
- checker: 需 `HERDR_ENV=1` 且处于 `<ws>-led` 所在 workspace 的 herdr pane; **无真 standalone**, 不接 peer 参数; 单实例无 `-n` 序号, rename `<slug>-checker`, 名占报错停、不尝试 `-2`; 主动单向 standby `<ws>-led`, 失败报错停止加载。
- orchestrator (短名别名 orch / 兼容别名 watcher): 仅角色名加载, **不要求 HERDR_ENV**(无集群环境跳过 rename); 不接 peer 参数、无 standby 握手。

## 角色职责(standalone 内联, 对齐 CONTRACT.md §1 去 peer 措辞)

- coordinator: 接收意图, 拆解为任务分派, 整合并交付。
- executor: 实现分派的任务, 产出可验证结果。
- reviewer: 审查产出(五查: 确定性门禁 → 改动面越界 → 规格忠实度 → 正确性/安全与可维护性), 跑验证, 给 approve/revise 结论。
- led (simple 模式): coordinator + reviewer 职责合并——接收用户意图, 拆解分派给 dev, 审 dev 产出 + 自审 spec/plan, 整合交付。**不写码**。职责细节见 ~/.config/coherd/led.md。
- dev (simple 模式): 实现 led 分派的任务, 产出可验证结果; 承担全部写操作; 阻塞上报 led。职责细节见 ~/.config/coherd/dev.md。
- libero: 承接用户的旁路/辅助需求, 交叉复核、补上下文、问答; 不进主循环, 被动响应(交互由用户定向发起)。
- orchestrator: 手动加载的队列权威辅助角色——持该仓库队列状态机/优先级/推进时机与路由, 向 facilitator(coordinator/led)限权开票/推进, 按授权分级执行常设平台动作(合并已过审 PR/关票/重跑本仓门禁)并审计；不写代码、不裁决、不出审查结论、不接/不发 4 字段分派、无 standby。职责细节见 ~/.config/coherd/orchestrator.md。短名 `orch` 为便捷别名（等同 orchestrator，非弃用，读同一份角色文档）；旧名 `watcher` 仅作兼容别名（加载前输出一行弃用提示指向 orchestrator，读同一份角色文档）。
- checker (simple 模式按需加载): 独立辅助审查角色, 默认离线、单实例、不写码、不直连 dev、不交付用户; 按票复核产出与 led 自审结论并单向回执 led。职责细节见 ~/.config/coherd/checker.md。

- **standalone 通用身份上线(rename, 新磁盘角色均适用)**: 仅角色名加载 = standalone 模式, 无 peer 通信协议。当前 pane 是否 HERDR 集群 pane (HERDR_ENV=1) 决定 rename, 不看 standalone/cluster 标签。HERDR_ENV=1 时互寻址依赖 agent 名 = `${WS_SLUG}-<role>`(CONTRACT §2 名规则), 名字不带该前缀就无法被 peer 寻址。coord/exec/reviewer/led/dev standalone 在集群 pane 内**同样须 rename** 建立寻址名:
  1. `herdr agent rename "$HERDR_PANE_ID" "<slug>-<自身角色>"` (多实例命名 `<slug>-<角色>-<n>`, n ≥ 1, n=1 可省), slug 取本 pane workspace 短号小写(如 HERDR_WORKSPACE_ID=wB → wb-coordinator / wb-executor / wb-reviewer; led/dev 同规则 → wb-led / wb-dev——该前缀同时是 `coherd feedback/notify` 派生自身 role 的依据, 不可省略或改名, 见「手动配对」)
  2. 自身 agent 已为目标名 → 跳过(幂等); 报 agent_name_taken(槽位已有实例 / bin/coherd 已拉起该槽位)→ 报错停止加载, 不顶替——各角色须独立实例(CONTRACT §1; simple 仅 led/dev 两实例)
  3. 非 herdr 环境(HERDR_ENV 未设)则跳过 rename

- **libero standalone 加载须知(对齐 ~/.config/coherd/libero.md 静默上线)**: 仅角色名加载 = standalone 模式, 无 peer 通信协议; 但若当前在 herdr 集群 pane 内(HERDR_ENV=1), 仍须**静默上线 rename** 以可被发现, 不因 standalone 而跳过:
  1. `herdr agent rename "$HERDR_PANE_ID" "<label>-libero"`, label 取本 pane workspace 短号小写(如 HERDR_WORKSPACE_ID=wB → wb-libero; 对齐 bin/coherd 的 `${WS_SLUG}-<role>` 命名)
  2. 不发主动消息; 交互由用户定向发起
  3. 非 herdr 环境(HERDR_ENV 未设)则跳过 rename
- libero 分支详见 ~/.config/coherd/libero.md(辅助角色); standalone/cluster 同样按有无 peer 参数区分; cluster 模式的 libero rename 走下方步骤 0, standalone 走本节 1-3。
- **orchestrator 加载须知(对齐 ~/.config/coherd/orchestrator.md 静默上线)**: 仅角色名加载, **不接 peer 参数**(带 peer 参数报错停止); 读 ~/.config/coherd/CONTRACT.md + ~/.config/coherd/orchestrator.md; 不要求 HERDR_ENV:
  0. **启动自动加载（只读）**: 按 `~/.config/coherd/orchestrator.md`「启动自动加载（只读，唯一定义处）」执行（两处措辞一致，本节仅引用）：加载即静默只读执行 `coherd watch-list load [--slug <slug>] [--json]`（cwd 派生 slug；**派生失败或非 git 目录 → 静默跳过启动加载**，不报错不猜路径；`--slug` 可显式指定；**不调用 `herdr agent list`**、不读任务列表、不查外网）。**不算 tick**、只读不写不发不推进；仅载入 `meta` 关键字段 + `queue[]` 精简全量，**不载入 `items[]` / `relations[]` 全量**；启动快照 ≠ 进度视图。**默认静默**（v2 ok + 本机 owner + 无 notes WARN → 零输出，摘要仅入上下文）；仅异常 / WARN / 只读镜像给一行：**v1** → 一行提醒并问是否迁移（确认 → `coherd watch-list migrate --file <path> --owner-machine <本机 hostname -s>` 并汇报机器名与结果、重新 load；拒绝 → 不改文件、只读不写队列）；**missing** → 静默空队列（首次 tick bootstrap 仅文件不存在才触发）；**invalid** → 一行错误提醒后继续加载但**禁写 watch-list/`queue[]`/`actions[]`、禁 bootstrap 覆盖**、tick 报错上报用户；**非 owner（mirror）** → 一行只读镜像提醒；**notes > 2048** → 一行 WARN。
  1. HERDR_ENV=1 时静默上线 `herdr agent rename "$HERDR_PANE_ID" "<label>-orchestrator"`, label 取本 pane workspace 短号小写(如 HERDR_WORKSPACE_ID=wB → wb-orchestrator; 对齐 bin/coherd 的 `${WS_SLUG}-<role>` 命名); **不发上线消息、无 standby 握手**。
  2. 报 agent_name_taken → 报错停止加载, 不顶替(不定义多实例 orchestrator)。
  3. 非 herdr 环境(HERDR_ENV 未设)跳过 rename。
  4. 发消息须显式全名 peer(如 `<ws>-coordinator`), 省略即报错, 不猜对端、不扩 simple 对端推断。
- **短名别名 orch**: 参数 `orch` 等同 `orchestrator`（**便捷别名，非弃用，不输出弃用提示**）——读**同一份** `~/.config/coherd/orchestrator.md`, 并执行上述全部加载须知(rename 名仍为 `<label>-orchestrator`, 不接 peer 参数)。
- **兼容别名 watcher**: 参数 `watcher` 等同 `orchestrator`——加载前必须输出一行弃用提示指向新名 `orchestrator`, 然后读**同一份** `~/.config/coherd/orchestrator.md` 并执行上述全部加载须知(rename 名仍为 `<label>-orchestrator`)。

## cluster 模式执行步骤

0. **身份上线(rename, 七角色通用)**: cluster 加载 = 加入 peer 集群, 互寻址依赖自身 agent 名 = `${WS_SLUG}-<role>`(CONTRACT §2 名规则)。先确认/建立自身名再继续:
   - slug 取 peer 名前缀小写(peer=w9-executor → w9)或 HERDR_WORKSPACE_ID 短号小写; 目标名 = `<slug>-<自身角色>`(libero → `<slug>-libero`)。**led/dev/checker 未给 peer 参数时 slug 一律取 HERDR_WORKSPACE_ID 小写**; **checker 例外**: 目标名固定 `<slug>-checker`, 单实例无 `-n` 序号。
   - 自身 agent 已为目标名 → 跳过(幂等)。
   - 否则 `herdr agent rename "$HERDR_PANE_ID" "<目标名>"`; 报 agent_name_taken(槽位已有实例 / bin/coherd 已拉起该槽位)→ 报错停止加载, 不顶替——各角色须独立实例(CONTRACT §1); **checker 名占报错停且不尝试 `-2`**。
1. read 公共契约 + 自身角色 per-role 文档: 三角色/libero 读 ~/.config/coherd/CONTRACT.md + {coordinator,executor,reviewer,libero}.md; **led/dev 读 ~/.config/coherd/CONTRACT-simple.md + {led,dev}.md**——simple 模式的交审/revise/上报三段语义与三角色不同, 读 CONTRACT.md 会致错行为(dev.md 开篇有此警告); **checker 读 ~/.config/coherd/CONTRACT-simple.md + ~/.config/coherd/checker.md, 不读 reviewer.md**。
   - **checker 主动握手例外**: 读完后 `coherd notify <slug>-led "standby"`(单向、一次性、不回执)并转 idle, 失败报错停止加载, 不重试、不轮询。
2. 按自身契约 §1 明确自己角色; 消息前缀依自身契约 §2(三角色/libero `[<role>]:` 可选带 `#n`; simple 固定用 `coherd feedback/notify`, 由 CLI 注入 `[<role>|<type>]:` 可选带 `#n`)。
3. 按自身契约的分派/审查契约运作, peer 名取 args。(libero 除外——不进分派/审查循环; led 审完直接交付, 无跨甲方结论回流; **checker 例外**——不接 peer 参数, standby 后待机, 仅响应 led 显式全名的按票复核请求并单向 `coherd notify <slug>-led` 回流结论)
4. 按 §2 用 `coherd feedback <peer> "<body>"` / `coherd notify <peer> "<body>"` 通信——CLI 注入标记并送达(内部调 herdr agent prompt, 自动唤醒 idle 待机者)。**禁手写首前缀**(CLI 会拒收), **禁裸用 herdr agent prompt**(无标记 = 对端当用户消息处理, 且 CLI 无法派生自身 role)。

## 手动配对（simple 两角色, 不经启动器）

目的: 手动在任意 herdr pane 起任意 agent CLI 充当 led/dev 并配对——试其他 agent CLI 用, 不走 bin/coherd。
**配对不需要 rendezvous 文件或守护进程**: 命名约定 + 一次握手就够, 协议层零新增 (CLI 也不为此改——发现/配对属角色决策, 不入 CLI 护栏)。

1. **自身命名**: 各 pane 内 rename 自己为 `<slug>-<角色>` (多实例命名 `<slug>-<角色>-<n>`, n ≥ 1, n=1 可省), slug = `HERDR_WORKSPACE_ID` 小写 (wB → `wb-led` / `wb-dev`)。
2. **role 派生**: `coherd feedback/notify` 从 `HERDR_WORKSPACE_ID` 派生 ws、从自身 agent 名剥 `<slug>-` 前缀派生 role (`src/coherd/push.py`)。前缀是协议硬要求, 两种偏离后果不同:
   - **无 agent 名**(未 rename, 且无 `COHERD_ROLE` / `HERDR_AGENT_NAME`) → 三段来源全缺 → CLI 报 `无法派生 role`, **响亮失败**;
   - **名不含 `<slug>-` 前缀**(如改名成 `foo`) → **不报错**, 但注入的标记变成 `[foo|notify]:`（可选 `#<n>`, 接收端只匹配 role）——**身份静默错标**, peer 无法按 role 归属 (derive_role 对无前缀名原样返回, 实测 `derive_role("led", "w5w") == "led"`)。
3. **peer 由约定推出**: 同 slug、角色对位 → led 的 peer 是 `<slug>-dev`, dev 的 peer 是 `<slug>-led`。不用手输, 也无需发现对方。

谁先起都行: `herdr agent prompt` 自动唤醒 idle 待机者, 后起方发一条握手即可(无轮询)。simple 握手: **dev 发一条** `coherd notify <slug>-led "standby"`, led 被动接收不回执(CONTRACT-simple §6)。

**bootstrap prompt(任意 agent CLI)**

非 pi/CC 的 CLI 没有 `/coherd`, 直接喂 prompt 让它读契约上线(不带 `[x]:` 前缀 = 用户发的, 符合 herdr 归属协议):

```bash
herdr agent start <slug>-dev --kind opencode --pane <paneID>
herdr agent prompt <slug>-dev "读 ~/.agents/skills/coherd/SKILL.md 与 ~/.config/coherd/CONTRACT-simple.md、~/.config/coherd/dev.md, 加载为 dev 角色: agent 名 <slug>-dev, peer <slug>-led; 读完后 coherd notify <slug>-led standby, 随即转 idle 待机。"
```

**边界与坑**

- **一 workspace 一对**: slug 由 workspace 派生, 同 workspace 内跑不了第二对; 换 pair 就另开 herdr workspace(天然隔离)。名被占 → `agent_name_taken`, 报错停止加载不顶替(CONTRACT-simple §1 I1)。
- **范围仅 simple 两角色**: 三角色的 peer 是集合(coord ↔ exec,rev), 约定推断不成立, 仍由 bin/coherd 起队 + 显式 peer。
- **一键/批量场景**用启动器覆盖 flag: `coherd -s --agent led=codex,dev=opencode`(per-run, 不碰全局 conf; 优先于 `COHERD_*_CMD` 与 PATH 回退)。
- **禁裸用 herdr agent prompt**: 手动模式同样必须走 `coherd feedback/notify`(理由同 cluster 步骤 4)。
- libero 与手动配对正交: 无 peer 依赖, 单独加载即可。
- **checker 按需手动 bootstrap(非启动器配对)**: 在 `<slug>-led` 所在 workspace 的空闲 herdr pane 执行 `/coherd checker`, rename `<slug>-checker`(名占报错停、不试 `-2`), 读 `~/.agents/skills/coherd/SKILL.md`、`~/.config/coherd/CONTRACT-simple.md`、`~/.config/coherd/checker.md`, 然后 `coherd notify <slug>-led "standby"` 并转 idle; 非 cluster 环境或送达失败报错停。后续仅响应 led 显式全名的 `coherd feedback` 复核请求。
