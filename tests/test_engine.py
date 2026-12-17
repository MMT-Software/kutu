"""Downloading, cutting, shrinking and converting, end to end with real yt-dlp/FFmpeg on generated media."""
import os
from pathlib import Path

import pytest

from kutu_app import engine
from kutu_app.tools import Tools


@pytest.fixture(scope="module")
def tools():
    return Tools()


@pytest.fixture
def run(tools):
    """run(fn) -> (files, log lines); fn gets the Runner."""
    def go(fn, expect_error=False):
        logs = []
        r = engine.Runner(on_log=logs.append, on_progress=lambda p, k: None)
        try:
            return fn(r), logs
        except engine.KutuError as e:
            if expect_error:
                raise
            key = e.key
        # show what yt-dlp/FFmpeg actually said, not just "err_generic"
        pytest.fail(f"{key}\n--- last log lines ---\n" + "\n".join(logs[-40:]), pytrace=False)
    return go


def dur(tools, f):
    return engine.probe(tools, Path(f))["duration"]


def encodes(logs):
    return sum(1 for l in logs if l.startswith("$") and "-progress pipe:1" in l)


# ---------------------------------------------------------------- cutting
def test_download_cut(run, tools, server, tmp_path):
    f, _ = run(lambda r: engine.download_video(r, tools, f"{server}/long_h264.mp4", tmp_path, cut=(5.0, 12.5)))
    assert abs(dur(tools, f[0]) - 7.5) < 0.2


def test_download_cut_to_end_at_2x(run, tools, server, tmp_path):
    f, _ = run(lambda r: engine.download_video(r, tools, f"{server}/long_h264.mp4", tmp_path, cut=(50.0, None), speed=2.0))
    assert abs(dur(tools, f[0]) - 5.0) < 0.2


def test_download_audio_cut(run, tools, server, tmp_path):
    f, _ = run(lambda r: engine.download_audio(r, tools, f"{server}/long_h264.mp4", tmp_path, fmt="mp3", cut=(10.0, 20.0)))
    assert f[0].suffix == ".mp3" and abs(dur(tools, f[0]) - 10) < 0.2


def test_cut_and_speed_is_one_encode(run, tools, server, tmp_path, monkeypatch):
    monkeypatch.setattr(engine, "use_sections", lambda *a: False)  # whole download, then cut locally
    f, logs = run(lambda r: engine.download_video(r, tools, f"{server}/long_h264.mp4", tmp_path, cut=(5, 35), speed=1.5))
    assert abs(dur(tools, f[0]) - 20) < 0.3
    assert encodes(logs) == 1


@pytest.mark.parametrize("fmt, cut, want", [("mp4", (5, 9), 4), ("mp3", (1.5, 4), 2.5), ("mkv", None, 60), ("gif", (2, 3), 1)])
def test_convert(run, tools, media, tmp_path, fmt, cut, want):
    f, _ = run(lambda r: engine.convert_file(r, tools, media / "long_h264.mp4", fmt, tmp_path, 1.0, cut))
    assert f[0].suffix == "." + fmt and abs(dur(tools, f[0]) - want) < 0.3


def test_cut_past_the_end_is_refused(run, tools, media, tmp_path):
    with pytest.raises(engine.KutuError) as e:
        run(lambda r: engine.convert_file(r, tools, media / "long_h264.mp4", "mp4", tmp_path, 1.0, (70, 80)), True)
    assert e.value.key


@pytest.mark.parametrize("name", ["odd_size.mp4", "green_vp9.webm"])
def test_unusual_sources_convert(run, tools, media, tmp_path, name):
    for fmt in ("mp4", "gif"):
        f, _ = run(lambda r: engine.convert_file(r, tools, media / name, fmt, tmp_path / fmt, 1.0, None))
        assert f[0].stat().st_size > 0


_SINE = ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000"]
_PICTURE = ["-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25"]
# How to make a 2-second sample of each input format added in 1.0.2 (FFmpeg picks the container from the extension)
NEW_INPUTS = {
    ".aiff": (_SINE, ["-c:a", "pcm_s16be"]),
    ".aif": (_SINE, ["-c:a", "pcm_s16be"]),
    ".caf": (_SINE, ["-c:a", "alac"]),
    ".amr": (_SINE, ["-ar", "8000", "-ac", "1", "-c:a", "libopencore_amrnb", "-b:a", "12.2k"]),
    ".ac3": (_SINE, ["-c:a", "ac3"]),
    ".mka": (_SINE, ["-c:a", "flac"]),
    ".oga": (_SINE, ["-c:a", "libvorbis"]),
    ".mpg": (_PICTURE + _SINE, ["-c:v", "mpeg2video", "-c:a", "mp2"]),
    ".mpeg": (_PICTURE + _SINE, ["-c:v", "mpeg2video", "-c:a", "mp2"]),
    ".vob": (_PICTURE + _SINE, ["-c:v", "mpeg2video", "-c:a", "ac3"]),
    ".mts": (_PICTURE + _SINE, ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "ac3"]),
    ".m2ts": (_PICTURE + _SINE, ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "ac3"]),
    ".ogv": (_PICTURE + _SINE, ["-c:v", "libtheora", "-c:a", "libvorbis"]),
}


@pytest.mark.parametrize("ext", sorted(NEW_INPUTS))
def test_new_audio_and_video_inputs_convert(run, tools, tmp_path, ext):
    """Each of these is accepted by Convert, so each must really convert: audio to MP3, video to MP4."""
    import subprocess
    inp, out = NEW_INPUTS[ext]
    src = tmp_path / f"sample{ext}"
    made = subprocess.run([tools.ffmpeg, "-y", "-v", "error", *inp, "-t", "2", *out, str(src)], capture_output=True)
    if made.returncode != 0:  # e.g. a Linux FFmpeg without the AMR encoder: nothing to convert from
        pytest.skip(f"this FFmpeg can't make a {ext} sample: {made.stderr.decode(errors='replace')[-200:]}")
    kind = engine.kind_of(src)
    assert kind == ("video" if inp is not _SINE and _PICTURE[3] in inp else "audio")
    fmt = "mp3" if kind == "audio" else "mp4"
    f, _ = run(lambda r: engine.convert_file(r, tools, src, fmt, tmp_path / "out", 1.0, None))
    assert f[0].suffix == "." + fmt and abs(dur(tools, f[0]) - 2) < 0.3


