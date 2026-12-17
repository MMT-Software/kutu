"""Kutu engine: builds the commands, runs them, names the results.

No Qt in here on purpose, so the logic can be tested on its own.
Every job works in its own fresh temp folder and only moves finished files
into the user's folder, so jobs can never see, reuse or overwrite each other's files.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
import uuid
from pathlib import Path
from typing import Callable, Optional

from .tools import IS_WIN, NO_WINDOW, Tools, app_dir, data_dir, kill_tree  # noqa: F401 (re-exported)

# Popen options so a cancel can take down the whole process tree
_GROUP = {} if IS_WIN else {"start_new_session": True}

# What Convert accepts. Images go through Pillow (AVIF included), audio and video through FFmpeg.
# Every format here is checked by a real conversion in tests/test_engine.py.
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff", ".ico", ".jfif", ".avif"}
AUDIO_EXT = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".opus", ".flac", ".wma",
             ".aiff", ".aif", ".caf", ".amr", ".ac3", ".mka", ".oga"}
VIDEO_EXT = {".mp4", ".mkv", ".webm", ".mov", ".avi", ".flv", ".wmv", ".m4v", ".3gp", ".ts",
             ".mpg", ".mpeg", ".vob", ".mts", ".m2ts", ".ogv"}

VIDEO_FORMATS = ["mp4", "mkv", "mov"]
AUDIO_FORMATS = ["mp3", "m4a", "wav", "flac", "opus"]
TARGETS = {
    "image": ["png", "jpg", "webp"],
    "video": ["frame", "mp4", "mkv", "mov", "gif", "mp3", "m4a", "wav", "flac", "opus"],  # frame = one PNG
    "audio": ["mp3", "m4a", "wav", "flac", "opus"],
}
FORMAT_GROUPS = [("image", ["png", "jpg", "webp"]),
                 ("video", ["mp4", "mkv", "mov", "gif"]),
                 ("audio", ["mp3", "m4a", "wav", "flac", "opus"])]
GROUPS_FOR = {None: ["image", "video", "audio"], "image": ["image"],
              "video": ["video", "audio"], "audio": ["audio"]}
SPEEDS = [0.5, 0.75, 1.0, 1.25, 1.5, 2.0]
FALLBACK_HEIGHTS = [2160, 1440, 1080, 720, 480]

AUDIO_ENC = {
    "mp3": ["-c:a", "libmp3lame", "-q:a", "0"],
    "m4a": ["-c:a", "aac", "-b:a", "256k"],
    "wav": ["-c:a", "pcm_s16le"],
    "flac": ["-c:a", "flac"],
    "opus": ["-c:a", "libopus", "-b:a", "192k"],
}
AUDIO_KBPS = {"mp3": 245, "m4a": 256, "opus": 192, "wav": 1411, "flac": 900}  # rough output size estimate


FOLDERS = {"video": "Videos", "audio": "Audio", "image": "Images"}


def out_folder(root: Path, fmt: str) -> Path:
    """Downloads\\Kutu\\Videos, ...\\Audio, ...\\Images — picked by what the output file is."""
    fmt = fmt.lower()
    kind = "video" if fmt in VIDEO_FORMATS else "audio" if fmt in AUDIO_FORMATS else "image"
    return Path(root) / FOLDERS[kind]


def asset_dir() -> Path:
    import sys
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", app_dir())) / "assets"
    return app_dir() / "assets"


# --------------------------------------------------------------------------- errors

class KutuError(Exception):
    """key is an i18n key for a friendly message; detail is the raw tail of the log."""

    def __init__(self, key: str, detail: str = ""):
        super().__init__(key)
        self.key = key
        self.detail = detail


class Cancelled(Exception):
    pass


ERROR_PATTERNS = [
    # YouTube limiting this internet connection (too many requests): not the video, not Kutu
    (r"Sign in to confirm you.re not a bot|HTTP Error 429|Too Many Requests", "err_bot"),
    (r"confirm your age|age-restricted|inappropriate for some users", "err_age"),
    (r"--cookies|members-only|Join this channel", "err_private"),
    (r"No supported JavaScript runtime", "err_js"),
    (r"Incomplete YouTube ID|looks truncated", "err_truncated"),
    (r"Unsupported URL|is not a valid URL", "err_url"),
    (r"Private video|This video is private|login required|rate-limit reached", "err_private"),
    (r"Video unavailable|has been removed|not available in your country|HTTP Error 404", "err_unavailable"),
    (r"HTTP Error 403|Requested format is not available|nsig extraction failed|Unable to extract", "err_update"),
    (r"getaddrinfo failed|Name or service not known|timed out|Connection refused|Failed to resolve", "err_network"),
    (r"No space left on device|not enough space on the disk", "err_disk"),
    (r"Permission denied|Access is denied", "err_permission"),
]


def classify(text: str) -> str:
    for pattern, key in ERROR_PATTERNS:
        if re.search(pattern, text, re.IGNORECASE):
            return key
    return "err_generic"


# --------------------------------------------------------------------------- runner

PROGRESS_LINE = re.compile(r"^(out_time|frame|fps|bitrate|total_size|speed|progress|dup_frames|drop_frames|stream_|size=)")


class OverallProgress:
    """Turns each step's own 0-100% (video stream, audio stream, converting...) into one bar for the whole
    job that only moves forward and reaches 100% when the file is ready. Each new step takes a share of
    what's left; heavy is set when a slow re-encode will follow the download, so the download leaves it room."""
    SHARES = {"st_downloading": (0.75, 0.4), "st_fit_1": (0.45, 0.45), "st_remux": (0.8, 0.8)}

    def __init__(self, out: Callable[[Optional[float], str], None]):
        self.out = out
        self.heavy = False
        self.val = 0.0
        self.base = 0.0
        self.span = 0.0
        self.key: Optional[str] = None
        self.last: Optional[float] = None
        self.steps = 0

    def __call__(self, pct: Optional[float], key: str):
        k, _, extra = key.partition("|")
        if k == "st_done":
            self.val = 100.0
            return self.out(100.0, key)
        if pct is None:  # a step that can't tell how far it is: the bar waits where it is
            return self.out(self.val or None, key)
        m = re.search(r"(?:^|\s)(\d+)/(\d+)(?:\s|$)", extra)
        item, n = (int(m.group(1)), int(m.group(2))) if m else (1, 1)
        if k != self.key or (n == 1 and self.last is not None and pct < self.last - 5):
            first, later = self.SHARES.get(k, (0.9, 0.9))
            if k == "st_downloading":
                first = 0.4 if self.heavy else 0.75
                later = 0.3 if self.heavy else 0.6
            self.base = self.val
            self.span = (100.0 - self.base) * (later if (k == self.key or self.steps) else first)
            self.key, self.steps = k, self.steps + 1
        self.last = pct
        frac = ((item - 1) + min(pct, 100.0) / 100) / max(n, 1)
        self.val = min(99.0, max(self.val, self.base + self.span * frac))
        self.out(self.val, key)


class Runner:
    """Runs external commands one at a time, streams lines, supports cancel."""

    def __init__(self, on_log: Callable[[str], None] = print,
                 on_progress: Callable[[Optional[float], str], None] = lambda p, s: None):
        self.on_log = on_log
        self.overall = OverallProgress(on_progress)
        self.on_progress = self.overall
        self._proc: Optional[subprocess.Popen] = None
        self.cancelled = False
        self.warnings: list[str] = []
        self.last_code = 0
        self.resolution = ""  # what a video download really got; custom names carry no [1080p] tag
        self.subs_missing = False  # subtitles were asked for but the site didn't send them

    def cancel(self):
        self.cancelled = True
        if self._proc:
            try:
                kill_tree(self._proc)
            except OSError:
                pass

    def check(self):
        if self.cancelled:
            raise Cancelled()

    def run(self, cmd: list[str], on_line: Callable[[str], None] = lambda l: None, check: bool = True) -> list[str]:
        self.check()
        self.on_log("$ " + " ".join(_quote(c) for c in cmd))
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
        self._proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
            text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW, env=env, **_GROUP,
        )
        tail: list[str] = []
        assert self._proc.stdout
        for raw in self._proc.stdout:
            line = raw.rstrip("\r\n")
            if not line:
                continue
            tail = (tail + [line])[-25:]
            if not (line.startswith("KUTU|") or PROGRESS_LINE.match(line)):
                self.on_log(line)
            on_line(line)
        code = self._proc.wait()
        self._proc = None
        self.check()
        self.last_code = code
        if code != 0 and check:
            text = "\n".join(tail)
            raise KutuError(classify(text), text)
        return tail


def _quote(s: str) -> str:
    return f'"{s}"' if (" " in s or not s) else s


# --------------------------------------------------------------------------- helpers

def kind_of(path: str | Path) -> Optional[str]:
    ext = Path(path).suffix.lower()
    if ext in IMAGE_EXT:
        return "image"
    if ext in AUDIO_EXT:
        return "audio"
    if ext in VIDEO_EXT:
        return "video"
    return None


def unique_path(p: Path) -> Path:
    if not p.exists():
        return p
    i = 2
    while True:
        cand = p.with_name(f"{p.stem} ({i}){p.suffix}")
        if not cand.exists():
            return cand
        i += 1


def unique_pair(p: Path, other: str) -> Path:
    """A free name for a file and its companion (video + subtitles): 'Clip (2).mp4' with 'Clip (2).srt',
    never the video next to someone else's old 'Clip.srt'. p may already carry a ' (2)' from unique_path."""
    m = re.fullmatch(r"(.*) \((\d+)\)", p.stem)
    base, i = (m.group(1), int(m.group(2))) if m else (p.stem, 1)
    cand = p
    while cand.exists() or cand.with_suffix(other).exists():
        i += 1
        cand = p.with_name(f"{base} ({i}){p.suffix}")
    return cand


def looks_like_url(text: str) -> bool:
    return bool(re.match(r"^\s*https?://\S+\s*$", text or ""))


# Sites people copy video links from. Only these (and links straight to a media file) are offered from the
# clipboard by themselves, so a copied GitHub or news link isn't. Pasting any link by hand still works:
# yt-dlp knows far more sites than this list.
MEDIA_HOSTS = ("youtube.com", "youtu.be", "tiktok.com", "instagram.com", "kick.com", "twitch.tv", "x.com",
               "twitter.com", "facebook.com", "fb.watch", "vimeo.com", "reddit.com", "redd.it", "dailymotion.com",
               "dai.ly", "soundcloud.com", "bandcamp.com", "bilibili.com", "b23.tv", "streamable.com",
               "pinterest.com", "pin.it", "threads.net", "threads.com", "snapchat.com", "bsky.app", "rumble.com",
               "vk.com", "vkvideo.ru", "ok.ru", "rutube.ru", "nicovideo.jp", "medal.tv", "imgur.com", "9gag.com",
               "tumblr.com", "linkedin.com", "mixcloud.com", "odysee.com", "loom.com")
MEDIA_EXTS = (".mp4", ".webm", ".mkv", ".mov", ".m4v", ".m3u8", ".mpd", ".mp3", ".m4a", ".wav", ".flac", ".ogg",
              ".opus", ".gif")


