#!/bin/bash
# 腕部相机守护：USB 重新枚举后按 by-path 自动重开 usb_cam。
# 启动前等枚举稳定（节点目标不变且 v4l2 能打开），短命进程退避，避免掉线抖动风暴。
source /home/txc/lite-community/tools/env.sh

PARAMS=/home/txc/lite-community/lite_ws/install/usb_cam/share/usb_cam/config/params_agent.yaml

device_ready() {
  local bypath=$1 t1 t2
  [ -e "$bypath" ] || return 1
  t1=$(readlink -f "$bypath" 2>/dev/null) || return 1
  [ -n "$t1" ] && [ -e "$t1" ] || return 1
  sleep 1
  t2=$(readlink -f "$bypath" 2>/dev/null) || return 1
  [ "$t1" = "$t2" ] || return 1
  timeout 3 v4l2-ctl -d "$t2" --list-formats >/dev/null 2>&1
}

run_cam() {
  local ns=$1 name=$2 bypath=$3 fails=0 started dur rc
  while true; do
    if device_ready "$bypath"; then
      echo "$(date +%T) $name start $bypath -> $(readlink -f "$bypath")"
      started=$(date +%s)
      ros2 run usb_cam usb_cam_node_exe --ros-args \
        -r __ns:="$ns" -r __node:="$name" \
        --params-file "$PARAMS" \
        -p video_device:="$bypath"
      rc=$?
      dur=$(( $(date +%s) - started ))
      echo "$(date +%T) $name exited rc=$rc after ${dur}s"
      if [ "$dur" -lt 20 ]; then fails=$((fails + 1)); else fails=0; fi
      if [ "$fails" -ge 3 ]; then
        sleep 15
      elif [ "$fails" -ge 1 ]; then
        sleep 6
      else
        sleep 3
      fi
    else
      sleep 2
    fi
  done
}

run_cam /deepcybo/lite/camera/wrist_left usb_cam_wrist_left \
  /dev/v4l/by-path/pci-0000:65:00.3-usb-0:2.2:1.0-video-index0 &
run_cam /deepcybo/lite/camera/wrist_right usb_cam_wrist_right \
  /dev/v4l/by-path/pci-0000:65:00.3-usb-0:2.1:1.0-video-index0 &
wait
