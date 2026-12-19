#!/usr/bin/env bash
# coherd 单行总检查入口（门禁）: 全量 unittest + smoke + bun 扩展单测
#
#   bash tests/check.sh        # 任一失败非零退出
#   · 仓库根由脚本自身路径解析，不依赖 cwd
#   · smoke 自身隔离 HOME；不触真实 HOME / 真实 herdr
set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
cd "$ROOT" || exit 1

fail=0

echo "== [1/3] unittest (tests/) =="
if ! env PYTHONPATH=src "$ROOT/.venv/bin/python3" -m unittest discover -s tests -q; then
  fail=1
fi

echo "== [2/3] smoke (tests/smoke/run_smoke.sh) =="
if ! bash "$ROOT/tests/smoke/run_smoke.sh"; then
  fail=1
fi

echo "== [3/3] bun test extensions/ =="
BUN_BIN="bun"
if ! command -v "$BUN_BIN" >/dev/null 2>&1; then
  BUN_BIN="${HOME}/.bun/bin/bun"
fi
if ! "$BUN_BIN" test extensions/; then
  fail=1
fi

if [ "$fail" = 0 ]; then
  echo "CHECK ALL PASS"
else
  echo "CHECK FAILED"
fi
exit "$fail"
