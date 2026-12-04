"""GitHub access through the user's existing GitHub CLI authentication."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
from collections import OrderedDict

REPOSITORY = "Meetween/meetween.github.io"
SITE = "https://www.meetween.eu"


class GitHubError(RuntimeError):
    pass


class TransientGitHubError(GitHubError):
    """A network, server or rate-limit failure that is worth retrying unchanged."""


# Context: gh reports connection problems and GitHub outages only as text.
# What it does: Recognize failures that say nothing about the request itself.
# Purpose: Publication retries these automatically instead of stopping.
TRANSIENT = re.compile(
    r"HTTP 5\d\d|rate limit|timeout|timed out|connection (?:refused|reset)"
    r"|no such host|dial tcp|EOF|network is unreachable|TLS handshake",
    re.IGNORECASE,
)
BLOB_CACHE_BYTES = 64 * 1024 * 1024


class GitHub:
    """Context: The writer needs to read articles and submit approved changes.

    What it does: Ask the official GitHub CLI to make authenticated API requests.
    Purpose: Reuse the writer's sign-in without collecting passwords or tokens.
    """

    def __init__(self, repository=REPOSITORY):
        self.repository = repository
        self.prefix = f"repos/{repository}"
        self._blobs = OrderedDict()
        self._blob_bytes = 0
        self._blob_lock = threading.Lock()

    def command(self, args, payload=None):
        if not shutil.which("gh"):
            raise GitHubError(
                "Install GitHub CLI, then restart the writer. See the setup instructions."
            )
        try:
            result = subprocess.run(
                ["gh", *args],
                input=json.dumps(payload) if payload is not None else None,
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
                timeout=60,
                env={**os.environ, "GH_PROMPT_DISABLED": "1", "GH_PAGER": "cat"},
            )
        except subprocess.TimeoutExpired as exc:
            raise TransientGitHubError("GitHub did not answer in time.") from exc
        if result.returncode:
            # GitHub API errors contain no credentials; never invoke `gh auth token`.
            message = (
                result.stderr.strip() or "GitHub could not complete this request."
            )[:1800]
            error = TransientGitHubError if TRANSIENT.search(message) else GitHubError
            raise error(message)
        return json.loads(result.stdout) if result.stdout.strip() else None

    def api(self, endpoint, method="GET", payload=None):
        args = ["api", "--hostname", "github.com", endpoint, "--method", method]
        if payload is not None:
            args += ["--input", "-"]
        return self.command(args, payload)

    def pages(self, endpoint, key=None):
        results, page = [], 1
        while True:
            sep = "&" if "?" in endpoint else "?"
            data = self.api(f"{endpoint}{sep}per_page=100&page={page}")
            items = data[key] if key else data
            results.extend(items)
            if len(items) < 100:
                return results
            page += 1

    def identity(self):
        status = self.command(
            [
                "auth",
                "status",
                "--active",
                "--hostname",
                "github.com",
                "--json",
                "hosts",
            ]
        )
        accounts = status.get("hosts", {}).get("github.com", [])
        active = next((a for a in accounts if a.get("active")), None)
        if not active or active.get("state") != "success":
            raise GitHubError("Connect to GitHub to start publishing.")
        # gh stores the token in hosts.yml when a system credential store is unavailable.
        if active.get("tokenSource") != "keyring":
            raise GitHubError(
                "GitHub credentials must use your system credential store. Run gh auth login in a terminal with the keychain available; do not use --insecure-storage or a token environment variable."
            )
        user = self.api("user")["login"]
        repo = self.api(self.prefix)
        return {
            "login": user,
            "can_publish": repo.get("permissions", {}).get("push", False),
            "repository": self.repository,
        }

    def head(self):
        return self.api(f"{self.prefix}/git/ref/heads/main")["object"]["sha"]

    def tree(self, commit):
        commit_data = self.api(f"{self.prefix}/git/commits/{commit}")
        data = self.api(
            f"{self.prefix}/git/trees/{commit_data['tree']['sha']}?recursive=1"
        )
        if data.get("truncated"):
            raise GitHubError(
                "The repository is too large to inspect safely. Ask a maintainer for help."
            )
        return {
            entry["path"]: entry["sha"]
            for entry in data["tree"]
            if entry["type"] == "blob"
        }

    def blob(self, sha):
        """Context: Listing articles reads every article file and thumbnail.

        What it does: Keep recently read blobs in memory, keyed by content hash.
        Purpose: Refreshing the list does not download unchanged files again.
        """
        import base64

        with self._blob_lock:
            if sha in self._blobs:
                self._blobs.move_to_end(sha)
                return self._blobs[sha]
        content = base64.b64decode(
            self.api(f"{self.prefix}/git/blobs/{sha}")["content"]
        )
        with self._blob_lock:
            if sha not in self._blobs and len(content) <= BLOB_CACHE_BYTES:
                self._blobs[sha] = content
                self._blob_bytes += len(content)
                while self._blob_bytes > BLOB_CACHE_BYTES:
                    _, old = self._blobs.popitem(last=False)
                    self._blob_bytes -= len(old)
        return content

    def snapshot(self, article_id, commit=None):
        from .content import ROOT

        tree = self.tree(commit or self.head())
        prefix = f"{ROOT}/{article_id}/"
        return {path: sha for path, sha in tree.items() if path.startswith(prefix)}

    def files(self, article_id):
        hashes = self.snapshot(article_id)
        return hashes, {path: self.blob(sha) for path, sha in hashes.items()}

    def commit(self, base, files, message):
        base_tree = self.api(f"{self.prefix}/git/commits/{base}")["tree"]["sha"]
        entries = []
        for path, content in files.items():
            sha = None
            if content is not None:
                sha = self.api(
                    f"{self.prefix}/git/blobs",
                    "POST",
                    {"content": content, "encoding": "base64"},
                )["sha"]
            entries.append({"path": path, "mode": "100644", "type": "blob", "sha": sha})
        tree = self.api(
            f"{self.prefix}/git/trees",
            "POST",
            {"base_tree": base_tree, "tree": entries},
        )["sha"]
        return self.api(
            f"{self.prefix}/git/commits",
            "POST",
            {"message": message, "tree": tree, "parents": [base]},
        )["sha"]
