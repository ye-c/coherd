#!/usr/bin/env bash
# coherd 双角色 simple 模式端到端冒烟 T2–T12 (spec w5f-20261010141636 §5)
#
#   · fake herdr / fake sleep 前置 PATH → 不依赖真 herdr 与真 agent CLI, 可 CI
#   · HOME 指向临时目录 → 契约文档与 session 目录都落临时区, 不碰真实 ~/.config 与用户 session
#   · trap 清理 → 可重复跑不残留
#
# 用法: bash tests/smoke/run_smoke.sh      # 退出码 0 = T2–T7 全过
set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
BIN="$ROOT/bin/coherd"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/coherd-smoke.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT

export HOME="$WORK/home"                 # 隔离: 契约文档/conf/session 全在临时 HOME
export PATH="$HERE/bin:$PATH"            # fake herdr + fake sleep 前置
export COHERD_CONF=/dev/null             # 不吃用户 coherd.conf
export COHERD_COORDINATOR_CMD=coord-cli COHERD_EXECUTOR_CMD=exec-cli COHERD_REVIEWER_CMD=rev-cli
export COHERD_LED_CMD=led-cli COHERD_DEV_CMD=dev-cli
# 隔离: 不继承富主 herdr socket。否则 push.known_peers() 读到真实 agent 名单,
# T5 的合成名 (wsm5-dev) 会被前缀校验拒发。CI 无此变量, 只有 pane 内跑才会绊。
unset HERDR_SOCKET_PATH
mkdir -p "$HOME/.config/coherd" "$WORK/repo"
cp "$ROOT"/roles/*.md "$HOME/.config/coherd/"   # coherd 启动会检查契约文件存在

FAILED=0
ok() { printf '  ok   %s\n' "$1"; }
bad() { printf '  FAIL %s\n' "$1"; FAILED=1; }
eq() { # desc expected actual
  if [ "$2" = "$3" ]; then ok "$1"; else bad "$1 — expected [$2] got [$3]"; fi
}
contains() { # desc needle file
  if [ -f "$3" ] && grep -qF -- "$2" "$3"; then ok "$1"; else bad "$1 — [$2] 未出现在 $3"; fi
}
cnt() { cat "$2" 2>/dev/null || echo 0; }
state() { # 每个 case 一个干净 state 目录 (同一 case 内多次启动共用)
  export COHERD_SMOKE_STATE="$WORK/st-$1"
  mkdir -p "$COHERD_SMOKE_STATE"
}
run_coherd() { # tag arg... — 退出码非 0 由调用方判
  local tag="$1"; shift
  "$BIN" "$@" >"$COHERD_SMOKE_STATE/out-$tag" 2>&1
}
slug_of() { printf 'w%s' "$1"; }   # label → agent 名前缀 (ws id = w<LABEL 大写>, slug = 小写)

case_t2() {
  printf '\n== T2: coherd -s 起 2 tab (1 led / 2 dev) + 2 agent + brief 送达锚\n'
  state t2; local st="$COHERD_SMOKE_STATE" sess
  run_coherd t2 -s "$WORK/repo" sm1 || { bad "coherd -s 退出非 0: $(cat "$st/out-t2")"; return; }

  eq "pane run 恰好 2 条" "2" "$(wc -l <"$st/runs" | tr -d ' ')"
  eq "tab create 恰好 1 次 (led tab + dev tab)" "1" "$(cnt x "$st/tabcnt")"
  eq "split 恰好 0 次 (simple 恒 tabs)" "0" "$(cnt x "$st/splitcnt")"
  eq "led 占 root pane (tab#1)" "pane-root-1|led-cli" "$(grep -F -- 'led-cli' "$st/runs")"
  eq "dev 占 tab pane (tab#2)" "pane-tab-1|dev-cli" "$(grep -F -- 'dev-cli' "$st/runs")"
  eq "rename → wsm1-led" "pane-root-1|wsm1-led" "$(grep -F -- '|wsm1-led' "$st/renames")"
  eq "rename → wsm1-dev" "pane-tab-1|wsm1-dev" "$(grep -F -- '|wsm1-dev' "$st/renames")"
  eq "simple 启动无 checker rename (默认离线)" "0" "$(grep -cF -- '|wsm1-checker' "$st/renames" || true)"
  eq "simple 启动无 checker agent 启动" "0" "$(grep -cF -- 'checker' "$st/runs" || true)"

  # 送达锚: prompt 点名 dev + 全 kind 先 Enter 提交, 再验 seq 较基线变化 (不用 agent_status != blocked)
  # herdr 升级后 agent prompt 对全 kind 只 paste 不提交, seq 在文本到达即涨(非消费); 需 Enter 后重读确认。
  eq "dev prompt 恰好送达 1 次" "1" "$(grep -cF -- 'agent prompt wsm1-dev' "$st/herdr.log")"
  eq "dev seq 基线=1 → 消费后=2" "1 2" \
    "$(awk -F'|' '$1=="wsm1-dev"{print $2}' "$st/seqs" | sort -u | tr '\n' ' ' | sed 's/ $//')"
  contains "dev brief 点名自身 agent 名" "agent 名 wsm1-dev" "$st/brief_wsm1-dev"
  contains "dev brief 指 CONTRACT-simple.md" "CONTRACT-simple.md" "$st/brief_wsm1-dev"
  contains "dev brief 指 dev.md" "dev.md" "$st/brief_wsm1-dev"
  contains "dev brief 单 standby 指令 (指向 led)" 'coherd notify wsm1-led "standby"' "$st/brief_wsm1-dev"
  # 启动段白名单 + 两条硬约束: 实测"非 intercom"表述仍会双发, "用 bash 执行"仍会丢 background
  contains "dev brief 启动白名单" "其余一律不做" "$st/brief_wsm1-dev"
  contains "dev brief 只用 bash 不用 intercom" "只用 bash(不用 intercom)" "$st/brief_wsm1-dev"
  contains "dev brief 前台不用 background" "前台跑(不用 background)" "$st/brief_wsm1-dev"
  contains "led brief 指 led.md" "led.md" "$st/brief_wsm1-led"
  sess="$(ls -d "$HOME"/.config/coherd/sessions/wsm1-* 2>/dev/null | head -1)"
  if [ -d "$sess/tmp" ]; then ok "session tmp 子目录已建"; else bad "session tmp 子目录缺失: $sess/tmp"; fi
  contains "dev brief 注入 session tmp 路径" "临时目录: $sess/tmp" "$st/brief_wsm1-dev"
  # 入站 standby 是独立回合: 仅"被动接收不回执"五字不够, 必须有终止动作(实测 weak 模型会广播回一条)
  contains "led brief 入站 standby 给终止动作" "直接结束本回合" "$st/brief_wsm1-led"
}

case_t3() {
  printf '\n== T3: 同 label 重复启动 → focus 不重建; init → 先 close 再重建\n'
  state t3; local st="$COHERD_SMOKE_STATE"
  run_coherd t3a -s "$WORK/repo" sm3 || { bad "首次启动非 0: $(cat "$st/out-t3a")"; return; }
  eq "首次: create 1 次" "1" "$(cnt x "$st/createcnt")"

  local f0; f0="$(cnt x "$st/focuscnt")"
  run_coherd t3b -s "$WORK/repo" sm3 || { bad "重复启动非 0: $(cat "$st/out-t3b")"; return; }
  eq "重复: create 仍 1 次 (未重建)" "1" "$(cnt x "$st/createcnt")"
  eq "重复: 该轮 focus 1 次" "1" "$(( $(cnt x "$st/focuscnt") - f0 ))"
  eq "重复: 未再 pane run" "2" "$(wc -l <"$st/runs" | tr -d ' ')"
  contains "重复: 提示已存在并聚焦" "已存在" "$st/out-t3b"

  run_coherd t3c -s init "$WORK/repo" sm3 || { bad "init 非 0: $(cat "$st/out-t3c")"; return; }
  eq "init: 先 close 1 次" "1" "$(cnt x "$st/closecnt")"
  eq "init: create 2 次 (重建)" "2" "$(cnt x "$st/createcnt")"
}

case_t4() {
  printf '\n== T4: 三角色默认路径回归 + simple 无 coordinator/reviewer 残留 + 跨 label 不串\n'
  state t4tri; local st="$COHERD_SMOKE_STATE"
  run_coherd tri "$WORK/repo" tri1 || { bad "三角色启动非 0: $(cat "$st/out-tri")"; return; }
  eq "三角色: 3 pane run" "3" "$(wc -l <"$st/runs" | tr -d ' ')"
  eq "三角色: 2 split (横屏)" "2" "$(cnt x "$st/splitcnt")"
  eq "三角色: coordinator 下 pane" "pane-split-1|coord-cli" "$(grep -F -- 'coord-cli' "$st/runs")"
  eq "三角色: executor 右上 pane" "pane-split-2|exec-cli" "$(grep -F -- 'exec-cli' "$st/runs")"
  eq "三角色: reviewer root pane" "pane-root-1|rev-cli" "$(grep -F -- 'rev-cli' "$st/runs")"
  eq "三角色: renames 3 条" "3" "$(wc -l <"$st/renames" | tr -d ' ')"
  contains "三角色 brief 指 CONTRACT.md" "CONTRACT.md" "$st/brief_wtri1-coordinator"
  eq "三角色 brief 不含 CONTRACT-simple" "0" "$(grep -cF -- 'CONTRACT-simple' "$st/brief_wtri1-coordinator")"
  contains "三角色 brief 回执指 §7 D10" "CONTRACT §7 D10" "$st/brief_wtri1-coordinator"
  contains "三角色 coordinator brief 入站 standby 给终止动作" "直接结束本回合" "$st/brief_wtri1-coordinator"
  eq "跨 label: tri1 rename 全用自身 ws slug" "0" "$(awk -F'|' '{print $2}' "$st/renames" | grep -cv '^wtri1-')"

  state t4sim; st="$COHERD_SMOKE_STATE"
  run_coherd sim -s "$WORK/repo" sim1 || { bad "simple 启动非 0: $(cat "$st/out-sim")"; return; }
  eq "simple: 2 pane run (共 3 pane 不变)" "2" "$(wc -l <"$st/runs" | tr -d ' ')"
  eq "simple: 恒 tabs (tabcnt=1 splitcnt=0)" "1 0" "$(cnt x "$st/tabcnt") $(cnt x "$st/splitcnt")"
  eq "simple: renames 2 条" "2" "$(wc -l <"$st/renames" | tr -d ' ')"
  eq "simple: 无 coordinator 残留" "0" "$(grep -cF -- 'coordinator' "$st/renames")"
  eq "simple: 无 reviewer 残留" "0" "$(grep -cF -- 'reviewer' "$st/renames")"
  eq "跨 label: sim1 rename 全用自身 ws slug" "0" "$(awk -F'|' '{print $2}' "$st/renames" | grep -cv '^wsim1-')"
}

case_t5() {
  printf '\n== T5: simple 集群内 led → dev 送达 (标记注入)\n'
  state t5; local st="$COHERD_SMOKE_STATE"
  if [ ! -x "$ROOT/.venv/bin/coherd" ]; then
    bad "T5 需要 $ROOT/.venv/bin/coherd (coherd notify CLI) — 先跑 ./install.sh"
    return
  fi
  run_coherd t5s -s "$WORK/repo" sm5 || { bad "启动 simple 集群非 0: $(cat "$st/out-t5s")"; return; }

  HERDR_WORKSPACE_ID=wSM5 COHERD_ROLE=led "$BIN" notify wsm5-dev "test" \
    >"$st/notify1" 2>&1 || bad "led notify dev 退出非 0: $(cat "$st/notify1")"
  eq "led→dev 送达文本带发送方标记" "wsm5-dev|[led|notify]: test" "$(tail -1 "$st/prompts")"

  # dev 作为发送方时标记为 [dev|notify]: (标记 = 发送方 role; DoD 字面 '[dev|notify]' 只在此方向成立)
  HERDR_WORKSPACE_ID=wSM5 COHERD_ROLE=dev "$BIN" notify wsm5-led "test2" \
    >"$st/notify2" 2>&1 || bad "dev notify led 退出非 0: $(cat "$st/notify2")"
  eq "dev→led 送达文本带 [dev|notify] 标记" "wsm5-led|[dev|notify]: test2" "$(tail -1 "$st/prompts")"
}

case_t6() {
  printf '\n== T6: -s 恒两 tab / -s -t 冗余等价 / -s -p 忽略并告警\n'
  state t6a; local st="$COHERD_SMOKE_STATE"
  run_coherd a -s "$WORK/repo" sm6 || { bad "-s 非 0: $(cat "$st/out-a")"; return; }
  eq "-s: tabs=1 splits=0" "1 0" "$(cnt x "$st/tabcnt") $(cnt x "$st/splitcnt")"
  eq "-s: dev 在 tab pane" "1" "$(grep -cF -- 'pane-tab-1|dev-cli' "$st/runs")"

  state t6b; st="$COHERD_SMOKE_STATE"
  run_coherd b -s -t "$WORK/repo" sm7 || { bad "-s -t 非 0: $(cat "$st/out-b")"; return; }
  eq "-s -t: splits=0 tabs=1" "0 1" "$(cnt x "$st/splitcnt") $(cnt x "$st/tabcnt")"
  eq "-s -t: pane run 仍 2 (两 tab 各一)" "2" "$(wc -l <"$st/runs" | tr -d ' ')"
  eq "-s -t: dev 在 tab pane" "1" "$(grep -cF -- 'pane-tab-1|dev-cli' "$st/runs")"

  state t6c; st="$COHERD_SMOKE_STATE"
  run_coherd c -s -p "$WORK/repo" sm8 || { bad "-s -p 非 0: $(cat "$st/out-c")"; return; }
  contains "-s -p: 告警已忽略" "-p 无意义" "$st/out-c"
  eq "-s -p: 仍走 tabs (tabs=1 splits=0)" "1 0" "$(cnt x "$st/tabcnt") $(cnt x "$st/splitcnt")"
}

case_t7() {
  printf '\n== T7: --agent 按角色覆盖启动命令 (per-run, 优先于 COHERD_*_CMD) + 非法输入早退\n'
  state t7a; local st="$COHERD_SMOKE_STATE"
  run_coherd a -s --agent led=codex-x,dev=opencode-y "$WORK/repo" sm11 \
    || { bad "--agent 启动非 0: $(cat "$st/out-a")"; return; }
  eq "simple: led 命令被覆盖" "pane-root-1|codex-x" "$(grep -F -- 'codex-x' "$st/runs")"
  eq "simple: dev 命令被覆盖" "pane-tab-1|opencode-y" "$(grep -F -- 'opencode-y' "$st/runs")"
  eq "simple: env 的 COHERD_LED_CMD 未生效" "0" "$(grep -cF -- 'led-cli' "$st/runs")"
  eq "simple: rename 不受影响 (仍按 ws slug)" "2" "$(wc -l <"$st/renames" | tr -d ' ')"

  state t7b; st="$COHERD_SMOKE_STATE"    # 三角色: 只覆盖 executor, 其余仍走 env
  run_coherd b --agent executor=codex-z "$WORK/repo" sm12 \
    || { bad "--agent 三角色启动非 0: $(cat "$st/out-b")"; return; }
  eq "三角色: 指定 executor 被覆盖" "pane-split-2|codex-z" "$(grep -F -- 'codex-z' "$st/runs")"
  eq "三角色: 未指定的 coordinator 保持 env 值" "pane-split-1|coord-cli" "$(grep -F -- 'coord-cli' "$st/runs")"
  eq "三角色: 未指定的 reviewer 保持 env 值" "pane-root-1|rev-cli" "$(grep -F -- 'rev-cli' "$st/runs")"

  # 非法输入一律早退且不建集群 (校验在 herdr server/布局之前)
  # tag 用显式序号: arg 归一化会撞名 (led 与 led= 都成 bad-led), 撞名 → 共用 state 目录/输出文件, 隔离被打破
  local i=0 case_spec arg needle tag
  for case_spec in "leed=codex-x|未知角色" "led|缺 '='" "led=|缺命令"; do
    i=$((i+1)); tag="bad-$i"
    arg="${case_spec%%|*}"; needle="${case_spec##*|}"
    state "t7-$tag"; st="$COHERD_SMOKE_STATE"
    if run_coherd "$tag" -s --agent "$arg" "$WORK/repo" sm13; then
      bad "--agent '$arg' 应报错退出"
    else
      ok "--agent '$arg' 报错退出 (exit≠0)"
    fi
    contains "--agent '$arg' 报错含 '$needle'" "$needle" "$st/out-$tag"
    eq "--agent '$arg': 未 pane run (未建集群)" "0" "$(cnt x "$st/runs")"
  done
}

case_t8() { # 多执行者 -e 3 全链路
  state t8; local st="$COHERD_SMOKE_STATE"
  run_coherd e3 -e 3 "$WORK/repo" sm21 \
    || { bad "-e 3 启动非 0: $(cat "$st/out-e3")"; return; }
  eq "-e 3: tab create 恰好 6 次 (rev + 3 exec + libero + orchestrator)" "6" "$(cnt x "$st/tabcnt")"
  eq "-e 3: pane run 恰好 5 条 (coord + rev + 3 exec)" "5" "$(wc -l <"$st/runs" | tr -d ' ')"
  eq "-e 3: renames 恰好 5 条" "5" "$(wc -l <"$st/renames" | tr -d ' ')"
  eq "-e 3: rename 含 coord" "1" "$(grep -cF -- '|wsm21-coordinator' "$st/renames")"
  eq "-e 3: rename 含 rev" "1" "$(grep -cF -- '|wsm21-reviewer' "$st/renames")"
  eq "-e 3: rename 含 exec-1" "1" "$(grep -cF -- '|wsm21-executor-1' "$st/renames")"
  eq "-e 3: rename 含 exec-2" "1" "$(grep -cF -- '|wsm21-executor-2' "$st/renames")"
  eq "-e 3: rename 含 exec-3" "1" "$(grep -cF -- '|wsm21-executor-3' "$st/renames")"
  eq "-e 3: tab rename 含 coord" "coord|tab-1" "$(cat "$st/tab_renames")"
  eq "-e 3: tab 标签顺序" "rev|pane-tab-1
exec-1|pane-tab-2
exec-2|pane-tab-3
exec-3|pane-tab-4
libero|pane-tab-5
orchestrator|pane-tab-6" "$(cat "$st/tab_labels")"
  # brief 指路: 角色恒 executor, 名字带序号
  contains "-e 3: exec-1 brief 角色未被污染" "你是 executor · agent 名 wsm21-executor-1" "$st/brief_wsm21-executor-1"
  contains "-e 3: exec-2 brief 角色未被污染" "你是 executor · agent 名 wsm21-executor-2" "$st/brief_wsm21-executor-2"
  contains "-e 3: exec-3 brief 角色未被污染" "你是 executor · agent 名 wsm21-executor-3" "$st/brief_wsm21-executor-3"
  contains "-e 3: standby 指向 coordinator" "coherd notify wsm21-coordinator \"standby\"" "$st/brief_wsm21-executor-2"
  contains "-e 3: standby 前台不用 background" "前台跑(不用 background)" "$st/brief_wsm21-executor-2"
}

case_t9() { # -e 1 与不带参数等价
  state t9; local st="$COHERD_SMOKE_STATE"
  run_coherd e1 -e 1 "$WORK/repo" sm22 \
    || { bad "-e 1 启动非 0: $(cat "$st/out-e1")"; return; }
  eq "-e 1: 走默认横屏 splits=2" "2" "$(cnt x "$st/splitcnt")"
  eq "-e 1: tab create 为 0" "0" "$(cnt x "$st/tabcnt")"
  eq "-e 1: pane run 恰好 3 条" "3" "$(wc -l <"$st/runs" | tr -d ' ')"
  eq "-e 1: renames 恰好 3 条" "3" "$(wc -l <"$st/renames" | tr -d ' ')"
  eq "-e 1: executor 名无序号后缀" "1" "$(grep -cF -- '|wsm22-executor' "$st/renames")"
}

case_t10() { # 参数非法早退且工作区计数不增
  local i=0 case_spec arg needle tag
  for case_spec in "0|超出范围" "9|超出范围" "x|参数非法"; do
    i=$((i+1)); tag="bad-e-$i"
    arg="${case_spec%%|*}"; needle="${case_spec##*|}"
    state "t10-$tag"; local st="$COHERD_SMOKE_STATE"
    if run_coherd "$tag" -e "$arg" "$WORK/repo" sm23; then
      bad "-e '$arg' 应报错退出"
    else
      ok "-e '$arg' 报错退出 (exit≠0)"
    fi
    contains "-e '$arg' 报错含 '$needle'" "$needle" "$st/out-$tag"
    eq "-e '$arg': 未 create workspace" "0" "$(cnt x "$st/createcnt")"
  done

  # -e 3 -s 冲突早退
  state "t10-conflict"; local st="$COHERD_SMOKE_STATE"
  if run_coherd conflict -s -e 3 "$WORK/repo" sm24; then
    bad "-s -e 3 应报错退出"
  else
    ok "-s -e 3 报错退出 (exit≠0)"
  fi
  contains "-s -e 3 报错含互斥提示" "不支持多执行者" "$st/out-conflict"
  eq "-s -e 3: 未 create workspace" "0" "$(cnt x "$st/createcnt")"
}

case_t11() { # 前导零参数 (如 -e 08) 归一为十进制正常启动
  state t11; local st="$COHERD_SMOKE_STATE"
  run_coherd e08 -e 08 "$WORK/repo" sm25 \
    || { bad "-e 08 启动非 0: $(cat "$st/out-e08")"; return; }
  eq "-e 08: 启动 8 个 executor (共 10 agent)" "10" "$(wc -l <"$st/renames" | tr -d ' ')"
}

case_t12() { # 测试树类名直扫入口（不依赖 unittest 收集，故守护文件自身被遮蔽也能拦住）
  printf '\n== T12: 测试树顶层类名唯一性直扫\n'
  state t12; local st="$COHERD_SMOKE_STATE"
  local out="$st/out-scan"
  if python3 "$ROOT/tests/test_no_shadowed_classes.py" >"$out" 2>&1; then
    ok "直扫入口 exit 0（无重名顶层类）"
  else
    bad "直扫入口 exit ≠0: $(cat "$out")"
  fi
  eq "直扫输出无 duplicate 行" "0" "$(grep -cF -- 'duplicate top-level class' "$out")"
}

case_t13() { # -f/--full 全开模式 (AC9 / AC13)
  printf '\n== T13: -f/--full 全开装配 + 双契约分流 + 辅助空 tab\n'
  state t13a; local st="$COHERD_SMOKE_STATE" sess
  run_coherd full1 -f "$WORK/repo" full1 \
    || { bad "coherd -f 启动非 0: $(cat "$st/out-full1")"; return; }
  eq "-f: tab create 6 次 (rev/exec/led/dev/libero/orchestrator)" "6" "$(cnt x "$st/tabcnt")"
  eq "-f: pane run 5 条 (coord/rev/exec/led/dev)" "5" "$(wc -l <"$st/runs" | tr -d ' ')"
  eq "-f: renames 5 条" "5" "$(wc -l <"$st/renames" | tr -d ' ')"
  eq "-f: tab 标签顺序" "rev|pane-tab-1
exec|pane-tab-2
led|pane-tab-3
dev|pane-tab-4
libero|pane-tab-5
orchestrator|pane-tab-6" "$(cat "$st/tab_labels")"
  eq "-f: agent 名无 line 段" "5" "$(awk -F'|' '{print $2}' "$st/renames" | grep -cE '^wfull1-(coordinator|reviewer|executor|led|dev)$')"
  eq "-f: 辅助角色不 spawn" "0" "$(grep -cE 'libero-cli|orchestrator-cli' "$st/runs" || true)"
  contains "-f: coord brief 指 CONTRACT.md" "CONTRACT.md" "$st/brief_wfull1-coordinator"
  contains "-f: coord brief 回执 §7 D10" "CONTRACT §7 D10" "$st/brief_wfull1-coordinator"
  eq "-f: coord brief 不含 CONTRACT-simple" "0" "$(grep -cF -- 'CONTRACT-simple' "$st/brief_wfull1-coordinator")"
  contains "-f: executor brief 指 CONTRACT.md" "CONTRACT.md" "$st/brief_wfull1-executor"
  contains "-f: reviewer brief 回执 §7 D10" "CONTRACT §7 D10" "$st/brief_wfull1-reviewer"
  contains "-f: led brief 指 CONTRACT-simple.md" "CONTRACT-simple.md" "$st/brief_wfull1-led"
  contains "-f: led brief 回执 CONTRACT-simple §2" "CONTRACT-simple §2" "$st/brief_wfull1-led"
  contains "-f: dev brief 指 CONTRACT-simple.md" "CONTRACT-simple.md" "$st/brief_wfull1-dev"
  contains "-f: dev brief standby 指向 led" 'coherd notify wfull1-led "standby"' "$st/brief_wfull1-dev"
  contains "-f: executor brief standby 指向 coord" 'coherd notify wfull1-coordinator "standby"' "$st/brief_wfull1-executor"
  sess="$(ls -d "$HOME"/.config/coherd/sessions/wfull1-* 2>/dev/null | head -1)"
  eq "-f: 共用单一 session 目录" "1" "$(ls -d "$HOME"/.config/coherd/sessions/wfull1-* 2>/dev/null | wc -l | tr -d ' ')"
  contains "-f: brief 指向共用 session" "session $sess" "$st/brief_wfull1-coordinator"
  contains "-f: dev brief 指向同一 session" "session $sess" "$st/brief_wfull1-dev"

  state t13b; st="$COHERD_SMOKE_STATE"
  run_coherd full2 -f -e 2 "$WORK/repo" full2 \
    || { bad "coherd -f -e 2 启动非 0: $(cat "$st/out-full2")"; return; }
  eq "-f -e 2: tab create 7 次" "7" "$(cnt x "$st/tabcnt")"
  eq "-f -e 2: pane run 6 条" "6" "$(wc -l <"$st/runs" | tr -d ' ')"
  eq "-f -e 2: renames 6 条" "6" "$(wc -l <"$st/renames" | tr -d ' ')"
  eq "-f -e 2: exec-1/exec-2 命名" "2" "$(grep -cE '\|wfull2-executor-[12]$' "$st/renames")"

  state t13c; st="$COHERD_SMOKE_STATE"
  run_coherd conflict -f -s "$WORK/repo" full3 && bad "-f -s 应报错退出" || ok "-f -s 报错退出 (exit≠0)"
  contains "-f -s: 报错含互斥提示" "互斥" "$st/out-conflict"
  eq "-f -s: 未 create workspace" "0" "$(cnt x "$st/createcnt")"

  # 缺任一契约文件时 fail-closed (不建 workspace)
  state t13d; st="$COHERD_SMOKE_STATE"
  mv "$HOME/.config/coherd/CONTRACT-simple.md" "$HOME/.config/coherd/CONTRACT-simple.md.hold"
  run_coherd missing -f "$WORK/repo" full4 && bad "-f 缺 CONTRACT-simple 应报错" || ok "-f 缺 CONTRACT-simple 报错退出"
  contains "-f 缺契约报错点名文件" "CONTRACT-simple.md" "$st/out-missing"
  eq "-f 缺契约: 未 create workspace" "0" "$(cnt x "$st/createcnt")"
  mv "$HOME/.config/coherd/CONTRACT-simple.md.hold" "$HOME/.config/coherd/CONTRACT-simple.md"
}

case_t14() { # --auto 全自主模式: 8 槽位 + 口令注入
  printf '\n== T14: --auto 全自主（8 槽位 + 辅助角色拉起 + 口令注入）\n'
  state t14a; local st="$COHERD_SMOKE_STATE" sess
  run_coherd auto1 --auto "$WORK/repo" auto1 \
    || { bad "coherd --auto 启动非 0: $(cat "$st/out-auto1")"; return; }
  eq "--auto: tab create 7 次 (rev/exec/led/dev/libero/orchestrator/checker)" "7" "$(cnt x "$st/tabcnt")"
  eq "--auto: pane run 8 条 (含 libero/orchestrator/checker)" "8" "$(wc -l <"$st/runs" | tr -d ' ')"
  eq "--auto: renames 8 条" "8" "$(wc -l <"$st/renames" | tr -d ' ')"
  eq "--auto: 八个槽位名齐备" "8" "$(awk -F'|' '{print $2}' "$st/renames" \
    | grep -cE '^wauto1-(coordinator|executor|reviewer|led|dev|libero|orchestrator|checker)$')"
  eq "--auto: 辅助角色确实 spawn (3 个辅助 tab pane 均 pane run)" "3" \
    "$(grep -cE '^pane-tab-(5|6|7)\|' "$st/runs" || true)"
  contains "--auto: libero brief 指 libero.md" "libero.md" "$st/brief_wauto1-libero"
  contains "--auto: orchestrator brief 指 orchestrator.md" "orchestrator.md" "$st/brief_wauto1-orchestrator"
  contains "--auto: checker brief 指 checker.md" "checker.md" "$st/brief_wauto1-checker"
  contains "--auto: checker brief 指 CONTRACT-simple.md" "CONTRACT-simple.md" "$st/brief_wauto1-checker"
  contains "--auto: checker brief standby 指向 led" 'coherd notify wauto1-led "standby"' "$st/brief_wauto1-checker"
  contains "--auto: coord brief 注入口令" "--auto 显式授出自主运行口令" "$st/brief_wauto1-coordinator"
  contains "--auto: led brief 注入口令" "--auto 显式授出自主运行口令" "$st/brief_wauto1-led"
  contains "--auto: orch brief 口令直达" "口令直达本角色" "$st/brief_wauto1-orchestrator"
  contains "--auto: 保留 tick 需用户侧定时器提醒" "tick 仍需你侧定时器" "$st/out-auto1"
  eq "--auto: 无 brief 含字面 \\n (真换行)" "0" "$(grep -lF -- '\n' "$st"/brief_wauto1-* 2>/dev/null | wc -l | tr -d ' ')"
  eq "--auto: libero brief 无 standby 指令" "0" "$(grep -cF -- 'notify wauto1-led "standby"' "$st/brief_wauto1-libero" || true)"
  sess="$(ls -d "$HOME"/.config/coherd/sessions/wauto1-* 2>/dev/null | head -1)"
  contains "--auto: orchestrator brief 指向同一 session" "session $sess" "$st/brief_wauto1-orchestrator"

  state t14b; st="$COHERD_SMOKE_STATE"
  run_coherd auto2 --auto -e 2 "$WORK/repo" auto2 \
    || { bad "coherd --auto -e 2 启动非 0: $(cat "$st/out-auto2")"; return; }
  eq "--auto -e 2: pane run 9 条" "9" "$(wc -l <"$st/runs" | tr -d ' ')"
  eq "--auto -e 2: exec-1/exec-2 命名" "2" "$(grep -cE '\|wauto2-executor-[12]$' "$st/renames")"

  state t14c; st="$COHERD_SMOKE_STATE"
  run_coherd autoc -s --auto "$WORK/repo" auto3 && bad "--auto -s 应报错退出" || ok "--auto -s 报错退出 (exit≠0)"
  contains "--auto -s: 报错含互斥提示" "互斥" "$st/out-autoc"
  eq "--auto -s: 未 create workspace" "0" "$(cnt x "$st/createcnt")"

  # 辅助角色降级: 启动失败(fail-cli) / 卡 blocked(blk-cli) → 只 WARN 跳过, 核心槽位照常起、brief 不发已降级槽位
  state t14d; st="$COHERD_SMOKE_STATE"
  COHERD_DETECT_TIMEOUT=4 run_coherd auto4 --auto --agent libero=fail-cli,checker=blk-cli "$WORK/repo" auto4 \
    || bad "--auto 辅助降级场景退出非 0: $(tail -3 "$st/out-auto4")"
  contains "--auto 降级: libero 启动失败只 WARN" "辅助角色 wauto4-libero 启动失败" "$st/out-auto4"
  contains "--auto 降级: checker blocked 只 WARN" "辅助角色 wauto4-checker 卡在 blocked" "$st/out-auto4"
  contains "--auto 降级: 提示不阻塞核心 loop" "不阻塞核心 loop" "$st/out-auto4"
  eq "--auto 降级: renames 6 条 (无 libero/checker)" "6" "$(wc -l <"$st/renames" | tr -d ' ')"
  eq "--auto 降级: 无 libero rename" "0" "$(grep -cF -- '|wauto4-libero' "$st/renames" || true)"
  eq "--auto 降级: libero 未收到 brief" "0" "$(ls "$st"/brief_wauto4-libero 2>/dev/null | wc -l | tr -d ' ')"
  eq "--auto 降级: checker 未收到 brief" "0" "$(ls "$st"/brief_wauto4-checker 2>/dev/null | wc -l | tr -d ' ')"
  contains "--auto 降级: orchestrator 照常收 brief" "orchestrator.md" "$st/brief_wauto4-orchestrator"
  contains "--auto 降级: 跳过已降级槽位的 brief" "brief 跳过已降级的辅助角色: wauto4-libero" "$st/out-auto4"
  eq "--auto 降级: 无「疑似未消费」误报" "0" "$(grep -cF -- '疑似未消费' "$st/out-auto4" || true)"
}

printf 'coherd simple 模式冒烟 T2–T14 (fake herdr, HOME 隔离, work=%s)\n' "$WORK"
case_t2
case_t3
case_t4
case_t5
case_t6
case_t7
case_t8
case_t9
case_t10
case_t11
case_t12
case_t13
case_t14

if [ "$FAILED" = 0 ]; then
  printf '\nALL PASS (T2–T14)\n'
else
  printf '\nFAILED — 见上方 FAIL 行\n'
fi
exit "$FAILED"