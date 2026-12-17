"""Things around the pages: keyboard, history, settings, errors, first-run setup, updates, closing."""
import time
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from kutu_app import engine, ui
from kutu_app.engine import KutuError
from kutu_app.i18n import STRINGS
from kutu_app.widgets import HistoryList, HistoryRow


def key(pump, k):
    QTest.keyClick(QApplication.focusWidget() or QApplication.activeWindow(), k)
    pump()


def focus_name(w):
    f = QApplication.focusWidget()
    if f is None or f is w:
        return "nothing"
    if isinstance(f, HistoryRow):
        return "row:" + f.e["title"]
    for n in ("gear_btn", "lang_btn", "back_btn", "url", "drop", "logo", "set_change", "gpu_toggle",
              "tray_toggle", "set_update_btn", "setup_btn"):
        if f is getattr(w, n, None):
            return n
    if f in w.tiles:
        return f"tile{w.tiles.index(f)}"
    return type(f).__name__


@pytest.fixture
def with_history(window, pump, tmp_path):
    for i in range(3):
        f = tmp_path / f"file{i}.mp4"
        f.write_bytes(b"x")
        e = window.history.add(kind="video", title=f"Entry {i}", quality="1080p", speed=1.0, format="mp4",
                               source=f"https://e.com/{i}")
        window.history.update(e["id"], status="ok", files=[str(f)])
    window.go(ui.PAGE_HOME)
    pump()
    window._refresh_history()
    pump()
    return window


def test_home_keyboard(with_history, pump):
    w = with_history
    key(pump, Qt.Key_Right)
    assert focus_name(w) == "tile0", "the first arrow lands on the first tile"
    key(pump, Qt.Key_Up)
    assert focus_name(w) == "gear_btn"
    key(pump, Qt.Key_Right)
    assert focus_name(w) == "lang_btn"
    key(pump, Qt.Key_Down)
    assert focus_name(w) == "tile0"
    key(pump, Qt.Key_Down)
    key(pump, Qt.Key_Down)
    assert focus_name(w) == "row:Entry 1"


def test_remove_from_history_menu(with_history, pump, monkeypatch):
    w = with_history
    chosen = {}

    def fake_exec(menu, pos):
        for a in menu.actions():
            if a.text() == chosen["text"]:
                a.trigger()
    monkeypatch.setattr(HistoryList, "exec_menu", staticmethod(fake_exec))
    key(pump, Qt.Key_Right)
    key(pump, Qt.Key_Down)
    key(pump, Qt.Key_Down)
    chosen["text"] = w.t("h_forget")
    key(pump, Qt.Key_Menu)
    pump(0.3)
    assert [r.e["title"] for r in w.hlist.rows] == ["Entry 2", "Entry 0"]
    assert focus_name(w) == "nothing", "nothing (not the logo) is selected after removing"
    assert not any(r.property("selected") for r in w.hlist.rows)


def test_download_page_keyboard(window, pump):
    w = window
    w.open_download("video")
    pump()
    w._clear_home_focus()
    pump()
    key(pump, Qt.Key_Right)
    assert focus_name(w) == "url"
    key(pump, Qt.Key_Up)
    assert focus_name(w) == "gear_btn"
    key(pump, Qt.Key_Left)
    assert focus_name(w) == "back_btn"
    key(pump, Qt.Key_Down)
    assert focus_name(w) == "url"


def test_settings_keyboard(window, pump):
    w = window
    w.go(ui.PAGE_HOME)
    pump()
    key(pump, Qt.Key_Right)
    key(pump, Qt.Key_Up)
    key(pump, Qt.Key_Return)
    pump(0.5)
    assert w.stack.currentIndex() == ui.PAGE_SETTINGS
    key(pump, Qt.Key_Down)
    assert focus_name(w) == "set_change"
    for _ in range(12):
        key(pump, Qt.Key_Down)
    assert QApplication.focusWidget() is w.about_licenses, "Down stops at the last control"
    while focus_name(w) != "tray_toggle":
        key(pump, Qt.Key_Up)
    before = w.tray_toggle.isChecked()
    key(pump, Qt.Key_Space)
    assert w.tray_toggle.isChecked() != before
    key(pump, Qt.Key_Return)
    assert w.tray_toggle.isChecked() == before


