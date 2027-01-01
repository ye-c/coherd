# 会话治理参考（自动上下文治理，定义处）

> 本文件是自动上下文治理的**单一权威定义处**：默认数值、阈值分档、滞回、卡住判据、回顶/熔断、
> 焦点模板、重载文本、配置键、状态/审计路径、启停、退化与双重重载说明**只在本文给出**；
> `roles/CONTRACT.md` §9 ②b 与 `roles/coordinator.md`「会话治理」只引用不复述数值。
> 实现：`extensions/coherd-governance.ts`（L1 进程内自治理）+ `coherd compact`（L2 外部兜底）。
> 规格/验收标准里出现的 `3` / `N` 等为初始建议起点，**权威默认值以本文件为准**。

## 1. 分层模型

| 层 | 名称 | 动作 | 触发者 |
| --- | --- | --- | --- |
| L0 | 输入端预防 | 路径式交审、通信精简（见 `docs/token-control.md`） | 现有契约条款 |
| L1 | 进程内自治理（**主路径**） | coherd 角色进程在安全边界按阈值自动压缩自己 + 主动重读契约 | 扩展自身（`turn_end` / `agent_settled`） |
| L2 | 外部兜底 | `coherd compact <peer>`（用户手动 / 无扩展能力的运行时 / 应急 / orchestrator 每 tick 自动触发） | 用户或 orchestrator |
| L3 | 熔断与审计 | 冷却、回顶熔断、每会话上限、失败记录、审计落盘 | L1 / L2 |

自动压缩属**机械维护动作**：不是任务分派、不产生审查结论、不改变任务状态、不代替角色决策。
L1 覆盖全部 coherd 角色（含协调者自身——协调者无法对自己发起外部治理动作）。

## 2. 激活判据（L1）

进程内自治理只在「当前会话确为 coherd 角色」时激活，与 `src/coherd/push.py` 角色派生一致：

1. 显式角色源：`COHERD_ROLE`，其次 `HERDR_AGENT_NAME`；
2. 否则按当前 pane 查 agent 名：`HERDR_PANE_ID` + `HERDR_SOCKET_PATH` 调 herdr `agent.list`（同 `push.py` 末级 fallback）；
3. 角色解析：去 `<ws>-` 前缀（`HERDR_WORKSPACE_ID` 小写）→ `<role>[-<n>]` → `role` ∈ {coordinator, executor, reviewer, libero, orchestrator, watcher, led, dev, checker}（`orchestrator` 为正式名，`watcher` 保留为兼容别名）。

**显式源优先**：显式角色源（`COHERD_ROLE` / `HERDR_AGENT_NAME`）合法时直接判定，**不查询宿主 socket**；显式源非法时按上列顺序回落下一源；显式源已设但均无法解析 → 返回无法判定，**不回落每事件 socket 查询**（避免非激活会话每回合一次 socket 延迟）。

非 coherd 会话、无法确定角色（无 env / 无 socket / socket 查询失败）→ **不激活**：不压缩、不注入重载消息、不写状态。
**激活范围如实说明**：激活仅依据显式 env / agent 名是否属角色词汇，**不校验该会话是否加载过角色契约**；扩展全局安装时，任何被命名为角色名的普通 pi 会话（命名巧合）也可能被激活；不需要时在 `governance.json` 写 `{"enabled": false}` 停用或卸载扩展（见 §9）。

**激活时序（延迟/重试激活）**：coherd 启动器先 `pane run` 起进程，检测到 agent 就绪后才 `herdr agent rename` 为 `<ws>-<role>`，且不注入角色环境变量 → `session_start` 事件时角色名常尚不可查。扩展此时**不把未激活固定下来**：在后续 `turn_end` / `agent_settled` 回合边界事件以及 `session_compact` / `session_compact_failed` 压缩事件（`/reload` 后未及激活就压缩的兜底）按同一判据重试解析（每事件至多一次，事件驱动，不建定时器、不 sleep、不轮询）；首次解析出合法角色后完成一次性初始化（state + `activated` 审计恰一次）并锁定不再重查。成功前保持未激活且零副作用（不压缩、不写 state、不发消息）。手动加载/改名场景同样适用；`session_start` 已能解析的路径行为不变（只初始化一次）。

