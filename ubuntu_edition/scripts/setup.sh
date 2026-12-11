#!/usr/bin/env bash
# Ubuntu 遥操版虚拟环境；不安装 ROS 2 系统包，也不下载模型/录音。
set -euo pipefail
cd "$(dirname "$0")/../.."

PYTHON="${PYTHON:-python3}"
if [ ! -x .venv-ubuntu/bin/python ]; then
  "$PYTHON" -m venv .venv-ubuntu
fi

. .venv-ubuntu/bin/activate
python -m pip install --upgrade pip
python -m pip install -r visual_language_agent/requirements.txt
python -m pip install -r ubuntu_edition/requirements-ubuntu.txt

echo
echo "已安装 Ubuntu 遥操版最小依赖。"
echo "ROS 2 与相机服务由系统提供，需先 source /opt/ros/<distro>/setup.bash 并构建 lite_vision_interfaces。"
echo "实时麦克风/ASR 可选：python -m pip install -r zhike/language/requirements-recording.txt"
echo "                      python -m pip install -r zhike/language/requirements-asr.txt"
echo "                      python -m zhike.language.asr --prepare"
echo "PhysBrain token 建议通过环境变量 PHYSBRAIN_MCP_TOKEN 提供，勿写入配置文件。"
