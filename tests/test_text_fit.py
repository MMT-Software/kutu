"""Does every text fit, in every language? Measured, not screenshotted.

Kutu is put into each state (pages, previews, cut fields, size limits, running jobs, warnings...) at its
default window size, and every visible text is measured with the font it is drawn in:
- a one-line text must fit its widget and must not be cut off by the widget around it
- a wrapping text must have room for all its lines
- a language must not force the window wider than English does
Texts that end in "…" on purpose (file names, titles) are skipped. Failures read like:
    tr · download page, cut open · dl_btn › QLabel: 'Kes ve indir · ...' needs 412 px, has 360 px
"""
from __future__ import annotations

import time

import pytest
from PySide6.QtCore import QRect
from PySide6.QtWidgets import QCheckBox, QComboBox, QLabel, QPushButton, QWidget

from kutu_app import engine, ui
from kutu_app.i18n import STRINGS
from kutu_app.widgets import ElidedLabel

SIZE = (980, 760)  # what Kutu opens at


def _name(w: QWidget, root: QWidget) -> str:
    """Closest named ancestor + the widget's class, e.g. 'dl_btn › QLabel'."""
    names = {id(v): k for k, v in vars(root).items() if isinstance(v, QWidget)}
    parts, x = [], w
    while x is not None and x is not root:
        if id(x) in names:
            parts.append(names[id(x)])
            break
        x = x.parentWidget()
    own = names.get(id(w))
    return (parts[0] + (" › " + type(w).__name__ if parts and parts[0] != own else "")) if parts else type(w).__name__


def _plain(w) -> str:
    t = w.text() if hasattr(w, "text") else ""
    if isinstance(w, QComboBox):
        t = w.currentText()
    return t if isinstance(t, str) else ""


def overflow(root: QWidget) -> list[str]:
    out = []
    for w in root.findChildren(QWidget):
        if not w.isVisible() or w.width() <= 0 or isinstance(w, ElidedLabel):
            continue
        text = _plain(w)
        if not text.strip() or (isinstance(w, QLabel) and w.pixmap() and not w.pixmap().isNull()):
            continue
        have = w.width()
        if isinstance(w, QLabel) and w.wordWrap():
            need_h = w.heightForWidth(w.contentsRect().width() + w.contentsMargins().left() + w.contentsMargins().right())
            if need_h > w.height() + 2:
                out.append(f"{_name(w, root)}: {text[:60]!r} needs {need_h} px tall, has {w.height()}")
                continue
            need = 0
        elif isinstance(w, QComboBox):
            need = w.fontMetrics().horizontalAdvance(text) + 34  # frame, padding and the arrow
        elif isinstance(w, (QLabel, QCheckBox)) or (isinstance(w, QPushButton) and not w.layout()):
            need = w.sizeHint().width()
        else:
            continue
        if need > have + 1:
            out.append(f"{_name(w, root)}: {text[:60]!r} needs {need} px, has {have}")
            continue
        # cut off by whatever it sits in (a card, a row, the window)?
        seen = w.visibleRegion().boundingRect()
        want = min(need or have, have)
        if seen.width() and seen.width() + 1 < want and _clipped_by_ancestor(w):
            out.append(f"{_name(w, root)}: {text[:60]!r} only {seen.width()} of {want} px visible")
    return out


def _clipped_by_ancestor(w: QWidget) -> bool:
    """True when an ancestor (not a scroll area doing its job vertically) cuts the widget horizontally."""
    r = QRect(w.mapToGlobal(w.rect().topLeft()), w.size())
    p = w.parentWidget()
    while p is not None:
        pr = QRect(p.mapToGlobal(p.rect().topLeft()), p.size())
        if r.left() < pr.left() - 1 or r.right() > pr.right() + 1:
            return True
        p = p.parentWidget()
    return False


