"""Helper panel, repair isolation and remembered app update notices."""
from urllib.parse import parse_qs, urlsplit

from kutu_app import ui, updater, tools
from kutu_app.i18n import STRINGS


def test_equal_rows_with_repair_at_both_widths(window, monkeypatch, pump):
    w = window
    monkeypatch.setattr(tools.Tools, "can_install", staticmethod(lambda: True))
    monkeypatch.setattr(w.tools, "health", lambda name: "broken" if name == "ffmpeg" else "ready")
    for helper, version in zip(w.tools.helpers.values(), ("2026.12.12", "9.1", "2.9.9")):
        helper.version = version
    w.open_settings()
    rows = list(w.helper_rows.rows.values())
    for width in (980, 100):
        w.resize(width, 700)
        for lang in STRINGS:
            w.set_lang(lang)
            pump(0.05)
            assert rows[1].action.isVisible()
            assert len({r.height() for r in rows}) == 1
            assert rows[1].y() - rows[0].y() == rows[2].y() - rows[1].y()
            assert rows[1].action.geometry().center().y() == rows[1].rect().center().y()
            for row in rows:
                for item in (row.name, row.version, row.status, row.action):
                    if item.isVisible():
                        assert item.width() >= item.sizeHint().width(), (lang, item.text())
                        assert row.rect().contains(item.geometry())
                assert row.toolTip()
                if row.detail.text():
                    assert row.detail.fontMetrics().horizontalAdvance(row.detail.text()) <= row.detail.width()


def test_repair_single_pair_from_setup(window, monkeypatch, pump):
    w = window
    calls = []
    monkeypatch.setattr(tools.Tools, "can_install", staticmethod(lambda: True))
    monkeypatch.setattr(w.tools, "health", lambda k: "broken" if k == "ffmpeg" else "ready")
    def install(names, progress):
        calls.append(names)
        raise OSError("interrupted")
    monkeypatch.setattr(w.tools, "install", install)
    w.go(ui.PAGE_SETUP)
    w.gear_btn.click()
    assert w.stack.currentIndex() == ui.PAGE_SETTINGS
    repair = w.helper_rows.rows["ffmpeg"].action
    assert repair.isEnabled()
    repair.click()
    assert not repair.isEnabled()
    w.run_setup()
    assert pump(5, lambda: not w.bg_updating)
    assert calls == [["ffmpeg"]]
    assert repair.isEnabled() and w.upd_text[0] == "upd_failed"


def test_retry_probe_never_installs(window, monkeypatch, pump):
    w = window
    w.tools.unconfirmed.add("yt-dlp")
    monkeypatch.setattr(tools, "_version", lambda *args: "2026.11.23")
    monkeypatch.setattr(w.tools, "install", lambda *a: (_ for _ in ()).throw(AssertionError()))
    w.open_settings()
    w.helper_rows.rows["yt-dlp"].action.click()
    assert pump(3, lambda: not w.bg_updating)
    assert w.tools.helpers["yt-dlp"].version == "2026.11.23"
    assert w._helper_state("yt-dlp") == "ready"


def test_manual_check_and_language_change(window, monkeypatch, pump):
    w = window
    calls = []
    monkeypatch.setattr(w.tools, "missing_optional", lambda: [])
    def update(full, message, ready):
        calls.append(full)
        message("upd_ytdlp", "")
        ready()
        message("upd_ffmpeg_staged", "10.1")
        return ["yt-dlp"]
    monkeypatch.setattr(w.tools, "update", update)
    monkeypatch.setattr(updater, "check_release", lambda: (False, None))
    w.open_settings()
    w.set_update_btn.click()
    w.set_lang("tr")
    assert pump(5, lambda: not w.bg_updating and not w._app_checking)
    assert calls == [True]
    assert w.app_result.text() == w.t("hs_app_failed")
    assert w.helper_rows.rows["yt-dlp"].status.text() == w.t("hs_failed")
    assert "10.1" in w.helper_rows.rows["ffmpeg"].toolTip()
    assert w._helper_state("ffmpeg") == "staged"


def test_saved_version_cannot_install_offline(window, pump, monkeypatch):
    w = window
    w.settings.setValue("available_version", "88.0.0")
    w._restore_notice()
    w.go(ui.PAGE_SETUP)
    assert w.upd_wrap.isVisible() and not w.release.can_install
    monkeypatch.setattr(updater, "check_release", lambda: (False, None))
    w.upd_go.click()
    assert pump(3, lambda: not w._app_checking)
    assert w._cached_release and not w.release.can_install
    w._release_checked((True, updater.Release("89.0.0", "https://github.com/")))
    assert w.release.version == "89.0.0" and not w._cached_release
    w._release_checked((True, None))
    assert not w.settings.contains("available_version") and w.upd_wrap.isHidden()