@pytest.mark.parametrize("target", ["png", "jpg", "webp"])
def test_avif_converts(run, tools, tmp_path, target):
    """AVIF images (common on websites now) go through Pillow, which reads them on its own."""
    from PIL import Image
    src = tmp_path / "picture.avif"
    Image.new("RGBA", (320, 200), (255, 120, 0, 160)).save(src, "AVIF")
    assert engine.kind_of(src) == "image"
    f, _ = run(lambda r: engine.convert_file(r, tools, src, target, tmp_path / "out", 1.0, None))
    with Image.open(f[0]) as im:
        assert f[0].suffix == "." + target and im.size == (320, 200)


def test_every_accepted_extension_is_tested():
    """Adding an extension to Convert without a real conversion test for it should fail here."""
    original = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff", ".ico", ".jfif",
                ".mp3", ".wav", ".m4a", ".aac", ".ogg", ".opus", ".flac", ".wma",
                ".mp4", ".mkv", ".webm", ".mov", ".avi", ".flv", ".wmv", ".m4v", ".3gp", ".ts"}
    tested = original | set(NEW_INPUTS) | {".avif"}
    assert engine.IMAGE_EXT | engine.AUDIO_EXT | engine.VIDEO_EXT == tested


def test_image_with_transparency(run, tools, media, tmp_path):
    f, _ = run(lambda r: engine.convert_file(r, tools, media / "transparent.webp", "png", tmp_path, 1.0, None))
    assert f[0].suffix == ".png"


# ---------------------------------------------------------------- shrinking
@pytest.mark.parametrize("mb, cut, speed", [(10, None, 1.0), (3, None, 1.0), (2, (5, 35), 2.0)])
def test_fit_stays_under_the_limit(run, tools, media, tmp_path, mb, cut, speed):
    f, _ = run(lambda r: engine.convert_file(r, tools, media / "long_h264.mp4", "mp4", tmp_path, speed, cut, mb))
    assert f[0].stat().st_size <= mb * 1_000_000


def test_fit_too_small_is_refused(run, tools, media, tmp_path):
    with pytest.raises(engine.KutuError):
        run(lambda r: engine.convert_file(r, tools, media / "long_h264.mp4", "mp4", tmp_path, 1.0, None, 0.5), True)


@pytest.mark.parametrize("mb", [0.3, 0.5])
def test_fit_too_small_forced_still_fits(run, tools, media, tmp_path, mb):
    f, _ = run(lambda r: engine.convert_file(r, tools, media / "long_h264.mp4", "mp4", tmp_path, 1.0, None, mb, force=True))
    assert f[0].stat().st_size <= mb * 1_000_000


@pytest.mark.parametrize("fmt", ["mp3", "m4a", "opus"])
def test_fit_audio(run, tools, media, tmp_path, fmt):
    f, _ = run(lambda r: engine.convert_file(r, tools, media / "long_h264.mp4", fmt, tmp_path, 1.0, None, 0.2, force=True))
    assert f[0].stat().st_size <= 200_000


def test_already_small_enough_is_not_reencoded(run, tools, media, tmp_path):
    f, logs = run(lambda r: engine.convert_file(r, tools, media / "clip_b.mp4", "mp4", tmp_path, 1.0, None, 50))
    assert f[0].stat().st_size <= 50_000_000 and any("Already" in l for l in logs)


def test_download_fit(run, tools, server, tmp_path):
    f, _ = run(lambda r: engine.download_video(r, tools, f"{server}/long_h264.mp4", tmp_path, fit_mb=4))
    assert f[0].stat().st_size <= 4_000_000


# ---------------------------------------------------------------- pure helpers
@pytest.mark.parametrize("text, want", [("0:05", 5), ("1:02:03", 3723), ("12,5", 12.5), ("", None)])
def test_time_parsing(text, want):
    assert engine.parse_time(text) == want


@pytest.mark.parametrize("text, want", [("90", 90), ("90:00", 5400), ("1:30.5", 90.5), ("1:59:59", 7199)])
def test_time_parsing_keeps_what_people_type(text, want):
    assert engine.parse_time(text) == want


@pytest.mark.parametrize("text", ["abc", "1:2:3:4", "-5", "1:-2", "1:90", "1:99:99", "1:60", "1.5:30", "1:30.5:00"])
def test_time_parsing_rejects(text):
    with pytest.raises(ValueError):
        engine.parse_time(text)


@pytest.mark.parametrize("cut, duration, want", [
    ((5, 70), 60, (5, None)),        # an end past the end means "to the end"
    ((0, None), 60, None),           # the whole thing
    ((None, 10), 60, (0.0, 10)),
])
def test_check_cut(cut, duration, want):
    assert engine.check_cut(cut, duration) == want


@pytest.mark.parametrize("cut, key", [((10, 5), "err_cut_range"), ((70, None), "err_cut_past")])
def test_check_cut_errors(cut, key):
    with pytest.raises(engine.KutuError) as e:
        engine.check_cut(cut, 60)
    assert e.value.key == key


# ---------------------------------------------------------------- custom file names
@pytest.mark.parametrize("typed, want", [("Intro_Swoosh", "Intro_Swoosh"), ("Intro_Swoosh.mp3", "Intro_Swoosh"),
                                         ("clip.MP4", "clip"), (" Walter_White_Phone ", "Walter_White_Phone"),
                                         ("v1.2 final", "v1.2 final"), ("", "")])