def likely_media_url(text: str) -> bool:
    """Worth suggesting from the clipboard without being asked? Decided here, without contacting any site."""
    if not looks_like_url(text):
        return False
    m = re.match(r"^\s*https?://([^/?#:]+)[^/?#]*([^?#]*)", text)
    host, path = (m.group(1).lower(), m.group(2).lower()) if m else ("", "")
    host = host[4:] if host.startswith("www.") else host
    return any(host == h or host.endswith("." + h) for h in MEDIA_HOSTS) or path.endswith(MEDIA_EXTS)


WIN_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}
MAX_PATH = 240  # Windows' classic limit is 260; leave room for " (2)" and friends


def safe_name(s: str, limit: int = 150) -> str:
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", s or "")
    s = re.sub(r"\s+", " ", s).strip().rstrip(". ")
    s = s[:limit].rstrip(". ") or "download"
    if s.split(".")[0].lower() in WIN_RESERVED:  # Windows refuses files called CON, NUL, COM1…
        s = "_" + s
    return s


def fit_path(folder: Path, title: str, tags: list[str], ext: str) -> Path:
    """Folder + 'Title [tags].ext', shortening the title so the whole path stays under MAX_PATH.
    Explorer, Premiere and friends still choke on longer paths."""
    room = MAX_PATH - len(str(folder)) - 1
    t = [x for x in tags if x]
    suffix = (f" [{', '.join(t)}]" if t else "") + f".{ext}"
    limit = max(20, min(150, room - len(suffix)))
    return folder / f"{safe_name(title, limit)}{suffix}"


def custom_stem(name: Optional[str]) -> str:
    """What someone typed as a file name, without an extension they added themselves
    ('Intro_Swoosh.mp3' -> 'Intro_Swoosh'). Kutu adds the right one for the format."""
    s = (name or "").strip()
    known = IMAGE_EXT | AUDIO_EXT | VIDEO_EXT | {".gif"}
    while Path(s).suffix.lower() in known and Path(s).stem:
        s = Path(s).stem.strip()
    return s


def custom_dest(outdir: Path, name: str, fmt: str) -> Path:
    """Where a download with a custom name lands: exactly that name (no [1080p] tags), cleaned for
    Windows, short enough for the path limit, and never on top of an existing file (' (2)')."""
    return unique_path(fit_path(outdir, custom_stem(name), [], fmt))


def res_label(h: Optional[int]) -> str:
    if not h:
        return ""
    return "8K" if h >= 4320 else ("4K" if h >= 2160 else f"{h}p")


QUALITY_TIERS = [144, 240, 360, 480, 720, 1080, 1440, 2160, 4320]


def quality_label(w: Optional[int], h: Optional[int]) -> str:
    """The quality name YouTube and every editor use, not the raw pixel height. A wide 1920x864 video is
    '1080p' there (by its width class), a vertical 1080x1920 Short is '1080p', a 4:3 1440x1080 is '1080p'.
    Sizes close to a standard one snap to it; anything far from every standard keeps its real height."""
    s = short_side(w, h)
    if not s:
        return ""
    eff = max(s, round(max(w or 0, h or 0) * 9 / 16))
    for tier in QUALITY_TIERS:
        if abs(eff - tier) <= tier * 0.05:
            eff = tier
            break
    return res_label(eff)


def name_tags(path) -> list[str]:
    """Tags Kutu put in a file name: 'Title [1080p, 2x].mp4' -> ['1080p', '2x']."""
    m = re.search(r" \[([^\[\]]+)\]$", Path(path).stem)
    return [x.strip() for x in m.group(1).split(",")] if m else []


def speed_tag(speed: float) -> str:
    return "" if speed == 1.0 else f"{speed:g}x"




def fmt_size(b: Optional[float]) -> str:
    if not b:
        return ""
    mb = b / 1_000_000
    if mb < 1:
        return f"{max(1, round(b / 1000))} KB"
    return f"{mb / 1000:.1f} GB" if mb >= 1000 else f"{mb:.0f} MB" if mb >= 10 else f"{mb:.1f} MB"


def fmt_duration(sec: Optional[float]) -> str:
    if not sec:
        return ""
    sec = int(sec)
    h, m, s = sec // 3600, sec % 3600 // 60, sec % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def clock(sec: Optional[float]) -> str:
    """0 → '0:00', 112 → '1:52', 3723 → '1:02:03' (fmt_duration, but 0 is a real time here)."""
    if not sec:
        return "0:00"
    frac = round(sec - int(sec), 2)
    return fmt_duration(sec) + (f"{frac:.2f}".rstrip("0")[1:] if frac else "")


def cut_tag(cut: Optional[tuple]) -> str:
    """For file names (no ':' on Windows): (5, 112) → '0m05s-1m52s', (5, None) → '0m05s-end'."""
    if not cut:
        return ""

    def one(sec):
        sec = int(sec or 0)
        h, m, x = sec // 3600, sec % 3600 // 60, sec % 60
        return (f"{h}h{m:02d}m" if h else f"{m}m") + f"{x:02d}s"
    start, end = cut
    return f"{one(start)}-{one(end) if end is not None else 'end'}"


def check_cut(cut: Optional[tuple], duration: Optional[float]) -> Optional[tuple]:
    """Validated (start, end) in seconds, or None for 'the whole thing'. An end past the end
    just means 'to the end'. Raises KutuError with a user-facing key when it can't work."""
    if not cut:
        return None
    start, end = cut
    start = start or 0.0
    if duration and end is not None and end >= duration:
        end = None
    if end is not None and end <= start:
        raise KutuError("err_cut_range")
    if duration and start >= duration:
        raise KutuError("err_cut_past")
    if not start and end is None:
        return None
    return (start, end)


def atempo_chain(speed: float) -> str:
    """atempo only accepts 0.5–2.0 per instance on older FFmpeg builds, so chain it."""
    parts = []
    s = speed
    while s > 2.0:
        parts.append("atempo=2.0")
        s /= 2.0
    while s < 0.5:
        parts.append("atempo=0.5")
        s /= 0.5
    parts.append(f"atempo={s:g}")
    return ",".join(parts)


def new_work_dir() -> Path:
    d = data_dir() / "work" / uuid.uuid4().hex[:12]
    d.mkdir(parents=True, exist_ok=True)
    return d


def clean_old_work():
    """Leftovers from a crash or a killed Kutu."""
    shutil.rmtree(data_dir() / "work", ignore_errors=True)


