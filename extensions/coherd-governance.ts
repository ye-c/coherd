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
import * as crypto from "node:crypto";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";

export const CONTRACT_ROLES = [
  "coordinator",
  "executor",
  "reviewer",
  "libero",
  "orchestrator",
  "watcher",
  "led",
  "dev",
  "checker",
] as const;
export type ContractRole = (typeof CONTRACT_ROLES)[number];

export interface GovernanceConfig {
  enabled: boolean;
  dynamicFocus: boolean;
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
  dynamicFocus: false,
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

/** 激活判据：显式 env（COHERD_ROLE → HERDR_AGENT_NAME，非法则按序回落）优先；无任何显式源才按 pane 查 agent 名。
 *  显式源存在但均无法解析 → null，不回落 socket（避免每事件 socket 查询）；无法确定 → null（不激活）。 */
export function hasExplicitActivationSource(env: ActivationEnv): boolean {
  return Boolean(env.COHERD_ROLE || env.HERDR_AGENT_NAME);
}

export function resolveActivation(env: ActivationEnv, agents: AgentInfo[] | null): ContractRole | null {
  const ws = env.HERDR_WORKSPACE_ID ? env.HERDR_WORKSPACE_ID.toLowerCase() : undefined;
  const explicit = [env.COHERD_ROLE, env.HERDR_AGENT_NAME].filter(
    (v): v is string => typeof v === "string" && v.length > 0,
  );
  for (const raw of explicit) {
    const r = normalizeRole(raw, ws);
    if (r) return r; // 显式源合法 → 立即返回（尝试顺序：COHERD_ROLE → HERDR_AGENT_NAME）
  }
  if (explicit.length > 0) return null; // 显式源已设但无一可解析 → 不回落 socket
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

/** 配置验证范围（整数；与 docs/governance.md §3 一致） */
const CONFIG_RANGES: Record<Exclude<keyof GovernanceConfig, "enabled" | "dynamicFocus">, [number, number]> = {
  softPercent: [0, 100],
  autoPercent: [1, 100],
  autoPercentSmallWindow: [1, 100],
  smallWindowMaxTokens: [1, Number.MAX_SAFE_INTEGER],
  minTokens: [0, Number.MAX_SAFE_INTEGER],
  backstopPercent: [1, 100],
  hysteresisMargin: [0, 100],
  cooldownMinutes: [0, 10080],
  maxBackToBack: [1, 100],
  maxPerSession: [1, 1000],
  stuckTurns: [1, 999],
  compactCooldownMinutes: [0, 10080],
};

/** 解析 governance.json 文本；非法 / 非整数 / 越界 / 未知键 → 停用（enabled=false）+ error。 */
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
  // 自有属性检查（`in` 会放行 toString / constructor / __proto__ 等原型链键）
  const unknownKeys = Object.keys(obj).filter((k) => !Object.prototype.hasOwnProperty.call(DEFAULT_CONFIG, k));
  if (unknownKeys.length > 0) {
    const bad = configError();
    bad.error = `governance.json 含未知配置键: ${unknownKeys.join(", ")}`;
    return bad;
  }
  const out: GovernanceConfig = { ...DEFAULT_CONFIG };
  for (const key of Object.keys(DEFAULT_CONFIG) as (keyof GovernanceConfig)[]) {
    if (!(key in obj)) continue;
    const v = obj[key];
    if (key === "enabled" || key === "dynamicFocus") {
      if (typeof v !== "boolean") {
        const bad = configError();
        bad.error = `governance.json: ${key} 须为 boolean`;
        return bad;
      }
      out[key] = v;
      continue;
    }
    const range = CONFIG_RANGES[key as Exclude<keyof GovernanceConfig, "enabled" | "dynamicFocus">];
    if (typeof v !== "number" || !Number.isInteger(v) || v < range[0] || v > range[1]) {
      const bad = configError();
      bad.error = `governance.json: ${key} 须为 ${range[0]}–${range[1]} 的整数`;
      return bad;
    }
    (out as unknown as Record<string, number | boolean>)[key] = v;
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
    stateDir: path.join(root, "state"),
    audit: path.join(root, "audit.jsonl"),
    compactState: path.join(root, "compact-state.json"),
  };
}

/** 每会话状态文件：sessionKey 安全化（防路径分隔符）+ 短哈希后缀（防截断/替换碰撞）+ 独立文件。 */
export function stateFileFor(stateDir: string, sessionKey: string): string {
  const safe = sessionKey.replace(/[^a-zA-Z0-9._-]/g, "_").slice(0, 96) || "session";
  const hash = crypto.createHash("sha256").update(sessionKey).digest("hex").slice(0, 8);
  return path.join(stateDir, `${safe}-${hash}.json`);
}

/** 原子写文件（tmp + rename，不产生半写）；失败不抛（返回 false）。 */
export function atomicWriteFile(file: string, content: string): boolean {
  const tmp = `${file}.tmp-${process.pid}-${Math.random().toString(36).slice(2, 8)}`;
  try {
    fs.mkdirSync(path.dirname(file), { recursive: true });
    fs.writeFileSync(tmp, content, "utf8");
    fs.renameSync(tmp, file);
    return true;
  } catch {
    try {
      fs.rmSync(tmp, { force: true });
    } catch {
      // ignore
    }
    return false;
  }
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

/** orchestrator（含旧别名 watcher）自动档压缩阈值：角色固定，不随窗口分档。 */
export const ORCHESTRATOR_AUTO_PERCENT = 55;

export function autoThresholdPercent(
  config: GovernanceConfig,
  contextWindow: number,
  role?: ContractRole | null,
): number {
  if (role === "orchestrator" || role === "watcher") return ORCHESTRATOR_AUTO_PERCENT;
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

// ── 动态聚焦起草纯逻辑 ──

export type FocusSource = "static" | "dynamic" | "fallback";

export interface SessionSnapshot {
  entryCount: number;
  lastEntryId: string | null;
}

export interface SessionMessageContentPart {
  type?: string;
  text?: string;
  name?: string;
  arguments?: unknown;
  args?: unknown;
  content?: unknown;
  thinking?: string;
}

export interface SessionEntryLike {
  id?: string;
  type?: string;
  summary?: string;
  message?: {
    role?: string;
    content?: string | SessionMessageContentPart[];
  };
  text?: string;
}

export interface AssistantMessageLike {
  content?: string | SessionMessageContentPart[];
  stopReason?: string;
}

export interface StreamSimpleLike {
  result(): Promise<AssistantMessageLike>;
}

export interface ModelRegistryLike {
  streamSimple?: (
    model: unknown,
    context: unknown,
    options?: { maxTokens?: number; reasoning?: string; signal?: AbortSignal },
  ) => StreamSimpleLike;
  complete?: (
    model: unknown,
    context: unknown,
    options?: { maxTokens?: number; signal?: AbortSignal },
  ) => Promise<AssistantMessageLike>;
}

export interface DynamicFocusContext {
  model?: unknown;
  modelRegistry?: ModelRegistryLike;
  sessionManager?: { getEntries?: () => readonly SessionEntryLike[] };
}

export function getSessionSnapshot(ctx: {
  sessionManager?: { getEntries?: () => readonly SessionEntryLike[] };
}): SessionSnapshot {
  const entries = ctx?.sessionManager?.getEntries?.() ?? [];
  const entryCount = entries.length;
  const lastEntryId = entryCount > 0 ? (entries[entryCount - 1]?.id ?? null) : null;
  return { entryCount, lastEntryId };
}

export function isSameSnapshot(a: SessionSnapshot, b: SessionSnapshot): boolean {
  return a.entryCount === b.entryCount && a.lastEntryId === b.lastEntryId;
}

export function truncateHeadTail(
  text: string,
  headMax = 8000,
  tailMax = 32000,
  omissionMarker = "\n[...省略...]\n",
): string {
  if (text.length <= headMax + tailMax) {
    return text;
  }
  return text.slice(0, headMax) + omissionMarker + text.slice(-tailMax);
}

export function extractSessionText(entries: readonly SessionEntryLike[]): string {
  const parts: string[] = [];
  for (const entry of entries) {
    if (!entry) continue;
    if (typeof entry === "string") {
      parts.push(entry);
    } else if (entry.type === "compaction" && typeof entry.summary === "string") {
      parts.push(`[compaction_summary]\n${entry.summary}`);
    } else if (entry.message) {
      const role = entry.message.role ?? "message";
      const content = entry.message.content;
      let text = "";
      if (typeof content === "string") {
        text = content;
      } else if (Array.isArray(content)) {
        text = content
          .map((c) => {
            if (!c) return "";
            if (typeof c === "string") return c;
            if (typeof c.text === "string") return c.text;
            if (c.type === "tool_call" || c.type === "toolCall") {
              return `[tool_call: ${c.name ?? ""} ${JSON.stringify(c.arguments ?? c.args ?? "")}]`;
            }
            if (c.type === "tool_result" || c.type === "toolResult") {
              return typeof c.content === "string" ? c.content : JSON.stringify(c.content ?? "");
            }
            return "";
          })
          .filter(Boolean)
          .join("\n");
      }
      if (text) {
        parts.push(`[${role}]\n${text}`);
      }
    } else if (typeof entry.text === "string") {
      parts.push(entry.text);
    }
  }
  return parts.join("\n\n");
}

export function cleanAndTruncateDraft(text: string, maxChars = 1500): string {
  let cleaned = text.trim();
  const fenceMatch = cleaned.match(/^```(?:[a-zA-Z0-9_-]+)?\s*\n([\s\S]*?)\n```$/);
  if (fenceMatch) {
    cleaned = fenceMatch[1].trim();
  }
  if (cleaned.length > maxChars) {
    cleaned = cleaned.slice(0, maxChars).trim();
  }
  return cleaned;
}

export function extractAssistantText(msg: AssistantMessageLike | null | undefined): {
  text: string;
  stopReason?: string;
  hasThinking: boolean;
} {
  if (!msg) return { text: "", hasThinking: false };
  const stopReason = msg.stopReason;
  let text = "";
  let hasThinking = false;
  if (Array.isArray(msg.content)) {
    for (const part of msg.content) {
      if (!part) continue;
      if (part.type === "text" && typeof part.text === "string") {
        text += part.text;
      } else if (part.type === "thinking") {
        hasThinking = true;
      }
    }
  } else if (typeof msg.content === "string") {
    text = msg.content;
  }
  return { text: text.trim(), stopReason, hasThinking };
}

export const DRAFT_SYSTEM_PROMPT =
  "你是一个上下文治理聚焦助手。你的任务是从会话历史中提取关键的在途事实，帮助后续会话压缩摘要保留重要工作上下文。\n" +
  "提取重点：\n" +
  "1. 在途任务 ID、任务名称与当前状态；\n" +
  "2. 关键文件指针（规格、方案、任务单、结论文件、改动代码路径）；\n" +
  "3. 未闭环的 DoD 验收标准、当前阻碍/阻塞点与待裁决事项；\n" +
  "4. 已明确否决的方案及理由、踩过的硬教训；\n" +
  "5. 下一步具体动作。\n\n" +
  "硬性红线：\n" +
  "- 只提取事实指针，绝对不要输出任何行动指令、操作建议或命令；\n" +
  "- 保持纯文本概括，不要包含秘密或长篇日志；\n" +
  "- 简明紧凑，不要废话客套。";

export const DRAFT_USER_PROMPT_PREFIX =
  "请阅读以下会话历史，简要列出当前在途的关键事实指针（任务/文件/未闭环DoD/阻碍/教训/下一步）：\n\n";

export function renderFocusInstructions(staticSkeleton: string, dynamicDraft?: string | null): string {
  if (!dynamicDraft || !dynamicDraft.trim()) {
    return staticSkeleton;
  }
  return (
    staticSkeleton +
    "\n\n" +
    "【本会话在途具体事实（仅用于指导摘要保留，非后续行动指令）】：\n" +
    dynamicDraft.trim()
  );
}

export interface DraftResult {
  draft: string | null;
  source: FocusSource;
  draftMs: number;
  inputChars: number;
  truncated: boolean;
  attempts: number;
  failReason?: string;
}

export async function draftDynamicFocus(
  ctx: DynamicFocusContext,
  timeoutMs = 10000,
): Promise<DraftResult> {
  const startTime = Date.now();
  const hasMethod = Boolean(ctx?.modelRegistry?.streamSimple || ctx?.modelRegistry?.complete);
  if (!ctx?.model || !hasMethod) {
    return {
      draft: null,
      source: "fallback",
      draftMs: Date.now() - startTime,
      inputChars: 0,
      truncated: false,
      attempts: 0,
      failReason: "model_unavailable",
    };
  }

  let rawText = "";
  let isTruncated = false;
  let truncatedText = "";
  let inputChars = 0;
  let context: {
    systemPrompt: string;
    messages: [{ role: "user"; content: string; timestamp: number }];
  };

  try {
    const entries = ctx.sessionManager?.getEntries?.() ?? [];
    rawText = extractSessionText(entries);
    isTruncated = rawText.length > 8000 + 32000;
    truncatedText = truncateHeadTail(rawText, 8000, 32000, "\n[...省略...]\n");
    inputChars = truncatedText.length;
    context = {
      systemPrompt: DRAFT_SYSTEM_PROMPT,
      messages: [
        {
          role: "user" as const,
          content: DRAFT_USER_PROMPT_PREFIX + truncatedText,
          timestamp: Date.now(),
        },
      ],
    };
  } catch {
    return {
      draft: null,
      source: "fallback",
      draftMs: Date.now() - startTime,
      inputChars: 0,
      truncated: false,
      attempts: 0,
      failReason: "error",
    };
  }

  const abortController = new AbortController();
  let timer: ReturnType<typeof setTimeout> | null = null;
  let settled = false;

  const timeoutPromise = new Promise<DraftResult>((resolve) => {
    timer = setTimeout(() => {
      if (!settled) {
        settled = true;
        try {
          abortController.abort();
        } catch {
          // ignore
        }
        resolve({
          draft: null,
          source: "fallback",
          draftMs: Date.now() - startTime,
          inputChars,
          truncated: isTruncated,
          attempts: 1,
          failReason: "timeout",
        });
      }
    }, timeoutMs);
  });

  const completePromise = (async (): Promise<DraftResult> => {
    try {
      let resp: AssistantMessageLike;
      if (ctx.modelRegistry!.streamSimple) {
        const stream = ctx.modelRegistry!.streamSimple(ctx.model, context, {
          maxTokens: 2048,
          reasoning: "off",
          signal: abortController.signal,
        });
        resp = await stream.result();
      } else {
        resp = await ctx.modelRegistry!.complete!(ctx.model, context, {
          maxTokens: 2048,
          signal: abortController.signal,
        });
      }

      if (settled) {
        return {
          draft: null,
          source: "fallback",
          draftMs: Date.now() - startTime,
          inputChars,
          truncated: isTruncated,
          attempts: 1,
          failReason: "timeout",
        };
      }

      const { text, stopReason, hasThinking } = extractAssistantText(resp);

      if (stopReason === "length") {
        return {
          draft: null,
          source: "fallback",
          draftMs: Date.now() - startTime,
          inputChars,
          truncated: isTruncated,
          attempts: 1,
          failReason: "length_truncated",
        };
      }

      if (!text) {
        return {
          draft: null,
          source: "fallback",
          draftMs: Date.now() - startTime,
          inputChars,
          truncated: isTruncated,
          attempts: 1,
          failReason: hasThinking ? "thinking_only" : "empty_output",
        };
      }

      const cleaned = cleanAndTruncateDraft(text, 1500);
      if (!cleaned) {
        return {
          draft: null,
          source: "fallback",
          draftMs: Date.now() - startTime,
          inputChars,
          truncated: isTruncated,
          attempts: 1,
          failReason: "empty_output",
        };
      }

      return {
        draft: cleaned,
        source: "dynamic",
        draftMs: Date.now() - startTime,
        inputChars,
        truncated: isTruncated,
        attempts: 1,
      };
    } catch {
      if (settled) {
        return {
          draft: null,
          source: "fallback",
          draftMs: Date.now() - startTime,
          inputChars,
          truncated: isTruncated,
          attempts: 1,
          failReason: "timeout",
        };
      }
      return {
        draft: null,
        source: "fallback",
        draftMs: Date.now() - startTime,
        inputChars,
        truncated: isTruncated,
        attempts: 1,
        failReason: "error",
      };
    }
  })();

  completePromise.catch(() => {});

  const res = await Promise.race([completePromise, timeoutPromise]);
  settled = true;
  if (timer) clearTimeout(timer);
  return res;
}

/** 契约重读文本：会话治理重载，不是任务分派；无上线确认/回执要求。
 * `<role>` 为占位符，发送前由 renderReloadText(role) 替换为实际角色名。 */
export const RELOAD_TEXT =
  "会话治理重载（不是任务分派）：请重读 ~/.config/coherd/CONTRACT.md 与你自己角色的 " +
  "~/.config/coherd/<role>.md 正文，恢复角色身份与条款记忆；" +
  "重读完成后继续压缩前的在途动作（沿用未闭环 DoD、阻塞与下一步动作），" +
  "确无在途动作时才结束本回合待机。本消息不要求上线确认或回执。";

/** 渲染重读文本：把 `<role>` 占位符替换为已解析的实际角色名（不残留字面占位符）。 */
export function renderReloadText(role: string): string {
  return RELOAD_TEXT.replace(/<role>/g, role);
}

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
  role?: ContractRole | null,
): { state: GovState; backToBack: boolean; breakerOpened: boolean } {
  if (!state.awaitingNewReading) {
    return { state, backToBack: false, breakerOpened: false };
  }
  const s: GovState = { ...state, awaitingNewReading: false };
  if (usage.percent == null || usage.tokens == null) {
    return { state: s, backToBack: false, breakerOpened: false };
  }
  const autoPct = autoThresholdPercent(config, usage.contextWindow, role);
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
  role?: ContractRole | null,
): { state: GovState; action: GovAction } {
  if (!config.enabled) return { state, action: { kind: "none" } };
  const s: GovState = { ...state };
  if (s.breakerOpen) return { state: s, action: { kind: "none" } };
  // 卡住不压：连续无进展（stuck）时不压缩（含硬底档与软档）；新进展后计数清零才恢复
  if (s.stuckCount >= config.stuckTurns) return { state: s, action: { kind: "none" } };
  // 等待新读数期间（压缩刚完成、新请求读数未产生）不用旧读数再触发（含硬底档）
  if (s.awaitingNewReading) return { state: s, action: { kind: "none" } };
  const pct = usage.percent;
  if (pct == null || usage.tokens == null) return { state: s, action: { kind: "none" } };

  const autoPct = autoThresholdPercent(config, usage.contextWindow, role);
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
  // 本次扩展发起压缩的动作原因（auto/backstop）；用于记账（硬底档与自动档同等计入）与审计 actionReason
  let pendingAction: "auto" | "backstop" | null = null;
  // 待投递的契约重读令牌（每压缩一次一个）；只在宿主确认空闲的安全点投递，不在压缩中窗口发送
  let pendingReload: { willRetry: boolean } | null = null;
  // in-flight 起草守卫：防止起草期间重入评估与并发压缩
  let inFlightDraft = false;
  // 起草期间是否发生任何来源的压缩（若发生则弃草案）
  let inFlightCompactDuringDraft = false;
  // 一次性静态降级标志（进程内内存变量，不持久化，重载即恢复）
  let oneShotStaticDegraded = false;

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
    // 每会话独立状态文件 + 原子替换（tmp + rename，不产生半写）；写失败不阻塞主流程
    atomicWriteFile(stateFileFor(paths.stateDir, state.sessionKey), JSON.stringify(state, null, 2));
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

  // 安全点投递契约重读：仅在宿主空闲且无排队消息时提交（不在压缩进行中窗口内发送）；
  // 成功/失败如实审计（同步招错或返回 promise reject 都记 reload_failed，不写成功审计）。
  const flushPendingReload = (ctx: ExtensionContext): boolean => {
    if (!pendingReload || !role) return false;
    if (!safeBoundary(ctx)) return false; // 仍在压缩中/有排队续跑 → 保留 pending，等下一个安全点
    const token = pendingReload;
    pendingReload = null;
    try {
      const opts = reloadSendOptions(token.willRetry, ctx.isIdle());
      // 统一走 renderReloadText：`<role>` 占位符替换为实际角色名（不残留字面占位符）
      const ret = pi.sendUserMessage(renderReloadText(role), opts) as unknown;
      const info = { willRetry: token.willRetry, mode: opts.deliverAs ?? "immediate" };
      if (ret && typeof (ret as Promise<void>).then === "function") {
        (ret as Promise<void>).then(
          () => audit("reload_triggered", info),
          (e: unknown) => audit("reload_failed", { error: (e as Error)?.message ?? String(e) }),
        );
      } else {
        audit("reload_triggered", info);
      }
      return true;
    } catch (e) {
      audit("reload_failed", { error: (e as Error)?.message ?? String(e) });
      return false;
    }
  };

  const evaluateAndAct = async (ctx: ExtensionContext, usage: ContextUsageLike) => {
    if (!state) return;
    if (inFlightDraft) return;

    // 1. 只读预判（克隆状态，零副作用）
    const pre = evaluate({ ...state }, config, usage, Date.now(), role);
    if (pre.action.kind !== "compact") {
      state = pre.state;
      persist();
      switch (pre.action.kind) {
        case "soft":
          audit("soft", { percent: usage.percent, tokens: usage.tokens });
          break;
        case "cooldown_skip":
          audit("cooldown_skip");
          break;
        case "cap_skip":
          audit("cap_skip");
          break;
        default:
          break;
      }
      return;
    }

    let draftResult: DraftResult = {
      draft: null,
      source: "static",
      draftMs: 0,
      inputChars: 0,
      truncated: false,
      attempts: 0,
    };

    if (config.dynamicFocus && !oneShotStaticDegraded) {
      inFlightDraft = true;
      inFlightCompactDuringDraft = false;
      const snapshotBefore = getSessionSnapshot(ctx);

      try {
        draftResult = await draftDynamicFocus(ctx, 10000);
      } finally {
        inFlightDraft = false;
      }

      // 二次安全校验：复查安全边界、快照指纹与 await 期间是否有压缩
      const snapshotAfter = getSessionSnapshot(ctx);
      const safe = safeBoundary(ctx);
      const sameSnapshot = isSameSnapshot(snapshotBefore, snapshotAfter);

      if (inFlightCompactDuringDraft) {
        audit("draft_discarded", { reason: "compacted" });
        if (config.dynamicFocus) oneShotStaticDegraded = true;
        return;
      }
      if (!safe) {
        audit("draft_discarded", { reason: "boundary" });
        if (config.dynamicFocus) oneShotStaticDegraded = true;
        return;
      }
      if (!sameSnapshot) {
        audit("draft_discarded", { reason: "snapshot" });
        if (config.dynamicFocus) oneShotStaticDegraded = true;
        return;
      }
    } else if (oneShotStaticDegraded) {
      oneShotStaticDegraded = false;
      draftResult = {
        draft: null,
        source: "static",
        draftMs: 0,
        inputChars: 0,
        truncated: false,
        attempts: 0,
      };
    }

    // 对真 state 重跑 evaluate（最新 usage）
    const latestUsage = (ctx.getContextUsage() as ContextUsageLike | undefined) ?? usage;
    const ev = evaluate(state, config, latestUsage, Date.now(), role);
    if (ev.action.kind !== "compact") {
      audit("draft_discarded", { reason: "reeval" });
      if (config.dynamicFocus) oneShotStaticDegraded = true;
      return;
    }

    // 仍需 compact：在同一同步 tick 内提交 pendingAction、状态持久化、审计与 ctx.compact
    state = ev.state;
    persist();
    pendingAction = ev.action.reason;

    const customInstructions = renderFocusInstructions(FOCUS_TEMPLATE, draftResult.draft);
    const auditDetail: Record<string, unknown> = {
      reason: ev.action.reason,
      percent: latestUsage.percent,
      tokens: latestUsage.tokens,
      focus_source: draftResult.source,
      draft_ms: draftResult.draftMs,
      input_chars: draftResult.inputChars,
      truncated: draftResult.truncated,
      attempts: draftResult.attempts,
    };
    if (draftResult.failReason) {
      auditDetail.fail_reason = draftResult.failReason;
    }
    audit("compact_request", auditDetail);

    try {
      ctx.compact({
        customInstructions,
        onComplete: () => {
          // 宿主清压缩态后才回调 onComplete → 安全点投递待重读（恰一次）
          flushPendingReload(ctx);
        },
        onError: () => {
          // 失败单通道：上报由 session_compact_failed 事件统一处理，回调只清理待定状态
          pendingAction = null;
        },
      });
    } catch (e) {
      // 同步招错（宿主不会发失败事件）→ 此处单点上报
      pendingAction = null;
      pendingReload = null;
      audit("compact_failed", { error: (e as Error)?.message ?? String(e) });
      notifyUser(ctx, `coherd 自治理：自动压缩调用异常；${visibleChannel()}`, "error");
    }
  };

  // 激活解析（可重复调用，事件驱动）；成功 → 一次性初始化（state + `activated` 审计一次）后锁定，不再重查。
  // 失败 → 无任何副作用（不建 state、不写审计、不压缩）。
  const tryActivate = async (ctx: ExtensionContext): Promise<boolean> => {
    if (role) return true; // 已激活即锁定，不重复初始化
    if (!paths) return false;
    const env = process.env as ActivationEnv;
    // 显式角色源优先：有显式 env 时不查宿主 socket（零 socket 调用）；
    // 显式源已设但均无法解析 → resolveActivation 返回 null，不回落每事件 socket 查询
    const explicit = hasExplicitActivationSource(env);
    const agents = explicit ? null : await lookupAgents(env.HERDR_SOCKET_PATH);
    const resolved = resolveActivation(env, agents);
    if (!resolved) return false;
    role = resolved;
    const sessionKey = String(ctx.sessionManager.getSessionId?.() ?? "session");
    let loaded: GovState | null = null;
    try {
      const raw = JSON.parse(fs.readFileSync(stateFileFor(paths.stateDir, sessionKey), "utf8"));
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
    flushPendingReload(ctx); // 上一个压缩的待重读：安全点投递（恰一次）
    const usage = ctx.getContextUsage() as ContextUsageLike | undefined;
    if (usage && state.awaitingNewReading) {
      const r = onNewReading(state, config, usage, role);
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
    // 卡住判据只服务于「压缩要不要跳过」：占用未达压缩触发线（自动档或硬底档，取更低者）
    // 时本就不会压缩，无进展回合（典型是启动握手纯文本/待机回合）不记账，避免误报阻塞。
    // 成功工具调用始终记账，以便随时清零此前积压的 stuck 计数。
    const compressInPlay =
      !!usage &&
      usage.percent != null &&
      usage.tokens != null &&
      usage.percent >= Math.min(config.backstopPercent, autoThresholdPercent(config, usage.contextWindow, role));
    if (hadSuccess || compressInPlay) {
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
    }
    if (usage && safeBoundary(ctx)) await evaluateAndAct(ctx, usage);
  });

  pi.on("agent_settled", async (_event, ctx: ExtensionContext) => {
    if (!role) {
      if (!(await tryActivate(ctx))) return; // 未激活：零副作用
    }
    if (!state) return;
    flushPendingReload(ctx); // 上一个压缩的待重读：安全点投递（含溢出重试结束后的首个 settled）
    // 卡住不压
    if (state.stuckCount >= config.stuckTurns) return;
    const usage = ctx.getContextUsage() as ContextUsageLike | undefined;
    if (usage && safeBoundary(ctx)) await evaluateAndAct(ctx, usage);
  });

  pi.on("session_compact", async (event: { reason: string; willRetry?: boolean }, ctx: ExtensionContext) => {
    if (inFlightDraft) {
      inFlightCompactDuringDraft = true;
    }
    // 兜底激活：/reload、/resume 等换新扩展实例后可能未及激活就压缩（如 /reload 后立即 /compact-focus），
    // 此处按同一判据重试解析；失败保持未激活零副作用（不置 pending、不投递）
    if (!role && !(await tryActivate(ctx))) return;
    // 审计记自家动作原因（auto/backstop）优先于宿主事件通用 reason（manual/overflow/threshold）
    const actionReason = pendingAction ?? event.reason;
    if (state) {
      // 硬底档与自动档同等记账（autoCount/冷却起点/回顶等待）
      const isAuto = pendingAction === "auto" || pendingAction === "backstop";
      pendingAction = null;
      state = onCompactComplete(state, config, Date.now(), { auto: isAuto });
      persist();
      audit("compact_complete", {
        reason: event.reason,
        actionReason,
        willRetry: !!event.willRetry,
        auto: isAuto,
      });
    } else {
      pendingAction = null;
    }
    // 任何来源压缩完成 → 记待重读；绝不在本事件（压缩进行中窗口）内同步发送：
    //   · 扩展自身发起：由 ctx.compact 的 onComplete（宿主已清压缩态）投递；
    //   · 外部/手动/非重试：本事件返回后一拍（一次性宏任务）尝试安全点；
    //   · 溢出重试（willRetry）：等重试结束后的 agent_settled / turn_end 安全点。
    // 若届时仍非空闲，pending 保留到下一个安全事件；每压缩恰投递一次。
    pendingReload = { willRetry: !!event.willRetry };
    if (event.willRetry) return;
    setTimeout(() => {
      flushPendingReload(ctx);
    }, 0);
  });

  pi.on("session_compact_failed", async (event: { reason: string; errorMessage?: string; aborted?: boolean }, ctx: ExtensionContext) => {
    // 兜底激活同 session_compact：未激活且解析失败 → 零副作用（不通知、不写审计）
    if (!role && !(await tryActivate(ctx))) return;
    // 失败单通道：清理待定状态（失败不重读），审计与通知只在此事件上报一次（onError 回调不重复上报）
    pendingAction = null;
    pendingReload = null;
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
