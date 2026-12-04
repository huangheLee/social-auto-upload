"""Host-side service for the workbench's fixed maintenance commands."""

import json
import os
from datetime import datetime
from pathlib import Path
import socketserver
import subprocess
from threading import Lock


ROOT = Path("/data/source/social-auto-upload")
RUNTIME = ROOT / ".ops-restart"
SOCKET = RUNTIME / "worker.sock"
LOG = RUNTIME / "restart.log"
LOG_LIMIT = 128 * 1024
COMMANDS = {
    b"restart\n": ("restart", ["nohup", "sh", "update_docker.sh"]),
    b"stop-browsers\n": ("stop-browsers", ["sh", "stop_browsers.sh"]),
}


class RestartWorker(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True

    def __init__(self):
        self.lock = Lock()
        self.process = None
        self.operation = None
        self.debug_finished = False
        super().__init__(str(SOCKET), RestartRequest)

    def handle_command(self, command):
        with self.lock:
            code = self.process.poll() if self.process is not None else None
            running = self.process is not None and code is None
            if code is not None and not self.debug_finished:
                with LOG.open("a", encoding="utf-8") as log:
                    log.write(f"\n{datetime.now():%Y-%m-%d %H:%M:%S} | DEBUG: 运维命令结束 · 退出码 {code}\n")
                self.debug_finished = True
            if command in COMMANDS:
                if running:
                    return {"state": "running", "operation": self.operation}
                operation, argv = COMMANDS[command]
                with LOG.open("wb") as log:
                    log.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} | DEBUG: 开始运维操作 · {operation}\n".encode())
                    log.flush()
                    self.process = subprocess.Popen(
                        argv, cwd=ROOT, stdin=subprocess.DEVNULL,
                        stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
                        env={**os.environ, "BUILDKIT_PROGRESS": "plain"},
                    )
                self.operation = operation
                self.debug_finished = False
                return {"state": "running", "operation": self.operation}
            if command != b"status\n":
                return {"error": "无效的运维操作"}
            output = ""
            if LOG.is_file():
                with LOG.open("rb") as log:
                    log.seek(max(0, LOG.stat().st_size - LOG_LIMIT))
                    output = log.read(LOG_LIMIT).decode("utf-8", errors="replace")
            state = "running" if running else "idle" if code is None else "finished" if code == 0 else "failed"
            return {"state": state, "log": output, "code": code, "operation": self.operation}


class RestartRequest(socketserver.StreamRequestHandler):
    def handle(self):
        self.request.settimeout(3)
        try:
            result = self.server.handle_command(self.rfile.readline(32))
        except OSError:
            result = {"error": "无法执行运维操作，请检查宿主机服务日志"}
        self.wfile.write(json.dumps(result, ensure_ascii=False).encode("utf-8") + b"\n")


if __name__ == "__main__":
    os.umask(0o077)
    RUNTIME.mkdir(exist_ok=True)
    SOCKET.unlink(missing_ok=True)
    with RestartWorker() as worker:
        worker.serve_forever()