## 3. 默认参数（唯一定义处）

| 参数 | 配置键 | 默认值 | 说明 |
| --- | --- | --- | --- |
| 总开关 | `enabled` | `true` | `false` = 用户停用，一律不自动压、不软提示 |
| 软提示档 | `softPercent` | `40` | 占比 ≥ 该值只**记录审计**，不压缩 |
| 自动档（大窗口） | `autoPercent` | `60` | 窗口 > `smallWindowMaxTokens` 时使用 |
| 自动档（小窗口） | `autoPercentSmallWindow` | `55` | 窗口 ≤ `smallWindowMaxTokens` 时使用（小窗口更早） |
| orchestrator 自动档（角色覆盖） | —（角色固定，无配置键） | `55` | 角色固定阈值，不随窗口分档；含旧别名 watcher |
| peer 治理触发阈值 | —（角色无关，取 `autoPercent` 档（大窗口默认档）） | — | orchestrator tick 判断同 ws peer 是否需外部压缩的读数门槛；`context_pct` 为 null 跳过 |
| 小窗口上限 | `smallWindowMaxTokens` | `128000` | 分档边界（token） |
| 绝对下限 | `minTokens` | `35000` | **仅自动档**要求 `tokens ≥ minTokens`；硬底档不看下限 |
| 硬底档 | `backstopPercent` | `75` | 占比 ≥ 该值 → 下一安全边界**保命压缩**（越过滞回、绝对下限与冷却） |
| 滞回带 | `hysteresisMargin` | `5` | 触发后百分比须回落到 `阈值 − 5` 个百分点以下才重新武装 |
| 自动压缩冷却 | `cooldownMinutes` | `30` | 同进程两次自动压缩的最小间隔（分钟） |
| 连续回顶熔断 | `maxBackToBack` | `3` | 连续该次数「压缩后新读数仍 ≥ 自动阈值」→ 熔断停机 |
| 每会话上限 | `maxPerSession` | `10` | 单会话自动压缩总次数上限 |
| 卡住阈值 | `stuckTurns` | `3` | 连续该次数达压缩触发线的回合边界无成功工具调用/无新增事实 → 判卡住 |
| 外部兜底冷却 | `compactCooldownMinutes` | `30` | `coherd compact` 同 peer 重复调用冷却（分钟） |
| 动态聚焦起草 | `dynamicFocus` | `false` | 开启后（布尔值）自动档与硬底档压缩前执行会话感知的动态 focus 起草（混合静态骨架） |

**阈值判定规则（确定性）：**

- 读数来自运行时上下文占用（`percent` / `tokens` / 窗口大小）；`percent` 或 `tokens` 缺失（null）→ 本轮不判。
- 自动档阈值 = 角色为 orchestrator（含旧别名 watcher）时用角色固定阈值（`55`，不随窗口分档）；其他角色仍按窗口分档（窗口 ≤ `smallWindowMaxTokens` ? `autoPercentSmallWindow` : `autoPercent`）。
- 档位优先级：`backstopPercent` 达线 → 硬底档（**越过滞回、绝对下限与冷却**，仍受熔断与每会话上限约束）；
  否则达自动档阈值且 `tokens ≥ minTokens` 且已武装 → 自动档；否则达 `softPercent` 且软档已武装 → 软提示档（只记录）。
- **滞回**：自动档/软提示档各有一个武装位；触发即解除武装，百分比回落到 `对应阈值 − hysteresisMargin` 以下才重新武装（阈值附近不抖动）。
- **用户停用**（`enabled: false`）→ 一律不压、不软提示（只写一条停用审计可选，不触发动作）。
- **配置校验**：`governance.json` 中 `enabled` 与 `dynamicFocus` 必须为 boolean，各数值必须为**整数**且在合理区间（百分比 0–100，自动/硬底档 1–100，次数/回合数 ≥1，分钟 0–10080，token 数 ≥0）；**未知配置键**（含 `toString` / `constructor` / `__proto__` 等原型链键名，按自有属性判定）不得静默忽略；任何非法 JSON / 类型错 / 非整数 / 越界 / 未知键 → 停用（`enabled: false`）+ 一次性通知用户 + 审计 `config_error`。

