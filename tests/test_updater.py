"""Kutu's own updates: reading GitHub's answer, the checks before anything runs, and the notice."""
import json
from pathlib import Path

import pytest

from kutu_app import __version__, tools, ui, updater
from kutu_app.tools import ChecksumError


def bump(v=__version__, i=1):
    p = list(map(int, v.split(".")))
    p[i] += 1
    return ".".join(map(str, p))


def release_json(tag, assets=None, **kw):
    base = "https://github.com/MMT-Software/kutu/releases/download/" + tag
    if assets is None:
        name = "Kutu-Setup.exe"  # the same name every release, so /releases/latest/download/Kutu-Setup.exe always works
        assets = [{"name": name, "browser_download_url": f"{base}/{name}"},
                  {"name": "SHA256SUMS", "browser_download_url": f"{base}/SHA256SUMS"}]
    return json.dumps({"tag_name": tag, "html_url": "https://github.com/MMT-Software/kutu/releases/tag/" + tag,
                       "assets": assets, **kw})


def fetch(text, code=200):
    return lambda url: (code, text)


@pytest.mark.parametrize("text, want", [("v1.2.3", (1, 2, 3)), ("1.0.0", (1, 0, 0)), ("v1.2", None), ("beta", None)])
def test_parse_version(text, want):
    assert updater.parse_version(text) == want


def test_newer_release_found():
    rel = updater.latest_release(fetch(release_json("v" + bump())))
    assert rel.version == bump() and rel.can_install and rel.installer_name == "Kutu-Setup.exe"


@pytest.mark.parametrize("text, code", [
    (release_json("v" + __version__), 200),        # same version
    (release_json("v0.0.1"), 200),                 # older
    (release_json("v" + bump(), prerelease=True), 200),
    (release_json("v" + bump(), draft=True), 200),
    ("<html>rate limited</html>", 403),
    ("not json", 200),
])
def test_nothing_to_offer(text, code):
    assert updater.latest_release(fetch(text, code)) is None


def test_installer_name_with_or_without_the_version():
    v = bump()
    for name in ("Kutu-Setup.exe", f"Kutu-Setup-{v}.exe"):
        base = "https://github.com/MMT-Software/kutu/releases/download/v" + v
        assets = [{"name": name, "browser_download_url": f"{base}/{name}"},
                  {"name": "SHA256SUMS", "browser_download_url": f"{base}/SHA256SUMS"}]
        rel = updater.latest_release(fetch(release_json("v" + v, assets)))
        assert rel.can_install and rel.installer_name == name
    assets = [{"name": "Kutu-Setup-evil.msi", "browser_download_url": "https://github.com/x/Kutu-Setup-evil.msi"}]
    assert not updater.latest_release(fetch(release_json("v" + v, assets))).can_install


def test_no_checksum_means_no_one_click_update():
    v = bump()
    assets = [{"name": f"Kutu-Setup-{v}.exe", "browser_download_url": "https://github.com/x/Kutu-Setup.exe"}]
    rel = updater.latest_release(fetch(release_json("v" + v, assets)))
    assert rel and not rel.can_install, "the notice still shows, but only as a link to the page"


def test_files_from_elsewhere_are_ignored():
    v = bump()
    assets = [{"name": f"Kutu-Setup-{v}.exe", "browser_download_url": "https://evil.example/Kutu-Setup.exe"},
              {"name": "SHA256SUMS", "browser_download_url": "https://github.com/x/SHA256SUMS"}]
    rel = updater.latest_release(fetch(release_json("v" + v, assets)))
    assert rel and not rel.can_install


@pytest.fixture
def fake_release(monkeypatch, kutu_home):
    """A release whose 'installer' is a few bytes; returns (release, bytes, set_checksum)."""
    payload = b"MZ pretend installer"
    rel = updater.Release(bump(), "https://github.com/x/page", "https://github.com/x/Kutu-Setup.exe",
                          f"Kutu-Setup-{bump()}.exe", "https://github.com/x/SHA256SUMS")
    monkeypatch.setattr(updater, "download", lambda url, dest, on_pct, cancelled=lambda: False:
                        (Path(dest).write_bytes(payload), on_pct(100)))
    state = {"sums": ""}
    monkeypatch.setattr(tools, "http_text", lambda url, timeout=15: (200, state["sums"]))
    return rel, payload, state


def test_installer_checked_before_use(fake_release):
    import hashlib
    rel, payload, state = fake_release
    state["sums"] = f"{hashlib.sha256(payload).hexdigest()}  {rel.installer_name}\n"
    path = updater.download_installer(rel, lambda p: None)
    assert path.read_bytes() == payload


def test_tampered_installer_is_refused_and_deleted(fake_release):
    rel, payload, state = fake_release
    state["sums"] = f"{'0' * 64}  {rel.installer_name}\n"
    with pytest.raises(ChecksumError):
        updater.download_installer(rel, lambda p: None)
    assert not list((Path(tools.data_dir()) / "updates").glob("*.exe"))


# ---------------------------------------------------------------- the notice in the window
@pytest.fixture
def with_release(window, pump):
    rel = updater.Release(bump(), "https://github.com/x/page", "https://github.com/x/i.exe",
                          f"Kutu-Setup-{bump()}.exe", "https://github.com/x/SHA256SUMS")
    window._on_release(rel)
    pump()
    return window, rel


