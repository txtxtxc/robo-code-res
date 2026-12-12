#!/usr/bin/env bash
# lite-community 环境联调验证：官方三终端流程 + 自带 wait_stack_ready / safe_stop
set -o pipefail
cd /home/txc/lite-community
set +u
source tools/env.sh >/dev/null 2>&1
set +u

log() { printf '\n[%s] %s\n' "$(date +%H:%M:%S)" "$*"; }

cleanup() {
    log "安全收尾：./tools/safe_stop.sh"
    timeout 120 ./tools/safe_stop.sh 2>&1 | tail -12
}
trap cleanup EXIT

log "1/3 底层 lite_bringup（fake hardware，16 轴）"
ros2 launch lite_bringup lite_bringup.launch.py \
    use_fake_hardware:=true start_rviz:=false mode:=arms_grippers \
    controller:=modes control_mode:=mit source_names:=lite_move_controller \
    > .work/v_bringup.log 2>&1 &

log "等待底层就绪（仓库自带 wait_stack_ready.sh）"
if timeout 180 ./tools/wait_stack_ready.sh 2>&1 | tail -8; then
    log "底层就绪"
else
    log "wait_stack_ready 未通过，日志尾部："
    tail -25 .work/v_bringup.log
    exit 1
fi

log "2/3 Move 控制器"
ros2 launch lite_move_controller move_controller.launch.py \
    mode:=regular joint_mode:=arms_grippers task_target_format:=tf2 \
    > .work/v_move.log 2>&1 &
OK=0
for _ in $(seq 1 30); do
    sleep 2
    ST=$(timeout 8 ros2 topic echo /lite_move_controller/status --once 2>/dev/null)
    if printf '%s' "$ST" | grep -q STANDBY; then OK=1; printf '%s' "$ST" | grep -E "state_name|bridge_authorized" | sed 's/^/    /'; break; fi
done
[[ "$OK" == 1 ]] || { log "未进入 STANDBY"; tail -20 .work/v_move.log; exit 1; }

log "3/3 左圆右方：先 IK 预检，再跑 20 秒低速"
ros2 run lite_move_controller run_circle_square.py --enable-gripper --check-only 2>&1 | tail -6
ros2 run lite_move_controller run_circle_square.py \
    --enable-gripper --duration 20 --speed 0.01 \
    --stats-file /tmp/lite-community-circle-square.csv 2>&1 | tail -12
log "CSV: $(wc -l < /tmp/lite-community-circle-square.csv 2>/dev/null || echo 0) 行"
