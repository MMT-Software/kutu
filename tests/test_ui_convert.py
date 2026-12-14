"""The Convert page: multiple files, per-file formats, cutting, size limits, queueing."""
import shutil
from pathlib import Path

import pytest

from kutu_app import engine
from kutu_app.ui import PAGE_HOME
from kutu_app.widgets import MAX_FILES


@pytest.fixture
def cv(window, pump):
    window.open_convert()
    pump()
    return window


def choose(pump, row, fmt):
    i = row.combo.findData(fmt)
    row.combo.setCurrentIndex(i)
    row.combo.activated.emit(i)
    pump()


def test_only_unsupported_files(cv, pump, tmp_path):
    junk = [tmp_path / "disk.iso", tmp_path / "notes.xyz"]
    for p in junk:
        p.write_bytes(b"x")
    cv.add_files(junk)
    pump()
    assert cv.cv_status.status.text() and not cv.cv_btn.isEnabled()


def test_single_unsupported_file(cv, pump, tmp_path):
    p = tmp_path / "disk.iso"
    p.write_bytes(b"x")
    cv.add_files([p])
    pump()
    assert cv.cv_status.status.text() and not cv.cv_btn.isEnabled()


def test_mixed_files_and_format_buttons(cv, pump, media, tmp_path):
    iso = tmp_path / "disk.iso"
    iso.write_bytes(b"x")
    cv.add_files([media / "transparent.webp", media / "song.wav", iso, media / "clip_b.mp4"])
    pump()
    kinds = {f["path"].name: f["kind"] for f in cv.files}
    assert kinds["song.wav"] == "audio" and kinds["clip_b.mp4"] == "video"
    cv.select_format("png")
    pump()
    assert cv.fmt_btns["png"].isChecked()
    row = next(r for r in cv.file_list.rows if r.f["kind"] == "audio")
    choose(pump, row, "flac")
    assert row.f["fmt"] == "flac"
    bad = next(r for r in cv.file_list.rows if r.f["path"].name == "disk.iso")
    assert not bad.combo.isEnabled()


def test_avif_on_the_convert_page(cv, pump, idle, tmp_path):
    """The AVIF images websites serve now: accepted, shown with a thumbnail, converted to PNG."""
    from PIL import Image
    src = tmp_path / "from the web.avif"
    Image.new("RGB", (400, 250), (40, 160, 220)).save(src, "AVIF")
    cv.add_files([src])
    pump(0.5)
    f = cv.files[0]
    assert f["kind"] == "image" and f.get("thumb") is not None
    choose(pump, cv.file_list.rows[0], "png")
    cv.start_selected()
    idle(cv)
    assert [p.suffix for p in Path(cv.outdir).rglob("*") if p.is_file()] == [".png"]


def test_file_limit(cv, pump, media, tmp_path):
    many = []
    for i in range(MAX_FILES + 2):
        p = tmp_path / f"img{i}.webp"
        shutil.copy(media / "transparent.webp", p)
        many.append(p)
    cv.add_files(many)
    pump()
    assert len(cv.files) == MAX_FILES and cv.cv_status.status.text()


def test_batch_runs_and_skips_unsupported(cv, pump, idle, media, tmp_path):
    iso = tmp_path / "disk.iso"
    iso.write_bytes(b"x")
    cv.add_files([media / "clip_b.mp4", media / "song.wav", media / "transparent.webp", iso])
    pump()
    for r in cv.file_list.rows:
        if r.f["kind"]:
            choose(pump, r, {"video": "mp3", "audio": "flac", "image": "png"}[r.f["kind"]])
    cv.start_selected()
    cv.go(PAGE_HOME)  # Home: results that finish while you're elsewhere arrive as a notice
    idle(cv)
    names = sorted(p.suffix for p in Path(cv.outdir).rglob("*") if p.is_file())
    assert names == [".flac", ".mp3", ".png"]
    assert cv.toasts.visible(), "a finished batch says so"


def test_row_cut_and_gif(cv, pump, idle, media):
    cv.add_files([media / "long_h264.mp4"])
    pump()
    choose(pump, cv.file_list.rows[0], "mp4")
    row = cv.file_list.rows[0]  # rows are rebuilt when a format changes
    row.cut_btn.click()
    pump()
    row.cut_from.setText("0:05")
    row.cut_to.setText("x")
    pump()
    assert not cv.cv_btn.isEnabled() and row.cut_to.property("bad")
    row.cut_to.setText("0:09")
    pump()
    assert cv.cv_btn.isEnabled()
    cv.start_selected()
    idle(cv)
    e = cv.history.entries[0]
    assert abs(engine.probe(cv.tools, Path(e["files"][0]))["duration"] - 4) < 0.3
    cv.files[0]["fmt"] = "gif"
    cv._refresh_cv()
    cv.start_selected()
    idle(cv)
    assert cv.history.entries[0]["files"][0].endswith(".gif")