def test_settings_centered(window, pump):
    w = window
    w.resize(1900, 1000)
    w.go(ui.PAGE_SETTINGS)
    pump(0.5)
    card = w.set_change.parentWidget()
    while card.objectName() != "card":
        card = card.parentWidget()
    left = card.mapTo(w, card.rect().topLeft()).x()
    assert abs(left - (w.width() - left - card.width())) <= 2


@pytest.mark.parametrize("err, key_", [
    ("ERROR: [youtube] x: Sign in to confirm you're not a bot. Use --cookies", "err_bot"),
    ("HTTP Error 429: Too Many Requests", "err_bot"),
    ("Sign in to confirm your age. This video may be inappropriate for some users.", "err_age"),
    ("Join this channel to get access to members-only content", "err_private"),
    ("ERROR: [youtube:truncated_id] x: Incomplete YouTube ID x", "err_truncated"),
    ("There is not enough space on the disk", "err_disk"),
])
def test_error_classes(err, key_):
    assert engine.classify(err) == key_


@pytest.mark.parametrize("lang", list(STRINGS))
def test_preview_error_explained(window, pump, lang):
    w = window
    w.t = ui.Tr(lang)
    w.retranslate()
    w.open_download("video")
    pump()
    err = "ERROR: [youtube] x: Sign in to confirm you're not a bot."
    w.info_req += 1
    w._on_info_err(w.info_req, KutuError(engine.classify(err), err))
    pump()
    assert w.pv_state.text() and err in w.dl_status.log.toPlainText()
    w.info_req += 1
    w._on_info_err(w.info_req, KutuError("err_generic", "some odd failure"))
    pump()
    assert w.dl_status.details_btn.isChecked(), "unknown errors open Details by themselves"


def test_first_run_setup_page(qapp, pump, monkeypatch, tmp_path):
    """Missing helpers: the setup page, with nothing looking selected and an honest status line."""
    monkeypatch.setattr(ui.Tools, "missing", lambda self: ["yt-dlp", "ffmpeg"])
    monkeypatch.setattr(ui.Tools, "can_install", staticmethod(lambda: True))
    w = ui.KutuWindow(check_updates=False)
    w.t = ui.Tr("en")
    w.retranslate()
    w.show()
    pump(0.5)
    try:
        assert w.stack.currentIndex() == ui.PAGE_SETUP
        assert focus_name(w) != "logo"
        assert "not installed" in w.tools_label.text()
        assert w.setup_btn.isVisible()
        # a helper that isn't there yet is a calm grey "Not installed", not a red error
        from kutu_app import style
        w._render_setup_state("ffmpeg", False)
        pump()
        state = w.setup_rows["ffmpeg"][1]
        state.ensurePolished()
        colour = state.palette().color(state.foregroundRole()).name().upper()
        assert state.text() == "Not installed"
        assert colour == style.MUTED.upper() and colour != style.RED.upper()
    finally:
        pump(5, lambda: not any(t.isRunning() for t in w._tasks))
        w.hide()
        w.deleteLater()


def test_updates_let_downloads_start_before_ffmpeg(window, pump, monkeypatch):
    w = window

    def fake_update(full, on_msg, on_ready=lambda: None):
        on_msg("upd_ytdlp", "")
        time.sleep(0.5)
        on_ready()
        on_msg("upd_ffmpeg", "9.9")
        time.sleep(2)
        on_msg("upd_ffmpeg_staged", "9.9")
    monkeypatch.setattr(w.tools, "update", fake_update)
    monkeypatch.setattr(w.tools, "apply_staged", lambda: None)
    w.check_updates(force_full=True)
    pump(0.2)
    assert w.updating and w._hold(), "downloads wait while yt-dlp updates"
    assert not w.update_btn.isEnabled()
    assert pump(3, lambda: not w.updating)
    assert w.bg_updating and not w._hold(), "...but not for FFmpeg"
    assert "FFmpeg 9.9" in w.tools_label.text()
    assert pump(5, lambda: not w.bg_updating)
    assert w.update_btn.isEnabled() and "next time" in w.tools_label.text()


