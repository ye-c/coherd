/**
 * coherd-governance 纯逻辑单测（bun test）。
 * 一条约束一个用例：默认参数/覆盖、分档、下限、滞回、软档不压、硬底、停用、边界门、
 * 冷却、回顶只用新读数、熔断、每会话上限、激活判据、卡住判据、焦点模板、重载文本、审计路径。
 */

import { describe, expect, test } from "bun:test";
import {
  DEFAULT_CONFIG,
  FOCUS_TEMPLATE,
  ORCHESTRATOR_AUTO_PERCENT,
  RELOAD_TEXT,
  appendAudit,
  atomicWriteFile,
  renderReloadText,
  stateFileFor,
  autoThresholdPercent,
  cleanAndTruncateDraft,
  configHome,
  draftDynamicFocus,
  evaluate,
  extractAssistantText,
  extractSessionText,
  getSessionSnapshot,
  governancePaths,
  isSafeBoundary,
  isSameSnapshot,
  newGovState,
  onCompactComplete,
  onNewReading,
  parseConfig,
  recordTurnProgress,
  reloadSendOptions,
  renderFocusInstructions,
  resolveActivation,
  truncateHeadTail,
  type GovState,
} from "./coherd-governance.ts";

const CFG = { ...DEFAULT_CONFIG };

function statePath(dir: string, sessionId = "sess-1"): string {
  return stateFileFor(path.join(dir, "governance", "state"), sessionId);
}
const NOW = 1_700_000_000_000;

function usage(percent: number, tokens: number, contextWindow = 200_000) {
  return { percent, tokens, contextWindow };
}

describe("配置", () => {
  test("空配置用默认值", () => {
    const r = parseConfig("");
    expect(r.error).toBeNull();
    expect(r.config).toEqual(DEFAULT_CONFIG);
  });

  test("用户覆盖生效", () => {
    const r = parseConfig(JSON.stringify({ enabled: false, autoPercent: 50, stuckTurns: 5 }));
    expect(r.error).toBeNull();
    expect(r.config.enabled).toBe(false);
    expect(r.config.autoPercent).toBe(50);
    expect(r.config.stuckTurns).toBe(5);
  });

  test("非法 JSON → 停用 + error", () => {
    const r = parseConfig("{not json");
    expect(r.error).not.toBeNull();
    expect(r.config.enabled).toBe(false);
  });

  test("类型错误 → 停用 + error", () => {
    const r = parseConfig(JSON.stringify({ autoPercent: "60" }));
    expect(r.error).not.toBeNull();
    expect(r.config.enabled).toBe(false);
  });
});

describe("阈值分档与下限", () => {
  test("小窗口更早（≤128k 用 55%）", () => {
    expect(autoThresholdPercent(CFG, 128_000)).toBe(55);
    expect(autoThresholdPercent(CFG, 200_000)).toBe(60);
  });

  test("orchestrator 角色阈值固定 55（含 watcher 别名，不随窗口分档）", () => {
    expect(autoThresholdPercent(CFG, 200_000, "orchestrator")).toBe(55);
    expect(autoThresholdPercent(CFG, 128_000, "orchestrator")).toBe(55);
    expect(autoThresholdPercent(CFG, 200_000, "watcher")).toBe(55);
    expect(ORCHESTRATOR_AUTO_PERCENT).toBe(55);
  });

  test("其他角色阈值不变（大窗口仍 60）", () => {
    expect(autoThresholdPercent(CFG, 200_000, "coordinator")).toBe(60);
    expect(autoThresholdPercent(CFG, 200_000, "executor")).toBe(60);
    expect(autoThresholdPercent(CFG, 200_000, null)).toBe(60);
  });

  test("orchestrator 55% 触发自动档、54% 不触发", () => {
    const at55 = evaluate(newGovState("s"), CFG, usage(55, 110_000), NOW, "orchestrator");
    expect(at55.action).toEqual({ kind: "compact", reason: "auto" });
    const at54 = evaluate(newGovState("s"), CFG, usage(54, 108_000), NOW, "orchestrator");
    expect(at54.action.kind).not.toBe("compact");
  });

  test("同读数其他角色 55% 不触发自动档", () => {
    const c = evaluate(newGovState("s"), CFG, usage(55, 110_000), NOW, "coordinator");
    expect(c.action.kind).not.toBe("compact");
  });

  test("绝对下限不满足不压（自动档）", () => {
    const r = evaluate(newGovState("s"), CFG, usage(60, 34_999), NOW);
    expect(r.action.kind).not.toBe("compact");
  });

  test("占比与绝对下限都满足 → 自动压缩", () => {
    const r = evaluate(newGovState("s"), CFG, usage(60, 35_000), NOW);
    expect(r.action).toEqual({ kind: "compact", reason: "auto" });
  });

  test("软提示档只记录不压", () => {
    const r = evaluate(newGovState("s"), CFG, usage(45, 90_000), NOW);
    expect(r.action).toEqual({ kind: "soft" });
  });

  test("硬底档越过绝对下限与冷却", () => {
    const s: GovState = { ...newGovState("s"), lastAutoCompactAt: NOW };
    const r = evaluate(s, CFG, usage(75, 100), NOW + 1000);
    expect(r.action).toEqual({ kind: "compact", reason: "backstop" });
  });

  test("用户停用 → 一律不压", () => {
    const r = evaluate(newGovState("s"), { ...CFG, enabled: false }, usage(95, 190_000), NOW);
    expect(r.action).toEqual({ kind: "none" });
  });

  test("读数缺失不判", () => {
    const r = evaluate(newGovState("s"), CFG, { percent: null, tokens: null, contextWindow: 200_000 }, NOW);
    expect(r.action).toEqual({ kind: "none" });
  });
});

describe("滞回", () => {
  test("触发后解除武装，同读数不再触发", () => {
    const first = evaluate(newGovState("s"), CFG, usage(62, 120_000), NOW);
    expect(first.action.kind).toBe("compact");
    const second = evaluate({ ...first.state, lastAutoCompactAt: null }, CFG, usage(62, 120_000), NOW);
    expect(second.action).toEqual({ kind: "none" });
  });

  test("回落到阈值−滞回带以下才重新武装", () => {
    const afterTrigger = { ...evaluate(newGovState("s"), CFG, usage(62, 120_000), NOW).state, lastAutoCompactAt: null };
    const stillHigh = evaluate(afterTrigger, CFG, usage(56, 120_000), NOW);
    expect(stillHigh.state.autoArmed).toBe(false);
    const rearm = evaluate(stillHigh.state, CFG, usage(55, 120_000), NOW);
    expect(rearm.state.autoArmed).toBe(true);
    const again = evaluate(rearm.state, CFG, usage(61, 120_000), NOW);
    expect(again.action).toEqual({ kind: "compact", reason: "auto" });
  });
});

describe("边界门", () => {
  test("空闲且无排队消息 → 安全边界", () => {
    expect(isSafeBoundary(true, false)).toBe(true);
  });

  test("进行中回合 → 不安全", () => {
    expect(isSafeBoundary(false, false)).toBe(false);
  });

  test("有排队续跑 → 不安全", () => {
    expect(isSafeBoundary(true, true)).toBe(false);
  });
});

describe("冷却与上限", () => {
  test("冷却期内不自动压", () => {
    const base = newGovState("s");
    const s = {
      ...onCompactComplete({ ...base, autoArmed: true, softArmed: true }, CFG, NOW, { auto: true }),
      awaitingNewReading: false, // 新读数已到达（冷却仍生效）
    };
    const r = evaluate(s, CFG, usage(65, 130_000), NOW + 60_000);
    expect(r.action).toEqual({ kind: "cooldown_skip" });
  });

  test("冷却过后可再压", () => {
    const s = {
      ...onCompactComplete(newGovState("s"), CFG, NOW, { auto: true }),
      awaitingNewReading: false, // 新读数已到达
    };
    const r = evaluate(s, CFG, usage(65, 130_000), NOW + CFG.cooldownMinutes * 60_000 + 1);
    expect(r.action).toEqual({ kind: "compact", reason: "auto" });
  });

  test("达每会话上限 → cap_skip", () => {
    const s: GovState = { ...newGovState("s"), autoCount: CFG.maxPerSession, lastAutoCompactAt: NOW - CFG.cooldownMinutes * 60_000 - 1 };
    const r = evaluate(s, CFG, usage(65, 130_000), NOW);
    expect(r.action).toEqual({ kind: "cap_skip" });
  });

  test("自动压缩完成计次并等新读数", () => {
    const s = onCompactComplete(newGovState("s"), CFG, NOW, { auto: true });
    expect(s.autoCount).toBe(1);
    expect(s.lastAutoCompactAt).toBe(NOW);
    expect(s.awaitingNewReading).toBe(true);
  });

  test("手动压缩完成不计自动次数/不进回顶等待", () => {
    const s = onCompactComplete(newGovState("s"), CFG, NOW, { auto: false });
    expect(s.autoCount).toBe(0);
    expect(s.awaitingNewReading).toBe(false);
  });
});

describe("回顶判据只用新读数与熔断", () => {
  test("压缩完成当时的旧读数不算回顶", () => {
    const s = onCompactComplete(newGovState("s"), CFG, NOW, { auto: true });
    // 只调 completion 不减/不增回顶；旧读数未被喂给 onNewReading
    expect(s.backToBack).toBe(0);
  });

  test("orchestrator 的 55% 新读数计回顶、同读数 coordinator 不计", () => {
    const s = onCompactComplete(newGovState("s"), CFG, NOW, { auto: true });
    const o = onNewReading(s, CFG, usage(55, 110_000), "orchestrator");
    expect(o.backToBack).toBe(true);
    const c = onNewReading(s, CFG, usage(55, 110_000), "coordinator");
    expect(c.backToBack).toBe(false);
  });

  test("压缩后新读数仍 ≥ 自动阈值 → 记一次回顶", () => {
    const s = onCompactComplete(newGovState("s"), CFG, NOW, { auto: true });
    const r = onNewReading(s, CFG, usage(62, 120_000));
    expect(r.backToBack).toBe(true);
    expect(r.state.backToBack).toBe(1);
    expect(r.breakerOpened).toBe(false);
  });

  test("新读数低于自动阈值 → 回顶计数清零", () => {
    const s: GovState = { ...onCompactComplete(newGovState("s"), CFG, NOW, { auto: true }), backToBack: 2 };
    const r = onNewReading(s, CFG, usage(30, 60_000));
    expect(r.backToBack).toBe(false);
    expect(r.state.backToBack).toBe(0);
  });

  test("未处于等待新读数 → 不计回顶", () => {
    const r = onNewReading({ ...newGovState("s"), backToBack: 1 }, CFG, usage(70, 140_000));
    expect(r.backToBack).toBe(false);
    expect(r.state.backToBack).toBe(1);
  });

  test("连续 3 次回顶 → 熔断停机", () => {
    let s = newGovState("s");
    let opened = false;
    for (let i = 0; i < CFG.maxBackToBack; i++) {
      s = onCompactComplete(s, CFG, NOW + i, { auto: true });
      const r = onNewReading(s, CFG, usage(62, 120_000));
      s = r.state;
      opened = r.breakerOpened;
    }
    expect(opened).toBe(true);
    expect(s.breakerOpen).toBe(true);
    const after = evaluate({ ...s, lastAutoCompactAt: null }, CFG, usage(99, 190_000), NOW);
    expect(after.action).toEqual({ kind: "none" });
  });
});

