#!/usr/bin/env bash
set -euo pipefail

root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
frontend="$root/sau_frontend"
entry="$frontend/node_modules/vite/bin/vite.js"
log="$root/logs/frontend.log"
pid_file="$root/logs/frontend.pid"

running() {
    [[ -f "$pid_file" ]] || return 1
    read -r pid < "$pid_file" || return 1
    [[ "$pid" =~ ^[1-9][0-9]*$ ]] || return 1
    local args
    args="$(ps -p "$pid" -o args= 2>/dev/null)" || return 1
    [[ "$args" == "node $entry --host 127.0.0.1 --port 5173 --strictPort" || "$args" == */"node $entry --host 127.0.0.1 --port 5173 --strictPort" ]]
}

case "${1:-start}" in
    status)
        if running; then
            printf '前端运行中，PID %s\n' "$pid"
        else
            printf '前端未运行\n'
            exit 1
        fi
        ;;
    stop)
        if running; then
            kill "$pid"
            printf '已请求停止前端，PID %s\n' "$pid"
        fi
        ;;
    start)
        if running; then
            printf '前端已运行，PID %s\n' "$pid"
            exit 0
        fi
        command -v node >/dev/null || { printf '请先安装 Node.js 22\n' >&2; exit 1; }
        [[ -f "$entry" ]] || { printf '请先在项目根目录运行 npm --prefix sau_frontend install\n' >&2; exit 1; }
        mkdir -p -- "$root/logs"
        cd -- "$frontend"
        nohup node "$entry" --host 127.0.0.1 --port 5173 --strictPort >> "$log" 2>&1 < /dev/null &
        pid=$!
        printf '%s\n' "$pid" > "$pid_file"
        sleep 1
        running || { printf '前端启动失败，请查看 %s\n' "$log" >&2; exit 1; }
        printf '前端已启动，PID %s。日志 %s\n' "$pid" "$log"
        ;;
    *)
        printf '用法 %s [start|status|stop]\n' "$0" >&2
        exit 2
        ;;
esac
