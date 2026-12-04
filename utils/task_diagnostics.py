"""Diagnostic output shared by the workbench and its command processes."""

from datetime import datetime
import re


TASK_DEBUG_ENV = "SAU_TASK_DEBUG"
TASK_LOG_LINES = 1200
ANSI_ESCAPE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
SECRET_HEADERS = re.compile(r"(?i)\b(?:authorization|proxy-authorization|set-cookie|cookie)\s*:\s*[^\r\n]+")
SECRET_PARAM = re.compile(
    r"""(?ix)(\b(?:token|access_token|refresh_token|sessionid|session_id|session_key|password|passwd|api_key|"""
    r"""client_secret|csrf_token|xsrf_token|sessdata|cookie|authorization)["']?\s*[:=]\s*)"""
    r"""("[^"\r\n]*"|'[^'\r\n]*'|[^\s&"'<>;,]+)"""
)
URL_AUTH = re.compile(r"(://)[^\s/@]+:[^\s/@]+@")


def redact_task_output(text: str) -> str:
    text = ANSI_ESCAPE.sub("", text)
    text = SECRET_HEADERS.sub(lambda match: match[0].split(":", 1)[0] + ": [已隐藏]", text)
    def hide_value(match):
        quote = match[2][0] if match[2][0] in {'"', "'"} else ""
        return f"{match[1]}{quote}[已隐藏]{quote}"

    text = SECRET_PARAM.sub(hide_value, text)
    return URL_AUTH.sub(r"\1[已隐藏]@", text)


def task_debug_line(message: str) -> str:
    return f"{datetime.now():%Y-%m-%d %H:%M:%S} | DEBUG: {message}\n"
