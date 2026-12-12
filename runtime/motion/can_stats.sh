#!/usr/bin/env bash
# 只读：打印 can0/can1 的错误计数与收发计数（不带引号嵌套，便于 diff 两次快照）
for i in can0 can1; do
  line=$(ip -details -statistics link show "$i" 2>/dev/null | tr '\n' ' ')
  cnts=$(echo "$line" | grep -oE '[0-9]+ +[0-9]+ +[0-9]+ +[0-9]+ +[0-9]+ +[0-9]+ +numtxqueues')
  rx=$(echo "$line" | grep -oE 'RX:[^T]*' | awk '{print $2, $4}')
  tx=$(echo "$line" | grep -oE 'TX:.*' | awk '{print $2, $4, $6}')
  set -- $cnts
  printf "%s restart=%s bus_errors=%s arbit_lost=%s error_warn=%s error_pass=%s bus_off=%s | rx_pkts_err_drop=%s %s | tx_pkts_err_drop=%s %s %s\n" \
    "$i" "$1" "$2" "$3" "$4" "$5" "$6" $rx $tx
done
