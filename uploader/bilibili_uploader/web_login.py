"""Make biliup's existing scan login available to an authenticated web job."""

import errno
import os
from pathlib import Path
import re
import select
import signal
from tempfile import TemporaryDirectory
from time import monotonic

from uploader.bilibili_uploader.runtime import ensure_biliup_binary


_MENU = "选择一种登录方式"
_QR_CHOICE = "扫码登录"
_TERMINAL_MARKUP = re.compile(rb"\x1b\[[0-?]*[ -/]*[@-~]")


def _select_qr_option(terminal, output):
    menu = _TERMINAL_MARKUP.sub(b"", output).decode("utf-8", "replace")
    if _MENU not in menu or "网页Cookie登录2" not in menu:
        return False
    rows = [row.strip() for row in menu.splitlines() if row.strip()]
    qr = next((index for index, row in enumerate(rows) if row.lstrip("❯> ").strip() == _QR_CHOICE), None)
    selected = next((index for index, row in enumerate(rows) if row.startswith(("❯", ">"))), None)
    if qr is None or selected is None:
        raise RuntimeError("无法识别 biliup 的扫码登录菜单")
    distance = qr - selected
    arrow = b"\x1b[B" if distance > 0 else b"\x1b[A"
    os.write(terminal, arrow * abs(distance) + b"\r")
    return True


def run_web_biliup_login(account_file: Path, qrcode_callback):
    if os.name != "posix":
        raise RuntimeError("B 站网页扫码登录需要在 Linux 容器或 Unix 服务器上运行")
    import pty

    binary = ensure_biliup_binary(force_check=False).resolve()
    with TemporaryDirectory(prefix=".bilibili-login-", dir=account_file.parent) as directory:
        working = Path(directory)
        credential = working / "session.json"
        qr_path = working / "qrcode.png"
        child, terminal = pty.fork()
        if child == 0:
            try:
                os.chdir(working)
                os.execve(str(binary), [str(binary), "-u", str(credential), "login"], {**os.environ, "TERM": "xterm"})
            finally:
                os._exit(127)

        deadline = monotonic() + 180
        output = b""
        selected = published = False
        reaped = False
        try:
            while monotonic() < deadline:
                if select.select([terminal], [], [], 0.2)[0]:
                    try:
                        data = os.read(terminal, 4096)
                    except OSError as exc:
                        if exc.errno != errno.EIO:
                            raise
                        data = b""
                    if data and not selected:
                        output = (output + data)[-16384:]
                        selected = _select_qr_option(terminal, output)
                if not published and qr_path.is_file():
                    image = qr_path.read_bytes()
                    if image.startswith(b"\x89PNG\r\n\x1a\n") and image.endswith(b"IEND\xaeB\x60\x82"):
                        qrcode_callback({"image_path": qr_path})
                        published = True
                        print("请使用哔哩哔哩 App 扫描工作台中的二维码并确认登录。", flush=True)
                finished, status = os.waitpid(child, os.WNOHANG)
                if finished:
                    reaped = True
                    if os.waitstatus_to_exitcode(status) != 0 or not credential.is_file():
                        step = "扫码尚未完成或二维码已失效" if published else "biliup 未生成二维码"
                        raise RuntimeError(f"哔哩哔哩登录失败：{step}")
                    credential.chmod(0o600)
                    credential.replace(account_file)
                    return
            raise RuntimeError("等待哔哩哔哩扫码登录超时，请重新发起登录")
        finally:
            os.close(terminal)
            if not reaped:
                try:
                    os.kill(child, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                os.waitpid(child, 0)
