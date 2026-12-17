from __future__ import annotations

from collections import deque
import locale
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import urlparse

import shiboken6
from PySide6.QtCore import QEvent, QLocale, QPoint, QRect, QSettings, QSize, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QMessageBox as _QMB,
    QAbstractButton, QAbstractSpinBox, QApplication, QCheckBox, QComboBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit,
    QMenu, QScrollArea, QSystemTrayIcon, QToolButton,
    QMainWindow, QMessageBox, QProgressBar, QPushButton, QSizePolicy, QStackedWidget, QVBoxLayout,
    QWidget,
)

from . import engine
from .engine import KutuError, Runner
from .history import History
from .helper_rows import HelperRows
from .tools import ActivationDeferred, HELPERS
from . import ISSUES_URL, REPO_URL, SUPPORT_URL, __version__
from . import updater
from .i18n import META, STRINGS, Tr, languages
from .style import build_qss, dark_palette, load_fonts, use_clear_letters
from .tools import APPROX_MB, Tools, http_bytes, is_offline, short_version
from .widgets import (
    ActivityPill, Banner, Confetti, Responsive, ToastStack, Card, DropZone, ElidedLabel, FadeStack, FlowLayout, FileList, HelpDot, SizeLimit, HistoryList, HistoryRow, MAX_FILES, PlaylistPicker, PrimaryButton, Toggle, field, LogDialog, Segmented, StatusPanel, Tile, asset, jpeg_thumb, muted,
    animations_on, pixmap_from_bytes, repolish, speak,
)

PAGE_SETUP, PAGE_HOME, PAGE_DOWNLOAD, PAGE_CONVERT, PAGE_SETTINGS = range(5)
RECENT_MINUTES = 15  # the "Just now" list on the Download and Convert pages
FULL_UPDATE_EVERY = 20 * 3600


def default_outdir() -> str:
    return str(Path.home() / "Downloads" / "Kutu")


def default_lang() -> str:
    """Windows' display language if Kutu speaks it, else English."""
    from PySide6.QtCore import QLocale
    for name in QLocale.system().uiLanguages() + [QLocale.system().name()]:
        code = name.replace("_", "-").split("-")[0].lower()
        if code in STRINGS:
            return code
    try:  # older Pythons/Windows report names like 'Turkish_Türkiye'
        loc = ((locale.getlocale()[0] or "") + " " + (os.environ.get("LANG") or "")).lower()
    except Exception:
        loc = ""
    for code, meta in META.items():
        if (meta.get("english_name") or "").split(" ")[0].lower() in loc.split("_")[0] and code != "en":
            return code
    return "en"


def short_url(u: str, n: int = 48) -> str:
    p = urlparse(u)
    s = (p.netloc.removeprefix("www.") + p.path + ("?" + p.query if p.query else ""))
    return s if len(s) <= n else s[: n - 1] + "…"


# --------------------------------------------------------------------------- threads

def _redact_urls(line: str) -> str:
    """Keep the host for troubleshooting, discard paths, credentials, ports and queries."""
    def host(match):
        try:
            name = urlparse(match.group()).hostname or ""
            name = name.removeprefix("www.")
            if re.fullmatch(r"[a-z0-9.-]+", name):
                return name
        except ValueError:
            pass
        return "[URL]"
    return re.sub(r'(?i)https?://[^\s"<>]+', host, line)


def log_error(where: str = "", exc=None):
    """Unexpected errors go to %LOCALAPPDATA%\\Kutu\\logs\\errors.txt (pythonw has no console to show them)."""
    import traceback
    try:
        from .tools import data_dir
        p = data_dir() / "logs" / "errors.txt"
        p.parent.mkdir(parents=True, exist_ok=True)
        if p.exists() and p.stat().st_size > 500_000:
            p.unlink()
        with p.open("a", encoding="utf-8") as f:
            text = "".join(traceback.format_exception(*exc)) if exc else traceback.format_exc()
            f.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')} Kutu {__version__} {where}\n{text}\n")
    except Exception:
        pass


def safe(fn):
    """For refresh-style UI code: a bug in one of them is logged, never blocks a page from opening
    (that's how a single bad line once locked the Download page)."""
    import functools
    import inspect
    # Qt hands signal arguments (e.g. the new index) to whatever is connected; plain methods that don't
    # take them used to have them dropped by PySide. Keep doing that here, or the call fails.
    params = list(inspect.signature(fn).parameters.values())
    takes_any = any(p.kind == p.VAR_POSITIONAL for p in params)
    n = len([p for p in params if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)])

    @functools.wraps(fn)
    def wrapper(*a, **k):
        try:
            return fn(*(a if takes_any else a[:n]), **k)
        except Exception:
            log_error(fn.__name__)
    return wrapper


_KEY_PRESS = QEvent.Type.KeyPress
_WHEEL = QEvent.Type.Wheel
_MOUSE_PRESS = QEvent.Type.MouseButtonPress


class Task(QThread):
    """Runs any function off the UI thread."""
    ok = Signal(object)
    err = Signal(object)

    def __init__(self, fn: Callable):
        super().__init__()
        self.fn = fn

    def run(self):
        try:
            self.ok.emit(self.fn())
        except BaseException as e:  # noqa: BLE001
            self.err.emit(e)


class JobThread(QThread):
    progress = Signal(object, str)
    log = Signal(str)
    finished_ok = Signal(list)
    failed = Signal(str, str)
    cancelled = Signal()

    def __init__(self, fn: Callable[[Runner], list]):
        super().__init__()
        self.fn = fn
        self.runner = Runner(on_log=self.log.emit, on_progress=lambda p, s: self.progress.emit(p, s))

    def run(self):
        try:
            self.finished_ok.emit([str(p) for p in (self.fn(self.runner) or [])])
        except engine.Cancelled:
            self.cancelled.emit()
        except KutuError as e:
            self.failed.emit(e.key, e.detail)
        except OSError as e:  # Kutu's own file moves: full disk, a folder we can't write to
            full = e.errno == 28 or getattr(e, "winerror", None) in (39, 112)
            key = "err_disk" if full else "err_permission" if isinstance(e, PermissionError) else "err_generic"
            self.failed.emit(key, repr(e))
        except Exception as e:
            self.failed.emit("err_generic", repr(e))


# --------------------------------------------------------------------------- window

