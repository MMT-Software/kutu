# Kutu: notes for Claude

Read this first in every session. It holds what the code can't tell you: who works on Kutu, the rules,
the decisions already made (and why), and what's next.

## The project

Kutu is a free, open source (MIT) media toolbox for Windows 10 and 11: download video or audio from
1000+ sites (yt-dlp), download only part of a video, shrink a file to fit a size (Discord 20 MB, Gmail
25 MB), convert images, video and audio, and make GIFs. No ads, no accounts, no tracking.
It's aimed at content creators: grab a clip, get it editor-ready, make it fit where it's going.

- Repo: github.com/MMT-Software/kutu (moved from MMT-ElectriX/kutu on Dec 6, 2026; GitHub redirects the old name)
- Website: mmt-software.github.io/kutu (English) and /kutu/tr/ (Turkish), served from `docs/`
- Latest release: 2.2.0 (Dec 17, 2026: written by ChatGPT, checked by Claude: Settings shows each helper's version
  and status with its own Repair, Install or Try again button; Check for updates checks Kutu too; the update notice
  shows at once and is remembered between starts (a remembered one needs a fresh GitHub check before installing, and
  a later failed check keeps a release already confirmed this session); Report a problem fills in helper, encoder
  and language details). 2.1.0 (Dec 17, 2026: a reliability release, made by ChatGPT from its own code review and checked by
  Claude over three rounds: helpers checked at every start, FFmpeg in its own version folders, honest update
  failures, dubs on videos with built-in audio, history times by event, many smaller fixes). 2.0.3 (Dec 15, 2026: the size shown is the size you get (preview and download pick the same stream, YouTube's Premium stream included), one forward-only progress bar, clipboard only suggests media links and respects dismissals, section links toggle with status lines, confetti, wrapping warning toasts). 2.0.2 (Dec 15: the mouse wheel no longer changes closed menus, a single video with
  unknown sizes only offers "Best available" (playlists say "Up to 1080p"), the preview card closes at once,
  a late preview can't bring it back). 2.0.1 (Dec 15: fixes from an outside review: same-title playlist videos, outside
  yt-dlp settings ignored, MJPEG videos, video and SRT share a free name, stricter times, single-instance lock).
  2.0.0 (Dec 14) brought custom file names, dubs and subtitles, thumbnails and covers, channel links, PNG frames. Everything on `main` since then goes out with the next version.

## Who does what

- **MMT-ElectriX** (Mustafa Mert Tokel) owns Kutu. He's a Turkish content creator, not a programmer.
  He decides what Kutu should and shouldn't be, tests every version on his PC and in Windows Sandbox,
  and commits with GitHub Desktop. Explain things in plain words, not jargon.
- **Claude** writes the code, the tests and most of the texts.
- **ChatGPT** reviews Kutu's code independently, and wrote most of 2.1.0. He passes work between the two;
  each reviews the other's changes. Keep reviews concrete: confirmed bugs (reproduced) apart from risks.
- He values the shortest path for the user, clear labels, honesty, and no popups. Ask before big or
  hard-to-undo changes; small fixes can just be done and explained.

## Rules

**Git**
- Commits use `MMT-ElectriX <227652072+MMT-ElectriX@users.noreply.github.com>`. Never his personal email.
- He usually commits and pushes himself. Don't commit or push unless he asks.
- Never create a repository named `MMT-ElectriX/kutu`: it would break GitHub's redirect from the old name.

**What Kutu never gets**
- Sign-in, browser cookies or accounts of any kind. Deliberate: creators could get their accounts
  flagged without understanding why. So private, members-only and age-restricted videos don't work.
- Ads, analytics, telemetry, or servers of our own.
- Popups. Updates show as a quiet notice under the logo; messages use toasts.
- SponsorBlock (decided against; it's for watching, not clipping).

**Code**
- Videos default to H.264 + AAC ("Edit-friendly") so every editor opens them. 1440p/4K that YouTube only
  sends as VP9/AV1 is converted at the same resolution, never quietly dropped to 1080p.
- Helpers (yt-dlp, FFmpeg, Deno) are downloaded on first start from official sources and checked
  against published checksums. Never skip or weaken that check.
- FFmpeg and FFprobe live together in `bin/ffmpeg-versions/build-<n>/` (`ffmpeg_store.py`). `active.json`
  points at the build in use; each build has `ready.json` with its version and file checksums. Updates are
  staged in `bin/staged` and only switched in at startup (`Tools.startup()`, on a background thread), so a
  running job never has FFmpeg replaced under it. An old install with `bin/ffmpeg.exe` keeps working until
  its next FFmpeg update. Power loss at any step must leave a working FFmpeg (tests in `test_tools.py`).
- `Tools.startup()` also asks each helper for its version. A helper is broken (send to setup), fine, or
  unconfirmed (too slow or the check itself failed: keep using it). Never mark a helper broken because
  a check couldn't run. Each helper updates on its own; one failing never blocks another.
- Keep the three Settings rows in `helper_rows.py` equal in height. Hide descriptions first when
  space runs out. Keep the full explanation in the tooltip. Use straight apostrophes in translations.
- A deferred FFmpeg activation retries on restart. Keep the verified download in place.
  The displayed version belongs to the selected pair, even if its directory just moved.
- Network calls go through `tools.urlopen` (retries, truststore certificates with certifi fallback).
- Child processes: `winenv.install()` cleans the DLL search path, PATH and QT_PLUGIN_PATH for every
  `Popen` and every `openUrl`. Without it, PyInstaller's settings leak into child processes and Edge
  locks Kutu's DLLs. Keep new process launches going through it.
- `installer/kutu.iss`: never change `AppId` (Windows and WinGet use it to recognise Kutu). The file is
  UTF-8 with BOM and CRLF. `.bat` files are CRLF too (see `.gitattributes`).
- Settings → About keeps its **GitHub page** button. He wants quick access to the source code there;
  the website gets linked from the installer and the README, not from that row.
- Versions are pinned (`requirements-build.txt`) and GitHub Actions are pinned to commit SHAs.
  Dependabot suggests updates.

**Every user-visible text**
- Lives in `assets/lang/*.json` and exists in all six languages: en, tr, es, pt, fr, ru.
  He reviews Turkish himself; Turkish uses the informal "sen".
- Must fit the narrowest window in every language (`tests/test_text_fit.py` checks this).

**Writing style** (UI, README, website, release notes, posts)
- Plain and human. Say what something does, don't sell it.
- Avoid em and en dashes, the "no X, no Y, no Z" pattern, and phrases that sound AI-written.
- Be honest about Kutu being made with Claude. Never hide it.

**Before saying something is done:** run the tests and add tests for new behaviour.

## Map

- `kutu_app/`: `ui.py` (main window, pages), `engine.py` (download/convert jobs), `tools.py` (helpers:
  download, verify, update), `updater.py` (Kutu's own updates), `history.py`, `i18n.py`, `style.py`
  (stylesheet; Inter with the cv08 serifed capital I), `widgets.py`, `winenv.py`
- `assets/`: icons, Inter font, `lang/*.json`
- `tests/`: pytest. `run_tests.bat` or `python -m pytest`. Tests run side by side (pytest-xdist, ~2 min on his PC); they also run on Linux in CI.
  Test links on the local test server get yt-dlp's answer once, then a copy (`remember_test_info` in conftest).
- `scripts/build.py`: the one build recipe (PyInstaller onedir + Inno Setup). `build_exe.bat` calls it.
- `installer/`: Inno Setup script and the Responsible use pages
- `docs/`: the website (`index.html`, `tr/index.html`, `site/`) plus README images.
  Keep English and Turkish in step (`tests/test_site.py`). Keep `googlefa5ccd374f1b8dda.html`:
  it's the Google Search Console verification.
- `brand/`: logos and images for press and social
- `.github/workflows/build.yml`: tests and builds on every push; a `v*` tag makes a draft release.
- `winget/`: local WinGet manifests (ignored by git)

## Releasing

Follow `RELEASING.md`: bump `__version__` in `kutu_app/__init__.py` and the version on both website
download buttons (a test checks they match), push, wait for green, tag `vX.Y.Z`,
GitHub makes a draft release, write the notes, publish. Installed copies offer the update by themselves.

## Status (Dec 14, 2026)

- WinGet: submitted as `MMT-ElectriX.Kutu` (microsoft/winget-pkgs #498130), waiting for a moderator.
- AlternativeTo: live since Dec 16, 2026 (alternativeto.net/software/kutu). Its badge is in the README and the site
  footer, served from our own copy (`docs/site/img/alternativeto.svg`) so the site still loads nothing from others.
- Code signing: not signed yet. Plan: apply to SignPath Foundation (free, needs 2FA on GitHub);
  fallback is Certum's Open Source certificate.
- Google: site crawled but not indexed yet. Bing: discovered, not crawled yet.

## Next up

Done in Dec 2026: the website and README now lead with the creator angle ("A free toolbox for people who
make videos", "Tailored for editors"), the FAQ covers age-restricted videos, and the personal note is the
same on the site and in the README (he wrote the final text; change it only when he asks).

In 2.0.0 (released Dec 14, 2026): grey "Not installed" on the setup page; custom file
names (field under the preview card, final name shown under it, history keeps original title and link);
quality names like YouTube's (a wide 1920x864 is "1080p", shrinking fits the 16:9 frame of that quality);
"Try again" under a failed preview; FAQ entry on "1080p Premium" (needs a Premium sign-in, so never);
"Audio and subtitles" link on the Download page (only when the video has a choice): dubs (original first,
AI dubs labelled, works for audio too), subtitles (uploaded, auto-generated, auto-translated; your Windows
and Kutu languages first) saved as an SRT with the video's name or burned in. Subtitles are fetched in their
own step, so a refusal never costs the video (a toast says so). Auto-translated ones work (he burned in
Turkish on a Kurzgesagt video); YouTube only refuses them ("429") after many requests in a row.
"Save thumbnail" on the preview card (biggest size as JPG, into Downloads\Kutu\Images, custom name if
typed); MP3, M4A and MP4 downloads get the thumbnail as their cover (he checked an MP4 with a cover in
DaVinci Resolve: imports normally; Premiere and CapCut untested), never when shrinking to a size.
Channel links on the Download page (no 4th page): banner, round avatar, name, "Save avatar"/"Save banner";
Videos/Shorts/Live tabs (only those the channel has), newest 30 each, "Load 30 more"; nothing ticked at first;
picked videos download by link into a folder named after the channel; clicking a title opens that video on
its own. Playlist and channel rows show thumbnails with a button to save each one.
"PNG frame" on Convert (first choice in a video's format menu): type a time, the row shows that frame,
"Save frame" writes a full-size PNG into Images, named like "clip [frame 0m30s].png". HEIC is not in 2.0.0
(he decided; still needs a real iPhone file before adding).

- The README and site go live the moment `main` is pushed, while people still download the last release.
  So text about unreleased features should be pushed with the release that has them.

1. When WinGet merges: add `winget install MMT-ElectriX.Kutu` to the README and the site, and a release
   workflow step that submits new versions to WinGet automatically.
