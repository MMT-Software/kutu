"""The Download page: preview, button states, cutting, size limits, the 'downloaded already' logic."""
from pathlib import Path

import pytest

from kutu_app import engine


@pytest.fixture
def dl(window, pump, server):
    """Download page with the 60 s test video previewed. Returns the window."""
    def open_(name="long_h264.mp4", mode="video"):
        window.open_download(mode)
        pump()
        window.url.setText(f"{server}/{name}")
        assert pump(15, lambda: window.info is not None), "preview never arrived"
        pump(0.3)
        return window
    return open_


def pick(pump, sl, data):
    sl.combo.setCurrentIndex(sl.combo.findData(data))
    pump()


def test_download_and_downloaded_state(dl, pump, idle):
    w = dl()
    w.dl_btn.click()
    idle(w)
    w._dl_cooldown = False
    w._update_dl_button()
    assert "Downloaded" in w.dl_btn.text()
    e = w.history.entries[0]
    assert e["status"] == "ok" and Path(e["files"][0]).exists()


def test_downloaded_state_follows_settings(dl, pump, idle):
    """'Downloaded' only for the exact settings that were downloaded, and only for 15 minutes."""
    w = dl("clip_b.mp4")
    speed = lambda v: (w.speed.setCurrentIndex(engine.SPEEDS.index(v)), pump())
    fmt = lambda v: (w.format.setCurrentIndex(w.format.findData(v)), pump())
    w.dl_btn.click()
    idle(w)
    w._dl_cooldown = False
    w._update_dl_button()
    assert "Downloaded" in w.dl_btn.text()
    speed(0.75)
    assert "Downloaded" not in w.dl_btn.text()
    fmt("mkv")
    speed(1.0)
    assert "Downloaded" not in w.dl_btn.text()
    fmt("mp4")
    assert "Downloaded" in w.dl_btn.text()
    w.history.entries[0]["time"] -= 16 * 60
    w._update_dl_button()
    assert "Downloaded" not in w.dl_btn.text()


def test_downloaded_state_gone_after_removing_from_history(dl, pump, idle):
    w = dl("clip_b.mp4")
    w.dl_btn.click()
    idle(w)
    w.history.remove(w.history.entries[0]["id"])
    w._dl_cooldown = False
    w._update_dl_button()
    assert "Downloaded" not in w.dl_btn.text()


def test_button_while_running_and_queued(dl, pump, idle):
    w = dl()
    w.speed.setCurrentIndex(engine.SPEEDS.index(0.5))
    pump()
    w.dl_btn.click()
    pump(0.3)
    w._dl_cooldown = False
    w._update_dl_button()
    assert not w.dl_btn.isEnabled(), "the running download can't be started twice"
    w.speed.setCurrentIndex(engine.SPEEDS.index(1.0))
    pump()
    assert w.dl_btn.isEnabled() and "Download" in w.dl_btn.text(), "other settings are a new download"
    w.dl_btn.click()
    pump(0.3)
    w._dl_cooldown = False
    w._update_dl_button()
    assert not w.dl_btn.isEnabled(), "a queued one can't be added twice either"
    idle(w)


def test_cut_fields(dl, pump, idle):
    w = dl()
    w.summary["duration"] = 60.0  # a plain file link doesn't say; YouTube does
    assert w.cut_link.isVisible()
    w.cut_link.click()
    pump()
    assert w.cut_row.isVisible()
    w.dl_cut_from.setText("0:05")
    w.dl_cut_to.setText("abc")
    pump()
    assert not w.dl_btn.isEnabled() and w.dl_cut_to.property("bad")
    w.dl_cut_to.setText("0:03")
    pump()
    assert not w.dl_btn.isEnabled()
    w.dl_cut_from.setText("2:00")
    w.dl_cut_to.setText("")
    pump()
    assert not w.dl_btn.isEnabled()
    w.dl_cut_from.setText("0:05")
    w.dl_cut_to.setText("0:12.5")
    pump()
    assert w.dl_btn.isEnabled() and "0:05" in w.dl_btn.text()
    w.dl_btn.click()
    idle(w)
    e = w.history.entries[0]
    assert abs(engine.probe(w.tools, Path(e["files"][0]))["duration"] - 7.5) < 0.2
    w.dl_cut_whole.click()
    pump()
    assert not w.cut_row.isVisible() and w.dl_cut_from.text() == ""


def test_size_limit_download(dl, pump, idle):
    w = dl()
    w.summary["duration"] = 60.0  # what YouTube would report up front
    pick(pump, w.dl_fit, "custom")
    w.dl_fit.custom.setText("4")
    pump()
    w.dl_btn.click()
    idle(w, 180)
    f = Path(w.history.entries[0]["files"][0])
    assert f.stat().st_size <= 4_000_000


def test_size_limit_chosen_before_link(window, pump, server, monkeypatch):
    """Reported bug: a limit picked before pasting a YouTube link broke the page."""
    real = engine.summarize

    def yt_like(*a, **k):
        s = real(*a, **k)
        s["duration"] = 60.0
        s["heights"] = [(720, 49_000_000, False), (360, 12_000_000, True)]
        return s
    monkeypatch.setattr(engine, "summarize", yt_like)
    w = window
    w.open_download("video")
    pump()
    pick(pump, w.dl_fit, 20)
    w.url.setText(f"{server}/long_h264.mp4")
    assert pump(15, lambda: w.info is not None)
    pump(0.3)
    assert w.preview.isVisible() and w.dl_btn.isEnabled()
    # too tight: refused, unless "anyway"
    pick(pump, w.dl_fit, "custom")
    w.dl_fit.custom.setText("0.3")
    pump()
    assert not w.dl_btn.isEnabled() and w.dl_force.isVisible()
    w.dl_force.setChecked(True)
    pump()
    assert w.dl_btn.isEnabled()
    w.dl_fit.custom.setText("20")
    pump()
    assert not w.dl_force.isVisible() and not w.dl_force.isChecked()


