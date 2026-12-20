/**
 * coherd-governance — L1 进程内自动上下文治理扩展（pi）。
 *
 * 定义处（默认数值 / 判据 / 配置键 / 路径）：docs/governance.md。
 * 本文件只实现：
 *   1. 激活判据（与 src/coherd/push.py 角色派生一致；非 coherd 会话不激活）
 *   2. 阈值分档 + 绝对下限 + 滞回 + 软提示档（只记录）
 *   3. 安全边界门（只在 ctx.isIdle() && !ctx.hasPendingMessages() 时评估）
 *   4. 卡住判据（连续 N 回合无成功工具调用 → 不压，一次性上报阻塞）
 *   5. 冷却 / 新读数回顶（压缩后第一个新请求读数）/ 熔断 / 每会话上限
 *   6. 任何来源压缩完成后主动触发一次契约重读回合（含溢出重试排队其后；文本无上线确认要求）
 *   7. 失败记录 + 用户可见通道（有 UI 用 ui.notify，无 UI 以审计路径为通道）
 *
 * 仅 type-only import（零运行时第三方依赖），纯逻辑全部导出供 bun 单测。
 */

import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";

export const CONTRACT_ROLES = [
  "coordinator",
  "executor",
  "reviewer",
  "libero",
  "watcher",
  "led",
  "dev",
] as const;
export type ContractRole = (typeof CONTRACT_ROLES)[number];

export interface GovernanceConfig {
  enabled: boolean;
  softPercent: number;
  autoPercent: number;
  autoPercentSmallWindow: number;
  smallWindowMaxTokens: number;
  minTokens: number;
  backstopPercent: number;
  hysteresisMargin: number;
  cooldownMinutes: number;
  maxBackToBack: number;
  maxPerSession: number;
  stuckTurns: number;
  compactCooldownMinutes: number;
}

/** 默认参数（与 docs/governance.md §3 一致；权威定义在文档） */
export const DEFAULT_CONFIG: GovernanceConfig = {
  enabled: true,
  softPercent: 40,
  autoPercent: 60,
  autoPercentSmallWindow: 55,
  smallWindowMaxTokens: 128000,
  minTokens: 35000,
  backstopPercent: 75,
  hysteresisMargin: 5,
  cooldownMinutes: 30,
  maxBackToBack: 3,
  maxPerSession: 10,
  stuckTurns: 3,
  compactCooldownMinutes: 30,
};

export interface ContextUsageLike {
  tokens: number | null;
  contextWindow: number;
  percent: number | null;
}

export interface AgentInfo {
  pane_id?: string;
  name?: string;
}

export interface ActivationEnv {
  COHERD_ROLE?: string;
  HERDR_AGENT_NAME?: string;
  HERDR_WORKSPACE_ID?: string;
  HERDR_PANE_ID?: string;
  HERDR_SOCKET_PATH?: string;
}

// ── 激活判据 ──

function normalizeRole(raw: string, ws: string | undefined): ContractRole | null {
  let base = raw;
  const prefix = ws ? `${ws}-` : "";
  if (prefix && base.startsWith(prefix)) base = base.slice(prefix.length);
  const m = base.match(/^(.*?)-([1-9][0-9]*)$/);
  const role = m && (CONTRACT_ROLES as readonly string[]).includes(m[1]) ? m[1] : base;
  return (CONTRACT_ROLES as readonly string[]).includes(role) ? (role as ContractRole) : null;
}

/** 显式 env（COHERD_ROLE → HERDR_AGENT_NAME）→ 按 pane 查 agent 名；无法确定 → null（不激活）。 */
export function resolveActivation(env: ActivationEnv, agents: AgentInfo[] | null): ContractRole | null {
  const ws = env.HERDR_WORKSPACE_ID ? env.HERDR_WORKSPACE_ID.toLowerCase() : undefined;
  if (env.COHERD_ROLE) return normalizeRole(env.COHERD_ROLE, ws);
  if (env.HERDR_AGENT_NAME) return normalizeRole(env.HERDR_AGENT_NAME, ws);
  if (env.HERDR_PANE_ID && env.HERDR_SOCKET_PATH && agents && agents.length > 0) {
    const hit = agents.find((a) => a && a.pane_id === env.HERDR_PANE_ID && typeof a.name === "string");
    if (hit && hit.name) return normalizeRole(hit.name, ws);
  }
  return null;
}

