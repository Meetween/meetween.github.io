import subprocess

import pytest

from meetween_writer.secrets import check_source_secrets


def test_source_snapshot_check_includes_untracked_files_and_redacts_values(tmp_path):
    subprocess.run(["git", "init", str(tmp_path)], check=True, capture_output=True)
    value = "AIza" + "A" * 35
    (tmp_path / "settings.toml").write_text('map_api_key = "' + value + '"\n')
    with pytest.raises(ValueError) as caught:
        check_source_secrets(tmp_path)
    assert "settings.toml:1: Google API key" in str(caught.value)
    assert value not in str(caught.value)
    (tmp_path / "settings.toml").write_text('map_api_key = ""\n')
    check_source_secrets(tmp_path)