describe("卡住判据", () => {
  test("N-1 次无进展不判卡住", () => {
    let s = newGovState("s");
    let newly = false;
    for (let i = 0; i < CFG.stuckTurns - 1; i++) {
      const r = recordTurnProgress(s, CFG, false);
      s = r.state;
      newly = r.newlyStuck;
    }
    expect(s.stuckCount).toBe(CFG.stuckTurns - 1);
    expect(newly).toBe(false);
  });

  test("N 次无进展 → 判卡住且只上报一次", () => {
    let s = newGovState("s");
    for (let i = 0; i < CFG.stuckTurns - 1; i++) s = recordTurnProgress(s, CFG, false).state;
    const hit = recordTurnProgress(s, CFG, false);
    expect(hit.stuck).toBe(true);
    expect(hit.newlyStuck).toBe(true);
    const again = recordTurnProgress(hit.state, CFG, false);
    expect(again.newlyStuck).toBe(false);
  });

  test("新进展重置卡住计数", () => {
    let s = newGovState("s");
    for (let i = 0; i < CFG.stuckTurns - 1; i++) s = recordTurnProgress(s, CFG, false).state;
    const r = recordTurnProgress(s, CFG, true);
    expect(r.state.stuckCount).toBe(0);
    expect(r.stuck).toBe(false);
  });
});

describe("激活判据", () => {
  const agents = [{ pane_id: "p1", name: "w9-executor" }];

  test("显式 COHERD_ROLE=watcher 激活为 watcher（兼容别名）", () => {
    expect(resolveActivation({ COHERD_ROLE: "watcher" }, null)).toBe("watcher");
  });

  test("显式 COHERD_ROLE=orchestrator 激活为 orchestrator", () => {
    expect(resolveActivation({ COHERD_ROLE: "orchestrator" }, null)).toBe("orchestrator");
  });

  test("HERDR_AGENT_NAME=w9-orchestrator-2 解析出角色 orchestrator", () => {
    expect(resolveActivation({ HERDR_AGENT_NAME: "w9-orchestrator-2", HERDR_WORKSPACE_ID: "w9" }, null)).toBe("orchestrator");
  });

  test("HERDR_AGENT_NAME 带 ws 前缀可解析", () => {
    expect(resolveActivation({ HERDR_AGENT_NAME: "w9-executor", HERDR_WORKSPACE_ID: "w9" }, null)).toBe("executor");
  });

  test("按 pane 查 agent 名（主路径）", () => {
    expect(resolveActivation({ HERDR_PANE_ID: "p1", HERDR_SOCKET_PATH: "/s", HERDR_WORKSPACE_ID: "w9" }, agents)).toBe("executor");
  });

  test("非 coherd 会话不激活", () => {
    expect(resolveActivation({ HERDR_AGENT_NAME: "my-tool", HERDR_WORKSPACE_ID: "w9" }, null)).toBeNull();
  });

  test("无法确定角色（无 env / 无 socket / 查不到）不激活", () => {
    expect(resolveActivation({}, null)).toBeNull();
    expect(resolveActivation({ HERDR_PANE_ID: "p1", HERDR_SOCKET_PATH: "/s", HERDR_WORKSPACE_ID: "w9" }, null)).toBeNull();
    expect(resolveActivation({ HERDR_PANE_ID: "pX", HERDR_SOCKET_PATH: "/s", HERDR_WORKSPACE_ID: "w9" }, agents)).toBeNull();
  });
});

describe("焦点模板与重载文本", () => {
  test("焦点模板含保留项与丢弃项", () => {
    for (const word of ["角色身份", "契约指针", "在途任务", "未闭环", "下一步动作", "丢弃", "大工具输出"]) {
      expect(FOCUS_TEMPLATE).toContain(word);
    }
  });

  test("重载文本明确会话治理且不是任务分派", () => {
    expect(RELOAD_TEXT).toContain("会话治理重载");
    expect(RELOAD_TEXT).toContain("不是任务分派");
    expect(RELOAD_TEXT).toContain("重读");
  });

  test("重载文本无上线确认/回执要求", () => {
    expect(RELOAD_TEXT).not.toContain("standby");
    expect(RELOAD_TEXT).not.toContain("上线确认：");
  });

  test("重载文本不作无条件待机（压缩可能在在途任务中）", () => {
    expect(RELOAD_TEXT).toContain("继续压缩前的在途动作");
    expect(RELOAD_TEXT).not.toContain("重读完成后即结束本回合待机");
  });

  test("溢出重试 willRetry → followUp 排在其后", () => {
    expect(reloadSendOptions(true, true)).toEqual({ deliverAs: "followUp" });
  });

  test("空闲且非重试 → 立即触发", () => {
    expect(reloadSendOptions(false, true)).toEqual({});
  });

  test("流式且非重试 → followUp", () => {
    expect(reloadSendOptions(false, false)).toEqual({ deliverAs: "followUp" });
  });
});

describe("审计与路径", () => {
  test("路径均落配置目录（不落业务仓库）", () => {
    const p = governancePaths("/home/u/.config/coherd");
    expect(p.config).toBe("/home/u/.config/coherd/governance.json");
    expect(p.audit).toBe("/home/u/.config/coherd/governance/audit.jsonl");
    expect(p.stateDir).toBe("/home/u/.config/coherd/governance/state");
    expect(p.compactState).toBe("/home/u/.config/coherd/governance/compact-state.json");
  });

  test("COHERD_CONFIG_HOME 优先", () => {
    expect(configHome({ COHERD_CONFIG_HOME: "/tmp/cfg", HOME: "/home/u" })).toBe("/tmp/cfg");
    expect(configHome({ HOME: "/home/u" })).toBe("/home/u/.config/coherd");
  });

  test("appendAudit 写失败不抛（不阻塞主流程）", () => {
    // 指向不可写路径（父路径是文件）→ 不抛
    const p = governancePaths("/dev/null/not-a-dir");
    expect(() => appendAudit(p.audit, { event: "x" })).not.toThrow();
  });
});

// ── 接线测试（伪 pi/ctx，验证 session_compact → 主动重读、非激活不注入、失败记录） ──
import coherdGovernance from "./coherd-governance.ts";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";

type Handler = (event: any, ctx: any) => Promise<void> | void;

interface FakeCompactOptions {
  customInstructions?: string;
  onComplete?: (result: unknown) => void;
  onError?: (err: Error) => void;
}

function makeHarness(sessionId = "sess-1") {
  const handlers: Record<string, Handler> = {};
  const sent: Array<{ text: string; opts: unknown }> = [];
  const notifies: Array<{ msg: string; level: string }> = [];
  let compactCalls = 0;
  let idle = true;
  let compacting = false;
  let rejectPrompt = false;
  let lastCompactOptions: FakeCompactOptions | null = null;
  const pi = {
    on: (name: string, fn: Handler) => {
      handlers[name] = fn;
    },
    sendUserMessage: (text: string, opts?: unknown) => {
      // 模拟真实宿主：压缩进行中窗口提交 prompt 被拒（rejectPrompt 用于模拟其他提交被拒场景）
      if (compacting || rejectPrompt) {
        throw new Error("Cannot submit a prompt while compaction is in progress. Wait for compaction to finish and retry.");
      }
      sent.push({ text, opts: opts ?? {} });
    },
  };
  const ctx = {
    hasUI: true,
    isIdle: () => idle && !compacting,
    hasPendingMessages: () => false,
    getContextUsage: () => ({ tokens: 40_000, contextWindow: 200_000, percent: 20 }) as {
      tokens: number | null;
      contextWindow: number;
      percent: number | null;
    },
    compact: (options?: FakeCompactOptions) => {
      compactCalls += 1;
      lastCompactOptions = options ?? null;
    },
    ui: { notify: (msg: string, level: string) => notifies.push({ msg, level }) },
    sessionManager: { getSessionId: () => sessionId },
  };
  return {
    pi,
    ctx,
    handlers,
    sent,
    notifies,
    compactCallsRef: () => compactCalls,
    compactOptions: () => lastCompactOptions,
    setCompacting: (v: boolean) => {
      compacting = v;
    },
    setRejectPrompt: (v: boolean) => {
      rejectPrompt = v;
    },
    setIdle: (v: boolean) => {
      idle = v;
    },
    setUsage: (u: { tokens: number | null; contextWindow: number; percent: number | null }) => {
      ctx.getContextUsage = () => u;
    },
  };
}

function withEnv(env: Record<string, string | undefined>, fn: () => Promise<void> | void) {
  const saved: Record<string, string | undefined> = {};
  for (const k of Object.keys(env)) {
    saved[k] = process.env[k];
    if (env[k] === undefined) delete process.env[k];
    else process.env[k] = env[k];
  }
  const restore = () => {
    for (const k of Object.keys(saved)) {
      if (saved[k] === undefined) delete process.env[k];
      else process.env[k] = saved[k];
    }
  };
  try {
    const r = fn();
    if (r instanceof Promise) return r.finally(restore);
    restore();
    return r;
  } catch (e) {
    restore();
    throw e;
  }
}

describe("接线：orchestrator 角色阈值 55（autoPercent=99 下仍 55% 自动压缩）", () => {
  const ROLE_CFG = {
    autoPercent: 99,
    autoPercentSmallWindow: 99,
    minTokens: 0,
    backstopPercent: 99,
  };

  test("COHERD_ROLE=orchestrator 安全边界 55% 调 ctx.compact 且审计 compact_request reason=auto", async () => {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), "coherd-gov-"));
    fs.writeFileSync(path.join(dir, "governance.json"), JSON.stringify(ROLE_CFG));
    const h = makeHarness("sess-orch-55");
    coherdGovernance(h.pi as any);
    await withEnv(
      { COHERD_CONFIG_HOME: dir, COHERD_ROLE: "orchestrator", HERDR_AGENT_NAME: undefined },
      async () => {
        await h.handlers.session_start({}, h.ctx);
        h.setUsage({ tokens: 110_000, contextWindow: 200_000, percent: 55 });
        await h.handlers.agent_settled({}, h.ctx);
        expect(h.compactCallsRef()).toBe(1);
        const audit = fs.readFileSync(path.join(dir, "governance", "audit.jsonl"), "utf8");
        expect(audit).toContain('"event":"compact_request"');
        expect(audit).toContain('"reason":"auto"');
      },
    );
    fs.rmSync(dir, { recursive: true, force: true });
  });

  test("同配置下 coordinator 55% 不调用 ctx.compact", async () => {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), "coherd-gov-"));
    fs.writeFileSync(path.join(dir, "governance.json"), JSON.stringify(ROLE_CFG));
    const h = makeHarness("sess-coord-55");
    coherdGovernance(h.pi as any);
    await withEnv(
      { COHERD_CONFIG_HOME: dir, COHERD_ROLE: "coordinator", HERDR_AGENT_NAME: undefined },
      async () => {
        await h.handlers.session_start({}, h.ctx);
        h.setUsage({ tokens: 110_000, contextWindow: 200_000, percent: 55 });
        await h.handlers.agent_settled({}, h.ctx);
        expect(h.compactCallsRef()).toBe(0);
      },
    );
    fs.rmSync(dir, { recursive: true, force: true });
  });
});