class KutuWindow(QMainWindow):
    upd_msg = Signal(str, str)
    upd_progress = Signal(float)
    setup_prog = Signal(str, object)

    def __init__(self, check_updates: bool = True):
        super().__init__()
        ini = os.environ.get("KUTU_SETTINGS_FILE")  # tests and dev runs keep their settings out of the real ones
        self.settings = QSettings(ini, QSettings.IniFormat) if ini else QSettings("Kutu", "Kutu")
        self.t = Tr(self.settings.value("lang", default_lang()))
        self.tools = Tools()
        self._app_checking = self._manual_check = self._cached_release = False
        self._checked_helpers = set()
        self._app_result = ""
        self.history = History()
        self.outdir = self.settings.value("outdir", default_outdir())
        self._tasks: set[QThread] = set()
        self.job: Optional[JobThread] = None
        self.job_ctx: dict = {}
        self._panel_files = {}
        self.starting = check_updates
        self.updating = False      # yt-dlp is being updated: downloads and previews wait
        self.bg_updating = False   # the rest (a new FFmpeg) is still downloading: nothing waits
        self.last_check = 0.0
        self.gpu_detecting = False
        self.upd_text = ("helpers_ok", "")
        # download-page state
        self.info: Optional[dict] = None
        self.info_url = ""
        self.summary: Optional[dict] = None
        self.thumb_bytes: Optional[bytes] = None
        self.info_req = 0
        self.info_proc: Optional[subprocess.Popen] = None
        self.clip_filled = ""
        self.clip_dismissed = ""
        QApplication.clipboard().dataChanged.connect(lambda: QTimer.singleShot(0, self._clipboard_changed))
        self.files: list[dict] = []   # convert page: up to MAX_FILES
        self.batches: dict[str, dict] = {}
        self.sessions: dict[int, dict] = {}
        self.queue: list[dict] = []
        self.unseen: dict[int, set] = {}  # results that finished while you were somewhere else
        self.done_sigs: dict = {}  # link + settings → history id of the finished download
        self.gpu_key: Optional[str] = None
        self.gpu_checked = False
        self._quitting = False
        self.tray: Optional[QSystemTrayIcon] = None

        self.setWindowTitle("Kutu")
        icon = engine.asset_dir() / "kutu.png"
        if icon.exists():
            self.setWindowIcon(QIcon(str(icon)))
        self.setAcceptDrops(True)
        self.resize(980, 760)
        self.fetch_timer = QTimer(self, singleShot=True, interval=600, timeout=self._fetch_info)
        self.recent_timer = QTimer(self, interval=60_000, timeout=self._refresh_history)
        self.recent_timer.start()
        self.upd_msg.connect(self._on_upd_msg)
        self.upd_progress.connect(self._on_upd_progress)
        self.setup_prog.connect(self._on_setup_prog)
        self._build()
        self.retranslate()
        self._refresh_history()
        self._setup_keyboard()
        self._apply_encoder()

        if check_updates:
            self.upd_text = ("upd_checking", "")
            self._render_upd()
            self.go(PAGE_HOME)
            self.set_update_btn.setEnabled(False)
            self._spawn(self.tools.startup, self._startup_done, self._startup_error)
        else:
            self._startup_done(None)
        QTimer.singleShot(1200, self._greet_after_update)
        if check_updates:
            self._restore_notice()
            QTimer.singleShot(0, self.check_app_update)
        if check_updates:  # Kutu can live in the tray for weeks; sites change faster than that
            self.upd_timer = QTimer(self)
            self.upd_timer.timeout.connect(self._periodic_update)
            self.upd_timer.start(30 * 60 * 1000)

    def _startup_error(self, error):
        log_error("helper checks", (type(error), error, error.__traceback__))
        # The checker failed. Keep prior results and don't send working installations to setup.
        self.upd_text = ("upd_failed", "")
        self._render_upd()
        self._startup_done(None)

    def _startup_done(self, checked):
        self.starting = False
        if self._quitting:
            return
        if self.files:
            self._probe_later(self.files)
        self._render_helpers()
        self._refresh_setup_rows()
        if self.tools.missing():
            broken = any(self._helper_state(k) == "broken" for k in HELPERS)
            self.upd_text = ("hs_broken" if broken else "helpers_missing", "")
            self._render_upd()
            if self.stack.currentIndex() != PAGE_CONVERT:
                self.go(PAGE_SETUP)
            if self.tools.ffmpeg:
                self._detect_gpu()
        else:
            if self.stack.currentIndex() == PAGE_SETUP:
                self.go(PAGE_HOME)
            self._detect_gpu()
            if checked:
                self.check_updates()
        self._kick_queue()

    # ================================================================== layout
    def _build(self):
        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        # one centred column: full-screen Kutu doesn't stretch buttons into runways
        rl = QHBoxLayout(root)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(0)
        col = QWidget()
        col.setMaximumWidth(1640)
        rl.addStretch(1)
        rl.addWidget(col, 1000)
        rl.addStretch(1)
        outer = QVBoxLayout(col)
        outer.setContentsMargins(28, 18, 28, 14)
        outer.setSpacing(16)

        top = QHBoxLayout()
        top.setSpacing(10)
        self.back_btn = QPushButton()
        self.back_btn.setObjectName("back")
        self.back_btn.setIcon(QIcon(asset("back.svg")))
        self.back_btn.setIconSize(QSize(18, 18))
        self.back_btn.setCursor(Qt.PointingHandCursor)
        self.back_btn.clicked.connect(lambda: self.go(PAGE_HOME))
        top.addWidget(self.back_btn)
        self.logo = QPushButton()
        self.logo.setObjectName("ghost")
        self.logo.setCursor(Qt.PointingHandCursor)
        self.logo.setFocusPolicy(Qt.NoFocus)  # keyboard has Esc and the back button for this
        self.logo.clicked.connect(lambda: self.go(PAGE_HOME) if self.stack.currentIndex() != PAGE_SETUP else None)
        lg = QHBoxLayout(self.logo)
        lg.setContentsMargins(2, 0, 6, 0)
        lg.setSpacing(9)
        mark = QLabel()
        mark.setFixedSize(30, 30)
        mark.setPixmap(QIcon(asset("logo.svg")).pixmap(30, 30))
        mark.setAttribute(Qt.WA_TransparentForMouseEvents)
        word = QLabel("kutu")
        word.setObjectName("wordmark")
        word.setAttribute(Qt.WA_TransparentForMouseEvents)
        lg.addWidget(mark)
        lg.addWidget(word)
        lg.addStretch(1)
        self.logo.setFixedSize(lg.sizeHint().width() + 4, 44)
        top.addWidget(self.logo)
        self.tagline = muted()
        top.addSpacing(6)
        top.addWidget(self.tagline)
        top.addStretch(1)
        self.activity = ActivityPill()
        self.activity.clicked.connect(lambda: self.go(self.job_ctx.get("page", PAGE_HOME)))
        top.addWidget(self.activity)
        top.addStretch(1)
        self.lang_btn = QPushButton()
        self.lang_btn.setObjectName("chip")
        self.lang_btn.setCursor(Qt.PointingHandCursor)
        self.lang_btn.clicked.connect(self.open_lang_menu)
        self.gear_btn = QPushButton()
        self.gear_btn.setObjectName("back")
        self.gear_btn.setIcon(QIcon(asset("gear.svg")))
        self.gear_btn.setIconSize(QSize(18, 18))
        self.gear_btn.setCursor(Qt.PointingHandCursor)
        self.gear_btn.clicked.connect(self.open_settings)
        top.addWidget(self.gear_btn)
        top.addSpacing(4)
        top.addWidget(self.lang_btn)
        outer.addLayout(top)
        outer.addWidget(self._build_update_bar())

        self.stack = FadeStack()
        self.stack.addWidget(self._build_setup())
        self.stack.addWidget(self._build_home())
        self.stack.addWidget(self._build_download())
        self.stack.addWidget(self._build_convert())
        self.stack.addWidget(self._build_settings())
        outer.addWidget(self.stack, 1)

        foot = QHBoxLayout()
        foot.setSpacing(6)
        self.save_label = muted()
        self.path_btn = QPushButton()
        self.path_btn.setObjectName("link")
        self.path_btn.setCursor(Qt.PointingHandCursor)
        self.path_btn.clicked.connect(self.pick_outdir)
        self.tools_label = muted()
        self.update_btn = QPushButton()
        self.update_btn.setObjectName("link")
        self.update_btn.setCursor(Qt.PointingHandCursor)
        self.update_btn.clicked.connect(self._check_all)
        # left | centre | right, with the centre in the true middle whatever the sides' widths
        left, right = QHBoxLayout(), QHBoxLayout()
        left.setSpacing(6)
        right.setSpacing(6)
        left.addWidget(self.save_label)
        left.addWidget(self.path_btn)
        left.addStretch(1)
        self.support_btn = QPushButton()  # quiet, never a popup
        self.support_btn.setObjectName("supportLink")
        self.support_btn.setCursor(Qt.PointingHandCursor)
        self.support_btn.setFocusPolicy(Qt.NoFocus)
        self.support_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(SUPPORT_URL)))
        right.addStretch(1)
        right.addWidget(self.tools_label)
        right.addWidget(self.update_btn)
        foot.addLayout(left, 1)
        foot.addWidget(self.support_btn)
        self.support_btn.setVisible(bool(SUPPORT_URL))
        foot.addLayout(right, 1)
        self.update_btn.hide()  # updates are automatic; the manual button lives in Settings
        outer.addLayout(foot)
        self.toasts = ToastStack(root)

    # ---------------------------------------------------------------- setup page
    def _build_setup(self) -> QWidget:
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 10, 0, 0)
        card = Card((26, 22, 26, 22), 12)
        self.setup_title = QLabel()
        self.setup_title.setObjectName("bigTitle")
        self.setup_text = muted()
        self.setup_text.setWordWrap(True)
        card.lay.addWidget(self.setup_title)
        card.lay.addWidget(self.setup_text)
        self.setup_rows = {}
        for key in ("yt-dlp", "ffmpeg", "deno"):
            row = QFrame()
            row.setObjectName("hrow")
            h = QHBoxLayout(row)
            h.setContentsMargins(12, 10, 12, 10)
            name = QLabel({"yt-dlp": "yt-dlp", "ffmpeg": "FFmpeg", "deno": "Deno"}[key])
            name.setObjectName("htitle")
            name.setMinimumWidth(80)
            desc = muted()
            state = QLabel()
            state.setObjectName("state")
            h.addWidget(name)
            h.addWidget(desc, 1)
            h.addWidget(state)
            card.lay.addWidget(row)
            self.setup_rows[key] = (desc, state)
        self.setup_btn = QPushButton()
        self.setup_btn.setObjectName("primary")
        self.setup_btn.setMinimumHeight(46)
        self.setup_btn.setCursor(Qt.PointingHandCursor)
        self.setup_btn.clicked.connect(self.run_setup)
        card.lay.addWidget(self.setup_btn)
        self.setup_bar = QProgressBar()
        self.setup_bar.setTextVisible(False)
        self.setup_bar.setFixedHeight(6)
        self.setup_bar.hide()
        card.lay.addWidget(self.setup_bar)
        self.setup_status = QLabel()
        self.setup_status.setObjectName("status")
        self.setup_status.setWordWrap(True)
        card.lay.addWidget(self.setup_status)
        v.addWidget(card)
        v.addStretch(1)
        return page

    # ---------------------------------------------------------------- home page
    def _build_home(self) -> QWidget:
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 4, 0, 0)
        v.setSpacing(14)

        self.banner = QFrame()
        self.banner.setObjectName("banner")
        b = QHBoxLayout(self.banner)
        b.setContentsMargins(14, 8, 8, 8)
        self.banner_label = QLabel()
        self.banner_url = QLabel()
        self.banner_url.setObjectName("bannerUrl")
        self.banner_go = QPushButton()
        self.banner_go.setObjectName("primarySmall")
        self.banner_go.setCursor(Qt.PointingHandCursor)
        self.banner_go.clicked.connect(self._banner_open)
        x = QPushButton("✕")
        x.setObjectName("ghost")
        x.setCursor(Qt.PointingHandCursor)
        x.clicked.connect(self._banner_dismiss)
        b.addWidget(self.banner_label)
        b.addWidget(self.banner_url, 1)
        b.addWidget(self.banner_go)
        b.addWidget(x)
        self.banner.hide()
        v.addWidget(self.banner)

        tiles = QHBoxLayout()
        tiles.setSpacing(12)
        self.tile_video = Tile("video.svg")
        self.tile_audio = Tile("audio.svg")
        self.tile_convert = Tile("convert.svg")
        self.tile_video.clicked.connect(lambda: self.open_download("video"))
        self.tile_audio.clicked.connect(lambda: self.open_download("audio"))
        self.tile_convert.clicked.connect(lambda: self.open_convert(pick=True))
        self.tiles = [self.tile_video, self.tile_audio, self.tile_convert]
        self.home_focus = self.tile_video
        for tl in self.tiles:
            tiles.addWidget(tl)
            tl.installEventFilter(self)
        v.addLayout(tiles)

        hh = QHBoxLayout()
        self.recent_label = QLabel()
        self.recent_label.setObjectName("sectionTitle")
        self.clear_btn = QPushButton()
        self.clear_btn.setObjectName("link")
        self.clear_btn.setCursor(Qt.PointingHandCursor)
        self.clear_btn.clicked.connect(self.clear_history)
        hh.addWidget(self.recent_label)
        hh.addStretch(1)
        hh.addWidget(self.clear_btn)
        v.addLayout(hh)
        self.hlist = HistoryList()
        self.hlist.show_clicked.connect(lambda e: self.show_file(e.get("files", [])))
        self.hlist.log_clicked.connect(self.show_log)
        self.hlist.remove_clicked.connect(self.unqueue)
        self.hlist.forget_clicked.connect(self.forget_entry)
        self.hlist.exit_up.connect(lambda: self.home_focus.setFocus(Qt.TabFocusReason))
        v.addWidget(self.hlist, 1)
        return page

    # ---------------------------------------------------------------- download page
    def _build_download(self) -> QWidget:
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 4, 0, 0)
        v.setSpacing(12)

        top = QHBoxLayout()
        self.dl_title = QLabel()
        self.dl_title.setObjectName("pageTitle")
        self.seg = Segmented(["video", "audio"])
        self.seg.changed.connect(lambda _m: self._apply_mode())
        top.addWidget(self.dl_title)
        top.addStretch(1)
        top.addWidget(self.seg)
        v.addLayout(top)
        card = Card()
        row = QHBoxLayout()
        row.setSpacing(10)
        self.url = QLineEdit()
        self.url.setObjectName("urlField")
        self.url.addAction(QIcon(asset("link.svg")), QLineEdit.LeadingPosition)
        self.url.setClearButtonEnabled(True)
        self.url.textChanged.connect(self._on_url_changed)
        self.url.returnPressed.connect(self.start_download)
        self.paste_btn = QPushButton()
        self.paste_btn.setObjectName("secondary")
        self.paste_btn.setIcon(QIcon(asset("paste.svg")))
        self.paste_btn.setMinimumHeight(50)
        self.paste_btn.setCursor(Qt.PointingHandCursor)
        self.paste_btn.clicked.connect(self.paste_url)
        row.addWidget(self.url, 1)
        row.addWidget(self.paste_btn)
        card.lay.addLayout(row)
        self.clip_note = muted()
        self.clip_note.hide()
        card.lay.addWidget(self.clip_note)
        # while the field is empty: channel links work here too (easy to miss otherwise)
        self.url_tip = muted()
        self.url_tip.setObjectName("tiny")
        self.url_tip.setWordWrap(True)
        card.lay.addWidget(self.url_tip)

        # a channel's banner, above its preview
        self.ch_banner = Banner()
        self.ch_banner.hide()
        card.lay.addWidget(self.ch_banner)

        # preview
        self.preview = QFrame()
        self.preview.setObjectName("preview")
        ph = QHBoxLayout(self.preview)
        ph.setContentsMargins(12, 12, 16, 12)
        ph.setSpacing(16)
        self.pv_thumb = QLabel()
        self.pv_thumb.setObjectName("hthumb")
        self.pv_thumb.setFixedSize(176, 99)
        self.pv_thumb.setAlignment(Qt.AlignCenter)
        ph.addWidget(self.pv_thumb)
        pt = QVBoxLayout()
        pt.setSpacing(4)
        self.pv_title = ElidedLabel()
        self.pv_title.setObjectName("pvTitle")
        self.pv_sub = ElidedLabel()
        self.pv_sub.setObjectName("muted")
        self.pv_state = ElidedLabel()
        self.pv_state.setObjectName("hstatus")
        pt.addStretch(1)
        pt.addWidget(self.pv_title)
        pt.addWidget(self.pv_sub)
        pt.addWidget(self.pv_state)
        # the link didn't work (no VPN yet, a hiccup): try it again without pasting it again
        self.pv_retry = QPushButton()
        self.pv_retry.setObjectName("link")
        self.pv_retry.setCursor(Qt.PointingHandCursor)
        self.pv_retry.setIcon(QIcon(asset("retry.svg")))
        self.pv_retry.clicked.connect(self.retry_info)
        self.pv_retry.hide()
        pt.addWidget(self.pv_retry, 0, Qt.AlignLeft)
        # the video's thumbnail as a JPG, at the biggest size the site has
        self.pv_save_thumb = QPushButton()
        self.pv_save_thumb.setObjectName("link")
        self.pv_save_thumb.setCursor(Qt.PointingHandCursor)
        self.pv_save_thumb.setIcon(QIcon(asset("image.svg")))
        self.pv_save_thumb.clicked.connect(self.save_thumb)
        self.pv_save_thumb.hide()
        pt.addWidget(self.pv_save_thumb, 0, Qt.AlignLeft)
        # a channel: its avatar and banner, full size
        self.ch_links = QWidget()
        chl = QHBoxLayout(self.ch_links)
        chl.setContentsMargins(0, 0, 0, 0)
        chl.setSpacing(14)
        self.pv_save_avatar, self.pv_save_banner = QPushButton(), QPushButton()
        for b, what in ((self.pv_save_avatar, "avatar"), (self.pv_save_banner, "banner")):
            b.setObjectName("link")
            b.setCursor(Qt.PointingHandCursor)
            b.setIcon(QIcon(asset("image.svg")))
            b.clicked.connect(lambda _=False, what=what: self._save_channel_pic(what))
            chl.addWidget(b)
        chl.addStretch(1)
        self.ch_links.hide()
        pt.addWidget(self.ch_links)
        pt.addStretch(1)
        ph.addLayout(pt, 1)
        self.pv_clear = QPushButton("✕")
        self.pv_clear.setObjectName("clearX")
        self.pv_clear.setFixedSize(30, 30)
        self.pv_clear.setCursor(Qt.PointingHandCursor)
        self.pv_clear.clicked.connect(self.clear_url)
        ph.addWidget(self.pv_clear, 0, Qt.AlignTop)
        self.preview.setMinimumHeight(123)
        self.preview.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.preview.hide()
        card.lay.addWidget(self.preview)
        self.picker = PlaylistPicker()
        self.picker.changed.connect(self._update_dl_button)
        self.picker.thumb_clicked.connect(self._save_row_thumb)
        self.picker.open_clicked.connect(lambda e: self.url.setText(e["url"]))  # as if you'd pasted it
        self.picker.more_clicked.connect(self._load_more)
        self.picker.load_thumb = lambda url, done: self._spawn(
            lambda: jpeg_thumb(http_bytes(url) or b"", 128, 72), done, lambda e: done(None))
        self.picker.hide()
        card.lay.addWidget(self.picker)

        # Custom file name, for single videos: empty means the original title (shown greyed out inside).
        # Under it, the exact name the file will get, so nothing about it is a surprise.
        self.name_label = muted()
        self.dl_name = QLineEdit()
        self.dl_name.setObjectName("nameField")
        self.dl_name.setClearButtonEnabled(True)
        self.dl_name.textChanged.connect(lambda _t: self._update_dl_button())
        self.dl_name.returnPressed.connect(self.start_download)
        self.dl_name_hint = muted()
        self.dl_name_hint.setObjectName("tiny")
        self.dl_name_hint.setWordWrap(True)
        self.dl_name_hint.hide()
        self.name_box = QWidget()
        nl = field(self.name_label, self.dl_name)
        nl.setContentsMargins(0, 0, 0, 0)
        nl.addWidget(self.dl_name_hint)
        self.name_box.setLayout(nl)
        self.name_box.hide()
        card.lay.addWidget(self.name_box)

        opts = QHBoxLayout()
        opts.setSpacing(8)
        self.q_label = muted()
        self.quality = QComboBox()
        self.quality.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.quality.activated.connect(self._on_quality_picked)
        self.f_label = muted()
        self.format = QComboBox()
        self.format.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.format.currentIndexChanged.connect(self._on_format)
        self.s_label = muted()
        self.speed = QComboBox()
        for s in engine.SPEEDS:
            self.speed.addItem(f"{s:g}×", s)
        self.speed.setCurrentIndex(engine.SPEEDS.index(1.0))
        self.speed.currentIndexChanged.connect(self._update_dl_button)
        self.edit_friendly = Toggle()
        self.edit_friendly.setChecked(self.settings.value("edit_friendly", True, type=bool))
        self.edit_friendly.toggled.connect(self._on_edit_friendly)
        opts.setSpacing(12)
        self.q_field = QWidget()
        self.q_field.setLayout(field(self.q_label, self.quality))
        self.q_field.layout().setContentsMargins(0, 0, 0, 0)
        opts.addWidget(self.q_field)
        opts.addLayout(field(self.f_label, self.format))
        opts.addLayout(field(self.s_label, self.speed))
        self.fit_label = muted()
        self.dl_fit = SizeLimit()
        self.dl_fit.changed.connect(self._update_dl_button)
        opts.addLayout(field(self.fit_label, self.dl_fit))
        opts.addStretch(1)
        card.lay.addLayout(opts)
        # second line: ✂ on the left, Edit-friendly on the right (the options row stays roomy)
        line2 = QHBoxLayout()
        line2.setSpacing(8)
        self._line2 = line2
        ef = QHBoxLayout()
        ef.setSpacing(8)
        ef.addWidget(self.edit_friendly)
        self.ef_help = HelpDot()
        ef.addWidget(self.ef_help)

        # ✂ download only part of it: hidden behind a link until you ask for it
        self.cut_link = QPushButton()
        self.cut_link.setObjectName("link")
        self.cut_link.setCursor(Qt.PointingHandCursor)
        self.cut_link.setIcon(QIcon(asset("cut.svg")))
        self.cut_link.setCheckable(True)  # stays where it is: orange while open, click again to close
        self.cut_link.clicked.connect(lambda on: self._set_dl_cut(on))
        line2.addWidget(self.cut_link)
        # audio and subtitles: behind a link too, and only offered when the video has a choice
        self._av_open = False
        self.av_link = QPushButton()
        self.av_link.setObjectName("link")
        self.av_link.setCursor(Qt.PointingHandCursor)
        self.av_link.setIcon(QIcon(asset("subtitles.svg")))
        self.av_link.setCheckable(True)
        self.av_link.clicked.connect(lambda on: self._set_av(on))
        self.av_link.hide()
        line2.addWidget(self.av_link)
        line2.addStretch(1)
        line2.addLayout(ef)
        card.lay.addLayout(line2)
        # only shows up when the size limit is too tight to look decent: "do it anyway"
        self.dl_force = Toggle()
        self.dl_force.setObjectName("forceToggle")
        self.dl_force.hide()
        self.dl_force.toggled.connect(lambda _on: self._update_dl_button())
        card.lay.addWidget(self.dl_force)
        self.cut_row = QFrame()
        self.cut_row.setObjectName("plist")
        cv = QVBoxLayout(self.cut_row)
        cv.setContentsMargins(12, 10, 12, 10)
        cv.setSpacing(6)
        cr = QHBoxLayout()
        cr.setSpacing(8)
        self.dl_cut_from_label, self.dl_cut_to_label = muted(), muted()
        self.dl_cut_from, self.dl_cut_to = QLineEdit(), QLineEdit()
        for e in (self.dl_cut_from, self.dl_cut_to):
            e.setFixedWidth(96)
            e.returnPressed.connect(self.start_download)
            e.textChanged.connect(lambda _t: self._update_dl_button())
        self.dl_cut_state = muted()  # says what will happen; the link above opens and closes the section
        for w in (self.dl_cut_from_label, self.dl_cut_from, self.dl_cut_to_label, self.dl_cut_to):
            cr.addWidget(w)
        cr.addStretch(1)
        cr.addWidget(self.dl_cut_state)
        cv.addLayout(cr)
        self.dl_cut_tip = muted()
        self.dl_cut_tip.setObjectName("tiny")
        self.dl_cut_tip.setWordWrap(True)
        cv.addWidget(self.dl_cut_tip)
        self.cut_row.hide()
        card.lay.addWidget(self.cut_row)
        self.av_box = QFrame()
        self.av_box.setObjectName("plist")
        av = QVBoxLayout(self.av_box)
        av.setContentsMargins(12, 10, 12, 10)
        av.setSpacing(8)
        ar = QHBoxLayout()
        ar.setSpacing(12)
        self.av_audio_label, self.av_subs_label = muted(), muted()
        self.dl_audio, self.dl_subs = QComboBox(), QComboBox()
        for c in (self.dl_audio, self.dl_subs):
            c.setSizeAdjustPolicy(QComboBox.AdjustToContents)
            c.setMaxVisibleItems(15)  # ~150 translated languages scroll instead of covering the window
            c.setObjectName("avCombo")  # style.py: a scrolling list (the limit above needs it), same rows as the rest
            c.currentIndexChanged.connect(lambda _i: self._update_av())
        self.av_audio_field, self.av_subs_field = QWidget(), QWidget()
        for w, lab, c in ((self.av_audio_field, self.av_audio_label, self.dl_audio),
                          (self.av_subs_field, self.av_subs_label, self.dl_subs)):
            w.setLayout(field(lab, c))
            w.layout().setContentsMargins(0, 0, 0, 0)
            ar.addWidget(w)
        ar.addStretch(1)
        self.av_state = muted()
        self.av_state.setWordWrap(True)
        self.av_state.setAlignment(Qt.AlignRight | Qt.AlignTop)
        ar.addWidget(self.av_state, 1, Qt.AlignTop)
        av.addLayout(ar)
        self.dl_burn = Toggle()
        self.dl_burn.toggled.connect(lambda _on: self._update_av())
        av.addWidget(self.dl_burn)
        self.av_hint = muted()  # what will happen, in words: an SRT next to the video, or burned in
        self.av_hint.setObjectName("tiny")
        self.av_hint.setWordWrap(True)
        av.addWidget(self.av_hint)
        self.av_box.hide()
        card.lay.addWidget(self.av_box)

        self.dl_btn = PrimaryButton()
        self.dl_btn.clicked.connect(self.start_download)
        card.lay.addWidget(self.dl_btn)
        self.size_note = muted()
        self.size_note.setObjectName("tiny")
        self.size_note.hide()
        card.lay.addWidget(self.size_note)
        self.reencode_note = QLabel()
        self.reencode_note.setObjectName("note")
        self.reencode_note.setWordWrap(True)
        self.reencode_note.hide()
        card.lay.addWidget(self.reencode_note)
        self.dl_status = StatusPanel(lambda: self.t)
        self.dl_status.cancel_clicked.connect(self.cancel_job)
        self.dl_status.show_clicked.connect(lambda: self.show_file(self._panel_files.get(self.dl_status, [])))
        v.addWidget(Responsive(card, self._side(self.dl_status, PAGE_DOWNLOAD)))
        v.addStretch(1)
        return self._scrollable(page)

    def _side(self, status: QWidget, page_id: int) -> QWidget:
        side = QWidget()
        sv = QVBoxLayout(side)
        sv.setContentsMargins(0, 0, 0, 0)
        sv.setSpacing(12)
        sv.addWidget(status)
        sv.addWidget(self._session_box(page_id))
        return side

    # ---------------------------------------------------------------- convert page
    def _build_convert(self) -> QWidget:
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 4, 0, 0)
        v.setSpacing(12)
        self.cv_title = QLabel()
        self.cv_title.setObjectName("pageTitle")
        v.addWidget(self.cv_title)
        card = Card()
        self.drop = DropZone()
        self.drop.clicked.connect(self.pick_file)
        self.drop.cleared.connect(self.clear_file)
        card.lay.addWidget(self.drop)
        # while nothing is added: a frame of a video can be saved as a picture (easy to miss otherwise)
        self.cv_tip = muted()
        self.cv_tip.setObjectName("tiny")
        self.cv_tip.setWordWrap(True)
        card.lay.addWidget(self.cv_tip)
        self.file_list = FileList()
        self.file_list.hide()
        self.file_list.format_picked.connect(self._on_row_format)
        self.file_list.remove_clicked.connect(self.remove_file)
        self.file_list.cut_changed.connect(lambda _f: self._update_cv_button())
        self.file_list.frame_changed.connect(self._frame_edited)
        self._frame_timer = QTimer(self)
        self._frame_timer.setSingleShot(True)
        self._frame_timer.setInterval(350)  # while typing a time, only the last one gets fetched
        self._frame_timer.timeout.connect(self._want_frames)
        self.file_list.exit_up.connect(lambda: self.drop.setFocus(Qt.TabFocusReason))
        self.file_list.exit_down.connect(lambda: self.cv_btn.setFocus(Qt.TabFocusReason) if self.cv_btn.isEnabled()
                                         else self._focus_first_format())
        card.lay.addWidget(self.file_list)
        # every format, grouped; rows collapse to the ones that fit the chosen file
        self.fmt_row = QWidget()
        fr = QHBoxLayout(self.fmt_row)
        fr.setContentsMargins(0, 0, 0, 0)
        fr.setSpacing(16)
        groups = QVBoxLayout()
        groups.setSpacing(8)
        self.convert_label = QLabel()
        self.convert_label.setObjectName("fieldLabel")
        groups.addWidget(self.convert_label)
        self.fmt_btns: dict[str, QPushButton] = {}
        self.fmt_groups: dict[str, tuple[QWidget, QLabel]] = {}
        for group, fmts in engine.FORMAT_GROUPS:
            row = QWidget()
            rh = QHBoxLayout(row)
            rh.setContentsMargins(0, 0, 0, 0)
            rh.setSpacing(8)
            lab = muted()
            lab.setFixedWidth(58)
            rh.addWidget(lab)
            for fmt in fmts:
                b = QPushButton(fmt.upper())
                b.setObjectName("format")
                b.setCheckable(True)
                b.setCursor(Qt.PointingHandCursor)
                b.clicked.connect(lambda _=False, f=fmt: self.select_format(f))
                rh.addWidget(b)
                self.fmt_btns[fmt] = b
            rh.addStretch(1)
            groups.addWidget(row)
            self.fmt_groups[group] = (row, lab)
        fr.addLayout(groups, 1)
        self.fs_label = QLabel()
        self.file_speed = QComboBox()
        for s in engine.SPEEDS:
            self.file_speed.addItem(f"{s:g}×", s)
        self.file_speed.setCurrentIndex(engine.SPEEDS.index(1.0))
        self.file_speed.currentIndexChanged.connect(lambda _i: self._update_cv_button())
        self.fs_field = QWidget()
        side = QVBoxLayout(self.fs_field)
        side.setContentsMargins(0, 0, 0, 0)
        side.setSpacing(14)
        side.addLayout(field(self.fs_label, self.file_speed))
        self.cv_fit_label = QLabel()
        self.cv_fit = SizeLimit()
        self.cv_fit.changed.connect(self._update_cv_button)
        side.addLayout(field(self.cv_fit_label, self.cv_fit))
        fr.addWidget(self.fs_field, 0, Qt.AlignTop)
        card.lay.addWidget(self.fmt_row)

        self.gif_row = QFrame()
        self.gif_row.setObjectName("plist")
        gv = QVBoxLayout(self.gif_row)
        gv.setContentsMargins(12, 10, 12, 10)
        gv.setSpacing(6)
        gr = QHBoxLayout()
        gr.setSpacing(8)
        self.gif_w_label, self.gif_fps_label = muted(), muted()
        self.gif_width = QComboBox()
        self.gif_fps = QComboBox()
        for f in engine.GIF_FPS:
            self.gif_fps.addItem(f"{f} fps", f)
        self.gif_fps.setCurrentIndex(engine.GIF_FPS.index(15))
        self.gif_width.currentIndexChanged.connect(lambda _i: self._update_cv_button())
        self.gif_fps.currentIndexChanged.connect(lambda _i: self._update_cv_button())
        for w in (self.gif_w_label, self.gif_width, self.gif_fps_label, self.gif_fps):
            gr.addWidget(w)
        gr.addStretch(1)
        gv.addLayout(gr)
        self.gif_tip = muted()
        self.gif_tip.setObjectName("tiny")
        gv.addWidget(self.gif_tip)
        self.gif_row.hide()
        card.lay.addWidget(self.gif_row)
        self.cv_force = Toggle()
        self.cv_force.setObjectName("forceToggle")
        self.cv_force.hide()
        self.cv_force.toggled.connect(lambda _on: self._update_cv_button())
        card.lay.addWidget(self.cv_force)
        self.cv_btn = PrimaryButton()
        self.cv_btn.clicked.connect(self.start_selected)
        card.lay.addWidget(self.cv_btn)
        self.file_speed.currentIndexChanged.connect(lambda _i: self._update_cv_button())
        self.cv_status = StatusPanel(lambda: self.t)
        self.cv_status.cancel_clicked.connect(self.cancel_job)
        self.cv_status.show_clicked.connect(lambda: self.show_file(self._panel_files.get(self.cv_status, [])))
        v.addWidget(Responsive(card, self._side(self.cv_status, PAGE_CONVERT)))
        v.addStretch(1)
        return self._scrollable(page)

    def _scrollable(self, page: QWidget) -> QWidget:
        """Pages scroll instead of forcing the window taller (or squeezing their contents)."""
        page.setObjectName("pageInner")
        sa = QScrollArea()
        sa.setObjectName("page")
        sa.setWidgetResizable(True)
        sa.setFrameShape(QFrame.NoFrame)
        sa.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        sa.setWidget(page)
        return sa

    def _session_box(self, page_id: int) -> QWidget:
        box = QWidget()
        bv = QVBoxLayout(box)
        bv.setContentsMargins(0, 6, 0, 0)
        bv.setSpacing(6)
        label = QLabel()
        label.setObjectName("sectionTitle")
        lst = HistoryList()
        lst.show_clicked.connect(lambda e: self.show_file(e.get("files", [])))
        lst.log_clicked.connect(self.show_log)
        lst.remove_clicked.connect(self.unqueue)
        lst.forget_clicked.connect(self.forget_entry)
        lst.exit_up.connect(lambda: self._list_exit_up(page_id))
        bv.addWidget(label)
        bv.addWidget(lst)
        box.hide()
        self.sessions[page_id] = {"box": box, "label": label, "list": lst}
        return box

    # ---------------------------------------------------------------- settings page
    def _build_settings(self) -> QWidget:
        page = QWidget()
        center = QHBoxLayout(page)  # one centered column, like the rest of the app on a wide window
        center.setContentsMargins(0, 0, 0, 0)
        column = QWidget()
        column.setMaximumWidth(1000)
        center.addStretch(1)
        center.addWidget(column, 100)
        center.addStretch(1)
        v = QVBoxLayout(column)
        v.setContentsMargins(0, 4, 0, 0)
        v.setSpacing(12)
        self.set_title = QLabel()
        self.set_title.setObjectName("pageTitle")
        v.addWidget(self.set_title)
        card = Card()

        def section():
            box = QFrame()
            box.setObjectName("settingRow")
            lay = QVBoxLayout(box)
            lay.setContentsMargins(16, 14, 16, 14)
            lay.setSpacing(8)
            head = QLabel()
            head.setObjectName("fieldLabel")
            lay.addWidget(head)
            card.lay.addWidget(box)
            return lay, head

        lay, self.set_save_head = section()
        row = QHBoxLayout()
        self.set_path = ElidedLabel(mode=Qt.ElideMiddle)  # a deep folder can't push the page wider than the window
        self.set_path.setObjectName("htitle")
        self.set_change = QPushButton()
        self.set_change.setObjectName("secondary")
        self.set_change.setCursor(Qt.PointingHandCursor)
        self.set_change.clicked.connect(self.pick_outdir)
        row.addWidget(self.set_path, 1)
        row.addWidget(self.set_change)
        lay.addLayout(row)
        self.set_save_note = muted()
        self.set_save_note.setWordWrap(True)
        lay.addWidget(self.set_save_note)

        lay, self.set_gpu_head = section()
        self.gpu_toggle = Toggle()
        self.gpu_toggle.setChecked(self.settings.value("use_gpu", True, type=bool))
        self.gpu_toggle.toggled.connect(self._on_gpu_toggle)
        lay.addWidget(self.gpu_toggle)
        self.gpu_detail = muted()
        self.gpu_detail.setWordWrap(True)
        self.gpu_note = QLabel()
        self.gpu_note.setObjectName("tiny")
        self.gpu_note.setWordWrap(True)
        lay.addWidget(self.gpu_detail)
        lay.addWidget(self.gpu_note)

        lay, self.set_window_head = section()
        self.tray_toggle = Toggle()
        self.tray_toggle.setChecked(self.settings.value("tray", True, type=bool))
        self.tray_toggle.toggled.connect(lambda v: self.settings.setValue("tray", v))
        lay.addWidget(self.tray_toggle)
        self.tray_note = muted()
        self.tray_note.setWordWrap(True)
        lay.addWidget(self.tray_note)

        lay, self.set_helpers_head = section()
        row = QHBoxLayout()
        lay.removeWidget(self.set_helpers_head)
        row.addWidget(self.set_helpers_head, 1)
        self.set_update_btn = QPushButton()
        self.set_update_btn.setObjectName("secondary")
        self.set_update_btn.setCursor(Qt.PointingHandCursor)
        self.set_update_btn.clicked.connect(self._check_all)
        row.addWidget(self.set_update_btn)
        lay.addLayout(row)
        self.helper_rows = HelperRows(self._helper_action)
        lay.addWidget(self.helper_rows)
        self.app_result = muted()
        self.app_result.setWordWrap(True)
        lay.addWidget(self.app_result)

        lay, self.set_about_head = section()
        self.about_line = QLabel()
        self.about_line.setObjectName("htitle")
        self.about_line.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.about_line)
        row = FlowLayout(spacing=8)  # longer languages put the last button on a second line
        self.about_btns = []
        for key, fn in (("about_github", lambda: QDesktopServices.openUrl(QUrl(REPO_URL))),
                        ("about_report", self.report_problem),
                        ("about_logs", self.open_logs_folder),
                        ("support", lambda: QDesktopServices.openUrl(QUrl(SUPPORT_URL)))):
            if key == "support" and not SUPPORT_URL:
                continue
            b = QPushButton()
            b.setObjectName("secondary")
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(fn)
            b.setProperty("tkey", key)
            row.addWidget(b)
            self.about_btns.append(b)
        lay.addLayout(row)
        self.report_hint = muted()
        self.report_hint.setWordWrap(True)
        lay.addWidget(self.report_hint)
        self.about_responsible = muted()
        self.about_responsible.setWordWrap(True)
        lay.addWidget(self.about_responsible)
        self.about_credits = QLabel()
        self.about_credits.setObjectName("tiny")
        self.about_credits.setWordWrap(True)
        self.about_licenses = QPushButton()
        self.about_licenses.setObjectName("link")
        self.about_licenses.setCursor(Qt.PointingHandCursor)
        self.about_licenses.clicked.connect(self.open_licenses)
        credits = QHBoxLayout()
        credits.setSpacing(8)
        credits.addWidget(self.about_credits, 1)
        credits.addWidget(self.about_licenses, 0, Qt.AlignTop)
        lay.addLayout(credits)
        v.addWidget(card)
        v.addStretch(1)
        return self._scrollable(page)

    def report_problem(self):
        """GitHub's issue form, with what a bug report always needs already filled in."""
        import platform
        from urllib.parse import urlencode
        en = Tr("en")
        details = []
        for key, name in HELPERS.items():
            helper = self.tools.helpers[key]
            state = self._helper_state(key)
            label = en("setup_missing" if state == "missing" else "hs_" + state)
            version = short_version(helper.version) or "?"
            details.append(f"{name} {version} · {label}")
            if key == "ffmpeg":
                if helper.missing_member:
                    details.append(f"Missing: {helper.missing_member}")
                elif self.tools.ffprobe and helper.version:
                    details.append(f"FFprobe {version}")
                else:
                    details.append("FFprobe unverified")
        gpu = engine.gpu_vendor(self.gpu_key) if self.gpu_key else ("CPU" if self.gpu_checked else "?")
        if self.gpu_key:
            gpu += f" ({self.gpu_key})"
        enabled = self.settings.value("use_gpu", True, type=bool)
        diagnostics = "\n".join(details)
        body = (f"**What happened?**\n\n\n**What did you expect?**\n\n\n"
                f"**The link or file type (if it's about one):**\n\n\n"
                f"---\nKutu {__version__} · {platform.system()} {platform.release()} ({platform.version()}) "
                f"· {platform.machine()} · {self.t.lang}\n\n```text\n{diagnostics}\n"
                f"Encoder: {gpu} · GPU setting: {'on' if enabled else 'off'}\n```\n"
                "Find errors.txt in Settings → About → Logs folder. "
                "Review any logs for private information before attaching them.")
        QDesktopServices.openUrl(QUrl(ISSUES_URL + "?" + urlencode({"body": body})))

    def open_licenses(self):
        """The notices shipped next to Kutu.exe; from source, the summary on GitHub."""
        from .tools import app_dir
        local = app_dir() / "THIRD-PARTY-NOTICES.txt"
        url = QUrl.fromLocalFile(str(local)) if local.is_file() else QUrl(REPO_URL + "/blob/main/THIRD-PARTY-NOTICES.md")
        QDesktopServices.openUrl(url)

    def open_logs_folder(self):
        from .tools import data_dir
        p = data_dir() / "logs"
        p.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(p)))

    def _retranslate_settings(self):
        t = self.t
        self.set_title.setText(t("page_settings"))
        self.set_save_head.setText(t("set_save"))
        self.set_path.setText(self.outdir)
        self.set_change.setText(t("set_change"))
        self.set_save_note.setText(t("set_save_note"))
        self.set_gpu_head.setText(t("set_gpu_title"))
        self.gpu_toggle.setText(t("set_gpu"))
        self.gpu_toggle.updateGeometry()
        self.gpu_note.setText(t("set_gpu_note"))
        if not self.gpu_checked:
            self.gpu_detail.setText(t("set_gpu_checking"))
        elif self.gpu_key:
            self.gpu_detail.setText(t("set_gpu_found", v=engine.gpu_vendor(self.gpu_key)))
        else:
            self.gpu_detail.setText(t("set_gpu_none"))
        no_gpu = self.gpu_checked and not self.gpu_key
        self.gpu_toggle.setEnabled(not no_gpu)
        self.gpu_toggle.blockSignals(True)  # show "off" when there's nothing to use, without forgetting the choice
        self.gpu_toggle.setChecked(False if no_gpu else self.settings.value("use_gpu", True, type=bool))
        self.gpu_toggle.blockSignals(False)
        self.gpu_toggle.snap()
        self.set_window_head.setText(t("set_window_title"))
        self.tray_toggle.setText(t("set_tray"))
        self.tray_toggle.updateGeometry()
        self.tray_note.setText(t("set_tray_note"))
        self.set_helpers_head.setText(t("set_helpers_title"))
        self.set_update_btn.setText(t("check_updates"))
        self.report_hint.setText(t("hs_report"))
        self._render_helpers()
        self.set_about_head.setText(t("about_title"))
        self.about_line.setText(t("about_line", v=__version__))
        for b in self.about_btns:
            b.setText(("♥  " if b.property("tkey") == "support" else "") + t(b.property("tkey")))
        self.about_responsible.setText(t("about_responsible"))
        self.about_credits.setText(t("about_credits"))
        self.about_licenses.setText(t("about_licenses"))

    def _detect_gpu(self):
        if not self.tools.ffmpeg or self.gpu_detecting:
            return
        self.gpu_detecting = True
        self._spawn(lambda: engine.detect_gpu_encoder(self.tools), self._on_gpu_detected,
                    lambda e: self._on_gpu_detected(None))

    def _on_gpu_detected(self, key):
        self.gpu_key, self.gpu_checked, self.gpu_detecting = key, True, False
        self._apply_encoder()
        self._retranslate_settings()
        self._kick_queue()  # anything queued meanwhile can use the GPU from its first frame

    def _on_gpu_toggle(self, on: bool):
        self.settings.setValue("use_gpu", on)
        self._apply_encoder()

    def _apply_encoder(self):
        use = self.settings.value("use_gpu", True, type=bool)
        engine.set_video_encoder(self.gpu_key if (use and self.gpu_key) else None)

    def _helper_state(self, key):
        if self.starting:
            return "checking"
        state = self.tools.helpers[key].status(self.tools.health(key))
        if key == "ffmpeg" and self.tools.deferred and not self.tools.helpers[key].activity:
            return "deferred"
        return state

    def _maintenance_busy(self):
        return (self.starting or self.bg_updating or not self.setup_bar.isHidden()
                or self.upd_state in ("installing", "downloading", "waiting")
                or bool(self.job or self.queue))

    def _render_helpers(self):
        enabled = not self._maintenance_busy()
        for key, row in self.helper_rows.rows.items():
            row.display(self.t, key, self.tools.helpers[key], self._helper_state(key),
                        enabled, Tools.can_install())
        self.helper_rows.align()
        self.set_update_btn.setEnabled(enabled and not self._app_checking)
        self.setup_btn.setEnabled(enabled)
        self.gear_btn.setEnabled(self.setup_bar.isHidden())
        self.app_result.setText(self.t(self._app_result) if self._app_result else "")
        self.app_result.setVisible(bool(self._app_result))
        self._render_update_bar()

    def _helper_action(self, key):
        if self._maintenance_busy():
            return
        state = self._helper_state(key)
        if state == "failed":
            self.check_updates(force_full=True, only=key)
            return
        if state not in ("broken", "missing", "unknown"):
            return
        if state != "unknown" and not Tools.can_install():
            return
        helper = self.tools.helpers[key]
        helper.activity = "checking" if state == "unknown" else "updating"
        self.updating = self.bg_updating = True
        self.upd_text = ("upd_checking", "")
        self._set_busy(False)
        self._render_upd()

        def work():
            if state == "unknown":
                self.tools.recheck(key)
            else:
                self.tools.install([key], lambda name, pct: None)

        def finish(error=None):
            helper.activity = ""
            if isinstance(error, ActivationDeferred):
                error = None
            helper.failed = error is not None
            if key == "ffmpeg" and not error:
                self.gpu_checked = False
            self._after_update()
            self.upd_text = ("upd_failed", HELPERS[key]) if error else ("helpers_ok", "")
            self._render_upd()

        self._spawn(work, lambda _: finish(), finish)

    def _check_all(self):
        if self._maintenance_busy():
            return
        self._manual_check = True
        self._app_result = ""
        if not self._app_checking:
            self.check_app_update()
        self.check_updates(force_full=True)

    # ================================================================== text
    def retranslate(self):
        t = self.t
        self.lang_btn.setText(self.t.lang.upper())  # shows the language you're looking at
        self.lang_btn.setToolTip(t("lang_switch"))
        self.tagline.setText(t("tagline"))
        if hasattr(self, "upd_wrap"):
            self._render_update_bar()
        self.back_btn.setToolTip(t("home"))
        # setup
        self.setup_title.setText(t("setup_title"))
        self.setup_text.setText(t("setup_text"))
        self._refresh_setup_rows()
        # home
        self.banner_label.setText(t("clip_banner"))
        self.banner_go.setText(t("clip_open"))
        self.tile_video.set_texts(t("tile_video"), t("tile_video_desc"))
        self.tile_audio.set_texts(t("tile_audio"), t("tile_audio_desc"))
        self.tile_convert.set_texts(t("tile_convert"), t("tile_convert_desc"))
        self.gear_btn.setToolTip(t("settings"))
        self._retranslate_settings()
        if self.tray:
            self._build_tray_menu()
        self.recent_label.setText(t("recent"))
        self.clear_btn.setText(t("clear"))
        # download
        self.dl_title.setText(t("page_download"))
        self.seg.set_texts({"video": t("mode_video"), "audio": t("mode_audio")})
        self.url.setPlaceholderText(t("url_ph"))
        self.paste_btn.setText("  " + t("paste"))
        self.clip_note.setText(t("from_clipboard"))
        self.url_tip.setText(t("url_tip_channel"))
        self.q_label.setText(t("quality").upper())
        self.f_label.setText(t("format").upper())
        self.s_label.setText(t("speed").upper())
        self.fit_label.setText(t("fit_field").upper())
        self.name_label.setText(t("name_field").upper())
        self.dl_force.setText(t("fit_force_dl"))
        self.dl_fit.retranslate(t)
        self.edit_friendly.setText(t("edit_friendly"))
        self._render_section_links()
        self.av_audio_label.setText(t("av_audio").upper())
        self.av_subs_label.setText(t("av_subs").upper())
        self.dl_burn.setText(t("av_burn"))
        self._fill_av()
        self.pv_retry.setText(" " + t("setup_retry"))
        self.pv_save_thumb.setText(" " + t("thumb_save"))
        self.pv_save_avatar.setText(" " + t("ch_save_avatar"))
        self.pv_save_banner.setText(" " + t("ch_save_banner"))  # a space after the icon, like the ✂ link
        self.dl_cut_from_label.setText(t("cut_dl_from"))
        self.dl_cut_to_label.setText(t("cut_to"))
        self.dl_cut_from.setPlaceholderText("0:00")
        if not self.dl_cut_to.placeholderText():
            self.dl_cut_to.setPlaceholderText(t("cut_end"))
        self.dl_cut_tip.setText(t("cut_tip"))
        self.ef_help.setToolTip(t("edit_friendly_tip"))
        self.size_note.setText(t("size_note"))
        self.reencode_note.setText(t("reencode_note"))
        if self.preview.isVisible() and self.pv_state.property("key"):
            self.pv_state.setText(t(self.pv_state.property("key")))
        self._fill_formats()
        self._fill_quality()
        self._apply_mode()
        # convert
        self.picker.retranslate(t)
        self.gif_w_label.setText(t("gif_width"))
        self.gif_fps_label.setText("FPS")

        self.gif_tip.setText(t("gif_tip"))
        wi = self.gif_width.currentIndex() if self.gif_width.count() else 1
        self.gif_width.clear()
        for w in engine.GIF_WIDTHS:
            self.gif_width.addItem(f"{w}px" if w else t("gif_original"), w)
        self.gif_width.setCurrentIndex(wi)
        self.cv_title.setText(t("page_convert"))
        self.convert_label.setText(t("convert_to").rstrip(":").upper())
        self.fs_label.setText(t("speed").upper())
        self.cv_fit_label.setText(t("fit_field").upper())
        self.cv_force.setText(t("fit_force_cv"))
        self.cv_fit.retranslate(t)
        self._refresh_drop()
        for p in (self.dl_status, self.cv_status):
            p.retranslate()
        # footer
        self.save_label.setText(t("save_to") + ":")
        self.support_btn.setText("♥  " + t("support"))
        self.path_btn.setText(self._short_path(self.outdir))
        self.path_btn.setToolTip(self.outdir)
        self.update_btn.setText(t("check_updates"))
        self._render_upd()
        self._refresh_history()
        self._name_controls()  # last: tooltips are set by then

    def _name_controls(self):
        """Spoken names for controls whose look alone says what they are (icons, a grey hint, a code like
        "EN"). Screen readers would otherwise just say "button" or "edit". tests/test_accessibility.py
        checks every state for anything left without a name."""
        t = self.t
        speak(self.back_btn, t("home"))
        speak(self.gear_btn, t("settings"))
        speak(self.logo, "Kutu", t("home"))
        speak(self.lang_btn, f"{t('lang_switch')}: {META.get(self.t.lang, {}).get('name', self.t.lang)}")
        speak(self.url, t("url_ph"))
        speak(self.dl_name, t("name_field"))
        for b in self.url.findChildren(QToolButton) + self.dl_name.findChildren(QToolButton):
            speak(b, t("clear"))  # the little ✕ Qt puts inside the field
        speak(self.pv_clear, t("clear"))
        speak(self.pv_save_thumb, t("thumb_save"))
        speak(self.pv_save_avatar, t("ch_save_avatar"))
        speak(self.pv_save_banner, t("ch_save_banner"))
        speak(self.dl_cut_from, t("cut_dl_from"), t("cut_tip"))
        speak(self.dl_cut_to, t("cut_dl_from") + " … " + t("cut_to"), t("cut_tip"))
        speak(self.dl_audio, t("av_audio"))
        speak(self.dl_subs, t("av_subs"))
        speak(self.drop.clear_btn, t("cv_clear_all"))
        speak(self.hlist, t("recent"))
        for sess in self.sessions.values():
            speak(sess["list"], t("this_session"))
        for combo, key in ((self.quality, "quality"), (self.format, "format"), (self.speed, "speed"),
                           (self.file_speed, "speed"), (self.gif_width, "gif_width")):
            speak(combo, t(key))
        speak(self.gif_fps, "FPS")

    @staticmethod
    def exec_menu(m: QMenu, pos):  # tests replace this; a real menu blocks until closed
        m.exec(pos)

    def open_lang_menu(self):
        """Every language in its own name, the current one ticked. Arrows + Enter work as in any menu."""
        m = QMenu(self)
        m.setObjectName("langMenu")
        for code, name in languages():
            a = m.addAction(name)
            a.setCheckable(True)
            a.setChecked(code == self.t.lang)
            a.triggered.connect(lambda _=False, c=code: self.set_lang(c))
        cur = next((a for a in m.actions() if a.isChecked()), None)
        if cur:
            m.setActiveAction(cur)
        btn = self.lang_btn
        pos = btn.mapToGlobal(btn.rect().bottomRight())
        pos.setX(pos.x() - m.sizeHint().width())  # right-aligned under the chip, inside the window
        self.exec_menu(m, pos)

    def set_lang(self, code: str):
        if code == self.t.lang or code not in STRINGS:
            return
        self.t = Tr(code)
        self.settings.setValue("lang", code)
        self.retranslate()

    @staticmethod
    def _short_path(p: str, most: int = 40) -> str:
        """The download folder for the footer: ~ for your user folder, and a long path (OneDrive work folders)
        shortened in the middle, keeping where it starts and the last folders. Otherwise it would make the
        whole window wider. The full path is in the tooltip."""
        home = str(Path.home())
        s = ("~" + p[len(home):]) if p.startswith(home) else p
        sep = "\\" if "\\" in s else "/"
        parts = s.split(sep)
        if s.startswith(sep * 2):  # \\server\share\...: keep the server's name
            parts = [sep * 2 + parts[2]] + parts[3:]
        if len(s) <= most or len(parts) <= 2:
            return s
        tail = [parts[-1]]
        for part in reversed(parts[1:-1]):  # as many of the last folders as fit
            if len(sep.join([parts[0], "…", part, *tail])) > most:
                break
            tail.insert(0, part)
        return sep.join([parts[0], "…", *tail])

    # ================================================================== navigation
    def go(self, page: int):
        if page in self.sessions and page != self.stack.currentIndex():
            unseen = self.unseen.pop(page, set())
            if not unseen:  # nothing new happened here while you were away: start clean
                self._reset_panel_if_idle(page)
            self._refresh_session(page)
            if unseen:
                self.toasts.dismiss_page(page)  # you're looking at those results now
        self.stack.setCurrentIndex(page)
        self.home_paste.setEnabled(page == PAGE_HOME)
        self.back_btn.setVisible(page in (PAGE_DOWNLOAD, PAGE_CONVERT, PAGE_SETTINGS, PAGE_SETUP))
        self.tagline.setVisible(page in (PAGE_HOME, PAGE_SETUP))
        self._render_update_bar()
        self._update_activity()
        if page == PAGE_SETUP:
            QTimer.singleShot(0, self._clear_home_focus)  # no ring on whatever button Qt picked first
        if page == PAGE_HOME:
            self._refresh_history()
            self._check_clipboard()
            # no tile is highlighted until a key is pressed (a permanent ring looks like a selection)
            QTimer.singleShot(0, self._clear_home_focus)

    def open_download(self, mode: str, url: str = ""):
        if not self.starting and self.tools.missing():
            self.go(PAGE_SETUP)
            return
        self.seg.set(mode)
        self._apply_mode()
        if url:
            self.url.setText(url)
        else:
            self._fill_from_clipboard()
        self.go(PAGE_DOWNLOAD)
        self.url.setFocus()

    def open_convert(self, pick: bool = False):
        self._refresh_drop()
        self.go(PAGE_CONVERT)
        QTimer.singleShot(0, lambda: self.drop.setFocus(Qt.TabFocusReason))  # Enter opens the file picker

    def open_settings(self):
        if not self.setup_bar.isHidden():
            return
        self._prev_page = self.stack.currentIndex()
        self._render_helpers()
        self.go(PAGE_SETTINGS)

    # ================================================================== clipboard
    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() in (QEvent.ActivationChange, QEvent.WindowStateChange):
            self._mark_seen()
        if e.type() == QEvent.ActivationChange and self.isActiveWindow():
            self._clipboard_changed()

    def _clipboard_changed(self):
        """Something new was copied, or you came back to Kutu: suggest it on Home, or fill the empty link
        field on the Download page. Never while Kutu is in the background, never over a link you typed."""
        if not self.isActiveWindow():
            return
        if self.stack.currentIndex() == PAGE_HOME:
            self._check_clipboard()
        elif self.stack.currentIndex() == PAGE_DOWNLOAD:
            self._fill_from_clipboard()

    def _fill_from_clipboard(self):
        clip = QApplication.clipboard().text().strip()
        if not self.url.text().strip() and engine.likely_media_url(clip) and clip != self.clip_dismissed:
            self.clip_filled = clip
            self.url.setText(clip)
            self.clip_note.show()

    def showEvent(self, e):
        super().showEvent(e)
        self._mark_seen()

    def _mark_seen(self):
        """Window back from minimized/tray/behind other windows while on the page with the result:
        you're looking at it now, so it shouldn't survive one more visit."""
        if self.isVisible() and not self.isMinimized() and self.isActiveWindow():
            self.unseen.pop(self.stack.currentIndex(), None)

    def _check_clipboard(self):
        clip = QApplication.clipboard().text().strip()
        if engine.likely_media_url(clip) and clip != self.clip_dismissed and clip != self.url.text().strip():
            self.banner.setProperty("url", clip)
            self.banner_url.setText(short_url(clip))
            self.banner_url.setToolTip(clip)
            self.banner.show()
        else:
            self.banner.hide()

    def _banner_open(self):
        url = self.banner.property("url") or ""
        self.banner.hide()
        self.clip_dismissed = url
        self.url.setText(url)
        self.clip_note.hide()
        self.open_download(self.seg.value, url)

    def _banner_dismiss(self):
        self.clip_dismissed = self.banner.property("url") or ""
        self.banner.hide()

    # ================================================================== download page logic
    def paste_url(self):
        text = QApplication.clipboard().text().strip()
        if text:
            self.url.setText(text)  # a paste changes many letters at once, so the preview starts right away

    def _fetch_now(self):
        self.fetch_timer.stop()
        self._fetch_info()

    def _on_url_changed(self, text: str):
        if getattr(self, "_start_when_ready", "") and self._start_when_ready != text.strip():
            self._start_when_ready = ""
        self._update_dl_button()
        if text.strip():
            self.dl_status.dismiss()
        if text.strip() != self.clip_filled:
            self.clip_note.hide()
        self.url_tip.setVisible(not text.strip())
        before, self._url_before = getattr(self, "_url_before", ""), text
        if not text.strip() and before.strip() and before.strip() == self.clip_filled:
            self.clip_dismissed = self.clip_filled  # you cleared what Kutu filled in: don't offer it again
        if not text.strip() or abs(len(text) - len(before)) > 1:
            self._fetch_now()  # cleared or pasted: no need to wait for more typing
        else:
            self.fetch_timer.start()  # typed by hand: wait until the typing stops

    def _fetch_info(self):
        url = self.url.text().strip()
        if not engine.looks_like_url(url):
            self._kill_info()
            self.info_req += 1  # a preview still on its way belongs to the old link: ignore it when it comes
            self.info, self.info_url, self.summary, self.thumb_bytes = None, "", None, None
            self.preview.hide()
            self.picker.hide()
            self.ch_banner.hide()
            self._reset_name()
            self._reset_av()
            self._fill_formats()
            self._fill_quality()
            return
        if url == self.info_url and self.info:
            return
        if self.starting or self.updating or not self.tools.ytdlp:
            self.fetch_timer.start(1500)  # try again once helpers are ready
            return
        self._kill_info()
        self.info_req += 1
        req = self.info_req
        self.info, self.info_url, self.summary, self.thumb_bytes = None, url, None, None
        if self.cut_row.isVisible():  # a range typed for the previous video doesn't belong to this one
            self._set_dl_cut(False)
        self._reset_name()  # so does a name typed for it
        self._reset_av()
        self.preview.show()
        self.pv_thumb.clear()
        self.pv_thumb.setFixedSize(176, 99)
        self.pv_title.setText(short_url(url, 70))
        self.pv_sub.setText("")
        self._pv_state("fetching")
        self.picker.hide()
        self.ch_banner.hide()
        self._fill_formats()
        self._fill_quality()

        def setproc(p):
            self.info_proc = p
        self._spawn(lambda: engine.fetch_info(self.tools, url, register=setproc),
                    lambda info: self._on_info(req, url, info),
                    lambda e: self._on_info_err(req, e))

    def _kill_info(self):
        p, self.info_proc = self.info_proc, None
        if p:
            try:
                engine.kill_tree(p)
            except OSError:
                pass

    def retry_info(self):
        """Fetch the same link again (after connecting a VPN, or when the site had a hiccup)."""
        self.info_url = ""
        self._fetch_info()

    def _save_picture(self, info: dict, tag: str, saved: str, name: Optional[str] = None,
                      button: Optional[QPushButton] = None):
        """Save a picture (thumbnail, avatar, banner) into Kutu's Images folder, then say so in a toast."""
        out = engine.out_folder(Path(self.outdir), "jpg")
        if button:
            button.setEnabled(False)

        def enable():  # a row's button may be gone by now: Load more or another tab rebuilds the list
            if button is not None and shiboken6.isValid(button):
                button.setEnabled(True)

        def done(path):
            enable()
            self.toasts.push(True, self.t(saved), Path(path).name, "", self.t("show_folder"),
                             lambda: self.show_file([str(path)]), PAGE_DOWNLOAD)

        def failed(e):
            enable()
            self.toasts.push(False, self.t("img_failed_title"), self.t("err_no_thumb"), "", self.t("close"),
                             lambda: None, PAGE_DOWNLOAD)
        self._spawn(lambda: engine.save_thumbnail(info, out, name, tag=tag), done, failed)

    def _save_channel_pic(self, what: str):
        ch = (self.summary or {}).get("channel")
        if ch and ch.get(what):
            self._save_picture({"title": ch["name"], "thumbnails": [{"url": ch[what]}]}, what, f"ch_{what}_saved",
                               button=self.pv_save_avatar if what == "avatar" else self.pv_save_banner)

    def _save_row_thumb(self, e: dict):
        self._save_picture(engine.entry_info(e), "thumbnail", "thumb_saved", button=self.sender())

    def _load_more(self, tab: dict):
        url, key, start = tab["url"], tab["key"], len(tab["entries"]) + 1
        req = self.info_req

        def done(rows):
            if req == self.info_req:
                self.picker.append(key, rows, len(rows) >= engine.CHANNEL_BATCH)

        def failed(e):
            if req == self.info_req:
                self.picker.more_failed()
                self.toasts.push(False, self.t("ch_more_failed"), self.t("try_again_moment"), "", self.t("close"),
                                 lambda: None, PAGE_DOWNLOAD)
        self._spawn(lambda: engine.fetch_more(self.tools, url, start), done, failed)

    def save_thumb(self):
        """Save the thumbnail of the video in the preview (in the background; a toast says where)."""
        if self.info and not (self.summary or {}).get("playlist"):
            self._save_picture(self.info, "thumbnail", "thumb_saved", self._custom_name() or None, self.pv_save_thumb)

    def _pv_state(self, key: str, error: bool = False):
        self.pv_retry.setVisible(error)  # only a failed preview offers to try again
        self.pv_save_thumb.setVisible(not error and key == "" and bool(self.info) and bool(
            engine.thumb_candidates(self.info)) and not (self.summary or {}).get("playlist"))
        ch = (self.summary or {}).get("channel") if key == "" and not error else None
        self.ch_links.setVisible(bool(ch))
        if ch:
            self.pv_save_avatar.setVisible(bool(ch.get("avatar")))
            self.pv_save_banner.setVisible(bool(ch.get("banner")))
        self.pv_state.setProperty("key", key)
        self.pv_state.setProperty("error", error)
        self.pv_state.setText(self.t(key) if key else "")
        self.pv_state.setVisible(bool(key))
        repolish(self.pv_state)

    def _on_info(self, req: int, url: str, info: dict):
        if req != self.info_req:
            return
        self.info = info
        self.preview.show()
        if (not (self.job and self.job_ctx.get("panel") is self.dl_status)
                and self.dl_status.log.toPlainText().startswith(self.t("pv_err_log"))):
            self.dl_status.reset()  # the link works now: drop the old complaint
            self.dl_status.details_btn.setChecked(False)
        self.summary = engine.summarize(info, self.edit_friendly.isChecked())
        s = self.summary
        self.pv_title.setText(s["title"])
        sub = [s["uploader"], engine.fmt_duration(s["duration"])]
        ch = s.get("channel")
        self.pv_thumb.setFixedSize(99 if ch else 176, 99)  # a round avatar, or a 16:9 thumbnail
        if ch:  # a channel: its name, avatar and banner, then its newest videos
            self.pv_title.setText(ch["name"])
            sub = [ch["handle"]]
            self.picker.set_channel(ch["tabs"], self.t)
            self.picker.show()
            if ch.get("banner_small"):
                self._spawn(lambda: http_bytes(ch["banner_small"]),
                            lambda data: req == self.info_req and self.ch_banner.set_image(data))
        elif s["playlist"]:
            sub = [self.t("playlist", n=s["count"])]
            self.picker.set_entries(s["entries"], self.t)
            self.picker.show()
        else:
            self.picker.hide()
        self.pv_sub.setText("  ·  ".join(x for x in sub if x))
        self._pv_state("")
        self.dl_name.setPlaceholderText(s["title"])
        self.name_box.setVisible(not s["playlist"])  # playlists keep their original names
        if s["playlist"] and self.cut_row.isVisible():
            self._set_dl_cut(False)
        self.cut_link.setVisible(self._dl_cut_allowed())
        self._render_section_links()
        self.dl_cut_to.setPlaceholderText(engine.fmt_duration(s.get("duration")) or self.t("cut_end"))
        self._fill_formats()
        self._fill_quality()
        self._fill_av()
        if getattr(self, "_start_when_ready", "") == url:  # Enter was pressed while it was loading
            self._start_when_ready = ""
            self.start_download()
        thumb = (ch or {}).get("avatar_small") or (None if ch else s["thumb"])
        if thumb:
            # download + shrink off the UI thread (a full-size WebP took ~50 ms to decode in it)
            self._spawn(lambda: jpeg_thumb(http_bytes(thumb) or b"", 198 if ch else 352, 198),
                        lambda data: self._on_thumb(req, url, data))

    def _on_thumb(self, req: int, url: str, data: Optional[bytes]):
        if not data:
            return
        # pressed Download before the picture arrived (Ctrl+V, Enter): give those history rows it too
        for e in self.history.entries[:20]:
            p = self.history.thumb_path(e["id"])
            if e.get("source") == url and e.get("kind") in ("video", "audio") and not p.exists():
                small = jpeg_thumb(data)
                if small and self.history.save_thumb(e["id"], small):
                    self._refresh_history()
        if req != self.info_req:
            return
        ch = (self.summary or {}).get("channel")
        pm = pixmap_from_bytes(data, 99, 99, 49) if ch else pixmap_from_bytes(data, 176, 99, 10)  # avatars are round
        if pm:
            self.thumb_bytes = data
            self.pv_thumb.setPixmap(pm)

    def _on_info_err(self, req: int, e: BaseException):
        if req != self.info_req:
            return
        key = e.key if isinstance(e, KutuError) else "err_generic"
        self._pv_state(key, error=True)
        self._reset_name()
        self._reset_av()
        self._start_when_ready = ""
        detail = _redact_urls((getattr(e, "detail", "") or str(e)).strip())
        if not (self.job and self.job_ctx.get("panel") is self.dl_status):  # never over a running job's log
            self.dl_status.reset()
            self.dl_status.append(self.t("pv_err_log") + "\n\n" + (detail or "(no output)"))
            if key == "err_bot":
                self.dl_status.set("st_limited", 0, error=True)
                self.dl_status.set_help("help_bot")
            if key == "err_generic":
                self.dl_status.details_btn.setChecked(True)  # the pointer leads somewhere now
        self._update_dl_button()

    def _apply_mode(self):
        video = self.seg.value == "video"
        for w in (self.q_field, self.edit_friendly, self.ef_help):
            w.setVisible(video)
        self._fill_formats()
        self._update_av()  # subtitles are a video thing; dubs work for both

    def _fill_formats(self):
        video = self.seg.value == "video"
        fmts = engine.VIDEO_FORMATS if video else engine.AUDIO_FORMATS
        want = self.settings.value("fmt_video" if video else "fmt_audio", fmts[0])
        self.format.blockSignals(True)
        self.format.clear()
        for f in fmts:
            label = f.upper()
            if not video and self.summary and not self.summary.get("playlist"):
                size = engine.audio_estimate(self.summary, f)
                if size:
                    label += f"  ·  ≈ {engine.fmt_size(size)}"
            self.format.addItem(label, f)
            tip = self.t(f"fmt_tip_{f}")
            if not tip.startswith("fmt_tip_"):
                self.format.setItemData(self.format.count() - 1, tip, Qt.ToolTipRole)
        self.format.setCurrentIndex(max(0, fmts.index(want) if want in fmts else 0))
        self.format.blockSignals(False)
        self._sync_mov()

    def _on_format(self):
        video = self.seg.value == "video"
        self.settings.setValue("fmt_video" if video else "fmt_audio", self.format.currentData())
        self._sync_mov()
        self._update_dl_button()

    def _sync_mov(self):
        mov = self.seg.value == "video" and self.format.currentData() == "mov"
        if mov:
            self.edit_friendly.blockSignals(True)
            self.edit_friendly.setChecked(True)
            self.edit_friendly.blockSignals(False)
        else:
            self.edit_friendly.setChecked(self.settings.value("edit_friendly", True, type=bool))
        self.edit_friendly.setEnabled(not mov)
        self.edit_friendly.setToolTip(self.t("mov_tip") if mov else self.t("edit_friendly_tip"))

    def _on_edit_friendly(self, v: bool):
        if self.edit_friendly.isEnabled():
            self.settings.setValue("edit_friendly", v)
        if self.info:
            self.summary = engine.summarize(self.info, v)
        self._fill_quality()

    def _fill_quality(self):
        pref = self.settings.value("quality_pref", 0, type=int)  # 0 = best
        self.quality.blockSignals(True)
        self.quality.clear()
        heights = (self.summary or {}).get("heights") or []
        if heights:
            for h, size, approx in heights:
                label = self._q_label(h)
                if size:
                    label += f"  ·  {'≈ ' if approx else ''}{engine.fmt_size(size)}"
                self.quality.addItem(label, h)
            idx = 0
            if pref:
                fits = [i for i, (h, _, _) in enumerate(heights) if h <= pref]
                idx = fits[0] if fits else len(heights) - 1
        else:
            self.quality.addItem(self.t("q_best"), 0)
            single = self.summary is not None and not self.summary.get("playlist")
            if not single:  # playlists (or no link yet): a limit for every video, never a promise
                for h in engine.FALLBACK_HEIGHTS:
                    self.quality.addItem(self.t("q_upto").format(q=engine.res_label(h)), h)
            # a single video whose sizes the site didn't say (Kick, some others): only "best" is honest;
            # listing 4K there made people download the same 720p clip twice
            idx = max(0, self.quality.findData(pref)) if pref else 0
        self.quality.setCurrentIndex(max(0, idx))
        self.quality.blockSignals(False)
        self._update_dl_button()

    def _q_label(self, h: int) -> str:
        """'1080p' for a quality in the list (YouTube's name for it, not the raw pixel height)."""
        return ((self.summary or {}).get("labels") or {}).get(h) or engine.res_label(h)

    def _on_quality_picked(self, i: int):
        h = self.quality.itemData(i) or 0
        heights = (self.summary or {}).get("heights") or []
        # picking the top entry of a real list means "best", not "this exact number"
        self.settings.setValue("quality_pref", 0 if (heights and i == 0) else h)
        self._update_dl_button()

    def _set_dl_cut(self, on: bool):
        self.cut_row.setVisible(on)
        self.cut_link.setVisible(self._dl_cut_allowed())
        self._render_section_links()
        if on:
            self.dl_cut_from.setFocus(Qt.TabFocusReason)
        else:
            self.dl_cut_from.clear()
            self.dl_cut_to.clear()
        self._update_dl_button()

    def _dl_cut_allowed(self) -> bool:
        return not (self.summary and self.summary.get("playlist"))

    def _dl_cut(self) -> tuple:
        """(cut or None, error key or None, which box). Checked against the video's length once it's known."""
        if not self.cut_row.isVisible() or not self._dl_cut_allowed():
            return None, None, ""
        try:
            a = engine.parse_time(self.dl_cut_from.text())
        except ValueError:
            return None, "err_cut_time", "from"
        try:
            b = engine.parse_time(self.dl_cut_to.text())
        except ValueError:
            return None, "err_cut_time", "to"
        try:
            return engine.check_cut((a, b), (self.summary or {}).get("duration")), None, ""
        except KutuError as e:
            return None, e.key, ("to" if e.key == "err_cut_range" else "from")

    def _selected_size(self) -> Optional[float]:
        if not self.summary:
            return None
        if self.seg.value == "audio":
            return engine.audio_estimate(self.summary, self.format.currentData())
        h = self.quality.currentData()
        for hh, size, _ in self.summary.get("heights") or []:
            if hh == h:
                return size
        return None

    # ---------------------------------------------------------------- audio and subtitles
    def _lang_name(self, code: str, fallback: str) -> str:
        """A language in its own words (Español, Türkçe, 日本語), so it reads right in any Kutu language."""
        loc = QLocale(code)
        if loc.language() in (QLocale.C, QLocale.AnyLanguage):
            return fallback
        plain = {"en": "English", "es": "Español"}  # Qt says "American English", "Español de España"
        if code.lower() in plain:
            return plain[code.lower()]
        name = loc.nativeLanguageName()
        return (name[:1].upper() + name[1:]) if name else fallback

    def _pref_langs(self) -> list[str]:
        """Your Windows language and your Kutu language: listed first."""
        out = []
        for code in (QLocale.system().name(), self.t.lang):
            base = code.replace("_", "-").split("-")[0].lower()
            if base and base not in out:
                out.append(base)
        return out

    def _fill_av(self):
        """Fill the Audio and Subtitles lists from the preview, keeping what's picked."""
        s = self.summary or {}
        keep_a, keep_s = self.dl_audio.currentData(), (self.dl_subs.currentData() or {}).get("key")
        t = self.t
        for c in (self.dl_audio, self.dl_subs):
            c.blockSignals(True)
            c.clear()
        pref = self._pref_langs()

        def order(x):  # your languages first, then A to Z as shown
            base = x["lang"].split("-")[0].lower()
            return (pref.index(base) if base in pref else len(pref), x["shown"].lower())
        tags = {"original": t("av_original"), "ai": t("av_ai_dub")}
        tracks = [dict(x, shown=self._lang_name(x["lang"], x["name"])) for x in s.get("audio_tracks") or []]
        for kind in ("original", "dubbed", "ai"):  # the original, then dubs by people, then AI dubs
            for tr in sorted((x for x in tracks if x["kind"] == kind), key=order):
                tag = tags.get(kind)
                self.dl_audio.addItem(f"{tr['shown']} ({tag})" if tag else tr["shown"],
                                      "" if kind == "original" else tr["lang"])
        subs = [dict(x, shown=self._lang_name(x["lang"], x["name"])) for x in s.get("subs") or []]
        self.dl_subs.addItem(t("av_no_subs"), None)
        for kind, tag in (("uploaded", ""), ("auto", t("av_auto")), ("translated", t("av_translated"))):
            group = sorted((x for x in subs if x["kind"] == kind), key=order)
            if group:
                self.dl_subs.insertSeparator(self.dl_subs.count())
            for x in group:
                self.dl_subs.addItem(f"{x['shown']} ({tag})" if tag else x["shown"],
                                     {k: x[k] for k in ("key", "lang", "kind")})
        self.dl_audio.setCurrentIndex(max(0, self.dl_audio.findData(keep_a)) if keep_a else 0)
        si = next((i for i in range(self.dl_subs.count()) if (self.dl_subs.itemData(i) or {}).get("key") == keep_s), 0)
        self.dl_subs.setCurrentIndex(si if keep_s else 0)
        for c in (self.dl_audio, self.dl_subs):
            c.blockSignals(False)
        self._update_av()

    def _av_has(self) -> tuple[bool, bool]:
        """(other audio languages?, subtitles?) for the video in the preview and the current tab."""
        s = self.summary or {}
        if not s or s.get("playlist"):
            return False, False
        return bool(s.get("audio_tracks")), self.seg.value == "video" and bool(s.get("subs"))

    def _render_section_links(self):
        """▾ closed, ▴ open (and orange): the link is also how you close its section again."""
        for btn, key, icon, on in ((self.cut_link, "cut_link", "cut", self.cut_row.isVisibleTo(self.cut_row.parentWidget())),
                                   (self.av_link, "av_link", "subtitles", self._av_open)):
            btn.setChecked(on)
            btn.setText(f" {self.t(key)}  {'▴' if on else '▾'}")
            btn.setIcon(QIcon(asset(f"{icon}_on.svg" if on else f"{icon}.svg")))

    def _set_av(self, on: bool):
        self._av_open = on
        if not on:  # closing it means: original audio, no subtitles
            self.dl_audio.setCurrentIndex(0)
            self.dl_subs.setCurrentIndex(0)
            self.dl_burn.setChecked(False)
        self._update_av()
        if on:
            first = self.dl_audio if self.av_audio_field.isVisibleTo(self.av_box) else self.dl_subs
            first.setFocus(Qt.TabFocusReason)

    def _reset_av(self):
        self._av_open = False
        self.dl_burn.setChecked(False)
        for c in (self.dl_audio, self.dl_subs):
            c.blockSignals(True)
            c.clear()
            c.blockSignals(False)
        self._update_av()

    def _update_av(self):
        has_a, has_s = self._av_has()
        if not (has_a or has_s):
            self._av_open = False
        self.av_link.setVisible(has_a or has_s)
        self._render_section_links()
        self.av_box.setVisible(self._av_open)
        self.av_audio_field.setVisible(has_a)
        self.av_subs_field.setVisible(has_s)
        sub = self._av_sub()
        self.dl_burn.setVisible(bool(sub))
        self.av_hint.setVisible(bool(sub))
        if sub:
            self.av_hint.setText(self.t("av_hint_burn" if self.dl_burn.isChecked() else "av_hint_srt"))
        self._update_dl_button()

    def _av_audio(self) -> Optional[str]:
        """The dub picked, or None for the original."""
        return (self.dl_audio.currentData() or None) if (self._av_open and self._av_has()[0]) else None

    def _av_sub(self) -> Optional[dict]:
        return self.dl_subs.currentData() if (self._av_open and self._av_has()[1]) else None

    def _av_burn(self) -> bool:
        return bool(self._av_sub()) and self.dl_burn.isChecked()

    def _reset_name(self):
        self.dl_name.clear()
        self.dl_name.setPlaceholderText("")
        self.name_box.hide()

    def _custom_name(self) -> str:
        """The custom file name, if one is typed and the field applies (single videos)."""
        if self.name_box.isHidden():
            return ""
        return engine.custom_stem(self.dl_name.text())

    def _update_name_hint(self):
        name = self._custom_name()
        if not name:
            self.dl_name_hint.hide()
            return
        fmt = self.format.currentData() or "mp4"
        folder = engine.out_folder(Path(self.outdir), fmt)
        plain = engine.fit_path(folder, name, [], fmt)
        final = engine.unique_path(plain)
        self.dl_name_hint.setText(self.t("name_saved_as", name=final.name) if final == plain
                                  else self.t("name_taken", old=plain.name, name=final.name))
        self.dl_name_hint.show()

    @safe
    def _section_states(self):
        """The line in each open section that says what Kutu will do with it."""
        t = self.t
        cut, err, _ = self._dl_cut()
        dur = (self.summary or {}).get("duration")
        text = ""
        if not err:
            a, b = cut or (0.0, None)
            b = b if b is not None else dur
            if not a and (b is None or (dur and b >= dur)):
                text = t("cut_sum_whole")
            elif b is None:
                text = t("cut_sum_from", a=engine.fmt_duration(a) or "0:00")
            else:
                n = round(b - a)
                length = engine.fmt_duration(n) if n >= 60 else t("cut_sum_secs", n=n)
                text = t("cut_sum_part", len=length)
        self.dl_cut_state.setText(text)
        has_a, has_s = self._av_has()
        parts = []
        if has_a:
            parts.append(t("av_sum_orig") if self.dl_audio.currentIndex() <= 0
                         else t("av_sum_audio", name=self.dl_audio.currentText()))
        if has_s:
            sub = self._av_sub()
            parts.append(t("av_sum_nosubs") if not sub else
                         t("av_sum_burn" if self.dl_burn.isChecked() else "av_sum_subs", name=self.dl_subs.currentText()))
        line = ", ".join(parts)
        self.av_state.setText(line[:1].upper() + line[1:])

    def _update_dl_button(self):
        if not hasattr(self, "dl_btn"):
            return
        self._section_states()
        self._update_name_hint()
        t = self.t
        fmt = (self.format.currentData() or "").upper()
        size = self._selected_size()
        playlist = bool(self.summary and self.summary.get("playlist"))
        n = len(self.picker.selected()) if playlist else 1
        what = (t("dl_video") if self.seg.value == "video" else t("dl_audio")) if not playlist else \
            t("dl_n_videos" if self.seg.value == "video" else "dl_n_audios", n=n)
        if self.seg.value == "video":
            h = self.quality.currentData()
            parts = [what, self._q_label(h) if h else t("q_best"), fmt]
        else:
            parts = [what, fmt]
        sp = self.speed.currentData()
        cut, cut_err, cut_which = self._dl_cut()
        for e, k in ((self.dl_cut_from, "from"), (self.dl_cut_to, "to")):
            e.setProperty("bad", bool(cut_err) and cut_which == k)
            repolish(e)
        dur = (self.summary or {}).get("duration")
        if cut:
            parts.append("✂ " + self._cut_label(cut, dur))
            if size and dur:  # only that part gets downloaded
                size = size * ((cut[1] if cut[1] is not None else dur) - cut[0]) / dur
        if sp and sp != 1.0:
            parts.append(f"{sp:g}×")
        fit_mb, fit_err = self._dl_fit_check(cut, size)
        if fit_mb:
            limit = engine.fit_limit(fit_mb)
            if size and size / (sp or 1) <= limit:
                parts.append(t("fit_already", mb=f"{fit_mb:g}"))
            else:
                parts.append(t("fit_btn", mb=f"{fit_mb:g}"))
                plan = getattr(self, "_dl_fit_plan", None)
                if plan and plan.get("h"):
                    parts.append(f"≈ {plan['h']}p")
                if plan and plan.get("rough"):
                    parts.append(t("fit_rough"))
        elif size:
            parts.append("≈ " + engine.fmt_size(size))
        self.reencode_note.setVisible(self._needs_reencode())
        self.size_note.setVisible(bool(size) and not playlist)
        # the bright button only once there's something real to download (the preview has loaded)
        waiting = self._dl_waiting_reason()
        self.dl_btn.set_done_look(False)
        if waiting:
            self._dl_cooldown = False
            self.dl_btn.set_texts(t(waiting), "")
            self.dl_btn.setEnabled(False)
            return
        if cut_err:
            self.dl_btn.set_texts(t(cut_err), t("cut_fix_hint"))
            self.dl_btn.setEnabled(False)
            return
        if fit_err:
            self.dl_btn.set_texts(t(fit_err), t("fit_small_hint") if fit_err == "err_fit_small" else "")
            self.dl_btn.setEnabled(False)
            return
        busy = self._busy_state(self._dl_sig())
        if busy:  # this exact download is running or waiting: say so instead of offering it again
            self._dl_cooldown = False
            self.dl_btn.set_done_look(True)
            self.dl_btn.set_texts(t("busy_now_dl" if busy == "running" else "busy_queued"),
                                  t("busy_now_sub" if busy == "running" else "busy_queued_sub"))
            self.dl_btn.setEnabled(False)
            return
        if not getattr(self, "_dl_cooldown", False) and self._done_recently(self._dl_sig()):
            # this exact link + settings is already downloaded: don't shout "Download!" again
            self.dl_btn.set_done_look(True)
            self.dl_btn.set_texts("✓  " + t("dl_already"), t("dl_again"))
            self.dl_btn.setEnabled(True)
            return
        self.dl_btn.set_texts(parts[0], "  ·  ".join(parts[1:]))
        if getattr(self, "_dl_cooldown", False):
            if self._dl_sig() == self._cool_sig:
                return
            self._dl_cooldown = False
        self.dl_btn.setEnabled(n > 0)

    def _done_recently(self, sig) -> bool:
        """'Downloaded · Download again' only while that download is in the Last 15 minutes list
        (and still there: not removed from history, file not deleted)."""
        eid = self.done_sigs.get(sig)
        if not eid:
            return False
        e = next((x for x in self.history.entries if x["id"] == eid), None)
        fresh = e is not None and e.get("status") == "ok" and e.get("time", 0) >= time.time() - RECENT_MINUTES * 60
        if not (fresh and any(Path(f).exists() for f in e.get("files", []))):
            self.done_sigs.pop(sig, None)
            return False
        return True

    def _busy_state(self, *sigs) -> str:
        """'running' / 'queued' when every one of these job signatures is already running or waiting, else ''."""
        sigs = [x for x in sigs if x]
        if not sigs:
            return ""
        running = self.job_ctx.get("sig") if self.job else None
        queued = {q.get("sig") for q in self.queue}
        if not all(x == running or x in queued for x in sigs):
            return ""
        return "running" if running in sigs else "queued"

    def _dl_fit_check(self, cut, size) -> tuple:
        """(MB or None, error key or None). Greys the size limit out where it can't work."""
        fmt = self.format.currentData()
        playlist = bool(self.summary and self.summary.get("playlist"))
        ok = fmt in engine.FIT_FORMATS and not playlist
        self.dl_fit.set_available(ok, self.t("fit_na_playlist") if playlist else self.t("fit_na_lossless"))
        self._dl_fit_plan = None
        self.dl_force.setVisible(False)  # shown again below only if the limit is too tight
        if not ok:
            return None, None
        if self.dl_fit.is_bad():
            return None, "fit_custom_bad"
        mb = self.dl_fit.value()
        if not mb:
            self._show_force(self.dl_force, False)
            return None, None
        dur = (self.summary or {}).get("duration")
        if not dur:
            return mb, None  # can't plan ahead; the result gets measured after downloading
        length = ((cut[1] if cut[1] is not None else dur) - cut[0]) if cut else dur
        length /= (self.speed.currentData() or 1)
        video = self.seg.value == "video"
        heights = [x[0] for x in ((self.summary or {}).get("heights") or [])]  # (short side, bytes, approx)
        short = self.quality.currentData() or (heights[0] if heights else None)
        try:
            self._dl_fit_plan = engine.plan_fit(length, mb, video, short, None, fmt)
            self._show_force(self.dl_force, False)  # fits fine now: the "anyway" switch resets
        except KutuError as e:
            if e.key != "err_fit_small":
                return mb, e.key
            self._show_force(self.dl_force, True)  # too tight to look decent: offer "anyway"
            if not self.dl_force.isChecked():
                return mb, e.key
            try:
                self._dl_fit_plan = engine.plan_fit(length, mb, video, short, None, fmt, force=True)
                self._dl_fit_plan["rough"] = True
            except KutuError as e2:
                return mb, e2.key
        return mb, None

    @staticmethod
    def _show_force(toggle, on: bool):
        if not on and toggle.isChecked():
            toggle.setChecked(False)
        toggle.setVisible(on)

    def _dl_waiting_reason(self) -> str:
        """'' when ready; otherwise the text for the greyed-out button."""
        url = self.url.text().strip()
        if not url:
            return "dl_need_link"
        if not engine.looks_like_url(url):
            return "bad_url_short"
        if self.info is not None and self.info_url == url:
            if (self.summary or {}).get("playlist") and not self.picker.selected():
                return "pl_tick_some" if self.picker.has_videos() else "pl_no_videos"
            return ""
        if self.info_url == url and self.pv_state.property("error"):
            return "dl_cant"
        if getattr(self, "_start_when_ready", "") == url:
            return "dl_when_ready"
        return "dl_fetching_channel" if engine.is_channel_url(url) else "dl_fetching"

    def _needs_reencode(self) -> bool:
        """Edit-friendly + a resolution YouTube only serves as VP9/AV1 = a long H.264 encode. Say so up front."""
        if self.seg.value != "video" or not self.info or not self.edit_friendly.isChecked():
            return False
        h = self.quality.currentData()
        fmts = self.info.get("formats") or []
        at = [f for f in fmts if f.get("vcodec") not in (None, "none")
              and engine.short_side(f.get("width"), f.get("height")) == h]
        return bool(at) and not any(str(f.get("vcodec")).startswith(("avc1", "h264")) for f in at)

    def start_download(self):
        url = self.url.text().strip()
        if not url:
            self.dl_status.flash("need_url")
            self.url.setFocus()
            return
        if not engine.looks_like_url(url):
            self.dl_status.flash("bad_url")
            return
        if not self.starting and self.tools.missing():
            self.go(PAGE_SETUP)
            return
        if not (self.info is not None and self.info_url == url):
            if self.info_url == url and self.pv_state.property("error"):
                return  # the preview already explains why this link can't be downloaded
            # Enter while the preview is still loading: remember it and start the moment it's ready
            self._start_when_ready = url
            self._update_dl_button()
            return
        self._start_when_ready = ""
        mode = self.seg.value
        fmt = self.format.currentData()
        sp = self.speed.currentData()
        ef = self.edit_friendly.isChecked()
        h = self.quality.currentData() or None
        heights = (self.summary or {}).get("heights") or []
        if heights and h == heights[0][0]:
            h = None  # top of the list = best available
        info = self.info if self.info_url == url else None
        title = (self.summary or {}).get("title") if info else None
        out = engine.out_folder(Path(self.outdir), fmt)
        items = None
        if info and info.get("_type") == "playlist":
            items = self.picker.selected()
            if not items:
                return
            ch = (self.summary or {}).get("channel")
            out = out / engine.safe_name((ch or {}).get("name") or title or "Playlist", 80)  # their own folder
            info = None
        cut, cut_err, _ = self._dl_cut()
        if cut_err:
            self.dl_status.flash(cut_err)
            return
        if items:
            cut = None
        fit_mb, fit_err = self._dl_fit_check(cut, None)
        if fit_err:
            self.dl_status.flash(fit_err)
            return
        force = bool(fit_mb) and self.dl_force.isVisible() and self.dl_force.isChecked()
        if items:
            fit_mb = None
        name = None if items else (self._custom_name() or None)
        if mode == "video":
            audio_lang, sub, burn = self._av_audio(), self._av_sub(), self._av_burn()
            fn = lambda r: engine.download_video(r, self.tools, url, out, h, ef, sp, fmt, info, items, cut,  # noqa: E731
                                                 fit_mb, force, name, audio_lang, sub, burn)
            quality = self._q_label(h) if h else "best"  # translated when shown, not when saved
        else:
            audio_lang = self._av_audio()
            fn = lambda r: engine.download_audio(r, self.tools, url, out, sp, fmt, info, items, cut, fit_mb,  # noqa: E731
                                                 force, name, audio_lang)
            quality = ""
        thumb = self.thumb_bytes if (info or items) else None
        sig = self._dl_sig()
        entry = dict(kind=mode, title=title or url, source=url, quality=quality, speed=sp, format=fmt,
                     count=len(items) if items else 1)
        if cut:
            entry["cut"] = self._cut_label(cut, (self.summary or {}).get("duration"))
        if fit_mb:
            entry["fit"] = fit_mb
        if name:  # the list shows your name; the original title and the link stay with it
            entry["orig_title"] = entry["title"]
            entry["title"] = engine.safe_name(name)
        if self.run_job(self.dl_status, fn, entry, thumb, sig, warn_on=self.dl_btn):
            self._cooldown_dl()

    def _dl_sig(self) -> tuple:
        """What the Download button would do right now: link + every setting."""
        mode = self.seg.value
        h = self.quality.currentData() or None
        heights = (self.summary or {}).get("heights") or []
        if heights and h == heights[0][0]:
            h = None
        items = self.picker.selected() if (self.summary or {}).get("playlist") else []
        return ("dl", mode, self.url.text().strip(), h, self.format.currentData(), self.speed.currentData(),
                self.edit_friendly.isChecked() if mode == "video" else None, tuple(items), self._dl_cut()[0],
                self.dl_fit.value() if self.dl_fit.combo.isEnabled() else None, self._custom_name(),
                self._av_audio(), (self._av_sub() or {}).get("key"), self._av_burn(), os.path.normcase(self.outdir))

    def _cooldown_dl(self, seconds: int = 5):
        """A few seconds where the *same* download can't be started again (double clicks).
        Changing the link or any setting ends it early: then the button means a different job."""
        self._dl_cooldown = True
        self._cool_sig = self._dl_sig()
        self.dl_btn.setEnabled(False)
        self.dl_btn.set_texts("✓  " + self.t("dl_started"), "")

        def done():
            if self._dl_cooldown and self._cool_sig == sig_at_start:
                self._dl_cooldown = False
                self._update_dl_button()
        sig_at_start = self._cool_sig
        QTimer.singleShot(seconds * 1000, done)

    # ================================================================== convert page logic
    def pick_file(self):
        keyboard = self.drop.hasFocus()  # the drop zone only takes focus from the keyboard
        if len(self.files) >= MAX_FILES:
            self.cv_status.flash("cv_full")
            return
        exts = " ".join(f"*{e}" for e in sorted(engine.IMAGE_EXT | engine.VIDEO_EXT | engine.AUDIO_EXT))
        filters = f"All files (*);;Images, videos, audio ({exts})"  # never hide the user's files
        paths, _ = QFileDialog.getOpenFileNames(self, self.t("pick_files"), str(Path.home()), filters)
        if paths:
            self.add_files([Path(p) for p in paths], focus_list=keyboard)

    def _focus_first_format(self):
        for b in self.fmt_btns.values():
            if b.isVisibleTo(self) and b.isEnabled():
                b.setFocus(Qt.TabFocusReason)
                return

    # ---------------------------------------------------------------- the file list (up to MAX_FILES)
    def add_files(self, paths: list, focus_list: bool = False):
        have = {os.path.normcase(str(f["path"])) for f in self.files}
        expanded = []
        for p in paths:  # a dropped folder brings its files (not its subfolders)
            p = Path(p)
            if p.is_dir():
                try:
                    expanded += sorted((c for c in p.iterdir() if c.is_file() and engine.kind_of(c)),
                                       key=lambda c: c.name.lower())
                except OSError:
                    pass
            else:
                expanded.append(p)
        paths = expanded
        if not paths:
            self.cv_status.flash("cv_none_supported")
            return
        new, seen = [], set()
        for p in paths:
            key = os.path.normcase(str(p))
            if key not in have and key not in seen and Path(p).is_file():
                new.append(Path(p))
                seen.add(key)
        if not new:
            if paths:
                self.cv_status.flash("cv_dup_one" if len(paths) == 1 else "cv_dup")
            return
        if all(engine.kind_of(p) is None for p in new):  # nothing usable: leave the list as it was
            self.cv_status.flash("unsupported_pick" if len(new) == 1 else "cv_none_supported")
            return
        room = MAX_FILES - len(self.files)
        if room <= 0:
            self.cv_status.flash("cv_full")
            return
        if len(new) > room:
            new = new[:room]
            self.cv_status.flash("cv_max")
        else:
            self.cv_status.dismiss()
        added = [self._file_info(p) for p in new]
        self.files += added
        self._refresh_cv()
        if not self.starting:
            self._probe_later(added)
        if focus_list:  # keyboard users continue straight into the list
            QTimer.singleShot(0, lambda: self.file_list.enter())

    def _file_info(self, p: Path) -> dict:
        """The instant part: the row shows up right away; length and picture follow (_probe_later)."""
        f = {"path": p, "kind": engine.kind_of(p), "fmt": None, "dur": None, "size": None, "thumb": None,
             "frame": None, "short": None, "fps": None}
        try:
            f["size"] = p.stat().st_size
        except OSError:
            pass
        return f

    def _probe_later(self, files: list[dict]):
        """Length, resolution and a small picture for each file, off the UI thread: ten videos used to
        freeze the window for a few seconds while FFprobe ran one by one."""
        todo = [(f["path"], f["kind"]) for f in files if f["kind"]]
        if not todo:
            return
        tools = self.tools

        def work():
            res = {}
            for p, kind in todo:
                d = {}
                if kind in ("video", "audio") and tools.ffprobe:
                    info = engine.probe(tools, p)
                    d.update(dur=info["duration"], fps=info["fps"], short=engine.short_side(info["w"], info["h"]))
                if kind == "video":
                    d["frame"] = engine.frame_jpeg(tools, p, 1.0)
                elif kind == "image":
                    try:
                        if p.stat().st_size < 40_000_000:
                            d["frame"] = jpeg_thumb(p.read_bytes())
                    except OSError:
                        pass
                res[str(p)] = d
            return res

        def done(res: dict):
            for f in self.files:
                d = res.get(str(f["path"]))
                if d:
                    f.update(d)
                    if f.get("frame"):
                        f["thumb"] = pixmap_from_bytes(f["frame"], 56, 36, 6)
            for row in self.file_list.rows:  # in place: never steals focus from a ✂ box you're typing in
                row.refresh_info()
            self._update_cv_button()
        self._spawn(work, done)

    def _choices_for(self, f: dict) -> list:
        """Formats for one file's menu: its own kind first, then a separator and the rest (e.g. video → audio)."""
        out = ["frame"] if f["kind"] == "video" else []  # one frame of it as a PNG
        for group, fmts in engine.FORMAT_GROUPS:
            ok = [x for x in fmts if self._fits(f, x)]
            if ok:
                if out:
                    out.append(None)
                out += ok
        return out

    @staticmethod
    def _fits(f: dict, fmt: str) -> bool:
        kind = f["kind"]
        if kind is None or fmt not in engine.TARGETS.get(kind, []):
            return False
        src = f["path"].suffix.lower().lstrip(".").replace("jpeg", "jpg")
        return not (kind == "image" and fmt == src)

    def remove_file(self, f: dict):
        self.files = [x for x in self.files if x is not f]
        if not self.files:
            self._reset_panel_if_idle(PAGE_CONVERT)
        self._refresh_cv()

    def clear_file(self):
        self.files = []
        self._reset_panel_if_idle(PAGE_CONVERT)
        self._refresh_cv()

    def _on_row_format(self, f: dict, fmt):
        f["fmt"] = fmt
        self._refresh_cv()

    def clear_url(self):
        self.url.clear()
        self._reset_panel_if_idle(PAGE_DOWNLOAD)
        self.clip_note.hide()
        self.url.setFocus()

    def _supported(self) -> list:
        return [f for f in self.files if f["kind"]]

    @safe
    def _refresh_cv(self):
        t = self.t
        self.drop.thumb.hide()
        files, sup = self.files, self._supported()
        self.drop.clear_btn.setVisible(bool(files))
        self.drop.clear_btn.setToolTip(t("cv_clear_all"))
        self.cv_tip.setText(t("cv_tip_frame"))
        self.cv_tip.setVisible(not files)
        self.drop.setMinimumHeight(84 if files else 150)  # with a list below, the drop zone steps back
        if not files:
            self.drop.title.setText(t("drop_hint"))
            self.drop.sub.setText(t("drop_sub_all"))
            speak(self.drop, t("drop_hint"), t("drop_sub_all"))
        else:
            full = len(files) >= MAX_FILES
            self.drop.title.setText(t("cv_list_full_title") if full else t("cv_add_title"))
            self.drop.sub.setText(t("cv_count", n=len(files), max=MAX_FILES))
            speak(self.drop, self.drop.title.text(), self.drop.sub.text())
        self.file_list.rebuild(files, t, self._choices_for)
        # the format buttons: rows for the kinds you picked; a button sets every file it fits
        kinds = {f["kind"] for f in sup}
        visible = set(engine.GROUPS_FOR[None]) if not kinds else {g for k in kinds for g in engine.GROUPS_FOR[k]}
        for group, (row, lab) in self.fmt_groups.items():
            row.setVisible(group in visible)
            lab.setText(t(f"grp_{group}"))
        for fmt, b in self.fmt_btns.items():
            fits = [f for f in sup if self._fits(f, fmt)]
            b.setEnabled(bool(fits) or not sup)
            b.setChecked(bool(fits) and all(f["fmt"] == fmt for f in fits))
            b.setToolTip(t("cv_applies_one" if len(fits) == 1 else "cv_applies", n=len(fits), fmt=fmt.upper()) if len(sup) > 1 and fits else "")
        gifs = [f for f in sup if f["fmt"] == "gif"]
        self.gif_row.setVisible(bool(gifs))
        self.gif_tip.setText(t("gif_tip") + ("  " + t("gif_tip_all") if len(gifs) > 1 else ""))
        self.fs_field.setVisible(any(f["kind"] != "image" and f["fmt"] != "frame" for f in sup))
        self._update_cv_button()
        self._want_frames()

    def _refresh_drop(self):  # old name, still used by retranslate/open_convert
        self._refresh_cv()

    # ---------------------------------------------------------------- pick a format, then press Convert
    def select_format(self, fmt: str):
        b = self.fmt_btns[fmt]
        keyboard = b.hasFocus()
        sup = self._supported()
        if not sup:
            b.setChecked(False)
            self.cv_status.flash("pick_file_first")
            return
        for f in sup:
            if self._fits(f, fmt):
                f["fmt"] = fmt
        self._refresh_cv()
        if keyboard:  # Enter on a format, then Enter again converts
            (self.gif_width if fmt == "gif" else self.cv_btn).setFocus(Qt.TabFocusReason)

    def _frame_edited(self, f: dict):
        self._update_cv_button()
        self._frame_timer.start()

    def _file_frame(self, f: dict) -> tuple:
        """(seconds or None, error key or None) for a 'PNG frame' file's time box. Empty = the first frame."""
        if f["fmt"] != "frame":
            return None, None
        try:
            at = engine.parse_time(f.get("frame_at", "")) or 0.0
        except ValueError:
            return None, "err_cut_time"
        if f.get("dur") and at >= f["dur"]:
            return None, "err_frame_late"
        return at, None

    def _want_frames(self):
        """Fetch the preview of each PNG frame whose time changed (in the background)."""
        if self.starting or not self.tools.ffmpeg:
            return
        for f in self._supported():
            at, err = self._file_frame(f)
            if at is None or err:
                continue
            key = (str(f["path"]), round(at, 3))
            if f.get("frame_pv_at") == key:
                continue
            f["frame_pv_at"] = key

            def got(data, f=f, key=key):
                if f.get("frame_pv_at") != key or not data:
                    return  # a newer time was typed meanwhile
                f["frame_pv"], f["frame_pv_for"] = data, key
                for row in self.file_list.rows:
                    if row.f is f:
                        row.set_frame_preview(data)
            self._spawn(lambda p=f["path"], at=at: engine.frame_jpeg(self.tools, p, at), got)

    def _cv_sig(self) -> tuple:
        return (tuple((str(f["path"]), f["fmt"], bool(f.get("cut_open")), f.get("cut_from", ""), f.get("cut_to", ""),
                       f.get("frame_at", ""))
                      for f in self.files),
                self.file_speed.currentData(), self.gif_width.currentData(), self.gif_fps.currentData(),
                self.cv_fit.value(), os.path.normcase(self.outdir))

    def _file_cut(self, f: dict) -> tuple:
        """(cut or None, error key or None, which box is wrong) for one file's ✂ fields."""
        if not f.get("cut_open") or f["kind"] not in ("video", "audio") or f["fmt"] == "frame":
            return None, None, ""
        try:
            a = engine.parse_time(f.get("cut_from", ""))
        except ValueError:
            return None, "err_cut_time", "from"
        try:
            b = engine.parse_time(f.get("cut_to", ""))
        except ValueError:
            return None, "err_cut_time", "to"
        try:
            return engine.check_cut((a, b), f.get("dur")), None, ""
        except KutuError as e:
            return None, e.key, ("to" if e.key == "err_cut_range" else "from")

    def _cut_label(self, cut: tuple, dur: Optional[float]) -> str:
        start, end = cut
        return f"{engine.clock(start)}–{engine.clock(end) if end is not None else (engine.fmt_duration(dur) or self.t('cut_end'))}"

    @safe
    def _update_cv_button(self):
        if not hasattr(self, "cv_btn"):
            return
        t = self.t
        if getattr(self, "_cv_cooldown", False):
            if self._cv_sig() == self._cv_cool_sig:
                return
            self._cv_cooldown = False
        sup = self._supported()
        bad = len(self.files) - len(sup)
        self.cv_force.setVisible(False)  # shown again below only if a limit is too tight
        if not sup:
            self.cv_btn.set_texts(t("cv_pick_file"))
            self.cv_btn.setEnabled(False)
            return
        unset = [f for f in sup if not f["fmt"]]
        if unset:
            if len(sup) == 1:
                self.cv_btn.set_texts(t("cv_pick_format"))
            else:
                self.cv_btn.set_texts(t("cv_need_fmt_one" if len(unset) == 1 else "cv_need_fmt", n=len(unset)))
            self.cv_btn.setEnabled(False)
            return
        # ✂ boxes: a wrong time stops the button and says which file and why
        rows = {id(r.f): r for r in self.file_list.rows}
        cuts, broken = {}, None
        for f in sup:
            cut, err, which = self._file_cut(f)
            cuts[id(f)] = cut
            if id(f) in rows:
                rows[id(f)].set_cut_error(which if err else "")
            if err and broken is None:
                broken = (f, err)
            if f["fmt"] == "frame":
                _at, ferr = self._file_frame(f)
                if id(f) in rows:
                    rows[id(f)].set_frame_error(bool(ferr))
                if ferr and broken is None:
                    broken = (f, ferr)
        sp = self.file_speed.currentData()
        # size limit: only for formats that can be aimed (not GIF, WAV, FLAC or images)
        fits = [f for f in sup if f["fmt"] in engine.FIT_FORMATS]
        chosen = [f for f in sup if f["fmt"]]
        self.cv_fit.set_available(bool(fits) or not chosen, t("fit_na_lossless"))
        fit_mb = self.cv_fit.value() if (fits or not chosen) else None
        plans = {}
        need_force = False
        if broken is None and self.cv_fit.is_bad() and (fits or not chosen):
            self.cv_btn.set_texts(t("fit_custom_bad"), "")
            self.cv_btn.setEnabled(False)
            return
        if broken is None and fit_mb:
            for f in fits:
                cut = cuts[id(f)]
                if not f["dur"]:
                    continue
                length = ((cut[1] if cut[1] is not None else f["dur"]) - cut[0]) if cut else f["dur"]
                args = (length / (sp or 1), fit_mb, f["fmt"] in engine.VIDEO_FORMATS, f["short"], f["fps"], f["fmt"])
                try:
                    plans[id(f)] = engine.plan_fit(*args)
                except KutuError as e:
                    if e.key == "err_fit_small":
                        need_force = True
                        if self.cv_force.isChecked():
                            try:
                                plans[id(f)] = dict(engine.plan_fit(*args, force=True), rough=True)
                                continue
                            except KutuError as e2:
                                broken = (f, e2.key)
                                break
                    broken = (f, e.key)
                    break
        self._show_force(self.cv_force, need_force)
        if broken:
            f, err = broken
            name = f["path"].name if len(f["path"].name) <= 36 else f["path"].name[:34] + "…"
            self.cv_btn.set_texts(t(err), name + ("  ·  " + t("fit_small_hint") if err == "err_fit_small" else ""))
            self.cv_btn.setEnabled(False)
            return
        busy = self._busy_state(*[self._cv_job_sig(f, cuts[id(f)], fit_mb if f["fmt"] in engine.FIT_FORMATS else None)
                                  for f in sup])
        if busy:  # this exact conversion is running or waiting: say so instead of offering it again
            self.cv_btn.set_texts(t("busy_now_cv" if busy == "running" else "busy_queued"),
                                  t("busy_now_sub" if busy == "running" else "busy_queued_sub"))
            self.cv_btn.setEnabled(False)
            return
        if len(sup) == 1:
            f = sup[0]
            fmt, kind = f["fmt"], f["kind"]
            cut = cuts[id(f)]
            name = f["path"].name
            name = name if len(name) <= 42 else name[:40] + "…"
            bits = [name]
            if cut:
                bits.append("✂ " + self._cut_label(cut, f["dur"]))
            if fmt == "frame":
                bits.append(t("cv_frame_when", at=engine.clock(self._file_frame(f)[0])))
            elif kind != "image" and sp != 1.0:
                bits.append(f"{sp:g}×")
            length = f["dur"]
            if cut and f["dur"]:
                length = (cut[1] if cut[1] is not None else f["dur"]) - cut[0]
            if fmt == "frame":
                main = t("cv_frame_go")
            elif fmt == "gif":
                w, fps = self.gif_width.currentData(), self.gif_fps.currentData()
                bits += [f"{w}px" if w else t("gif_original"), f"{fps} fps"]
                main = t("gif_make")
            else:
                same = f["path"].suffix.lower().lstrip(".") == fmt
                main = t("cv_cut_go", fmt=fmt.upper()) if (cut and same) else t("cv_go", fmt=fmt.upper())
                if fit_mb and fmt in engine.FIT_FORMATS:
                    if not cut and sp == 1.0 and (f["size"] or 0) <= engine.fit_limit(fit_mb):
                        bits.append(t("fit_already", mb=f"{fit_mb:g}"))
                    else:
                        bits.append(t("fit_btn", mb=f"{fit_mb:g}"))
                        plan = plans.get(id(f))
                        if plan and plan.get("h"):
                            bits.append(f"≈ {plan['h']}p")
                        if plan and plan.get("rough"):
                            bits.append(t("fit_rough"))
                elif length and fmt in engine.AUDIO_KBPS:
                    bits.append("≈ " + engine.fmt_size(engine.AUDIO_KBPS[fmt] * 1000 / 8 * length / (sp or 1)))
        else:
            counts: dict[str, int] = {}
            for f in sup:
                counts[f["fmt"]] = counts.get(f["fmt"], 0) + 1
            bits = [f"{n} → {t('cv_frame') if fmt == 'frame' else fmt.upper()}" for fmt, n in counts.items()]
            if sp != 1.0 and any(f["kind"] != "image" for f in sup):
                bits.append(f"{sp:g}×")
            main = t("cv_go_many", n=len(sup))
            n_cut = sum(1 for f in sup if cuts[id(f)])
            if n_cut:
                bits.append("✂ " + t("cv_n_cut_one" if n_cut == 1 else "cv_n_cut", n=n_cut))
            if fit_mb and fits:
                bits.append(t("fit_each", mb=f"{fit_mb:g}"))
        if fit_mb:
            free = sorted({f["fmt"].upper() for f in sup if f["fmt"] not in engine.FIT_FORMATS})
            if free and fits:
                bits.append(t("fit_not_for", fmts=", ".join(free)))
        if bad:
            bits.append(t("cv_skipped", n=bad))
        self.cv_btn.set_texts(main, "  ·  ".join(bits))
        self.cv_btn.setEnabled(True)

    def start_selected(self):
        sup = self._supported()
        if not sup:
            self.cv_status.flash("pick_file_first")
            return
        if any(not f["path"].exists() for f in sup):
            self.cv_status.flash("cv_gone")
            return
        if any(not f["fmt"] for f in sup):
            self.cv_status.flash("cv_pick_format" if len(sup) == 1 else "cv_need_fmt_short")
            return
        cuts = {}
        for f in sup:
            cut, err, _ = self._file_cut(f)
            if err:
                self.cv_status.flash(err)
                return
            cuts[id(f)] = cut
            if self._file_frame(f)[1]:
                self.cv_status.flash(self._file_frame(f)[1])
                return
        if self.starting and any(f["kind"] != "image" for f in sup):
            self.cv_status.flash("upd_checking")
            return
        if any(f["kind"] != "image" for f in sup) and "ffmpeg" in self.tools.missing():
            self.go(PAGE_SETUP)
            return
        batch = None
        if len(sup) > 1:
            self._batch_seq = getattr(self, "_batch_seq", 0) + 1
            batch = f"b{self._batch_seq}"
            self.batches[batch] = {"left": 0, "ok": 0, "failed": 0, "files": [], "fmts": {}}
        started = 0
        for f in sup:
            cut = cuts[id(f)]
            fit_mb = self.cv_fit.value() if f["fmt"] in engine.FIT_FORMATS else None
            force = bool(fit_mb) and self.cv_force.isVisible() and self.cv_force.isChecked()
            ok = self.start_gif(f, cut, batch) if f["fmt"] == "gif" else self.start_convert(f, batch, cut, fit_mb, force)
            if ok:
                started += 1
                if batch:
                    self.batches[batch]["left"] += 1
        if batch and not started:
            self.batches.pop(batch, None)
        if started:
            self._cv_cooldown = True
            self._cv_cool_sig = self._cv_sig()
            self.cv_btn.setEnabled(False)
            self.cv_btn.set_texts("✓  " + (self.t("dl_started") if started == 1 else
                                          self.t("cv_started_many", n=started)), "")
            sig = self._cv_cool_sig

            def done():
                if self._cv_cooldown and self._cv_cool_sig == sig:
                    self._cv_cooldown = False
                    self._update_cv_button()
            QTimer.singleShot(5000, done)

    def _cv_job_sig(self, f: dict, cut: Optional[tuple], fit_mb: Optional[float]) -> tuple:
        """Exactly the signature start_convert/start_gif give the job (so 'already running' can be shown)."""
        sp = self.file_speed.currentData()
        if f["fmt"] == "frame":
            return ("frame", os.path.normcase(self.outdir), str(f["path"]), self._file_frame(f)[0])
        if f["fmt"] == "gif":
            start, end = cut or (None, None)
            return ("gif", os.path.normcase(self.outdir), str(f["path"]), self.gif_width.currentData(), self.gif_fps.currentData(), start, end, sp)
        return ("cv", os.path.normcase(self.outdir), str(f["path"]), f["fmt"], sp if f["kind"] != "image" else 1.0, cut, fit_mb)

    def start_convert(self, f: dict, batch: Optional[str] = None, cut: Optional[tuple] = None,
                      fit_mb: Optional[float] = None, force: bool = False) -> bool:
        src, fmt, kind = f["path"], f["fmt"], f["kind"]
        out = engine.out_folder(Path(self.outdir), fmt)
        sp = self.file_speed.currentData() if kind != "image" else 1.0
        thumb = f.get("frame")  # made in the background when the file was added
        entry = dict(kind="convert", title=src.name, source=str(src), quality="", speed=sp, format=fmt)
        at = None
        if fmt == "frame":  # one PNG: no speed, the frame itself as the history picture
            at, sp = self._file_frame(f)[0], 1.0
            if f.get("frame_pv_for") == (str(src), round(at, 3)):  # the preview shows this very frame
                thumb = f["frame_pv"]
            entry.update(format="png", speed=1.0, quality=engine.clock(at))
        if cut:
            entry["cut"] = self._cut_label(cut, f["dur"])
        if fit_mb:
            entry["fit"] = fit_mb
        if batch:
            entry["batch"] = batch
        return self.run_job(self.cv_status,
                            lambda r: engine.convert_file(r, self.tools, src, fmt, out, sp, cut, fit_mb, force,
                                                          frame_at=at or 0.0),
                            entry, thumb, self._cv_job_sig(f, cut, fit_mb), warn_on=self.cv_btn)

    def start_gif(self, f: dict, cut: Optional[tuple], batch: Optional[str] = None) -> bool:
        if f["kind"] != "video":
            return False
        start, end = cut or (None, None)
        src, out = f["path"], engine.out_folder(Path(self.outdir), "gif")
        w, fps, sp = self.gif_width.currentData(), self.gif_fps.currentData(), self.file_speed.currentData()
        quality = " ".join(x for x in ((f"{w}px" if w else ""), f"{fps} fps") if x)
        entry = dict(kind="convert", title=src.name, source=str(src), quality=quality, speed=sp, format="gif")
        if cut:
            entry["cut"] = self._cut_label(cut, f["dur"])
        if batch:
            entry["batch"] = batch
        return self.run_job(self.cv_status, lambda r: engine.make_gif(r, self.tools, src, out, w, fps, start, end, sp),
                            entry, f.get("frame"),
                            self._cv_job_sig(f, cut, None), warn_on=self.cv_btn)

    def pick_outdir(self):
        d = QFileDialog.getExistingDirectory(self, self.t("pick_folder"), self.outdir)
        if d:
            self.outdir = os.path.normpath(d)
            self.settings.setValue("outdir", self.outdir)
            self.retranslate()

    # drag & drop: files go to the converter, links to the download page
    def dragEnterEvent(self, e):
        md = e.mimeData()
        if md.hasUrls() or md.hasText():
            e.acceptProposedAction()
            self.drop.set_hover(True)

    def dragLeaveEvent(self, e):
        self.drop.set_hover(False)

    def dropEvent(self, e):
        self.drop.set_hover(False)
        if self.stack.currentIndex() == PAGE_SETUP:
            return
        md = e.mimeData()
        urls = md.urls()
        if urls and urls[0].isLocalFile():
            self.go(PAGE_CONVERT)
            self.add_files([Path(u.toLocalFile()) for u in urls if u.isLocalFile()])
        else:
            text = urls[0].toString() if urls else md.text().strip()
            if engine.looks_like_url(text):
                self.open_download(self.seg.value, text)

    # ================================================================== jobs
    def run_job(self, panel: StatusPanel, fn, entry: dict, thumb: Optional[bytes], sig: tuple = (),
                warn_on: Optional[PrimaryButton] = None) -> bool:
        """Start now, or queue behind whatever is running. Every setting was captured in fn already.
        sig identifies 'the same job with the same settings'; an identical one already running or
        queued is refused instead of being done twice."""
        if self.upd_state == "installing":
            return False
        if sig and (sig == self.job_ctx.get("sig") and self.job or any(q.get("sig") == sig for q in self.queue)):
            if warn_on is not None:  # on the button you just pressed, where progress can't overwrite it
                warn_on.warn(self.t("dup_job_short"))
            else:
                panel.flash("dup_job")
            return False
        busy = bool(self.job) or self._hold()
        e = self.history.add(**entry, status="queued" if busy else "running")
        if thumb:
            small = jpeg_thumb(thumb)
            if small:
                self.history.save_thumb(e["id"], small)
        item = {"id": e["id"], "panel": panel, "fn": fn, "entry": entry, "sig": sig,
                "page": PAGE_DOWNLOAD if panel is self.dl_status else PAGE_CONVERT}
        if busy:
            self.queue.append(item)
            self._refresh_queue()
            self._refresh_history()
            return True
        self._start(item)
        return True

    def _start(self, item: dict):
        self.history.update(item["id"], status="running")
        panel = item["panel"]
        self.job_ctx = {"id": item["id"], "panel": panel, "log": deque(maxlen=3000), "files": [], "entry": item["entry"],
                        "sig": item.get("sig"), "page": item["page"]}
        self.job = JobThread(item["fn"])
        self.job.progress.connect(self._on_progress)
        self.job.log.connect(self._on_log)
        self.job.finished_ok.connect(self._on_done)
        self.job.failed.connect(self._on_failed)
        self.job.cancelled.connect(self._on_cancelled)
        self.job.finished.connect(self._on_job_end)
        self._set_busy(True)
        self._panel_files.pop(panel, None)
        panel.start()
        self.job.start()
        self._refresh_queue()
        self._refresh_history()

    def _refresh_queue(self):
        self.clear_btn.setEnabled(not (self.job or self.queue))
        for p in (self.dl_status, self.cv_status):
            p.set_queue(len(self.queue))
        self._update_activity()
        self._update_dl_button()  # 'Downloading this one…' / 'In the queue' come and go with the jobs
        self._update_cv_button()

    def unqueue(self, e: dict):
        for q in self.queue:
            if q["id"] == e["id"]:
                self._batch_step(q["entry"], None)
        self.queue = [q for q in self.queue if q["id"] != e["id"]]
        self.history.update(e["id"], status="cancelled")
        self._resume_waiting_update()
        self._refresh_queue()
        self._refresh_history()
        QTimer.singleShot(0, self._drop_focus_after_remove)

    def _history_warning(self):
        self.toasts.push(False, self.t("history_delete_failed"), self.t("try_again_moment"), "",
                         self.t("close"), lambda: None, self.stack.currentIndex())

    def forget_entry(self, e: dict):
        if e.get("status") == "running":
            return
        if e.get("status") == "queued":
            return self.unqueue(e)
        if not self.history.remove(e["id"]):
            self._history_warning()
        self._refresh_history()
        QTimer.singleShot(0, self._drop_focus_after_remove)

    def _drop_focus_after_remove(self):
        """The entry you had selected is gone: select nothing (arrows start again from the top row)."""
        for lst in self._history_lists():
            if lst.selected_id and not any(r.e["id"] == lst.selected_id for r in lst.rows):
                lst.select(None)
        fw = QApplication.focusWidget()
        if fw is None or fw is self.logo or any(l.isAncestorOf(fw) for l in self._history_lists()):
            self._clear_home_focus()

    def _set_busy(self, busy: bool):
        # downloads/conversions stay clickable while busy: they just join the queue
        self.clear_btn.setEnabled(not (busy or self.queue))
        for w in (self.update_btn, self.set_update_btn):  # a check already running can't be started again
            w.setEnabled(not (busy or self.bg_updating))
        self._render_helpers()

    def cancel_job(self):
        if self.job:
            self.job.runner.cancel()

    def _on_log(self, line: str):
        line = _redact_urls(line)
        self.job_ctx["log"].append(line)
        self.job_ctx["panel"].append(line)

    # ---------------------------------------------------------------- results you weren't looking at
    def _batch_step(self, entry: dict, ok) -> Optional[dict]:
        """Several files converted with one click: count them so they end in one card, not ten."""
        b = self.batches.get(entry.get("batch") or "")
        if b is None:
            return None
        b["left"] -= 1
        if ok is True:
            b["ok"] += 1
            b["fmts"][entry.get("format")] = b["fmts"].get(entry.get("format"), 0) + 1
        elif ok is False:
            b["failed"] += 1
        if b["left"] <= 0:
            self.batches.pop(entry["batch"], None)
        return b

    def _batch_toast(self, ctx: dict, b: dict):
        if b["left"] > 0 or not (b["ok"] or b["failed"]):
            return
        if not self.isVisible() or self.isMinimized() or self.stack.currentIndex() == ctx["page"]:
            return
        page, files = ctx["page"], list(b["files"])
        if b["ok"]:
            text = (self.t("batch_all", n=b["ok"]) if not b["failed"]
                    else self.t("batch_some", ok=b["ok"], n=b["ok"] + b["failed"]))
            meta = "  ·  ".join(f"{f.upper()} ×{n}" if n > 1 else f.upper() for f, n in b["fmts"].items())
            self.toasts.push(True, self.t("toast_cv_done"), text, meta, self.t("show_folder"),
                             lambda: self.show_file(files), page)
        else:
            self.toasts.push(False, self.t("toast_cv_failed"), self.t("batch_failed_one" if b["failed"] == 1 else "batch_failed", n=b["failed"]), "",
                             self.t("toast_see"), lambda: self.go(page), page)

    def _result_elsewhere(self, ctx: dict, ok: bool, text: str):
        here = self.isVisible() and not self.isMinimized() and self.stack.currentIndex() == ctx["page"]
        b = ctx.get("batch_state")
        if here:
            return
        self.unseen.setdefault(ctx["page"], set()).add(ctx["id"])
        if b is not None:  # part of a multi-file convert: one card when the last one ends
            self._batch_toast(ctx, b)
            return
        if self.isVisible() and not self.isMinimized():
            kind = ctx["entry"].get("kind")
            title = self.t(("toast_dl_done" if kind in ("video", "audio") else "toast_cv_done") if ok
                           else ("toast_dl_failed" if kind in ("video", "audio") else "toast_cv_failed"))
            files, page = list(ctx["files"]), ctx["page"]
            act = (lambda: self.show_file(files)) if ok else (lambda: self.go(page))
            self.toasts.push(ok, title, text, self._job_meta(ctx["entry"], files),
                             self.t("show_folder") if ok else self.t("toast_see"), act, page)

    @staticmethod
    def _job_meta(entry: dict, files: list) -> str:
        """'MP4 · 1080p · 1×' so two cards with the same title can be told apart."""
        bits = [(entry.get("format") or "").upper()]
        tags = engine.name_tags(files[0]) if files else []
        tags = [x for x in tags if not re.fullmatch(r"[\d.]+x", x) and not re.fullmatch(r"\d+[hm].*-(?:.*s|end)", x)]
        tags = tags or [entry.get("quality") or ""]
        bits += [x for x in tags if x and x != "best"]
        if entry.get("cut"):
            bits.append("✂ " + entry["cut"])
        bits.append(f"{entry.get('speed') or 1:g}×")
        return "  ·  ".join(b for b in bits if b)

    @safe
    def _update_activity(self):
        """Top-bar pill: what's running, while you're on a different page."""
        if not hasattr(self, "activity"):
            return
        page = self.job_ctx.get("page")
        show = bool(self.job) and self.stack.currentIndex() != page
        if show:
            key, pct = self.job_ctx.get("last", ("st_starting", None))
            txt = self.t(key) + (f"  {pct:.0f}%" if pct else "")
            if self.queue:
                txt += "  ·  " + self.t("queue_n", n=len(self.queue))
            self.activity.update_state(page == PAGE_DOWNLOAD, txt, pct)
            self.activity.setToolTip(self.job_ctx.get("entry", {}).get("title") or "")
        self.activity.setVisible(show)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if hasattr(self, "toasts"):
            self.toasts.reposition()

    def _on_progress(self, pct, key: str):
        extra = ""
        if "|" in key:
            key, extra = key.split("|", 1)
        self.job_ctx["panel"].set(key, pct, extra)
        self.job_ctx["last"] = (key, pct)
        self._update_activity()
        self._update_tray_tip(key, pct)

    def _on_done(self, files: list):
        ctx = self.job_ctx
        ctx["files"] = files
        self._panel_files[ctx["panel"]] = list(files)
        upd = {"status": "ok", "files": files}
        if files and ctx["entry"].get("title") == ctx["entry"].get("source") and ctx["entry"]["kind"] != "convert":
            upd["title"] = Path(files[0]).stem.split(" [")[0]  # we never got the title from the preview
        if files and ctx["entry"].get("orig_title"):
            upd["title"] = Path(files[0]).stem  # the custom name as saved, " (2)" included
        if self.job and self.job.runner.subs_missing:  # the video is fine, the subtitles didn't come
            self.toasts.push(False, self.t("subs_missing_title"), self.t("subs_missing"), "", self.t("close"),
                             lambda: None, ctx["page"], seconds=10)
        skipped = int(self.job.runner.warnings[0]) if self.job and self.job.runner.warnings else 0
        if skipped:
            upd["skipped"] = skipped
        res = [x for x in engine.name_tags(files[0]) if x.endswith("p") or x in ("4K", "8K")] if files else []
        if files and not res and self.job and self.job.runner.resolution:
            res = [self.job.runner.resolution]  # custom names have no [1080p] tag to read it from
        if res and ctx["entry"].get("kind") == "video":
            upd["quality"] = res[0]  # 'Best' becomes what you actually got
            ctx["entry"]["quality"] = res[0]
        self.history.update(ctx["id"], **upd)
        ctx["batch_state"] = self._batch_step(ctx["entry"], True)
        if ctx["batch_state"] is not None:
            ctx["batch_state"]["files"] += files
        b = ctx["batch_state"]
        if b is None:
            self._notify("tray_done", Path(files[0]).name if files else "")
        elif b["left"] <= 0:  # one tray message for the whole batch
            self._notify("tray_done", self.t("batch_all", n=b["ok"]))
        if skipped:
            ctx["panel"].set("done_partial", 100, f"{len(files)}|{skipped}")
        elif len(files) == 1:
            ctx["panel"].set("done_one", 100, Path(files[0]).name)
        else:
            ctx["panel"].set("done_many", 100, str(len(files)))
        ctx["panel"].show_btn.show()
        if files and (b is None or b["left"] <= 0) and ctx["entry"].get("kind") in ("video", "audio"):
            self._celebrate(ctx["panel"])
        if ctx["page"] == PAGE_DOWNLOAD and ctx.get("sig"):
            self.done_sigs[ctx["sig"]] = ctx["id"]
            self._update_dl_button()
        self._result_elsewhere(ctx, True, Path(files[0]).name if len(files) == 1 else self.t("done_many", n=len(files)))

    def _celebrate(self, panel):
        """A few bits of confetti from the "Done!" line. Only when you can see it, once per download or batch,
        and never when Windows' animation effects are turned off."""
        if not (self.isVisible() and not self.isMinimized() and self.isActiveWindow() and panel.isVisible()):
            return
        if not animations_on():
            return
        self._confetti = Confetti(self, QRect(panel.mapTo(self, QPoint(0, 0)), panel.size()))

    def _on_failed(self, key: str, detail: str):
        ctx = self.job_ctx
        if detail:
            detail = _redact_urls(detail)
            ctx["log"].append("\n" + detail)
            ctx["panel"].append("\n" + detail)
        self.history.update(ctx["id"], status="failed", error=key)
        ctx["batch_state"] = self._batch_step(ctx["entry"], False)
        ctx["panel"].set(key, 0, error=True)
        if key == "err_bot":
            ctx["panel"].set("st_limited", 0, error=True)
            ctx["panel"].set_help("help_bot")
        ctx["panel"].pulse()  # real failures pulse too, but their message stays
        self._notify("tray_failed", ctx["entry"].get("title") or "")
        if key == "err_generic":
            ctx["panel"].details_btn.setChecked(True)
        self._result_elsewhere(ctx, False, f"{ctx['entry'].get('title') or ''}: {self.t(key)}")

    def _on_cancelled(self):
        self.history.update(self.job_ctx["id"], status="cancelled")
        b = self._batch_step(self.job_ctx["entry"], None)
        if b is not None:
            self._batch_toast(self.job_ctx, b)
        self.job_ctx["panel"].set_temporary("cancelled", 5)

    def _on_job_end(self):
        ctx = self.job_ctx
        try:
            self.history.log_path(ctx["id"]).write_text("\n".join([f"Kutu {__version__}", *ctx["log"]]), encoding="utf-8")
        except OSError:
            pass
        ctx["panel"].finish()
        self.job = None
        self._set_busy(False)
        self._kick_queue()
        self._resume_waiting_update()
        self._refresh_queue()
        self._refresh_history()
        self._update_tray_tip()
        self._update_activity()

    # ================================================================== history
    @safe
    def _refresh_history(self):
        if hasattr(self, "hlist"):
            self.hlist.rebuild(self.history.entries, self.t, self.history.thumb_path, key=self._list_key())
            self.clear_btn.setVisible(bool(self.history.entries))  # nothing to clear: no Clear
        for page in getattr(self, "sessions", {}):
            self._refresh_session(page)

    def _refresh_session(self, page: int):
        sess = self.sessions[page]
        kinds = ("video", "audio") if page == PAGE_DOWNLOAD else ("convert",)
        since = time.time() - RECENT_MINUTES * 60
        # no count limit: the 15 minutes are the limit (a cap of 6 used to hide finished jobs)
        entries = [e for e in self.history.entries if e.get("kind") in kinds and
                   (e.get("status") in ("running", "queued") or e.get("time", 0) >= since)]
        sess["box"].setVisible(bool(entries))
        sess["label"].setText(self.t("this_session"))
        if entries:
            sess["list"].rebuild(entries, self.t, self.history.thumb_path, fit=True, limit=len(entries),
                                 key=(self._list_key(), tuple(e["id"] for e in entries)))

    def _list_key(self) -> tuple:
        """History lists only rebuild when something changed: an entry, the language, or the minute
        ('Just now' / '5 min ago' labels age)."""
        return (self.history.version, self.t.lang, int(time.time() // 60))

    def clear_history(self):
        if self.job or self.queue:
            return
        if QMessageBox.question(self, "Kutu", self.t("clear_confirm")) == QMessageBox.Yes:
            if self.job or self.queue:
                return
            if not self.history.clear():
                self._history_warning()
            self._refresh_history()

    def show_log(self, e: dict):
        p = self.history.log_path(e["id"])
        text = p.read_text(encoding="utf-8", errors="replace") if p.exists() else self.t("no_log")
        LogDialog(self, self.t, _redact_urls(e.get("title") or ""), _redact_urls(text)).exec()

    def show_file(self, files: list):
        target = next((f for f in files if Path(f).exists()), None)
        if target and engine.IS_WIN:
            subprocess.Popen(["explorer", "/select,", os.path.normpath(target)])
            return
        folder = str(Path(target).parent) if target else self.outdir
        Path(folder).mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(folder))

    # ================================================================== helpers: setup + updates
    def _refresh_setup_rows(self):
        t = self.t
        found = {"yt-dlp": bool(self.tools.ytdlp), "ffmpeg": bool(self.tools.ffmpeg and self.tools.ffprobe),
                 "deno": bool(self.tools.deno or self.tools.node)}
        for key, (desc, state) in self.setup_rows.items():
            desc.setText(t({"yt-dlp": "setup_ytdlp", "ffmpeg": "setup_ffmpeg", "deno": "setup_deno"}[key]))
            self._render_setup_state(key, found[key])
        need = self._setup_needed()
        self.setup_btn.setText(t("setup_btn", mb=sum(APPROX_MB[n] for n in need)))
        self.setup_btn.setVisible(Tools.can_install() and bool(need))
        if not Tools.can_install():
            self.setup_status.setText(t("setup_manual"))
        elif self.setup_bar.isHidden() and not self.setup_status.property("error"):
            self.setup_status.setText(t("helper_deferred") if self.tools.deferred else "")

    def _render_setup_state(self, key: str, found: bool):
        """Each helper says where it is: Not installed (grey, not an error), Downloading… 42%,
        Downloaded ✓ (or Found ✓ if it was there)."""
        live = getattr(self, "_setup_live", {}).get(key)
        state = self.setup_rows[key][1]
        status = self._helper_state(key)
        if status in ("deferred", "unknown"):
            text, phase = self.t("hs_" + status), ""
        elif live == "done" and found:
            text, phase = self.t("setup_row_done"), "ok"
        elif live is not None and live != "done":
            text, phase = self.t("setup_row_now", p=int(live)), "now"
        elif status == "broken":
            text, phase = self.t("hs_broken"), ""
        elif found:
            text, phase = self.t("setup_found"), "ok"
        else:
            text, phase = self.t("setup_missing"), ""
        state.setText(text)
        state.setProperty("ok", phase == "ok")
        state.setProperty("now", phase == "now")
        repolish(state)

    def _setup_needed(self) -> list[str]:
        need = self.tools.missing() + self.tools.missing_optional()
        return [key for key in need if key != "ffmpeg" or not self.tools.deferred]

    def run_setup(self):
        if self._maintenance_busy():
            return
        need = self._setup_needed()
        if not need:
            self.go(PAGE_HOME)
            return
        self._setup_live = {}
        self.back_btn.setEnabled(False)
        self.setup_btn.setEnabled(False)
        self.setup_bar.show()
        self._render_helpers()
        self.setup_status.setProperty("error", False)
        repolish(self.setup_status)
        self._spawn(lambda: self.tools.install(need, lambda n, p: self.setup_prog.emit(n, p)),
                    lambda _: self._setup_done(), self._setup_failed)

    def _on_setup_prog(self, name: str, pct):
        self._setup_live = getattr(self, "_setup_live", {})
        self._setup_live[name] = "done" if pct == "done" else (pct or 0)
        self.tools.helpers[name].activity = "" if pct == "done" else "updating"
        self._render_setup_state(name, pct == "done")
        if pct == "done":
            return
        self.setup_status.setText(self.t("setup_downloading", name={"ffmpeg": "FFmpeg", "deno": "Deno"}.get(name, name)))
        if pct is None:
            self.setup_bar.setRange(0, 0)
        else:
            self.setup_bar.setRange(0, 100)
            self.setup_bar.setValue(int(pct))

    def _setup_done(self):
        self.back_btn.setEnabled(True)
        self.tools.refresh()
        self.upd_text = ("helpers_ok", "")
        self._render_upd()
        self.setup_bar.hide()
        self._render_helpers()
        self.setup_status.setText("")
        self._refresh_setup_rows()
        if not self.tools.missing():
            self.settings.setValue("last_full_update", time.time())
            self.last_check = time.time()
            self._detect_gpu()
            self.go(PAGE_HOME)

    def _setup_failed(self, e: BaseException):
        for helper in self.tools.helpers.values():
            helper.activity = ""
        self.back_btn.setEnabled(True)
        self._setup_live = {k: v for k, v in getattr(self, "_setup_live", {}).items() if v == "done"}
        self.tools.refresh()
        self.setup_bar.hide()
        self._render_upd()
        self._refresh_setup_rows()
        self.setup_btn.setText(self.t("setup_retry"))
        from .tools import ChecksumError
        if isinstance(e, ActivationDeferred):
            self.setup_status.setProperty("error", False)
            repolish(self.setup_status)
            self.setup_status.setText(self.t("helper_deferred"))
            return
        if isinstance(e, ChecksumError):
            msg = self.t("setup_checksum")
        elif is_offline(e):  # "<urlopen error [Errno 11001] getaddrinfo failed>" means nothing to most people
            msg = self.t("err_network")
        else:
            msg = self.t("setup_failed", err=str(e)[:300])
        self.setup_status.setText(msg)
        self.setup_status.setProperty("error", True)
        repolish(self.setup_status)

    def _hold(self) -> bool:
        """Jobs wait for yt-dlp's update and for the GPU check (or the first one would run on the CPU)."""
        return self.starting or self.updating or (not self.gpu_checked and bool(self.tools.ffmpeg))

    def _kick_queue(self):
        if self.queue and not self.job and not self._hold():
            self._start(self.queue.pop(0))
            self._refresh_queue()
            self._refresh_history()

    def _periodic_update(self):
        if time.time() - self.last_check > 6 * 3600 and not (self.job or self.queue or self.tools.missing()):
            self.check_updates()
        if time.time() - self.last_app_check > 6 * 3600:
            self.check_app_update()

    # ---------------------------------------------------------------- Kutu's own updates
    def _build_update_bar(self) -> QWidget:
        """A slim line under the logo while a newer Kutu exists. No popup, no "later": it just stays."""
        self.release = None
        self.upd_state = ""  # available | waiting | downloading | installing | failed
        self._upd_pct = 0.0
        self.last_app_check = 0.0
        bar = QFrame()
        bar.setObjectName("updBar")
        bar.setFixedHeight(42)  # same height whether or not the button shows: the page doesn't jump
        h = QHBoxLayout(bar)
        h.setContentsMargins(12, 7, 8, 7)
        h.setSpacing(10)
        dot = QLabel("●")
        dot.setObjectName("updDot")
        self.upd_label = QLabel()
        self.upd_label.setObjectName("updText")
        self.upd_notes = QPushButton()
        self.upd_notes.setObjectName("link")
        self.upd_notes.setCursor(Qt.PointingHandCursor)
        self.upd_notes.setFocusPolicy(Qt.NoFocus)
        self.upd_notes.clicked.connect(lambda: self.release and QDesktopServices.openUrl(QUrl(self.release.page)))
        self.upd_go = QPushButton()
        self.upd_go.setObjectName("updGo")
        self.upd_go.setCursor(Qt.PointingHandCursor)
        self.upd_go.setFocusPolicy(Qt.NoFocus)
        self.upd_go.clicked.connect(self.update_app)
        for w in (dot, self.upd_label, self.upd_notes):
            h.addWidget(w)
        h.addSpacing(4)
        h.addWidget(self.upd_go)
        wrap = QWidget()  # left-aligned under the logo, only as wide as it needs
        wl = QHBoxLayout(wrap)
        wl.setContentsMargins(0, 0, 0, 0)
        wl.addWidget(bar)
        wl.addStretch(1)
        wrap.hide()
        self.upd_wrap = wrap
        return wrap

    def _restore_notice(self):
        value = self.settings.value("available_version", "", type=str)
        parsed = updater.parse_version(value) if len(value) <= 32 else None
        if parsed and parsed > updater.parse_version(__version__):
            version = ".".join(map(str, parsed))
            self._cached_release = True
            self.release = updater.Release(version, REPO_URL + "/releases/tag/v" + version)
            self.upd_state = "available"
            self._render_update_bar()
        else:
            self.settings.remove("available_version")

    def check_app_update(self):
        if self._app_checking or self.upd_state in ("downloading", "installing", "waiting"):
            return
        self.last_app_check = time.time()
        self._app_checking = True
        self._app_result = ""
        self._render_helpers()
        self._spawn(updater.check_release, self._release_checked,
                    lambda _: self._release_checked((False, None)))

    def _release_checked(self, result):
        ok, rel = result
        self._app_checking = False
        self._app_result = ""
        if self._manual_check:
            if not ok:
                self._app_result = "hs_app_failed"
            elif not rel:
                self._app_result = "hs_app_current"
        self._manual_check = False
        if ok:
            self._on_release(rel)
        # A failed refresh changes neither a cached notice nor a release
        # already confirmed by GitHub in this session.
        self._render_helpers()

    def _on_release(self, rel):
        self._cached_release = False
        self.release = rel
        if rel:
            self.settings.setValue("available_version", rel.version)
            self.upd_state = "available"
        else:
            self.settings.remove("available_version")
            self.upd_state = ""
        self._render_update_bar()

    @safe
    def _render_update_bar(self):
        t, rel, st = self.t, self.release, self.upd_state
        self.upd_wrap.setVisible(bool(rel))
        if not rel:
            return
        self.upd_notes.setText(t("upd_notes"))
        self.upd_notes.setVisible(st in ("available", "waiting", "failed"))
        self.upd_go.setVisible(st in ("available", "failed", "waiting"))
        self.upd_go.setEnabled(st != "waiting" and not self._app_checking and not self.starting
                               and not self.bg_updating and self.setup_bar.isHidden())
        busy = self.bg_updating or not self.setup_bar.isHidden()
        reason = t("upd_helpers_busy") if busy else ""
        self.upd_go.setToolTip(reason)
        self.upd_go.setAccessibleDescription(reason)
        self.upd_label.setToolTip(reason)
        if self._cached_release:
            self.upd_label.setText(t("upd_app_available", v=rel.version))
            self.upd_go.setText(t("hs_checking") if self._app_checking else t("setup_retry"))
            return
        if st == "waiting":
            self.upd_label.setText(t("upd_app_waiting", v=rel.version))
            self.upd_go.setText(t("upd_app_go"))
        elif st == "downloading":
            self.upd_label.setText(t("upd_app_downloading", p=int(self._upd_pct)))
        elif st == "installing":
            self.upd_label.setText(t("upd_app_installing"))
        elif st == "failed":
            self.upd_label.setText(t("upd_app_failed"))
            self.upd_go.setText(t("setup_retry"))
        else:
            self.upd_label.setText(t("upd_app_available", v=rel.version))
            self.upd_go.setText(t("upd_app_go") if self._can_self_update() else t("upd_app_get"))

    def _can_self_update(self) -> bool:
        return bool(self.release and self.release.can_install and updater.installed_copy())

    def update_app(self):
        if (self._app_checking or self.starting or self.bg_updating or not self.setup_bar.isHidden()
                or self.upd_state in ("downloading", "installing", "waiting")):
            return
        if self._cached_release:
            self.check_app_update()
            return
        rel = self.release
        if not rel:
            return
        if not self._can_self_update():  # running from source or a copied folder: the page has the download
            QDesktopServices.openUrl(QUrl(rel.page))
            return
        if self.job or self.queue:  # never mid-download: it starts by itself once the work is done
            self.upd_state = "waiting"
            self._render_update_bar()
            return
        self.upd_state, self._upd_pct = "downloading", 0
        self._render_helpers()

        def work():
            path = updater.download_installer(rel, lambda p: self.upd_progress.emit(p or 0))
            return path
        self._spawn(work, self._on_installer_ready, self._on_update_failed)

    def _on_upd_progress(self, pct: float):
        if self.upd_state == "downloading" and int(pct) != int(self._upd_pct):
            self._upd_pct = pct
            self._render_update_bar()

    def _on_update_failed(self, e):
        log_error("app update", (type(e), e, e.__traceback__))
        self.upd_state = "failed"
        self._render_helpers()

    def _on_installer_ready(self, path):
        if self.job or self.queue:  # someone started something during the download: wait for it
            self._upd_path = path
            self.upd_state = "waiting"
            self._render_update_bar()
            return
        self.upd_state = "installing"
        self._render_update_bar()
        try:
            updater.run_installer(path)
        except OSError as e:
            self._on_update_failed(e)
            return
        self.settings.setValue("updated_from", __version__)
        QTimer.singleShot(600, self._quit_for_update)  # a moment to show "Installing…"

    def _quit_for_update(self):
        self._quitting = self._ending = True  # no tray, no "are you sure": the installer reopens Kutu
        self.close()

    def _resume_waiting_update(self):
        if self.upd_state != "waiting" or self.job or self.queue:
            return
        path = getattr(self, "_upd_path", None)
        if path and Path(path).exists():
            self._on_installer_ready(path)
        else:
            self.upd_state = "available"
            self.update_app()

    def _greet_after_update(self):
        """One quiet notice after an update, then never again for that version."""
        if self.upd_state == "installing":  # an update started this very second: the note is for the next Kutu
            return
        before = self.settings.value("updated_from", "")
        if before:  # the installer it downloaded (~32 MB) has done its job
            import shutil
            from .tools import data_dir
            shutil.rmtree(data_dir() / "updates", ignore_errors=True)
        if before and before != __version__:
            self.settings.remove("updated_from")
            notes = f"{REPO_URL}/releases/tag/v{__version__}"
            self.toasts.push(True, self.t("upd_app_done", v=__version__), "", "", self.t("upd_notes"),
                             lambda: QDesktopServices.openUrl(QUrl(notes)),
                             seconds=20, folder=False)  # once per update: time to read it; it opens a page
        elif before:
            self.settings.remove("updated_from")

    def check_updates(self, force_full: bool = False, *, only=None):
        if self._maintenance_busy() or self.updating:
            return
        self.last_check = time.time()
        last = self.settings.value("last_full_update", 0, type=float)
        full = force_full or time.time() - last > FULL_UPDATE_EVERY
        install_deno = only is None and Tools.can_install() and bool(self.tools.missing_optional())
        self._checked_helpers = set()
        self.updating = self.bg_updating = True
        self._set_busy(bool(self.job))
        self.upd_text = ("upd_checking", "")
        self._render_upd()

        def work():
            failures = []
            if install_deno:
                self.upd_msg.emit("setup_downloading", "Deno")
                try:
                    self.tools.install(["deno"], lambda n, p: None)
                except Exception:
                    failures.append("Deno")
            # FFmpeg activation is startup-only. Never switch binaries under a running preview.
            options = {"only": only} if only else {}
            failed = self.tools.update(full, self.upd_msg.emit,
                                       lambda: self.upd_msg.emit("_ready", ""), **options)
            return full and not only, failures + (failed or [])

        self._spawn(work, self._upd_done, self._upd_failed)

    def _on_upd_msg(self, key: str, detail: str):
        # Native self-updaters report the outcome only after the command exits.
        # Show Updating only when we know a download or installation has begun.
        activities = {"upd_ytdlp": ("yt-dlp", "checking"), "_deno": ("deno", "checking"),
                      "setup_downloading": ("deno", "updating"), "_ffcheck": ("ffmpeg", "checking"),
                      "upd_ffmpeg": ("ffmpeg", "updating")}
        if key in activities or key == "_ready" or key.endswith(("_done", "_staged")):
            for helper in self.tools.helpers.values():
                helper.activity = ""
            if key in activities:
                name, activity = activities[key]
                self._checked_helpers.add(name)
                self.tools.helpers[name].activity = activity
            if key == "upd_ffmpeg_staged":
                self.tools.helpers["ffmpeg"].staged = detail
            self._render_helpers()
        if key in ("_deno", "_ffcheck"):
            self.upd_text = ("upd_checking", "")
            self._render_upd()
            return
        if key == "_ready":  # yt-dlp is done: let downloads go while FFmpeg (if any) keeps downloading
            self.updating = False
            self.tools.refresh()
            self._kick_queue()
            return
        self.upd_text = (key, detail)
        self._render_upd()

    def _render_upd(self):
        self._render_helpers()
        key, d = self.upd_text
        if self.tools.deferred and key in ("helpers_ok", "helpers_missing", "hs_broken"):
            key = "helper_deferred"
        if key == "helpers_ok":
            failed = [HELPERS[k] for k, h in self.tools.helpers.items() if h.failed]
            if failed:
                key, d = "upd_failed", ", ".join(failed)
            elif self.tools.helpers["ffmpeg"].staged and not self.tools.missing():
                key, d = "upd_ffmpeg_staged", self.tools.helpers["ffmpeg"].staged
        if key == "helpers_ok" and any(self._helper_state(k) == "broken" for k in HELPERS):
            key = "hs_broken"
        if key == "helpers_ok" and (self.tools.missing() or self.tools.missing_optional()):
            key = "helpers_missing"  # nothing is up to date before anything is installed
        if key == "setup_downloading":
            text = self.t(key, name=d)
        else:
            text = self.t(key, v=d) if "{v}" in self.t(key) else self.t(key)
        if key == "helpers_ok" and self.tools.unconfirmed:
            names = {"ffmpeg": "FFmpeg", "deno": "Deno", "yt-dlp": "yt-dlp"}
            pending = ", ".join(names[n] for n in sorted(self.tools.unconfirmed))
            key, text = "helper_unconfirmed", self.t("helper_unconfirmed", names=pending)
        if key == "upd_failed" and d:
            text = self.t("helper_issue", names=d)
        dot = {"helpers_ok": "#5FD49A", "upd_failed": "#FF6B6B", "helpers_missing": "#FF6B6B"}.get(key, "#FFB24A")
        self.tools_label.setText(f'<span style="color:{dot}">●</span>&nbsp;&nbsp;{text}')

    def _upd_done(self, result):
        full, failures = result
        for name, helper in self.tools.helpers.items():
            if name in self._checked_helpers or HELPERS[name] in failures:
                helper.failed = HELPERS[name] in failures
        if failures:
            self._after_update()
            self.upd_text = ("upd_failed", ", ".join(failures))
            self._render_upd()
            return
        if full and not self.tools.deferred and not self.tools.unconfirmed:
            self.settings.setValue("last_full_update", time.time())
        self._after_update()
        if self.upd_text[0] in ("upd_checking", "upd_ytdlp", "setup_downloading") or any(
                h.failed or h.staged for h in self.tools.helpers.values()):
            self.upd_text = ("helpers_ok", "")
        self._render_upd()

    def _upd_failed(self, e: BaseException):
        self._after_update()
        self.upd_text = ("upd_failed", "")
        self._render_upd()

    def _after_update(self):
        for helper in self.tools.helpers.values():
            helper.activity = ""
        self.updating = self.bg_updating = False
        self.tools.refresh()
        self._set_busy(bool(self.job))
        self._refresh_setup_rows()
        if not self.gpu_checked:
            self._detect_gpu()
        self._kick_queue()

    # ================================================================== plumbing
    def _spawn(self, fn: Callable, ok: Callable = lambda r: None, err: Callable = lambda e: None):
        t = Task(fn)
        t.ok.connect(ok)
        t.err.connect(err)
        t.finished.connect(lambda: self._tasks.discard(t))
        self._tasks.add(t)
        t.start()

    def closeEvent(self, e):
        if not self._quitting and self.tray and self.settings.value("tray", True, type=bool):
            e.ignore()
            self.hide()  # stays one click away in the notification area; jobs keep running
            if not self.settings.value("tray_told", False, type=bool):
                self.tray.showMessage(self.t("tray_still_title"), self.t("tray_still"), self.windowIcon(), 6000)
                self.settings.setValue("tray_told", True)
            return
        if (self.job or self.queue) and not getattr(self, "_ending", False) and not self._confirm_quit():
            e.ignore()
            self._quitting = False
            return
        self._quitting = True
        self.fetch_timer.stop()
        self._kill_info()
        for q in self.queue:
            self.history.update(q["id"], status="cancelled")
        self.queue = []
        if self.job:
            self.job.runner.cancel()
            self.job.wait(3000)
        if self.tray:
            self.tray.hide()
        super().closeEvent(e)
        # background helpers (thumbnail fetch, file probing, an update download) get a moment to finish;
        # a thread still running when Qt shuts down crashes the exit, so after that we just leave
        deadline = time.monotonic() + 1.5
        for t in list(self._tasks):
            t.wait(max(0, int((deadline - time.monotonic()) * 1000)))
        if any(t.isRunning() for t in self._tasks):
            self.history.save()
            os._exit(0)
        QApplication.quit()

    def _confirm_quit(self) -> bool:
        """Quitting would cancel work in progress: ask, don't assume."""
        what = "quit_busy_dl" if self.job_ctx.get("page") == PAGE_DOWNLOAD else "quit_busy_cv"
        text = self.t(what)
        if self.queue:
            text += " " + self.t("quit_busy_queue", n=len(self.queue))
        text += "\n\n" + self.t("quit_busy_cancel_many" if self.queue else "quit_busy_cancel")
        box = _QMB(self)
        box.setWindowTitle("Kutu")
        box.setIcon(_QMB.Question)
        box.setText(text)
        keep = box.addButton(self.t("quit_keep"), _QMB.RejectRole)
        quit_btn = box.addButton(self.t("quit_anyway"), _QMB.DestructiveRole)
        keep.setObjectName("primarySmall")  # the safe choice is the obvious one
        quit_btn.setObjectName("danger")
        for b in (keep, quit_btn):
            repolish(b)
        box.setDefaultButton(keep)
        box.exec()
        return box.clickedButton() is not keep

    # ================================================================== tray
    def setup_tray(self):
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray = QSystemTrayIcon(self.windowIcon(), self)
        self.tray.setToolTip("Kutu")
        self.tray.activated.connect(self._on_tray)
        self._build_tray_menu()
        self.tray.show()

    def _build_tray_menu(self):
        m = QMenu(self)
        m.addAction(self.t("tray_open"), self.show_window)
        m.addSeparator()
        m.addAction(self.t("tray_quit"), self.quit_app)
        old = self.tray.contextMenu()
        self.tray.setContextMenu(m)
        if old:
            old.deleteLater()

    def _on_tray(self, reason):
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.show_window()

    def show_window(self):
        self.setWindowState((self.windowState() & ~Qt.WindowMinimized) | Qt.WindowActive)
        self.show()
        self.raise_()
        self.activateWindow()

    def quit_app(self):
        self._quitting = True
        self.close()

    def _session_ending(self, *_):
        """Windows is shutting down or logging off. Qt asks every window to close first; one that hides to
        the tray instead would make Windows say "Kutu is preventing shutdown"."""
        self._quitting = self._ending = True

    def _notify(self, key: str, text: str):
        """Out of sight (in the tray or minimized): a Windows notification, and the taskbar button blinks."""
        away = not self.isVisible() or self.isMinimized()
        if self.tray and away:
            self.tray.showMessage(self.t(key), text, self.windowIcon(), 5000)
        if self.isVisible() and self.isMinimized():
            QApplication.alert(self)

    def _update_tray_tip(self, key: str = "", pct=None):
        if not self.tray:
            return
        if self.job and key:
            tip = "Kutu · " + self.t(key) + (f" {pct:.0f}%" if pct else "")
        else:
            tip = "Kutu"
        if self.queue:
            tip += " · " + self.t("queue_n", n=len(self.queue))
        self.tray.setToolTip(tip)

    # ================================================================== keyboard
    def _list_entry_points(self, page: int) -> list:
        """Controls that Down jumps from, into that page's 'Last 15 minutes' list."""
        return [self.url, self.dl_btn] if page == PAGE_DOWNLOAD else [self.drop, self.cv_btn]

    def _list_exit_up(self, page: int):
        back = getattr(self, "_list_origin", None)
        if back is None or back not in self._list_entry_points(page) or not back.isVisible():
            back = self._list_entry_points(page)[0]
        back.setFocus(Qt.TabFocusReason)

    def _top_buttons(self) -> list:
        return [b for b in (self.back_btn, self.gear_btn, self.lang_btn) if b.isVisible()]

    def _page_home_spot(self, page: int):
        """Where arrows start on each page: the download/convert line (settings: the first option)."""
        if page == PAGE_SETTINGS:
            return self._settings_controls()[0]
        if page == PAGE_SETUP:
            return self.setup_btn
        return {PAGE_HOME: self.home_focus, PAGE_DOWNLOAD: self.url, PAGE_CONVERT: self.drop}.get(page)

    def _settings_controls(self) -> list:
        return [c for c in (self.set_change, self.gpu_toggle, self.tray_toggle, self.set_update_btn,
                            *(r.action for r in self.helper_rows.rows.values() if not r.action.isHidden()), *self.about_btns,
                            self.about_licenses)
                if c.isEnabled()]

    def _history_lists(self) -> list:
        lists = [self.hlist] if hasattr(self, "hlist") else []
        return lists + [v["list"] for v in getattr(self, "sessions", {}).values()]

    def _clear_selection_outside(self, obj):
        """A click anywhere that isn't a history row un-selects rows: you can always select nothing."""
        row = obj
        while row is not None and not isinstance(row, HistoryRow):
            row = row.parentWidget()
        for lst in self._history_lists():
            if lst.selected_id and row not in lst.rows:
                lst.select(None)
        fw = QApplication.focusWidget()
        if isinstance(fw, HistoryRow) and fw is not row:
            fw.clearFocus()

    def eventFilter(self, obj, ev):
        # This sees every event in the app (paints, timers, mouse moves…): leave in one comparison
        # unless it's a key or a click, so animations don't pay for keyboard handling.
        et = ev.type()
        if et == _WHEEL and isinstance(obj, (QComboBox, QAbstractSpinBox)) and obj.parentWidget():
            # scrolling past a closed menu used to change it (speed to 2×, a size limit) without anyone
            # noticing; now the page scrolls. An open list still scrolls, and arrow keys still pick.
            QApplication.sendEvent(obj.parentWidget(), ev)
            return True
        if et != _KEY_PRESS and et != _MOUSE_PRESS:
            return False
        if ev.type() == QEvent.MouseButtonPress and isinstance(obj, QWidget) and obj.window() is self:
            self._clear_selection_outside(obj)
        if ev.type() == QEvent.KeyPress and hasattr(self, "file_list") and self.file_list.rows:
            # convert page: drop zone ↓ files ↓ Convert button
            if obj is self.drop and ev.key() == Qt.Key_Down:
                self.file_list.enter()
                return True
            if obj is self.cv_btn and ev.key() == Qt.Key_Up:
                self.file_list.enter(last=True)
                return True
        if (ev.type() == QEvent.KeyPress and ev.key() == Qt.Key_Down and hasattr(self, "sessions")
                and self.stack.currentIndex() in self.sessions
                and obj in self._list_entry_points(self.stack.currentIndex())):
            if self.sessions[self.stack.currentIndex()]["list"].enter():
                self._list_origin = obj
                return True
        if ev.type() == QEvent.KeyPress and hasattr(self, "gear_btn"):
            k, page = ev.key(), self.stack.currentIndex()
            arrows = (Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down)
            if obj in self._top_buttons() and k in arrows:  # top bar: Left/Right along it, Down back to the page
                btns = self._top_buttons()
                if k in (Qt.Key_Left, Qt.Key_Right):
                    i = btns.index(obj) + (1 if k == Qt.Key_Right else -1)
                    if 0 <= i < len(btns):
                        btns[i].setFocus(Qt.TabFocusReason)
                elif k == Qt.Key_Down and self._page_home_spot(page):
                    self._page_home_spot(page).setFocus(Qt.TabFocusReason)
                return True
            if k == Qt.Key_Up and (obj in self.tiles or obj in (self.url, self.drop)) and obj.isVisible():
                self.gear_btn.setFocus(Qt.TabFocusReason)  # up from the download/convert line: settings & co.
                return True
            if page == PAGE_SETTINGS and obj in self._settings_controls() and k in (Qt.Key_Up, Qt.Key_Down):
                ctl = self._settings_controls()
                i = ctl.index(obj) + (1 if k == Qt.Key_Down else -1)
                if i < 0:
                    self.gear_btn.setFocus(Qt.TabFocusReason)  # Up from the first option: the top bar
                elif i < len(ctl):
                    ctl[i].setFocus(Qt.TabFocusReason)
                return True
            if (page == PAGE_SETUP and obj is self and QApplication.focusWidget() in (None, self)
                    and k in (Qt.Key_Return, Qt.Key_Enter) and self.setup_btn.isEnabled()):
                self.setup_btn.animateClick()  # first launch: Enter starts the helper download
                return True
            if (k in arrows and page in (PAGE_DOWNLOAD, PAGE_CONVERT, PAGE_SETTINGS, PAGE_SETUP) and obj is self
                    and QApplication.focusWidget() in (None, self)):
                self._page_home_spot(page).setFocus(Qt.TabFocusReason)  # nothing focused: start at the link/file
                return True
        if ev.type() == QEvent.KeyPress and obj in getattr(self, "tiles", []):
            i = self.tiles.index(obj)
            if ev.key() == Qt.Key_Down:  # tiles row -> the Recent list underneath
                self.home_focus = obj
                self.hlist.enter()
                return True
            step = {Qt.Key_Left: -1, Qt.Key_Right: 1}.get(ev.key())
            if step:
                nxt = self.tiles[(i + step) % len(self.tiles)]
                nxt.setFocus(Qt.TabFocusReason)
                self.home_focus = nxt
                return True
            if ev.key() in (Qt.Key_Return, Qt.Key_Enter):
                self.home_focus = obj
                obj.animateClick()
                return True
        elif (ev.type() == QEvent.KeyPress and self.stack.currentIndex() == PAGE_HOME
              and obj is self and QApplication.focusWidget() in (None, self)):
            # home screen with nothing focused yet: arrows reveal the last-used tile, Enter opens it
            if ev.key() in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down, Qt.Key_Tab):
                self.home_focus.setFocus(Qt.TabFocusReason)
                return True
            if ev.key() in (Qt.Key_Return, Qt.Key_Enter):
                self.home_focus.animateClick()
                return True
        elif ev.type() == QEvent.KeyPress and ev.key() in (Qt.Key_Return, Qt.Key_Enter):
            w = QApplication.focusWidget()
            if isinstance(w, QAbstractButton) and w.window() is self and w.isEnabled():
                w.animateClick()  # Enter presses whatever button is selected, not just Space
                return True
        return False

    def _setup_keyboard(self):
        # buttons take focus from Tab/arrows only, so clicking around never leaves focus rings behind
        for b in self.findChildren(QAbstractButton):
            if b.focusPolicy() != Qt.NoFocus:  # the logo stays mouse-only (it used to grab focus at launch)
                b.setFocusPolicy(Qt.TabFocus)
        for c in self.findChildren(QComboBox):
            c.setFocusPolicy(Qt.TabFocus)
        QApplication.instance().installEventFilter(self)
        QShortcut(QKeySequence(Qt.Key_Escape), self, activated=self._escape)
        QShortcut(QKeySequence("Alt+Left"), self, activated=self._escape)
        QShortcut(QKeySequence("Ctrl+,"), self, activated=self.open_settings)
        # Home deliberately leaves focus on the window, outside the page widget.
        self.home_paste = QShortcut(QKeySequence.Paste, self)
        self.home_paste.activated.connect(self._paste_on_home)

    def _reset_panel_if_idle(self, page: int):
        panel = self.dl_status if page == PAGE_DOWNLOAD else self.cv_status
        if not (self.job and self.job_ctx.get("panel") is panel):
            panel.reset()

    def _clear_home_focus(self):
        fw = QApplication.focusWidget()
        if fw is not None and fw.window() is self:
            fw.clearFocus()
        self.setFocus(Qt.OtherFocusReason)

    def _escape(self):
        if any(lst.selected_id for lst in self._history_lists()):  # first Esc: un-select, second: go back
            fw = QApplication.focusWidget()
            for lst in self._history_lists():
                inside = fw is not None and lst.isAncestorOf(fw)
                lst.select(None)
                if inside:
                    lst.exit_up.emit()  # keyboard users land back where they came from
            return
        if self.stack.currentIndex() in (PAGE_DOWNLOAD, PAGE_CONVERT, PAGE_SETTINGS):
            self.go(PAGE_HOME)

    def _paste_on_home(self):
        """Ctrl+V on the home screen: straight to the download page with that link."""
        clip = QApplication.clipboard().text().strip()
        if engine.looks_like_url(clip):
            self.open_download(self.seg.value, clip)