## 4. 安全边界门与卡住判据

**安全边界（只在以下边界评估/压缩）：**

1. 回合最终空闲（`agent_settled`，`ctx.isIdle()` 为真且无排队续跑）；
2. 工具链收束后的回合边界（无待执行工具调用、无排队续跑：`ctx.isIdle() && !ctx.hasPendingMessages()`）；
3. 任务边界（交审、回流、收到结论之后）——自然落在上述空闲边界上。

**不压**：进行中回合、工具链中段、有排队消息/续跑（`ctx.hasPendingMessages()`）。
**L1/L2 边界**：L1 的边界门只含进程自身安全边界（回合最终空闲 + 无排队续跑），**不读全局任务记录**；对端所在 workspace（由对端名派生）最新会话目录任务进度无 pending/active 仅是 **L2 外部兜底命令层**的空闲判据（§8），不阻断 L1——协调者长任务空闲等待期间 L1 仍可按阈值自压。

**卡住判据（定义处）：**

- 每到一个 `turn_end` 回合边界、**且上下文占用已达压缩触发线**（自动档或硬底档，取更低者；`percent`/`tokens` 可读）时计一次：**有进展** = 该回合 `toolResults` 非空且至少一条非 error 结果（成功工具调用 / 新增事实）；占用未达触发线时不记「无进展」（该场景本就不会压缩），成功工具调用则始终记账用于清零；
- 连续 `stuckTurns`（默认 3）次**无进展** → 判卡住：**不压缩**，一次性上报阻塞（`hasUI` 时 `ui.notify` 警告 + 审计记录 `stuck`；此后不重复上报）；
- 任意一次有进展 → 计数清零、上报标志复位；阈值 `stuckTurns - 1` 次不判卡住；
- 自上次压缩后无进展不压（不拿摘要掩盖卡死）——由上述 stuck 判据覆盖：连续无进展即判卡住、不压（含硬底档）。
- **实现边界说明**：当前扩展以 `agent_settled` 为主评估点（真实宿主 `turn_end` 时 `ctx.isIdle()` 为 false，turn_end 分支仅在宿主报 idle 时机会式评估；turn_end 仍负责进展记账）；「无工具调用的纯文本回合」只在占用达压缩触发线时计为无进展——连续 `stuckTurns` 个纯问答/汇报回合仍会被判卡住并上报；未达触发线的低占用回合（典型是启动握手 standby 不回执、待机文本回合）不计数，避免误报阻塞（有新进展后计数清零）。

## 5. 冷却、回顶熔断与上限

- **冷却**：同一进程两次自动压缩之间须间隔 `cooldownMinutes`；冷却内达阈值不压（不写压缩动作，可记一条 `cooldown_skip` 审计）。
- **回顶判据（只用新读数）**：压缩完成后设置「等待新读数」；**第一次新请求产生的读数**（压缩完成后的下一个 `turn_end` 的占用读数）仍 ≥ 自动档阈值 → 记一次回顶，`backToBack += 1`；新读数低于阈值 → `backToBack = 0`。
  **压缩完成事件当时的旧读数（上次请求用量）不得计数**——压缩后到下一次请求前读数不会更新（读数滞后）。
- **熔断**：`backToBack ≥ maxBackToBack`（默认连续 3 次回顶）→ `breakerOpen = true`：停止一切自动压缩（含硬底档），并**一次性通知用户**（`hasUI` → `ui.notify` 错误级；无 UI → 审计记录即可见通道）；只发用户、不发 peer、不广播、不产生 standby。
- **每会话上限**：`autoCount ≥ maxPerSession` → 不再自动压缩（记 `cap_skip`）。
- **硬底档同等记账**：硬底档与自动档同等计入 `autoCount` / 回顶等待 / 冷却起点（冷却对她仍可越过触发）；达上限后再次触发硬底档返回 `cap_skip` 不发起压缩；审计 `actionReason` 区分 `auto` / `backstop` / `manual` / `overflow` / `threshold`（扩展自身动作原因优先于宿主事件通用 `reason`）。
  硬底档评估同样受「等待新读数」门约束：压缩完成后、新请求读数产生前的安全边界**不再次触发硬底档**（不用旧读数复压）。