describe("接线（伪 pi/ctx）", () => {
  test("非 coherd 会话不激活：session_compact 不注入重读消息", async () => {
    const h = makeHarness();
    coherdGovernance(h.pi as any);
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), "coherd-gov-"));
    await withEnv({ COHERD_CONFIG_HOME: dir, COHERD_ROLE: undefined, HERDR_AGENT_NAME: "my-tool", HERDR_WORKSPACE_ID: "w9" }, async () => {
      await h.handlers.session_start({}, h.ctx);
      await h.handlers.session_compact({ reason: "manual", willRetry: false }, h.ctx);
    });
    expect(h.sent.length).toBe(0);
    fs.rmSync(dir, { recursive: true, force: true });
  });

  test("session_compact → 压缩中窗口不发送，安全点恰重读一次（角色占位符已替换）", async () => {
    const h = makeHarness();
    coherdGovernance(h.pi as any);
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), "coherd-gov-"));
    await withEnv({ COHERD_CONFIG_HOME: dir, COHERD_ROLE: "executor", HERDR_AGENT_NAME: undefined }, async () => {
      await h.handlers.session_start({}, h.ctx);
      h.setCompacting(true); // 宿主压缩进行中：提交 prompt 会被拒
      await h.handlers.session_compact({ reason: "manual", willRetry: false }, h.ctx);
      expect(h.sent.length).toBe(0); // 窗口内绝不发送
      h.setCompacting(false); // 宿主清压缩态
      await new Promise((r) => setTimeout(r, 5)); // 一次性宏任务后的安全点
      expect(h.sent.length).toBe(1);
      expect(h.sent[0].text).toBe(renderReloadText("executor"));
      expect(h.sent[0].text).toContain("executor.md");
      expect(h.sent[0].text).not.toContain("<role>");
      expect(h.sent[0].opts).toEqual({});
      // 后续安全事件不重复投递（每压缩恰一次）
      await h.handlers.agent_settled({}, h.ctx);
      expect(h.sent.length).toBe(1);
    });
    fs.rmSync(dir, { recursive: true, force: true });
  });

  test("溢出重试 willRetry → 等重试结束的安全事件再以 followUp 投递", async () => {
    const h = makeHarness();
    coherdGovernance(h.pi as any);
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), "coherd-gov-"));
    await withEnv({ COHERD_CONFIG_HOME: dir, COHERD_ROLE: "executor", HERDR_AGENT_NAME: undefined }, async () => {
      await h.handlers.session_start({}, h.ctx);
      h.setCompacting(true);
      await h.handlers.session_compact({ reason: "overflow", willRetry: true }, h.ctx);
      h.setCompacting(false);
      await new Promise((r) => setTimeout(r, 5));
      expect(h.sent.length).toBe(0); // 不打断重试
      await h.handlers.agent_settled({}, h.ctx);
      expect(h.sent.length).toBe(1);
      expect(h.sent[0].opts).toEqual({ deliverAs: "followUp" });
    });
    fs.rmSync(dir, { recursive: true, force: true });
  });

  test("session_compact_failed → 审计 + 通知用户（不抛）", async () => {
    const h = makeHarness();
    coherdGovernance(h.pi as any);
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), "coherd-gov-"));
    await withEnv({ COHERD_CONFIG_HOME: dir, COHERD_ROLE: "executor", HERDR_AGENT_NAME: undefined }, async () => {
      await h.handlers.session_start({}, h.ctx);
      await h.handlers.session_compact_failed({ reason: "threshold", errorMessage: "boom", aborted: false }, h.ctx);
    });
    expect(h.notifies.some((n) => n.msg.includes("压缩失败"))).toBe(true);
    expect(fs.readFileSync(path.join(dir, "governance", "audit.jsonl"), "utf8")).toContain("compact_failed");
    fs.rmSync(dir, { recursive: true, force: true });
  });

  test("达阈值安全边界 → 调 ctx.compact（带焦点模板）", async () => {
    const h = makeHarness();
    coherdGovernance(h.pi as any);
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), "coherd-gov-"));
    fs.writeFileSync(path.join(dir, "governance.json"), JSON.stringify({ autoPercent: 1, autoPercentSmallWindow: 1, minTokens: 0 }));
    await withEnv({ COHERD_CONFIG_HOME: dir, COHERD_ROLE: "executor", HERDR_AGENT_NAME: undefined }, async () => {
      await h.handlers.session_start({}, h.ctx);
      await h.handlers.agent_settled({}, h.ctx);
    });
    expect(h.compactCallsRef()).toBe(1);
    expect(h.compactOptions()?.customInstructions).toBe(FOCUS_TEMPLATE);
    fs.rmSync(dir, { recursive: true, force: true });
  });
});

describe("卡住不压（evaluate 门）", () => {
  test("stuck 时达自动阈值不压", () => {
    const s = { ...newGovState("s"), stuckCount: CFG.stuckTurns };
    expect(evaluate(s, CFG, usage(65, 130_000), NOW).action).toEqual({ kind: "none" });
  });

  test("stuck 时达硬底档也不压", () => {
    const s = { ...newGovState("s"), stuckCount: CFG.stuckTurns };
    expect(evaluate(s, CFG, usage(80, 160_000), NOW).action).toEqual({ kind: "none" });
  });

  test("stuckTurns-1 时自动档仍可压", () => {
    const s = { ...newGovState("s"), stuckCount: CFG.stuckTurns - 1 };
    expect(evaluate(s, CFG, usage(65, 130_000), NOW).action).toEqual({ kind: "compact", reason: "auto" });
  });
});

describe("接线：卡住不压（不调 ctx.compact）", () => {
  const LOW = { autoPercent: 1, autoPercentSmallWindow: 1, minTokens: 0, backstopPercent: 99 };

  async function setup(cfg: Record<string, unknown>) {
    const h = makeHarness();
    coherdGovernance(h.pi as any);
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), "coherd-gov-"));
    fs.writeFileSync(path.join(dir, "governance.json"), JSON.stringify(cfg));
    await withEnv(
      { COHERD_CONFIG_HOME: dir, COHERD_ROLE: "executor", HERDR_AGENT_NAME: undefined },
      async () => {
        await h.handlers.session_start({}, h.ctx);
      },
    );
    return { h, dir };
  }

  test("连续 N 次无进展后 turn_end 与 agent_settled 都不压", async () => {
    const { h, dir } = await setup(LOW);
    h.setIdle(false);
    for (let i = 0; i < CFG.stuckTurns; i++) {
      await h.handlers.turn_end({ toolResults: [] }, h.ctx);
    }
    h.setIdle(true);
    await h.handlers.agent_settled({}, h.ctx);
    expect(h.compactCallsRef()).toBe(0);
    expect(h.notifies.some((n) => n.msg.includes("不执行压缩"))).toBe(true);
    fs.rmSync(dir, { recursive: true, force: true });
  });

  test("stuckTurns-1 次无进展后安全边界仍压一次", async () => {
    const { h, dir } = await setup(LOW);
    h.setIdle(false);
    for (let i = 0; i < CFG.stuckTurns - 1; i++) {
      await h.handlers.turn_end({ toolResults: [] }, h.ctx);
    }
    h.setIdle(true);
    await h.handlers.agent_settled({}, h.ctx);
    expect(h.compactCallsRef()).toBe(1);
    fs.rmSync(dir, { recursive: true, force: true });
  });

  test("新进展重置 stuck 后恢复评估", async () => {
    const { h, dir } = await setup(LOW);
    h.setIdle(false);
    for (let i = 0; i < CFG.stuckTurns; i++) {
      await h.handlers.turn_end({ toolResults: [] }, h.ctx);
    }
    await h.handlers.turn_end({ toolResults: [{ isError: false }] }, h.ctx);
    h.setIdle(true);
    await h.handlers.agent_settled({}, h.ctx);
    expect(h.compactCallsRef()).toBe(1);
    fs.rmSync(dir, { recursive: true, force: true });
  });

  test("stuck 下硬底档也不压（接线）", async () => {
    const { h, dir } = await setup({
      autoPercent: 99,
      autoPercentSmallWindow: 99,
      minTokens: 0,
      backstopPercent: 1,
    });
    h.setUsage({ tokens: 160_000, contextWindow: 200_000, percent: 80 });
    h.setIdle(false);
    for (let i = 0; i < CFG.stuckTurns; i++) {
      await h.handlers.turn_end({ toolResults: [] }, h.ctx);
    }
    h.setIdle(true);
    await h.handlers.agent_settled({}, h.ctx);
    expect(h.compactCallsRef()).toBe(0);
    fs.rmSync(dir, { recursive: true, force: true });
  });

  test("低占用无进展回合不判卡住（启动握手误报）", async () => {
    const { h, dir } = await setup({});
    h.setIdle(false);
    for (let i = 0; i < CFG.stuckTurns; i++) {
      await h.handlers.turn_end({ toolResults: [] }, h.ctx);
    }
    expect(h.notifies.length).toBe(0);
    expect(fs.readFileSync(path.join(dir, "governance", "audit.jsonl"), "utf8")).not.toContain('"event":"stuck"');
    fs.rmSync(dir, { recursive: true, force: true });
  });

  test("达自动档阈值的无进展回合仍判卡住", async () => {
    const { h, dir } = await setup({});
    h.setUsage({ tokens: 160_000, contextWindow: 200_000, percent: 80 });
    h.setIdle(false);
    for (let i = 0; i < CFG.stuckTurns; i++) {
      await h.handlers.turn_end({ toolResults: [] }, h.ctx);
    }
    expect(h.notifies.some((n) => n.msg.includes("不执行压缩"))).toBe(true);
    fs.rmSync(dir, { recursive: true, force: true });
  });
});

// ── 激活时序（issue #35）：启动解析失败 → 事件驱动重试；成功一次后锁定；始终失败零副作用 ──
import * as net from "node:net";

interface FakeHerdr {
  agents: Array<{ pane_id: string; name: string }> | null;
  calls: number;
}

async function startFakeHerdr(socketPath: string, state: FakeHerdr) {
  const srv = net.createServer((sock) => {
    state.calls += 1;
    let buf = "";
    sock.on("data", (d) => {
      buf += d.toString("utf8");
      if (buf.includes("\n")) {
        try {
          sock.write(JSON.stringify({ jsonrpc: "2.0", id: "x", result: { agents: state.agents ?? [] } }) + "\n");
        } finally {
          sock.end();
        }
      }
    });
    sock.on("error", () => {});
  });
  await new Promise<void>((resolve) => srv.listen(socketPath, resolve));
  return srv;
}

function auditEvents(dir: string): string[] {
  try {
    return fs
      .readFileSync(path.join(dir, "governance", "audit.jsonl"), "utf8")
      .trim()
      .split("\n")
      .filter(Boolean)
      .map((ln) => JSON.parse(ln).event as string);
  } catch {
    return [];
  }
}

const LOW_THRESHOLD = { autoPercent: 1, autoPercentSmallWindow: 1, minTokens: 0, backstopPercent: 99 };