def test_notice_shows_under_the_logo(with_release):
    w, rel = with_release
    assert w.upd_wrap.isVisible() and rel.version in w.upd_label.text()
    top = w.logo.mapTo(w, w.logo.rect().bottomLeft()).y()
    assert w.upd_wrap.mapTo(w, w.upd_wrap.rect().topLeft()).y() >= top


def test_not_installed_copy_opens_the_page(with_release, monkeypatch):
    w, rel = with_release
    opened = []
    monkeypatch.setattr(ui.QDesktopServices, "openUrl", staticmethod(lambda u: opened.append(u.toString())))
    monkeypatch.setattr(updater, "installed_copy", lambda: False)
    w.upd_go.click()
    assert opened == [rel.page]


def test_one_click_update_waits_for_jobs_then_installs(with_release, monkeypatch, pump, tmp_path):
    w, rel = with_release
    monkeypatch.setattr(updater, "installed_copy", lambda: True)
    w._render_update_bar()
    assert w.upd_go.text() == w.t("upd_app_go")
    installer = tmp_path / rel.installer_name
    installer.write_bytes(b"x")
    ran, quit_ = [], []
    monkeypatch.setattr(updater, "download_installer", lambda r, on_pct, cancelled=None: installer)
    monkeypatch.setattr(updater, "run_installer", lambda p: ran.append(p))
    monkeypatch.setattr(w, "_quit_for_update", lambda: quit_.append(1))
    w.queue.append({"id": "pretend"})  # something is still to do
    w.upd_go.click()
    pump()
    assert w.upd_state == "waiting" and not w.upd_go.isEnabled() and not ran
    w.queue.clear()
    w._resume_waiting_update()  # what the end of the last job does
    assert pump(5, lambda: ran), "the update started once the work was done"
    assert pump(2, lambda: quit_)
    assert w.upd_state == "installing" and w.settings.value("updated_from") == __version__


def test_failed_download_offers_retry(with_release, monkeypatch, pump):
    w, rel = with_release
    monkeypatch.setattr(updater, "installed_copy", lambda: True)

    def boom(*a, **k):
        raise ChecksumError("tampered")
    monkeypatch.setattr(updater, "download_installer", boom)
    monkeypatch.setattr(ui, "log_error", lambda *a, **k: None)  # expected failure, not a bug
    w.upd_go.click()
    assert pump(5, lambda: w.upd_state == "failed")
    assert w.upd_go.isVisible() and w.upd_go.text() == w.t("setup_retry")


def test_greeting_after_update(window, pump):
    from kutu_app.tools import data_dir
    w = window
    old = data_dir() / "updates" / "Kutu-Setup.exe"
    old.parent.mkdir(parents=True, exist_ok=True)
    old.write_bytes(b"x" * 1000)
    w.settings.setValue("updated_from", "0.9.0")
    w._greet_after_update()
    pump()
    assert any(__version__ in l.text() for t in w.toasts.visible() for l in t.findChildren(ui.QLabel))
    assert not w.settings.value("updated_from")
    assert not old.parent.exists(), "the downloaded installer isn't needed after the update"
    note = w.toasts.visible()[0]
    assert note.btn.icon().isNull(), "'What's new' opens the release notes: no folder icon"
    assert note._seconds >= 20, "a once-per-update note stays long enough to read and click"


@pytest.mark.skipif(not updater.IS_WIN, reason="Windows Authenticode")
def test_signature_literal_path(tmp_path):
    import os
    import shutil
    src = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    dest = tmp_path / "Kutu's [test] & copy.exe"
    shutil.copyfile(src, dest)
    status, subject = updater.signature(str(dest))
    assert status == "Valid" and subject


@pytest.mark.parametrize("mine", [("", ""), ("Valid", ""), ("Valid", "Kutu")])
def test_unverified_or_wrong_publisher_is_rejected(fake_release, monkeypatch, mine):
    import hashlib
    rel, payload, state = fake_release
    state["sums"] = f"{hashlib.sha256(payload).hexdigest()}  {rel.installer_name}"
    monkeypatch.setattr(updater.sys, "frozen", True, raising=False)
    monkeypatch.setattr(updater, "signature", lambda p: mine if p == updater.sys.executable else ("Valid", "Other"))
    with pytest.raises(ChecksumError):
        updater.download_installer(rel, lambda p: None)


@pytest.mark.skipif(not updater.IS_WIN, reason="Windows PowerShell")
def test_constrained_signature_and_unicode_publisher(monkeypatch):
    import os
    native = updater.subprocess.run
    prefix = "$ExecutionContext.SessionState.LanguageMode = 'ConstrainedLanguage'; "

    def constrained(cmd, **kw):
        script = cmd[-1].replace("[string]$s.SignerCertificate.Subject", "('Kutu ' + [char]287 + [char]305)")
        return native(cmd[:-1] + [prefix + script], **kw)

    monkeypatch.setattr(updater.subprocess, "run", constrained)
    src = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    assert updater.signature(str(src)) == ("Valid", "Kutu ğı")