def dark_title_bar(w: QWidget):
    """Windows 11: make the title bar the same colour as the app instead of a grey strip."""
    if not engine.IS_WIN:
        return
    try:
        import ctypes
        hwnd = int(w.winId())
        dwm = ctypes.windll.dwmapi
        on = ctypes.c_int(1)
        dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(on), 4)          # immersive dark mode
        color = ctypes.c_int(0x0011100F)                                    # #0F1011 as 0x00BBGGRR
        dwm.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(color), 4)       # caption colour (Win 11)
        text = ctypes.c_int(0x00EFEDED)
        dwm.DwmSetWindowAttribute(hwnd, 36, ctypes.byref(text), 4)        # caption text colour
    except Exception:
        pass


SERVER_NAME = "Kutu-" + (os.environ.get("USERNAME") or os.environ.get("USER") or "user")


def already_running() -> bool:
    """If Kutu is already open, bring that window forward instead of starting a second copy
    (two copies would clean up each other's temporary files mid-download)."""
    from PySide6.QtNetwork import QLocalSocket
    s = QLocalSocket()
    s.connectToServer(SERVER_NAME)
    if s.waitForConnected(300):
        s.write(b"show")
        s.flush()
        s.waitForBytesWritten(300)
        s.disconnectFromServer()
        return True
    return False


