"""The Download page: preview, button states, cutting, size limits, the 'downloaded already' logic."""
from pathlib import Path

import pytest

from PySide6.QtWidgets import QLabel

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


# ---------------------------------------------------------------- audio and subtitles
def _yt_like(monkeypatch, server, **change):
    """Make the preview see a YouTube-like video: a Spanish AI dub and English subtitles."""
    from tests.test_engine import yt_like_info
    info = yt_like_info(server)
    info.update(change)
    monkeypatch.setattr(engine, "fetch_info", lambda *a, **k: dict(info))
    return info


def _items(combo) -> list[str]:
    return [combo.itemText(i) for i in range(combo.count()) if combo.itemText(i)]


def test_audio_and_subtitles_only_when_the_video_has_a_choice(window, pump, server, monkeypatch):
    w = window
    w.open_download("video")
    pump()
    w.url.setText(f"{server}/clip_b.mp4")
    assert pump(15, lambda: w.info is not None)
    pump(0.2)
    assert w.av_link.isHidden(), "one language, no subtitles: nothing to offer"
    _yt_like(monkeypatch, server)
    w.url.setText(f"{server}/dub_video.mp4")
    assert pump(15, lambda: w.info is not None and w.info.get("id") == "dubtest")
    pump(0.2)
    assert w.av_link.isVisible() and w.av_box.isHidden(), "tucked behind the link"
    w.av_link.click()
    pump()
    assert w.av_box.isVisible() and w.av_link.isHidden()
    assert _items(w.dl_audio) == ["English (original)", "Español (AI dub)"]
    assert _items(w.dl_subs) == ["None", "English"]
    assert w.dl_burn.isHidden() and w.av_hint.isHidden(), "nothing to say until subtitles are picked"
    w.dl_subs.setCurrentIndex(w.dl_subs.findText("English"))
    pump()
    assert w.dl_burn.isVisible() and w.av_hint.text() == w.t("av_hint_srt")
    w.dl_burn.setChecked(True)
    pump()
    assert w.av_hint.text() == w.t("av_hint_burn"), "the line says what will happen, and changes with the switch"
    w.seg.set("audio", emit=True)
    pump()
    assert w.av_audio_field.isVisible() and w.av_subs_field.isHidden() and w.av_hint.isHidden(), \
        "dubs work for audio, subtitles don't"
    assert w._av_sub() is None and not w._av_burn()
    w.seg.set("video", emit=True)
    pump()
    w.av_close.click()
    pump()
    assert w.av_box.isHidden() and w.av_link.isVisible()
    assert w._av_audio() is None and w._av_sub() is None and not w.dl_burn.isChecked(), "closing = the defaults"


def test_only_subtitles_or_only_dubs(window, pump, server, monkeypatch):
    from tests.test_engine import yt_like_info
    w = window
    w.open_download("audio")
    pump()
    _yt_like(monkeypatch, server, formats=yt_like_info(server)["formats"][:2])  # subtitles, one language
    w.url.setText(f"{server}/dub_video.mp4")
    assert pump(15, lambda: w.info is not None)
    pump(0.2)
    assert w.av_link.isHidden(), "audio tab, and the only choice is subtitles"
    w.seg.set("video", emit=True)
    pump()
    assert w.av_link.isVisible()
    w.av_link.click()
    pump()
    assert w.av_subs_field.isVisible() and w.av_audio_field.isHidden()


def test_subtitle_list_puts_your_languages_first(window, pump, server, monkeypatch):
    w = window
    auto = {"en-orig": [{"url": "a", "name": "English (Original)"}], "ja": [{"url": "b", "name": "Japanese"}],
            "de": [{"url": "c", "name": "German"}], "tr": [{"url": "d", "name": "Turkish"}],
            "fr": [{"url": "e", "name": "French"}]}
    _yt_like(monkeypatch, server, automatic_captions=auto)
    monkeypatch.setattr(w, "_pref_langs", lambda: ["tr", "en"])  # a Turkish Windows, Kutu in English
    w.open_download("video")
    pump()
    w.url.setText(f"{server}/dub_video.mp4")
    assert pump(15, lambda: w.info is not None)
    pump(0.2)
    tr = w.t("av_translated")
    assert _items(w.dl_subs) == ["None", "English", f"English ({w.t('av_auto')})",
                                 f"Türkçe ({tr})", f"Deutsch ({tr})", f"Français ({tr})", f"日本語 ({tr})"]
    assert w.dl_subs.maxVisibleItems() <= 15, "a long list scrolls instead of covering the window"


def test_download_passes_dub_and_subtitles(window, pump, server, monkeypatch, tmp_path):
    w = window
    _yt_like(monkeypatch, server)
    got = {}

    def fake(r, tools, url, out, *args):
        got["args"] = args
        r.subs_missing = True  # as if the site refused the subtitles
        f = tmp_path / "Dub test [360p].mp4"
        f.write_bytes(b"x")
        return [f]
    monkeypatch.setattr(engine, "download_video", fake)
    w.open_download("video")
    pump()
    w.url.setText(f"{server}/dub_video.mp4")
    assert pump(15, lambda: w.info is not None)
    pump(0.2)
    sig_before = w._dl_sig()
    w.av_link.click()
    w.dl_audio.setCurrentIndex(1)
    w.dl_subs.setCurrentIndex(w.dl_subs.findText("English"))
    w.dl_burn.setChecked(True)
    pump()
    assert w._dl_sig() != sig_before, "a different job than the plain download"
    w.dl_btn.click()
    assert pump(15, lambda: "args" in got and w.job is None)
    audio_lang, sub, burn = got["args"][-3:]
    assert audio_lang == "es" and sub["key"] == "en" and sub["kind"] == "uploaded" and burn is True
    pump(0.3)
    titles = [l.text() for t in w.toasts.visible() for l in t.findChildren(QLabel)]
    assert w.t("subs_missing_title") in titles, "you hear about missing subtitles"
    monkeypatch.undo()  # the real preview again
    w.url.setText(f"{server}/clip_b.mp4")
    assert pump(15, lambda: w.info is not None and w.info.get("id") != "dubtest")
    pump(0.2)
    assert w.av_box.isHidden() and w._av_audio() is None and w._av_sub() is None, "a new link starts fresh"


def test_save_thumbnail_from_the_preview(window, pump, server, monkeypatch, tmp_path):
    w = window
    w.outdir = str(tmp_path)
    w.open_download("video")
    pump()
    w.url.setText(f"{server}/clip_b.mp4")
    assert pump(15, lambda: w.info is not None)
    pump(0.2)
    assert w.pv_save_thumb.isHidden(), "no thumbnail, no button"
    _yt_like(monkeypatch, server)
    w.url.setText(f"{server}/dub_video.mp4")
    assert pump(15, lambda: w.info is not None and w.info.get("id") == "dubtest")
    pump(0.2)
    assert w.pv_save_thumb.isVisible()
    w.dl_name.setText("Hook frame")
    w.pv_save_thumb.click()
    saved = tmp_path / "Images" / "Hook frame.jpg"
    assert pump(15, lambda: saved.exists()), "your custom name, in Kutu's Images folder"
    pump(0.3)
    titles = [l.text() for t in w.toasts.visible() for l in t.findChildren(QLabel)]
    assert w.t("thumb_saved") in titles and "Hook frame.jpg" in titles
