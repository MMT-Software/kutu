"""Downloading, cutting, shrinking and converting, end to end with real yt-dlp/FFmpeg on generated media."""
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


@pytest.mark.parametrize("text", ["abc", "1:2:3:4", "-5", "1:-2"])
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
