"""Kutu's helper programs: yt-dlp, FFmpeg (+ffprobe), Deno.

Kutu keeps its own copies in %LOCALAPPDATA%\\Kutu\\bin, downloads them on first run,
and keeps them current. On Windows only those copies are used (a yt-dlp from pip or an old FFmpeg
on PATH can't be updated or trusted to have the right encoders); elsewhere PATH is used.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import hashlib
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import time
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Callable, Optional

IS_WIN = os.name == "nt"
NO_WINDOW = 0x08000000 if IS_WIN else 0
from .ffmpeg_store import FFmpegStore
from . import REPO_URL, __version__

UA = {"User-Agent": f"Kutu/{__version__} ({REPO_URL}) media toolbox"}

SOURCES = {
    "yt-dlp": ("https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe", None),
    "ffmpeg": ("https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip", ["ffmpeg.exe", "ffprobe.exe"]),
    "deno": ("https://github.com/denoland/deno/releases/latest/download/deno-x86_64-pc-windows-msvc.zip", ["deno.exe"]),
}
# Every download is checked against the SHA-256 its publisher lists next to it.
CHECKSUMS = {
    "yt-dlp": "https://github.com/yt-dlp/yt-dlp/releases/latest/download/SHA2-256SUMS",
    "ffmpeg": "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip.sha256",
    "deno": "https://github.com/denoland/deno/releases/latest/download/deno-x86_64-pc-windows-msvc.zip.sha256sum",
}
APPROX_MB = {"yt-dlp": 23, "ffmpeg": 100, "deno": 45}
FFMPEG_VERSION_URL = "https://www.gyan.dev/ffmpeg/builds/release-version"
# gyan.dev's own server can crawl (110 KB/s from Türkiye: 18 minutes for FFmpeg), so the zip comes from Gyan's
# GitHub copy of the same release (byte-identical), checked against the checksum gyan.dev publishes.
# If GitHub doesn't have that version yet, it comes from gyan.dev as before.
FFMPEG_GITHUB = "https://github.com/GyanD/codexffmpeg/releases/download/{v}/ffmpeg-{v}-essentials_build.zip"
FFMPEG_SUM = "https://www.gyan.dev/ffmpeg/builds/packages/ffmpeg-{v}-essentials_build.zip.sha256"
# When gyan.dev doesn't answer at all (it was down for minutes in testing, failing two builds), the version and
# the checksum come from GitHub's API for Gyan's release instead: GitHub computes a SHA-256 of every file
# uploaded to a release. gyan.dev stays the first choice, as the independent source.
FFMPEG_GITHUB_API = "https://api.github.com/repos/GyanD/codexffmpeg/releases/"
_VERSION_RE = re.compile(r"[\w.\-]{1,40}")


def _ffmpeg_github_release(version: Optional[str] = None) -> Optional[tuple[str, str]]:
    """(version, sha256) of Gyan's essentials build on GitHub: that version, or the latest. None if unknown."""
    code, text = http_text(FFMPEG_GITHUB_API + (f"tags/{version}" if version else "latest"))
    if code != 200:
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return None
    tag = str(data.get("tag_name") or "")
    if not _VERSION_RE.fullmatch(tag) or (version and tag != version):
        return None
    want = f"ffmpeg-{tag}-essentials_build.zip"
    for a in data.get("assets") or []:
        digest = str(a.get("digest") or "")
        if a.get("name") == want and re.fullmatch(r"sha256:[0-9a-fA-F]{64}", digest):
            return tag, digest.split(":", 1)[1].lower()
    return None


def ffmpeg_latest() -> Optional[str]:
    """The newest FFmpeg release version: gyan.dev's word, or GitHub's when gyan.dev doesn't answer."""
    code, text = http_text(FFMPEG_VERSION_URL)
    if code == 200 and _VERSION_RE.fullmatch(text.strip()):
        return text.strip()
    gh = _ffmpeg_github_release()
    return gh[0] if gh else None


def data_dir() -> Path:
    if IS_WIN:
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    d = base / "Kutu"
    d.mkdir(parents=True, exist_ok=True)
    return d


def app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


def _exe(name: str) -> str:
    return name + (".exe" if IS_WIN else "")