describe("激活时序：事件驱动重试（issue #35）", () => {
  test("启动解析失败 → 后续事件重试成功 → activated 恰一次且锁定不再重查", async () => {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), "coherd-gov-"));
    const sock = path.join(dir, "herdr.sock");
    const fake: FakeHerdr = { agents: [], calls: 0 }; // rename 前：名单里没有本 pane 的 coherd 名
    const srv = await startFakeHerdr(sock, fake);
    fs.writeFileSync(path.join(dir, "governance.json"), JSON.stringify(LOW_THRESHOLD));

    const h = makeHarness();
    coherdGovernance(h.pi as any);
    await withEnv(
      {
        COHERD_CONFIG_HOME: dir,
        COHERD_ROLE: undefined,
        HERDR_AGENT_NAME: undefined,
        HERDR_WORKSPACE_ID: "w9",
        HERDR_PANE_ID: "p1",
        HERDR_SOCKET_PATH: sock,
      },
      async () => {
        await h.handlers.session_start({}, h.ctx);
        // 启动时不能激活：无 activated、无 state、无 compact
        expect(auditEvents(dir)).toEqual([]);
        expect(fs.existsSync(statePath(dir, "sess-1"))).toBe(false);
        expect(h.compactCallsRef()).toBe(0);

        // rename 后：后续 turn_end 事件可查到 <ws>-<role>
        fake.agents = [{ pane_id: "p1", name: "w9-executor" }];
        await h.handlers.turn_end({ toolResults: [{ isError: false }] }, h.ctx);
        // 激活后再走该事件原有治理逻辑（低阈值 → 同事件触发 compact_request）；activated 先于它
        expect(auditEvents(dir)[0]).toBe("activated");
        expect(fs.existsSync(statePath(dir, "sess-1"))).toBe(true);

        // 已锁定：后续边界事件不再重查、不重复写 activated
        const callsAfter = fake.calls;
        await h.handlers.agent_settled({}, h.ctx);
        await h.handlers.turn_end({ toolResults: [{ isError: false }] }, h.ctx);
        expect(fake.calls).toBe(callsAfter);
        expect(auditEvents(dir).filter((e) => e === "activated").length).toBe(1);
      },
    );
    await new Promise<void>((resolve) => srv.close(() => resolve()));
    fs.rmSync(dir, { recursive: true, force: true });
  });

  test("agent_settled 也可触发重试激活（启动失败后首次成功）", async () => {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), "coherd-gov-"));
    const sock = path.join(dir, "herdr.sock");
    const fake: FakeHerdr = { agents: [], calls: 0 };
    const srv = await startFakeHerdr(sock, fake);

    const h = makeHarness();
    coherdGovernance(h.pi as any);
    await withEnv(
      {
        COHERD_CONFIG_HOME: dir,
        COHERD_ROLE: undefined,
        HERDR_AGENT_NAME: undefined,
        HERDR_WORKSPACE_ID: "w9",
        HERDR_PANE_ID: "p1",
        HERDR_SOCKET_PATH: sock,
      },
      async () => {
        await h.handlers.session_start({}, h.ctx);
        expect(auditEvents(dir)).toEqual([]);
        fake.agents = [{ pane_id: "p1", name: "w9-executor" }];
        await h.handlers.agent_settled({}, h.ctx);
        expect(auditEvents(dir)).toEqual(["activated"]);
      },
    );
    await new Promise<void>((resolve) => srv.close(() => resolve()));
    fs.rmSync(dir, { recursive: true, force: true });
  });

  test("session_compact 兜底激活：启动未激活（/reload 后立即压缩）→ 同事件激活、记账并投递重读", async () => {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), "coherd-gov-"));
    const sock = path.join(dir, "herdr.sock");
    const fake: FakeHerdr = { agents: [], calls: 0 };
    const srv = await startFakeHerdr(sock, fake);
    fs.writeFileSync(path.join(dir, "governance.json"), JSON.stringify(LOW_THRESHOLD));

    const h = makeHarness();
    coherdGovernance(h.pi as any);
    await withEnv(
      {
        COHERD_CONFIG_HOME: dir,
        COHERD_ROLE: undefined,
        HERDR_AGENT_NAME: undefined,
        HERDR_WORKSPACE_ID: "w9",
        HERDR_PANE_ID: "p1",
        HERDR_SOCKET_PATH: sock,
      },
      async () => {
        await h.handlers.session_start({}, h.ctx);
        expect(auditEvents(dir)).toEqual([]); // 启动时角色名尚不可查
        fake.agents = [{ pane_id: "p1", name: "w9-executor" }];
        // 无中间 turn_end / agent_settled：压缩完成事件自身兜底激活
        await h.handlers.session_compact({ reason: "manual", willRetry: false }, h.ctx);
        expect(auditEvents(dir)).toEqual(["activated", "compact_complete"]);
        expect(fs.existsSync(statePath(dir, "sess-1"))).toBe(true);
        await new Promise((r) => setTimeout(r, 5));
        expect(h.sent.length).toBe(1);
        expect(h.sent[0].text).toBe(renderReloadText("executor"));
      },
    );
    await new Promise<void>((resolve) => srv.close(() => resolve()));
    fs.rmSync(dir, { recursive: true, force: true });
  });

  test("session_compact 兜底激活失败 → 保持未激活零副作用（不置 pending、不投递）", async () => {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), "coherd-gov-"));
    const h = makeHarness();
    coherdGovernance(h.pi as any);
    await withEnv(
      {
        COHERD_CONFIG_HOME: dir,
        COHERD_ROLE: undefined,
        HERDR_AGENT_NAME: undefined,
        HERDR_WORKSPACE_ID: "w9",
        HERDR_PANE_ID: "p1",
        HERDR_SOCKET_PATH: path.join(dir, "missing.sock"),
      },
      async () => {
        await h.handlers.session_start({}, h.ctx);
        await h.handlers.session_compact({ reason: "manual", willRetry: false }, h.ctx);
      },
    );
    await new Promise((r) => setTimeout(r, 5));
    expect(auditEvents(dir)).toEqual([]);
    expect(h.sent.length).toBe(0);
    expect(fs.existsSync(statePath(dir, "sess-1"))).toBe(false);
    fs.rmSync(dir, { recursive: true, force: true });
  });

  test("始终解析失败 → 保持未激活、零副作用（不压缩/不写 state/不写审计/不发消息）", async () => {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), "coherd-gov-"));
    fs.writeFileSync(path.join(dir, "governance.json"), JSON.stringify(LOW_THRESHOLD));

    const h = makeHarness();
    coherdGovernance(h.pi as any);
    await withEnv(
      {
        COHERD_CONFIG_HOME: dir,
        COHERD_ROLE: undefined,
        HERDR_AGENT_NAME: undefined,
        HERDR_WORKSPACE_ID: "w9",
        HERDR_PANE_ID: "p1",
        HERDR_SOCKET_PATH: path.join(dir, "missing.sock"), // 不可连接 → 查询失败
      },
      async () => {
        await h.handlers.session_start({}, h.ctx);
        for (let i = 0; i < 3; i++) {
          await h.handlers.turn_end({ toolResults: [] }, h.ctx);
          await h.handlers.agent_settled({}, h.ctx);
        }
      },
    );
    expect(h.compactCallsRef()).toBe(0);
    expect(h.sent.length).toBe(0);
    expect(h.notifies.length).toBe(0);
    expect(auditEvents(dir)).toEqual([]);
    expect(fs.existsSync(statePath(dir, "sess-1"))).toBe(false);
    fs.rmSync(dir, { recursive: true, force: true });
  });

  test("环境缺失（无角色 env / 无 pane / 无 socket）不抛异常且保持未激活", async () => {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), "coherd-gov-"));
    const h = makeHarness();
    coherdGovernance(h.pi as any);
    await withEnv(
      {
        COHERD_CONFIG_HOME: dir,
        COHERD_ROLE: undefined,
        HERDR_AGENT_NAME: undefined,
        HERDR_WORKSPACE_ID: undefined,
        HERDR_PANE_ID: undefined,
        HERDR_SOCKET_PATH: undefined,
      },
      async () => {
        await h.handlers.session_start({}, h.ctx);
        await h.handlers.turn_end({ toolResults: [] }, h.ctx);
        await h.handlers.agent_settled({}, h.ctx);
      },
    );
    expect(h.compactCallsRef()).toBe(0);
    expect(auditEvents(dir)).toEqual([]);
    expect(fs.existsSync(statePath(dir, "sess-1"))).toBe(false);
    fs.rmSync(dir, { recursive: true, force: true });
  });

  test("启动即解析成功 → 只初始化一次，后续事件不重复 activated/不重置状态", async () => {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), "coherd-gov-"));
    fs.writeFileSync(path.join(dir, "governance.json"), JSON.stringify(LOW_THRESHOLD));
    const h = makeHarness();
    coherdGovernance(h.pi as any);
    await withEnv(
      { COHERD_CONFIG_HOME: dir, COHERD_ROLE: "executor", HERDR_AGENT_NAME: undefined },
      async () => {
        await h.handlers.session_start({}, h.ctx);
        expect(auditEvents(dir)).toEqual(["activated"]);
        // 首次安全边界触发自动压缩（state 初始化后正常治理）
        await h.handlers.agent_settled({}, h.ctx);
        expect(h.compactCallsRef()).toBe(1);
        // 后续事件不重复初始化：activated 仍 1 次，且状态累积（autoArmed 不因重新初始化被重置）
        await h.handlers.agent_settled({}, h.ctx);
        await h.handlers.turn_end({ toolResults: [{ isError: false }] }, h.ctx);
        expect(auditEvents(dir).filter((e) => e === "activated").length).toBe(1);
        const state = JSON.parse(fs.readFileSync(statePath(dir, "sess-1"), "utf8"));
        expect(state.sessionKey).toBe("sess-1");
        expect(state.autoArmed).toBe(false);
      },
    );
    fs.rmSync(dir, { recursive: true, force: true });
  });
});

// ── 高危缺陷修复（issue #36）：硬底档记账 / 可靠重读 / 每会话状态 / 失败单通道 / 激活顺序 / 配置校验 ──
function auditEntries(dir: string): Array<Record<string, any>> {
  try {
    return fs
      .readFileSync(path.join(dir, "governance", "audit.jsonl"), "utf8")
      .trim()
      .split("\n")
      .filter(Boolean)
      .map((ln) => JSON.parse(ln));
  } catch {
    return [];
  }
}

const H_BOOT_CFG = { autoPercent: 1, autoPercentSmallWindow: 1, minTokens: 0, backstopPercent: 99 };

async function boot(cfg: Record<string, unknown>, sessionId = "sess-1") {
  const h = makeHarness(sessionId);
  coherdGovernance(h.pi as any);
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "coherd-gov-"));
  fs.writeFileSync(path.join(dir, "governance.json"), JSON.stringify(cfg));
  await withEnv(
    { COHERD_CONFIG_HOME: dir, COHERD_ROLE: "executor", HERDR_AGENT_NAME: undefined },
    async () => {
      await h.handlers.session_start({}, h.ctx);
    },
  );
  return { h, dir };
}

