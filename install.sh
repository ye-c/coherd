#!/usr/bin/env bash
# coherd 安装脚本
#   bin/coherd        → ~/.local/bin/coherd   (已有则备份为 coherd.bak, 覆盖式只留一份)
#   roles/CONTRACT.md + CONTRACT-simple.md + per-role → ~/.config/coherd/ (已有则各自备份, 只留一份 .bak)
#   不安装 agent CLI / relay backend —— 那是用户自己的事
set -euo pipefail

BIN_DIR="${HOME}/.local/bin"
HERE="$(cd "$(dirname "$0")" && pwd)"

die() {
  echo "install.sh: $*" >&2
  exit 1
}
info() { echo "install.sh: $*"; }

# 配置目标目录: COHERD_CONFIG_HOME 优先, 语义同 src/coherd/tracker.py ——
# 空串走缺省、开头 ~ / ~/ 展开为 $HOME; 差异: ~user 本脚本不展开(避免 eval 注入面), 缺省 ~/.config/coherd
_cfg="${COHERD_CONFIG_HOME:-}"
case "$_cfg" in
  "")    CFG_DIR="${HOME}/.config/coherd" ;;
  # 裸 '~' 展开成 $HOME 会把它当配置根, 后续 rm -rf $HOME/templates.bak 风险过高 → 直接拒装
  "~")   die "COHERD_CONFIG_HOME='~' 会以 \$HOME 为配置根, 拒绝安装; 请写具体子目录 (如 '~/cfg') 或留空用缺省" ;;
  "~/"*) CFG_DIR="$HOME/${_cfg#\~/}" ;;
  *)     CFG_DIR="$_cfg" ;;
esac
unset _cfg
info "配置目录: $CFG_DIR"

# ── 前置依赖检查 (硬阻断: 缺则 die + 安装指引, 不自动装不碰 brew) ──
command -v herdr >/dev/null || die "未找到 herdr — coherd 的运行时依赖。安装: brew install herdr (或见 herdr.dev); 配置见 docs/configuration.md"
command -v jq >/dev/null || die "未找到 jq — 安装: brew install jq / apt install jq; 配置见 docs/configuration.md"

# ── 安装 bin/coherd (symlink → repo; repo 更新即时反映, 免重跑) ──
[ -f "$HERE/bin/coherd" ] || die "缺失 $HERE/bin/coherd (请在 repo 内运行 install.sh)"
mkdir -p "$BIN_DIR"
# 迁移: 旧 cp 副本是普通文件(非 symlink) → 先备份保用户旧二进制, 再 ln
if [ -e "$BIN_DIR/coherd" ] && [ ! -L "$BIN_DIR/coherd" ]; then
  rm -f "$BIN_DIR/coherd.bak" # 覆盖式: 只保留最新一份, 不堆积时间戳备份
  cp "$BIN_DIR/coherd" "$BIN_DIR/coherd.bak"
  info "已备份原有 $BIN_DIR/coherd → coherd.bak"
fi
# target 用绝对路径(symlink 以 link 所在目录解析, 相对路径会断); 已是 symlink 直接重指不备份
ln -sf "$HERE/bin/coherd" "$BIN_DIR/coherd"
chmod +x "$HERE/bin/coherd" # 幂等: 确保 target 可执行(不 chmod symlink 本身)
info "已安装 $BIN_DIR/coherd → $HERE/bin/coherd (symlink)"