def test_custom_stem(typed, want):
    assert engine.custom_stem(typed) == want


def test_custom_dest_is_windows_safe_and_never_overwrites(tmp_path):
    assert engine.custom_dest(tmp_path, 'Intro: "best"?', "mp4").name == "Intro best.mp4"
    assert engine.custom_dest(tmp_path, "CON", "mp3").name == "_CON.mp3"
    (tmp_path / "Outro_Music.mp3").write_bytes(b"x")
    assert engine.custom_dest(tmp_path, "Outro_Music.mp3", "mp3").name == "Outro_Music (2).mp3"


def test_download_with_custom_name(run, tools, server, tmp_path):
    def go(r):
        r.resolution = ""
        files = engine.download_video(r, tools, f"{server}/clip_b.mp4", tmp_path, name="Intro_Particles")
        return files, r.resolution
    (f, res), _ = run(go)
    assert f[0].name == "Intro_Particles.mp4" and res == "360p"
    a, _ = run(lambda r: engine.download_audio(r, tools, f"{server}/clip_b.mp4", tmp_path / "a", fmt="mp3",
                                               name="Minecraft_Hit_Sound.wav"))
    assert a[0].name == "Minecraft_Hit_Sound.mp3"


# ---------------------------------------------------------------- quality names
@pytest.mark.parametrize("w, h, want", [
    (1920, 1080, "1080p"), (1280, 720, "720p"), (3840, 2160, "4K"), (7680, 4320, "8K"),
    (1920, 864, "1080p"), (1280, 576, "720p"), (854, 384, "480p"), (1920, 800, "1080p"),  # wider than 16:9
    (1080, 1920, "1080p"), (720, 1280, "720p"),  # vertical Shorts and TikToks
    (1440, 1080, "1080p"), (1080, 1080, "1080p"),  # 4:3 and square
    (3840, 1600, "4K"), (641, 361, "360p"),  # ultra-wide 4K, and an odd size near a standard one
    (1000, 1000, "1000p"),  # far from every standard: the real height
])
def test_quality_label_matches_youtube(w, h, want):
    """YouTube calls a 1920x864 video 1080p; Kutu once said 864p, which confused people comparing the two."""
    assert engine.quality_label(w, h) == want


def test_summary_names_wide_qualities_like_youtube():
    fmts = [{"format_id": str(i), "width": w, "height": h, "vcodec": "avc1.64", "acodec": "none", "tbr": 1000}
            for i, (w, h) in enumerate([(1920, 864), (1280, 576), (854, 384)])]
    fmts.append({"format_id": "a", "vcodec": "none", "acodec": "mp4a.40.2", "abr": 128})
    s = engine.summarize({"title": "Wide", "duration": 60, "formats": fmts})
    assert [h for h, _, _ in s["heights"]] == [864, 576, 384], "what gets downloaded doesn't change"
    assert [s["labels"][h] for h, _, _ in s["heights"]] == ["1080p", "720p", "480p"]


def test_shrinking_a_wide_video_keeps_youtubes_quality_names(run, tools, tmp_path):
    """'≈ 480p' on the button means what YouTube means: a wide 1920x864 video fits inside 854x480."""
    import subprocess
    src = tmp_path / "wide.mp4"
    subprocess.run([tools.ffmpeg, "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=1920x864:rate=25",
                    "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000", "-t", "10", "-c:v", "libx264",
                    "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", str(src)], check=True)
    assert engine.quality_label(1920, 864) == "1080p"
    f, _ = run(lambda r: engine.convert_file(r, tools, src, "mp4", tmp_path / "out", 1.0, None, 2))
    p = engine.probe(tools, f[0])
    label = engine.quality_label(p["w"], p["h"])
    tier = int(label[:-1])
    assert tier < 1080, "2 MB for 10 s needs a lower quality"
    assert p["w"] == round(tier * 16 / 9 / 2) * 2, "the width fills that quality's 16:9 frame (1280 for 720p)"
    assert abs(p["w"] / p["h"] - 1920 / 864) < 0.02, "and the picture keeps its shape"
    assert f[0].stat().st_size <= engine.fit_limit(2)


# ---------------------------------------------------------------- dubs and subtitles
def yt_like_info(server: str) -> dict:
    """What yt-dlp says about a YouTube video with a dub and subtitles, pointing at the local test server.
    YouTube marks each audio track in its link: acont=original, dubbed (people) or dubbed-auto (AI)."""
    import time
    return {
        "id": "dubtest", "title": "Dub test", "extractor": "generic", "extractor_key": "Generic",
        "webpage_url": f"{server}/dub_video.mp4", "duration": 4.0, "_kutu_fetched": time.time(),
        "formats": [
            {"format_id": "v", "url": f"{server}/dub_video.mp4", "ext": "mp4", "protocol": "http",
             "vcodec": "avc1.64001e", "acodec": "none", "width": 640, "height": 360, "tbr": 300},
            {"format_id": "a-en", "url": f"{server}/dub_en.m4a?xtags=acont%3Doriginal%3Alang%3Den", "ext": "m4a",
             "protocol": "http", "vcodec": "none", "acodec": "mp4a.40.2", "language": "en",
             "language_preference": 10, "abr": 128, "tbr": 128, "format_note": "English original (default), medium"},
            {"format_id": "a-es", "url": f"{server}/dub_es.m4a?xtags=acont%3Ddubbed-auto%3Alang%3Des", "ext": "m4a",
             "protocol": "http", "vcodec": "none", "acodec": "mp4a.40.2", "language": "es",
             "language_preference": -1, "abr": 160, "tbr": 160, "format_note": "Spanish, medium"},
        ],
        "subtitles": {"en": [{"url": f"{server}/dub.en.srt", "ext": "srt", "name": "English"}]},
        "automatic_captions": {},
        # like YouTube: the biggest size is listed but missing (old videos have no maxresdefault)
        "thumbnails": [{"url": f"{server}/transparent.webp", "width": 300, "height": 200, "preference": -10},
                       {"url": f"{server}/maxresdefault.jpg", "width": 1280, "height": 720, "preference": 0}],
    }