def hold_instance_lock(wait: float = 10.0):
    """Windows: the lock only one Kutu can hold (the installer also looks for it to see Kutu is open).
    Two copies started at the same moment could both find no window to talk to; this way the second one
    waits for the first, brings it forward and quits. Returns the lock, or None if another copy has it."""
    import ctypes
    import time
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.restype = wintypes.HANDLE
    k32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    h = k32.CreateMutexW(None, True, "KutuAppMutex")
    if ctypes.get_last_error() != 183:  # ERROR_ALREADY_EXISTS: someone else made it first
        return h
    end = time.monotonic() + wait
    while time.monotonic() < end:
        if k32.WaitForSingleObject(h, 250) in (0, 0x80):  # the other copy has closed: it's ours now
            return h
        if already_running():  # the other copy is up: it has been asked to show its window
            break
    k32.CloseHandle(h)
    return None


def listen_for_second_copy(w: QMainWindow):
    from PySide6.QtNetwork import QLocalServer
    QLocalServer.removeServer(SERVER_NAME)  # stale socket from a crash
    server = QLocalServer(w)
    server.listen(SERVER_NAME)

    def on_conn():
        c = server.nextPendingConnection()
        if c:
            c.readyRead.connect(lambda: c.readAll())
        w.show_window()
    server.newConnection.connect(on_conn)
    w._instance_server = server