def _tempdir(parent: Path):
    """A scratch folder next to bin (same drive, so moving files out is instant). Cleanup errors are
    ignored: Windows Defender often still has a fresh download open for a moment."""
    try:
        return tempfile.TemporaryDirectory(dir=parent, prefix="dl-", ignore_cleanup_errors=True)
    except TypeError:  # Python < 3.10; apply_staged() sweeps leftovers anyway
        return tempfile.TemporaryDirectory(dir=parent, prefix="dl-")


def _run(cmd: list[str], timeout: int = 120) -> tuple[Optional[int], str]:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           creationflags=NO_WINDOW, timeout=timeout, stdin=subprocess.DEVNULL)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except (OSError, subprocess.TimeoutExpired) as e:
        # No exit code means the probe itself was inconclusive.
        if getattr(e, "winerror", None) in (193, 216):  # invalid executable
            return 1, str(e)
        return None, str(e)


def _version(path, name: str) -> str:
    if not path or not Path(path).is_file():
        return ""
    args = {"yt-dlp": ["--ignore-config", "--version"], "deno": ["--version"]}.get(name, ["-version"])
    for timeout in ((15, 30) if name == "yt-dlp" else (8, 15)):
        code, out = _run([str(path), *args], timeout=timeout)
        if code is not None:
            break
    else:
        raise TimeoutError(f"Could not check {name}")
    if code:
        return ""
    for line in out.splitlines():
        if name in ("ffmpeg", "ffprobe") and not line.startswith(name + " version "):
            continue
        if name == "deno" and not line.startswith("deno "):
            continue
        if version := short_version(line):
            return version
    return ""


def _pair_version(folder: Path) -> str:
    version = _version(folder / _exe("ffmpeg"), "ffmpeg")
    return version if version and version == _version(folder / _exe("ffprobe"), "ffprobe") else ""


HELPERS = {"yt-dlp": "yt-dlp", "ffmpeg": "FFmpeg", "deno": "Deno"}


@dataclass
class Helper:
    version: str = ""
    activity: str = ""
    failed: bool = False
    staged: str = ""
    missing_member: str = ""

    def status(self, health):
        if self.activity:
            return self.activity
        if health != "ready":
            return health
        if self.failed:
            return "failed"
        return "staged" if self.staged else "ready"