# ---------------------------------------------------------------- the states to measure
def states(w, pump, server, media, tmp_path):
    """Yields (label) after putting the window into each state."""
    t = w.t
    for i in range(3):
        f = tmp_path / f"f{i}.mp4"
        f.write_bytes(b"x")
        e = w.history.add(kind="video", title="A fairly long video title that goes on and on " * 2,
                          quality="1080p", speed=1.5 if i else 1.0, format="mp4", source=f"https://e.com/{i}",
                          cut="0:05–1:05" if i == 1 else None, fit=8 if i == 2 else None)
        w.history.update(e["id"], status=["ok", "error", "cancelled"][i], files=[str(f)])
    w.go(ui.PAGE_HOME)
    pump(0.4)
    w._refresh_history()
    pump()
    yield "home"
    from kutu_app import updater
    real = updater.installed_copy
    updater.installed_copy = lambda: True
    try:
        w._on_release(updater.Release("10.20.30", "https://github.com/x", "https://github.com/i",
                                      "Kutu-Setup-10.20.30.exe", "https://github.com/c"))
        pump()
        yield "update notice"
        for st in ("waiting", "downloading", "installing", "failed"):
            w.upd_state, w._upd_pct = st, 100
            w._render_update_bar()
            pump()
            yield f"update notice, {st}"
    finally:
        updater.installed_copy = real
        w.release, w.upd_state = None, ""
        w._render_update_bar()

    w.open_download("video")
    pump(0.3)
    yield "download page, empty"
    w.url.setText(f"{server}/long_h264.mp4")
    assert pump(15, lambda: w.info is not None)
    w.summary["duration"] = 60.0
    w._update_dl_button()
    pump(0.3)
    yield "download page, preview"
    # a dub and subtitles, with some of the longest language names YouTube offers
    w.summary["audio_tracks"] = [{"lang": "en", "name": "English", "kind": "original"},
                                 {"lang": "pt-BR", "name": "Portuguese (BR)", "kind": "ai"}]
    w.summary["subs"] = [{"key": "en", "lang": "en", "kind": "uploaded", "name": "English"},
                         {"key": "en-orig", "lang": "en", "kind": "auto", "name": "English"}] + [
        {"key": c, "lang": c, "kind": "translated", "name": c} for c in ("ku", "ht", "haw", "vi", "ckb")]
    w._fill_av()
    pump()
    yield "download page, audio and subtitles link"
    w.av_link.click()
    w.dl_audio.setCurrentIndex(1)
    w.dl_subs.setCurrentIndex(w.dl_subs.count() - 1)  # the last translated one
    pump()
    yield "download page, audio and subtitles"
    w.dl_burn.setChecked(True)
    pump()
    yield "download page, subtitles burned in"
    w.av_link.click()
    w.cut_link.click()
    w.dl_cut_from.setText("1:05")
    pump()
    yield "download page, start past the end"
    w.dl_cut_from.setText("0:05")
    w.dl_cut_to.setText("0:59")
    w.speed.setCurrentIndex(engine.SPEEDS.index(1.5))
    pump()
    yield "download page, cut + speed"
    w.dl_fit.combo.setCurrentIndex(w.dl_fit.combo.findData("custom"))
    w.dl_fit.custom.setText("0.2")
    pump()
    yield "download page, size too small"
    w.dl_force.setChecked(True)
    pump()
    yield "download page, size anyway"
    w.dl_fit.custom.setText("20")
    w.dl_btn.warn(t("dup_job_short"), 60)
    pump()
    yield "download page, already running warning"
    w.dl_btn._end_warning(w.dl_btn._warn_token)
    w.cut_link.click()
    w.speed.setCurrentIndex(engine.SPEEDS.index(1.0))
    w.dl_fit.combo.setCurrentIndex(0)
    w.dl_btn.click()
    pump(1)
    yield "download page, downloading"
    w.cancel_job()
    pump(10, lambda: w.job is None)
    w._dl_cooldown = False
    w._update_dl_button()
    pump()
    yield "download page, cancelled"
    w.open_download("audio")
    w.format.setCurrentIndex(w.format.findData("wav"))
    pump(0.3)
    yield "download page, audio"
    w.url.setText(f"{server}/pl.html")
    pump(20, lambda: w.info is not None and w.picker.isVisible())
    pump(0.3)
    yield "download page, playlist"
    from tests.test_engine import channel_info
    real_fetch = ui.engine.fetch_info
    ui.engine.fetch_info = lambda *a, **k: channel_info(server)
    try:
        w.url.setText("https://www.youtube.com/@testchannel")
        pump(15, lambda: w.info is not None and w.picker.more_btn.isVisible())
        pump(0.5)
        yield "download page, channel"
    finally:
        ui.engine.fetch_info = real_fetch
    w.url.setText(f"{server}/gone.mp4")
    pump(15, lambda: "404" in w.dl_status.log.toPlainText())
    pump(0.3)
    yield "download page, bad link"

    w.open_convert()
    pump(0.3)
    yield "convert page, empty"
    iso = tmp_path / "a file Kutu can't convert.iso"
    iso.write_bytes(b"x")
    w.add_files([media / "long_h264.mp4", media / "song.wav", media / "transparent.webp", iso])
    pump(2)
    yield "convert page, mixed files"
    row = w.file_list.rows[0]
    row.cut_btn.click()
    row.cut_from.setText("0:05")
    row.cut_to.setText("9:00")
    w.cv_fit.combo.setCurrentIndex(w.cv_fit.combo.findData("custom"))
    w.cv_fit.custom.setText("0.2")
    pump()
    yield "convert page, cut + size too small"
    w.cv_force.setChecked(True)
    pump()
    yield "convert page, size anyway"
    w.files[:] = w.files[:1]
    w.files[0]["fmt"] = "gif"
    w._refresh_cv()
    pump()
    yield "convert page, gif"
    w.files[0]["fmt"] = "frame"
    w.files[0]["cut_open"] = False
    w._refresh_cv()
    w.file_list.rows[0].frame_at.setText("0:30")
    pump(1)
    yield "convert page, PNG frame"
    w.file_list.rows[0].frame_at.setText("9:00")
    pump()
    yield "convert page, PNG frame too late"

    w.go(ui.PAGE_SETTINGS)
    pump(0.4)
    yield "settings"
    w.go(ui.PAGE_SETUP)
    w._refresh_setup_rows()
    pump(0.4)
    yield "setup page"
    w._setup_live = {"yt-dlp": "done", "ffmpeg": 100, "deno": 0}
    w._refresh_setup_rows()
    pump()
    yield "setup page, downloading"
    w._setup_live = {}
    w.setup_status.setText(t("setup_checksum"))
    w.setup_btn.setText(t("setup_retry"))
    w.setup_btn.show()
    pump()
    yield "setup page, failed"