def test_check_result_distinguishes_offline():
    assert updater.check_release(lambda _: (503, "")) == (False, None)
    assert updater.check_release(lambda _: (200, '{"tag_name":"v1.0.0"}')) == (True, None)


def test_diagnostics_are_opt_in_and_limited(window, monkeypatch):
    opened = []
    monkeypatch.setattr(ui.QDesktopServices, "openUrl", staticmethod(lambda url: opened.append(url.toString())))
    window.tools.helpers["ffmpeg"].version = "9.1"
    window.outdir = "private-folder"
    window.info_url = "https://private.example/secret"
    window.open_settings()
    assert not opened
    window.report_problem()
    body = parse_qs(urlsplit(opened[0]).query)["body"][0]
    assert "FFprobe 9.1" in body and "GPU setting" in body
    assert "Logs folder" in body and "errors.txt" in body and "private information" in body
    assert "private-folder" not in body and "private.example" not in body
    assert str(window.tools.bin) not in body


def test_checking_is_distinct_from_downloading(window, monkeypatch):
    w = window
    monkeypatch.setattr(w.tools, "health", lambda key: "ready")
    w.open_settings()
    rows = w.helper_rows.rows
    for event, key in (("upd_ytdlp", "yt-dlp"), ("_deno", "deno"), ("_ffcheck", "ffmpeg")):
        w._on_upd_msg(event, "")
        for name, row in rows.items():
            assert row.status.text() == w.t("hs_checking" if name == key else "hs_ready")
    w._on_upd_msg("upd_ffmpeg", "10.1")
    assert rows["ffmpeg"].status.text() == w.t("hs_updating")
    w._on_upd_msg("upd_ffmpeg_staged", "10.1")
    assert rows["ffmpeg"].status.text() == w.t("hs_staged")
    w._on_upd_msg("setup_downloading", "Deno")
    assert rows["deno"].status.text() == w.t("hs_updating")
    w._on_upd_msg("upd_deno_done", "")
    assert rows["deno"].status.text() == w.t("hs_ready")


def test_confirmed_notice_survives_failed_refresh(window, monkeypatch):
    w = window
    opened = []
    monkeypatch.setattr(updater, "installed_copy", lambda: False)
    monkeypatch.setattr(ui.QDesktopServices, "openUrl", staticmethod(lambda url: opened.append(url.toString())))
    rel = updater.Release("88.0.0", "https://github.com/MMT-Software/kutu/releases/tag/v88.0.0")
    w._release_checked((True, rel))
    w._release_checked((False, None))
    assert not w._cached_release and w.upd_go.text() == w.t("upd_app_get")
    w.upd_go.click()
    assert opened == [rel.page]


def test_busy_notice_explains_when_to_retry(window):
    w = window
    w._on_release(updater.Release("88.0.0", "https://github.com/"))
    w.bg_updating = True
    w._render_update_bar()
    assert not w.upd_go.isEnabled() and w.upd_label.toolTip() == w.t("upd_helpers_busy")
    w.bg_updating = False
    w._render_update_bar()
    assert w.upd_go.isEnabled() and not w.upd_label.toolTip()


def test_deferred_pair_offers_restart_in_both_places(window, monkeypatch):
    w = window
    monkeypatch.setattr(w.tools, "ffmpeg", None)
    monkeypatch.setattr(w.tools, "ffprobe", None)
    w.tools.deferred = True
    w.tools.bad.add("ffmpeg")
    w._refresh_setup_rows()
    w.open_settings()
    row = w.helper_rows.rows["ffmpeg"]
    assert row.status.text() == w.t("hs_deferred") and row.action.isHidden()
    assert "ffmpeg" not in w._setup_needed()
    assert w.setup_rows["ffmpeg"][1].text() == w.t("hs_deferred")


def test_slow_repair_footer_agrees_with_row(window, monkeypatch, pump):
    w = window
    # On Linux the helpers come from PATH, which Kutu ignores once it can install its own: keep the real ones
    found = {name: w.tools._find(name) for name in ("yt-dlp", "ffmpeg", "ffprobe", "deno")}
    monkeypatch.setattr(w.tools, "_find", found.get)
    monkeypatch.setattr(tools.Tools, "can_install", staticmethod(lambda: True))
    w.tools.bad.add("yt-dlp")

    def slow(names, progress):
        w.tools.bad.discard("yt-dlp")
        w.tools.unconfirmed.add("yt-dlp")

    monkeypatch.setattr(w.tools, "install", slow)
    monkeypatch.setattr(w.tools, "missing_optional", lambda: [])
    w.open_settings()
    w._helper_action("yt-dlp")
    assert pump(3, lambda: not w.bg_updating)
    assert w._helper_state("yt-dlp") == "unknown"
    assert w.t("helper_unconfirmed", names="yt-dlp") in w.tools_label.text()