def sample_rate(tools, path) -> int:
    import subprocess
    out = subprocess.run([tools.ffprobe, "-v", "error", "-select_streams", "a:0", "-show_entries",
                          "stream=sample_rate", "-of", "csv=p=0", str(path)], capture_output=True, text=True).stdout
    return int(out.strip())


def test_audio_tracks_and_subtitle_options():
    info = yt_like_info("http://x")
    info["formats"].append({"format_id": "a-de", "url": "http://x/de?xtags=acont%3Ddubbed", "vcodec": "none",
                            "acodec": "opus", "language": "de", "format_note": "German, medium"})
    info["formats"].append({"format_id": "a-desc", "url": "http://x/d?xtags=acont%3Ddescriptive", "vcodec": "none",
                            "acodec": "opus", "language": "fr", "format_note": "French descriptive"})
    assert [(a["lang"], a["kind"], a["name"]) for a in engine.audio_tracks(info)] == [
        ("en", "original", "English"), ("de", "dubbed", "German"), ("es", "ai", "Spanish")]  # no audio description
    one = yt_like_info("http://x")
    one["formats"] = one["formats"][:2]
    assert engine.audio_tracks(one) == [], "one language: nothing to pick"

    info["subtitles"]["live_chat"] = [{"url": "x"}]
    info["automatic_captions"] = {
        "en-orig": [{"url": "a", "name": "English (Original)"}], "en": [{"url": "a", "name": "English"}],
        "tr": [{"url": "b", "name": "Turkish"}], "ja": [{"url": "c", "name": "Japanese"}],
        "tr-en": [{"url": "d", "name": "Turkish from English"}],  # an uploaded one translated: skipped here
    }
    got = [(s["key"], s["lang"], s["kind"]) for s in engine.subtitle_options(info)]
    assert got == [("en", "en", "uploaded"), ("en-orig", "en", "auto"), ("tr", "tr", "translated"),
                   ("ja", "ja", "translated")]
    info["automatic_captions"] = {"tr-en": [{"url": "d", "name": "Turkish from English"}]}
    assert [(s["key"], s["lang"], s["kind"]) for s in engine.subtitle_options(info)] == [
        ("en", "en", "uploaded"), ("tr-en", "tr", "translated")], "no auto-generated one: translations of uploaded"


def test_size_estimate_uses_the_original_language(server):
    """The Spanish dub here has the higher bitrate; the estimate used to pick it just for that."""
    s = engine.summarize(yt_like_info(server))
    assert s["audio_bytes"] == pytest.approx(128 * 1000 / 8 * 4, rel=0.01)


def test_shift_srt_follows_cut_and_speed():
    src = ("1\n00:00:01,000 --> 00:00:03,000\n​ Hi ​\n\n"
           "2\n00:00:03,000 --> 00:00:04,000\nHi\n\n"  # the same words again: one longer line
           "3\n00:00:10,500 --> 00:00:12,000\nlater\n\n4\n00:00:20,000 --> 00:00:21,000\ngone\n")
    assert engine.shift_srt(src) == ("1\n00:00:01,000 --> 00:00:04,000\nHi\n\n"
                                     "2\n00:00:10,500 --> 00:00:12,000\nlater\n\n"
                                     "3\n00:00:20,000 --> 00:00:21,000\ngone\n\n")
    assert engine.shift_srt(src, (2, 11), 2.0) == ("1\n00:00:00,000 --> 00:00:01,000\nHi\n\n"
                                                   "2\n00:00:04,250 --> 00:00:04,500\nlater\n\n")
    rolling = ("1\n00:00:00,000 --> 00:00:04,000\none\n\n2\n00:00:02,000 --> 00:00:06,000\ntwo\n\n"
               "3\n00:00:04,000 --> 00:00:08,000\nthree\n")
    assert engine.shift_srt(rolling, rolling=True) == ("1\n00:00:00,000 --> 00:00:02,000\none\n\n"
                                                       "2\n00:00:02,000 --> 00:00:04,000\ntwo\n\n"
                                                       "3\n00:00:04,000 --> 00:00:08,000\nthree\n\n")
    assert engine.shift_srt("nothing useful") == ""


def test_muxed_dub(run, tools, server, tmp_path):
    info = yt_like_info(server)
    info["formats"][0].update(url=f"{server}/clip_b.mp4", acodec="mp4a", language="en")
    assert engine.pick_streams(info, 360, True) == "v"
    assert engine.pick_streams(info, 360, True, "es") == "v+a-es"
    files, _ = run(lambda r: engine.download_video(r, tools, info["webpage_url"], tmp_path,
                                                   info=info, audio_lang="es"))
    assert sample_rate(tools, files[0]) == 22050


def test_download_with_dub_and_subtitles(run, tools, server, tmp_path):
    info = yt_like_info(server)
    s = engine.summarize(info)
    sub = s["subs"][0]
    f, _ = run(lambda r: engine.download_video(r, tools, info["webpage_url"], tmp_path, info=info, cut=(1, 3),
                                               name="Dubbed", audio_lang="es", sub=sub))
    assert f[0].name == "Dubbed.mp4" and sample_rate(tools, f[0]) == 22050, "the Spanish dub"
    srt = tmp_path / "Dubbed.srt"
    assert srt.read_text(encoding="utf-8") == ("1\n00:00:00,000 --> 00:00:00,500\nHello there\n\n"
                                               "2\n00:00:01,000 --> 00:00:02,000\nSecond line\n\n"), "timed to the clip"
    f, _ = run(lambda r: engine.download_video(r, tools, info["webpage_url"], tmp_path, info=info, name="Plain"))
    assert sample_rate(tools, f[0]) == 48000 and not (tmp_path / "Plain.srt").exists(), "original, no subtitles"
    a, _ = run(lambda r: engine.download_audio(r, tools, info["webpage_url"], tmp_path / "a", fmt="m4a", info=info,
                                               audio_lang="es"))
    assert sample_rate(tools, a[0]) == 22050, "a dub works for audio downloads too"


