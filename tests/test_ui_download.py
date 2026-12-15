"""The Download page: preview, button states, cutting, size limits, the 'downloaded already' logic."""
import json
from pathlib import Path

import pytest

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel, QPushButton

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
    assert w.cut_row.isVisible() and w.cut_link.isVisible() and w.cut_link.isChecked()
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
    w.cut_link.click()  # the link closes it again; the line in the section only says what will happen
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
    assert w.av_box.isVisible() and w.av_link.isVisible() and w.av_link.isChecked(), \
        "the link stays where it was, marked open, so it can close the section again"
    assert w.av_link.text().endswith("▴")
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
    assert w.av_state.text().endswith("English subtitles, burned in"), w.av_state.text()
    w.av_link.click()
    pump()
    assert w.av_box.isHidden() and w.av_link.isVisible()
    assert w._av_audio() is None and w._av_sub() is None and not w.dl_burn.isChecked(), "closing = the defaults"
    w.av_link.click()
    pump()
    w.dl_subs.setCurrentIndex(w.dl_subs.findText("English"))
    w.av_link.click()  # the link closes it too, the same way
    pump()
    assert w.av_box.isHidden() and not w.av_link.isChecked() and w.av_link.text().endswith("▾")
    assert w._av_sub() is None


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


# ---------------------------------------------------------------- channels
def test_channel_link(window, pump, server, monkeypatch, tmp_path, idle):
    from tests.test_engine import channel_info
    w = window
    w.outdir = str(tmp_path)
    info = channel_info(server)
    monkeypatch.setattr(engine, "fetch_info", lambda *a, **k: json.loads(json.dumps(info)))
    w.open_download("video")
    pump()
    w.url.setText("https://www.youtube.com/@testchannel")
    assert pump(15, lambda: w.info is not None)
    assert pump(10, lambda: w.ch_banner.isVisible()), "the banner shows above"
    p = w.picker
    assert w.pv_title.text() == "Test Channel" and "@testchannel" in w.pv_sub.text()
    assert w.ch_links.isVisible() and w.pv_save_thumb.isHidden() and w.name_box.isHidden()
    assert p.tabs_seg and list(p.tabs_seg.btns) == ["videos", "shorts"]
    assert p.selected() == [] and not w.dl_btn.isEnabled(), "nothing ticked yet"
    assert w.t("pl_tick_some") in w.dl_btn.main.text()
    assert pump(10, lambda: all(l.pixmap() and not l.pixmap().isNull()
                                for ls in p._labels.values() for l in ls)), "row thumbnails load"

    # tick one video, one Short: both count
    p.boxes[0][1].setChecked(True)
    p.tabs_seg.set("shorts", emit=True)
    pump()
    assert len(p.boxes) == 3
    p.boxes[1][1].setChecked(True)
    assert p.selected() == [f"{server}/odd_size.mp4", f"{server}/clip_b.mp4"]
    assert w.dl_btn.isEnabled() and "2" in w.dl_btn.main.text()

    # more videos
    p.tabs_seg.set("videos", emit=True)
    pump()
    assert p.more_btn.isVisible()
    asked = {}

    def more(tools, url, start, register=None):
        asked.update(url=url, start=start)
        return [{"index": start, "id": "old1", "title": "An older video", "url": f"{server}/clip_b.mp4",
                 "duration": 5, "thumb": None, "thumbnails": [], "available": True, "checked": False}]
    monkeypatch.setattr(engine, "fetch_more", more)
    p.more_btn.click()
    assert pump(10, lambda: len(p.boxes) == engine.CHANNEL_BATCH + 1)
    assert asked == {"url": "https://www.youtube.com/@testchannel/videos", "start": engine.CHANNEL_BATCH + 1}
    assert p.more_btn.isHidden(), "a short batch means that was the last"
    assert p.boxes[0][1].isChecked(), "ticks survive"

    # save the avatar and a row's thumbnail
    w.pv_save_avatar.click()
    assert pump(10, lambda: (tmp_path / "Images" / "Test Channel [avatar].jpg").exists())
    [b for b in p.findChildren(QPushButton) if b.property("thumbBtn")][1].click()
    assert pump(10, lambda: (tmp_path / "Images" / "Video number 1 [thumbnail].jpg").exists())

    # download the two ticked ones into a folder named after the channel
    w.dl_btn.click()
    idle(w)
    got = sorted((tmp_path / "Videos" / "Test Channel").glob("*.mp4"))
    assert len(got) == 2, list(tmp_path.rglob("*"))

    # a title opens that video on its own
    [b for b in p.findChildren(QPushButton) if b.objectName() == "rowLink"][1].click()
    assert w.url.text() == f"{server}/clip_b.mp4"