def probe(tools: Tools, path: Path) -> dict:
    info = {"v": None, "a": None, "w": None, "h": None, "fps": None, "duration": None}
    if not tools.ffprobe:
        return info
    try:
        out = subprocess.run(
            [tools.ffprobe, "-v", "error", "-show_entries",
             "stream=codec_type,codec_name,width,height,r_frame_rate:stream_disposition=attached_pic:format=duration",
             "-of", "json", str(path)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            creationflags=NO_WINDOW, timeout=60,
        ).stdout
        data = json.loads(out or "{}")
    except Exception:
        return info
    for s in data.get("streams", []):
        t = s.get("codec_type")
        cover = (s.get("disposition") or {}).get("attached_pic") == 1  # an MP3's or MP4's cover picture
        if t == "video" and info["v"] is None and not cover:
            info["v"], info["w"], info["h"] = s.get("codec_name"), s.get("width"), s.get("height")
            try:
                num, den = (s.get("r_frame_rate") or "0/1").split("/")
                info["fps"] = float(num) / float(den) if float(den) else None
            except ValueError:
                pass
        elif t == "audio" and info["a"] is None:
            info["a"] = s.get("codec_name")
    try:
        info["duration"] = float(data.get("format", {}).get("duration"))
    except (TypeError, ValueError):
        pass
    return info


def frame_jpeg(tools: Tools, path: Path, at: float = 1.0) -> Optional[bytes]:
    """One frame as JPEG bytes, for the history thumbnail of a converted video."""
    if not tools.ffmpeg:
        return None
    try:
        p = subprocess.run([tools.ffmpeg, "-v", "error", "-ss", f"{at:.2f}", "-i", str(path), "-frames:v", "1",
                            "-vf", "scale=384:-2", "-f", "image2pipe", "-c:v", "mjpeg", "-"],
                           capture_output=True, creationflags=NO_WINDOW, timeout=15)
        return p.stdout or None
    except Exception:
        return None


def short_side(w, h) -> Optional[int]:
    """'1080p' means the short side, so vertical Shorts/TikToks are labelled right too."""
    if w and h:
        return min(w, h)
    return h or None


# --------------------------------------------------------------------------- H.264 encoder choice
# Hardware encoders are a separate chip on the GPU: far faster than x264 even on modest cards,
# but a bit less efficient per MB, so they get a generous quality target (bigger files, same look).
GPU_ENCODERS = [
    ("nvenc", "NVIDIA", ["-c:v", "h264_nvenc", "-preset", "p4", "-tune", "hq", "-rc", "vbr", "-cq", "19", "-b:v", "0",
                         "-pix_fmt", "yuv420p"]),
    ("amf", "AMD", ["-c:v", "h264_amf", "-quality", "balanced", "-rc", "cqp", "-qp_i", "18", "-qp_p", "18",
                    "-pix_fmt", "yuv420p"]),
    ("qsv", "Intel", ["-c:v", "h264_qsv", "-global_quality", "20", "-preset", "medium", "-pix_fmt", "nv12"]),
]
_video_encoder: Optional[str] = None  # None = processor (libx264)


def set_video_encoder(key: Optional[str]):
    global _video_encoder
    _video_encoder = key


def detect_gpu_encoder(tools: Tools) -> Optional[str]:
    """Try a tiny real encode with each hardware encoder; the first that works wins.
    (Being compiled into FFmpeg isn't enough: the GPU and driver have to actually be there.)"""
    if not tools.ffmpeg:
        return None
    for key, _vendor, args in GPU_ENCODERS:
        try:
            p = subprocess.run([tools.ffmpeg, "-hide_banner", "-v", "error", "-f", "lavfi", "-i",
                                "testsrc2=s=640x360:d=0.5", *args, "-f", "null", "-"],
                               capture_output=True, creationflags=NO_WINDOW, timeout=20)
            if p.returncode == 0:
                return key
        except Exception:
            pass
    return None


def gpu_vendor(key: Optional[str]) -> str:
    return next((v for k, v, _ in GPU_ENCODERS if k == key), "")


def _h264_args(key: Optional[str], crf: int) -> list[str]:
    if key:
        return next(a for k, _v, a in GPU_ENCODERS if k == key)
    return ["-c:v", "libx264", "-crf", str(crf), "-preset", "fast", "-pix_fmt", "yuv420p"]


def encode_h264(runner: Runner, tools: Tools, build: Callable[[list[str]], list[str]], crf: int,
                duration: Optional[float], label: str):
    """build(video_codec_args) -> full FFmpeg args. Uses the GPU if one was found; if the GPU
    encode fails for any reason, says so in the log and redoes it on the processor."""
    key = _video_encoder
    if key:
        try:
            runner.on_log(f"Encoding H.264 on the graphics card ({gpu_vendor(key)}).")
            return run_ffmpeg(runner, tools, build(_h264_args(key, crf)), duration, label)
        except KutuError:
            runner.check()  # a cancel is a cancel, not a GPU failure
            runner.on_log("The graphics card encoder failed; doing it on the processor instead.")
    run_ffmpeg(runner, tools, build(_h264_args(None, crf)), duration, label)


def run_ffmpeg(runner: Runner, tools: Tools, args: list[str], duration: Optional[float], label: str):
    if not tools.ffmpeg:
        raise KutuError("err_no_ffmpeg")
    cmd = [tools.ffmpeg, "-hide_banner", "-y", "-nostats", "-progress", "pipe:1"] + args

    state = {"t": 0.0, "speed": None}

    def on_line(line: str):
        m = re.match(r"^out_time_(?:us|ms)=(\d+)", line)
        if m and duration:
            state["t"] = int(m.group(1)) / 1_000_000
            pct = min(99.0, state["t"] / duration * 100)
            extra = ""
            if state["speed"]:
                left = max(0, duration - state["t"]) / state["speed"]
                extra = f"ETA {int(left // 60)}:{int(left % 60):02d}"
            runner.on_progress(pct, label + ("|" + extra if extra else ""))
        m = re.match(r"^speed=\s*([\d.]+)x", line)
        if m and float(m.group(1)) > 0:
            state["speed"] = float(m.group(1))

    runner.on_progress(0 if duration else None, label)
    t0 = time.monotonic()
    runner.run(cmd, on_line)
    enc = next((a for k, a in zip(args, args[1:]) if k == "-c:v"), "")
    runner.on_log(f"⏱ FFmpeg step took {fmt_duration(time.monotonic() - t0) or '0:00'}"
                  + (f" ({enc}, {state['speed']:g}× realtime)" if enc and state["speed"] else ""))


# --------------------------------------------------------------------------- info / preview

CHANNEL_BATCH = 30
CHANNEL_RE = re.compile(r"^(?:https?://)?(?:www\.|m\.)?youtube\.com/(?:@[^/?#]+|channel/[^/?#]+|c/[^/?#]+|user/[^/?#]+)"
                        r"(?:/(?:videos|shorts|streams|featured))?/?(?:[?#].*)?$", re.IGNORECASE)
CHANNEL_TABS = ("videos", "shorts", "streams")


def is_channel_url(url: str) -> bool:
    return bool(CHANNEL_RE.match(url.strip()))


def fetch_info(tools: Tools, url: str, register: Callable[[subprocess.Popen], None] = lambda p: None,
               items: Optional[tuple[int, int]] = None) -> dict:
    """Metadata only (title, thumbnail URL, every available format with sizes). Nothing is downloaded."""
    if not tools.ytdlp:
        raise KutuError("err_no_ytdlp")
    cmd = [tools.ytdlp, "-J", "--ignore-config", "--no-playlist", "--flat-playlist", "--no-warnings", "--encoding", "utf-8"]
    if items or is_channel_url(url):  # thousands of videos: the newest batch now, more when asked
        a, b = items or (1, CHANNEL_BATCH)
        cmd += ["--playlist-items", f"{a}-{b}"]
    cmd += tools.js_args() + [url]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                         text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW,
                         env=dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1"), **_GROUP)
    register(p)
    try:
        out, err = p.communicate(timeout=90)
    except subprocess.TimeoutExpired:
        kill_tree(p)
        p.communicate()
        raise KutuError("err_network", "yt-dlp took longer than 90 s to answer.")
    if p.returncode != 0:
        raise KutuError(classify(err), err[-2000:])
    data = json.loads(out)
    data["_kutu_fetched"] = time.time()
    return data


def _fsize(f: dict, dur: Optional[float]) -> tuple[Optional[float], bool]:
    s = f.get("filesize")
    if s:
        return s, False
    s = f.get("filesize_approx")
    if s:
        return s, True
    if f.get("tbr") and dur:
        # Streams sent in pieces (m3u8) state their peak bitrate, not the average. Measured on YouTube,
        # the same stream sent both ways: the file comes out about 0.83 of what the peak suggests.
        peak = 0.83 if str(f.get("protocol")).startswith("m3u8") else 1.0
        return f["tbr"] * 1000 / 8 * dur * peak, True
    return None, True


def _codec_rank(f: dict) -> int:
    """yt-dlp's default preference when no codec is forced: AV1 > VP9 > H.265 > H.264."""
    v = str(f.get("vcodec"))
    for rank, prefix in ((4, "av01"), (3, "vp09"), (3, "vp9"), (2, "hev"), (2, "hvc"), (1, "avc")):
        if v.startswith(prefix):
            return rank
    return 0


_ACODEC_RANK = ("mp3", "mp4a", "aac", "vorbis", "opus")  # later is preferred, like yt-dlp's own order


def _acodec_rank(f: dict) -> int:
    a = str(f.get("acodec"))
    return max((i for i, c in enumerate(_ACODEC_RANK) if a.startswith(c)), default=-1)


def _is_drc(f: dict) -> bool:
    """YouTube's 'DRC' tracks have their loud and quiet parts squeezed together. yt-dlp skips them."""
    return "drc" in str(f.get("format_id")).lower() or "DRC" in str(f.get("format_note"))


def _best_audio(fmts: list, edit_friendly: bool, lang: Optional[str] = None) -> Optional[dict]:
    auds = [f for f in fmts if f.get("vcodec") in (None, "none") and f.get("acodec") not in (None, "none")]
    if lang:
        auds = [f for f in auds if f.get("language") == lang] or auds
    elif auds:  # the original language (what plays by default), not whichever dub happens to be biggest
        top = max(f.get("language_preference") or -1 for f in auds)
        auds = [f for f in auds if (f.get("language_preference") or -1) == top]
    if edit_friendly:
        auds = [f for f in auds if str(f.get("acodec")).startswith("mp4a")] or auds
    return max(auds, key=lambda f: (not _is_drc(f), 0 if edit_friendly else _acodec_rank(f),
                                    f.get("abr") or f.get("tbr") or 0), default=None)


def _best_video(cands: list, edit_friendly: bool) -> dict:
    """The stream Kutu downloads for one quality. The preview's size comes from the same choice, and the
    download asks yt-dlp for exactly this stream, so the size shown is the size you get.
    Order: frame rate, the site's own preference (YouTube's high-bitrate "Premium" stream when it's
    offered without signing in), codec (AV1 > VP9 > H.264, or H.264 only when edit-friendly), direct
    download over a stream in pieces, then bitrate."""
    if edit_friendly:
        cands = [f for f in cands if str(f.get("vcodec")).startswith(("avc1", "h264"))] or cands
    return max(cands, key=lambda f: (f.get("fps") or 0, f.get("source_preference") or 0,
                                     0 if edit_friendly else _codec_rank(f),
                                     str(f.get("protocol")).startswith("http"), f.get("tbr") or 0))


def pick_streams(info: dict, max_height: Optional[int], edit_friendly: bool,
                 audio_lang: Optional[str] = None) -> Optional[str]:
    """yt-dlp format id(s) for a single video, e.g. '616+251-19', or None to let yt-dlp choose."""
    if not info or info.get("_type") == "playlist":
        return None
    fmts = info.get("formats") or []
    vids = [f for f in fmts if f.get("vcodec") not in (None, "none") and short_side(f.get("width"), f.get("height"))
            and f.get("format_id")]
    if max_height:
        vids = [f for f in vids if short_side(f.get("width"), f.get("height")) <= max_height] or []
    if not vids:
        return None
    top = max(short_side(f.get("width"), f.get("height")) for f in vids)
    candidates = [f for f in vids if short_side(f.get("width"), f.get("height")) == top]
    if audio_lang:
        candidates = [f for f in candidates if f.get("acodec") in (None, "none")
                      or f.get("language") == audio_lang] or candidates
    v = _best_video(candidates, edit_friendly)
    a = _best_audio(fmts, edit_friendly, audio_lang)
    if v.get("acodec") not in (None, "none") and (not audio_lang or v.get("language") == audio_lang):
        return str(v["format_id"])
    if audio_lang and (not a or a.get("language") != audio_lang):
        return None
    return f"{v['format_id']}+{a['format_id']}" if a and a.get("format_id") else None


def summarize(info: dict, edit_friendly: bool = True) -> dict:
    """What the preview card and quality list need."""
    is_pl = info.get("_type") == "playlist"
    dur = info.get("duration")
    s = {
        "title": info.get("title") or info.get("id") or "?",
        "uploader": info.get("uploader") or info.get("channel") or info.get("extractor_key") or "",
        "duration": dur,
        "playlist": is_pl,
        "count": len(info.get("entries") or []) if is_pl else 0,
        "entries": [{"index": i + 1, "title": e.get("title") or e.get("id") or "?", "id": e.get("id"),
                     "url": e.get("url"), "ie_key": e.get("ie_key"), "duration": e.get("duration"),
                     "thumb": _small_thumb(e), "thumbnails": e.get("thumbnails") or [],
                     "available": not str(e.get("title") or "").startswith(("[Private", "[Deleted"))}
                    for i, e in enumerate(info.get("entries") or []) if isinstance(e, dict)] if is_pl else [],
        "thumb": pick_thumb(info),
        "heights": [],     # [(short_side, bytes|None, approx)]
        "labels": {},      # short_side -> the name people know it by ('1080p' for a wide 1920x864)
        "audio_bytes": None,
        "audio_sizes": {},  # source size per codec that can be copied without re-encoding
        "audio_tracks": [],  # other languages the audio comes in (dubs); empty when there's just one
        "subs": [],          # subtitles you can get
    }
    if is_pl:
        s["channel"] = channel_summary(info)
        return s
    s["audio_tracks"] = audio_tracks(info)
    s["subs"] = subtitle_options(info)
    fmts = info.get("formats") or []
    vids = [f for f in fmts if f.get("vcodec") not in (None, "none") and short_side(f.get("width"), f.get("height"))]
    audio = _best_audio(fmts, edit_friendly)
    a_size, a_approx = _fsize(audio, dur) if audio else (None, True)
    s["audio_bytes"] = a_size
    auds = [f for f in fmts if f.get("vcodec") in (None, "none") and f.get("acodec") not in (None, "none")]
    if audio:  # sizes of the default (original) language
        auds = [f for f in auds if f.get("language") == audio.get("language")] or auds
    for key, pref in (("m4a", "mp4a"), ("opus", "opus")):
        c = [f for f in auds if str(f.get("acodec")).startswith(pref)]
        if c:
            s["audio_sizes"][key] = _fsize(max(c, key=lambda f: f.get("abr") or f.get("tbr") or 0), dur)[0]
    by_h: dict[int, list] = {}
    for f in vids:
        by_h.setdefault(short_side(f.get("width"), f.get("height")), []).append(f)
    for h in sorted(by_h, reverse=True):
        f = _best_video(by_h[h], edit_friendly)
        size, approx = _fsize(f, dur)
        if f.get("acodec") in (None, "none"):
            size = size + a_size if (size and a_size) else None
            approx = approx or a_approx
        s["heights"].append((h, size, approx))
        s["labels"][h] = quality_label(f.get("width"), f.get("height"))
    return s


AUDIO_KINDS = {"original": "original", "dubbed": "dubbed", "dubbed-auto": "ai"}


def _audio_kind(f: dict) -> str:
    """YouTube marks each audio track: original, dubbed (by people), dubbed-auto (AI), descriptive."""
    m = re.search(r"acont(?:%3D|=)([a-z-]+)", f.get("url") or "")
    if m:
        return AUDIO_KINDS.get(m.group(1), m.group(1))
    if "descriptive" in str(f.get("format_note")).lower():
        return "descriptive"
    return "original" if (f.get("language_preference") or -1) >= 10 else "dubbed"


def audio_tracks(info: dict) -> list[dict]:
    """The languages a video's audio comes in: original first, then dubs by people, then AI dubs.
    Empty when there's only one (most videos)."""
    tracks: dict[str, dict] = {}
    for f in info.get("formats") or []:
        lang = f.get("language")
        if f.get("vcodec") not in (None, "none") or f.get("acodec") in (None, "none") or not lang:
            continue
        kind = _audio_kind(f)
        if kind == "descriptive" or lang in tracks:
            continue
        name = str(f.get("format_note") or lang).split(",")[0]
        name = re.sub(r"\s*\((default)\)|\s+original\b", "", name).strip() or lang
        tracks[lang] = {"lang": lang, "name": name, "kind": kind}
    if len(tracks) < 2:
        return []
    order = {"original": 0, "dubbed": 1, "ai": 2}
    return sorted(tracks.values(), key=lambda x: (order.get(x["kind"], 1), x["name"].lower()))


def subtitle_options(info: dict) -> list[dict]:
    """Subtitles you can get: ones the channel uploaded, YouTube's auto-generated one (in the spoken
    language), and YouTube's machine translations of it. key is what yt-dlp asks for."""
    subs = {k: v for k, v in (info.get("subtitles") or {}).items() if v and k != "live_chat"}
    auto = info.get("automatic_captions") or {}
    out = [{"key": k, "lang": k, "kind": "uploaded", "name": (v[0].get("name") or k)} for k, v in subs.items()]
    orig = next((k for k in auto if k.endswith("-orig")), None)
    seen = set(subs)
    if orig:
        base = orig[:-len("-orig")]
        out.append({"key": orig, "lang": base, "kind": "auto",
                    "name": (auto[orig][0].get("name") or base).replace(" (Original)", "")})
        seen.add(base)
        for k, v in auto.items():
            # "tr" is the auto-generated one translated; "tr-en" would be an uploaded one translated
            if k.endswith("-orig") or k in seen or any(k.endswith("-" + u) for u in subs) or not v:
                continue
            out.append({"key": k, "lang": k, "kind": "translated", "name": v[0].get("name") or k})
            seen.add(k)
    else:  # no auto-generated track: YouTube can still translate the uploaded ones
        for k, v in auto.items():
            src = next((u for u in subs if k.endswith("-" + u)), None)
            lang = k[:-len(src) - 1] if src else None
            if not lang or lang in seen or not v:
                continue
            out.append({"key": k, "lang": lang, "kind": "translated", "name": (v[0].get("name") or lang).split(" from ")[0]})
            seen.add(lang)
    return out


ZERO_WIDTH = re.compile("[\u200b\u200c\u200d\u2060\ufeff]")  # YouTube pads lines with these
SRT_TIME = re.compile(r"(\d+):(\d\d):(\d\d)[,.](\d{1,3})")


def _srt_sec(text: str) -> Optional[float]:
    m = SRT_TIME.search(text)
    if not m:
        return None
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3)) + int(m.group(4).ljust(3, "0")) / 1000