// ── 配置 ──

function configError() {
  return { config: { ...DEFAULT_CONFIG, enabled: false }, error: null as string | null };
}

/** 解析 governance.json 文本；非法/类型错 → 停用（enabled=false）+ error（调用方通知用户）。 */
export function parseConfig(text: string | null | undefined): { config: GovernanceConfig; error: string | null } {
  if (text == null || text.trim() === "") return { config: { ...DEFAULT_CONFIG }, error: null };
  let raw: unknown;
  try {
    raw = JSON.parse(text);
  } catch (e) {
    const bad = configError();
    bad.error = `governance.json 解析失败: ${(e as Error).message}`;
    return bad;
  }
  if (typeof raw !== "object" || raw === null || Array.isArray(raw)) {
    const bad = configError();
    bad.error = "governance.json 顶层须为对象";
    return bad;
  }
  const obj = raw as Record<string, unknown>;
  const out: GovernanceConfig = { ...DEFAULT_CONFIG };
  for (const key of Object.keys(DEFAULT_CONFIG) as (keyof GovernanceConfig)[]) {
    if (!(key in obj)) continue;
    const v = obj[key];
    if (key === "enabled") {
      if (typeof v !== "boolean") {
        const bad = configError();
        bad.error = "governance.json: enabled 须为 boolean";
        return bad;
      }
      out.enabled = v;
    } else {
      if (typeof v !== "number" || !Number.isFinite(v) || v < 0) {
        const bad = configError();
        bad.error = `governance.json: ${key} 须为非负数字`;
        return bad;
      }
      (out as unknown as Record<string, number | boolean>)[key] = v;
    }
  }
  return { config: out, error: null };
}

// ── 路径 ──

export function configHome(env: Record<string, string | undefined>): string {
  if (env.COHERD_CONFIG_HOME) return env.COHERD_CONFIG_HOME;
  return path.join(env.HOME ?? os.homedir(), ".config", "coherd");
}

export function governancePaths(home: string) {
  const root = path.join(home, "governance");
  return {
    config: path.join(home, "governance.json"),
    state: path.join(root, "state.json"),
    audit: path.join(root, "audit.jsonl"),
    compactState: path.join(root, "compact-state.json"),
  };
}

/** 审计追加（best-effort：写失败不阻塞主流程）。 */
export function appendAudit(auditPath: string, entry: Record<string, unknown>): void {
  try {
    fs.mkdirSync(path.dirname(auditPath), { recursive: true });
    fs.appendFileSync(auditPath, JSON.stringify(entry) + "\n", "utf8");
  } catch {
    // 写失败不阻塞
  }
}

// ── 数值与焦点/重载文本 ──

export function autoThresholdPercent(config: GovernanceConfig, contextWindow: number): number {
  return contextWindow <= config.smallWindowMaxTokens ? config.autoPercentSmallWindow : config.autoPercent;
}

/** 安全边界门：只在最终空闲且无排队续跑时评估/压缩。 */
export function isSafeBoundary(isIdle: boolean, hasPendingMessages: boolean): boolean {
  return isIdle && !hasPendingMessages;
}

export const FOCUS_TEMPLATE =
  "保留：角色身份与契约指针（~/.config/coherd/CONTRACT.md 与本角色 <role>.md）；" +
  "在途任务/规格/方案/记录/结论文件指针；未闭环 DoD、阻塞与待裁决事项；下一步动作。" +
  "丢弃：逐轮审查长文、大工具输出与日志、已闭环细节。";