class Tools:
    def __init__(self):
        self.bin = Path(os.environ.get("KUTU_BIN") or data_dir() / "bin")  # KUTU_BIN: tests reuse installed helpers
        self.helpers = {name: Helper() for name in HELPERS}
        self.bad = set()
        self.unconfirmed = set()
        self.deferred = False
        self._pair_present = False
        self.pair = None
        self.activation_failed = False
        self.bin.mkdir(parents=True, exist_ok=True)
        self.refresh()

    # ------------------------------------------------------------------ finding
    def _find(self, name: str) -> Optional[str]:
        """Kutu's own copies only (on Windows, where it can install them): a yt-dlp from pip or an old
        FFmpeg somewhere on PATH can't be updated or trusted to have the encoders Kutu expects."""
        for d in (self.bin, app_dir() / "bin", app_dir()):
            p = d / _exe(name)
            if p.is_file():
                return str(p)
        return None if self.can_install() else shutil.which(name)

    @property
    def store(self):
        return FFmpegStore(self.bin, (_exe("ffmpeg"), _exe("ffprobe")), _pair_version)

    def refresh(self):
        self.ytdlp = None if "yt-dlp" in self.bad else self._find("yt-dlp")
        folder = self.pair or self.store.active()
        if "ffmpeg" in self.bad:
            self.ffmpeg = self.ffprobe = None
        elif folder != self.bin:
            self.ffmpeg, self.ffprobe = (str(folder / name) if (folder / name).is_file() else None
                                         for name in self.store.names)
        else:
            self.ffmpeg = self._find("ffmpeg")
            self.ffprobe = self._find("ffprobe")
        # Keep filesystem checks out of paint, resize and language-change handlers.
        pair = self.helpers["ffmpeg"]
        pair.missing_member = ""
        if not (self.ffmpeg and self.ffprobe):
            ff, probe = ((folder / f).is_file() for f in self.store.names)
            if ff != probe:
                pair.missing_member = "FFprobe" if ff else "FFmpeg"
            self._pair_present = ff or probe
            pair.version = ""
        self.deno = None if "deno" in self.bad else self._find("deno")
        self.node = None if (self.deno or self.can_install()) else shutil.which("node")

    def managed(self, path: Optional[str]) -> bool:
        return bool(path) and Path(path).parent in (self.bin, self.pair, self.store.active())

    def startup(self):
        """Run once on a background thread, before any job or GPU probe uses the helpers."""
        with ThreadPoolExecutor(max_workers=2) as pool:
            checks = {name: pool.submit(_version, path, name) for name, path in
                      (("yt-dlp", self.ytdlp), ("deno", self.deno)) if path}
            try:
                self.activation_failed = self.apply_staged() is False and not self.deferred
            except Exception:
                self.unconfirmed.add("ffmpeg")
            for name, check in checks.items():
                try:
                    version = check.result()
                except Exception:
                    self.unconfirmed.add(name)
                else:
                    self.helpers[name].version = version
                    if not version:
                        self.bad.add(name)
        self.refresh()
        if self.ffmpeg and not self.can_install() and not self.pair:
            try:
                version = _version(self.ffmpeg, "ffmpeg")
                if version and version == _version(self.ffprobe, "ffprobe"):
                    self.helpers["ffmpeg"].version = version
                else:
                    self.unconfirmed.add("ffmpeg")
            except Exception:
                self.unconfirmed.add("ffmpeg")
        return self

    def health(self, name):
        if name in self.unconfirmed:
            return "unknown"
        if name == "ffmpeg":
            if self.ffmpeg and self.ffprobe:
                return "ready"
            return "broken" if self._pair_present or self.ffmpeg or self.ffprobe else "missing"
        if name in self.bad:
            return "broken"
        if name == "deno" and self.node and not self.deno:
            return "fallback"
        return "ready" if (self.deno if name == "deno" else self.ytdlp) else "missing"

    def recheck(self, name):
        """Probe only. A retry must never activate staged FFmpeg during a job."""
        paths = {"yt-dlp": self.ytdlp, "deno": self.deno, "ffmpeg": self.ffmpeg}
        try:
            version = _version(paths[name], name)
            if name == "ffmpeg" and version and _version(self.ffprobe, "ffprobe") != version:
                version = ""
        except Exception:
            self.unconfirmed.add(name)
            return
        self.unconfirmed.discard(name)
        self.helpers[name].version = version
        if not version:
            self.bad.add(name)
            self.refresh()

    def missing(self) -> list[str]:
        """Required helpers that are missing, all at once (never one round-trip at a time)."""
        out = []
        if not self.ytdlp:
            out.append("yt-dlp")
        if not (self.ffmpeg and self.ffprobe):
            out.append("ffmpeg")
        return out

    def missing_optional(self) -> list[str]:
        return [] if (self.deno or self.node) else ["deno"]

    def js_args(self) -> list[str]:
        if self.deno:
            return ["--js-runtimes", f"deno:{self.deno}"]
        if self.node:
            return ["--js-runtimes", f"node:{self.node}"]
        return []

    @staticmethod
    def can_install() -> bool:
        return IS_WIN

    # ------------------------------------------------------------------ installing
    def install(self, names: list[str], on_progress: Callable[[str, object], None],  # a percentage, None, or "done"

                cancelled: Callable[[], bool] = lambda: False):
        for name in names:
            url, members = SOURCES[name]
            on_progress(name, 0)
            if name == "ffmpeg":
                if self.deferred:
                    raise ActivationDeferred()
                self._stage_ffmpeg(lambda p: on_progress(name, p), cancelled)
                activated = self.apply_staged()
                if self.deferred:
                    raise ActivationDeferred()
                if activated is False or "ffmpeg" in self.bad:
                    raise OSError("FFmpeg")
                self.activation_failed = False
            else:
                with _tempdir(self.bin.parent) as tmp:
                    fname = Path(tmp) / url.rsplit("/", 1)[-1]
                    download(url, fname, lambda p: on_progress(name, p), cancelled)
                    verify(fname, CHECKSUMS[name])
                    if members is None:
                        os.replace(fname, self.bin / _exe(name))
                    else:
                        extract(fname, members, self.bin)
                try:
                    self.helpers[name].version = _version(self.bin / _exe(name), name)
                except TimeoutError:
                    # The archive passed verification and the executable was replaced.
                    # A slow version probe warrants a recheck, not another download.
                    self.bad.discard(name)
                    self.unconfirmed.add(name)
                    self.helpers[name].version = ""
                    self.helpers[name].failed = False
                    on_progress(name, "done")
                    continue
                except Exception:
                    self.bad.discard(name)
                    self.unconfirmed.add(name)
                    raise
                if not self.helpers[name].version:
                    self.bad.add(name)
                    raise OSError(name)
                self.bad.discard(name)
            self.unconfirmed.discard(name)
            self.helpers[name].failed = False
            on_progress(name, "done")  # downloaded, checked and in place
        self.refresh()

    def _get_ffmpeg(self, dest: Path, on_pct: Callable[[Optional[float]], None],
                    cancelled: Callable[[], bool] = lambda: False, version: Optional[str] = None) -> Optional[str]:
        """FFmpeg + ffprobe into dest. Returns the version it got (None if gyan.dev didn't say)."""
        if version is None:
            version = ffmpeg_latest()
        if version and not _VERSION_RE.fullmatch(version):
            version = None
        members = SOURCES["ffmpeg"][1]
        with _tempdir(self.bin.parent) as tmp:
            if version:
                z = Path(tmp) / f"ffmpeg-{version}-essentials_build.zip"
                try:
                    download(FFMPEG_GITHUB.format(v=version), z, on_pct, cancelled)
                except DownloadCancelled:
                    raise
                except Exception:
                    z = None  # not on GitHub (yet) or GitHub unreachable: gyan.dev below
                if z:
                    gh = lambda: (_ffmpeg_github_release(version) or (None, None))[1]  # only asked if gyan.dev is silent
                    verify(z, [FFMPEG_SUM.format(v=version), CHECKSUMS["ffmpeg"]], fallback=gh)
                    extract(z, members, dest)
                    return version
            z = Path(tmp) / SOURCES["ffmpeg"][0].rsplit("/", 1)[-1]
            download(SOURCES["ffmpeg"][0], z, on_pct, cancelled)
            verify(z, CHECKSUMS["ffmpeg"])
            extract(z, members, dest)
        return version

    def apply_staged(self):
        """Updates downloaded last time are swapped in at startup, before anything runs."""
        for old in self.bin.parent.glob("dl-*"):  # scratch folders a crash or a busy antivirus left behind
            shutil.rmtree(old, ignore_errors=True)
        for half in self.bin.glob("*.new"):  # an unpacking cut short by quitting: the real file was never touched
            try:
                half.unlink()
            except OSError:
                pass
        store = self.store
        self.pair, ok = store.recover()
        self.deferred = store.deferred
        self.helpers["ffmpeg"].version = store.selected_version
        self.helpers["ffmpeg"].staged = ""
        if not self.pair and not self.can_install() and self.ffmpeg and self.ffprobe and not self.managed(self.ffmpeg):
            # System helpers on Linux are not managed by Kutu.
            return ok
        if self.pair:
            self.bad.discard("ffmpeg")
            self.unconfirmed.discard("ffmpeg")
        else:
            self.bad.add("ffmpeg")
        self.refresh()
        return ok

    def _stage_ffmpeg(self, progress, cancelled=lambda: False, version=None):
        store = self.store
        if store.stage.exists():
            shutil.rmtree(store.stage)
        store.stage.mkdir()
        actual = self._get_ffmpeg(store.stage, progress, cancelled, version=version)
        store.seal(actual)

    def _update_ffmpeg(self, on_msg):
        latest = ffmpeg_latest()
        if not latest:
            raise OSError("Could not check FFmpeg version")
        store = self.store
        if latest not in (store.version(self.pair or store.active()), store.version(store.stage)):
            self.helpers["ffmpeg"].staged = ""
            on_msg("upd_ffmpeg", latest)
            self._stage_ffmpeg(lambda p: None, version=latest)
            on_msg("upd_ffmpeg_staged", latest)

    # ------------------------------------------------------------------ updating
    def update(self, full: bool, on_msg: Callable[[str, str], None], on_ready: Callable[[], None] = lambda: None,
               *, only: Optional[str] = None):
        """yt-dlp every check (sites break often), Deno when full=True (daily). Then on_ready(): downloads
        can start. A new FFmpeg (full=True) is fetched after that, into bin/staged, swapped in at the next
        start: it's 100 MB and nothing needs to wait for it. on_msg(key, detail)."""
        failures = []
        if self.activation_failed and only in (None, "ffmpeg"):
            failures.append("FFmpeg")
            self.activation_failed = False
        if only in (None, "yt-dlp") and self.ytdlp:
            on_msg("upd_ytdlp", "")
            code, out = _run([self.ytdlp, "--ignore-config", "-U"], timeout=180)
            if code != 0:
                failures.append("yt-dlp")
            else:
                self.unconfirmed.discard("yt-dlp")
                if "Updated yt-dlp to" in out:
                    version = short_version(out.split("Updated yt-dlp to", 1)[1].strip())
                    self.helpers["yt-dlp"].version = version
                    on_msg("upd_ytdlp_done", version)
        if only in (None, "deno") and full and self.managed(self.deno):
            on_msg("_deno", "")
            code, out = _run([self.deno, "upgrade"], timeout=180)
            if code != 0:
                failures.append("Deno")
            else:
                self.unconfirmed.discard("deno")
                if "Upgraded" in out:
                    self.helpers["deno"].version = short_version(out.split("Upgraded", 1)[1])
                    on_msg("upd_deno_done", "")
        on_ready()
        if (only in (None, "ffmpeg") and full and self.managed(self.ffmpeg) and IS_WIN and not self.deferred
                and "FFmpeg" not in failures and "ffmpeg" not in self.unconfirmed):
            try:
                on_msg("_ffcheck", "")
                self._update_ffmpeg(on_msg)
            except Exception:
                failures.append("FFmpeg")
        return failures