def test_size_limit_convert(cv, pump, idle, media):
    cv.add_files([media / "long_h264.mp4", media / "song.wav"])
    pump()
    cv.select_format("mp4")
    choose(pump, next(r for r in cv.file_list.rows if r.f["kind"] == "audio"), "flac")
    cv.cv_fit.combo.setCurrentIndex(cv.cv_fit.combo.findData("custom"))
    cv.cv_fit.custom.setText("0.4")
    pump()
    assert not cv.cv_btn.isEnabled() and cv.cv_force.isVisible(), "too tight: refused unless 'anyway'"
    cv.cv_fit.custom.setText("3")
    pump()
    assert cv.cv_btn.isEnabled()
    cv.start_selected()
    idle(cv, 180)
    video = next(e for e in cv.history.entries if e["files"] and e["files"][0].endswith(".mp4"))
    assert Path(video["files"][0]).stat().st_size <= 3_000_000


def test_running_conversion_button(cv, pump, idle, media):
    cv.add_files([media / "long_h264.mp4"])
    pump()
    cv.select_format("mp3")
    cv.file_speed.setCurrentIndex(engine.SPEEDS.index(0.5))
    pump()
    cv.start_selected()
    pump(0.3)
    cv._cv_cooldown = False
    cv._update_cv_button()
    assert not cv.cv_btn.isEnabled(), "the running one can't be started twice"
    cv.select_format("m4a")
    pump()
    assert cv.cv_btn.isEnabled(), "a different format is a new job"
    idle(cv)


def test_keyboard_rows(cv, pump, media, qapp):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    cv.add_files([media / "clip_b.mp4", media / "song.wav"])
    pump()
    cv.drop.setFocus(Qt.TabFocusReason)
    pump()
    QTest.keyClick(cv.drop, Qt.Key_Down)
    pump()
    assert qapp.focusWidget() in cv.file_list.rows
    QTest.keyClick(qapp.focusWidget(), Qt.Key_Delete)
    pump()
    assert len(cv.files) == 1


def test_png_frame_from_a_video(cv, pump, idle, media):
    """Pick 'PNG frame', type a time, see that frame, save it into Images."""
    cv.add_files([media / "long_h264.mp4"])
    assert pump(10, lambda: cv.files[0].get("dur"))
    row = cv.file_list.rows[0]
    assert row.combo.itemData(1) == "frame", "first choice in a video's menu"
    choose(pump, row, "frame")
    row = cv.file_list.rows[0]
    assert row.frame_panel.isVisible() and row.cut_btn is None and cv.fs_field.isHidden()
    assert pump(10, lambda: cv.files[0].get("frame_pv")), "the preview of the first frame"
    first = cv.files[0]["frame_pv"]
    assert cv.cv_btn.main.text() == cv.t("cv_frame_go") and cv.cv_btn.isEnabled()
    row.frame_at.setText("nonsense")
    pump()
    assert not cv.cv_btn.isEnabled() and row.frame_at.property("bad")
    row.frame_at.setText("5:00")
    pump()
    assert cv.cv_btn.main.text() == cv.t("err_frame_late"), "the test video is one minute long"
    row.frame_at.setText("0:30")
    assert pump(10, lambda: cv.files[0].get("frame_pv") not in (None, first)), "the preview follows the time"
    assert cv.cv_btn.isEnabled() and "0:30" in cv.cv_btn.detail.text()
    cv.start_selected()
    idle(cv)
    got = [p for p in Path(cv.outdir).rglob("*") if p.is_file()]
    assert [p.name for p in got] == ["long_h264 [frame 0m30s].png"] and got[0].parent.name == "Images"


def test_frame_tip_only_while_the_list_is_empty(cv, pump, media):
    assert cv.cv_tip.isVisible() and cv.t("cv_frame") in cv.cv_tip.text()
    cv.add_files([media / "clip_b.mp4"])
    pump(0.3)
    assert cv.cv_tip.isHidden()
