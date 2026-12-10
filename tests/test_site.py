"""The website in docs/: both languages stay in step and nothing they point to is missing."""
from html.parser import HTMLParser
from pathlib import Path

import pytest

from kutu_app import __version__

DOCS = Path(__file__).resolve().parent.parent / "docs"
PAGES = {"en": DOCS / "index.html", "tr": DOCS / "tr" / "index.html"}
DOWNLOAD = "https://github.com/MMT-Software/kutu/releases/latest/download/Kutu-Setup.exe"


class Page(HTMLParser):
    def __init__(self, path):
        super().__init__()
        self.path, self.lang, self.ids, self.links, self.local, self.details = path, None, [], [], [], 0
        self.feed(path.read_text(encoding="utf-8"))

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "html":
            self.lang = a.get("lang")
        if "id" in a:
            self.ids.append(a["id"])
        if tag == "details":
            self.details += 1
        for key in ("href", "src"):
            url = a.get(key)
            if not url:
                continue
            if url.startswith("https://"):
                self.links.append(url)
            elif not url.startswith("#"):
                self.local.append(url)


@pytest.fixture(scope="module")
def pages():
    return {lang: Page(p) for lang, p in PAGES.items()}


def test_languages(pages):
    assert pages["en"].lang == "en" and pages["tr"].lang == "tr"


def test_same_sections_and_questions(pages):
    assert pages["en"].ids == pages["tr"].ids
    assert pages["en"].details == pages["tr"].details


def test_same_outside_links(pages):
    def outside(p):
        return sorted(u for u in p.links if "mmt-software.github.io" not in u)
    assert outside(pages["en"]) == outside(pages["tr"])
    assert DOWNLOAD in pages["en"].links


@pytest.mark.parametrize("lang", list(PAGES))
def test_local_files_exist(pages, lang):
    page = pages[lang]
    for url in page.local:
        target = (page.path.parent / url).resolve()
        if url.endswith("/"):
            target = target / "index.html"
        assert target.is_file(), f"{lang}: {url} is missing"


@pytest.mark.parametrize("lang, label", [("en", "version"), ("tr", "sürüm")])
def test_download_button_shows_current_version(lang, label):
    # the button names the version, so a release that bumps __version__ must update the site too
    html = PAGES[lang].read_text(encoding="utf-8")
    assert f"{label} {__version__}</span>" in html, f"{lang}: download button doesn't say {label} {__version__}"


def test_jekyll_is_off():
    assert (DOCS / ".nojekyll").exists()
