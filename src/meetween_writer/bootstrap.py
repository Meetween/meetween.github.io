"""First-run installation of GitHub CLI in a user-owned tool directory."""

from __future__ import annotations

import hashlib
import os
import platform
import shutil
import stat
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from filelock import FileLock
from platformdirs import user_cache_path

GH_VERSION = "2.106.0"


def release_asset(system: str, machine: str) -> str:
    architecture = {
        "arm64": "arm64",
        "aarch64": "arm64",
        "amd64": "amd64",
        "x86_64": "amd64",
    }.get(machine.lower())
    if not architecture or system not in ("Darwin", "Windows"):
        raise ValueError(
            "Automatic setup supports 64-bit macOS and Windows. Install GitHub CLI from https://cli.github.com/ on other systems."
        )
    os_name = "macOS" if system == "Darwin" else "windows"
    return f"gh_{GH_VERSION}_{os_name}_{architecture}.zip"


def download(url: str, destination: Path):
    request = urllib.request.Request(
        url, headers={"User-Agent": "Meetween-Writer-Setup"}
    )
    with (
        urllib.request.urlopen(request, timeout=60) as response,
        destination.open("wb") as output,
    ):
        shutil.copyfileobj(response, output)


def install_github_cli(tool_root: Path, system=None, machine=None) -> Path:
    """Context: Writers need GitHub sign-in, but may not have GitHub CLI installed.

    What it does: Download a pinned official release, verify its checksum, and copy
    only the executable to a user-owned directory.
    Purpose: Prepare sign-in without system-wide installation or administrator access.
    """
    system = system or platform.system()
    machine = machine or platform.machine()
    asset = release_asset(system, machine)
    binary = "gh.exe" if system == "Windows" else "gh"
    target_dir = tool_root / "bin"
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / binary
    with FileLock(str(tool_root / "github-cli-install.lock"), timeout=120):
        if target.is_file():
            return target
        print(
            "First-time setup: downloading GitHub CLI for browser sign-in.", flush=True
        )
        release = f"https://github.com/cli/cli/releases/download/v{GH_VERSION}"
        with tempfile.TemporaryDirectory(prefix="meetween-setup-") as work:
            archive, checksums = Path(work) / asset, Path(work) / "checksums.txt"
            download(f"{release}/{asset}", archive)
            download(f"{release}/gh_{GH_VERSION}_checksums.txt", checksums)
            expected = next(
                (
                    line.split()[0]
                    for line in checksums.read_text(encoding="utf-8").splitlines()
                    if len(line.split()) == 2 and line.split()[1].lstrip("*") == asset
                ),
                None,
            )
            with archive.open("rb") as downloaded:
                actual = hashlib.file_digest(downloaded, "sha256").hexdigest()
            if expected is None or actual != expected:
                raise ValueError(
                    "GitHub CLI download failed verification. Please try again."
                )
            with zipfile.ZipFile(archive) as bundle:
                matches = [
                    name
                    for name in bundle.namelist()
                    if name.endswith("/bin/" + binary) or name == "bin/" + binary
                ]
                if len(matches) != 1:
                    raise ValueError("GitHub CLI download has an unexpected structure.")
                temporary = target.with_suffix(".download")
                try:
                    with (
                        bundle.open(matches[0]) as source,
                        temporary.open("wb") as output,
                    ):
                        shutil.copyfileobj(source, output)
                    temporary.chmod(stat.S_IRUSR | stat.S_IWUSR | stat.S_IXUSR)
                    temporary.replace(target)
                finally:
                    temporary.unlink(missing_ok=True)
    return target


def prepare_tools():
    tool_root = Path(
        os.environ.get("MEETWEEN_WRITER_TOOL_DIR")
        or user_cache_path("meetween-writer", "Meetween") / "tools"
    )
    os.environ["PATH"] = (
        str(tool_root / "bin") + os.pathsep + os.environ.get("PATH", "")
    )
    if not shutil.which("gh"):
        install_github_cli(tool_root)


def main():
    try:
        prepare_tools()
    except (OSError, ValueError, urllib.error.URLError) as exc:
        print(
            f"\nSetup could not finish: {exc}\nCheck your connection and try the same launcher again. If it still fails, send this message to your technical contact.",
            file=sys.stderr,
        )
        raise SystemExit(1) from exc
    from .main import main as launch

    launch()