# ── 拷贝契约文件 (CONTRACT.md + CONTRACT-simple.md + per-role) ──
#   per-role 含三角色 (coordinator/executor/reviewer/libero/orchestrator) + 双角色简易模式 (led/dev/checker)
#   旧名 watcher.md 不再分发: 已装副本移为 watcher.md.bak 清理 (不留主文件)
ROLE_DOCS=("coordinator" "executor" "reviewer" "libero" "orchestrator" "led" "dev" "checker")
[ -f "$HERE/roles/CONTRACT.md" ] || die "缺失 $HERE/roles/CONTRACT.md"
mkdir -p "$CFG_DIR"
_install_doc() { # 文件名 → 装到 $CFG_DIR (已有则备份后覆盖; .bak 覆盖式只留一份)
  local f="$1"
  [ -f "$HERE/roles/$f" ] || die "缺失 $HERE/roles/$f"
  if [ -e "$CFG_DIR/$f" ]; then
    rm -f "$CFG_DIR/$f.bak" # 覆盖式: 只保留最新一份, 不堆积时间戳备份
    cp "$CFG_DIR/$f" "$CFG_DIR/$f.bak"
    info "已备份原有 $CFG_DIR/$f → $f.bak"
  fi
  cp "$HERE/roles/$f" "$CFG_DIR/$f"
  info "已安装 $CFG_DIR/$f"
}
_install_doc "CONTRACT.md"
_install_doc "CONTRACT-simple.md" # 双角色简易模式 (-s) 公共契约; 三角色模式不读它
_install_doc "tick.md" # 通用 tick 骨架（canonical 平铺单文件，非角色文档，不入 ROLE_DOCS）
for _rd in "${ROLE_DOCS[@]}"; do
  _install_doc "$_rd.md"
done
# 旧名清理: watcher.md 已升格 orchestrator.md, 已装旧副本移为 .bak (不留主文件)
if [ -e "$CFG_DIR/watcher.md" ]; then
  rm -f "$CFG_DIR/watcher.md.bak" # 覆盖式: 只保留最新一份
  mv "$CFG_DIR/watcher.md" "$CFG_DIR/watcher.md.bak"
  info "已清理旧角色文档 $CFG_DIR/watcher.md → watcher.md.bak"