def short_version(output: str) -> str:
    """The plain version number from a helper's --version output, '' if there isn't one.
    "ffmpeg version 9.1-essentials_build-www.gyan.dev Copyright..." -> "9.1"
    "deno 2.5.6 (stable, release, x86_64-pc-windows-msvc)" -> "2.5.6";  "2026.11.23" -> "2026.11.23" """
    first = (output or "").strip().splitlines()[0] if (output or "").strip() else ""
    m = re.search(r"(?<![\w.])(\d+(?:\.\d+)+)", first)
    return m.group(1) if m else ""


# ---------------------------------------------------------------------- net helpers
# Python's own certificate check only trusts what's already in Windows' certificate store. A fresh Windows
# keeps that store nearly empty and fills it on demand, but only for programs that ask Windows to check
# (browsers do, Python doesn't), so Kutu's first download failed on new PCs. truststore makes Python ask
# Windows, like a browser; certifi's own list is the fallback if Windows still says no.
_contexts: dict[str, Optional[ssl.SSLContext]] = {}


def _context(kind: str) -> Optional[ssl.SSLContext]:
    if kind not in _contexts:
        ctx = None
        try:
            if kind == "system":
                import truststore
                ctx = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            else:
                import certifi
                ctx = ssl.create_default_context(cafile=certifi.where())
        except Exception:
            ctx = None
        _contexts[kind] = ctx
    return _contexts[kind]


