"""Keep FFmpeg and FFprobe together. Only startup and explicit setup activate a build."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import time
from pathlib import Path


def _retry_locked(action):
    for delay in (0.1, 0.25, 0.5):
        try:
            return action()
        except PermissionError:
            time.sleep(delay)
    return action()


def _write(path: Path, data: dict):
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(data, f)
        f.flush()
        os.fsync(f.fileno())
    _retry_locked(lambda: os.replace(tmp, path))


def _read(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (FileNotFoundError, ValueError, RecursionError):
        return {}


def _digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


class FFmpegStore:
    def __init__(self, folder: Path, names: tuple[str, str], probe):
        self.legacy = folder
        self.root = folder / "ffmpeg-versions"
        self.pointer = self.root / "active.json"
        self.stage = folder / "staged"
        self.names = names
        self.probe = probe
        self.deferred = False
        self.selected_version = ""

    def active(self) -> Path:
        try:
            name = _read(self.pointer).get("directory")
        except OSError:
            return self.legacy
        if isinstance(name, str) and re.fullmatch(r"build-[0-9]{1,22}", name):
            return self.root / name
        return self.legacy

    def version(self, folder: Path) -> str:
        if folder == self.legacy:
            try:
                return (folder / "ffmpeg.version").read_text(encoding="utf-8").strip()
            except (OSError, UnicodeError):
                return ""
        return _read(folder / "ready.json").get("version", "")

    def _files(self, folder):
        return {name: _digest(folder / name) for name in self.names}

    def seal(self, version: str | None):
        # Called only after verification of the downloaded archive. A legacy stage
        # has its own completion marker written by the previous Kutu release.
        actual = self.probe(self.stage)
        if not actual or (version and version != actual):
            raise ValueError("FFmpeg and FFprobe did not report the expected version")
        _write(self.stage / "ready.json", {"version": actual, "files": self._files(self.stage)})

    def _verified_version(self, folder: Path) -> str:
        manifest = _read(folder / "ready.json")
        try:
            version = manifest.get("version")
            if version and manifest.get("files") == self._files(folder) and self.probe(folder) == version:
                return version
        except FileNotFoundError:
            pass
        return ""

    def _builds(self):
        return sorted((p for p in self.root.glob("build-*")
                       if re.fullmatch(r"build-[0-9]{1,22}", p.name) and p.is_dir()),
                      key=lambda p: int(p.name[6:]), reverse=True)

    def recover(self) -> tuple[Path | None, bool]:
        """Return a healthy directory and whether activation succeeded.
        A crash after the directory move but before the pointer write leaves a
        complete unreferenced build. Its sequence number makes it retryable.
        """
        staged_version = ""
        current = self.active()
        builds = self._builds()
        ok = True
        verified = None
        self.selected_version = ""
        self.deferred = False
        if self.stage.is_dir():
            try:
                marker = self.stage / "ffmpeg.version"
                if not (self.stage / "ready.json").exists() and marker.is_file():
                    version = marker.read_text(encoding="utf-8").strip()
                    if version:
                        self.seal(version)
                if not (self.stage / "ready.json").exists():
                    # Interrupted before verification completed. Nothing was activated.
                    shutil.rmtree(self.stage, ignore_errors=True)
                elif staged_version := self._verified_version(self.stage):
                    self.root.mkdir(exist_ok=True)
                    seq = max(time.time_ns(), int(builds[0].name[6:]) + 1 if builds else 0)
                    dest = self.root / f"build-{seq}"
                    _retry_locked(lambda: self.stage.rename(dest))
                    builds.insert(0, dest)
                    verified = dest
                else:
                    shutil.rmtree(self.stage, ignore_errors=True)
                    ok = False
            except ValueError:
                shutil.rmtree(self.stage, ignore_errors=True)
                ok = False
            except OSError:
                self.deferred = True
                ok = False  # leave the complete stage for retry

        for candidate in builds:
            try:
                # The staged directory changed names. Reuse its verified result only
                # for that candidate, never for an older build selected after a lock.
                version = staged_version if candidate == verified else self._verified_version(candidate)
                if not version:
                    continue
            except OSError:
                if candidate == current:
                    raise  # cannot diagnose the active pair
                self.deferred = True
                ok = False
                continue
            if candidate != current:
                try:
                    _write(self.pointer, {"directory": candidate.name})
                except OSError:
                    self.deferred = True
                    ok = False
                    continue
            if ok:
                # Only after a verified selection. Locked leftovers wait for next startup.
                for old in builds:
                    if old != candidate:
                        shutil.rmtree(old, ignore_errors=True)
                for name in (*self.names, "ffmpeg.version"):
                    try:
                        (self.legacy / name).unlink(missing_ok=True)
                    except OSError:
                        pass
            self.selected_version = version
            return candidate, ok
        self.selected_version = self.probe(self.legacy)
        return (self.legacy if self.selected_version else None), ok
