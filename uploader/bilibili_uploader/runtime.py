from __future__ import annotations

import os
import platform
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import zipfile
from pathlib import Path

import requests


GITHUB_RELEASE_API = "https://api.github.com/repos/biliup/biliup/releases/latest"
ASSET_DOWNLOAD_ATTEMPTS = 2


def get_biliup_runtime_root() -> Path:
    return Path.home() / ".social-auto-upload" / "tools" / "biliup"


def _normalize_system(system_name: str | None = None) -> str:
    system_value = (system_name or platform.system()).strip().lower()
    if system_value == "darwin":
        return "macos"
    return system_value


def _normalize_machine(machine_name: str | None = None) -> str:
    machine_value = (machine_name or platform.machine()).strip().lower()
    aliases = {
        "amd64": "x86_64",
        "x64": "x86_64",
        "arm64": "aarch64",
    }
    return aliases.get(machine_value, machine_value)


def _build_platform_key(system_name: str | None = None, machine_name: str | None = None) -> str:
    return f"{_normalize_system(system_name)}-{_normalize_machine(machine_name)}"


def build_biliup_runtime_path(system_name: str | None = None) -> Path:
    executable_name = "biliup.exe" if _normalize_system(system_name) == "windows" else "biliup"
    return get_biliup_runtime_root() / _build_platform_key(system_name) / executable_name


def get_bundled_biliup_path() -> Path:
    configured_path = os.environ.get("SAU_BILIUP_BINARY")
    if configured_path:
        return Path(configured_path).expanduser()
    executable_name = "biliup.exe" if _normalize_system() == "windows" else "biliup"
    return Path("/opt/biliup") / _build_platform_key() / executable_name


def _build_biliup_version_path(system_name: str | None = None) -> Path:
    return build_biliup_runtime_path(system_name).with_name("version.txt")


def _select_release_asset(assets: list[dict]) -> dict:
    platform_key = _build_platform_key()
    preferred_patterns = {
        "windows-x86_64": ("x86_64-windows.zip",),
        "linux-x86_64": ("x86_64-linux.tar.xz",),
        "linux-aarch64": ("aarch64-linux.tar.xz",),
        "linux-arm": ("arm-linux.tar.xz",),
        "macos-x86_64": ("x86_64-macos.tar.xz",),
        "macos-aarch64": ("aarch64-macos.tar.xz",),
    }
    patterns = preferred_patterns.get(platform_key)
    if not patterns:
        raise RuntimeError(f"Unsupported biliup platform: {platform_key}")

    for asset in assets:
        asset_name = asset.get("name", "")
        if any(pattern in asset_name for pattern in patterns):
            return {
                "asset_name": asset_name,
                "asset_url": asset.get("browser_download_url", ""),
            }

    # Release asset naming can gain a libc suffix (for example, `-musl`) or
    # change the ordering of OS and architecture tokens. Prefer the normal
    # platform build, using musl only when it is the sole Linux x86_64 option.
    system_name, machine_name = platform_key.split("-", 1)
    compatible = [
        asset for asset in assets
        if asset.get("name", "").lower().endswith((".tar.xz", ".zip"))
        and system_name in asset.get("name", "").lower()
        and machine_name in asset.get("name", "").lower()
    ]
    if compatible:
        compatible.sort(key=lambda asset: ("musl" in asset.get("name", "").lower(), asset.get("name", "")))
        asset = compatible[0]
        return {
            "asset_name": asset.get("name", ""),
            "asset_url": asset.get("browser_download_url", ""),
        }

    available_assets = ", ".join(asset.get("name", "<unnamed>") for asset in assets) or "none"
    raise RuntimeError(
        f"No matching biliup release asset found for platform: {platform_key}. "
        f"Release assets received: {available_assets}"
    )


def fetch_latest_release() -> dict:
    response = requests.get(
        GITHUB_RELEASE_API,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "social-auto-upload",
        },
        timeout=(10, 30),
    )
    response.raise_for_status()
    payload = response.json()
    selected_asset = _select_release_asset(payload.get("assets", []))
    return {
        "tag_name": payload.get("tag_name", ""),
        "asset_name": selected_asset["asset_name"],
        "asset_url": selected_asset["asset_url"],
    }


def read_local_biliup_version() -> str | None:
    version_path = _build_biliup_version_path()
    if not version_path.exists():
        return None
    return version_path.read_text(encoding="utf-8").strip() or None


def write_local_biliup_version(version: str) -> None:
    version_path = _build_biliup_version_path()
    version_path.parent.mkdir(parents=True, exist_ok=True)
    version_path.write_text(version, encoding="utf-8")


