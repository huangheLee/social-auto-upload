"""Download public video and cover URLs into a publish task's media directory."""
from ipaddress import ip_address
from pathlib import Path
import socket
from time import monotonic
from urllib.parse import urljoin, urlsplit

from urllib3 import HTTPConnectionPool, HTTPSConnectionPool
from urllib3.exceptions import HTTPError
from urllib3.util import Timeout


MAX_VIDEO_BYTES = 512 * 1024 * 1024
MAX_COVER_BYTES = 20 * 1024 * 1024
VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi", ".mpeg", ".mpg"}
COVER_TYPES = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "image/gif": ".gif"}
COVER_EXTENSIONS = {*COVER_TYPES.values(), ".jpeg"}


def _public_media_pool(url, label):
    parsed = urlsplit(url)
    if parsed.scheme not in {"https", "http"} or not parsed.hostname or parsed.username is not None:
        raise ValueError(f"请输入公开的 HTTP 或 HTTPS {label}直链")
    port = 443 if parsed.scheme == "https" else 80
    if parsed.port not in {None, port}:
        raise ValueError(f"{label}链接须使用标准 HTTP 或 HTTPS 端口")
    addresses = [result[4][0] for result in socket.getaddrinfo(
        parsed.hostname, port, type=socket.SOCK_STREAM,
    )]
    resolved = [ip_address(address) for address in addresses]
    resolved = [getattr(address, "ipv4_mapped", None) or address for address in resolved]
    if not resolved or any(not address.is_global or address.is_multicast for address in resolved):
        raise ValueError(f"{label}链接须指向公网地址")
    options = {"port": port, "timeout": Timeout(connect=8, read=15)}
    if parsed.scheme == "https":
        options.update(server_hostname=parsed.hostname, assert_hostname=parsed.hostname, cert_reqs="CERT_REQUIRED")
        return parsed, HTTPSConnectionPool(addresses[0], **options)
    return parsed, HTTPConnectionPool(addresses[0], **options)


def download_video_url(url, directory):
    return _download_media_url(url, directory, cover=False)


def download_cover_url(url, directory):
    return _download_media_url(url, directory, cover=True)


def _download_media_url(url, directory, *, cover):
    label = "封面图片" if cover else "视频"
    max_bytes = MAX_COVER_BYTES if cover else MAX_VIDEO_BYTES
    size_limit = f"{max_bytes // (1024 * 1024)} MiB"
    if not isinstance(url, str) or not url.strip() or len(url) > 4096 or any(ord(char) < 32 for char in url):
        raise ValueError(f"{label}链接无效")
    url = url.strip()
    deadline = monotonic() + 180
    try:
        for _ in range(5):
            parsed, pool = _public_media_pool(url, label)
            response = None
            try:
                response = pool.urlopen(
                    "GET", parsed._replace(scheme="", netloc="", fragment="", path=parsed.path or "/").geturl(),
                    headers={"Host": parsed.netloc, "Accept-Encoding": "identity"},
                    preload_content=False, redirect=False, retries=False,
                )
                if response.status in {301, 302, 303, 307, 308} and response.headers.get("Location"):
                    url = urljoin(url, response.headers["Location"])
                    continue
                if response.status != 200:
                    raise ValueError(f"{label}链接下载失败（HTTP {response.status}）")
                media_type = response.headers.get("Content-Type", "").split(";")[0].strip().lower()
                suffix = Path(parsed.path).suffix.lower()
                generic_type = media_type in {"", "application/octet-stream"}
                if cover:
                    if media_type in COVER_TYPES:
                        suffix = COVER_TYPES[media_type]
                    elif not (generic_type and suffix in COVER_EXTENSIONS):
                        raise ValueError("请使用 JPG、PNG、WebP 或 GIF 封面图片直链")
                    filename = f"cover{suffix}"
                else:
                    if not media_type.startswith("video/") and not (generic_type and suffix in VIDEO_EXTENSIONS):
                        raise ValueError("请使用可直接下载视频文件的链接")
                    filename = f"video{suffix if suffix in VIDEO_EXTENSIONS else '.mp4'}"
                length = response.headers.get("Content-Length", "")
                if length.isdigit() and int(length) > max_bytes:
                    raise ValueError(f"链接{label}超过 {size_limit}")
                target = directory / filename
                directory.mkdir(parents=True, exist_ok=True)
                size = 0
                with target.open("xb") as output:
                    for block in response.stream(64 * 1024, decode_content=False):
                        size += len(block)
                        if size > max_bytes or monotonic() > deadline:
                            raise ValueError(f"链接{label}超过 {size_limit} 或下载超时")
                        output.write(block)
                if not size:
                    raise ValueError(f"链接{label}文件为空")
                return str(target)
            finally:
                if response is not None:
                    response.close()
                pool.close()
    except (OSError, HTTPError) as exc:
        raise ValueError(f"无法下载链接{label}，请检查直链后重试") from exc
    raise ValueError(f"{label}链接重定向次数过多")