def _cert_error(e: BaseException) -> bool:
    reason = getattr(e, "reason", e)
    return isinstance(reason, ssl.SSLCertVerificationError) or "CERTIFICATE_VERIFY_FAILED" in str(e)


def is_offline(e: BaseException) -> bool:
    """No connection at all (no internet, DNS down, timed out), as opposed to a site that answered with an error
    or a certificate that failed: those keep their own message, since 'check your internet' wouldn't help."""
    import socket
    if isinstance(e, urllib.error.HTTPError) or _cert_error(e):
        return False
    reason = getattr(e, "reason", e)
    return isinstance(reason, (socket.gaierror, socket.timeout, TimeoutError, ConnectionError)) or (
        isinstance(e, urllib.error.URLError) and isinstance(reason, OSError))


TRANSIENT = {429, 500, 502, 503, 504}  # "busy, try again": gyan.dev answered 503 in a Sandbox test


def urlopen(url: str, timeout: int, tries: int = 3):
    """urllib's urlopen with Kutu's user agent and the certificate checks above. A busy server or a dropped
    connection gets two more tries a moment apart; anything else (404, a bad certificate) fails at once."""
    for attempt in range(tries):
        try:
            return _urlopen_once(url, timeout)
        except urllib.error.HTTPError as e:
            if e.code not in TRANSIENT or attempt == tries - 1:
                raise
        except Exception as e:
            if not is_offline(e) or attempt == tries - 1:
                raise
        time.sleep((1, 3)[min(attempt, 1)])


