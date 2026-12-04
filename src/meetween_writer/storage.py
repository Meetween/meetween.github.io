"""Durable local drafts and resumable publication records."""

import json
import os
import re
import threading
from pathlib import Path

from platformdirs import user_data_path

VALID_KEY = re.compile(r"^[a-zA-Z0-9_-]{1,110}$")


class Store:
    """Context: Drafts and publication progress must survive closing the writer.

    What it does: Save separate JSON records in the current account's data folder.
    Purpose: Recover work without adding draft files or credentials to the website.
    """

    def __init__(self, namespace: str, root: Path | None = None):
        if not VALID_KEY.fullmatch(namespace):
            raise ValueError("Invalid local storage namespace.")
        self.root = (root or user_data_path("meetween-writer", "Meetween")) / namespace
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()

    def path(self, kind, key):
        if kind not in ("drafts", "jobs") or not VALID_KEY.fullmatch(key):
            raise ValueError("Invalid local record identifier.")
        folder = self.root / kind
        folder.mkdir(exist_ok=True)
        return folder / f"{key}.json"

    def save(self, kind, key, value):
        with self.lock:
            path = self.path(kind, key)
            temp = path.with_suffix(".tmp")
            temp.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
            if os.name != "nt":
                temp.chmod(0o600)
            temp.replace(path)
        return value

    def get(self, kind, key):
        path = self.path(kind, key)
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None

    def update(self, kind, key, change):
        """Context: Text saves and image processing can finish at different times.

        What it does: Read and change the latest record while holding one lock.
        Purpose: A delayed image response cannot overwrite newer article text.
        """
        with self.lock:
            record = self.get(kind, key)
            if record is None:
                raise ValueError("Draft not found. Refresh the article list.")
            change(record)
            return self.save(kind, key, record)

    def all(self, kind):
        folder = self.root / kind
        if not folder.exists():
            return []
        records = [
            json.loads(p.read_text(encoding="utf-8")) for p in folder.glob("*.json")
        ]
        return sorted(
            records, key=lambda record: record.get("created", record.get("updated", ""))
        )

    def delete(self, kind, key):
        self.path(kind, key).unlink(missing_ok=True)
