"""The installer script (Inno Setup only runs on Windows, so this checks its pieces): every language
has its Responsible use page, page titles and messages, and the files Inno Setup reads are UTF-8 with BOM."""
import re
from pathlib import Path

import pytest

DIR = Path(__file__).resolve().parent.parent / "installer"
ISS = (DIR / "kutu.iss").read_text(encoding="utf-8-sig")
LANGS = re.findall(r'^Name: "(\w+)"; MessagesFile: "[^"]+"; LicenseFile: "([^"]+)"', ISS, re.M)


def test_six_languages_each_with_responsible_use():
    assert len(LANGS) == 6
    for lang, lic in LANGS:
        f = DIR / lic
        assert f.read_bytes().startswith(b"\xef\xbb\xbf"), f"{lic} needs a UTF-8 BOM or Inno shows mojibake"
        text = f.read_text(encoding="utf-8-sig")
        assert text.count("•") == 3 and "github.com/MMT-Software/kutu/blob/main/LICENSE" in text, lic


@pytest.mark.parametrize("key", ["KutuOpen", "SameVersion", "NewerVersion", "WizardLicense", "LicenseLabel", "LicenseLabel3",
                                 "ConfirmUninstall"])
def test_every_language_has_every_message(key):
    missing = [lang for lang, _ in LANGS if not re.search(rf"^{lang}\.{key}=.+$", ISS, re.M)]
    assert not missing, f"{key} missing for {missing}"


def test_version_placeholders():
    for lang, _ in LANGS:
        same = re.search(rf"^{lang}\.SameVersion=(.+)$", ISS, re.M).group(1)
        newer = re.search(rf"^{lang}\.NewerVersion=(.+)$", ISS, re.M).group(1)
        assert "%1" in same and "%1" in newer and "%2" in newer, lang


def test_uninstall_question_names_kutu_and_keeps_files_line():
    """%1 is the app name; the second paragraph is the "your files stay" line."""
    for lang, _ in LANGS:
        msg = re.search(rf"^{lang}\.ConfirmUninstall=(.+)$", ISS, re.M).group(1)
        assert "%1" in msg and msg.count("%n%n") == 1, lang


def test_script_is_utf8_with_bom():
    assert (DIR / "kutu.iss").read_bytes().startswith(b"\xef\xbb\xbf")


def test_uninstall_never_wipes_the_whole_install_folder():
    """With /DIR or 'winget install --location', {app} can be any folder; deleting all of it could take
    someone's other files with it. Only Kutu's own subfolder and its runtime data folder are wiped."""
    wiped = re.findall(r'^Type: filesandordirs; Name: "([^"]+)"', ISS.split("[UninstallDelete]")[1].split("[")[0], re.M)
    assert "{app}" not in wiped and set(wiped) == {"{localappdata}\\Kutu", "{app}\\_internal"}


def test_shortcuts_match_kutus_taskbar_id():
    """Otherwise a pinned Kutu and the running Kutu show up as two taskbar icons."""
    ui = (DIR.parent / "kutu_app" / "ui.py").read_text(encoding="utf-8")
    app_id = re.search(r'SetCurrentProcessExplicitAppUserModelID\("([^"]+)"\)', ui).group(1)
    icons = [l for l in ISS.split("[Icons]")[1].split("\n[")[0].splitlines() if l.startswith("Name:")]
    assert len(icons) == 2 and all(f'AppUserModelID: "{app_id}"' in l for l in icons)


def test_updates_dont_bring_back_a_deleted_desktop_shortcut():
    desktop = next(l for l in ISS.splitlines() if l.startswith('Name: "{autodesktop}'))
    assert "Check: not IsUpdate" in desktop


def test_one_installer_at_a_time():
    assert re.search(r"^SetupMutex=\w+", ISS, re.M)
