import hashlib
import io
import zipfile

import pytest

from meetween_writer import bootstrap


@pytest.mark.parametrize(
    ("system", "machine", "suffix"),
    [
        ("Darwin", "arm64", "macOS_arm64.zip"),
        ("Darwin", "x86_64", "macOS_amd64.zip"),
        ("Windows", "AMD64", "windows_amd64.zip"),
        ("Windows", "ARM64", "windows_arm64.zip"),
    ],
)
def test_release_matches_platform(system, machine, suffix):
    assert bootstrap.release_asset(system, machine).endswith(suffix)


def test_unsupported_platform_has_actionable_error():
    with pytest.raises(ValueError, match="64-bit macOS and Windows"):
        bootstrap.release_asset("Linux", "x86_64")


def mock_release(monkeypatch, system, *, bad_checksum=False, bad_archive=False):
    binary = "gh.exe" if system == "Windows" else "gh"
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        archive.writestr(
            "package/bin/" + ("unexpected" if bad_archive else binary),
            b"test executable",
        )
        # Never extract other archive members, even if they contain path traversal.
        archive.writestr("../../outside.txt", b"must not be extracted")
    raw = data.getvalue()
    asset = bootstrap.release_asset(system, "arm64")
    checksum = ("0" * 64) if bad_checksum else hashlib.sha256(raw).hexdigest()
    calls = []

    def download(url, path):
        calls.append(url)
        path.write_bytes(
            raw if url.endswith(".zip") else f"{checksum}  {asset}\n".encode()
        )

    monkeypatch.setattr(bootstrap, "download", download)
    return calls


@pytest.mark.parametrize("system", ["Darwin", "Windows"])
def test_verified_install_and_reuse(monkeypatch, tmp_path, system):
    calls = mock_release(monkeypatch, system)
    target = bootstrap.install_github_cli(tmp_path / "tools", system, "arm64")
    assert target.read_bytes() == b"test executable"
    assert len(calls) == 2
    assert not (tmp_path / "outside.txt").exists()
    assert bootstrap.install_github_cli(tmp_path / "tools", system, "arm64") == target
    assert len(calls) == 2


def test_bad_checksum_never_installs(monkeypatch, tmp_path):
    mock_release(monkeypatch, "Darwin", bad_checksum=True)
    with pytest.raises(ValueError, match="verification"):
        bootstrap.install_github_cli(tmp_path / "tools", "Darwin", "arm64")
    assert not (tmp_path / "tools/bin/gh").exists()


def test_unexpected_archive_never_installs(monkeypatch, tmp_path):
    mock_release(monkeypatch, "Darwin", bad_archive=True)
    with pytest.raises(ValueError, match="unexpected structure"):
        bootstrap.install_github_cli(tmp_path / "tools", "Darwin", "arm64")
    assert not (tmp_path / "tools/bin/gh").exists()


def test_existing_github_cli_is_reused(monkeypatch, tmp_path):
    monkeypatch.setenv("MEETWEEN_WRITER_TOOL_DIR", str(tmp_path / "tools"))
    monkeypatch.setattr(bootstrap.shutil, "which", lambda name: "/existing/gh")
    monkeypatch.setattr(
        bootstrap,
        "install_github_cli",
        lambda root: pytest.fail("Existing gh should not be downloaded"),
    )
    bootstrap.prepare_tools()
