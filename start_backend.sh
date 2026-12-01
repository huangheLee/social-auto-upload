#!/usr/bin/env bash
set -euo pipefail

root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
python="$root/.venv/bin/python"
entry="$root/sau_backend.py"
log="$root/logs/backend.log"
pid_file="$root/logs/backend.pid"

running() {
    [[ -f "$pid_file" ]] || return 1
    read -r pid < "$pid_file" || return 1
    [[ "$pid" =~ ^[1-9][0-9]*$ ]] || return 1
    local args
    args="$(ps -p "$pid" -o args= 2>/dev/null)" || return 1
    [[ "$args" == "$python $entry" ]]
}

case "${1:-start}" in
    status)
        if running; then
            printf '后端运行中，PID %s\n' "$pid"
        else
            printf '后端未运行\n'
            exit 1
        fi
        ;;
    stop)
        if running; then
            kill "$pid"
            printf '已请求停止后端，PID %s\n' "$pid"
        fi
        ;;
    start)
        if running; then
            printf '后端已运行，PID %s\n' "$pid"
            exit 0
        fi
        [[ -x "$python" ]] || { printf '请先在项目根目录运行 uv sync --extra web\n' >&2; exit 1; }
        [[ -f "$root/conf.py" ]] || { printf '请先复制 conf.example.py 为 conf.py\n' >&2; exit 1; }
        mkdir -p -- "$root/logs"
        cd -- "$root"
        nohup "$python" "$entry" >> "$log" 2>&1 < /dev/null &
        pid=$!
        printf '%s\n' "$pid" > "$pid_file"
        sleep 1
        running || { printf '后端启动失败，请查看 %s\n' "$log" >&2; exit 1; }
        printf '后端已启动，PID %s。日志 %s\n' "$pid" "$log"
        ;;
    *)
        printf '用法 %s [start|status|stop]\n' "$0" >&2
        exit 2
        ;;
esac