def settle(widget: QWidget, pump, most: float = 3.0):
    """Wait until the layout stops changing (a few event rounds; longer when the PC is busy), not a fixed time:
    measured too early, a text that's still being laid out looks wider than it is."""
    last, same, end = None, 0, time.time() + most
    while same < 3 and time.time() < end:
        pump(0.05)
        now = (widget.minimumSizeHint().width(), widget.width(), widget.height())
        same, last = (same + 1 if now == last else 0), now


def text_widths(root: QWidget) -> dict[str, tuple[int, str]]:
    """Widest one-line text per widget name: what pushes the window wider."""
    out = {}
    pages = [root.stack.widget(i) for i in range(root.stack.count())]
    for w in root.findChildren(QWidget):
        page = next((p for p in pages if p.isAncestorOf(w)), None)
        shown = w.isVisibleTo(page) if page else w.isVisible()  # hidden pages count: they size the window too
        if shown and isinstance(w, (QLabel, QCheckBox, QPushButton)) and not isinstance(w, ElidedLabel) \
                and not (isinstance(w, QLabel) and w.wordWrap()) and _plain(w).strip():
            k = _name(w, root)
            out[k] = max(out.get(k, (0, "")), (w.sizeHint().width(), _plain(w)))
    return out


@pytest.fixture(scope="module")
def english():
    return {}