def test_channel_tip_only_while_the_field_is_empty(window, pump, server):
    w = window
    w.open_download("video")
    pump()
    assert w.url_tip.isVisible() and "channel" in w.url_tip.text()
    w.url.setText(f"{server}/clip_b.mp4")
    pump()
    assert w.url_tip.isHidden()
    w.url.clear()
    pump()
    assert w.url_tip.isVisible()


def _yt_playlist(server, n):
    pic = f"{server}/transparent.webp"
    return {"_type": "playlist", "id": "PL1", "title": "Big list", "entries": [
        {"_type": "url", "id": f"v{i}", "title": f"Clip {i}", "url": f"{server}/clip_b.mp4", "duration": 5,
         "thumbnails": [{"url": f"{pic}?{i}", "width": 336, "height": 188}]} for i in range(n)]}


def test_playlist_rows_have_thumbnails_loaded_as_they_scroll(window, pump, server, monkeypatch, tmp_path):
    w = window
    w.outdir = str(tmp_path)
    monkeypatch.setattr(engine, "fetch_info", lambda *a, **k: _yt_playlist(server, 120))
    asked = []
    real = w.picker.load_thumb
    w.picker.load_thumb = lambda url, done: (asked.append(url), real(url, done))
    w.open_download("video")
    pump()
    w.url.setText("https://www.youtube.com/playlist?list=PL1")
    assert pump(15, lambda: w.info is not None)
    p = w.picker
    assert pump(10, lambda: asked and p._loading_thumbs == 0 and not p._queue)
    assert 5 < len(asked) < 30, f"only the rows in view, not all 120 ({len(asked)})"
    p.scroll.verticalScrollBar().setValue(p.scroll.verticalScrollBar().maximum())
    assert pump(10, lambda: any(u.endswith("?119") for u in asked)), "the end loads when you scroll there"
    btns = [b for b in p.findChildren(QPushButton) if b.property("thumbBtn")]
    assert len(btns) == 120
    btns[3].click()
    assert pump(10, lambda: (tmp_path / "Images" / "Clip 3 [thumbnail].jpg").exists())


def test_row_picture_saves_even_if_the_list_is_rebuilt(window, pump, server, monkeypatch, tmp_path):
    from tests.test_engine import channel_info
    w = window
    w.outdir = str(tmp_path)
    monkeypatch.setattr(engine, "fetch_info", lambda *a, **k: channel_info(server))
    w.open_download("video")
    pump()
    w.url.setText("https://www.youtube.com/@testchannel")
    assert pump(15, lambda: w.info is not None)
    p = w.picker
    [b for b in p.findChildren(QPushButton) if b.property("thumbBtn")][0].click()
    p.tabs_seg.set("shorts", emit=True)  # the button that was clicked is deleted now
    assert pump(10, lambda: (tmp_path / "Images" / "Video number 0 [thumbnail].jpg").exists())
    pump(0.3)


def test_channel_with_no_videos(window, pump, server, monkeypatch):
    from tests.test_engine import channel_info
    info = channel_info(server)
    for tab in info["entries"]:
        tab["entries"] = []
    monkeypatch.setattr(engine, "fetch_info", lambda *a, **k: info)
    w = window
    w.open_download("video")
    pump()
    w.url.setText("https://www.youtube.com/@testchannel")
    assert pump(15, lambda: w.info is not None)
    pump(0.2)
    assert w.dl_btn.main.text() == w.t("pl_no_videos") and not w.dl_btn.isEnabled()


def test_channel_link_says_channel_while_loading(window, pump, monkeypatch):
    import time as _time
    monkeypatch.setattr(engine, "fetch_info", lambda *a, **k: (_time.sleep(1.5), {"_type": "playlist", "entries": []})[1])
    w = window
    w.open_download("video")
    pump()
    w.url.setText("https://www.youtube.com/@testchannel")
    pump(0.5)
    assert w.dl_btn.main.text() == w.t("dl_fetching_channel")
    pump(2)