describe("H1 硬底档同等记账（上限 / 回顶 / 熔断 / actionReason）", () => {
  test("硬底档计入 autoCount；maxPerSession=1 第二次 cap_skip 不再压缩；审计 actionReason=backstop", async () => {
    const { h, dir } = await boot({
      backstopPercent: 75,
      autoPercent: 99,
      autoPercentSmallWindow: 99,
      minTokens: 0,
      maxPerSession: 1,
    });
    h.setUsage({ tokens: 160_000, contextWindow: 200_000, percent: 80 });
    await h.handlers.agent_settled({}, h.ctx);
    expect(h.compactCallsRef()).toBe(1);
    h.setCompacting(true);
    await h.handlers.session_compact({ reason: "manual", willRetry: false }, h.ctx);
    h.setCompacting(false);
    await new Promise((r) => setTimeout(r, 5));
    const st = JSON.parse(fs.readFileSync(statePath(dir, "sess-1"), "utf8"));
    expect(st.autoCount).toBe(1);
    expect(st.awaitingNewReading).toBe(true);
    expect(st.lastAutoCompactAt).not.toBeNull();
    const complete = auditEntries(dir).find((e) => e.event === "compact_complete");
    expect(complete?.actionReason).toBe("backstop");
    expect(complete?.auto).toBe(true);
    // 产生新请求读数（清 awaitingNewReading 门）后才在下一个安全边界评估
    h.setIdle(false);
    await h.handlers.turn_end({ toolResults: [{ isError: false }] }, h.ctx);
    h.setIdle(true);
    // 第二次安全边界：达上限 → cap_skip，不再发起压缩
    await h.handlers.agent_settled({}, h.ctx);
    expect(h.compactCallsRef()).toBe(1);
    expect(auditEvents(dir)).toContain("cap_skip");
    fs.rmSync(dir, { recursive: true, force: true });
  });

  test("硬底档连续 3 次新读数回顶 → 熔断并只通知一次，熔断后不再压", async () => {
    const { h, dir } = await boot({
      backstopPercent: 50,
      autoPercent: 1,
      autoPercentSmallWindow: 1,
      minTokens: 0,
      maxPerSession: 99,
      maxBackToBack: 3,
      hysteresisMargin: 0,
      cooldownMinutes: 0,
    });
    h.setUsage({ tokens: 160_000, contextWindow: 200_000, percent: 80 });
    for (let i = 0; i < 3; i++) {
      await h.handlers.agent_settled({}, h.ctx);
      h.setCompacting(true);
      await h.handlers.session_compact({ reason: "manual", willRetry: false }, h.ctx);
      h.setCompacting(false);
      await new Promise((r) => setTimeout(r, 5));
      // 压缩后新请求读数（idle=false 模拟回合内，只计回顶不评估边界）
      h.setIdle(false);
      await h.handlers.turn_end({ toolResults: [{ isError: false }] }, h.ctx);
      h.setIdle(true);
    }
    const st = JSON.parse(fs.readFileSync(statePath(dir, "sess-1"), "utf8"));
    expect(st.breakerOpen).toBe(true);
    expect(h.notifies.filter((n) => n.msg.includes("熔断")).length).toBe(1);
    expect(auditEvents(dir).filter((e) => e === "breaker").length).toBe(1);
    const before = h.compactCallsRef();
    await h.handlers.agent_settled({}, h.ctx);
    expect(h.compactCallsRef()).toBe(before);
    fs.rmSync(dir, { recursive: true, force: true });
  });

  test("审计 actionReason 记扩展自身动作原因 auto（宿主事件 reason=manual 不混淆）", async () => {
    const { h, dir } = await boot(H_BOOT_CFG);
    h.setUsage({ tokens: 40_000, contextWindow: 200_000, percent: 20 });
    await h.handlers.agent_settled({}, h.ctx);
    expect(h.compactCallsRef()).toBe(1);
    h.setCompacting(true);
    await h.handlers.session_compact({ reason: "manual", willRetry: false }, h.ctx);
    h.setCompacting(false);
    await new Promise((r) => setTimeout(r, 5));
    const complete = auditEntries(dir).find((e) => e.event === "compact_complete");
    expect(complete?.reason).toBe("manual");
    expect(complete?.actionReason).toBe("auto");
    fs.rmSync(dir, { recursive: true, force: true });
  });
});

describe("H2 可靠重读投递（压缩中不发送 / 安全点恰一次 / 失败审计）", () => {
  test("扩展自身压缩：压缩中窗口不发送，onComplete 安全点恰投递一次", async () => {
    const { h, dir } = await boot(H_BOOT_CFG);
    h.setUsage({ tokens: 40_000, contextWindow: 200_000, percent: 20 });
    await h.handlers.agent_settled({}, h.ctx);
    expect(h.compactCallsRef()).toBe(1);
    const opts = h.compactOptions();
    expect(typeof opts?.onComplete).toBe("function");
    h.setCompacting(true); // 宿主派发 session_compact 时仍处于压缩中
    await h.handlers.session_compact({ reason: "manual", willRetry: false }, h.ctx);
    await new Promise((r) => setTimeout(r, 5));
    expect(h.sent.length).toBe(0); // 压缩中窗口绝不发送
    h.setCompacting(false); // 宿主清态后回调 onComplete
    opts?.onComplete?.({});
    expect(h.sent.length).toBe(1);
    expect(h.sent[0].text).toBe(renderReloadText("executor"));
    await h.handlers.agent_settled({}, h.ctx);
    expect(h.sent.length).toBe(1); // 不重复
    fs.rmSync(dir, { recursive: true, force: true });
  });

  test("发送被拒 → 审计 reload_failed 且不写 reload_triggered", async () => {
    const { h, dir } = await boot({});
    h.setRejectPrompt(true); // 宿主空闲但拒绝提交 prompt
    await h.handlers.session_compact({ reason: "manual", willRetry: false }, h.ctx);
    await new Promise((r) => setTimeout(r, 5));
    expect(h.sent.length).toBe(0);
    expect(auditEvents(dir)).toContain("reload_failed");
    expect(auditEvents(dir)).not.toContain("reload_triggered");
    fs.rmSync(dir, { recursive: true, force: true });
  });
});

describe("M3 每会话状态隔离 + 原子写 + 重载恢复", () => {
  test("stateFileFor 安全化 + 短哈希防碰撞 + atomicWriteFile 原子替换无临时残留", () => {
    const f = stateFileFor("/d", "a/b c");
    expect(f.startsWith("/d/a_b_c-")).toBe(true);
    expect(f.endsWith(".json")).toBe(true);
    // 不同 sessionKey 经替换/截断后主体相同也不碰撞（短哈希后缀）
    expect(stateFileFor("/d", "a/b")).not.toBe(stateFileFor("/d", "a_b"));
    expect(stateFileFor("/d", "x".repeat(120) + "A")).not.toBe(stateFileFor("/d", "x".repeat(120) + "B"));
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), "coherd-atomic-"));
    const file = path.join(dir, "s.json");
    expect(atomicWriteFile(file, '{"x":1}')).toBe(true);
    expect(fs.readFileSync(file, "utf8")).toBe('{"x":1}');
    expect(fs.readdirSync(dir)).toEqual(["s.json"]);
    fs.rmSync(dir, { recursive: true, force: true });
  });

  test("两会话状态互不覆盖；重载后恢复本会话状态", async () => {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), "coherd-gov-"));
    const cfg = { autoPercent: 1, autoPercentSmallWindow: 1, minTokens: 0, backstopPercent: 99, maxPerSession: 1 };
    fs.writeFileSync(path.join(dir, "governance.json"), JSON.stringify(cfg));

    const bootSession = async (sessionId: string) => {
      const h = makeHarness(sessionId);
      coherdGovernance(h.pi as any);
      await withEnv(
        { COHERD_CONFIG_HOME: dir, COHERD_ROLE: "executor", HERDR_AGENT_NAME: undefined },
        async () => {
          await h.handlers.session_start({}, h.ctx);
        },
      );
      return h;
    };

    // 会话 A：触发一次自动压缩并完成
    const ha = await bootSession("sess-a");
    ha.setUsage({ tokens: 40_000, contextWindow: 200_000, percent: 20 });
    await ha.handlers.agent_settled({}, ha.ctx);
    ha.setCompacting(true);
    await ha.handlers.session_compact({ reason: "manual", willRetry: false }, ha.ctx);
    ha.setCompacting(false);
    await new Promise((r) => setTimeout(r, 5));

    // 会话 B：独立文件，不改 A
    const hb = await bootSession("sess-b");
    await hb.handlers.turn_end({ toolResults: [{ isError: false }] }, hb.ctx);
    const aFile = statePath(dir, "sess-a");
    const bFile = statePath(dir, "sess-b");
    const aState = JSON.parse(fs.readFileSync(aFile, "utf8"));
    const bState = JSON.parse(fs.readFileSync(bFile, "utf8"));
    expect(aState.autoCount).toBe(1);
    expect(bState.autoCount).toBe(0);
    expect(bState.sessionKey).toBe("sess-b");

    // 重载会话 A：恢复旧状态（autoCount 仍 1；新进展只改 stuckCount 不清计数）
    const ha2 = await bootSession("sess-a");
    ha2.setIdle(false);
    await ha2.handlers.turn_end({ toolResults: [] }, ha2.ctx);
    const reloaded = JSON.parse(fs.readFileSync(aFile, "utf8"));
    expect(reloaded.autoCount).toBe(1);
    expect(reloaded.stuckCount).toBe(1);
    fs.rmSync(dir, { recursive: true, force: true });
  });
});

describe("M5 失败单通道（事件 + onError 不重复）", () => {
  test("同时触发失败事件与 onError → 通知 1 条、compact_failed 审计 1 条", async () => {
    const { h, dir } = await boot(H_BOOT_CFG);
    h.setUsage({ tokens: 40_000, contextWindow: 200_000, percent: 20 });
    await h.handlers.agent_settled({}, h.ctx);
    const opts = h.compactOptions();
    await h.handlers.session_compact_failed({ reason: "manual", errorMessage: "boom", aborted: false }, h.ctx);
    opts?.onError?.(new Error("boom"));
    expect(h.notifies.filter((n) => n.msg.includes("压缩失败")).length).toBe(1);
    expect(auditEvents(dir).filter((e) => e === "compact_failed").length).toBe(1);
    fs.rmSync(dir, { recursive: true, force: true });
  });
});