- **压缩失败/异常（单通道）**：统一由 `session_compact_failed` 事件上报一次——审计 `compact_failed`（含 `errorMessage`）+ 一次性通知用户（`hasUI` → `ui.notify`；无 UI → 审计路径）；`ctx.compact` 的 `onError` 回调只清理待定状态不重复上报；同步调用异常（宿主不会发事件时）在该处单点上报；不自动重试，失败不触发重读。

## 6. 焦点模板与契约重读（定义处）

**角色焦点指令**（传给 `ctx.compact({ customInstructions })`）：

```text
保留：角色身份与契约指针（~/.config/coherd/CONTRACT.md 与本角色 <role>.md）；在途任务/规格/方案/记录/结论文件指针；
未闭环 DoD、阻塞与待裁决事项；下一步动作。
丢弃：逐轮审查长文、大工具输出与日志、已闭环细节。
```

**动态聚焦起草（issue 47）：**

- **开关与分档**：`dynamicFocus: true` 开启；对自动档与硬底档同样生效。默认 `false`（使用纯静态骨架）。
- **混合聚焦**：压缩聚焦文本 = 固定静态骨架（角色身份与契约指针、在途指针类别、丢弃清单、非行动指令约束）+ 可选动态具体事实段；静态骨架始终保留，动态段不得稀释或覆盖静态红线。
- **输入与输出预算**：仅用当前已加载模型起草一次；输入从会话历史提取并按头尾预算截断（头≤8000 字符、尾≤32000 字符且尾部为主，中间标注 `[...省略...]`），单次调用输出上限≤2048 tokens（`maxTokens`），硬超时≤10 秒；草稿本地硬截断≤1500 字符（截断后仍属来源 `dynamic`）。
- **失败退静态**：无模型、超时、异常、输出为空、仅思考块或 provider 侧长度截断（`stopReason=length`）→ 审计标记为回退静态（`fallback`），退回纯静态骨架照常发起压缩，不得为起草失败放弃压缩。
- **二次安全校验与一次性降级**：只读预判 → await 起草 → 复查安全边界、快照指纹（条目数 + 最后条目 id）与 await 期间是否有压缩；若边界已离开、期间发生任何来源压缩、快照变化或重评非压缩 → 弃草案并记 `draft_discarded` 审计（原因枚举：`boundary` / `snapshot` / `compacted` / `reeval`，不含正文）、零状态副作用，并在开启 `dynamicFocus` 时置一次性静态降级标志（下一次触发跳过起草直接静态压缩一次，随后恢复）。
- **红线约束**：起草只陈述客观事实指针，不得写成压缩后的行动指令；自动治理扩展**不读全局任务记录**或外部任务文件，不引入新外部依赖。

**契约重读文本（任何来源的压缩完成后主动触发一次轻量回合）：**

```text
会话治理重载（不是任务分派）：请重读 ~/.config/coherd/CONTRACT.md 与你自己角色的 ~/.config/coherd/<role>.md 正文，
恢复角色身份与条款记忆；重读完成后继续压缩前的在途动作（沿用未闭环 DoD、阻塞与下一步动作），
确无在途动作时才结束本回合待机。本消息不要求上线确认或回执。
```

- 文本中 `<role>` 为占位符，发送前替换为**已解析的实际角色名**（不残留字面占位符）；模板本身保持不含上线确认/回执要求。
- **重读投递时点（安全点，恰一次）**：不得在宿主「压缩进行中」窗口（`session_compact` 事件内）同步投递（真实宿主会拒绝提交）；
  - 扩展自身发起的压缩：由 `ctx.compact` 的 `onComplete` 回调投递（宿主已清压缩状态后的安全点）；
  - 外部/手动/非重试压缩：事件返回后一拍（一次性宏任务，非轮询）尝试安全点，仅当宿主空闲且无排队消息时提交；
  - 溢出重试（`willRetry`）：等重试结束后的安全事件（`agent_settled` / `turn_end`）投递，不打断重试；
  - 仍非安全时 pending 保留到下一个安全事件；**每压缩恰投递一次**。
  - **投递失败可观测边界（如实）**：仅**同步抛错**与可观测 promise reject 会记 `reload_failed`（不写 `reload_triggered`）；真实宿主 `sendUserMessage` 返回 void，异步拒绝由宿主 runner 记录（本扩展**不可观测**）——因此靠「只在宿主确认安全点投递」规避，不承诺审计所有异步拒绝。
  - 文本来源：本文件定义扩展模板（`RELOAD_TEXT`，经 `renderReloadText(role)` 渲染）；CLI 兜底使用同义的 `RELOAD_MSG`（经 `render_reload_msg(peer)` 渲染 `<role>`）——两套同义文本，语义一致（无上线确认要求）。
