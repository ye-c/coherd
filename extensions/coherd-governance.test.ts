/**
 * coherd-governance 纯逻辑单测（bun test）。
 * 一条约束一个用例：默认参数/覆盖、分档、下限、滞回、软档不压、硬底、停用、边界门、
 * 冷却、回顶只用新读数、熔断、每会话上限、激活判据、卡住判据、焦点模板、重载文本、审计路径。
 */

import { describe, expect, test } from "bun:test";
import {
  DEFAULT_CONFIG,
  FOCUS_TEMPLATE,
  RELOAD_TEXT,
  appendAudit,
  atomicWriteFile,
  renderReloadText,
  stateFileFor,
  autoThresholdPercent,
  configHome,
  evaluate,
  governancePaths,
  isSafeBoundary,
  newGovState,
  onCompactComplete,
  onNewReading,
  parseConfig,
  recordTurnProgress,
  reloadSendOptions,
  resolveActivation,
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
