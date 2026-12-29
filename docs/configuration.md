# 配置

coherd 的配置面很小：各槽位的启动命令 + 布局。所有配置走 `COHERD_` 前缀环境变量，可选配置文件为 `~/.config/coherd/coherd.conf`。

## 槽位启动命令（契约）

三角色模式三槽位（默认）：

| 变量 | 角色 | 说明 |
| ------ | ------ | ------ |
| `COHERD_COORDINATOR_CMD` | coordinator | 启动协调者 agent 的命令（可带参数） |
| `COHERD_EXECUTOR_CMD` | executor | 启动执行者 agent 的命令（可带参数） |
| `COHERD_REVIEWER_CMD` | reviewer | 启动审查者 agent 的命令（可带参数） |

双角色简易模式（`coherd -s`）两槽位：

| 变量 | 角色 | 说明 |
| ------ | ------ | ------ |
| `COHERD_LED_CMD` | led | 启动检查者（协调+审查合一）agent 的命令（可带参数） |
| `COHERD_DEV_CMD` | dev | 启动执行者 agent 的命令（可带参数） |

三角色与 `-s` 互不影响：`-s` 只解析 led/dev 两个 CMD，三角色模式的三个 CMD 在该模式下不使用（反之亦然）。全开模式（`-f/--full`）解析全部五个槽位 CMD（coordinator / executor / reviewer / led / dev）；与 `-s` 互斥，可与 `-e N` 组合（缺省 1），强制 tabs 布局（`-p` 忽略告警、`-t` 冗余），并为辅助角色 libero / orchestrator 预留两个空 tab（不 spawn，由用户手动加载）。simple 模式可选的独立辅助审查角色 checker **无启动器 CMD、无启动配置项**，默认只在 led 所在 workspace 手动加载（`/coherd checker`）；libero / orchestrator 默认同样不由启动器拉起（例外：`--auto`，见下节）。

**按角色契约分流**：`-f` 要求 `~/.config/coherd/CONTRACT.md` 与 `CONTRACT-simple.md` 同时存在；启动 brief 按角色注入事实源与回执权威——coordinator / executor / reviewer 读 `CONTRACT.md`（回执 `CONTRACT §7 D10`），led / dev 读 `CONTRACT-simple.md`（回执 `CONTRACT-simple §2`）。所有槽位共享同一 ws 短号与同一 session 目录；agent 名保持 `${ws}-<role>`（`-e N≥2` 时 `${ws}-executor-<n>`），不含 line 段。

**`-f` 与 `-s` 互斥**：`coherd -f -s` 报错早退、不创建 workspace。

**全自主模式（`--auto`）**：`coherd init --auto` 隐含 `-f` + 恒 tabs，除 `-f` 的核心槽位（4+N 个，N = `-e` 的 executor 数）外再拉起 3 个辅助角色（libero / orchestrator / checker，各一号）= 默认 8 个 agent / 8 个 tab（`-e N` 时 7+N 个；coord 占 root tab）。辅助角色启动失败 / 识别超时 / blocked 只 WARN 跳过，不终止启动（核心槽位失败仍报错退出）。辅助角色仍**无启动器 CMD 配置项**：默认回退语义最近的核心槽位命令（libero / orchestrator → `COHERD_COORDINATOR_CMD` → `pi`；checker → `COHERD_REVIEWER_CMD` → `pi`），要单独指定用 `--agent libero=<cmd>` / `--agent orchestrator=<cmd>` / `--agent checker=<cmd>`（仅本次运行）。同时启动器把 `--auto` 当作用户显式口令注入 brief（`CONTRACT.md` §13）：coordinator、led、orchestrator 各收一份，各自回一行确认模板；**tick 仍需你侧定时器，启动器不自建**（未配则停摆，只能逐票手动推进）。同 label 已存在时 `--auto`（未配 `init`）仍幂等聚焦退出；要重建请用 `coherd init --auto`。

契约：

- 值是**完整命令字符串**（路径 + 参数），经 `pane run` 原样执行，例如 `~/bin/executor-cli --cwd .`。含空格需自行引号；coherd 不解析不加工。
- 命令启动的进程必须能被 herdr 识别成 agent（herdr 内置 21 种 agent 探测，见 docs/agents.md），否则 coherd 会在识别阶段超时报错。
- **coherd 不注入任何环境变量、不加载 ~/.agents/env、不传 flag**。如果命令需要密钥/模型配置，写在你自己 wrapper 里面（比如 `export` + exec 你的 CLI）。