describe("FR5 激活顺序（显式 env 优先 / 不查 socket / 非法回落）", () => {
  test("显式 env 命中 → 零 socket 调用", async () => {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), "coherd-env-"));
    const sock = path.join(dir, "herdr.sock");
    const fake: FakeHerdr = { agents: [{ pane_id: "p1", name: "w9-executor" }], calls: 0 };
    const srv = await startFakeHerdr(sock, fake);
    const h = makeHarness();
    coherdGovernance(h.pi as any);
    await withEnv(
      {
        COHERD_CONFIG_HOME: dir,
        COHERD_ROLE: "executor",
        HERDR_AGENT_NAME: undefined,
        HERDR_WORKSPACE_ID: "w9",
        HERDR_PANE_ID: "p1",
        HERDR_SOCKET_PATH: sock,
      },
      async () => {
        await h.handlers.session_start({}, h.ctx);
      },
    );
    expect(fake.calls).toBe(0);
    expect(auditEvents(dir)).toContain("activated");
    await new Promise<void>((resolve) => srv.close(() => resolve()));
    fs.rmSync(dir, { recursive: true, force: true });
  });

  test("COHERD_ROLE 非法 → 回落 HERDR_AGENT_NAME（仍不查 socket）", async () => {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), "coherd-env-"));
    const sock = path.join(dir, "herdr.sock");
    const fake: FakeHerdr = { agents: [], calls: 0 };
    const srv = await startFakeHerdr(sock, fake);
    const h = makeHarness();
    coherdGovernance(h.pi as any);
    await withEnv(
      {
        COHERD_CONFIG_HOME: dir,
        COHERD_ROLE: "bogus-role",
        HERDR_AGENT_NAME: "w9-executor",
        HERDR_WORKSPACE_ID: "w9",
        HERDR_SOCKET_PATH: sock,
      },
      async () => {
        await h.handlers.session_start({}, h.ctx);
      },
    );
    expect(auditEvents(dir)).toContain("activated");
    expect(fake.calls).toBe(0);
    await new Promise<void>((resolve) => srv.close(() => resolve()));
    fs.rmSync(dir, { recursive: true, force: true });
  });

  test("显式 env 存在但无法解析 → 不回落每事件 socket 查询、保持未激活", async () => {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), "coherd-env-"));
    const sock = path.join(dir, "herdr.sock");
    const fake: FakeHerdr = { agents: [{ pane_id: "p1", name: "w9-executor" }], calls: 0 };
    const srv = await startFakeHerdr(sock, fake);
    const h = makeHarness();
    coherdGovernance(h.pi as any);
    await withEnv(
      {
        COHERD_CONFIG_HOME: dir,
        COHERD_ROLE: "bogus-role",
        HERDR_AGENT_NAME: undefined,
        HERDR_WORKSPACE_ID: "w9",
        HERDR_PANE_ID: "p1",
        HERDR_SOCKET_PATH: sock,
      },
      async () => {
        await h.handlers.session_start({}, h.ctx);
        await h.handlers.turn_end({ toolResults: [] }, h.ctx);
        await h.handlers.agent_settled({}, h.ctx);
      },
    );
    expect(fake.calls).toBe(0);
    expect(auditEvents(dir)).toEqual([]);
    await new Promise<void>((resolve) => srv.close(() => resolve()));
    fs.rmSync(dir, { recursive: true, force: true });
  });
});

describe("FR6 配置校验与重载文本占位符", () => {
  test("非整数 → 停用 + error", () => {
    const r = parseConfig(JSON.stringify({ stuckTurns: 0.5 }));
    expect(r.error).not.toBeNull();
    expect(r.config.enabled).toBe(false);
  });

  test("越界 → 停用 + error", () => {
    const r = parseConfig(JSON.stringify({ autoPercent: 999 }));
    expect(r.error).not.toBeNull();
    expect(r.config.enabled).toBe(false);
  });

  test("负值 → 停用 + error", () => {
    const r = parseConfig(JSON.stringify({ cooldownMinutes: -1 }));
    expect(r.error).not.toBeNull();
    expect(r.config.enabled).toBe(false);
  });

  test("未知配置键 → 停用 + error 列出键名", () => {
    const r = parseConfig(JSON.stringify({ autoPercnt: 60 }));
    expect(r.error).not.toBeNull();
    expect(r.error).toContain("未知配置键");
    expect(r.error).toContain("autoPercnt");
    expect(r.config.enabled).toBe(false);
  });

  test("合法边界值通过", () => {
    const r = parseConfig(
      JSON.stringify({ autoPercent: 100, stuckTurns: 1, cooldownMinutes: 0, hysteresisMargin: 0 }),
    );
    expect(r.error).toBeNull();
    expect(r.config.autoPercent).toBe(100);
  });

  test("重载文本渲染：<role> 替换为实际角色名，不残留占位符", () => {
    const text = renderReloadText("executor");
    expect(text).toContain("executor.md");
    expect(text).not.toContain("<role>");
    expect(RELOAD_TEXT).toContain("<role>");
  });
});


// ── issue #38 残余小修（原型键 / 渲染复用 / 状态文件碰撞 / 硬底档等待新读数门） ──
describe("issue #38 残余小修", () => {
  test("原型链键名（toString / constructor / __proto__）判未知键并停用", () => {
    for (const key of ["toString", "constructor", "__proto__"]) {
      const raw = `{"${key}": 1}`;
      const r = parseConfig(raw);
      expect(r.error).not.toBeNull();
      expect(r.error).toContain("未知配置键");
      expect(r.config.enabled).toBe(false);
    }
  });

  test("stateFileFor 对不同 sessionKey 产出不同文件", () => {
    expect(stateFileFor("/d", "sess-a")).not.toBe(stateFileFor("/d", "sess-b"));
  });

  test("硬底档在等待新读数期间不触发（awaitingNewReading 门）", () => {
    const s = { ...newGovState("s"), awaitingNewReading: true };
    expect(evaluate(s, CFG, usage(80, 160_000), NOW).action).toEqual({ kind: "none" });
    // 新读数到达后清门，硬底档才可再次触发
    const r = onNewReading(s, CFG, usage(10, 20_000));
    expect(r.state.awaitingNewReading).toBe(false);
    expect(evaluate(r.state, CFG, usage(80, 160_000), NOW).action).toEqual({ kind: "compact", reason: "backstop" });
  });

  test("接线：压缩完成后（未产生新读数）的安全边界不再压硬底档", async () => {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), "coherd-gov-"));
    const cfg = { backstopPercent: 75, autoPercent: 99, autoPercentSmallWindow: 99, minTokens: 0, maxPerSession: 10 };
    fs.writeFileSync(path.join(dir, "governance.json"), JSON.stringify(cfg));
    const h = makeHarness();
    coherdGovernance(h.pi as any);
    await withEnv(
      { COHERD_CONFIG_HOME: dir, COHERD_ROLE: "executor", HERDR_AGENT_NAME: undefined },
      async () => {
        await h.handlers.session_start({}, h.ctx);
        h.setUsage({ tokens: 160_000, contextWindow: 200_000, percent: 80 });
        await h.handlers.agent_settled({}, h.ctx);
        expect(h.compactCallsRef()).toBe(1);
        h.setCompacting(true);
        await h.handlers.session_compact({ reason: "manual", willRetry: false }, h.ctx);
        h.setCompacting(false);
        await new Promise((r) => setTimeout(r, 5));
        // 旧读数仍是 80%，但尚未产生新请求读数 → 安全边界不得再触发硬底档
        await h.handlers.agent_settled({}, h.ctx);
        expect(h.compactCallsRef()).toBe(1);
      },
    );
    fs.rmSync(dir, { recursive: true, force: true });
  });
});