def _urlopen_once(url: str, timeout: int):
    req = urllib.request.Request(url, headers=UA)
    first = _context("system")
    try:
        return urllib.request.urlopen(req, timeout=timeout, context=first)
    except Exception as e:
        backup = _context("bundled")
        if not (_cert_error(e) and backup):
            raise
        return urllib.request.urlopen(req, timeout=timeout, context=backup)


def http_text(url: str, timeout: int = 15) -> tuple[int, str]:
    try:
        with urlopen(url, timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except Exception as e:
        return 0, str(e)


def http_bytes(url: str, timeout: int = 15, limit: int = 5_000_000) -> Optional[bytes]:
    try:
        with urlopen(url, timeout) as r:
            return r.read(limit)
    except Exception:
        return None


class DownloadCancelled(Exception):
    pass


class ActivationDeferred(OSError):
    """Keep the downloaded pair for the next start."""


class ChecksumError(Exception):
    pass


def expected_sha256(text: str, filename: str) -> Optional[str]:
    """Understands the three formats publishers use: 'HASH  name' lines (yt-dlp),
    a bare hash (gyan.dev) and PowerShell's 'Hash : HASH' (Deno)."""
    hits = []
    for line in text.splitlines():
        m = re.search(r"\b([0-9a-fA-F]{64})\b", line)
        if m:
            hits.append((m.group(1).lower(), line))
    for h, line in hits:
        if re.search(r"[\s*/\\]" + re.escape(filename) + r"\s*$", line):
            return h
    return hits[0][0] if len(hits) == 1 else None


def verify(path: Path, checksum_url, fallback: Optional[Callable[[], Optional[str]]] = None):
    """checksum_url: one URL, or several to try in order until one gives a checksum. fallback: asked for the
    expected SHA-256 only if none of them answered (a checksum that doesn't match never falls back)."""
    want = None
    for url in [checksum_url] if isinstance(checksum_url, str) else checksum_url:
        code, text = http_text(url)
        want = expected_sha256(text, path.name) if code == 200 else None
        if want:
            break
    if not want and fallback:
        want = (fallback() or "").lower() or None
    if not want:
        raise ChecksumError(f"couldn't get the official checksum for {path.name}")
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    if h.hexdigest() != want:
        raise ChecksumError(f"{path.name} doesn't match its official checksum; nothing was installed")


def kill_tree(proc: subprocess.Popen):
    """Stop a process *and* everything it started (yt-dlp runs FFmpeg to merge streams)."""
    if proc.poll() is not None:
        return
    if IS_WIN:
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True,
                       creationflags=NO_WINDOW)
    else:
        try:
            os.killpg(proc.pid, 15)
        except (OSError, AttributeError):
            proc.terminate()


def download(url: str, dest: Path, on_pct: Callable[[Optional[float]], None],
             cancelled: Callable[[], bool] = lambda: False):
    tmp = dest.with_suffix(dest.suffix + ".part")
    with urlopen(url, 30) as r, open(tmp, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        while True:
            if cancelled():
                raise DownloadCancelled()
            chunk = r.read(1 << 16)
            if not chunk:
                break
            f.write(chunk)
            done += len(chunk)
            on_pct(done / total * 100 if total else None)
    os.replace(tmp, dest)


def extract(zip_path: Path, members: list[str], dest_dir: Path):
    wanted = {m.lower() for m in members}
    found = set()
    with zipfile.ZipFile(zip_path) as z:
        for info in z.infolist():
            base = info.filename.rsplit("/", 1)[-1].lower()
            if base in wanted and not info.is_dir():
                target = dest_dir / base
                with z.open(info) as src, open(str(target) + ".new", "wb") as dst:
                    shutil.copyfileobj(src, dst)
                os.replace(str(target) + ".new", target)
                found.add(base)
    if found != wanted:
        raise RuntimeError(f"{zip_path.name} did not contain {sorted(wanted - found)}")