/** 契约重读文本：会话治理重载，不是任务分派；无上线确认/回执要求。 */
export const RELOAD_TEXT =
  "会话治理重载（不是任务分派）：请重读 ~/.config/coherd/CONTRACT.md 与你自己角色的 " +
  "~/.config/coherd/<role>.md 正文，恢复角色身份与条款记忆；" +
  "重读完成后即结束本回合待机。本消息不要求上线确认或回执。";

/** 重读投递方式：溢出重试（willRetry）→ followUp 排在其后；否则空闲立即、流式 followUp。 */
export function reloadSendOptions(willRetry: boolean, isIdle: boolean): { deliverAs?: "followUp" } {
  if (willRetry) return { deliverAs: "followUp" };
  if (isIdle) return {};
  return { deliverAs: "followUp" };
}

// ── 状态机（纯逻辑） ──

export interface GovState {
  sessionKey: string;
  softArmed: boolean;
  autoArmed: boolean;
  autoCount: number;
  backToBack: number;
  awaitingNewReading: boolean;
  breakerOpen: boolean;
  stuckCount: number;
  stuckReported: boolean;
  lastAutoCompactAt: number | null;
}

export function newGovState(sessionKey: string): GovState {
  return {
    sessionKey,
    softArmed: true,
    autoArmed: true,
    autoCount: 0,
    backToBack: 0,
    awaitingNewReading: false,
    breakerOpen: false,
    stuckCount: 0,
    stuckReported: false,
    lastAutoCompactAt: null,
  };
}

export type GovAction =
  | { kind: "none" }
  | { kind: "soft" }
  | { kind: "compact"; reason: "auto" | "backstop" }
  | { kind: "cooldown_skip" }
  | { kind: "cap_skip" };

/** 回合边界进展记账：有成功工具调用（toolResults 至少一条非 error）＝有进展。 */
export function recordTurnProgress(
  state: GovState,
  config: GovernanceConfig,
  hadSuccessToolResult: boolean,
): { state: GovState; stuck: boolean; newlyStuck: boolean } {
  const s: GovState = { ...state };
  let newlyStuck = false;
  if (hadSuccessToolResult) {
    s.stuckCount = 0;
    s.stuckReported = false;
  } else {
    s.stuckCount += 1;
    if (s.stuckCount >= config.stuckTurns && !s.stuckReported) {
      s.stuckReported = true;
      newlyStuck = true;
    }
  }
  return { state: s, stuck: s.stuckCount >= config.stuckTurns, newlyStuck };
}

/** 压缩完成回调：自动压缩计入冷却起点/会话上限，并进入「等新读数」（回顶判据）。 */
export function onCompactComplete(
  state: GovState,
  config: GovernanceConfig,
  now: number,
  opts: { auto: boolean },
): GovState {
  const s: GovState = { ...state };
  if (opts.auto) {
    s.awaitingNewReading = true;
    s.autoCount += 1;
    s.lastAutoCompactAt = now;
  }
  return s;
}

/** 压缩完成后的第一个新请求读数：仍 ≥ 自动阈值才算一次回顶（连达上限即熔断）。 */
export function onNewReading(
  state: GovState,
  config: GovernanceConfig,
  usage: ContextUsageLike,
): { state: GovState; backToBack: boolean; breakerOpened: boolean } {
  if (!state.awaitingNewReading) {
    return { state, backToBack: false, breakerOpened: false };
  }
  const s: GovState = { ...state, awaitingNewReading: false };
  if (usage.percent == null || usage.tokens == null) {
    return { state: s, backToBack: false, breakerOpened: false };
  }
  const autoPct = autoThresholdPercent(config, usage.contextWindow);
  if (usage.percent >= autoPct) {
    s.backToBack += 1;
    if (s.backToBack >= config.maxBackToBack && !s.breakerOpen) {
      s.breakerOpen = true;
      return { state: s, backToBack: true, breakerOpened: true };
    }
    return { state: s, backToBack: true, breakerOpened: false };
  }
  s.backToBack = 0;
  return { state: s, backToBack: false, breakerOpened: false };
}