def test_closing_hides_to_tray_but_not_at_shutdown(window, pump, monkeypatch):
    """Closing the window keeps Kutu in the tray; a Windows shutdown/logoff must really close it, or
    Windows shows "Kutu is preventing shutdown"."""
    w = window

    class FakeTray:
        def hide(self): pass
        def showMessage(self, *a): pass
    w.tray = FakeTray()
    w.settings.setValue("tray", True)
    w.settings.setValue("tray_told", True)
    quits = []
    monkeypatch.setattr(ui.QApplication, "quit", staticmethod(lambda: quits.append(1)))
    w.close()
    pump()
    assert not w.isVisible() and not quits, "hidden to the tray, still running"
    w.show()
    pump()
    w._session_ending()
    assert w.close() and quits == [1]


def test_language_menu(window, pump, monkeypatch):
    w = window
    seen = {}

    def fake_exec(menu, pos):
        seen["items"] = [(a.text(), a.isChecked()) for a in menu.actions()]
        next(a for a in menu.actions() if a.text() == "Español").trigger()
    monkeypatch.setattr(ui.KutuWindow, "exec_menu", staticmethod(fake_exec))
    w.lang_btn.click()
    pump()
    assert seen["items"][0] == ("English", True), "English first, ticked when current"
    assert sum(c for _, c in seen["items"]) == 1, "exactly one language ticked"
    assert len(seen["items"]) == len(STRINGS)
    assert w.t.lang == "es" and w.lang_btn.text() == "ES" and w.settings.value("lang") == "es"


def test_default_language_is_one_kutu_speaks():
    assert ui.default_lang() in STRINGS


def test_version_everywhere(window, pump, monkeypatch):
    import re as _re
    from kutu_app import ISSUES_URL, __version__, tools
    assert _re.fullmatch(r"\d+\.\d+\.\d+", __version__)
    assert f"Kutu/{__version__}" in tools.UA["User-Agent"]
    w = window
    w.go(ui.PAGE_SETTINGS)
    pump(0.3)
    assert __version__ in w.about_line.text()
    opened = []
    monkeypatch.setattr(ui.QDesktopServices, "openUrl", staticmethod(lambda u: opened.append(u.toString())))
    w.report_problem()
    assert opened[-1].startswith(ISSUES_URL) and __version__ in ui.QUrl(opened[-1]).query(ui.QUrl.FullyDecoded)
    if ui.SUPPORT_URL:
        w.support_btn.click()
        assert opened[-1] == ui.SUPPORT_URL
    else:  # no page yet: no Support button that leads nowhere
        assert w.support_btn.isHidden() and all(b.property("tkey") != "support" for b in w.about_btns)


def test_toggle_shows_its_real_state_after_a_quick_change(window, pump):
    """Reported in a screenshot: the graphics-card switch looked on while it was off, because its
    start-up animation finished after the 'no graphics card found' result had switched it off."""
    t = window.gpu_toggle
    t.setChecked(True)        # starts the knob's animation towards "on"
    t.blockSignals(True)
    t.setChecked(False)       # what Kutu does when no graphics card is found
    t.blockSignals(False)
    t.snap()
    pump(0.4)                 # longer than the animation
    assert t.knob == 0.0 and not t.isChecked()


def test_setup_says_no_internet_plainly(window, pump):
    import socket
    import urllib.error
    window._setup_failed(urllib.error.URLError(socket.gaierror(11001, "getaddrinfo failed")))
    assert window.setup_status.text() == window.t("err_network")
    assert "getaddrinfo" not in window.setup_status.text()


def test_capital_i_is_told_apart_from_lowercase_l(window):
    """Reported from Windows: in Inter, "I" and "l" are the same line. Kutu switches on the serifed I (cv08),
    and every widget must get it, stylesheet titles included."""
    from PySide6.QtWidgets import QLabel, QPushButton
    widgets = window.findChildren(QLabel) + window.findChildren(QPushButton)
    assert widgets
    missing = [w.objectName() or type(w).__name__ for w in widgets
               if "cv08" not in {bytes(t.toString()).decode() for t in w.font().featureTags()}]
    assert not missing, f"no serifed I in: {sorted(set(missing))[:10]}"


