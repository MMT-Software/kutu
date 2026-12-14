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