# ---------------------------------------------------------------- from his own use (Dec 2026)
def test_scrolling_over_a_closed_menu_doesnt_change_it(window, pump):
    """He scrolled the page with the mouse over Speed and Shrink to, and got 2× and 50 MB without noticing."""
    from PySide6.QtCore import QPoint, QPointF
    from PySide6.QtGui import QWheelEvent
    from PySide6.QtWidgets import QApplication
    w = window
    w.open_download("video")
    pump()
    for combo in (w.speed, w.dl_fit.combo, w.quality):
        before = combo.currentIndex()
        for delta in (-120, -120, -120, 120):
            pos = QPointF(combo.width() / 2, combo.height() / 2)
            ev = QWheelEvent(pos, QPointF(combo.mapToGlobal(pos.toPoint())), QPoint(0, 0), QPoint(0, delta),
                             Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
            QApplication.sendEvent(combo, ev)
        pump(0.1)
        assert combo.currentIndex() == before, f"{combo.objectName() or combo} changed by scrolling"
    w.speed.setFocus()
    QTest.keyClick(w.speed, Qt.Key_Down)
    assert w.speed.currentIndex() != 0 or w.speed.count() == 1, "the keyboard still picks"


def _single(info_formats):
    return {"id": "k1", "title": "Kick clip", "extractor": "generic", "extractor_key": "Generic",
            "webpage_url": "https://kick.com/x/clips/k1", "duration": 30.0, "formats": info_formats}


def test_unknown_sizes_offer_only_best(window, pump, monkeypatch):
    """A Kick clip that only exists in 720p listed 4K and 1440p: he downloaded it twice to get the same file."""
    import time as _time
    monkeypatch.setattr(engine, "fetch_info", lambda *a, **k: dict(
        _single([{"format_id": "hls", "url": "https://x/m.m3u8", "ext": "mp4", "protocol": "m3u8_native"}]),
        _kutu_fetched=_time.time()))
    w = window
    w.open_download("video")
    w.url.setText("https://kick.com/x/clips/k1")
    assert pump(10, lambda: w.info is not None)
    pump(0.2)
    assert [w.quality.itemText(i) for i in range(w.quality.count())] == [w.t("q_best")]


def test_playlist_qualities_are_limits(window, pump, server):
    w = window
    w.open_download("video")
    w.url.setText(f"{server}/pl.html")
    assert pump(30, lambda: w.info is not None)
    pump(0.2)
    texts = [w.quality.itemText(i) for i in range(w.quality.count())]
    assert texts[0] == w.t("q_best") and "Up to 1080p" in texts and "1080p" not in texts


def test_clearing_the_link_closes_the_card_at_once(window, pump, monkeypatch):
    """It took 0.6 s to go, while the field emptied straight away: felt clunky."""
    import threading
    import time as _time
    gate = threading.Event()

    def fetch(tools, url, register=lambda p: None, items=None):
        if "slow" in url:
            gate.wait(10)  # still on its way when the link gets cleared
        return dict(_single([{"format_id": "v", "url": "https://x/v.mp4", "ext": "mp4", "height": 720,
                              "width": 1280, "vcodec": "avc1", "acodec": "mp4a"}]),
                    webpage_url=url, _kutu_fetched=_time.time())
    monkeypatch.setattr(engine, "fetch_info", fetch)
    w = window
    w.open_download("video")
    w.url.setText("https://example.com/fast")
    assert pump(10, lambda: w.info is not None)
    w.pv_clear.click()
    assert w.preview.isHidden() and w.info is None, "gone at once, no waiting"
    # a preview still on its way when the link was cleared doesn't bring the card back
    w.url.setText("https://example.com/slow")
    pump(0.2)
    w.url.clear()
    gate.set()
    pump(1)
    assert w.preview.isHidden() and w.info is None


def test_clipboard_suggests_media_links_and_respects_dismiss(window, pump, monkeypatch):
    """Only links that look like videos are offered by themselves, and a dismissed one stays dismissed."""
    from kutu_app import ui
    copied = {"text": "https://github.com/MMT-Software/kutu/releases/tag/v2.0.2"}

    class FakeClipboard:  # the real one is shared with the whole PC (and the other tests)
        def text(self):
            return copied["text"]
    monkeypatch.setattr(ui.QApplication, "clipboard", staticmethod(lambda: FakeClipboard()))
    window._check_clipboard()
    assert not window.banner.isVisibleTo(window), "a GitHub page isn't a video"
    window.open_download("video")
    pump()
    assert window.url.text() == "", "nor is it pasted in by itself"
    window.go(ui.PAGE_HOME)
    copied["text"] = "https://www.youtube.com/watch?v=abc"
    monkeypatch.setattr(window, "_fetch_info", lambda: None)  # no real lookups in this test
    window._check_clipboard()
    assert window.banner.isVisibleTo(window) and window.banner.property("url") == copied["text"]
    window._banner_dismiss()
    window.open_download("video")
    pump()
    assert window.url.text() == "", "you dismissed it, so it isn't pasted in anyway"
    window.paste_url()  # pasting by hand always works
    assert window.url.text() == copied["text"]
    assert engine.likely_media_url("https://m.youtube.com/watch?v=1") and engine.likely_media_url("https://x.com/a/status/1")
    assert engine.likely_media_url("https://example.com/clip.MP4?x=1")
    assert not engine.likely_media_url("https://notyoutube.com/a") and not engine.likely_media_url("hello")


def test_confetti_falls_in_front_of_folder_button(window, pump):
    from PySide6.QtCore import QPoint, QRect
    from PySide6.QtGui import QColor
    from kutu_app import ui

    window.go(ui.PAGE_DOWNLOAD)
    panel = window.dl_status
    panel.set("done_one", 100, "clip.mp4")
    panel.show_btn.show()
    pump(0.5)
    assert panel.show_btn.isVisible()
    box = QRect(panel.mapTo(window, QPoint()), panel.size())
    button = panel.show_btn.mapTo(window, panel.show_btn.rect().center())
    c = ui.Confetti(window, box, count=2)
    c.timer.stop()
    # Aim two adjacent pieces at the button to catch alternating layers.
    cyan = QColor("#00ffff")
    for i, bit in enumerate(c.bits):
        bit.update(delay=0, peak=0.4, height=50, reach=0, spin=0, phase=0,
                   offset=button.x() - box.center().x() + 24 * i,
                   size=6, color=cyan, end=2)

    # Just after launch the pieces are still behind the top edge.
    c.t = 0.001
    launch = c.grab().toImage()
    scale = launch.devicePixelRatio()
    y = round((c.box.top() + 8) * scale)
    assert all(launch.pixelColor(x, y).alpha() == 0 for x in range(launch.width()))
    # At this point both pieces have descended to the button's center line.
    fall = 0.18 + (50 + button.y() - box.top()) / (box.height() + 84)
    c.t = 0.4 + fall
    for bit in c.bits:
        bit["phase"] = -7 * c.t  # zero sideways drift at the sampled instant
    c.update()
    frame = window.grab().toImage()
    for i in range(2):
        x = round((button.x() + 24 * i) * scale)
        assert frame.pixelColor(x, round(button.y() * scale)) == cyan
    c.deleteLater()


def test_confetti_is_small_and_lets_clicks_through(window, pump, monkeypatch):
    from kutu_app import ui
    from PySide6.QtCore import QRect
    c = ui.Confetti(window, QRect(100, 100, 400, 80))
    assert c.testAttribute(Qt.WA_TransparentForMouseEvents)
    pump(0.5)
    assert c.isVisible(), "stays long enough to see"
    pump(2.2)
    assert all(not isinstance(x, ui.Confetti) for x in window.children()), "gone after a second"
    # only when you can see it: a window in the background gets none
    monkeypatch.setattr(window, "isActiveWindow", lambda: False)
    window._confetti = None
    window._celebrate(window.dl_status)
    assert window._confetti is None


def test_cut_section_says_what_will_happen(dl, pump):
    w = dl()
    w.summary["duration"] = 60.0
    w.cut_link.click()
    pump()
    assert w.dl_cut_state.text() == "Kutu will download all of it"
    w.dl_cut_from.setText("0:05")
    w.dl_cut_to.setText("0:42")
    pump()
    assert w.dl_cut_state.text() == "Kutu will download 37 seconds of it"
    w.dl_cut_to.setText("")
    w.summary["duration"] = None
    w._update_dl_button()
    assert w.dl_cut_state.text() == "Kutu will download from 0:05 to the end"
    w.dl_cut_to.setText("abc")
    pump()
    assert w.dl_cut_state.text() == "", "a typo is shown in red on the box; no claim about what happens"
    assert not isinstance(w.dl_cut_state, type(w.cut_link)), "it's a line of text, not a button"


def test_warning_toasts_show_the_whole_message(window, pump):
    window.go(2)
    pump()
    window.toasts.push(False, window.t("subs_missing_title"), window.t("subs_missing"), "", window.t("close"),
                       lambda: None, 2, seconds=10)
    pump(0.3)
    t = window.toasts.toasts[-1]
    assert t.note.isVisible() and t.note.text() == window.t("subs_missing")
    need = t.note.heightForWidth(t.note.width())
    assert t.note.height() >= need, "the message wraps onto more lines instead of being cut off"
    assert t.height() >= t.layout().heightForWidth(t.width())
