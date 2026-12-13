#!/usr/bin/env bash
# =============================================================================
# setup_linux.sh —— Ubuntu 上给纯视觉模块装依赖（只装视觉，不装 ROS）
# =============================================================================
# 做三件事：
#   1. 确认用的是系统 python3（conda 会毁掉 mediapipe 的 ABI）
#   2. 缺 pip 就先把 pip 装到 ~/.local（Ubuntu 24.04 默认不带 pip；不需要 sudo）
#   3. 把 numpy + Pillow + mediapipe 装进 <仓库根>/.pydeps-linux
#      （不写系统目录，不碰 --break-system-packages，卸载就是删这一个目录）
#
# 用法：
#   bash zhike/vision/setup_linux.sh              # 正常安装
#   bash zhike/vision/setup_linux.sh --check-only # 只跑体检，不装任何东西
#   MIRROR=https://pypi.org/simple bash zhike/vision/setup_linux.sh   # 换源
# =============================================================================
set -uo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PY=/usr/bin/python3
DEPS="$REPO/.pydeps-linux"
MIRROR="${MIRROR:-https://pypi.tuna.tsinghua.edu.cn/simple}"
MODEL_URL="https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task"
MODEL="$REPO/zhike/vision/models/hand_landmarker.task"

info() { printf '  %s\n' "$*"; }
step() { printf '\n== %s ==\n' "$*"; }
die()  { printf '✗ %s\n' "$*" >&2; exit 1; }

CHECK_ONLY=0
[[ "${1:-}" == "--check-only" ]] && CHECK_ONLY=1

step "0/4 环境确认"
[[ -x "$PY" ]] || die "找不到 $PY"
info "python : $($PY -V 2>&1)  ($PY)"
if command -v conda >/dev/null 2>&1 && [[ -n "${CONDA_PREFIX:-}" ]]; then
  info "⚠ 检测到 conda 已激活（$CONDA_PREFIX）。本脚本仍用系统 python，"
  info "  但你在终端里跑 menu_locator.py 时要确保 which python3 = /usr/bin/python3"
fi
info "仓库   : $REPO"
info "依赖目录: $DEPS"

step "1/4 检查 pip"
if "$PY" -m pip --version >/dev/null 2>&1; then
  info "pip 已就绪：$("$PY" -m pip --version 2>&1)"
else
  if (( CHECK_ONLY )); then
    info "pip 缺失（--check-only 不安装）"
  else
    info "系统 python 没有 pip（Ubuntu 24.04 默认如此），装到 ~/.local（不需要 sudo）"
    tmp="$(mktemp -d)"
    if command -v curl >/dev/null 2>&1; then
      curl -fsSL https://bootstrap.pypa.io/get-pip.py -o "$tmp/get-pip.py" \
        || die "下载 get-pip.py 失败（检查网络/代理）"
    elif command -v wget >/dev/null 2>&1; then
      wget -qO "$tmp/get-pip.py" https://bootstrap.pypa.io/get-pip.py \
        || die "下载 get-pip.py 失败（检查网络/代理）"
    else
      die "既没有 pip 也没有 curl/wget，装不了；先 sudo apt install -y curl python3-pip"
    fi
    "$PY" "$tmp/get-pip.py" --user --break-system-packages \
      || die "get-pip.py 执行失败"
    rm -rf "$tmp"
    "$PY" -m pip --version >/dev/null 2>&1 || die "pip 装完仍不可用"
    info "pip 已装好：$("$PY" -m pip --version 2>&1)"
  fi
fi

step "2/4 安装 numpy + Pillow + mediapipe → $DEPS"
if (( CHECK_ONLY )); then
  info "跳过安装"
else
  mkdir -p "$DEPS"
  "$PY" -m pip install --upgrade --target "$DEPS" \
    "numpy<2" "Pillow" "mediapipe>=0.10.14,<1.0" \
    -i "$MIRROR" --timeout 60 --retries 5 --break-system-packages \
    || die "pip 安装失败；可换源重试：MIRROR=https://pypi.org/simple bash $0"
  du -sh "$DEPS" 2>/dev/null | sed 's/^/  占用 /'
fi

step "3/4 手部模型 hand_landmarker.task"
if [[ -f "$MODEL" ]]; then
  info "已存在：$MODEL（$(stat -c%s "$MODEL" 2>/dev/null || echo "?") 字节）"
else
  if (( CHECK_ONLY )); then
    info "缺失（--check-only 不下载）"
  else
    info "缺失，开始下载 7.5 MB 模型（.gitignore 屏蔽了它，换机器必须重下）"
    mkdir -p "$(dirname "$MODEL")"
    if command -v curl >/dev/null 2>&1; then
      curl -fsSL "$MODEL_URL" -o "$MODEL" || die "模型下载失败"
    else
      wget -qO "$MODEL" "$MODEL_URL" || die "模型下载失败"
    fi
    size=$(stat -c%s "$MODEL")
    (( size > 5000000 )) || die "模型只有 $size 字节，明显不对（应为约 7.5 MB）"
    info "已下载：$size 字节"
  fi
fi

step "4/4 体检"
"$PY" "$REPO/zhike/vision/menu_locator.py" --check