def test_last_15_minutes_shows_everything_from_the_last_15_minutes(window, pump):
    """It once stopped at 6 entries. The time is the only limit: all recent jobs show, older ones don't."""
    w = window
    for i in range(10):
        e = w.history.add(kind="convert", title=f"Recent {i}", quality="", speed=1.0, format="png", source=f"f{i}")
        w.history.update(e["id"], status="ok")
    old = w.history.add(kind="convert", title="Old one", quality="", speed=1.0, format="png", source="old")
    w.history.update(old["id"], status="ok", time=time.time() - (ui.RECENT_MINUTES + 1) * 60)
    w.go(ui.PAGE_CONVERT)
    w._refresh_history()
    pump()
    titles = [r.e["title"] for r in w.sessions[ui.PAGE_CONVERT]["list"].rows]
    assert sorted(titles) == sorted(f"Recent {i}" for i in range(10))


def test_clear_only_shows_when_there_is_something_to_clear(window, pump):
    w = window
    w.go(ui.PAGE_HOME)
    w._refresh_history()
    pump()
    assert not w.history.entries and w.clear_btn.isHidden()
    w.history.add(kind="convert", title="Forest walk", status="done")
    w._refresh_history()
    pump()
    assert not w.clear_btn.isHidden()
    w.history.clear()
    w._refresh_history()
    pump()
    assert w.clear_btn.isHidden()


def test_long_download_folders_are_shortened_in_the_footer():
    """A long folder (OneDrive work folders) would make the whole window wider; the tooltip has it all."""
    from pathlib import Path
    from kutu_app.ui import KutuWindow
    home = str(Path.home())
    short = KutuWindow._short_path
    assert short(home + r"\Downloads\Kutu") == r"~\Downloads\Kutu"
    assert short(r"D:\Kutu") == r"D:\Kutu"
    assert short(home + r"\OneDrive - Company Name Ltd\Belgeler\Videolar\Kutu indirmeleri") == \
        r"~\…\Belgeler\Videolar\Kutu indirmeleri"
    assert short(r"\\server\share\a very long folder name that goes on\Kutu") == r"\\server\…\Kutu"
    assert len(short(home + "\\" + "x" * 80 + r"\Kutu")) <= 40 + len("Kutu")


def _entry(kind="video"):
    return dict(title="Test", source="test", kind=kind, speed=1.0, quality="", format="mp4")


def test_history_recovery_and_failed_deletion(tmp_path, monkeypatch):
    from kutu_app import history
    h = history.History(tmp_path)
    e = h.add(**_entry(), status="ok")
    h.thumb_path(e["id"]).write_bytes(b"pic")
    h.file.write_text('[null, {}, ' + h.file.read_text()[1:])
    h = history.History(tmp_path)
    assert h.entries == [e] and h.file.with_suffix(".damaged.json").exists()

    def locked(*args):
        raise PermissionError

    monkeypatch.setattr(history.os, "replace", locked)
    assert not h.clear() and not h.remove(e["id"])
    assert h.entries == history.History(tmp_path).entries == [e]
    assert h.thumb_path(e["id"]).exists()


def test_held_queue_clear_and_update(window, monkeypatch):
    w = window
    w.updating = True
    w._set_busy(False)
    w.run_job(w.dl_status, lambda r: [], _entry(), None)
    assert not w.clear_btn.isEnabled()
    w.clear_history()
    assert w.history.entries[0]["id"] == w.queue[0]["id"]
    resumed = []
    w.upd_state = "waiting"
    monkeypatch.setattr(w, "update_app", lambda: resumed.append(True))
    w.unqueue(w.history.entries[0])
    assert resumed and not w.queue and w.clear_btn.isEnabled()


def test_background_result_and_recent_clock(window, pump, monkeypatch, tmp_path):
    w = window
    shown = []
    monkeypatch.setattr(w, "show_file", shown.append)
    a, b = tmp_path / "a.mp4", tmp_path / "b.mp4"
    a.touch()
    b.touch()
    w.go(ui.PAGE_DOWNLOAD)
    sig = w._dl_sig()
    w.outdir = str(tmp_path / "elsewhere")
    assert w._dl_sig() != sig
    w.go(ui.PAGE_CONVERT)
    w.run_job(w.dl_status, lambda r: [a], _entry(), None, sig)
    w.history.entries[0]["time"] -= 960
    w.run_job(w.cv_status, lambda r: [b], _entry("convert"), None)
    assert pump(5, lambda: not w.job and not w.queue)
    w.go(ui.PAGE_DOWNLOAD)
    pump()
    assert w.dl_status.show_btn.isVisible() and w._done_recently(sig)
    assert not w.sessions[ui.PAGE_DOWNLOAD]["box"].isHidden()
    w.dl_status.show_btn.click()
    assert shown == [[str(a)]]


