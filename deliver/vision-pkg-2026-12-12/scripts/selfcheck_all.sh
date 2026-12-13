#!/usr/bin/env bash
# 一键跑完五个模块的自测。不需要相机、不需要任何图片、不需要机器人。
# 用途：证明"装完依赖后逻辑没坏"，也是对真机侧的验收手段。
set -uo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="${PYTHON:-/usr/bin/python3}"
V="$REPO/zhike/vision"

# 本地依赖目录（setup_linux.sh 会装到 .pydeps-linux；Windows 是 .pydeps）
DEPS="$REPO/.pydeps-linux"
[[ -d "$DEPS" ]] || DEPS="$REPO/.pydeps"
if [[ -d "$DEPS" ]]; then
  export PYTHONPATH="$DEPS${PYTHONPATH:+:$PYTHONPATH}"
else
  echo "✗ 找不到本地依赖目录（$REPO/.pydeps-linux）"
  echo "  先跑：bash zhike/vision/setup_linux.sh"
  exit 3
fi

echo "=================================================================="
echo " 视觉模块自测   仓库：$REPO"
echo " python：$PY  ($($PY -V 2>&1))"
echo "=================================================================="

# 依赖先行检查：缺了就直接说清楚
if ! "$PY" -c "import numpy, PIL" >/dev/null 2>&1; then
  echo
  echo "✗ 依赖没装（numpy / Pillow 缺失）"
  echo "  先跑：bash zhike/vision/setup_linux.sh"
  exit 3
fi

FAIL=0
run() {   # run <显示名> <命令...>
  local name="$1"; shift
  printf '\n----- %s -----\n' "$name"
  if "$@" 2>/dev/null | tail -n 3; then :; fi
  local rc=${PIPESTATUS[0]}
  if [[ $rc -ne 0 ]]; then
    echo "  ✗ $name 失败（退出码 $rc）"
    FAIL=$((FAIL + 1))
  fi
}

run "菜单卡判定 · 合成图自测"   "$PY" "$V/menu_locator.py" --selftest
run "放物区 slots"              "$PY" "$V/slots.py" --selfcheck
run "备货区 stock"              "$PY" "$V/stock.py" --selfcheck
run "手部关键点 hand_vis"       "$PY" "$V/hand_vis.py" --selfcheck
run "安全门 guard"              "$PY" "$V/guard.py" --selfcheck

echo
echo "=================================================================="
if [[ $FAIL -eq 0 ]]; then
  echo " ALL PASS"
  exit 0
else
  echo " ✗ $FAIL 个模块自测失败"
  exit 1
fi