def run():
    import sys

    if engine.IS_WIN:
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Kutu.MediaToolbox")
        except Exception:
            pass
    from . import winenv
    winenv.install()  # programs Kutu starts mustn't load (and lock) Kutu's own DLLs
    app = QApplication(sys.argv)
    sys.excepthook = lambda *exc: log_error("unhandled", exc)  # errors in event handlers: logged, app keeps going
    if already_running():
        sys.exit(0)
    if engine.IS_WIN:  # one Kutu at a time, before cleaning up: a second copy mustn't touch the first's files
        try:
            app._mutex = hold_instance_lock()
        except Exception:
            log_error("instance lock")
            app._mutex = True
        if app._mutex is None:
            sys.exit(0)
    engine.clean_old_work()
    app.setApplicationName("Kutu")
    app.setStyle("Fusion")
    app.setPalette(dark_palette())
    app.setQuitOnLastWindowClosed(False)  # the tray keeps Kutu alive; closeEvent decides when to quit
    load_fonts(str(engine.asset_dir()))
    use_clear_letters(app)
    app.setStyleSheet(build_qss(str(engine.asset_dir())))
    w = KutuWindow()
    app.commitDataRequest.connect(w._session_ending)
    w.setup_tray()
    listen_for_second_copy(w)
    w.show()
    dark_title_bar(w)
    sys.exit(app.exec())