def test_thumbnail_write_is_optional(window, pump, monkeypatch):
    w = window
    monkeypatch.setattr(ui, "jpeg_thumb", lambda data: b"pic")

    def locked(*args):
        raise PermissionError

    monkeypatch.setattr(Path, "write_bytes", locked)
    w.run_job(w.cv_status, lambda r: ["out.jpg"], _entry("convert"), b"pic")
    assert pump(5, lambda: not w.job)
    assert w.history.entries[0]["status"] == "ok"


def test_failed_helper_updates(window, pump, monkeypatch):
    from kutu_app import tools
    w = window
    monkeypatch.setattr(w.tools, "apply_staged", lambda: None)
    monkeypatch.setattr(w.tools, "missing_optional", lambda: [])
    monkeypatch.setattr(w.tools, "deno", str(w.tools.bin / "deno.exe"))
    monkeypatch.setattr(w.tools, "_update_ffmpeg", lambda msg: None)
    monkeypatch.setattr(tools, "_run", lambda *a, **kw: (1, "offline"))
    w.check_updates(force_full=True)
    assert pump(5, lambda: not w.bg_updating)
    assert w.upd_text[0] == "upd_failed" and not w.updating
    assert not w.settings.value("last_full_update")


def test_details_hide_links():
    assert ui._redact_urls('failed "https://example.com/v?token=secret" (403)') == 'failed "example.com" (403)'


def test_history_limit_preserves_live_jobs(tmp_path, monkeypatch):
    from kutu_app import history
    monkeypatch.setattr(history, "MAX_ENTRIES", 1)
    h = history.History(tmp_path)
    first = h.add(**_entry())
    second = h.add(**_entry(), status="queued")
    assert h.entries == [second, first]
    h.update(first["id"], status="ok")
    assert h.entries == [second]


def test_history_warning_is_a_toast(window, monkeypatch):
    w = window
    entry = w.history.add(**_entry(), status="ok")
    monkeypatch.setattr(w.history, "remove", lambda eid: False)
    monkeypatch.setattr(ui.QMessageBox, "warning", lambda *a: pytest.fail("unexpected popup"))
    w.forget_entry(entry)
    assert w.toasts.visible()


def test_diagnostic_domains_only():
    assert ui._redact_urls("https://www.youtube.com/watch?v=redacted") == "youtube.com"
    assert ui._redact_urls("https://user:pass@example.com:80/private#token") == "example.com"
    assert ui._redact_urls("https://[invalid") == "[URL]"


def test_event_times(window, monkeypatch):
    from kutu_app import widgets
    w = window
    now = time.time()
    e = w.history.add(**_entry(), status="queued", time=now-7200)
    w.history.update(e["id"], status="running", time=now-3600)
    w.history.update(e["id"], status="ok", time=now-120)
    assert widgets._event_time(e, w.t) == "Finished 2 min ago"
    assert e["queued_at"] == now-7200
    w._refresh_session(ui.PAGE_DOWNLOAD)
    assert not w.sessions[ui.PAGE_DOWNLOAD]["box"].isHidden()


def test_offline_repair_does_not_lock_image_conversion(qapp, pump, monkeypatch, tmp_path, kutu_home):
    monkeypatch.setenv("KUTU_BIN", str(tmp_path / "broken"))
    monkeypatch.setattr(ui.Tools, "can_install", staticmethod(lambda: True))
    monkeypatch.setattr(ui.KutuWindow, "check_app_update", lambda self: None)
    monkeypatch.setattr(ui.KutuWindow, "check_updates", lambda self: pytest.fail("repair first"))
    w = ui.KutuWindow()
    w.show()
    try:
        assert pump(5, lambda: not w.starting)
        assert w.stack.currentIndex() == ui.PAGE_SETUP
        assert w.back_btn.isVisible()
        w.back_btn.click()
        w.open_convert()
        assert w.stack.currentIndex() == ui.PAGE_CONVERT
        w.open_download("video")
        assert w.stack.currentIndex() == ui.PAGE_SETUP
    finally:
        pump(5, lambda: not w._tasks)
        w.hide()
        w.deleteLater()
        pump()