- 重读文本**不含上线确认/回执要求**（与启动握手分离）；压缩失败不触发重读。
- 重读文本**不得无条件要求结束本回合待机**：压缩可能发生在在途任务中（如宿主 `overflow`），无条件待机会让对端丢弃在途任务、集群断链；只要求有在途动作则继续，确无在途动作才待机。
- 任何来源（自动 `auto`/`backstop` 与宿主 `threshold` / 手动 `manual` / 溢出 `overflow`）的压缩完成都触发重读。
- 若压缩伴随溢出重试，重读排在重试之后，不打断重试。

## 7. 配置、状态与审计路径

- 配置目录根：`${COHERD_CONFIG_HOME:-$HOME/.config/coherd}`。
- 配置文件：`<配置根>/governance.json`（可选，缺省用 §3 默认值；只写要覆盖的键）。**配置解析失败**（非法 JSON/类型错/非整数/越界/未知键）→ 自动压缩停止（按停用处理）并一次性通知用户（`ui.notify` + 审计 `config_error`）。
- 状态文件：**每会话独立文件** `<配置根>/governance/state/<sessionKey 安全化>-<sha256 前 8 位>.json`（短哈希后缀防截断/替换碰撞）（内容：冷却时间、自动压缩次数、回顶计数、熔断状态、卡住计数、通知标志）；多会话并行互不覆盖，重载后按 sessionKey 恢复；写入用**原子替换**（临时文件 + 重命名，不产生半写）；sessionKey 中的非法字符替换为 `_` 防路径穿越。
  状态文件名升级（加短哈希后缀）后**旧状态文件不迁移**：旧文件名（无后缀）不再命中，冷却/次数/回顶/熔断/卡住计数从新文件重置（可删除旧文件）；不做迁移属已知取舍。
- 审计文件：`<配置根>/governance/audit.jsonl`（单行 JSON：`ts` / `session` / `role` / `event`（soft/compact_request/compact_complete/compact_failed/back_to_back/breaker/stuck/cooldown_skip/cap_skip/config_error/draft_discarded 等）/`detail`；`compact_request` 记录 `reason` / `percent` / `tokens` / `focus_source`（`static` / `dynamic` / `fallback`）/ `draft_ms` / `input_chars` / `truncated` / `attempts` / 可选 `fail_reason`；弃草案记 `draft_discarded` 事件且 `reason` 取值 `boundary` / `snapshot` / `compacted` / `reeval`）；**不含秘密**（不落消息正文、草稿或请求片段、不写 API key）。
- 外部兜底冷却记录：`<配置根>/governance/compact-state.json`（`{ "<peer>": {"last_compact_at": <epoch 秒>, "force": <bool 用户显式触发标记>} }`）。
- 以上全部写**配置目录**（不落业务仓库）；写入失败不阻塞主流程（以 best-effort 处理，不抛到角色回合里）。
- **无 UI 可见通道**：`ctx.hasUI` 为假时，用户可见通道 = 上述审计文件路径（扩展在回合内也可用一行提示文本带出该路径）。

## 8. 外部兜底（L2）语义与强制

命令：`coherd compact <peer> [--focus <文本>] [--settle <秒>] [--force]`。