def test_size_limit_off_for_lossless_audio(dl, pump, window):
    w = window
    w.open_download("audio")
    pump(0.3)
    w.format.setCurrentIndex(w.format.findData("wav"))
    pump()
    assert not w.dl_fit.combo.isEnabled()
    w.format.setCurrentIndex(w.format.findData("mp3"))
    pump()
    assert w.dl_fit.combo.isEnabled()


def test_bad_link_shows_details(window, pump, server):
    w = window
    w.open_download("video")
    pump()
    w.url.setText(f"{server}/gone.mp4")
    assert pump(15, lambda: "404" in w.dl_status.log.toPlainText()), "the reason should be in Details"
    assert w.info is None and not w.dl_btn.isEnabled()


def test_playlist_picker(window, pump, server):
    w = window
    w.open_download("video")
    pump()
    w.url.setText(f"{server}/pl.html")
    assert pump(20, lambda: w.info is not None)
    pump(0.3)
    assert w.picker.isVisible()


# ---------------------------------------------------------------- custom file names
def test_custom_name_field_shows_for_single_videos_only(dl, pump, window, server):
    w = dl("clip_b.mp4")
    assert w.name_box.isVisible() and not w.dl_name.text()
    assert w.dl_name.placeholderText() == w.summary["title"], "the original title shows greyed out inside"
    assert w.dl_name_hint.isHidden(), "nothing to explain until a name is typed"
    w.url.setText(f"{server}/pl.html")
    assert pump(20, lambda: w.info is not None and w.summary and w.summary["playlist"])
    pump(0.3)
    assert w.name_box.isHidden(), "playlists keep their original names"


def test_custom_name_hint_and_download(dl, pump, idle):
    w = dl("clip_b.mp4")
    w.dl_name.setText("Intro_Swoosh.mp4")  # an extension typed by habit isn't doubled
    pump()
    assert w.dl_name_hint.isVisible() and "Intro_Swoosh.mp4" in w.dl_name_hint.text()
    assert "Intro_Swoosh.mp4.mp4" not in w.dl_name_hint.text()
    w.dl_btn.click()
    idle(w)
    e = w.history.entries[0]
    assert Path(e["files"][0]).name == "Intro_Swoosh.mp4", "exactly the typed name, no [360p] tag"
    assert e["title"] == "Intro_Swoosh" and e["orig_title"] == w.summary["title"]
    assert e["quality"] == "360p", "the history still knows the real resolution"
    # the same name again: the hint says it'll get (2) before anything is overwritten
    w._dl_cooldown = False
    w._update_dl_button()
    assert "Intro_Swoosh (2).mp4" in w.dl_name_hint.text()
    w.dl_btn.click()
    idle(w)
    assert Path(w.history.entries[0]["files"][0]).name == "Intro_Swoosh (2).mp4"
    assert w.history.entries[0]["title"] == "Intro_Swoosh (2)"


def test_custom_name_is_forgotten_for_the_next_link(dl, pump, window, server):
    w = dl("clip_b.mp4")
    w.dl_name.setText("Outro_Music")
    pump()
    w.url.setText(f"{server}/odd_size.mp4")
    assert pump(15, lambda: w.info is not None and w.info_url.endswith("odd_size.mp4"))
    pump(0.3)
    assert w.dl_name.text() == "" and w.dl_name_hint.isHidden()


def test_history_row_keeps_original_title_and_link(window, pump):
    from kutu_app.widgets import HistoryRow
    e = window.history.add(kind="audio", title="Intro_Swoosh", orig_title="TOP 10 BEST SWOOSH EFFECTS",
                           source="https://example.com/v", quality="", speed=1.0, format="mp3")
    row = HistoryRow(e, window.t, None)
    from kutu_app.widgets import ElidedLabel
    labels = {l.objectName(): l for l in row.findChildren(ElidedLabel)}
    assert labels["htitle"].text() == "Intro_Swoosh"
    assert labels["horig"].text() == "Original: TOP 10 BEST SWOOSH EFFECTS", "its own line, never cut off"
    assert "https://example.com/v" in labels["htitle"].toolTip()


def test_try_again_after_a_failed_preview(window, pump, server, monkeypatch):
    """The link failed (say, before turning on a VPN): Try again fetches it again, no re-pasting needed."""
    real, calls = engine.fetch_info, []

    def flaky(*a, **k):
        calls.append(1)
        if len(calls) == 1:
            raise engine.KutuError("err_unavailable", "This video is not available in your country")
        return real(*a, **k)
    monkeypatch.setattr(engine, "fetch_info", flaky)
    w = window
    w.open_download("video")
    pump()
    w.url.setText(f"{server}/clip_b.mp4")
    assert pump(15, lambda: w.pv_retry.isVisible()), "a failed preview offers to try again"
    assert not w.pv_retry.icon().isNull(), "with the circular arrow icon"
    assert w.info is None
    w.pv_retry.click()
    assert pump(15, lambda: w.info is not None), "the second try works"
    pump(0.3)
    assert len(calls) == 2 and w.pv_retry.isHidden() and w.url.text().endswith("clip_b.mp4")
    assert w.dl_btn.isEnabled()