def test_missing_subtitles_still_save_the_video(run, tools, server, tmp_path):
    info = yt_like_info(server)
    info["subtitles"] = {"fr": [{"url": f"{server}/nope.fr.srt", "ext": "srt", "name": "French"}]}
    sub = engine.subtitle_options(info)[0]

    def go(r):
        files = engine.download_video(r, tools, info["webpage_url"], tmp_path, info=info, name="NoSubs", sub=sub)
        return files, r.subs_missing
    (f, missing), _ = run(go)
    assert f[0].name == "NoSubs.mp4" and missing and not (tmp_path / "NoSubs.srt").exists()


def test_burned_in_subtitles(run, tools, server, tmp_path):
    """Burned in: the words are part of the picture, and no SRT is left next to it. The work folder can
    have spaces and an apostrophe in its path (FFmpeg's subtitles filter is picky about those)."""
    import subprocess
    from PIL import Image, ImageChops
    info = yt_like_info(server)
    sub = engine.summarize(info)["subs"][0]
    out = tmp_path / "it's a folder"
    work = tmp_path / "Mert's PC" / "work"
    work.mkdir(parents=True)
    real = engine.new_work_dir
    engine.new_work_dir = lambda: Path(__import__("tempfile").mkdtemp(dir=work))
    try:
        burned, _ = run(lambda r: engine.download_video(r, tools, info["webpage_url"], out, info=info, name="Burned",
                                                        sub=sub, burn=True))
    finally:
        engine.new_work_dir = real
    plain, _ = run(lambda r: engine.download_video(r, tools, info["webpage_url"], out, info=info, name="Plain"))
    assert not list(out.glob("*.srt"))

    def frame(p):
        png = tmp_path / (p.stem + ".png")
        subprocess.run([tools.ffmpeg, "-v", "error", "-y", "-ss", "1", "-i", str(p), "-frames:v", "1", str(png)],
                       check=True)
        return Image.open(png).convert("L")
    diff = ImageChops.difference(frame(burned[0]), frame(plain[0]))
    w, h = diff.size
    assert diff.crop((0, h * 2 // 3, w, h)).getbbox(), "text at the bottom of the picture"
    assert not diff.point(lambda v: 255 if v > 40 else 0).crop((0, 0, w, h // 2)).getbbox(), "and only there"


# ---------------------------------------------------------------- thumbnails and covers
def test_save_thumbnail(server, tmp_path):
    from PIL import Image
    info = yt_like_info(server)
    assert engine.thumb_candidates(info)[0].endswith("maxresdefault.jpg"), "biggest first"
    p = engine.save_thumbnail(info, tmp_path)
    assert p.name == "Dub test [thumbnail].jpg", "the missing big one was skipped, the WebP saved as JPG"
    with Image.open(p) as im:
        assert im.format == "JPEG" and im.size == (300, 200)
    assert engine.save_thumbnail(info, tmp_path, "My thumb.png").name == "My thumb.jpg", "your name, as a JPG"
    assert engine.save_thumbnail(info, tmp_path).name == "Dub test [thumbnail] (2).jpg", "never overwrites"
    info["thumbnails"] = [{"url": f"{server}/nope.jpg"}]
    with pytest.raises(engine.KutuError):
        engine.save_thumbnail(info, tmp_path)


def has_cover(tools, path) -> bool:
    import json
    import subprocess
    out = subprocess.run([tools.ffprobe, "-v", "error", "-show_entries", "stream=codec_type:stream_disposition=attached_pic",
                          "-of", "json", str(path)], capture_output=True, text=True).stdout
    return any(s.get("codec_type") == "video" and s.get("disposition", {}).get("attached_pic")
               for s in json.loads(out).get("streams", []))


@pytest.mark.parametrize("fmt, cover", [("mp3", True), ("m4a", True), ("wav", False)])
def test_audio_downloads_get_the_thumbnail_as_cover(run, tools, server, tmp_path, fmt, cover):
    """MP3 and M4A get the video's thumbnail as their cover (music players and File Explorer show it)."""
    info = yt_like_info(server)
    a, _ = run(lambda r: engine.download_audio(r, tools, info["webpage_url"], tmp_path, fmt=fmt, info=info))
    assert a[0].suffix == "." + fmt and has_cover(tools, a[0]) == cover
    assert sample_rate(tools, a[0]) == 48000, "the sound is untouched"
    cut, _ = run(lambda r: engine.download_audio(r, tools, info["webpage_url"], tmp_path, fmt=fmt, info=info,
                                                 cut=(1, 3), speed=1.5))
    assert has_cover(tools, cut[0]) == cover, "also when Kutu cuts and re-encodes it"


def test_mp4_downloads_get_the_thumbnail_as_cover(run, tools, server, tmp_path):
    """File Explorer shows the video's own thumbnail. Only MP4 (checked in DaVinci Resolve: imports normally)."""
    info = yt_like_info(server)

    def get(**kw):
        files, _ = run(lambda r: engine.download_video(r, tools, info["webpage_url"], tmp_path, info=info, **kw))
        return files[0]
    mp4 = get(name="with cover")
    p = engine.probe(tools, mp4)
    assert has_cover(tools, mp4) and (p["v"], p["w"], p["h"]) == ("h264", 640, 360), "the picture is still the video"
    assert sample_rate(tools, mp4) == 48000, "and the sound is still there"
    assert not has_cover(tools, get(name="mkv", fmt="mkv")), "MKV and MOV weren't checked in editors"
    assert has_cover(tools, get(name="clip", cut=(1, 3), speed=2.0)), "clips too"


def test_no_cover_when_shrinking_to_a_size(run, tools, server, tmp_path):
    """A cover adds 100-300 KB, which could push a file over a limit like Discord's."""
    info = yt_like_info(server)
    v, _ = run(lambda r: engine.download_video(r, tools, info["webpage_url"], tmp_path, info=info, fit_mb=10))
    a, _ = run(lambda r: engine.download_audio(r, tools, info["webpage_url"], tmp_path, fmt="mp3", info=info,
                                               fit_mb=10))
    assert not has_cover(tools, v[0]) and not has_cover(tools, a[0])


# ---------------------------------------------------------------- channels
def channel_info(server) -> dict:
    """Shaped like what yt-dlp returns for youtube.com/@name: the tabs nested, the newest videos in each."""
    pic = f"{server}/transparent.webp"

    def rows(n, prefix):
        return [{"_type": "url", "id": f"{prefix}{i}", "title": f"{prefix.title()} number {i}", "duration": 60 + i,
                 "url": f"{server}/clip_b.mp4" if i % 2 else f"{server}/odd_size.mp4",
                 "thumbnails": [{"url": pic, "width": 336, "height": 188}]} for i in range(n)]
    base = {"channel": "Test Channel", "channel_id": "UC123", "uploader_id": "@testchannel",
            "thumbnails": [{"id": "0", "url": pic + "?banner-small", "width": 1060, "height": 175},
                           {"id": "5", "url": pic + "?banner-big", "width": 2560, "height": 424},
                           {"id": "7", "url": pic + "?avatar-900", "width": 900, "height": 900},
                           {"id": "banner_uncropped", "url": pic + "?banner"},
                           {"id": "avatar_uncropped", "url": pic + "?avatar"}]}
    return dict(base, _type="playlist", id="@testchannel", title="Test Channel",
                webpage_url="https://www.youtube.com/@testchannel", entries=[
                    dict(base, _type="playlist", id="UC123", webpage_url="https://www.youtube.com/@testchannel/shorts",
                         entries=rows(3, "short")),
                    dict(base, _type="playlist", id="UC123", webpage_url="https://www.youtube.com/@testchannel/videos",
                         entries=rows(engine.CHANNEL_BATCH, "video"))])


def test_channel_links():
    for url in ("https://www.youtube.com/@kurzgesagt", "youtube.com/@kurzgesagt/videos", "https://m.youtube.com/@a/shorts",
                "https://www.youtube.com/channel/UCsXVk37bltHxD1rDPwtNM8Q", "https://www.youtube.com/c/Name/streams"):
        assert engine.is_channel_url(url), url
    for url in ("https://www.youtube.com/watch?v=abc", "https://www.youtube.com/playlist?list=PL1",
                "https://www.youtube.com/@a/community", "https://vimeo.com/@someone"):
        assert not engine.is_channel_url(url), url


def test_channel_summary(server):
    ch = engine.summarize(channel_info(server))["channel"]
    assert (ch["name"], ch["handle"]) == ("Test Channel", "@testchannel")
    assert ch["avatar"].endswith("?avatar") and ch["banner"].endswith("?banner"), "the full-size originals"
    assert ch["avatar_small"].endswith("?avatar-900") and ch["banner_small"].endswith("?banner-small")
    assert [t["key"] for t in ch["tabs"]] == ["videos", "shorts"], "Videos first, whatever order YouTube sends"
    videos = ch["tabs"][0]
    assert videos["more"] and not ch["tabs"][1]["more"], "a full batch means there may be more"
    assert not any(e["checked"] for e in videos["entries"]), "nothing ticked: you pick what you want"
    assert videos["entries"][0]["thumb"].startswith(server) and videos["url"].endswith("/videos")
    playlist = {"_type": "playlist", "id": "PL1", "channel_id": "UC123", "title": "Mix", "entries": []}
    assert engine.summarize(playlist)["channel"] is None, "an ordinary playlist isn't a channel"


def test_channel_rows_offer_the_big_thumbnail():
    e = engine.channel_entries([{"id": "dQw4w9WgXcQ", "title": "A", "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                                 "thumbnails": [{"url": "https://i.ytimg.com/vi/dQw4w9WgXcQ/hq720.jpg", "width": 336,
                                                 "height": 188}]}])[0]
    assert engine.thumb_candidates(engine.entry_info(e))[0].endswith("/maxresdefault.jpg")


def test_load_more_numbers_on(monkeypatch, server):
    seen = {}

    def fake(tools, url, register=None, items=None):
        seen["items"] = items
        return {"entries": [{"id": "x1", "title": "Older one", "url": f"{server}/clip_b.mp4"}]}
    monkeypatch.setattr(engine, "fetch_info", fake)
    rows = engine.fetch_more(None, "https://www.youtube.com/@a/videos", 31)
    assert seen["items"] == (31, 60) and rows[0]["index"] == 31 and rows[0]["title"] == "Older one"


def test_download_videos_picked_from_a_channel(run, tools, server, tmp_path):
    """Picked by link, not position: a new upload would shift the positions."""
    links = [f"{server}/clip_b.mp4", f"{server}/odd_size.mp4"]
    files, _ = run(lambda r: engine.download_video(r, tools, "https://www.youtube.com/@testchannel", tmp_path,
                                                   items=links))
    assert len(files) == 2 and all(f.suffix == ".mp4" for f in files)


# ---------------------------------------------------------------- one frame as PNG
def test_save_frame(run, tools, media, tmp_path):
    from PIL import Image, ImageChops
    src = media / "long_h264.mp4"
    a, _ = run(lambda r: engine.convert_file(r, tools, src, "frame", tmp_path, frame_at=5))
    b, _ = run(lambda r: engine.convert_file(r, tools, src, "frame", tmp_path, frame_at=30.5))
    assert a[0].name == "long_h264 [frame 0m05s].png" and b[0].name == "long_h264 [frame 0m30s].png"
    with Image.open(a[0]) as x, Image.open(b[0]) as y:
        assert x.format == "PNG" and x.size == (1280, 720), "full size, lossless"
        assert ImageChops.difference(x.convert("RGB"), y.convert("RGB")).getbbox(), "a different moment"
    with pytest.raises(engine.KutuError) as e:
        run(lambda r: engine.convert_file(r, tools, src, "frame", tmp_path, frame_at=600), expect_error=True)
    assert e.value.key == "err_frame_late"


# ---------------------------------------------------------------- found in an outside review (Dec 2026)
def test_same_titles_in_one_job_dont_overwrite_each_other(run, tools, server, media, tmp_path):
    """Two picked videos with the same title used to land on the same temporary file: one was lost."""
    import shutil
    for folder, src in (("same_a", "clip_b.mp4"), ("same_b", "odd_size.mp4")):
        (media / folder).mkdir(exist_ok=True)
        if not (media / folder / "Episode.mp4").is_file():
            shutil.copy(media / src, media / folder / "Episode.mp4")
    links = [f"{server}/same_a/Episode.mp4", f"{server}/same_b/Episode.mp4"]
    files, _ = run(lambda r: engine.download_video(r, tools, "https://www.youtube.com/@testchannel", tmp_path,
                                                   items=links))
    assert len(files) == 2 and len({f.name for f in files}) == 2
    sizes = sorted(engine.probe(tools, f)["w"] for f in files)
    assert sizes == [640, 641], "both videos, not one of them twice"


def test_outside_ytdlp_settings_are_ignored(tools, tmp_path):
    """A yt-dlp config file on the PC (maybe with --cookies-from-browser) must never apply to Kutu."""
    import inspect
    assert "--ignore-config" in engine._ytdlp_base(tools, tmp_path)
    from kutu_app import tools as tools_module
    src = inspect.getsource(engine)
    info_line = next(l for l in src.splitlines() if "cmd = [tools.ytdlp" in l)  # the preview (fetch_info)
    update_line = next(l for l in inspect.getsource(tools_module).splitlines() if '"-U"' in l)
    assert "--ignore-config" in info_line and "--ignore-config" in update_line
    assert src.count("tools.ytdlp,") == 2, "a new place starts yt-dlp: give it --ignore-config and add it here"


def test_mjpeg_videos_are_videos_and_covers_are_not(run, tools, media, tmp_path):
    import subprocess
    avi = tmp_path / "camera.avi"
    subprocess.run([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=24", "-t", "1",
                    "-c:v", "mjpeg", str(avi)], check=True)
    p = engine.probe(tools, avi)
    assert (p["v"], p["w"], p["h"]) == ("mjpeg", 320, 240)
    f, _ = run(lambda r: engine.convert_file(r, tools, avi, "mp4", tmp_path / "out", 1.0, None))
    assert engine.probe(tools, f[0])["w"] == 320

    jpg, mp3 = tmp_path / "cover.jpg", tmp_path / "song.mp3"
    subprocess.run([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=c=red:size=300x300", "-frames:v", "1",
                    str(jpg)], check=True)
    subprocess.run([tools.ffmpeg, "-v", "error", "-i", str(media / "song.wav"), "-i", str(jpg), "-map", "0:a",
                    "-map", "1:0", "-c:a", "libmp3lame", "-c:v", "mjpeg", "-disposition:v:0", "attached_pic",
                    str(mp3)], check=True)
    p = engine.probe(tools, mp3)
    assert p["v"] is None and p["a"] == "mp3", "an MP3's cover picture isn't a video"


def test_video_and_subtitles_get_the_same_free_name(tmp_path):
    (tmp_path / "Clip.srt").write_text("someone else's subtitles")
    assert engine.unique_pair(tmp_path / "Clip.mp4", ".srt").name == "Clip (2).mp4"
    (tmp_path / "Clip (2).mp4").write_text("x")
    assert engine.unique_pair(tmp_path / "Clip (2).mp4", ".srt").name == "Clip (3).mp4"
    assert engine.unique_pair(tmp_path / "Fresh [1080p].mp4", ".srt").name == "Fresh [1080p].mp4"


@pytest.mark.skipif(os.name != "nt", reason="the lock is Windows' own")
def test_a_second_copy_started_at_the_same_time_gives_way(tmp_path):
    """Two Kutus started together could both miss each other, and the second would clean up the first's
    downloads. The first holds a lock; a second one can't get it while the first is open."""
    import subprocess
    import sys
    from kutu_app import ui
    h = ui.hold_instance_lock(wait=0)
    if not h:
        pytest.skip("Kutu itself is open on this PC, so it holds the lock")
    try:
        code = ("import sys; sys.path.insert(0, %r); from kutu_app import ui; "
                "print(ui.hold_instance_lock(wait=1) is None)" % str(Path(engine.__file__).parent.parent))
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60).stdout
        assert out.strip().endswith("True"), out
    finally:
        import ctypes
        ctypes.windll.kernel32.CloseHandle(h)


def _short_like_info():
    """A YouTube Short as yt-dlp lists it: six 1080p streams, one of them the high-bitrate 'Premium' one."""
    v = lambda fid, codec, tbr, size=None, proto="https", sp=None: {
        "format_id": fid, "vcodec": codec, "acodec": "none", "width": 1080, "height": 1920, "fps": 30,
        "tbr": tbr, "filesize": size, "protocol": proto, "source_preference": sp}
    a = lambda fid, codec, abr, note: {"format_id": fid, "vcodec": "none", "acodec": codec, "abr": abr,
                                       "filesize": int(abr * 1000 / 8 * 43.4), "format_note": note,
                                       "language": "en", "language_preference": 10, "protocol": "https"}
    return {"id": "x", "title": "Short", "duration": 43.4, "formats": [
        v("399", "av01.0.08M.08", 1097, 5950083), v("248", "vp9", 1912, 10369559), v("137", "avc1.640028", 1841, 9982122),
        v("270", "avc1.640028", 2182, proto="m3u8_native"), v("616", "vp09.00.40.08", 3936, proto="m3u8_native", sp=99),
        a("140-drc", "mp4a.40.2", 129.6, "DRC"), a("251-drc", "opus", 102.6, "DRC"),
        a("140", "mp4a.40.2", 129.6, "medium"), a("251", "opus", 102.6, "medium")]}


def test_preview_size_and_download_pick_the_same_streams():
    info = _short_like_info()
    # what yt-dlp itself picks for this list (checked against the real video): Premium VP9 + Opus, no DRC
    assert engine.pick_streams(info, 1080, False) == "616+251"
    assert engine.pick_streams(info, 1080, True) == "137+140"  # edit-friendly: H.264, direct download, AAC
    size = dict((h, b) for h, b, _ in engine.summarize(info, False)["heights"])[1080]
    # the real file was 18.25 MB; the old estimate said 6.7 MB (it assumed the small AV1 stream)
    assert 16e6 < size < 20e6
    ef = dict((h, b) for h, b, _ in engine.summarize(info, True)["heights"])[1080]
    assert ef == 9982122 + int(129.6 * 1000 / 8 * 43.4)
    assert engine.pick_streams({"_type": "playlist", "entries": []}, 1080, False) is None


def _feed(heavy, steps):
    seen = []
    p = engine.OverallProgress(lambda pct, key: seen.append(pct))
    p.heavy = heavy
    for pct, key in steps:
        p(pct, key)
    return seen


def test_progress_only_moves_forward_and_ends_with_the_file():
    ramp = lambda key: [(x, key) for x in (0, 35, 78, 100)]
    # video stream, audio stream (back to 0%), merge, final pass, done
    seen = _feed(False, [(None, "st_starting")] + ramp("st_downloading") + ramp("st_downloading")
                 + [(None, "st_merging")] + ramp("st_remux") + [(100, "st_done")])
    nums = [x for x in seen if x is not None]
    assert nums == sorted(nums), nums                        # never goes back
    assert seen[0] is None                                   # nothing known yet: the bar just waits
    assert max(nums[:-1]) < 100 and nums[-1] == 100          # 100% only when the file is ready
    # a slow re-encode after the download gets most of the bar, not the last few percent
    heavy = _feed(True, ramp("st_downloading") + ramp("st_downloading") + ramp("st_encoding"))
    assert heavy[8] < 60
    # a playlist: each video's own 0-100% becomes its share of the whole
    pl = _feed(False, [(50, "st_downloading|1/4"), (100, "st_downloading|1/4"), (0, "st_downloading|2/4"),
                       (100, "st_downloading|4/4")])
    assert pl == sorted(pl) and abs(pl[1] - 75 / 4) < 0.01 and abs(pl[3] - 75) < 0.01


def test_colour_key_and_cancelled_conversion(tools, tmp_path):
    from PIL import Image
    src = tmp_path / "transparent.png"
    Image.new("RGB", (20, 20), "red").save(src, transparency=(255, 0, 0))
    runner = engine.Runner()
    runner.cancel()
    with pytest.raises(engine.Cancelled):
        engine.convert_file(runner, tools, src, "jpg", tmp_path)
    assert not list(tmp_path.glob("*.jpg"))
    for fmt in ("jpg", "webp"):
        out, = engine.convert_file(engine.Runner(), tools, src, fmt, tmp_path)
        with Image.open(out) as im:
            if fmt == "jpg":
                assert im.getpixel((0, 0)) == (255, 255, 255)
            else:
                assert im.convert("RGBA").getpixel((0, 0))[3] == 0


def test_no_orphan_subtitle_on_failed_move(tmp_path):
    src = tmp_path / "in.srt"
    src.write_text("subtitles")
    dest = tmp_path / "out.mp4"
    with pytest.raises(OSError):
        engine._save_pair(tmp_path / "missing.mp4", src, dest)
    assert not dest.with_suffix(".srt").exists()
    dest.with_suffix(".srt").write_text("existing")
    with pytest.raises(FileExistsError):
        engine._save_pair(tmp_path / "missing.mp4", src, dest)
    assert dest.with_suffix(".srt").read_text() == "existing"



def test_stale_muxed_dub_section(run, tools, server, tmp_path, monkeypatch):
    info = yt_like_info(server)
    info["duration"] = 7200
    info["formats"][0].update(url=f"{server}/clip_b.mp4", acodec="mp4a", language="en")
    stale = dict(info, _kutu_fetched=0, formats=[])
    monkeypatch.setattr(engine, "fetch_info", lambda *args, **kwargs: info)
    files, logs = run(lambda r: engine.download_video(r, tools, info["webpage_url"], tmp_path,
                                                      cut=(0.5, 2), info=stale, audio_lang="es"))
    assert any("--download-sections" in line for line in logs)
    assert sample_rate(tools, files[0]) == 22050 and abs(dur(tools, files[0]) - 1.5) < .25


@pytest.mark.parametrize("fn", [engine.download_audio, engine.download_video])
def test_missing_dub_is_not_replaced(tools, server, tmp_path, fn):
    info = yt_like_info(server)
    with pytest.raises(engine.KutuError, match="err_dub"):
        fn(engine.Runner(), tools, info["webpage_url"], tmp_path, info=info, audio_lang="tr")