## 启动命令解析顺序

同一槽位的最终启动命令按以下优先级解析（高 → 低），与 `bin/coherd` 实现一致：

1. **`--agent role=cmd[,...]`**（命令行）——per-run 一次性覆盖，如 `coherd -s --agent led=codex,dev=opencode`、`coherd -f --agent led=codex,dev=opencode`；不写 conf、不改环境变量，只影响本次启动列出的角色。角色名取 `coordinator` / `executor` / `reviewer` / `led` / `dev`；多执行者模式下，按角色的启动命令覆盖对全部该角色实例生效。
2. **`COHERD_*_CMD`** 环境变量 / `~/.config/coherd/coherd.conf`（见上两节）。
3. **PATH 回退**，按回退表查找 `pi` / `omp`（见表）。
4. 仍缺失 → die，并指向本文件。

`--agent` 中未列出的角色照常走 2 / 3 层；覆盖值与 `COHERD_*_CMD` 同信任级（同一个 `pane run` 命令行）。

## 默认回退（未设置 CMD 时）

| 变量未设置 → | 回退查找 PATH | 仍缺失 → |
| -------------- | -------------- | ----------- |
| `COHERD_COORDINATOR_CMD` | `pi` | die，提示 docs/configuration.md |
| `COHERD_EXECUTOR_CMD` | `omp` | 同上 |
| `COHERD_REVIEWER_CMD` | `pi` | 同上 |
| `COHERD_LED_CMD` | `COHERD_COORDINATOR_CMD`（若设）→ 否则 `pi` | 同上 |
| `COHERD_DEV_CMD` | `COHERD_EXECUTOR_CMD`（若设）→ 否则 `omp` | 同上 |

`led` / `dev` 多一级回退：未设 simple 专属 CMD 时复用你已配好的 coordinator / executor 命令，避免为简易模式重复配置（reviewer 命令在 `-s` 下不使用）。

回退只是便利，不是 coherd 对特定 CLI 的依赖。回退表里的名字指“名为该名字的命令”，不指定具体实现；该命令的语言/行为由 CLI 自身决定；brief 与 coherd 自身输出固定为中文，CLI 实例的默认语言可能不同（不强制对齐）。

## coherd.conf

可选，`~/.config/coherd/coherd.conf`，被 `source` 执行（bash 语法，非解析 key=value）：

```bash
# 示例: ~/.config/coherd/coherd.conf
COHERD_COORDINATOR_CMD=~/bin/my-coordinator
COHERD_EXECUTOR_CMD=~/bin/my-executor
COHERD_REVIEWER_CMD=~/bin/my-reviewer
# 双角色简易模式 (coherd -s) 可选; 不设则回退上面两个
COHERD_LED_CMD=~/bin/my-led
COHERD_DEV_CMD=~/bin/my-dev
```

优先级：**已显式设置的 `COHERD_*` 环境变量 > conf**。conf 先加载，再被环境中已存在的同名变量覆盖——命令行 `COHERD_X=… coherd` 永远压过 conf。

仅 `COHERD_` 前缀变量会被 conf 影响；其他变量照常随 pane shell 继承，coherd 不干预。

## 其他变量

| 变量 | 默认 | 说明 |
|------|------|------|
| `COHERD_CONF` | `~/.config/coherd/coherd.conf` | conf 路径；可在运行前覆盖 |

注：多执行者模式下（`-e N`），按角色的启动命令配置与覆盖（`COHERD_EXECUTOR_CMD` 或 `--agent executor=...`）对全部该角色实例生效。

## FAQ：coherd 报"未找到 xx 的启动命令"

1. 设置对应 `COHERD_*_CMD` 指向你的 agent CLI（推荐），或
2. 把回退名 `pi`/`omp` 放进 PATH，或
3. 确认你的 CLI 在 herdr 21 种可识别列表内（docs/agents.md），否则改用列表内的。

## herdr 相关

- coherd 需要 herdr CLI 在 PATH；server 未运行时自动后台拉起 headless server。
- agent 识别靠 herdr 内置 21 种 kind 探测进程（不经 `--kind` 指定）：coherd 一律 `pane run <CMD>` 再探测。列表与机制见 docs/agents.md。
