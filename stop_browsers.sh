#!/usr/bin/env bash
set -euo pipefail

case "${1:-}" in
    -h|--help)
        printf '用法 %s [--dry-run]\n' "$0"
        printf '停止 Linux 服务器上的 Playwright / Patchright 浏览器。--dry-run 仅列出进程。\n'
        exit 0
        ;;
    ''|--dry-run) ;;
    *)
        printf '用法 %s [--dry-run]\n' "$0" >&2
        exit 2
        ;;
esac
if [[ $# -gt 1 ]]; then
    printf '用法 %s [--dry-run]\n' "$0" >&2
    exit 2
fi

if [[ "$(uname -s)" != Linux ]]; then
    printf '此脚本需要在 Linux 服务器上运行。\n' >&2
    exit 1
fi

browser_processes() {
    ps -ww -eo pid=,stat=,comm=,args= | awk '
        $2 !~ /^Z/ &&
        $3 ~ /^(chrome|chromium|chromium-browse(r)?|google-chrome(-s(table)?)?|chrome-headless(-shell)?|chrome_crashpad(_handler)?|headless_shell|firefox|MiniBrowser)$/ &&
        ($0 ~ /\/(ms-playwright|ms-patchright|\.local-browsers)\// ||
         $0 ~ /--user-data-dir=[^[:space:]]*playwright_chromiumdev_profile-/) {
            print $1, $2, $3
        }
    '
}

# 只对本次预览中出现且仍匹配的 PID 发送信号。
still_running() {
    browser_processes | awk -v original="$targets" '
        BEGIN {
            count = split(original, lines, "\n")
            for (i = 1; i <= count; ++i) {
                split(lines[i], fields, " ")
                selected[fields[1]] = 1
            }
        }
        $1 in selected
    '
}

signal_browsers() {
    local signal="$1" pid state name
    while read -r pid state name; do
        [[ -n "$pid" ]] || continue
        if ! kill -s "$signal" "$pid" 2>/dev/null; then
            if kill -0 "$pid" 2>/dev/null; then
                printf '无法向 %s (%s) 发送 %s。\n' "$pid" "$name" "$signal" >&2
            fi
        fi
    done < <(still_running)
}

targets="$(browser_processes)"
if [[ -z "$targets" ]]; then
    printf '没有找到自动化浏览器进程。\n'
    exit 0
fi

printf 'PID STAT COMMAND\n%s\n' "$targets"
[[ "${1:-}" == "--dry-run" ]] && exit 0

signal_browsers TERM
sleep 3
signal_browsers KILL
sleep 1

remaining="$(still_running)"
if [[ -n "$remaining" ]]; then
    printf '以下浏览器尚未退出，D 状态通常需要等待内核 I/O 返回：\n%s\n' "$remaining" >&2
    exit 1
fi
printf '已停止列出的浏览器进程。\n'
