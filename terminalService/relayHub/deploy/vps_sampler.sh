#!/bin/bash
# VPS 侧压测采样器：每 0.5 秒记一行 CPU / 内存 / Hub 进程 RSS / 网卡吞吐。
#
# 负责的功能：
# - 用 /proc/stat 的两次差值算整机 CPU 使用率；
# - 用 /proc/meminfo 算已用内存，用 /proc/<pid>/status 取 Hub 进程 RSS；
# - 用 /proc/net/dev 算网卡收发速率；
# - 结果写成 CSV，压测结束后由本地拉回来算峰值。
#
# 用法（在服务器上，由压测脚本通过 ssh 拉起）：
#   nohup bash vps_sampler.sh /tmp/stress_sample.csv > /tmp/stress_sampler.log 2>&1 &
#   ...压测...
#   kill <pid>（或直接 kill 掉 $(cat /tmp/stress_sampler.pid)）

set -u
OUT="${1:-/tmp/stress_sample.csv}"
INTERVAL=0.5

echo "ts,cpu_pct,mem_used_mb,mem_avail_mb,node_rss_mb,rx_kbs,tx_kbs" > "$OUT"
echo $$ > /tmp/stress_sampler.pid

# 取 Hub 主进程 pid（systemd 拉起的 startHub.js）
hub_pid() {
  pgrep -f 'dist/tools/startHub.js' | head -1
}

read_cpu() {
  # 第 1 个字段：总 CPU 时间（user..steal 全加起来）；第 2 个字段：空闲（idle+iowait）
  awk '/^cpu /{t=0; for (i=2;i<=9;i++) t+=$i; print t, $5+$6}' /proc/stat
}

read_net() {
  awk -F'[: ]+' '/:/{if ($2!="lo") rx+=$3; if ($2!="lo") tx+=$11} END{print rx, tx}' /proc/net/dev
}

prev_cpu=$(read_cpu)
prev_idle=$(echo "$prev_cpu" | awk '{print $2}')
prev_total=$(echo "$prev_cpu" | awk '{print $1}')
read -r prev_rx prev_tx <<< "$(read_net)"

while true; do
  sleep "$INTERVAL"
  cur=$(read_cpu)
  cur_total=$(echo "$cur" | awk '{print $1}')
  cur_idle=$(echo "$cur" | awk '{print $2}')
  dt=$((cur_total - prev_total))
  didle=$((cur_idle - prev_idle))
  cpu_pct=0
  if [ "$dt" -gt 0 ]; then
    cpu_pct=$(awk -v dt="$dt" -v di="$didle" 'BEGIN{printf "%.1f", (dt-di)*100/dt}')
  fi
  prev_total=$cur_total
  prev_idle=$cur_idle

  read -r rx tx <<< "$(read_net)"
  rx_kbs=$(awk -v a="$rx" -v b="$prev_rx" -v i="$INTERVAL" 'BEGIN{printf "%.1f", (a-b)/1024/i}')
  tx_kbs=$(awk -v a="$tx" -v b="$prev_tx" -v i="$INTERVAL" 'BEGIN{printf "%.1f", (a-b)/1024/i}')
  prev_rx=$rx
  prev_tx=$tx

  mem_used=$(awk '/MemTotal/{t=$2}/MemAvailable/{a=$2}END{printf "%.0f", (t-a)/1024}' /proc/meminfo)
  mem_avail=$(awk '/MemAvailable/{printf "%.0f", $2/1024}' /proc/meminfo)

  pid=$(hub_pid)
  if [ -n "$pid" ]; then
    rss=$(awk '/VmRSS/{printf "%.0f", $2/1024}' "/proc/$pid/status" 2>/dev/null || echo 0)
  else
    rss=0
  fi

  echo "$(date +%s.%N),$cpu_pct,$mem_used,$mem_avail,$rss,$rx_kbs,$tx_kbs" >> "$OUT"
done
