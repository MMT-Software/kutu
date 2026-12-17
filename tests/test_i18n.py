"""Translations: every language has every text, with the same {placeholders} as English (a typo there would
crash Kutu), plural forms complete for the language, and nothing left in English by accident."""
import json
import re
import string

import pytest

from kutu_app.i18n import META, STRINGS, Tr, _lang_dir, languages, plural_form

LANGS = [l for l in STRINGS if l != "en"]
EN = STRINGS["en"]


def forms(v) -> list[str]:
    return list(v.values()) if isinstance(v, dict) else [v]


def fields(v) -> set[str]:
    return {f for s in forms(v) for _, f, _, _ in string.Formatter().parse(s) if f}


def test_every_file_is_valid_json_with_a_name():
    for f in sorted(_lang_dir().glob("*.json")):
        data = json.loads(f.read_text(encoding="utf-8"))  # a syntax error fails here, naming the file
        assert data.get("_meta", {}).get("name"), f"{f.name}: add \"_meta\": {{\"name\": \"<language in itself>\"}}"
    assert [c for c, _ in languages()][0] == "en"


@pytest.mark.parametrize("lang", LANGS)
def test_no_missing_or_extra_keys(lang):
    missing = sorted(set(EN) - set(STRINGS[lang]))
    extra = sorted(set(STRINGS[lang]) - set(EN))
    assert not missing, f"{lang} is missing: {missing}"
    assert not extra, f"{lang} has keys English doesn't (renamed?): {extra}"


@pytest.mark.parametrize("lang", list(STRINGS))
def test_placeholders_match_english(lang):
    bad = {k: (sorted(fields(EN[k])), sorted(fields(v))) for k, v in STRINGS[lang].items()
           if k in EN and fields(v) != fields(EN[k])}
    assert not bad, f"{lang}: placeholders differ from English (expected, found): {bad}"


@pytest.mark.parametrize("lang", list(STRINGS))
def test_texts_format_and_are_not_empty(lang):
    for k, v in STRINGS[lang].items():
        for s in forms(v):
            assert isinstance(s, str) and s.strip(), f"{lang}.{k} is empty"
            s.format(**{f: "x" for f in fields(s)})  # raises on a broken brace


@pytest.mark.parametrize("lang", list(STRINGS))
def test_plural_forms_complete(lang):
    """A text with plural forms needs every form the language uses, and each must contain {n}."""
    needed = {plural_form(lang, n) for n in range(0, 200)}
    for k, v in STRINGS[lang].items():
        if isinstance(v, dict):
            assert "n" in fields(EN[k]), f"{lang}.{k}: plural forms only work for texts with {{n}}"
            missing = needed - set(v)
            assert not missing or "other" in v, f"{lang}.{k} needs the forms {sorted(needed)} (missing {sorted(missing)})"
            for form, s in v.items():
                assert "{n}" in s or form == "one", f"{lang}.{k}[{form}] should show the number {{n}}"


@pytest.mark.parametrize("lang", LANGS)
def test_not_left_in_english(lang):
    """Same text as English is fine for names and formats ("MP4", "yt-dlp"), suspicious for sentences."""
    same = [k for k, v in STRINGS[lang].items() if v == EN.get(k)
            and any(len(re.findall(r"\b[a-z]{4,}\b", s)) >= 2 for s in forms(v))]
    assert not same, f"{lang} still has English sentences: {same}"


@pytest.mark.parametrize("lang, n, want", [
    ("ru", 1, "Конвертировать 1 файл"), ("ru", 3, "Конвертировать 3 файла"), ("ru", 5, "Конвертировать 5 файлов"),
    ("ru", 21, "Конвертировать 21 файл"), ("ru", 12, "Конвертировать 12 файлов"),
    ("en", 1, "1 video"), ("en", 2, "2 videos"), ("fr", 1, "1 vidéo"), ("fr", 2, "2 vidéos"),
])
def test_plural_choice(lang, n, want):
    key = "cv_go_many" if lang == "ru" else "n_videos"
    assert Tr(lang)(key, n=n) == want


def test_missing_text_falls_back_to_english(monkeypatch):
    monkeypatch.setitem(STRINGS, "xx", {"tagline": "x"})
    assert Tr("xx")("home") == EN["home"]


def test_language_names():
    assert META["tr"]["name"] == "Türkçe"


def test_straight_apostrophes():
    curly = {lang: [key for key, value in texts.items()
                    if any(re.search(r"[\u2018\u2019]", line) for line in forms(value))]
             for lang, texts in STRINGS.items()}
    assert not any(curly.values()), f"Use straight apostrophes in translations: {curly}"
