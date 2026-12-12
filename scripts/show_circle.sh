#!/usr/bin/env bash
# 左圆右方 · 可视化重跑：干净重启 ROS 栈 → 前置 RViz → 跑轨迹并抓帧
set -o pipefail
cd /home/txc/lite-community
set +u
source tools/env.sh >/dev/null 2>&1
set +u
export DISPLAY=:1

SELF=$$
log() { printf '\n[%s] %s\n' "$(date +%H:%M:%S)" "$*"; }
stop_pat() { for p in $(pgrep -f "$1" 2>/dev/null); do [ "$p" = "$SELF" ] && continue; kill -INT "$p" 2>/dev/null; done; }

log "1/6 停掉旧栈"
stop_pat 'move_[c]ontroller'; stop_pat 'gripper_[n]ode'; stop_pat 'task_target_[a]dapter'
stop_pat 'motion_[s]erver'; stop_pat 'move_[g]roup'; stop_pat 'frame_[s]erver'
sleep 2
stop_pat 'lite_[b]ringup'; stop_pat 'robot_state_[p]ublisher'; stop_pat 'ros2_[c]ontrol_node'; stop_pat '[r]viz2'
sleep 4
for p in $(pgrep -f 'lite_[b]ringup|move_[c]ontroller|motion_[s]erver|frame_[s]erver' 2>/dev/null); do
  [ "$p" = "$SELF" ] && continue; kill -TERM "$p" 2>/dev/null
done
sleep 2
rm -f /dev/shm/fastrtps_* /dev/shm/sem.fastrtps_* /dev/shm/fast_datasharing_* 2>/dev/null
log "残留进程: $(pgrep -cf 'lite_[b]ringup|move_[c]ontroller' 2>/dev/null || echo 0)"

log "2/6 起底层 + RViz"
ros2 launch lite_bringup lite_bringup.launch.py use_fake_hardware:=true start_rviz:=true \
  mode:=arms_grippers controller:=modes control_mode:=mit source_names:=lite_move_controller \
  > .work/v2_bringup.log 2>&1 &
timeout 200 ./tools/wait_stack_ready.sh 2>&1 | tail -3

log "3/6 起运控"
ros2 launch lite_move_controller move_controller.launch.py \
  mode:=regular joint_mode:=arms_grippers task_target_format:=tf2 \
  > .work/v2_move.log 2>&1 &
for i in $(seq 1 30); do
  sleep 2
  timeout 8 ros2 topic echo /lite_move_controller/status --once 2>/dev/null | grep -q STANDBY && { log "STANDBY 就绪（$((i*2))s）"; break; }
done

log "4/6 前置并最大化 RViz"
sleep 3
XID=$(xdotool search --name "RViz" 2>/dev/null | while read id; do
        g=$(xdotool getwindowgeometry "$id" 2>/dev/null | grep -oE '[0-9]+x[0-9]+' | head -1)
        w=${g%x*}; [ -n "$w" ] && [ "$w" -gt 800 ] && { echo "$id"; break; }
      done | head -1)
log "RViz XID=$XID"
if [ -n "$XID" ]; then
  wmctrl -i -r "$XID" -b add,maximized_vert,maximized_horz 2>/dev/null
  xdotool windowactivate "$XID" 2>/dev/null
  xdotool windowraise "$XID" 2>/dev/null
  sleep 2
fi

log "5/6 跑左圆右方（45s, speed 0.05）"
mkdir -p .screenshots
ros2 run lite_move_controller run_circle_square.py \
  --enable-gripper --duration 45 --speed 0.05 \
  --stats-file /tmp/circle-visible.csv > .work/v2_circle.log 2>&1 &
RUNPID=$!
for i in 1 2 3 4 5 6; do
  sleep 10
  timeout 20 ffmpeg -loglevel error -f x11grab -i :1 -frames:v 1 \
    -vf scale=1400:-1 -y ".screenshots/cv_$i.png" 2>/dev/null
  log "抓帧 $i（$(ls -l .screenshots/cv_$i.png 2>/dev/null | awk '{print $5}') 字节）"
done
wait "$RUNPID" 2>/dev/null
log "6/6 轨迹日志尾部"
tail -12 .work/v2_circle.log | cut -c1-120