@pytest.fixture
def starting_window(qapp, pump, tmp_path, monkeypatch):
    import threading
    gate = threading.Event()
    updates = []
    monkeypatch.setattr(ui.Tools, "startup", lambda self: gate.wait(10) and self)
    monkeypatch.setattr(ui.KutuWindow, "check_app_update", lambda self: None)
    monkeypatch.setattr(ui.KutuWindow, "check_updates", lambda self: updates.append(True))
    monkeypatch.setattr(ui.KutuWindow, "_detect_gpu", lambda self: self._on_gpu_detected(None))
    w = ui.KutuWindow()
    w.outdir = str(tmp_path / "out")
    w.show()
    w.activateWindow()
    pump()
    try:
        assert w.starting
        yield w, gate, updates
    finally:
        gate.set()
        w.fetch_timer.stop()
        w._kill_info()
        pump(10, lambda: not w.job and not w._tasks)
        w.hide()
        w.deleteLater()
        pump()


def test_paste_enter_during_startup(starting_window, monkeypatch, pump, server):
    from types import SimpleNamespace
    w, gate, updates = starting_window
    link = f"{server}/clip_b.mp4"
    monkeypatch.setattr(ui.QApplication, "clipboard", staticmethod(lambda: SimpleNamespace(text=lambda: link)))
    QTest.keyClick(w, Qt.Key_V, Qt.ControlModifier)
    pump()
    assert w.url.text() == link
    QTest.keyClick(w.url, Qt.Key_Return)
    assert w._start_when_ready == link and not w.job and not w.info
    gate.set()
    assert pump(30, lambda: w.history.entries and w.history.entries[0]["status"] == "ok")
    assert len(w.history.entries) == 1 and updates == [True]


def test_video_drop_during_startup(starting_window, pump, media):
    from PySide6.QtCore import QMimeData, QUrl, QPointF
    from PySide6.QtGui import QDropEvent
    w, gate, _ = starting_window
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(media / "clip_b.mp4"))])
    event = QDropEvent(QPointF(10, 10), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
    w.dropEvent(event)
    assert w.stack.currentIndex() == ui.PAGE_CONVERT
    assert len(w.files) == 1 and w.files[0]["dur"] is None
    gate.set()
    assert pump(10, lambda: w.files[0]["dur"])
    assert w.stack.currentIndex() == ui.PAGE_CONVERT and len(w.files) == 1


def test_closing_during_startup(starting_window, monkeypatch, pump):
    import threading
    w, gate, updates = starting_window
    quit_calls = []
    monkeypatch.setattr(ui.QApplication, "quit", staticmethod(lambda: quit_calls.append(True)))
    monkeypatch.setattr(ui.os, "_exit", lambda code: pytest.fail("startup did not finish"))
    threading.Timer(.1, gate.set).start()
    w.close()
    pump()
    assert quit_calls == [True] and not updates and not w.isVisible()


def test_checker_exception_does_not_force_reinstall(window, monkeypatch):
    w = window
    monkeypatch.setattr(ui, "log_error", lambda *args: None)
    w.starting = True
    w._startup_error(RuntimeError("internal checker error"))
    assert not w.starting and not w.tools.bad
    assert w.stack.currentIndex() == ui.PAGE_HOME and w.upd_text[0] == "upd_failed"


def test_history_clock_refreshes_cached_row(window, monkeypatch):
    import datetime as dt
    from kutu_app import widgets
    w = window
    now = dt.datetime.combine(dt.date.today(), dt.time(14, 5)).timestamp()
    from types import SimpleNamespace
    monkeypatch.setattr(widgets, "time", SimpleNamespace(time=lambda: now))
    monkeypatch.setattr(w, "_list_key", lambda: (w.history.version, now // 60))
    e = w.history.add(**_entry(), status="ok", time=now)
    w._refresh_history()
    first = w.hlist.rows[0]
    now += 120
    w._refresh_history()
    assert first is not w.hlist.rows[0]
    assert widgets._event_time(e, w.t) == "Finished 2 min ago"
    now += 3600
    assert widgets._event_time(e, w.t) == "Finished today at 14:05"
