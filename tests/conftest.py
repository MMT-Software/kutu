"""Shared setup for Kutu's tests.

Every test gets its own empty Kutu data folder and settings file, so nothing touches your real history or
settings. Helpers: on Windows the ones Kutu already installed are reused (run Kutu once first); elsewhere
yt-dlp, ffmpeg and ffprobe are taken from PATH. Test media is generated with FFmpeg on the first run.

A test fails if Kutu logged anything to logs/errors.txt during it, even when everything looked fine.
"""
from __future__ import annotations

import functools
import http.server
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

if os.name == "nt" and not os.environ.get("KUTU_BIN"):
    real_bin = Path(os.environ.get("LOCALAPPDATA", "")) / "Kutu" / "bin"
    if (real_bin / "ffmpeg.exe").is_file() or (real_bin / "ffmpeg-versions").is_dir():
        os.environ["KUTU_BIN"] = str(real_bin)

MEDIA = Path(__file__).resolve().parent / ".media"
# name: (ffmpeg input args, output args)
_TONE = ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100"]
MEDIA_SPECS = {
    "clip_b.mp4": (["-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25", *_TONE],
                   ["-t", "3", "-c:v", "libx264", "-preset", "veryfast", "-b:v", "700k", "-c:a", "aac", "-ac", "1", "-pix_fmt", "yuv420p"]),
    "odd_size.mp4": (["-f", "lavfi", "-i", "testsrc2=size=641x361:rate=25", *_TONE],
                     ["-t", "3", "-vf", "scale=641:361", "-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac", "-ac", "1", "-pix_fmt", "yuv444p"]),
    "long_h264.mp4": (["-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=25", *_TONE],
                      ["-t", "60", "-c:v", "libx264", "-preset", "ultrafast", "-b:v", "6400k", "-g", "50",
                       "-c:a", "aac", "-ac", "1", "-pix_fmt", "yuv420p"]),
    "green_vp9.webm": (["-f", "lavfi", "-i", "color=c=green:size=1280x720:rate=25", "-f", "lavfi", "-i", "sine=frequency=330:sample_rate=48000"],
                       ["-t", "4", "-c:v", "libvpx-vp9", "-deadline", "realtime", "-cpu-used", "8", "-b:v", "500k", "-c:a", "libopus", "-ac", "1"]),
    "song.wav": (_TONE, ["-t", "5", "-ac", "1"]),
    "transparent.webp": (["-f", "lavfi", "-i", "color=c=red@0.5:size=300x200,format=rgba"],
                         ["-frames:v", "1", "-c:v", "libwebp", "-lossless", "1"]),
    # a video like YouTube serves it: picture and sound apart, the sound in two languages (told apart
    # here by sample rate: English 48 kHz, the Spanish dub 22.05 kHz)
    "dub_video.mp4": (["-f", "lavfi", "-i", "color=c=gray:size=640x360:rate=25"],
                      ["-t", "4", "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p"]),
    "dub_en.m4a": (["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000"], ["-t", "4", "-c:a", "aac"]),
    "dub_es.m4a": (["-f", "lavfi", "-i", "sine=frequency=660:sample_rate=22050"], ["-t", "4", "-c:a", "aac"]),
}
SUBS = "1\n00:00:00,500 --> 00:00:01,500\nHello there\n\n2\n00:00:02,000 --> 00:00:03,500\nSecond line\n"
PLAYLISTS = {
    "pl.html": '<html><head><title>Out Of Context</title></head><body>\n<video src="odd_size.mp4"></video>'
               '<video src="green_vp9.webm"></video><video src="clip_b.mp4"></video>\n</body></html>',
    "pl_broken.html": '<html><head><title>Mixed</title></head><body><video src="odd_size.mp4"></video>'
                      '<video src="gone.mp4"></video><video src="clip_b.mp4"></video></body></html>',
}


def _ffmpeg() -> str:
    from kutu_app.tools import Tools
    t = Tools()
    if not (t.ffmpeg and t.ffprobe and t.ytdlp):
        pytest.exit("Kutu's helpers (yt-dlp, ffmpeg, ffprobe) weren't found. On Windows run Kutu once so it "
                    "installs them; elsewhere put them on PATH.", returncode=2)
    return t.ffmpeg