describe("动态聚焦起草（issue 47）纯逻辑", () => {
  test("配置：dynamicFocus 默认 off，布尔值校验", () => {
    expect(DEFAULT_CONFIG.dynamicFocus).toBe(false);
    const p1 = parseConfig("");
    expect(p1.config.dynamicFocus).toBe(false);

    const p2 = parseConfig(JSON.stringify({ dynamicFocus: true }));
    expect(p2.error).toBeNull();
    expect(p2.config.dynamicFocus).toBe(true);

    const p3 = parseConfig(JSON.stringify({ dynamicFocus: "true" }));
    expect(p3.error).toContain("dynamicFocus 须为 boolean");
    expect(p3.config.enabled).toBe(false);
  });

  test("truncateHeadTail：预算内原样返回，超预算头尾截断并标注省略", () => {
    const short = "hello coherd";
    expect(truncateHeadTail(short, 8000, 32000)).toBe(short);

    const head = "H".repeat(10000);
    const mid = "M".repeat(5000);
    const tail = "T".repeat(40000);
    const longText = head + mid + tail;
    const truncated = truncateHeadTail(longText, 8000, 32000);

    expect(truncated.length).toBe(8000 + "\n[...省略...]\n".length + 32000);
    expect(truncated.startsWith("H".repeat(8000))).toBe(true);
    expect(truncated.endsWith("T".repeat(32000))).toBe(true);
    expect(truncated).toContain("[...省略...]");
  });

  test("extractSessionText：从消息条目提取文本与工具信息", () => {
    const entries = [
      { id: "1", message: { role: "user", content: "请修复 bug 47" } },
      {
        id: "2",
        message: {
          role: "assistant",
          content: [
            { type: "text", text: "已开始排查。" },
            { type: "tool_call", name: "read", arguments: { path: "a.ts" } },
          ],
        },
      },
      {
        id: "3",
        message: {
          role: "toolResult",
          content: [{ type: "tool_result", content: "file content" }],
        },
      },
    ];
    const extracted = extractSessionText(entries);
    expect(extracted).toContain("[user]\n请修复 bug 47");
    expect(extracted).toContain("[assistant]\n已开始排查。");
    expect(extracted).toContain("[tool_call: read");
    expect(extracted).toContain("file content");
  });

  test("extractSessionText：纳入历史 CompactionEntry summary 摘要", () => {
    const entries = [
      { id: "c1", type: "compaction", summary: "前序已压缩上下文：修复了 issue 38" },
      { id: "m1", message: { role: "user", content: "继续推进 issue 47" } },
    ];
    const extracted = extractSessionText(entries);
    expect(extracted).toContain("[compaction_summary]\n前序已压缩上下文：修复了 issue 38");
    expect(extracted).toContain("[user]\n继续推进 issue 47");
  });

  test("cleanAndTruncateDraft：去围栏与硬截断≤1500字符", () => {
    const fenced = "```markdown\n- 任务: w2e-01\n- 文件: ext.ts\n```";
    expect(cleanAndTruncateDraft(fenced)).toBe("- 任务: w2e-01\n- 文件: ext.ts");

    const bareFenced = "```\nfacts\n```";
    expect(cleanAndTruncateDraft(bareFenced)).toBe("facts");

    const huge = "A".repeat(2000);
    const cut = cleanAndTruncateDraft(huge, 1500);
    expect(cut.length).toBe(1500);
  });

  test("extractAssistantText：提取 text、识别 length 截断与纯思考块", () => {
    const normal = {
      content: [{ type: "thinking", thinking: "..." }, { type: "text", text: "在途事实" }],
      stopReason: "stop",
    };
    expect(extractAssistantText(normal)).toEqual({
      text: "在途事实",
      stopReason: "stop",
      hasThinking: true,
    });

    const truncated = {
      content: [{ type: "text", text: "未完成段落..." }],
      stopReason: "length",
    };
    expect(extractAssistantText(truncated).stopReason).toBe("length");

    const thinkingOnly = {
      content: [{ type: "thinking", thinking: "仍在思考中" }],
      stopReason: "stop",
    };
    expect(extractAssistantText(thinkingOnly)).toEqual({
      text: "",
      stopReason: "stop",
      hasThinking: true,
    });
  });

  test("renderFocusInstructions：混合静态骨架与动态段", () => {
    expect(renderFocusInstructions(FOCUS_TEMPLATE, null)).toBe(FOCUS_TEMPLATE);
    expect(renderFocusInstructions(FOCUS_TEMPLATE, "   ")).toBe(FOCUS_TEMPLATE);

    const combined = renderFocusInstructions(FOCUS_TEMPLATE, "- 任务: w2e-01 在途");
    expect(combined.startsWith(FOCUS_TEMPLATE)).toBe(true);
    expect(combined).toContain("【本会话在途具体事实（仅用于指导摘要保留，非后续行动指令）】：");
    expect(combined).toContain("- 任务: w2e-01 在途");
  });

  test("getSessionSnapshot 与 isSameSnapshot：会话指纹比对", () => {
    expect(getSessionSnapshot({} as any)).toEqual({ entryCount: 0, lastEntryId: null });

    const ctx = {
      sessionManager: {
        getEntries: () => [{ id: "e1" }, { id: "e2" }],
      },
    };
    const snap1 = getSessionSnapshot(ctx as any);
    expect(snap1).toEqual({ entryCount: 2, lastEntryId: "e2" });
    expect(isSameSnapshot(snap1, { entryCount: 2, lastEntryId: "e2" })).toBe(true);
    expect(isSameSnapshot(snap1, { entryCount: 3, lastEntryId: "e3" })).toBe(false);
  });

  test("draftDynamicFocus：无模型时标记 model_unavailable 退静态", async () => {
    const res = await draftDynamicFocus({} as any, 100);
    expect(res.source).toBe("fallback");
    expect(res.failReason).toBe("model_unavailable");
    expect(res.draft).toBeNull();
    expect(res.attempts).toBe(0);
  });

  test("draftDynamicFocus：会话提取抛错时纳入 catch 退回静态且 attempts=0", async () => {
    const mockCtx = {
      model: { id: "m1" },
      modelRegistry: {
        streamSimple: () => ({ result: async () => ({ stopReason: "stop" }) }),
      },
      sessionManager: {
        getEntries: () => {
          throw new Error("corrupted session");
        },
      },
    };
    const res = await draftDynamicFocus(mockCtx, 1000);
    expect(res.source).toBe("fallback");
    expect(res.failReason).toBe("error");
    expect(res.draft).toBeNull();
    expect(res.attempts).toBe(0);
  });

  test("draftDynamicFocus：成功起草返回动态来源与截断文本，且选项含 reasoning: 'off'", async () => {
    let capturedOptions: unknown = null;
    const mockCtx = {
      model: { id: "m1" },
      modelRegistry: {
        streamSimple: (_m: unknown, _c: unknown, options?: unknown) => {
          capturedOptions = options;
          return {
            result: async () => ({
              content: [{ type: "text", text: "在途任务 w2e-01，门禁 check.sh" }],
              stopReason: "stop",
            }),
          };
        },
      },
      sessionManager: {
        getEntries: () => [{ id: "1", message: { role: "user", content: "hi" } }],
      },
    };
    const res = await draftDynamicFocus(mockCtx, 1000);
    expect(res.source).toBe("dynamic");
    expect(res.draft).toBe("在途任务 w2e-01，门禁 check.sh");
    expect(res.failReason).toBeUndefined();
    expect(res.attempts).toBe(1);
    expect(res.inputChars).toBeGreaterThan(0);
    expect(capturedOptions).not.toBeNull();
    const opts = capturedOptions as { maxTokens?: number; reasoning?: string; reasoningEffort?: unknown };
    expect(opts.maxTokens).toBe(2048);
    expect(opts.reasoning).toBe("off");
    expect(opts.reasoningEffort).toBeUndefined();
  });

  test("draftDynamicFocus：provider 侧 stopReason=length 退回静态", async () => {
    const mockCtx = {
      model: { id: "m1" },
      modelRegistry: {
        complete: async () => ({
          content: [{ type: "text", text: "截断片段" }],
          stopReason: "length",
        }),
      },
      sessionManager: { getEntries: () => [] },
    };
    const res = await draftDynamicFocus(mockCtx as any, 1000);
    expect(res.source).toBe("fallback");
    expect(res.failReason).toBe("length_truncated");
    expect(res.draft).toBeNull();
  });

  test("draftDynamicFocus：仅思考块 / 输出为空退回静态", async () => {
    const mockCtx = {
      model: { id: "m1" },
      modelRegistry: {
        complete: async () => ({
          content: [{ type: "thinking", thinking: "思考" }],
          stopReason: "stop",
        }),
      },
      sessionManager: { getEntries: () => [] },
    };
    const res = await draftDynamicFocus(mockCtx as any, 1000);
    expect(res.source).toBe("fallback");
    expect(res.failReason).toBe("thinking_only");
    expect(res.draft).toBeNull();
  });

  test("draftDynamicFocus：硬超时≤10s 并退回静态，同时中止底层请求", async () => {
    let aborted = false;
    const mockCtx = {
      model: { id: "m1" },
      modelRegistry: {
        streamSimple: (_m: unknown, _c: unknown, options?: { signal?: AbortSignal }) => {
          options?.signal?.addEventListener("abort", () => {
            aborted = true;
          });
          return {
            result: () => new Promise((r) => setTimeout(r, 200)),
          };
        },
      },
      sessionManager: { getEntries: () => [] },
    };
    const res = await draftDynamicFocus(mockCtx, 25);
    expect(res.source).toBe("fallback");
    expect(res.failReason).toBe("timeout");
    expect(res.draft).toBeNull();
    expect(aborted).toBe(true);
  });

  test("draftDynamicFocus：异常退回静态并吞掉晚到 rejection", async () => {
    const mockCtx = {
      model: { id: "m1" },
      modelRegistry: {
        complete: async () => {
          throw new Error("api error");
        },
      },
      sessionManager: { getEntries: () => [] },
    };
    const res = await draftDynamicFocus(mockCtx as any, 1000);
    expect(res.source).toBe("fallback");
    expect(res.failReason).toBe("error");
    expect(res.draft).toBeNull();
  });
});