- **自动触发（orchestrator tick）**：orchestrator 每 tick 读 `coherd status` 的 `context_pct`，对**同一 workspace** 的 coherd 角色 peer（排除 orchestrator 自身）中达 **peer 治理触发阈值**（取 `autoPercent` 档（大窗口默认档），角色无关）者，每 peer 每 tick 至多一次调用 `coherd compact <peer>`；读数缺失（null）跳过；空闲判据与冷却**由命令层强制**（拒绝即跳过，不重试、不轮询等空闲、不用 `--force`、不直调 prompt）。治理触发独立于时段分型与自主运行模式口令（忙时与闲时 tick 均可）。`context_pct` 只用于观察提醒与治理触发，不得用于活性判定。

- **空闲判据（写死，命令层强制）**：**对端所在 workspace（由对端名派生）最新会话目录**的任务进度列表（该会话目录的 `*.task.md`）**无 `pending` / `active`** → 允许；该目录仍有任一 `pending`/`active` → 拒绝并提示。作用域**比 `coherd task list --ws <ws>`（扫描该 ws 全部 session）更窄**：只查该 ws 最新会话目录；其他 ws 与同 ws 历史旧 session 的残留**不计**（task list 仍会显示）；无该会话目录 → 视为无在途。
- **同 ws 单一活跃 session 目录（多线 / 全开）**：同一 ws 任一时刻至多一条活跃 session 目录（按 ws 取字典序最新者），多线与全开各线共用；历史旧目录仅作只读归档（不迁移不删除），空闲判据按**整 ws 保守**——任一在途即拒绝压缩，不因多线拆分目录而放宽。**目标 ws 派生**：从对端 agent 名 `${ws}-<role>[-<n>]` 从右定位角色词、其左侧为 ws（支持 ws 含连字符与实例序号）；对端名派生优先，仅无法派生时回退调用方显式/env ws（调用方 env ws 不得覆盖对端 ws，跨 ws 检查目标 ws）。调用方显式声明为**用户触发**（`--force`）→ 越过该检查。
- **解析失败 fail-safe**：目标 ws 最新会话目录中任一任务记录无法解析/读取失败不得当作「无在途」放行——视为存在在途（阻断，除非用户显式 `--force`），并给出可见提示。
- **第二条重载不丢（发送前预检 + 确认对端压缩完成）**：
  - **路径预检（发送前）**：取对端 pi 会话记录文件路径（herdr agent list 的 `agent_session.value`；只接受 pi 类型会话，非 pi 不认以免白等）。有 `HERDR_SOCKET_PATH` 直连 agent.list；无该 env（普通 shell 调用）回退宿主 `herdr agent list` CLI 查询。**同时校验会话记录可读/可取大小**（`getsize` 成功——否则无法记录起始偏移）；取不到路径或大小不可取 → **不发送 `/compact`**，报错「无法取得或读取对端 pi 会话记录文件（未发送 /compact）」并非零退出，提示可用 `--settle <秒>` 显式覆盖（文案与「已发送但超时」区分）。
  - **完成判据**：`/compact` 投递后不依赖 herdr `agent wait`（那是**当前态匹配**，对已 idle 的 peer 立即返回，不等待压缩）——发送前记录对端会话文件当前大小作为偏移，之后有界轮询（间隔 200 ms）该偏移之后新增的 `type=compaction` 条目，出现即确认压缩完成，再留 **0.3 秒极短宽限**（`COMPACT_CONFIRM_GRACE_S`，**经验值**，让宿主完成事件派发并清压缩状态；若其他扩展 handler 耗时超宽限仍可能撞「压缩进行中」守卫）后投第二条。
  - **截断即无法确认**：会话文件被截断/轮转（大小回退到发送前偏移之下）或偏移记录失败 → 判未确认（False），**不回退文件头重扫**（防止把文件内旧 compaction 条目当本次完成）。
  - **增量读取**：每轮只读上次已消费完整行之后的新字节（半行留待下轮续读），不重复扫描已读段；宽限受剩余超时预算截断（总等待不超过超时）。
  - **默认超时 90 秒（90000 ms，`COMPACT_WAIT_DONE_TIMEOUT_MS`）**（实测较大上下文压缩可能 >30s）。判据不看 agent 状态——**idle 与 done 均视为可接收**（不存在排除 done 的误超时）。超时/无法确认 → 提示并非零退出（**不投第二条、不报成功、不写冷却记录**）；提示说明「超时后压缩可能仍会完成，可随后补发契约重载，或用 `--settle <秒>` 显式覆盖」。
  - `--settle <秒>` 显式覆盖：跳过完成确认，改为两次投递间固定 sleep 指定秒数（旧行为，**不保证确认压缩完成**）。轮询仅属 CLI 有界运维命令内，不是 agent 探活。