fi
unset _rd _install_doc ROLE_DOCS
# 检测现网 watch-list v1 数据: 新 CLI 强制 v2 (不做 v1 双读) — 只打印迁移警告, 不自动改数据
for _wl in "$CFG_DIR"/watch/*/watch-list.json; do
  [ -f "$_wl" ] || continue
  if grep -Eq '"schema_version"[[:space:]]*:[[:space:]]*1([^0-9]|$)' "$_wl"; then
    info "警告: $_wl 仍为 schema_version 1 — 新 CLI 强制 v2 (不做 v1 双读); 运行 coherd watch-list migrate --file $_wl --owner-machine <本机短名> (先备份 .bak → 候选校验 → 原子替换; 步骤见 roles/orchestrator.md「校验与一次性迁移」节)"
  fi
done
unset _wl

# ── 安装工件模板 (roles/templates/ → $CFG_DIR/templates/) ──
#   整目录替换: 先清旧 .bak → 现目录 mv 为 .bak（移走后目标不存在, cp -R 才不会嵌一层）→ cp -R 源目录
if [ -d "$HERE/roles/templates" ]; then
  rm -rf "$CFG_DIR/templates.bak" # 覆盖式: 只保留最新一份
  if [ -e "$CFG_DIR/templates" ]; then
    mv "$CFG_DIR/templates" "$CFG_DIR/templates.bak"
    info "已备份原有 $CFG_DIR/templates → templates.bak"
  fi
  cp -R "$HERE/roles/templates" "$CFG_DIR/templates"
  info "已安装 $CFG_DIR/templates"
else
  info "无 roles/templates/, 跳过模板安装"
fi

# ── 安装 role skills 到共享目录 + Claude Code 软链 ──
#   源: skills/<name>/SKILL.md → ~/.agents/skills/<name>/(pi 等从此读)
#   Claude Code 读 ~/.claude/skills/<name> → 软链到上面的共享目录 (对等 herdr 做法)
AGENT_SKILLS="${HOME}/.agents/skills"
CLAUDE_SKILLS="${HOME}/.claude/skills"
if [ -d "$HERE/skills" ]; then
  mkdir -p "$AGENT_SKILLS" "$CLAUDE_SKILLS"
  for sk in "$HERE"/skills/*; do
    [ -f "$sk/SKILL.md" ] || continue
    name="$(basename "$sk")"
    # 已有真实文件(非 symlink)先备份, 再重指 (幂等)
    if [ -e "$CLAUDE_SKILLS/$name" ] && [ ! -L "$CLAUDE_SKILLS/$name" ]; then
      rm -f "$CLAUDE_SKILLS/$name.bak" # 覆盖式: 只保留最新一份, 不堆积时间戳备份
      mv "$CLAUDE_SKILLS/$name" "$CLAUDE_SKILLS/$name.bak"
      info "已备份原 $CLAUDE_SKILLS/$name → $name.bak"
    fi
    rm -rf "$AGENT_SKILLS/$name"
    cp -R "$sk" "$AGENT_SKILLS/$name"
    ln -sfn "../../.agents/skills/$name" "$CLAUDE_SKILLS/$name"
    info "已安装 skill $name → $AGENT_SKILLS/$name, 软链 $CLAUDE_SKILLS/$name"
  done
else
  info "无 skills/, 跳过 skill 安装"
fi

# ── 安装进程内自动治理扩展 (extensions/coherd-governance.ts → pi agent 扩展目录) ──
#   目标目录默认遵循 PI_CODING_AGENT_DIR (未设时 $HOME/.pi/agent); 行为/数值见 docs/governance.md
#   幂等: 目标已有非符号链接文件且内容不同 → 先备份 .bak (覆盖式只留一份) 再覆盖;
#   内容相同跳过(不留垃圾备份); 符号链接 → 替换为实文件
EXT_SRC="$HERE/extensions/coherd-governance.ts"
if [ -f "$EXT_SRC" ]; then
  EXT_DIR="${PI_CODING_AGENT_DIR:-$HOME/.pi/agent}/extensions"
  mkdir -p "$EXT_DIR"
  EXT_DST="$EXT_DIR/coherd-governance.ts"
  if [ -L "$EXT_DST" ]; then
    rm -f "$EXT_DST"
  elif [ -e "$EXT_DST" ] && ! cmp -s "$EXT_SRC" "$EXT_DST"; then
    rm -f "$EXT_DST.bak" # 覆盖式: 只保留最新一份, 不堆积时间戳备份
    cp "$EXT_DST" "$EXT_DST.bak"
    info "已备份原有 $EXT_DST → coherd-governance.ts.bak"
  fi
  if ! cmp -s "$EXT_SRC" "$EXT_DST" 2>/dev/null; then
    cp "$EXT_SRC" "$EXT_DST"
    info "已安装扩展 $EXT_DST"
  else
    info "扩展已是最新: $EXT_DST"
  fi
  unset EXT_DIR EXT_DST
else
  info "无 extensions/coherd-governance.ts, 跳过扩展安装"
fi
unset EXT_SRC

# ── 下一步 ──
cat <<'EOF'

下一步:
  1. 确认三个 agent CLI 可用 (herdr 内置识别 21 种, 见 docs/agents.md)
  2. 可选: 每个角色配置启动命令, 见 docs/configuration.md
     export COHERD_COORDINATOR_CMD=...   (或写 ~/.config/coherd/coherd.conf)
     export COHERD_EXECUTOR_CMD=...
     export COHERD_REVIEWER_CMD=...
     都未设置时, coordinator/reviewer 回退找 PATH 中的 pi, executor 回退 omp
  3. 起飞: coherd [REPO] [LABEL]
EOF

# ── 安装 Python task CLI（uv sync; 建 .venv + 装 deps + 项目, 参照 tallyman）──
# 锚 repo 根 ($HERE = install.sh 所在目录): 从任意 cwd 跑 install.sh, .venv 都建在 repo 根
# (bin/coherd task re-exec 依赖 $HERE_BIN/../.venv, 见 bin/coherd §0)
command -v uv >/dev/null || die "未找到 uv — coherd task CLI 依赖。安装: https://docs.astral.sh/uv/ (或 brew install uv)"
(cd "$HERE" && uv sync)
info "已 uv sync — .venv 就绪, coherd task CLI 可用了"