@pytest.mark.xdist_group("text_fit")  # one runner, in order: English first, the others compare with it
@pytest.mark.parametrize("lang", list(STRINGS))
def test_texts_fit(lang, window, pump, server, media, tmp_path, english):
    w = window
    w.t = ui.Tr(lang)
    w.retranslate()
    w.resize(*SIZE)
    pump(0.3)
    problems, named, last_reported = [], set(), 0
    for label in states(w, pump, server, media, tmp_path):
        widths = text_widths(w)
        mw = w.minimumSizeHint().width()
        if lang == "en":
            english[label] = (mw, widths)
        base_mw, base_widths = english.get(label, (mw, widths))
        if w.width() > SIZE[0] + 1 or mw > max(base_mw, SIZE[0]) + 1:
            # the window's minimum covers every page, so name only texts that grew a lot and weren't named yet
            grown = sorted(((n, wd, txt) for n, (wd, txt) in widths.items()
                            if n in base_widths and wd > base_widths[n][0] + 10 and n not in named),
                           key=lambda x: x[1], reverse=True)[:1]  # the widest one sets the window's minimum
            if max(mw, w.width()) > last_reported + 1:  # report again only if it got even wider
                last_reported = max(mw, w.width())
                named.update(n for n, _, _ in grown)
                culprits = "; ".join(f"{n}: {txt[:50]!r} {wd} px (English {base_widths[n][0]})" for n, wd, txt in grown)
                problems.append(f"{lang} · window has to be {max(mw, w.width())} px wide (English: {base_mw}), "
                                f"in: {label}. Widest text: {culprits or '?'}")
            w.resize(*SIZE)
            pump()
        problems += [f"{lang} · {p}" for p in overflow(w)]  # same widget, same text: reported once below
        for i, p in enumerate(problems):
            if p.startswith(f"{lang} · ") and " (in: " not in p and "window has to be" not in p:
                problems[i] = p + f" (in: {label})"
    assert not problems, "Texts that don't fit:\n" + "\n".join(_dedupe(problems))


def _dedupe(problems: list[str]) -> list[str]:
    """One line per problem, naming the first state it showed up in."""
    seen, out = set(), []
    for p in problems:
        key = p.split(" (in: ")[0]
        if key not in seen:
            seen.add(key)
            out.append(p)
    return out


def test_every_page_fits_the_narrowest_window(window, pump):
    """Found in Windows Sandbox: Settings was cut off on the right in a smaller window. A page wider than the
    window gets clipped (there's no sideways scrolling), so at Kutu's smallest width nothing may be wider,
    in any language, even with long helper versions and a deep download folder."""
    w = window
    for key, v in zip(w.tools.helpers, ("2026.11.23", "9.1", "2.5.6")):
        w.tools.helpers[key].version = v
    w.set_path.setText(r"C:\Users\Someone With A Long Name\OneDrive - Company Name Ltd\Belgeler\Videolar\Kutu indirmeleri")
    w.resize(100, 600)  # Windows won't go below the window's own minimum
    settle(w, pump)
    too_wide = []
    for lang in STRINGS:
        w.t = ui.Tr(lang)
        w.retranslate()
        for page in (ui.PAGE_SETUP, ui.PAGE_HOME, ui.PAGE_DOWNLOAD, ui.PAGE_CONVERT, ui.PAGE_SETTINGS):
            w.go(page)
            sa = w.stack.widget(page)
            inner = sa.widget() if hasattr(sa, "widget") else sa
            settle(inner, pump)
            settle(sa, pump)
            have = sa.viewport().width() if hasattr(sa, "viewport") else sa.width()
            if inner.minimumSizeHint().width() > have:
                too_wide.append(f"{lang} page {page}: needs {inner.minimumSizeHint().width()} px, has {have}")
    w.t = ui.Tr("en")
    w.retranslate()
    assert not too_wide, "\n".join(too_wide)
