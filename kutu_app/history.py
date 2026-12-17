"""Download/convert history, stored in %LOCALAPPDATA%\\Kutu (never re-downloads anything).

history.json  — the entries
thumbs/<id>.jpg — small thumbnail saved once, when the job ran
logs/<id>.txt — the Details log of that job
"""
from __future__ import annotations

import json
import os
import re
import shutil
import time
import uuid
from pathlib import Path
from typing import Optional

from .tools import data_dir

MAX_ENTRIES = 300


def _valid_entry(e) -> bool:
    if not isinstance(e, dict) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", str(e.get("id", ""))):
        return False
    if not all(isinstance(e.get(k, ""), str) for k in
               ("id", "title", "orig_title", "source", "format", "status", "quality", "kind", "error", "cut")):
        return False
    files = e.get("files", [])
    return (isinstance(files, list) and all(isinstance(f, str) for f in files)
            and all(isinstance(e.get(k, 0), (int, float)) and 0 <= e.get(k, 0) < 10**11
                    for k in ("time", "speed", "skipped", "count", "fit")))


class History:
    def __init__(self, root: Optional[Path] = None):
        self.root = root or data_dir()
        self.file = self.root / "history.json"
        self.logs = self.root / "logs"
        self.thumbs = self.root / "thumbs"
        self.logs.mkdir(parents=True, exist_ok=True)
        self.thumbs.mkdir(parents=True, exist_ok=True)
        self.entries: list[dict] = self._load()
        changed = False
        for e in self.entries:  # Kutu was closed mid-job
            if e.get("status") in ("running", "queued"):
                e["status"], e["error"] = "failed", "err_interrupted"
                changed = True
        if changed:
            self.save()

    def _load(self) -> list[dict]:
        try:
            data = json.loads(self.file.read_text(encoding="utf-8"))
        except OSError:
            return []
        except (ValueError, RecursionError):
            data = None
        valid = [e for e in data if _valid_entry(e)] if isinstance(data, list) else []
        if valid != data:
            # Preserve the original before the next write replaces it.
            try:
                shutil.copyfile(self.file, self.file.with_suffix(".damaged.json"))
            except OSError:
                pass
        return valid

    version = 0  # bumps on every change: lists rebuild only when something actually changed

    def save(self) -> bool:
        self.version += 1
        tmp = self.file.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(self.entries, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, self.file)
        except OSError:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            return False
        return True

    def add(self, **fields) -> dict:
        e = {"id": uuid.uuid4().hex[:12], "time": time.time(), "status": "running", "files": [], **fields}
        self.entries.insert(0, e)
        self._trim()
        self.save()
        return e

    def _trim(self):
        # A live job must remain addressable even when the queue exceeds the cap.
        for i in range(len(self.entries) - 1, -1, -1):
            if len(self.entries) <= MAX_ENTRIES:
                break
            if self.entries[i].get("status") not in ("running", "queued"):
                self._drop_files(self.entries.pop(i))

    def update(self, eid: str, **fields):
        for e in self.entries:
            if e["id"] == eid:
                if fields.get("status") in ("running", "ok", "failed", "cancelled"):
                    # The displayed time belongs to the current state.
                    e.setdefault("queued_at", e.get("time"))
                    fields.setdefault("time", time.time())
                e.update(fields)
                if "status" in fields:
                    self.entries.sort(key=lambda item: (item.get("status") in ("queued", "running"),
                                                        item.get("time", 0)), reverse=True)
                self._trim()
                break
        self.save()

    def remove(self, eid: str):
        """Forget one entry (and its log/thumbnail). The downloaded file itself is never touched."""
        return self._forget([e for e in self.entries if e["id"] == eid])

    def clear(self):
        if not self._forget(list(self.entries)):
            return False
        try:
            self.file.with_suffix(".damaged.json").unlink(missing_ok=True)
        except OSError:
            return False
        return True

    def _forget(self, removed: list[dict]) -> bool:
        previous = self.entries
        ids = {e["id"] for e in removed}
        self.entries = [e for e in previous if e["id"] not in ids]
        if not self.save():
            self.entries = previous
            return False
        ok = True
        for e in removed:
            ok = self._drop_files(e) and ok
        return ok

    def _drop_files(self, e: dict):
        ok = True
        for p in (self.log_path(e["id"]), self.thumb_path(e["id"])):
            try:
                p.unlink(missing_ok=True)
            except OSError:
                ok = False
        return ok

    def log_path(self, eid: str) -> Path:
        return self.logs / f"{eid}.txt"

    def save_thumb(self, eid: str, data: bytes) -> bool:
        try:
            self.thumb_path(eid).write_bytes(data)
        except OSError:
            return False  # optional preview, never block the underlying job
        return True

    def thumb_path(self, eid: str) -> Path:
        return self.thumbs / f"{eid}.jpg"