@pytest.fixture(scope="session")
def media() -> Path:
    """Folder with the test files (made once, then reused from tests/.media)."""
    MEDIA.mkdir(exist_ok=True)
    ff = _ffmpeg()
    for name, (inp, out) in MEDIA_SPECS.items():
        if not (MEDIA / name).is_file():
            # tests run side by side: each runner makes its own copy, the first one to finish wins
            tmp = MEDIA / f"tmp_{os.getpid()}_{name}"
            subprocess.run([ff, "-y", "-v", "error", *inp, *out, str(tmp)], check=True)
            _settle_file(tmp, MEDIA / name)
    for name, text in [*PLAYLISTS.items(), ("dub.en.srt", SUBS)]:
        if not _has_text(MEDIA / name, text):
            tmp = MEDIA / f"tmp_{os.getpid()}_{name}"
            tmp.write_bytes(text.encode("utf-8"))
            _settle_file(tmp, MEDIA / name)
    return MEDIA


def _has_text(path: Path, text: str) -> bool:
    """Whether the file already holds this text. On Windows a file another runner is replacing at
    this very moment can't be opened ("Permission denied"); wait a moment and look again."""
    for wait in (0.05, 0.1, 0.2, 0.4, 0.8, 0):
        try:
            return path.read_text(encoding="utf-8") == text
        except FileNotFoundError:
            return False
        except PermissionError:
            if not wait:
                raise
            time.sleep(wait)


def _settle_file(tmp: Path, dest: Path):
    """Move a finished file into place. If another runner got there first (and may be serving it), keep theirs."""
    try:
        tmp.replace(dest)
    except OSError:
        if not dest.is_file():
            raise
        tmp.unlink(missing_ok=True)


_INFO_CACHE: dict = {}


@pytest.fixture(scope="session", autouse=True)
def remember_test_info():
    """yt-dlp.exe takes ~2 s just to start, and the tests preview the same few test files hundreds of times.
    The first preview of each test link (and its answer, or its error) is real; later ones get a copy of it.
    Only links on the local test server; a test that swaps fetch_info for its own fake isn't affected."""
    import copy

    from kutu_app import engine
    real = engine.fetch_info

    def fetch_info(tools, url, register=lambda p: None, items=None):
        if not str(url).startswith("http://127.0.0.1:"):
            return real(tools, url, register, items)
        key = (url, items)
        if key not in _INFO_CACHE:
            try:
                _INFO_CACHE[key] = (True, real(tools, url, register, items))
            except engine.KutuError as e:
                _INFO_CACHE[key] = (False, e)
        ok, value = _INFO_CACHE[key]
        if not ok:
            raise engine.KutuError(value.key, value.detail)
        return dict(copy.deepcopy(value), _kutu_fetched=time.time())
    engine.fetch_info = fetch_info
    yield
    engine.fetch_info = real


@pytest.fixture(scope="session")
def server(media) -> str:
    """Base URL of a local web server that serves the test media (yt-dlp downloads from it)."""
    handler = functools.partial(_QuietHandler, directory=str(media))
    srv = _QuietServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