describe("动态聚焦起草（issue 47）接线与时序", () => {
  test("AC1：dynamicFocus 默认 off 时，压缩使用纯静态骨架且审计来源为 static", async () => {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), "coherd-gov-"));
    const cfg = { autoPercent: 60, minTokens: 0 };
    fs.writeFileSync(path.join(dir, "governance.json"), JSON.stringify(cfg));
    const h = makeHarness();
    coherdGovernance(h.pi as any);
    await withEnv(
      { COHERD_CONFIG_HOME: dir, COHERD_ROLE: "executor", HERDR_AGENT_NAME: undefined },
      async () => {
        await h.handlers.session_start({}, h.ctx);
        h.setUsage({ tokens: 130_000, contextWindow: 200_000, percent: 65 });
        await h.handlers.agent_settled({}, h.ctx);
        expect(h.compactCallsRef()).toBe(1);
        expect(h.compactOptions()?.customInstructions).toBe(FOCUS_TEMPLATE);

        const audit = fs.readFileSync(path.join(dir, "governance", "audit.jsonl"), "utf8");
        expect(audit).toContain('"focus_source":"static"');
      },
    );
    fs.rmSync(dir, { recursive: true, force: true });
  });

  test("AC2 & AC3：只读预判零副作用，起草完成后同 tick 提交并以动态焦点压缩", async () => {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), "coherd-gov-"));
    const cfg = { autoPercent: 60, minTokens: 0, dynamicFocus: true };
    fs.writeFileSync(path.join(dir, "governance.json"), JSON.stringify(cfg));

    const h = makeHarness("sess-dyn-1");
    let modelCalled = false;
    let preEvalChecked = false;

    (h.ctx as any).model = { id: "test-model" };
    (h.ctx as any).modelRegistry = {
      streamSimple: () => {
        modelCalled = true;
        // 验证 AC2：起草进行中（await 期间），未持久化状态文件，无 compact_request 审计
        const auditFile = path.join(dir, "governance", "audit.jsonl");
        const auditText = fs.existsSync(auditFile) ? fs.readFileSync(auditFile, "utf8") : "";
        expect(auditText).not.toContain("compact_request");
        preEvalChecked = true;
        return {
          result: async () => {
            await new Promise((r) => setTimeout(r, 20));
            return {
              content: [{ type: "text", text: "在途任务: issue47-01；下一步: 跑门禁" }],
              stopReason: "stop",
            };
          },
        };
      },
    };
    (h.ctx as any).sessionManager.getEntries = () => [
      { id: "msg-1", message: { role: "user", content: "执行 issue 47" } },
    ];

    coherdGovernance(h.pi as any);
    await withEnv(
      { COHERD_CONFIG_HOME: dir, COHERD_ROLE: "executor", HERDR_AGENT_NAME: undefined },
      async () => {
        await h.handlers.session_start({}, h.ctx);
        h.setUsage({ tokens: 130_000, contextWindow: 200_000, percent: 65 });
        await h.handlers.agent_settled({}, h.ctx);

        expect(modelCalled).toBe(true);
        expect(preEvalChecked).toBe(true);
        expect(h.compactCallsRef()).toBe(1);

        const custom = h.compactOptions()?.customInstructions ?? "";
        expect(custom.startsWith(FOCUS_TEMPLATE)).toBe(true);
        expect(custom).toContain("在途任务: issue47-01");

        const audit = fs.readFileSync(path.join(dir, "governance", "audit.jsonl"), "utf8");
        expect(audit).toContain('"focus_source":"dynamic"');
        expect(audit).toContain('"attempts":1');
        expect(audit).toContain('"truncated":false');
        expect(audit).toContain('"draft_ms":');
        expect(audit).toContain('"input_chars":');
        // 审计不含正文与秘密
        expect(audit).not.toContain("在途任务: issue47-01");
      },
    );
    fs.rmSync(dir, { recursive: true, force: true });
  });

  test("AC4：起草期间离开安全边界 → 弃草案零副作用，下一次触发一次性静态降级", async () => {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), "coherd-gov-"));
    const cfg = { autoPercent: 60, minTokens: 0, dynamicFocus: true };
    fs.writeFileSync(path.join(dir, "governance.json"), JSON.stringify(cfg));

    const h = makeHarness("sess-dyn-2");
    (h.ctx as any).model = { id: "test-model" };
    (h.ctx as any).modelRegistry = {
      streamSimple: () => ({
        result: async () => {
          await new Promise((r) => setTimeout(r, 20));
          // 模拟起草期间有新消息到来，离开安全边界
          h.setIdle(false);
          return {
            content: [{ type: "text", text: "草案文本" }],
            stopReason: "stop",
          };
        },
      }),
    };

    coherdGovernance(h.pi as any);
    await withEnv(
      { COHERD_CONFIG_HOME: dir, COHERD_ROLE: "executor", HERDR_AGENT_NAME: undefined },
      async () => {
        await h.handlers.session_start({}, h.ctx);
        h.setUsage({ tokens: 130_000, contextWindow: 200_000, percent: 65 });
        await h.handlers.agent_settled({}, h.ctx);

        // 离开安全边界 → 本次放弃压缩，记录 draft_discarded reason=boundary
        expect(h.compactCallsRef()).toBe(0);
        const auditDiscarded = fs.readFileSync(path.join(dir, "governance", "audit.jsonl"), "utf8");
        expect(auditDiscarded).toContain('"event":"draft_discarded"');
        expect(auditDiscarded).toContain('"reason":"boundary"');

        // 恢复安全边界，下一次触发时一次性静态降级（跳过起草，直接静态压缩）
        h.setIdle(true);
        await h.handlers.agent_settled({}, h.ctx);
        expect(h.compactCallsRef()).toBe(1);
        expect(h.compactOptions()?.customInstructions).toBe(FOCUS_TEMPLATE);

        const audit = fs.readFileSync(path.join(dir, "governance", "audit.jsonl"), "utf8");
        expect(audit).toContain('"focus_source":"static"');
      },
    );
    fs.rmSync(dir, { recursive: true, force: true });
  });

  test("AC4：起草期间快照指纹变化 → 弃草案，不发起压缩", async () => {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), "coherd-gov-"));
    const cfg = { autoPercent: 60, minTokens: 0, dynamicFocus: true };
    fs.writeFileSync(path.join(dir, "governance.json"), JSON.stringify(cfg));

    const h = makeHarness("sess-dyn-3");
    let entries = [{ id: "m1", message: { role: "user", content: "first" } }];
    (h.ctx as any).model = { id: "test-model" };
    (h.ctx as any).modelRegistry = {
      streamSimple: () => ({
        result: async () => {
          await new Promise((r) => setTimeout(r, 20));
          // 快照指纹变化：新增 entry
          entries = [...entries, { id: "m2", message: { role: "assistant", content: "second" } }];
          return {
            content: [{ type: "text", text: "草案文本" }],
            stopReason: "stop",
          };
        },
      }),
    };
    (h.ctx as any).sessionManager.getEntries = () => entries;

    coherdGovernance(h.pi as any);
    await withEnv(
      { COHERD_CONFIG_HOME: dir, COHERD_ROLE: "executor", HERDR_AGENT_NAME: undefined },
      async () => {
        await h.handlers.session_start({}, h.ctx);
        h.setUsage({ tokens: 130_000, contextWindow: 200_000, percent: 65 });
        await h.handlers.agent_settled({}, h.ctx);

        expect(h.compactCallsRef()).toBe(0);
        const audit = fs.readFileSync(path.join(dir, "governance", "audit.jsonl"), "utf8");
        expect(audit).toContain('"event":"draft_discarded"');
        expect(audit).toContain('"reason":"snapshot"');
      },
    );
    fs.rmSync(dir, { recursive: true, force: true });
  });

  test("AC4：起草期间发生外部 session_compact → 弃草案防双重压缩", async () => {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), "coherd-gov-"));
    const cfg = { autoPercent: 60, minTokens: 0, dynamicFocus: true };
    fs.writeFileSync(path.join(dir, "governance.json"), JSON.stringify(cfg));

    const h = makeHarness("sess-dyn-4");
    (h.ctx as any).model = { id: "test-model" };
    (h.ctx as any).modelRegistry = {
      streamSimple: () => ({
        result: async () => {
          await new Promise((r) => setTimeout(r, 20));
          // 模拟起草期间发生了 session_compact
          await h.handlers.session_compact({ reason: "manual", willRetry: false }, h.ctx);
          return {
            content: [{ type: "text", text: "草案文本" }],
            stopReason: "stop",
          };
        },
      }),
    };

    coherdGovernance(h.pi as any);
    await withEnv(
      { COHERD_CONFIG_HOME: dir, COHERD_ROLE: "executor", HERDR_AGENT_NAME: undefined },
      async () => {
        await h.handlers.session_start({}, h.ctx);
        h.setUsage({ tokens: 130_000, contextWindow: 200_000, percent: 65 });
        await h.handlers.agent_settled({}, h.ctx);

        // 外部压缩已发生，扩展起草返回后弃草案，不重复调用 ctx.compact
        expect(h.compactCallsRef()).toBe(0);
        const audit = fs.readFileSync(path.join(dir, "governance", "audit.jsonl"), "utf8");
        expect(audit).toContain('"event":"draft_discarded"');
        expect(audit).toContain('"reason":"compacted"');
      },
    );
    fs.rmSync(dir, { recursive: true, force: true });
  });

  test("AC5：起草失败（超时/报错）→ 回退静态骨架照常压缩，审计记 fallback", async () => {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), "coherd-gov-"));
    const cfg = { autoPercent: 60, minTokens: 0, dynamicFocus: true };
    fs.writeFileSync(path.join(dir, "governance.json"), JSON.stringify(cfg));

    const h = makeHarness("sess-dyn-5");
    (h.ctx as any).model = { id: "test-model" };
    (h.ctx as any).modelRegistry = {
      complete: async () => {
        throw new Error("network failed");
      },
    };

    coherdGovernance(h.pi as any);
    await withEnv(
      { COHERD_CONFIG_HOME: dir, COHERD_ROLE: "executor", HERDR_AGENT_NAME: undefined },
      async () => {
        await h.handlers.session_start({}, h.ctx);
        h.setUsage({ tokens: 130_000, contextWindow: 200_000, percent: 65 });
        await h.handlers.agent_settled({}, h.ctx);

        expect(h.compactCallsRef()).toBe(1);
        expect(h.compactOptions()?.customInstructions).toBe(FOCUS_TEMPLATE);

        const audit = fs.readFileSync(path.join(dir, "governance", "audit.jsonl"), "utf8");
        expect(audit).toContain('"focus_source":"fallback"');
        expect(audit).toContain('"fail_reason":"error"');
      },
    );
    fs.rmSync(dir, { recursive: true, force: true });
  });

  test("AC6：并发事件（turn_end + agent_settled）在起草期间并发到达 → in-flight 守卫只起草与压缩一次", async () => {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), "coherd-gov-"));
    const cfg = { autoPercent: 60, minTokens: 0, dynamicFocus: true };
    fs.writeFileSync(path.join(dir, "governance.json"), JSON.stringify(cfg));

    const h = makeHarness("sess-dyn-6");
    let calls = 0;
    (h.ctx as any).model = { id: "test-model" };
    (h.ctx as any).modelRegistry = {
      streamSimple: () => {
        calls += 1;
        return {
          result: async () => {
            await new Promise((r) => setTimeout(r, 20));
            return {
              content: [{ type: "text", text: "并发测试草稿" }],
              stopReason: "stop",
            };
          },
        };
      },
    };

    coherdGovernance(h.pi as any);
    await withEnv(
      { COHERD_CONFIG_HOME: dir, COHERD_ROLE: "executor", HERDR_AGENT_NAME: undefined },
      async () => {
        await h.handlers.session_start({}, h.ctx);
        h.setUsage({ tokens: 130_000, contextWindow: 200_000, percent: 65 });

        // 同时派发 turn_end 和 agent_settled
        await Promise.all([
          h.handlers.turn_end({ toolResults: [{ isError: false }] }, h.ctx),
          h.handlers.agent_settled({}, h.ctx),
        ]);

        expect(calls).toBe(1);
        expect(h.compactCallsRef()).toBe(1);
      },
    );
    fs.rmSync(dir, { recursive: true, force: true });
  });

  test("硬底档（backstopPercent）同样生效并执行动态起草", async () => {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), "coherd-gov-"));
    const cfg = { backstopPercent: 75, autoPercent: 90, dynamicFocus: true };
    fs.writeFileSync(path.join(dir, "governance.json"), JSON.stringify(cfg));

    const h = makeHarness("sess-dyn-7");
    (h.ctx as any).model = { id: "test-model" };
    (h.ctx as any).modelRegistry = {
      streamSimple: () => ({
        result: async () => ({
          content: [{ type: "text", text: "硬底档关键事实" }],
          stopReason: "stop",
        }),
      }),
    };

    coherdGovernance(h.pi as any);
    await withEnv(
      { COHERD_CONFIG_HOME: dir, COHERD_ROLE: "executor", HERDR_AGENT_NAME: undefined },
      async () => {
        await h.handlers.session_start({}, h.ctx);
        h.setUsage({ tokens: 160_000, contextWindow: 200_000, percent: 80 });
        await h.handlers.agent_settled({}, h.ctx);

        expect(h.compactCallsRef()).toBe(1);
        expect(h.compactOptions()?.customInstructions).toContain("硬底档关键事实");

        const audit = fs.readFileSync(path.join(dir, "governance", "audit.jsonl"), "utf8");
        expect(audit).toContain('"reason":"backstop"');
        expect(audit).toContain('"focus_source":"dynamic"');
      },
    );
    fs.rmSync(dir, { recursive: true, force: true });
  });

  test("AC4：起草返回后重评为非 compact → 弃草案并记录 reeval 审计", async () => {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), "coherd-gov-"));
    const cfg = { autoPercent: 60, minTokens: 0, dynamicFocus: true };
    fs.writeFileSync(path.join(dir, "governance.json"), JSON.stringify(cfg));

    const h = makeHarness("sess-dyn-reeval");
    (h.ctx as any).model = { id: "test-model" };
    (h.ctx as any).modelRegistry = {
      streamSimple: () => ({
        result: async () => {
          await new Promise((r) => setTimeout(r, 20));
          // 模拟起草期间用量骤降（例如外部清理），重评时不再需要压缩
          h.setUsage({ tokens: 10_000, contextWindow: 200_000, percent: 10 });
          return {
            content: [{ type: "text", text: "草案文本" }],
            stopReason: "stop",
          };
        },
      }),
    };

    coherdGovernance(h.pi as any);
    await withEnv(
      { COHERD_CONFIG_HOME: dir, COHERD_ROLE: "executor", HERDR_AGENT_NAME: undefined },
      async () => {
        await h.handlers.session_start({}, h.ctx);
        h.setUsage({ tokens: 130_000, contextWindow: 200_000, percent: 65 });
        await h.handlers.agent_settled({}, h.ctx);

        expect(h.compactCallsRef()).toBe(0);
        const audit = fs.readFileSync(path.join(dir, "governance", "audit.jsonl"), "utf8");
        expect(audit).toContain('"event":"draft_discarded"');
        expect(audit).toContain('"reason":"reeval"');
      },
    );
    fs.rmSync(dir, { recursive: true, force: true });
  });

  test("AC3：超输入预算时截断并在 compact_request 审计记录 truncated=true", async () => {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), "coherd-gov-"));
    const cfg = { autoPercent: 60, minTokens: 0, dynamicFocus: true };
    fs.writeFileSync(path.join(dir, "governance.json"), JSON.stringify(cfg));

    const h = makeHarness("sess-dyn-trunc");
    (h.ctx as any).model = { id: "test-model" };
    (h.ctx as any).modelRegistry = {
      streamSimple: () => ({
        result: async () => ({
          content: [{ type: "text", text: "截断输入的在途事实" }],
          stopReason: "stop",
        }),
      }),
    };
    // 构造超 40000 字符的历史消息
    const hugeMsg = "X".repeat(50000);
    (h.ctx as any).sessionManager.getEntries = () => [
      { id: "m-huge", message: { role: "user", content: hugeMsg } },
    ];

    coherdGovernance(h.pi as any);
    await withEnv(
      { COHERD_CONFIG_HOME: dir, COHERD_ROLE: "executor", HERDR_AGENT_NAME: undefined },
      async () => {
        await h.handlers.session_start({}, h.ctx);
        h.setUsage({ tokens: 130_000, contextWindow: 200_000, percent: 65 });
        await h.handlers.agent_settled({}, h.ctx);

        expect(h.compactCallsRef()).toBe(1);
        const audit = fs.readFileSync(path.join(dir, "governance", "audit.jsonl"), "utf8");
        expect(audit).toContain('"truncated":true');
        expect(audit).toContain('"focus_source":"dynamic"');
      },
    );
    fs.rmSync(dir, { recursive: true, force: true });
  });
});