def _srt_stamp(sec: float) -> str:
    ms = max(0, round(sec * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def shift_srt(text: str, cut: Optional[tuple] = None, speed: float = 1.0, rolling: bool = False) -> str:
    """Make subtitles match the clip: keep the lines inside the cut, start them at 0, follow the speed.
    rolling: YouTube's auto captions scroll up, so two lines overlap on screen; each line then ends
    where the next one starts. A line repeated right after itself is merged into one."""
    start = (cut[0] or 0) if cut else 0
    end = cut[1] if cut else None
    cues: list[list] = []
    for block in re.split(r"\n\s*\n", text.replace("\r\n", "\n").replace("\ufeff", "").strip()):
        lines = block.split("\n")
        i = next((j for j, line in enumerate(lines) if "-->" in line), None)
        if i is None:
            continue
        a, _, z = lines[i].partition("-->")
        t0, t1 = _srt_sec(a), _srt_sec(z)
        body = [clean for line in lines[i + 1:] if (clean := ZERO_WIDTH.sub("", line).strip())]
        if t0 is None or t1 is None or not body or t1 <= start or (end is not None and t0 >= end):
            continue
        cues.append([max(t0, start), min(t1, end) if end is not None else t1, body])
    if rolling:
        cues.sort(key=lambda c: c[0])
        for c, nxt in zip(cues, cues[1:]):
            c[1] = min(c[1], nxt[0])
        cues = [c for c in cues if c[1] - c[0] >= 0.05]
    merged: list[list] = []
    for c in cues:
        if merged and merged[-1][2] == c[2] and c[0] - merged[-1][1] < 0.5:
            merged[-1][1] = max(merged[-1][1], c[1])
        else:
            merged.append(c)
    return "".join(f"{n}\n{_srt_stamp((a - start) / speed)} --> {_srt_stamp((b - start) / speed)}\n"
                   + "\n".join(body) + "\n\n" for n, (a, b, body) in enumerate(merged, 1))


def _sub_args(sub: Optional[dict]) -> list[str]:
    if not sub:
        return []
    return ["--write-subs" if sub["kind"] == "uploaded" else "--write-auto-subs",
            "--sub-langs", re.escape(sub["key"]), "--sub-format", "srt/vtt/best", "--convert-subs", "srt"]


def _fetch_subs(runner: Runner, tools: Tools, work: Path, url: str, info: Optional[dict], sub: Optional[dict]):
    """Subtitles in their own quick step, before the video: if YouTube refuses them (it often answers
    "too many requests" for translated ones), the video still downloads, just without them."""
    if not sub:
        return
    runner.on_progress(None, "st_subs")
    cmd = _ytdlp_base(tools, work) + ["--skip-download"] + _sub_args(sub) + _source_args(url, info, work)
    for attempt in range(2):
        tail = runner.run(cmd, check=False)
        if any(work.rglob("*.srt")) or attempt or "429" not in "\n".join(tail):
            return
        runner.on_log("YouTube asked to slow down; trying the subtitles once more in a few seconds.")
        for _ in range(16):
            time.sleep(0.25)
            runner.check()


def _take_subs(runner: Runner, work: Path, sub: Optional[dict], cut: Optional[tuple], speed: float) -> Optional[Path]:
    """The downloaded subtitles, fitted to the cut and speed, or None (and a note) if the site sent none."""
    if not sub:
        return None
    found = sorted(work.rglob("*.srt"))
    text = shift_srt(found[0].read_text(encoding="utf-8-sig", errors="replace"), cut, speed,
                     rolling=sub["kind"] != "uploaded") if found else ""
    for f in found:
        f.unlink(missing_ok=True)
    if not text:
        runner.subs_missing = True
        runner.on_log("No subtitles came back for that language, so the video was saved without them.")
        return None
    p = work / "kutu-subs.srt"
    p.write_text(text, encoding="utf-8")
    return p


def _burn_filter(srt: Path) -> str:
    """FFmpeg reads a filter twice (the filter's own options, then the whole chain), and a path like
    C:/Users/Mert's PC/... has characters that mean something in both. Escape for each, in that order."""
    path = str(srt).replace("\\", "/")
    for special in (r"[\\':]", r"[\\'\[\],;]"):
        path = re.sub(special, lambda m: "\\" + m.group(0), path)
    return "subtitles=" + path


def _small_thumb(e: dict) -> Optional[str]:
    """A thumbnail about the size of a list row (the smallest one at least 160 wide)."""
    thumbs = [t for t in (e.get("thumbnails") or []) if t.get("url")]
    sized = sorted((t for t in thumbs if (t.get("width") or 0) >= 160), key=lambda t: t["width"])
    return (sized or thumbs or [{}])[0].get("url")


def entry_info(e: dict) -> dict:
    """A list row as save_thumbnail() wants it. YouTube keeps every video's big thumbnail at a fixed
    address, so the row's small picture isn't the best there is."""
    thumbs = list(e.get("thumbnails") or [])
    vid = e.get("id") or ""
    if re.fullmatch(r"[\w-]{11}", vid) and "youtube" in str(e.get("url") or e.get("ie_key") or "youtube").lower():
        thumbs += [{"url": f"https://i.ytimg.com/vi/{vid}/{n}.jpg", "width": w, "height": h}
                   for n, w, h in (("maxresdefault", 1280, 720), ("sddefault", 640, 480), ("hqdefault", 480, 360))]
    return {"title": e.get("title") or vid, "id": vid, "thumbnails": thumbs}


def channel_entries(entries: list, start: int = 1) -> list[dict]:
    """Videos of a channel tab as list rows. Nothing ticked: you pick what you want."""
    out = []
    for i, e in enumerate(entries or []):
        if not isinstance(e, dict):
            continue
        title = e.get("title") or e.get("id") or "?"
        url = e.get("url") or e.get("webpage_url") or ""
        if url and not url.startswith("http") and e.get("id"):
            url = f"https://www.youtube.com/watch?v={e['id']}"
        out.append({"index": start + i, "id": e.get("id"), "title": title, "url": url,
                    "duration": e.get("duration"), "thumb": _small_thumb(e), "thumbnails": e.get("thumbnails") or [],
                    "available": bool(url) and not str(title).startswith(("[Private", "[Deleted")),
                    "checked": False})
    return out


def channel_summary(info: dict) -> Optional[dict]:
    """A YouTube channel: name, avatar, banner and its tabs (Videos, Shorts, Live) with the newest batch
    of each. None for an ordinary playlist."""
    if not (info.get("channel_id") and info.get("id") in (info.get("channel_id"), info.get("uploader_id"))):
        return None
    thumbs = {str(t.get("id")): t for t in info.get("thumbnails") or [] if t.get("url")}
    banners = sorted((t for t in thumbs.values() if t.get("width") and t.get("height") and t["width"] > 2 * t["height"]),
                     key=lambda t: t["width"])
    squares = sorted((t for t in thumbs.values() if t.get("width") and t["width"] == t.get("height")),
                     key=lambda t: t["width"])
    tabs = []
    entries = info.get("entries") or []
    nested = [e for e in entries if isinstance(e, dict) and e.get("_type") == "playlist"]
    for e in (nested or [info]):
        key = str(e.get("webpage_url") or "").rstrip("/").rsplit("/", 1)[-1].lower()
        if key not in CHANNEL_TABS:
            key = "videos"
        rows = channel_entries(e.get("entries") or [])
        if rows and key not in [x["key"] for x in tabs]:
            tabs.append({"key": key, "url": e.get("webpage_url") or info.get("webpage_url"), "entries": rows,
                         "more": len(rows) >= CHANNEL_BATCH})
    tabs.sort(key=lambda x: CHANNEL_TABS.index(x["key"]))
    pick = lambda d, k: (d.get(k) or {}).get("url")  # noqa: E731
    return {
        "name": info.get("channel") or info.get("uploader") or info.get("title") or "?",
        "handle": info.get("uploader_id") if str(info.get("uploader_id") or "").startswith("@") else "",
        "avatar": pick(thumbs, "avatar_uncropped") or (squares[-1]["url"] if squares else None),
        "avatar_small": (next((t for t in squares if t["width"] >= 160), squares[-1]) if squares else {}).get("url")
        or pick(thumbs, "avatar_uncropped"),
        "banner": pick(thumbs, "banner_uncropped") or (banners[-1]["url"] if banners else None),
        "banner_small": (next((t for t in banners if t["width"] >= 1000), banners[-1]) if banners else {}).get("url"),
        "tabs": tabs,
    }


def fetch_more(tools: Tools, tab_url: str, start: int, register: Callable = lambda p: None) -> list[dict]:
    """The next batch of a channel tab, as list rows numbered from start."""
    info = fetch_info(tools, tab_url, register, (start, start + CHANNEL_BATCH - 1))
    return channel_entries(info.get("entries") or [], start)


def audio_estimate(summary: dict, fmt: str) -> Optional[float]:
    dur = summary.get("duration")
    if fmt in AUDIO_KBPS and dur:
        return AUDIO_KBPS[fmt] * 1000 / 8 * dur
    return (summary.get("audio_sizes") or {}).get(fmt) or summary.get("audio_bytes")


def pick_thumb(info: dict) -> Optional[str]:
    thumbs = [t for t in (info.get("thumbnails") or []) if t.get("url")]
    sized = [t for t in thumbs if t.get("width") and 320 <= t["width"] <= 960]
    if sized:
        sized.sort(key=lambda t: (not t["url"].split("?")[0].endswith(".jpg"), t["width"]))
        return sized[0]["url"]
    return info.get("thumbnail") or (thumbs[-1]["url"] if thumbs else None)


def thumb_candidates(info: dict) -> list[str]:
    """Thumbnail links, biggest first. YouTube lists sizes it may not have (old videos have no
    maxresdefault), so the caller tries them in order."""
    thumbs = [t for t in (info.get("thumbnails") or []) if t.get("url")]
    thumbs.sort(key=lambda t: ((t.get("width") or 0) * (t.get("height") or 0),
                               t["url"].split("?")[0].lower().endswith((".jpg", ".jpeg")),  # saved as it is
                               t.get("preference") or -99), reverse=True)
    urls = [t["url"] for t in thumbs]
    if info.get("thumbnail") and info["thumbnail"] not in urls:
        urls.insert(0 if not thumbs else len(urls), info["thumbnail"])
    return list(dict.fromkeys(urls))


def save_thumbnail(info: dict, outdir: Path, name: Optional[str] = None,
                   fetch: Optional[Callable[[str], Optional[bytes]]] = None, tag: str = "thumbnail") -> Path:
    """The video's thumbnail at the biggest size the site has, as a JPG (WebP doesn't open everywhere).
    Named like the video with a [thumbnail] tag, or exactly your custom name."""
    import io

    from PIL import Image
    from .tools import http_bytes
    fetch = fetch or (lambda url: http_bytes(url, 20, 20_000_000))
    for url in thumb_candidates(info):
        data = fetch(url)
        if not data:
            continue
        try:
            with Image.open(io.BytesIO(data)) as im:
                im.load()
                if min(im.size) < 2:
                    continue
                pic = im.convert("RGB")
        except Exception:
            continue
        outdir.mkdir(parents=True, exist_ok=True)
        stem = custom_stem(name)
        dest = unique_path(outdir / f"{safe_name(stem)}.jpg") if stem else \
            unique_path(fit_path(outdir, info.get("title") or info.get("id") or tag, [tag], "jpg"))
        if url.split("?")[0].lower().endswith((".jpg", ".jpeg")) and data[:3] == b"\xff\xd8\xff":
            dest.write_bytes(data)  # already a JPG: keep it exactly as the site made it
        else:
            pic.save(dest, "JPEG", quality=95)
        return dest
    raise KutuError("err_no_thumb")


# the video's thumbnail goes inside these as their cover: File Explorer and music players show it.
# MP4 was checked in DaVinci Resolve (imports normally, no extra still on the timeline); MKV and MOV weren't.
COVER_FORMATS = ("mp3", "m4a", "mp4")


def _embed_cover(runner: Runner, tools: Tools, path: Path, jpg: Path) -> None:
    """Put the thumbnail inside the file as its cover. If that fails, the file stays as it was."""
    out = path.with_name(path.stem + ".cover" + path.suffix)
    video = path.suffix.lower() == ".mp4"
    args = ["-i", str(path), "-i", str(jpg), "-map", "0:V:0" if video else "0:a", "-map", "0:a?" if video else "1:0"]
    args += (["-map", "1:0", "-disposition:v:1", "attached_pic", "-movflags", "+faststart"] if video
             else ["-disposition:v:0", "attached_pic"])
    args += ["-c", "copy"]
    if path.suffix.lower() == ".mp3":
        args += ["-id3v2_version", "3", "-metadata:s:v", "title=Album cover", "-metadata:s:v", "comment=Cover (front)"]
    try:
        run_ffmpeg(runner, tools, args + [str(out)], None, "st_remux")
        os.replace(out, path)
    except KutuError:
        runner.check()
        out.unlink(missing_ok=True)
        runner.on_log("Couldn't add the cover picture; the file is saved without it.")


# --------------------------------------------------------------------------- jobs: download

def _ytdlp_base(tools: Tools, work: Path) -> list[str]:
    if not tools.ytdlp:
        raise KutuError("err_no_ytdlp")
    cmd = [
        tools.ytdlp,
        "--newline", "--progress", "--color", "no_color", "--encoding", "utf-8",
        "--progress-template", "download:KUTU|%(progress._percent_str)s|%(progress._speed_str)s|%(progress._eta_str)s|%(info.playlist_index)s|%(info.n_entries)s",
        "--print", "after_move:KUTUFILE|%(filepath)s",
        "--no-mtime", "--windows-filenames", "--no-playlist", "--force-overwrites", "--ignore-config",
        # each video in a folder of its own: two playlist videos with the same title can't overwrite each other
        "-P", str(work), "-o", "%(autonumber)s/%(title).150B.%(ext)s",
    ]
    if tools.ffmpeg:
        cmd += ["--ffmpeg-location", str(Path(tools.ffmpeg).parent)]
    return cmd + tools.js_args()


def _source_args(url: str, info: Optional[dict], work: Path) -> list[str]:
    """Reuse the info we already fetched for the preview (saves the 3–5 s re-extraction),
    unless it's old enough that the stream links may have expired."""
    if info and info.get("_type") != "playlist" and time.time() - info.get("_kutu_fetched", 0) < 20 * 60:
        p = work / "info.json"
        p.write_text(json.dumps(info), encoding="utf-8")
        return ["--load-info-json", str(p)]
    return [url]


def _playlist_args(cmd: list[str], url: str, items: Optional[list]) -> list[str]:
    """Selected playlist entries (1-based, as listed in the preview), or the links of videos picked from a
    channel (by link, not position: a new upload would shift the positions)."""
    if items and isinstance(items[0], str):
        return cmd + ["--ignore-errors"] + list(items)
    cmd = [c for c in cmd if c != "--no-playlist"]
    return cmd + ["--yes-playlist", "--ignore-errors", "--playlist-items", ",".join(map(str, items)), url]


def use_sections(cut: Optional[tuple], duration: Optional[float], video: bool) -> bool:
    """Download only the range, or the whole thing and cut locally? Fetching a range goes through
    FFmpeg, which YouTube serves far slower than yt-dlp's own downloader. So ranges are only worth
    it when they skip a lot: a minute out of a long stream. Medium cuts download whole, then get
    cut, sped up and re-encoded in one local pass (which can use the graphics card)."""
    if not cut:
        return False
    if not duration:
        return True  # unknown length (live, odd sites): don't risk downloading hours
    length = (cut[1] if cut[1] is not None else duration) - (cut[0] or 0)
    skipped = duration - length
    if not video:
        return skipped >= 3600  # audio is small: whole-file downloads are cheap
    return skipped >= 1800 or (duration >= 1200 and length <= 0.15 * duration)


def _section_args(cut: Optional[tuple], video: bool, speed: float = 1.0) -> list[str]:
    """Download only part of it. yt-dlp lets FFmpeg fetch just that range; forcing keyframes at the
    cuts makes FFmpeg re-encode the edges so the clip starts and ends on the exact second you typed
    (a plain copy can only start at the nearest keyframe, often a few seconds early)."""
    if not cut:
        return []
    start, end = cut
    spec = f"*{start or 0:.3f}-{f'{end:.3f}' if end is not None else 'inf'}"
    enc = ("-c:v libx264 -crf 16 -preset veryfast -pix_fmt yuv420p -c:a aac -b:a 256k -f matroska" if video
           else "-vn -c:a flac -f matroska")  # audio: lossless in between, the final format comes after
    if speed != 1.0:  # the speed change rides along in the same encode
        enc = (f"-vf setpts=PTS/{speed:g} " if video else "") + f"-af {atempo_chain(speed)} " + enc
    # --no-quiet: --print implies quiet, which would silence FFmpeg and with it the progress
    return ["--no-quiet", "--download-sections", spec, "--force-keyframes-at-cuts", "--downloader-args",
            "ffmpeg_o:" + enc]


TIME_RE = re.compile(r"time=(\d+):(\d+):(\d+(?:\.\d+)?)")


def _run_ytdlp(runner: Runner, cmd: list[str], expected: int = 1, length: Optional[float] = None) -> list[Path]:
    files: list[Path] = []
    seen: list[str] = []

    def on_line(line: str):
        m = TIME_RE.search(line) if length else None
        if m:  # section downloads run through FFmpeg, which reports time instead of percent
            t = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
            runner.on_progress(min(99.0, t / length * 100), "st_downloading")
            return
        if line.startswith("KUTUFILE|"):
            files.append(Path(line.split("|", 1)[1]))
        elif line.startswith("KUTU|"):
            fields = line.split("|")
            m = re.search(r"([\d.]+)%", fields[1] if len(fields) > 1 else "")
            if m:
                speed = fields[2].strip() if len(fields) > 2 else ""
                eta = fields[3].strip() if len(fields) > 3 else ""
                idx = fields[4].strip() if len(fields) > 4 else ""
                n = fields[5].strip() if len(fields) > 5 else ""
                if idx.isdigit() and idx not in seen:
                    seen.append(idx)
                total = expected if expected > 1 else (int(n) if n.isdigit() else 0)
                item = f"{max(1, len(seen))}/{total}" if total > 1 else ""
                extra = "  ·  ".join(x for x in (item, speed, eta and f"ETA {eta}") if x and "Unknown" not in x and x != "N/A")
                runner.on_progress(float(m.group(1)), "st_downloading" + ("|" + extra if extra else ""))
        elif "[Merger]" in line or "[ExtractAudio]" in line:
            runner.on_progress(None, "st_merging")

    runner.on_progress(None, "st_starting")
    t0 = time.monotonic()
    tail = runner.run(cmd, on_line, check=expected <= 1)
    files = [f for f in dict.fromkeys(files) if f.exists()]
    size = sum(f.stat().st_size for f in files)
    took = time.monotonic() - t0
    runner.on_log(f"⏱ Download took {fmt_duration(took) or '0:00'} ({fmt_size(size)}"
                  + (f", {fmt_size(size / took)}/s)" if took > 1 else ")"))
    if not files:
        text = "\n".join(tail)
        raise KutuError(classify(text) if runner.last_code else "err_generic",
                        text or "yt-dlp finished but no file was produced.")
    if expected > 1 and len(files) < expected:
        runner.warnings.append(f"{expected - len(files)}")  # some entries were private/removed
    return files


def _refresh_dub(runner, tools, url):
    runner.check()
    try:
        info = fetch_info(tools, url, register=lambda p: setattr(runner, "_proc", p))
    finally:
        runner._proc = None
        runner.check()
    return info


def download_video(runner: Runner, tools: Tools, url: str, outdir: Path,
                   max_height: Optional[int] = None, edit_friendly: bool = True,
                   speed: float = 1.0, fmt: str = "mp4", info: Optional[dict] = None,
                   items: Optional[list[int]] = None, cut: Optional[tuple] = None,
                   fit_mb: Optional[float] = None, force: bool = False, name: Optional[str] = None,
                   audio_lang: Optional[str] = None, sub: Optional[dict] = None, burn: bool = False) -> list[Path]:
    """Highest available quality up to max_height (never lowered to get a codec).
    audio_lang picks a dub; sub (from subtitle_options) is saved as an SRT next to the video, or burned in.

    Streams are merged into MKV in the work folder (MKV accepts every codec), then one FFmpeg
    pass produces the final container: copy when possible, H.264/AAC when edit-friendly
    (or MOV) needs it, plus the speed change.
    """
    outdir.mkdir(parents=True, exist_ok=True)
    work = new_work_dir()
    try:
        sort = [f"res:{max_height}" if max_height else "res"]
        if edit_friendly or fmt == "mov":
            sort += ["vcodec:h264", "acodec:aac"]
        if items:  # a dub or subtitle language is picked per video, not for a whole playlist
            audio_lang, sub = None, None
        if audio_lang and time.time() - (info or {}).get("_kutu_fetched", 0) >= 20 * 60:
            info = _refresh_dub(runner, tools, url)
        pick = "bv*+ba/b"
        exact = None if items else pick_streams(info, max_height, edit_friendly, audio_lang)
        if audio_lang:
            if not exact:
                raise KutuError("err_dub")
            pick = exact  # never silently fall back to another language
        elif exact:  # the very streams the preview's size was worked out from; yt-dlp's own pick if they're gone
            pick = f"{exact}/{pick}"
        video = next((f for f in (info or {}).get("formats") or []
                      if exact and str(f.get("format_id")) == exact.split("+")[0]), {})
        vc = str(video.get("vcodec", ""))
        replace_audio = bool(audio_lang and exact and "+" in exact and video.get("acodec") not in (None, "none"))
        runner.overall.heavy = bool(fit_mb or speed != 1 or cut or ((edit_friendly or fmt == "mov")
                                                                    and not vc.startswith(("avc1", "h264"))))
        cmd = _ytdlp_base(tools, work) + ["-f", pick, "-S", ",".join(sort), "--merge-output-format", "mkv"]
        if replace_audio:
            # Keep the requested second input, then remove the first input's embedded audio.
            cmd += ["--audio-multistreams", "--postprocessor-args", "Merger+ffmpeg_o:-map -0:a"]
        if fmt in COVER_FORMATS and not fit_mb:  # the thumbnail becomes the file's cover in File Explorer
            cmd += ["--write-thumbnail", "--convert-thumbnails", "jpg"]
        _fetch_subs(runner, tools, work, url, info, sub)
        local_cut, local_speed = None, speed
        if items:
            cut = None  # one range for a whole playlist makes no sense
            files = _run_ytdlp(runner, _playlist_args(cmd, url, items), len(items))
        else:
            dur = (info or {}).get("duration")
            cut = check_cut(cut, dur)
            if use_sections(cut, dur, True):  # cut and speed happen while downloading
                runner.on_log("Downloading only the part you picked.")
                section = _section_args(cut, True, speed)
                if replace_audio:
                    # Sections bypass the merger. Select picture from input 0 and the dub from input 1.
                    section[-1] += " -map -0 -map -1 -map 0:V:0 -map 1:a:0"
                files = _run_ytdlp(runner, cmd + section + _source_args(url, info, work),
                                   length=_cut_length(cut, info))
                local_speed = 1.0
            else:  # whole file at full speed; cut + speed + codec later in one local pass
                if cut:
                    runner.on_log("Downloading the whole video, then cutting it here (faster for this length).")
                files = _run_ytdlp(runner, cmd + _source_args(url, info, work))
                local_cut = cut
        srt = _take_subs(runner, work, sub, cut, speed)  # timed to the finished clip
        burn_srt = srt if burn else None
        out = []
        for f in files:
            if fit_mb and fmt in FIT_FORMATS and _fit_needed(tools, f, fit_mb, local_cut, local_speed):
                # it'll be squeezed anyway: go straight from the download, one (two-pass) encode
                f2 = f.with_name(f.stem + ".fit." + fmt)
                fit_media(runner, tools, f, f2, fmt, fit_mb, local_cut, local_speed, force, burn_srt)
                f.unlink(missing_ok=True)
                squeezed = True
            else:  # (a squeeze after this starts from the finished video, subtitles already in it)
                f2 = _finish_video(runner, tools, f, edit_friendly or fmt == "mov", local_speed, fmt, local_cut,
                                   burn_srt)
                f2, squeezed = fit_finished(runner, tools, f2, fmt, fit_mb, force)
            cover = f.parent / f"{f.stem}.jpg"  # yt-dlp saves it next to the video
            if fmt in COVER_FORMATS and not fit_mb and cover.is_file():
                _embed_cover(runner, tools, f2, cover)
            p = probe(tools, f2)
            tags = [quality_label(p["w"], p["h"]), cut_tag(cut), speed_tag(speed),
                    f"{fit_mb:g}MB" if squeezed else ""]
            runner.resolution = tags[0]
            if name and custom_stem(name) and not items:
                dest = custom_dest(outdir, name, fmt)
            else:
                dest = unique_path(fit_path(outdir, f.stem, tags, fmt))
            if srt and not burn:  # same name as the video, so editors and players pair them up
                dest = unique_pair(dest, ".srt")
                _save_pair(f2, srt, dest)
            else:
                shutil.move(str(f2), dest)
            out.append(dest)
        return out
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _save_pair(video: Path, subs: Path, dest: Path):
    sidecar = dest.with_suffix(".srt")
    # Create exclusively so rollback never removes an existing subtitle.
    target = sidecar.open("xb")
    try:
        with target, subs.open("rb") as source:
            shutil.copyfileobj(source, target)
        shutil.move(str(video), dest)
    except OSError:
        sidecar.unlink(missing_ok=True)
        raise


def _cut_input(cut: Optional[tuple], length: Optional[float]) -> tuple[list[str], Optional[float]]:
    """FFmpeg input options for an exact cut (seek before -i + re-encode = frame-exact), and the new length."""
    if not cut:
        return [], length
    start, end = cut
    args = ["-ss", f"{start:.3f}"] if start else []
    if end is not None:
        args += ["-t", f"{end - (start or 0):.3f}"]
    return args, ((end if end is not None else (length or 0)) - (start or 0)) or None


def _finish_video(runner: Runner, tools: Tools, path: Path, edit_friendly: bool, speed: float, fmt: str,
                  cut: Optional[tuple] = None, burn: Optional[Path] = None) -> Path:
    info = probe(tools, path)
    need_v = info["v"] is not None and ((edit_friendly and info["v"] != "h264") or speed != 1.0 or bool(cut)
                                        or bool(burn))
    need_a = info["a"] is not None and ((edit_friendly and info["a"] not in ("aac", "mp3")) or speed != 1.0
                                        or bool(cut))
    if fmt in ("mp4", "mov") and info["a"] not in (None, "aac", "mp3", "opus", "alac"):
        need_a = True  # e.g. vorbis can't go in MP4
    if not (need_v or need_a) and path.suffix.lower() == "." + fmt:
        return path
    out = path.with_name(path.stem + ".kutu-out." + fmt)

    pre, length = _cut_input(cut, info["duration"])

    def build(vcodec: list[str]) -> list[str]:
        args = pre + ["-i", str(path), "-map", "0:V:0?", "-map", "0:a:0?"]
        if info["v"]:
            if need_v:
                vf = ["scale=trunc(iw/2)*2:trunc(ih/2)*2"]
                if speed != 1.0:
                    vf.insert(0, f"setpts=PTS/{speed:g}")
                if burn:  # last, so the text is drawn at the final size and timing
                    vf.append(_burn_filter(burn))
                args += ["-vf", ",".join(vf)] + vcodec
            else:
                args += ["-c:v", "copy"]
        if info["a"]:
            if need_a:
                if speed != 1.0:
                    args += ["-af", atempo_chain(speed)]
                args += ["-c:a", "aac", "-b:a", "192k"]
            else:
                args += ["-c:a", "copy"]
        if fmt in ("mp4", "mov"):
            args += ["-movflags", "+faststart"]
        return args + [str(out)]

    dur = length / speed if length else None
    if need_v:
        encode_h264(runner, tools, build, 17, dur, "st_encoding")
    else:
        run_ffmpeg(runner, tools, build([]), dur, "st_encoding" if need_a else "st_remux")
    path.unlink(missing_ok=True)
    final = path.with_suffix("." + fmt)
    os.replace(out, final)
    return final


def _cut_length(cut: Optional[tuple], info: Optional[dict]) -> Optional[float]:
    if not cut:
        return None
    end = cut[1] if cut[1] is not None else (info or {}).get("duration")
    return (end - (cut[0] or 0)) if end else None


def download_audio(runner: Runner, tools: Tools, url: str, outdir: Path, speed: float = 1.0,
                   fmt: str = "mp3", info: Optional[dict] = None, items: Optional[list[int]] = None,
                   cut: Optional[tuple] = None, fit_mb: Optional[float] = None, force: bool = False,
                   name: Optional[str] = None, audio_lang: Optional[str] = None) -> list[Path]:
    outdir.mkdir(parents=True, exist_ok=True)
    if not tools.ffmpeg:
        raise KutuError("err_no_ffmpeg")
    work = new_work_dir()
    try:
        sel = {"m4a": "ba[acodec^=mp4a]/ba/b", "opus": "ba[acodec=opus]/ba/b"}.get(fmt, "ba/b")
        if audio_lang and not items:
            if time.time() - (info or {}).get("_kutu_fetched", 0) >= 20 * 60:
                info = _refresh_dub(runner, tools, url)
            if not any(f.get("language") == audio_lang and f.get("acodec") not in (None, "none")
                       and f.get("vcodec") in (None, "none") for f in info.get("formats", [])):
                raise KutuError("err_dub")
            want = [c.replace("ba", f"ba[language={audio_lang}]", 1) for c in sel.split("/") if c.startswith("ba")]
            sel = "/".join(want)
        base = _ytdlp_base(tools, work) + ["-f", sel]
        if fmt in COVER_FORMATS and not fit_mb:  # becomes the file's cover (not when it must fit a size)
            base += ["--write-thumbnail", "--convert-thumbnails", "jpg"]
        extract = ["-x", "--audio-format", fmt, "--audio-quality", "0"]
        local_cut, local_speed = None, speed
        if items:
            cut = None
            post = speed != 1.0 or bool(fit_mb and fmt in FIT_FORMATS)
            files = _run_ytdlp(runner, _playlist_args(base + ([] if post else extract), url, items), len(items))
        else:
            dur = (info or {}).get("duration")
            cut = check_cut(cut, dur)
            if use_sections(cut, dur, False):
                files = _run_ytdlp(runner, base + extract + _section_args(cut, False, speed) +
                                   _source_args(url, info, work), length=_cut_length(cut, info))
                local_speed, post = 1.0, False
            else:
                local_cut = cut
                post = bool(cut) or speed != 1.0 or bool(fit_mb and fmt in FIT_FORMATS)
                # cut / speed / size: keep the original stream and encode once at the end
                files = _run_ytdlp(runner, base + ([] if post else extract) + _source_args(url, info, work))
        out = []
        for f in files:
            squeezed = False
            if post:
                f, squeezed = _finish_audio(runner, tools, f, fmt, local_cut, local_speed, fit_mb, force)
            elif fit_mb:
                f, squeezed = fit_finished(runner, tools, f, fmt, fit_mb, force)
            stem = f.stem[:-4] if f.stem.endswith(".fit") else f.stem
            cover = f.parent / f"{stem}.jpg"
            if fmt in COVER_FORMATS and cover.is_file():
                _embed_cover(runner, tools, f, cover)
            tags = [cut_tag(cut), speed_tag(speed), f"{fit_mb:g}MB" if squeezed else ""]
            if name and custom_stem(name) and not items:
                dest = custom_dest(outdir, name, fmt)
            else:
                dest = unique_path(fit_path(outdir, stem, tags, fmt))
            shutil.move(str(f), dest)
            out.append(dest)
        return out
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _finish_audio(runner: Runner, tools: Tools, src: Path, fmt: str, cut: Optional[tuple], speed: float,
                  fit_mb: Optional[float], force: bool) -> tuple[Path, bool]:
    """Original audio stream → final format in one encode: cut, speed and size included."""
    out = src.with_name(src.stem + ".kutu-out." + fmt)
    if fit_mb and fmt in FIT_FORMATS and _fit_needed(tools, src, fit_mb, cut, speed, audio_fmt=fmt):
        fit_media(runner, tools, src, out, fmt, fit_mb, cut, speed, force)
        squeezed = True
    else:
        p = probe(tools, src)
        pre, length = _cut_input(cut, p["duration"])
        af = ["-af", atempo_chain(speed)] if speed != 1.0 else []
        run_ffmpeg(runner, tools, pre + ["-i", str(src), "-vn", "-map", "0:a:0"] + af + AUDIO_ENC[fmt] + [str(out)],
                   length / speed if length else None, "st_encoding")
        squeezed = False
        if fit_mb and fmt in FIT_FORMATS and out.stat().st_size > fit_limit(fit_mb):  # guessed wrong: squeeze
            fit_media(runner, tools, src, out, fmt, fit_mb, cut, speed, force)
            squeezed = True
    src.unlink(missing_ok=True)
    final = out.with_name(src.stem + "." + fmt)
    os.replace(out, final)
    return final, squeezed


def _fit_needed(tools: Tools, src: Path, mb: float, cut: Optional[tuple], speed: float,
                audio_fmt: Optional[str] = None) -> bool:
    """Will the result clearly be over the limit? Then skip the normal encode and squeeze straight away."""
    p = probe(tools, src)
    dur = p["duration"]
    if not dur:
        return True
    length = ((cut[1] if cut[1] is not None else dur) - (cut[0] or 0)) if cut else dur
    if audio_fmt:  # the normal audio encode's rough bitrate
        est = AUDIO_KBPS.get(audio_fmt, 256) * 1000 / 8 * length / speed
    else:
        est = src.stat().st_size * (length / dur) / speed
    return est > fit_limit(mb) * 1.05


# --------------------------------------------------------------------------- fit under a size limit

FIT_PRESETS = [10, 20, 25, 50]              # MB, decimal: 20 MB = 20,000,000 bytes (the strict reading)
FIT_NOTES = {20: "Discord", 25: "Gmail"}    # small hints next to the sizes; update when they change
FIT_FORMATS = {"mp4", "mkv", "mov", "mp3", "m4a", "opus"}  # lossless (wav/flac) and GIF can't be aimed
FIT_MARGIN = 0.96                           # aim a little under, so the container never tips it over
AUDIO_FIT_MAX = {"mp3": 320, "m4a": 256, "opus": 256}
AUDIO_FIT_ENC = {"mp3": "libmp3lame", "m4a": "aac", "opus": "libopus"}


def fit_limit(mb: float) -> int:
    return int(mb * 1_000_000)


def plan_fit(length: Optional[float], mb: float, video: bool, short: Optional[int] = None,
             fps: Optional[float] = None, fmt: str = "mp3", force: bool = False) -> dict:
    """How to spend the budget: bitrates, and for video the resolution/fps that still look decent.
    Raises err_fit_small when it would look awful; with force=True ('make it anyway') it goes as low
    as it takes, down to 144p, and only gives up (err_fit_impossible) when even that can't fit."""
    if not length:
        raise KutuError("err_fit_unknown")
    total = fit_limit(mb) * 8 * FIT_MARGIN / length / 1000  # kbit/s for everything
    if not video:
        a = min(AUDIO_FIT_MAX.get(fmt, 256), int(total))
        if a < 32 and not force:
            raise KutuError("err_fit_small")
        if a < 8:
            raise KutuError("err_fit_impossible")
        return {"a": a, "v": 0, "h": None, "fps": None}
    a = 128 if total >= 1200 else 96 if total >= 600 else 64
    if total < 300:  # forced and tiny: audio takes a small share too
        a = max(16, min(64, int(total * 0.25)))
    v = int(total - a)
    if v < 150 and not force:
        raise KutuError("err_fit_small")
    if v < 20:
        raise KutuError("err_fit_impossible")
    h = (None if v >= 6000 else 1080 if v >= 3500 else 720 if v >= 1400 else 480 if v >= 700 else
         360 if v >= 350 else 240 if v >= 150 else 144)
    if h and short and short <= h:
        h = None  # never upscale
    f = 30 if (fps and fps > 31 and v < 2500) else None
    if v < 100:
        f = 15  # every bit counts at this point
    return {"a": a, "v": v, "h": h, "fps": f}


def fit_media(runner: Runner, tools: Tools, src: Path, dest: Path, fmt: str, mb: float,
              cut: Optional[tuple] = None, speed: float = 1.0, force: bool = False,
              burn: Optional[Path] = None) -> dict:
    """Encode src into dest so it lands under mb megabytes. Video: two-pass x264 (the reliable way to hit
    a size); the processor does it, graphics-card encoders can't aim this precisely."""
    info = probe(tools, src)
    length = info["duration"]
    pre = []
    if cut:
        start, end = cut
        if start:
            pre += ["-ss", f"{start:.3f}"]
        if end is not None:
            pre += ["-t", f"{end - (start or 0):.3f}"]
        length = (end if end is not None else (length or 0)) - (start or 0)
    out_len = length / speed if length else None
    video = fmt in VIDEO_FORMATS
    if video and not info["v"]:
        raise KutuError("err_no_video_stream")
    if not video and not info["a"]:
        raise KutuError("err_no_audio_stream")
    plan = plan_fit(out_len, mb, video, short_side(info["w"], info["h"]), info["fps"], fmt, force)
    limit = fit_limit(mb)
    inp = pre + ["-i", str(src)]
    af = ["-af", atempo_chain(speed)] if (speed != 1.0 and info["a"]) else []
    runner.on_log(f"Fitting under {mb:g} MB: plan {plan}")
    v, a = plan["v"], plan["a"]

    def low_rate(kbps: int, enc: str) -> list[str]:
        """At tiny audio bitrates a lower sample rate is what lets the encoder actually stay that small."""
        if kbps > 48:
            return []
        if enc == "libopus":  # Opus only takes 8/12/16/24/48 kHz
            return ["-ar", "16000" if kbps <= 24 else "24000"]
        return ["-ar", "16000" if kbps <= 24 else "22050"]
    for attempt in range(4 if force else 3):
        if video:
            vf = []
            if speed != 1.0:
                vf.append(f"setpts=PTS/{speed:g}")
            if plan["h"]:
                # fit inside that quality's 16:9 frame (1280x720 for 720p, turned for vertical video), the
                # way YouTube names qualities: a wide 1920x864 becomes 1280x576, which YouTube calls 720p
                hh = plan["h"]
                ww = round(hh * 16 / 9 / 2) * 2
                vf.append(f"scale='if(gt(iw,ih),{ww},{hh})':'if(gt(iw,ih),{hh},{ww})'"
                          ":force_original_aspect_ratio=decrease")
            if plan["fps"]:
                vf.append(f"fps={plan['fps']}")
            vf.append("scale=trunc(iw/2)*2:trunc(ih/2)*2")
            if burn:
                vf.append(_burn_filter(burn))
            log = str(dest.parent / "fit2pass")
            x264 = ["-c:v", "libx264", "-preset", "medium", "-b:v", f"{v}k", "-pix_fmt", "yuv420p",
                    "-passlogfile", log, "-vf", ",".join(vf)]
            run_ffmpeg(runner, tools, inp + ["-map", "0:V:0"] + x264 + ["-pass", "1", "-an", "-f", "null", "-"],
                       out_len, "st_fit_1")
            args = inp + ["-map", "0:V:0", "-map", "0:a:0?"] + x264 + ["-pass", "2"]
            if info["a"]:
                args += af + ["-c:a", "aac", "-b:a", f"{a}k"] + low_rate(a, "aac")
            if fmt in ("mp4", "mov"):
                args += ["-movflags", "+faststart"]
            run_ffmpeg(runner, tools, args + [str(dest)], out_len, "st_fit_2")
        else:
            run_ffmpeg(runner, tools, inp + ["-vn", "-map", "0:a:0"] + af +
                       ["-c:a", AUDIO_FIT_ENC[fmt], "-b:a", f"{a}k"] + low_rate(a, AUDIO_FIT_ENC[fmt]) + [str(dest)],
                       out_len, "st_fit_2")
        size = dest.stat().st_size
        runner.on_log(f"Result: {fmt_size(size)} (limit {fmt_size(limit)})")
        if size <= limit:
            return plan
        shrink = limit * FIT_MARGIN / size  # rare: overshot, try again a bit smaller
        if video:
            v = int(v * shrink)
            if force:  # the sound shares the overshoot, or a tiny video can never get under
                a = max(8, int(a * shrink))
            if v < (10 if force else 100):
                break
        else:
            a = int(a * shrink)
            if a < (6 if force else 24):
                break
    raise KutuError("err_fit_failed")


def fit_finished(runner: Runner, tools: Tools, path: Path, fmt: str, mb: Optional[float],
                 force: bool = False) -> tuple[Path, bool]:
    """After a download: already small enough → untouched. Otherwise squeeze it. (path, squeezed?)"""
    if not mb or fmt not in FIT_FORMATS or path.stat().st_size <= fit_limit(mb):
        if mb:
            runner.on_log(f"Already under {mb:g} MB: left as it is.")
        return path, False
    out = path.with_name(path.stem + ".fit." + fmt)
    fit_media(runner, tools, path, out, fmt, mb, force=force)
    path.unlink(missing_ok=True)
    return out, True


# --------------------------------------------------------------------------- jobs: convert

def convert_file(runner: Runner, tools: Tools, src: Path, target: str, outdir: Path,
                 speed: float = 1.0, cut: Optional[tuple] = None, fit_mb: Optional[float] = None,
                 force: bool = False, frame_at: float = 0.0) -> list[Path]:
    target = target.lower()
    kind = kind_of(src)
    if kind is None:
        raise KutuError("err_unknown_type")
    if target not in TARGETS[kind]:
        raise KutuError("err_unknown_type", f"{kind} → {target} isn't supported")
    if target == "frame":
        return save_frame(runner, tools, src, outdir, frame_at)
    if target == "gif":
        return make_gif(runner, tools, src, outdir, speed=speed, start=(cut or (None, None))[0],
                        end=(cut or (None, None))[1])
    outdir.mkdir(parents=True, exist_ok=True)
    work = new_work_dir()
    try:
        tmp = work / f"out.{target}"
        if kind == "image":
            runner.check()
            _convert_image(runner, src, tmp, target)
            runner.check()
            runner.on_progress(100, "st_done")
            tags = []
        else:
            cut = check_cut(cut, probe(tools, src)["duration"])
            squeezed = False
            if fit_mb and target in FIT_FORMATS:
                if not cut and speed == 1.0 and src.stat().st_size <= fit_limit(fit_mb):
                    _convert_media(runner, tools, src, tmp, target, speed, cut)  # probably fits as it is
                if not tmp.exists() or tmp.stat().st_size > fit_limit(fit_mb):
                    tmp.unlink(missing_ok=True)
                    fit_media(runner, tools, src, tmp, target, fit_mb, cut, speed, force)
                    squeezed = True
                else:
                    runner.on_log(f"Already under {fit_mb:g} MB: no squeezing needed.")
            else:
                _convert_media(runner, tools, src, tmp, target, speed, cut)
            tags = [cut_tag(cut), speed_tag(speed), f"{fit_mb:g}MB" if squeezed else ""]
        dest = unique_path(fit_path(outdir, src.stem, tags, target))
        shutil.move(str(tmp), dest)
        runner.on_log(f"Saved: {dest}  ({fmt_size(dest.stat().st_size)})")
        return [dest]
    finally:
        shutil.rmtree(work, ignore_errors=True)


def save_frame(runner: Runner, tools: Tools, src: Path, outdir: Path, at: float = 0.0) -> list[Path]:
    """One frame of a video as a PNG at full resolution (lossless: good for thumbnails and stills)."""
    info = probe(tools, src)
    if not info["v"]:
        raise KutuError("err_no_video_stream")
    if at < 0 or (info["duration"] and at >= info["duration"]):
        raise KutuError("err_frame_late")
    outdir.mkdir(parents=True, exist_ok=True)
    work = new_work_dir()
    try:
        tmp = work / "frame.png"
        run_ffmpeg(runner, tools, ["-ss", f"{at:.3f}", "-i", str(src), "-frames:v", "1", "-update", "1", str(tmp)],
                   None, "st_converting")
        if not tmp.is_file():  # past the last frame (the length is rounded)
            raise KutuError("err_frame_late")
        runner.on_progress(100, "st_done")
        dest = unique_path(fit_path(outdir, src.stem, ["frame " + cut_tag((at, None)).split("-")[0]], "png"))
        shutil.move(str(tmp), dest)
        runner.on_log(f"Saved: {dest}  ({fmt_size(dest.stat().st_size)})")
        return [dest]
    finally:
        shutil.rmtree(work, ignore_errors=True)


GIF_WIDTHS = [320, 480, 640, 0]  # 0 = original
GIF_FPS = [10, 15, 24]


def parse_time(text: str) -> Optional[float]:
    """'1:23', '83', '0:01:23.5' → seconds. Empty → None. Invalid → ValueError."""
    text = (text or "").strip().replace(",", ".")
    if not text:
        return None
    parts = text.split(":")
    if len(parts) > 3 or not all(re.fullmatch(r"\d+", p) for p in parts[:-1]) \
            or not re.fullmatch(r"\d+(\.\d+)?", parts[-1]):
        raise ValueError(text)  # decimals only in the seconds
    if any(float(p) >= 60 for p in parts[1:]):
        raise ValueError(text)  # 1:90 or 1:75:00 is a typo; 90 alone means 90 seconds
    sec = 0.0
    for p in parts:
        sec = sec * 60 + float(p)
    return sec


def make_gif(runner: Runner, tools: Tools, src: Path, outdir: Path, width: int = 480, fps: int = 15,
             start: Optional[float] = None, end: Optional[float] = None, speed: float = 1.0) -> list[Path]:
    """Two-pass-quality GIF in one FFmpeg run: build a palette from the clip, then dither with it.
    Without the palette step GIFs come out grainy and banded."""
    info = probe(tools, src)
    if not info["v"]:
        raise KutuError("err_no_video_stream")
    start = start or 0.0
    total = info["duration"]
    if end is not None and end <= start:
        raise KutuError("err_gif_range")
    length = (end if end is not None else (total or 0)) - start
    outdir.mkdir(parents=True, exist_ok=True)
    work = new_work_dir()
    try:
        tmp = work / "out.gif"
        chain = []
        if speed != 1.0:
            chain.append(f"setpts=PTS/{speed:g}")
        chain.append(f"fps={fps}")
        chain.append(f"scale='min(iw,{width})':-1:flags=lanczos" if width else "scale=iw:-1:flags=lanczos")  # never upscale
        graph = (",".join(chain) + ",split[a][b];[a]palettegen=stats_mode=diff[p];"
                 "[b][p]paletteuse=dither=bayer:bayer_scale=5:diff_mode=rectangle")
        args = []
        if start:
            args += ["-ss", f"{start:.3f}"]
        if end is not None:
            args += ["-t", f"{end - start:.3f}"]
        args += ["-i", str(src), "-filter_complex", graph, "-loop", "0", str(tmp)]
        dur = length / speed if length > 0 else None
        run_ffmpeg(runner, tools, args, dur, "st_converting")
        rng = (start or None, end) if (start or end is not None) else None
        tags = [f"{width}px" if width else "", f"{fps}fps", cut_tag(rng), speed_tag(speed)]
        dest = unique_path(fit_path(outdir, src.stem, tags, "gif"))
        shutil.move(str(tmp), dest)
        runner.on_log(f"Saved: {dest}  ({fmt_size(dest.stat().st_size)})")
        return [dest]
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _convert_media(runner: Runner, tools: Tools, src: Path, dest: Path, target: str, speed: float,
                   cut: Optional[tuple] = None):
    info = probe(tools, src)
    length = info["duration"]
    args = []
    if cut:  # input-side seek + re-encode = exact to the frame
        start, end = cut
        if start:
            args += ["-ss", f"{start:.3f}"]
        if end is not None:
            args += ["-t", f"{end - (start or 0):.3f}"]
        length = (end if end is not None else (length or 0)) - (start or 0)
    dur = length / speed if length else None
    args += ["-i", str(src)]
    af = ["-af", atempo_chain(speed)] if (speed != 1.0 and info["a"]) else []
    if target in VIDEO_FORMATS:
        if not info["v"]:
            raise KutuError("err_no_video_stream")
        mkv_ok = target == "mkv"  # MKV holds any codec: changing the box never needs a re-encode
        if speed == 1.0 and not cut and (mkv_ok or (info["v"] == "h264" and info["a"] in (None, "aac", "mp3"))):
            # already H.264/AAC: just re-box it (seconds instead of minutes, zero quality loss)
            args += ["-map", "0:V:0", "-map", "0:a:0?", "-c", "copy"]
            if target in ("mp4", "mov"):
                args += ["-movflags", "+faststart"]
            args.append(str(dest))
            run_ffmpeg(runner, tools, args, dur, "st_converting")
            return
        vf = ["scale=trunc(iw/2)*2:trunc(ih/2)*2"]
        if speed != 1.0:
            vf.insert(0, f"setpts=PTS/{speed:g}")

        def build(vcodec: list[str]) -> list[str]:
            a = args + ["-map", "0:V:0", "-map", "0:a:0?", "-vf", ",".join(vf)] + vcodec
            if info["a"]:
                a += af + ["-c:a", "aac", "-b:a", "192k"]
            if target in ("mp4", "mov"):
                a += ["-movflags", "+faststart"]
            return a + [str(dest)]

        encode_h264(runner, tools, build, 18, dur, "st_converting")
        return
    else:
        if not info["a"]:
            raise KutuError("err_no_audio_stream")
        same = {"m4a": "aac", "mp3": "mp3", "opus": "opus", "flac": "flac"}.get(target) == info["a"]
        if same and speed == 1.0 and not cut:
            # the audio is already in that format (e.g. the AAC inside an MP4 → M4A): copy it out,
            # instant and with zero quality loss instead of a re-encode
            args += ["-vn", "-map", "0:a:0", "-c:a", "copy"]
        else:
            args += ["-vn", "-map", "0:a:0"] + af + AUDIO_ENC[target]
    args.append(str(dest))
    run_ffmpeg(runner, tools, args, dur, "st_converting")


def _convert_image(runner: Runner, src: Path, dest: Path, target: str):
    from PIL import Image, ImageOps

    try:
        with Image.open(src) as im:
            frames = getattr(im, "n_frames", 1)
            runner.on_log(f"Source: {src}")
            runner.on_log(f"        {im.format} · {im.size[0]}×{im.size[1]} · mode {im.mode}"
                          + (f" · {frames} frames (first frame used)" if frames > 1 else "")
                          + f" · {fmt_size(src.stat().st_size)}")
            im.seek(0)  # first frame of animated webp/gif
            im = ImageOps.exif_transpose(im)
            if target == "jpg":
                if im.mode in ("RGBA", "LA", "P") or "transparency" in im.info:
                    im = im.convert("RGBA")
                    runner.on_log("JPG has no transparency: transparent areas become white.")
                    bg = Image.new("RGB", im.size, (255, 255, 255))  # transparent → white, not black
                    bg.paste(im, mask=im.getchannel("A"))
                    im = bg
                else:
                    im = im.convert("RGB")
                im.save(dest, "JPEG", quality=95, subsampling=0, optimize=True)
            elif target == "png":
                if im.mode not in ("RGB", "RGBA", "L", "LA", "P", "I;16"):
                    im = im.convert("RGBA")
                im.save(dest, "PNG", optimize=True)
            elif target == "webp":
                if im.mode not in ("RGB", "RGBA") or "transparency" in im.info:
                    im = im.convert("RGBA")
                lossless = src.suffix.lower() in (".png", ".bmp", ".tif", ".tiff", ".gif")
                im.save(dest, "WEBP", quality=92, lossless=lossless, method=6)
                runner.on_log("WEBP " + ("lossless" if lossless else "quality 92"))
            else:
                raise KutuError("err_unknown_type")
            runner.on_log(f"Converted to {target.upper()} with Pillow ({im.size[0]}×{im.size[1]}).")
    except KutuError:
        raise
    except Exception as e:
        raise KutuError("err_image", str(e))