class _QuietServer(http.server.ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        pass  # yt-dlp hanging up mid-file (a cancelled or ranged download) is normal


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    """Like a real site: answers 'Range' requests (FFmpeg asks for parts of the file when it cuts)."""

    def log_message(self, *a):
        pass

    def send_head(self):
        rng = self.headers.get("Range", "")
        path = Path(self.translate_path(self.path))
        m = re.fullmatch(r"bytes=(\d*)-(\d*)", rng.strip())
        if not (m and path.is_file()) or (m.group(1) == "" and m.group(2) == ""):
            return super().send_head()
        size = path.stat().st_size
        if m.group(1) == "":
            start, end = max(0, size - int(m.group(2))), size - 1
        else:
            start = int(m.group(1))
            end = min(int(m.group(2)) if m.group(2) else size - 1, size - 1)
        if start >= size:
            self.send_response(416)
            self.send_header("Content-Range", f"bytes */{size}")
            self.end_headers()
            return None
        f = open(path, "rb")
        f.seek(start)
        self.send_response(206)
        self.send_header("Content-Type", self.guess_type(str(path)))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Content-Length", str(end - start + 1))
        self.end_headers()
        self._left = end - start + 1
        return f

    def copyfile(self, source, outputfile):
        left = getattr(self, "_left", None)
        if left is None:
            return super().copyfile(source, outputfile)
        while left > 0:
            chunk = source.read(min(1 << 16, left))
            if not chunk:
                break
            outputfile.write(chunk)
            left -= len(chunk)


@pytest.fixture(autouse=True)
def kutu_home(tmp_path, monkeypatch) -> Path:
    """A fresh Kutu data folder and settings file for every test; fails the test if errors.txt appears."""
    home = tmp_path / "appdata"
    home.mkdir()
    monkeypatch.setenv("LOCALAPPDATA", str(home))
    monkeypatch.setenv("XDG_DATA_HOME", str(home))
    monkeypatch.setenv("KUTU_SETTINGS_FILE", str(tmp_path / "settings.ini"))
    yield home / "Kutu"
    errors = home / "Kutu" / "logs" / "errors.txt"
    if errors.exists():
        pytest.fail("Kutu logged an unexpected error:\n" + errors.read_text(encoding="utf-8", errors="replace")[-3000:])


@pytest.fixture(scope="session")
def qapp():
    from PySide6.QtWidgets import QApplication
    from kutu_app import engine
    from kutu_app.style import build_qss, dark_palette, load_fonts, use_clear_letters
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    app.setPalette(dark_palette())
    load_fonts(str(engine.asset_dir()))
    use_clear_letters(app)  # same as the real app (ui.run), so text-fit measures the real letters
    app.setStyleSheet(build_qss(str(engine.asset_dir())))
    return app


class Pump:
    def __init__(self, app):
        self.app = app

    def __call__(self, seconds: float = 0.2, until=None) -> bool:
        """Let Qt run for `seconds` (or until `until()` is true). Returns whether `until` came true."""
        end = time.time() + seconds
        while time.time() < end:
            self.app.processEvents()
            if until and until():
                break
            time.sleep(0.01)
        for _ in range(5):
            self.app.processEvents()
        return bool(until and until())


@pytest.fixture
def pump(qapp):
    return Pump(qapp)


@pytest.fixture
def window(qapp, pump, tmp_path, kutu_home):
    """A Kutu window in English, 1400x900, saving into a temporary folder; no update checks."""
    from kutu_app import ui
    w = ui.KutuWindow(check_updates=False)
    w.t = ui.Tr("en")
    w.retranslate()
    w.outdir = str(tmp_path / "out")
    w.resize(1400, 900)
    w.show()
    w.activateWindow()
    pump(10, lambda: w.gpu_checked)
    yield w
    # stop everything Kutu started, without closeEvent (that may end the process to exit fast)
    w._kill_info()
    w.queue.clear()
    if w.job:
        w.job.runner.cancel()
        w.job.wait(10000)
    pump(10, lambda: not any(t.isRunning() for t in w._tasks) and not (w.job and w.job.isRunning()))
    w.hide()
    w.deleteLater()
    pump(0.1)


@pytest.fixture
def idle(pump):
    """idle(w): wait until nothing is running or queued."""
    def wait(w, seconds=120, failures_ok=False):
        assert pump(seconds, lambda: w.job is None and not w.queue), "jobs didn't finish in time"
        pump(0.3)
        failed = [e for e in w.history.entries if e.get("status") == "error"]
        if failed and not failures_ok:  # say why, with the job's own log
            logs = []
            for e in failed:
                p = w.history.log_path(e["id"])
                text = p.read_text(encoding="utf-8", errors="replace") if p.exists() else "(no log)"
                logs.append(f"--- {e.get('title')} ---\n" + "\n".join(text.splitlines()[-40:]))
            pytest.fail("a job failed:\n" + "\n".join(logs), pytrace=False)
    return wait
