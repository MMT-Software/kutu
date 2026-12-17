"""Kutu's own updates (yt-dlp and FFmpeg are tools.py's job).

Asks GitHub for the latest release, and on the user's click downloads its installer, checks it and runs it
quietly: the installer waits for Kutu to close, replaces it and starts it again.

Checks before anything runs:
- the installer comes from this repo's GitHub releases, over HTTPS
- its SHA-256 matches the checksum file published with the release (no checksum file: no update)
- if this Kutu is code-signed, the installer must be signed by the same publisher
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from . import RELEASES_API, __version__
from .tools import IS_WIN, ChecksumError, data_dir, download, http_text, verify

INSTALLER_RE = re.compile(r"^Kutu-Setup(-[\w.\-]+)?\.exe$", re.I)  # Kutu-Setup.exe (an older name had the version)
CHECKSUM_NAMES = ("SHA256SUMS", "SHA256SUMS.txt", "checksums.txt")
NO_WINDOW = 0x08000000 if IS_WIN else 0


def parse_version(text: str) -> Optional[tuple[int, int, int]]:
    m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", (text or "").strip())
    return tuple(int(x) for x in m.groups()) if m else None


@dataclass
class Release:
    version: str          # "1.1.0"
    page: str             # the release page (release notes)
    installer_url: str = ""
    installer_name: str = ""
    checksum_url: str = ""

    @property
    def can_install(self) -> bool:
        return bool(self.installer_url and self.checksum_url)


def latest_release(fetch: Callable[[str], tuple[int, str]] = http_text) -> Optional[Release]:
    """The newest published release if it's newer than this Kutu, else None. Never raises."""
    return check_release(fetch)[1]


def check_release(fetch=http_text) -> tuple[bool, Optional[Release]]:
    """Only a successful response with a valid version can clear a remembered notice."""
    try:
        code, text = fetch(RELEASES_API)
        if code != 200:
            return False, None
        data = json.loads(text)
        if data.get("draft") or data.get("prerelease"):
            return False, None
        ver = parse_version(data.get("tag_name", ""))
        mine = parse_version(__version__)
        if ver and mine and ver <= mine:
            return True, None
        if not ver or not mine:
            return False, None
        rel = Release(version=".".join(map(str, ver)), page=data.get("html_url") or "")
        assets = {a.get("name", ""): a.get("browser_download_url", "") for a in data.get("assets", [])
                  if (a.get("browser_download_url") or "").startswith("https://github.com/")}
        for name, url in assets.items():
            if INSTALLER_RE.match(name):
                rel.installer_url, rel.installer_name = url, name
        for name in (rel.installer_name + ".sha256",) + CHECKSUM_NAMES if rel.installer_name else ():
            if name in assets:
                rel.checksum_url = assets[name]
                break
        return True, rel
    except Exception:
        return False, None


def installed_copy() -> bool:
    """Installed with Kutu-Setup (so it can update itself), not run from source or a copied folder."""
    if not getattr(sys, "frozen", False):
        return False
    return any(Path(sys.executable).parent.glob("unins*.exe"))


def signature(path: str) -> tuple[str, str]:
    """(status, signer subject) from Windows' own Authenticode check; ("", "") where that's unavailable."""
    if not IS_WIN:
        return "", ""
    # Keep the filename entirely outside PowerShell's command parser.
    script = ("$ErrorActionPreference = 'Stop'; "
              "$s = Get-AuthenticodeSignature -LiteralPath $env:KUTU_SIGNATURE_PATH; "
              # Numeric UTF-16 units survive legacy console encodings and constrained language mode.
              "$units = [int[]][char[]][string]$s.SignerCertificate.Subject; "
              "@($s.Status.ToString(), ($units -join ',')) | ConvertTo-Json -Compress")
    try:
        ps = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        out = subprocess.run([str(ps), "-NoProfile", "-NonInteractive", "-Command", script],
                             env=dict(os.environ, KUTU_SIGNATURE_PATH=path,
                                      PSModulePath=str(ps.parent / "Modules")), check=True,
                             capture_output=True, timeout=30, creationflags=NO_WINDOW).stdout
        status, units = json.loads(out)
        raw = b"".join(int(n).to_bytes(2, "little") for n in units.split(",") if n)
        return status, raw.decode("utf-16-le")
    except Exception:
        return "", ""


def download_installer(rel: Release, on_pct: Callable[[Optional[float]], None],
                       cancelled: Callable[[], bool] = lambda: False) -> Path:
    """Downloads and checks the installer. Raises ChecksumError if it isn't exactly what was published."""
    folder = data_dir() / "updates"
    shutil.rmtree(folder, ignore_errors=True)  # older downloads
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / rel.installer_name
    download(rel.installer_url, dest, on_pct, cancelled)
    try:
        verify(dest, rel.checksum_url)
        if getattr(sys, "frozen", False):
            mine = signature(sys.executable)
            if mine[0] != "NotSigned":  # only a confirmed unsigned build can use checksum alone
                if mine[0] != "Valid" or not mine[1]:
                    raise ChecksumError("Could not verify the running Kutu publisher")
                theirs = signature(str(dest))
                if theirs != mine:
                    raise ChecksumError(f"{dest.name} isn't signed by Kutu's publisher; nothing was installed")
    except Exception:
        dest.unlink(missing_ok=True)
        raise
    return dest


def run_installer(path: Path):
    """Starts the installer on its own (it outlives Kutu): it shows a progress window, waits for Kutu to
    close, installs and opens the new Kutu."""
    flags = 0x00000008 | 0x00000200 if IS_WIN else 0  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    subprocess.Popen([str(path), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/UPDATE"],
                     close_fds=True, creationflags=flags)
