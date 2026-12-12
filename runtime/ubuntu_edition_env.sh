export PHYSBRAIN_MCP_TOKEN=group-9

# 无 sudo：从 runtime 解压的 deb 里加载 PortAudio（sounddevice/录音用）
_HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
_PA_LIB="$_HERE/.local-lib/usr/lib/x86_64-linux-gnu"
export LIBRARY_PATH="$_PA_LIB${LIBRARY_PATH:+:$LIBRARY_PATH}"
export LD_LIBRARY_PATH="$_PA_LIB${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