/** 安全边界评估（调用方保证处于安全边界）。 */
export function evaluate(
  state: GovState,
  config: GovernanceConfig,
  usage: ContextUsageLike,
  now: number,
): { state: GovState; action: GovAction } {
  if (!config.enabled) return { state, action: { kind: "none" } };
  const s: GovState = { ...state };
  if (s.breakerOpen) return { state: s, action: { kind: "none" } };
  // 卡住不压：连续无进展（stuck）时不压缩（含硬底档与软档）；新进展后计数清零才恢复
  if (s.stuckCount >= config.stuckTurns) return { state: s, action: { kind: "none" } };
  const pct = usage.percent;
  if (pct == null || usage.tokens == null) return { state: s, action: { kind: "none" } };

  const autoPct = autoThresholdPercent(config, usage.contextWindow);
  const rearmAt = (threshold: number) => threshold - config.hysteresisMargin;
  if (!s.softArmed && pct <= rearmAt(config.softPercent)) s.softArmed = true;
  if (!s.autoArmed && pct <= rearmAt(autoPct)) s.autoArmed = true;

  const capReached = s.autoCount >= config.maxPerSession;

  // 硬底档：越过滞回、绝对下限与冷却；仍受熔断（上方已判）与每会话上限约束
  if (pct >= config.backstopPercent) {
    if (capReached) return { state: s, action: { kind: "cap_skip" } };
    s.autoArmed = false;
    s.softArmed = false;
    return { state: s, action: { kind: "compact", reason: "backstop" } };
  }

  // 自动档：占比达线 + 绝对下限 + 已武装
  if (pct >= autoPct && usage.tokens >= config.minTokens && s.autoArmed) {
    if (capReached) return { state: s, action: { kind: "cap_skip" } };
    if (
      s.lastAutoCompactAt != null &&
      now - s.lastAutoCompactAt < config.cooldownMinutes * 60000
    ) {
      return { state: s, action: { kind: "cooldown_skip" } };
    }
    s.autoArmed = false;
    s.softArmed = false;
    return { state: s, action: { kind: "compact", reason: "auto" } };
  }

  // 软提示档：只记录不压
  if (pct >= config.softPercent && s.softArmed) {
    s.softArmed = false;
    return { state: s, action: { kind: "soft" } };
  }
  return { state: s, action: { kind: "none" } };
}

// ── pi 接线 ──

async function lookupAgents(socketPath: string | undefined, timeoutMs = 800): Promise<AgentInfo[] | null> {
  if (!socketPath) return null;
  try {
    const net = await import("node:net");
    return await new Promise<AgentInfo[] | null>((resolve) => {
      let settled = false;
      const done = (v: AgentInfo[] | null) => {
        if (settled) return;
        settled = true;
        resolve(v);
      };
      const sock = net.connect(socketPath);
      let buf = "";
      const timer = setTimeout(() => {
        try {
          sock.destroy();
        } catch {
          // ignore
        }
        done(null);
      }, timeoutMs);
      sock.on("connect", () => {
        try {
          sock.write(
            JSON.stringify({ jsonrpc: "2.0", id: "coherd_gov_list", method: "agent.list", params: {} }) + "\n",
          );
        } catch {
          clearTimeout(timer);
          done(null);
        }
      });
      sock.on("data", (d) => {
        buf += d.toString("utf8");
      });
      sock.on("end", () => {
        clearTimeout(timer);
        try {
          const line = JSON.parse(buf.split("\n")[0] ?? "{}");
          done(line?.result?.agents ?? []);
        } catch {
          done(null);
        }
      });
      sock.on("error", () => {
        clearTimeout(timer);
        done(null);
      });
    });
  } catch {
    return null;
  }
}

