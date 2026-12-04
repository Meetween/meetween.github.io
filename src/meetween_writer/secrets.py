"""Check source snapshots for recognizable credential formats without printing them."""

import re
import subprocess
from pathlib import Path

PATTERNS = {
    "Google API key": re.compile(r"AIza[0-9A-Za-z_-]{35}"),
    "GitHub token": re.compile(
        r"(?:gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,})"
    ),
    "private key": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    "AWS access key": re.compile(r"AKIA[0-9A-Z]{16}"),
    "Slack token": re.compile(r"xox[baprs]-[A-Za-z0-9-]{15,}"),
}


def check_source_secrets(root: Path):
    """Context: A source snapshot may include credentials inherited from a template.

    What it does: Check Git-listed source files for recognizable key formats.
    Purpose: Refuse a release containing a known credential without repeating its value.
    This is a focused check, not a replacement for GitHub's full secret scanning.
    """
    result = subprocess.run(
        ["git", "ls-files", "-co", "--exclude-standard", "-z"],
        cwd=root,
        capture_output=True,
        check=True,
    )
    findings = []
    for raw in set(result.stdout.split(b"\0")):
        if not raw:
            continue
        relative = Path(raw.decode("utf-8"))
        path = root / relative
        if not path.is_file():
            continue
        try:
            contents = path.read_text(encoding="utf-8")
        except UnicodeError:
            continue
        for number, line in enumerate(contents.splitlines(), 1):
            for label, pattern in PATTERNS.items():
                if pattern.search(line):
                    findings.append(f"{relative}:{number}: {label}")
    if findings:
        raise ValueError(
            "Possible credentials found; do not publish this snapshot:\n"
            + "\n".join(sorted(findings))
        )


def main():
    check_source_secrets(Path.cwd())
    print("No recognized credential formats found in the source snapshot.")