def _pick_executable(extract_root: Path) -> Path:
    candidates = []
    for path in extract_root.rglob("*"):
        if not path.is_file():
            continue
        lower_name = path.name.lower()
        if lower_name in {"biliup", "biliup.exe", "biliupr", "biliupr.exe"}:
            candidates.append(path)
    if not candidates:
        raise RuntimeError("Downloaded biliup archive does not contain a runnable executable")
    candidates.sort(key=lambda item: len(str(item)))
    return candidates[0]


def _download_archive(asset_url: str, archive_path: Path) -> None:
    last_error = None
    for attempt in range(ASSET_DOWNLOAD_ATTEMPTS):
        try:
            with requests.get(asset_url, stream=True, timeout=(10, 60),
                              headers={"User-Agent": "social-auto-upload"}) as response:
                response.raise_for_status()
                with archive_path.open("wb") as file_obj:
                    for chunk in response.iter_content(chunk_size=1024 * 1024):
                        if chunk:
                            file_obj.write(chunk)
            return
        except requests.RequestException as exc:
            last_error = exc
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if status is not None and 400 <= status < 500:
                break
            if attempt + 1 < ASSET_DOWNLOAD_ATTEMPTS:
                time.sleep(attempt + 1)
    raise RuntimeError(
        f"下载 biliup 运行文件失败，已尝试 {ASSET_DOWNLOAD_ATTEMPTS} 次：{last_error}"
    ) from last_error


def download_biliup_asset(release: dict, destination: Path) -> Path:
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="biliup-download-") as temp_dir:
        temp_root = Path(temp_dir)
        archive_path = temp_root / release["asset_name"]
        _download_archive(release["asset_url"], archive_path)

        extract_root = temp_root / "extract"
        extract_root.mkdir(parents=True, exist_ok=True)
        if archive_path.suffix.lower() == ".zip":
            with zipfile.ZipFile(archive_path) as zip_file:
                zip_file.extractall(extract_root)
        else:
            with tarfile.open(archive_path, "r:xz") as tar_file:
                tar_file.extractall(extract_root)

        extracted_binary = _pick_executable(extract_root)
        temp_binary = destination.with_suffix(f"{destination.suffix}.tmp")
        shutil.copy2(extracted_binary, temp_binary)
        temp_binary.replace(destination)
        if _normalize_system() != "windows":
            destination.chmod(destination.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return destination


def ensure_biliup_binary(force_check: bool = True) -> Path:
    # Production images can carry a release downloaded on a machine that has
    # GitHub access. Prefer it before trying any runtime network request.
    bundled_binary_path = get_bundled_biliup_path()
    if bundled_binary_path.is_file():
        return bundled_binary_path
    if os.environ.get("SAU_WEB_CONTAINER") == "1":
        raise RuntimeError(
            f"当前容器未预置适用于 {_build_platform_key()} 的 biliup。"
            "请在构建镜像时加入对应平台的 biliup 发行包。"
        )

    binary_path = build_biliup_runtime_path()
    local_version = read_local_biliup_version()

    # 默认优先复用本地已存在的 biliup，避免每次执行都去请求 GitHub latest release。
    if binary_path.exists() and not force_check:
        return binary_path

    try:
        release = fetch_latest_release()
    except Exception:
        # 如果本地已经有可执行的 biliup，就在 GitHub 限流/网络失败时直接复用本地版本。
        if binary_path.exists():
            return binary_path
        raise

    latest_version = release["tag_name"]
    if binary_path.exists() and local_version == latest_version:
        return binary_path

    try:
        download_biliup_asset(release, binary_path)
    except Exception as exc:
        if binary_path.exists():
            return binary_path
        raise RuntimeError(
            f"无法下载 biliup {latest_version}。请检查服务器访问 GitHub 的网络后重试。详情：{exc}"
        ) from exc
    write_local_biliup_version(latest_version)
    return binary_path


def run_biliup_command(arguments: list[str], interactive: bool = False, *, stream: bool = True) -> subprocess.CompletedProcess[str]:
    binary_path = ensure_biliup_binary(force_check=False)
    command = [str(binary_path), *arguments]
    if interactive:
        return subprocess.run(command, check=False)
    output = []
    with subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    ) as process:
        if process.stdout is not None:
            for line in process.stdout:
                output.append(line)
                if stream:
                    sys.stdout.write(line)
                    sys.stdout.flush()
        returncode = process.wait()
    return subprocess.CompletedProcess(command, returncode, stdout="".join(output), stderr=None)