export default function coherdGovernance(pi: ExtensionAPI): void {
  let role: ContractRole | null = null;
  let config: GovernanceConfig = { ...DEFAULT_CONFIG };
  let state: GovState | null = null;
  let paths: ReturnType<typeof governancePaths> | null = null;
  let pendingAuto = false;

  const audit = (event: string, detail?: Record<string, unknown>) => {
    if (!paths) return;
    appendAudit(paths.audit, {
      ts: new Date().toISOString(),
      session: state?.sessionKey ?? "",
      role: role ?? null,
      event,
      ...(detail ?? {}),
    });
  };

  const persist = () => {
    if (!paths || !state) return;
    try {
      fs.mkdirSync(path.dirname(paths.state), { recursive: true });
      fs.writeFileSync(paths.state, JSON.stringify(state, null, 2), "utf8");
    } catch {
      // 写失败不阻塞主流程
    }
  };

  const notifyUser = (ctx: ExtensionContext, message: string, level: "info" | "warning" | "error") => {
    try {
      if (ctx.hasUI) ctx.ui.notify(message, level);
    } catch {
      // ignore
    }
  };

  const visibleChannel = () => (paths ? `详见 ${paths.audit}` : "");

  const safeBoundary = (ctx: ExtensionContext): boolean => {
    try {
      return isSafeBoundary(ctx.isIdle(), ctx.hasPendingMessages());
    } catch {
      return false;
    }
  };

  const evaluateAndAct = (ctx: ExtensionContext, usage: ContextUsageLike) => {
    if (!state) return;
    const ev = evaluate(state, config, usage, Date.now());
    state = ev.state;
    persist();
    switch (ev.action.kind) {
      case "soft":
        audit("soft", { percent: usage.percent, tokens: usage.tokens });
        break;
      case "cooldown_skip":
        audit("cooldown_skip");
        break;
      case "cap_skip":
        audit("cap_skip");
        break;
      case "compact": {
        const isAuto = ev.action.reason === "auto";
        pendingAuto = isAuto;
        audit("compact_request", { reason: ev.action.reason, percent: usage.percent, tokens: usage.tokens });
        try {
          ctx.compact({
            customInstructions: FOCUS_TEMPLATE,
            onError: (err: Error) => {
              pendingAuto = false;
              audit("compact_failed", { error: err?.message ?? String(err) });
              notifyUser(ctx, `coherd 自治理：自动压缩失败（${err?.message ?? "unknown"}）；${visibleChannel()}`, "error");
            },
          });
        } catch (e) {
          pendingAuto = false;
          audit("compact_failed", { error: (e as Error)?.message ?? String(e) });
          notifyUser(ctx, `coherd 自治理：自动压缩调用异常；${visibleChannel()}`, "error");
        }
        break;
      }
      default:
        break;
    }
  };

  // 激活解析（可重复调用，事件驱动）；成功 → 一次性初始化（state + `activated` 审计一次）后锁定，不再重查。
  // 失败 → 无任何副作用（不建 state、不写审计、不压缩）。
  const tryActivate = async (ctx: ExtensionContext): Promise<boolean> => {
    if (role) return true; // 已激活即锁定，不重复初始化
    if (!paths) return false;
    const env = process.env as ActivationEnv;
    const agents = await lookupAgents(env.HERDR_SOCKET_PATH);
    const resolved = resolveActivation(env, agents);
    if (!resolved) return false;
    role = resolved;
    const sessionKey = String(ctx.sessionManager.getSessionId?.() ?? "session");
    let loaded: GovState | null = null;
    try {
      const raw = JSON.parse(fs.readFileSync(paths.state, "utf8"));
      if (raw && raw.sessionKey === sessionKey) loaded = raw as GovState;
    } catch {
      loaded = null;
    }
    state = loaded ?? newGovState(sessionKey);
    audit("activated", { role });
    return true;
  };

  pi.on("session_start", async (_event, ctx: ExtensionContext) => {
    paths = governancePaths(configHome(process.env as Record<string, string | undefined>));
    // 配置：非法 → 停用 + 一次通知
    let text: string | null = null;
    try {
      text = fs.readFileSync(paths.config, "utf8");
    } catch {
      text = null;
    }
    const parsed = parseConfig(text);
    config = parsed.config;
    if (parsed.error) {
      audit("config_error", { error: parsed.error });
      notifyUser(ctx, `coherd 自治理配置错误，已停用自动压缩：${parsed.error}；${visibleChannel()}`, "error");
    }
    // 启动事件时角色名可能尚不可查（coherd 启动器先 pane run 后 rename，且不注入角色 env）
    // → 解析失败保留未激活，后续 turn_end / agent_settled 事件重试激活（事件驱动，非轮询）
    await tryActivate(ctx);
  });

  pi.on("turn_end", async (event: { toolResults?: Array<{ isError?: boolean }> }, ctx: ExtensionContext) => {
    if (!role) {
      if (!(await tryActivate(ctx))) return; // 未激活：零副作用（不读 usage、不写 state、不压缩）
    }
    if (!state) return;
    const usage = ctx.getContextUsage() as ContextUsageLike | undefined;
    if (usage && state.awaitingNewReading) {
      const r = onNewReading(state, config, usage);
      state = r.state;
      persist();
      if (r.backToBack) {
        audit("back_to_back", { count: state.backToBack, percent: usage.percent });
        if (r.breakerOpened) {
          audit("breaker", { count: state.backToBack });
          notifyUser(
            ctx,
            `coherd 自治理：连续回顶达到上限，已停止自动压缩并熔断（只通知用户，不广播 peer）；${visibleChannel()}`,
            "error",
          );
        }
      }
    }
    const results = Array.isArray(event?.toolResults) ? event.toolResults : [];
    const hadSuccess = results.some((r) => r && !r.isError);
    const p = recordTurnProgress(state, config, hadSuccess);
    state = p.state;
    persist();
    if (p.newlyStuck) {
      audit("stuck", { stuckCount: state.stuckCount });
      notifyUser(
        ctx,
        `coherd 自治理：检测到连续 ${state.stuckCount} 个回合无进展（疑似阻塞），不执行压缩；${visibleChannel()}`,
        "warning",
      );
    }
    if (p.stuck) return; // 卡住不压（即使占比达自动/硬底档）
    if (usage && safeBoundary(ctx)) evaluateAndAct(ctx, usage);
  });

  pi.on("agent_settled", async (_event, ctx: ExtensionContext) => {
    if (!role) {
      if (!(await tryActivate(ctx))) return; // 未激活：零副作用
    }
    if (!state) return;
    if (state.stuckCount >= config.stuckTurns) return; // 卡住不压
    const usage = ctx.getContextUsage() as ContextUsageLike | undefined;
    if (usage && safeBoundary(ctx)) evaluateAndAct(ctx, usage);
  });

  pi.on("session_compact", async (event: { reason: string; willRetry?: boolean }, ctx: ExtensionContext) => {
    if (!role) return;
    if (state) {
      const isAuto = pendingAuto;
      pendingAuto = false;
      state = onCompactComplete(state, config, Date.now(), { auto: isAuto });
      persist();
      audit("compact_complete", { reason: event.reason, willRetry: !!event.willRetry, auto: isAuto });
    }
    // 任何来源压缩完成 → 进程内主动触发一次契约重读回合（无上线确认要求）
    try {
      const isIdle = ctx ? ctx.isIdle() : true;
      const opts = reloadSendOptions(!!event.willRetry, isIdle);
      pi.sendUserMessage(RELOAD_TEXT, opts);
      audit("reload_triggered", { willRetry: !!event.willRetry, mode: opts.deliverAs ?? "immediate" });
    } catch (e) {
      audit("reload_failed", { error: (e as Error)?.message ?? String(e) });
    }
  });

  pi.on("session_compact_failed", async (event: { reason: string; errorMessage?: string; aborted?: boolean }, ctx: ExtensionContext) => {
    if (!role) return;
    pendingAuto = false;
    audit("compact_failed", {
      reason: event.reason,
      error: event.errorMessage ?? null,
      aborted: !!event.aborted,
    });
    if (!event.aborted) {
      notifyUser(
        ctx,
        `coherd 自治理：压缩失败（${event.errorMessage ?? "unknown"}）；${visibleChannel()}`,
        "error",
      );
    }
  });
}