- **冷却/幂等（命令层强制）**：同 peer 最近一次成功压缩时间落在 `compactCooldownMinutes` 窗口内 → 拒绝并提示（`--force` 可越过）。`--force` 仅用户显式触发使用，agent 不得代为添加；**`--force` 在输出与冷却记录中带显式用户触发标记**（ `force: true` ）便于事后核对。
- `ok`（两条均 accepted）时写入冷却记录；写失败不阻塞已成功的压缩；`ok=False` 不写记录。
- 不得用状态读数轮询等空闲（轮询禁令）；不得读审计日志/进程列表做探活；需等待边界只允许**三类合法方式**：宿主等待空闲原语 / 本命令的「会话记录新增 compaction 条目」有界轮询完成判据 / 用户显式触发（`--force` / `--settle`）。
- **重载消息不含上线确认/回执要求**（与启动握手分离）；两条投递顺序不变：先 `/compact <聚焦提示>`，再契约重读消息；**重载文本的 `<role>` 占位符按对端 agent 名中的角色名替换**（无法解析时回退为「角色」），不残留字面量。
- 任务闭环时 coordinator 应把对应 tracker `--set done`，否则**目标 ws 最新会话目录**的在途记录会让兜底被拒（只能用户 `--force` 越过）——这是记录态判据的已知耦合与例外。

## 9. 启用 / 停用 / 调参 / 安装 / 卸载

- **启用**：安装扩展（默认位置见下）且当前会话为 coherd 角色即自动激活；`coherd compact` 始终可用作兜底。
- **停用**：`governance.json` 写 `{"enabled": false}`（L1 停，L2 兜底仍可用）；卸载扩展见下。
- **调参**：在 `governance.json` 覆盖 §3 任一配置键，值类型与默认值一致。
- **安装（install.sh 幂等）**：`extensions/coherd-governance.ts` → `${PI_CODING_AGENT_DIR:-$HOME/.pi/agent}/extensions/coherd-governance.ts`；目标已有非符号链接文件且内容不同先备份为 `.bak`（覆盖式只留一份）再覆盖；内容相同跳过（不留垃圾备份）；符号链接则替换为实文件。
- **卸载**：删 `${PI_CODING_AGENT_DIR:-$HOME/.pi/agent}/extensions/coherd-governance.ts`（必要时 `/reload` pi 使其卸载）；可选删 `<配置根>/governance/` 与 `governance.json`。
- **上下文读数目录同源**：上下文读数推导（上下文占用百分比）的 agent 配置目录同样遵循 `PI_CODING_AGENT_DIR`（未设用默认 `~/.pi/agent`）读取模型窗口，与安装/扩展一致。

## 10. 退化路径与双重重载

- **非 pi / 未安装扩展 / 未激活**：不获得自动自治理，退化到 L2（用户或 orchestrator 自动触发 / 用户手动 `coherd compact`）+ L0。外部兜底不得用轮询探测空闲。
- **双重重载冗余（D9）**：pi 启用扩展时，外部 `coherd compact` 会先让对端压缩，压缩完成事件触发扩展重读；随后命令的第二条兜底重载也到达 → 可能重读两次。**接受**（冗余但无害，最多多一次重读）；不做跨进程去重。
- **orchestrator**：orchestrator 是 peer L2 治理的自动触发者（每 tick 按上节「自动触发」口径调用 `coherd compact <peer>`），其自身上下文由同一进程内自动治理机制承担（不豁免，角色固定阈值见 §3）。orchestrator 缺位时 peer L2 自动治理不成立——L1 仍生效，用户可手动 `coherd compact`。监控与观察不改动作：推进消息尾部附一行上下文占用观察 + 本地记录，不用于活性判定。
- **读数滞后**：上下文占用读数是上一次请求的用量，压缩后到下一次请求前不会更新；不得用它验证「刚压完降没降」——压缩是否成功看压缩完成事件，回顶只看压缩后新请求产生的读数。
