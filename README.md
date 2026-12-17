<p align="center"><img src="docs/logo.png" width="88" alt=""></p>

<h1 align="center">Kutu</h1>

<p align="center"><b>A free toolbox for people who make videos.</b></p>

<p align="center">Kutu downloads the videos you need from YouTube, TikTok, Instagram and over a thousand other sites, in a format that Premiere, CapCut and DaVinci Resolve can open right away. It can also download only the part of a video you need, shrink the file size to fit Discord or email, change the speed from 0.5× to 2×, convert files and make GIFs.</p>

<p align="center"><a href="https://github.com/MMT-Software/kutu/releases/latest/download/Kutu-Setup.exe"><img src="docs/download-button.png" width="380" alt="Download Kutu for Windows"></a></p>

<p align="center">For Windows 10 and 11 · <a href="https://mmt-software.github.io/kutu/">Website</a> · <a href="#install">How to install</a> · <a href="https://github.com/MMT-Software/kutu/releases">All versions</a> · <a href="#support-kutu">Support Kutu</a></p>

<p align="center"><a href="https://alternativeto.net/software/kutu/about/?utm_source=badge&utm_medium=referral"><img src="docs/site/img/alternativeto.svg" width="183" alt="Kutu on AlternativeTo"></a></p>

![Kutu's home screen: Download video, Download audio, Convert a file, and a list of recent jobs](docs/home.png)

Kutu means "box" in Turkish. It's one small app for the media chores that usually send you to five different websites, each with its own ads, limits and fake download buttons. Everything in Kutu is free, 4K included, and you won't find a single ad in it. The code is open, so anyone can check exactly what it does.

## Tailored for editors

Most downloaders come with hundreds of settings that don't matter to someone grabbing a clip for an edit. Kutu is built for the moment you're working on a video and need a clip from somewhere, fast and simple. It was made by a social media creator, and every default is the one an editor would need.

- **Ready for your timeline.** Videos come out as H.264 with AAC audio, so they open in any editor without converting them first. 1440p and 4K stay at their resolution.
- **The settings that matter.** Quality, format, the part you want and the size it should fit. They're all on one page, and the rest is already set up for you.
- **Your accounts stay out of it.** Kutu never asks you to sign in and never reads your browser's cookies. Downloading through your account can get the channel you post with flagged. The catch is that private, members-only and age-restricted videos can't be downloaded with Kutu.
- **Keeps up with the sites.** YouTube, TikTok and Instagram change things often, and that's what breaks downloaders. Kutu updates yt-dlp, the tool that reads those sites, by itself when it starts and every few hours. So when a fix comes out, you get it without waiting for a new version of Kutu. FFmpeg and Deno get updated too, once a day.

## What it does

### Download from a link

Paste a link and Kutu shows the title, the thumbnail, the length and the size of every quality before anything downloads.

- **Video** as MP4, MKV or MOV, up to the best quality the site offers, 4K included.
- **Audio** as MP3, M4A, WAV, FLAC or Opus.
- **Playlists**: tick the videos you want and get them in one go.
- **Your own file names**: type a name like `Intro_Swoosh` and the file gets exactly that name, instead of a long video title. Kutu still remembers the original title and link in your history.
- **Audio and subtitles**: when a video has dubs or subtitles, pick the language you need. Subtitles are saved as an SRT file next to the video, or burned into the picture. AI dubs and auto-generated subtitles are labelled.
- **Channels and thumbnails**: paste a YouTube channel link to see its newest videos, tick the ones you want and download them together. Save the channel's avatar and banner, or any video's thumbnail, in one click.
- **Edit-friendly by default.** Videos come out as H.264 with AAC audio, so they open in Premiere, CapCut, DaVinci Resolve and Vegas. YouTube only sends 1440p and 4K as VP9 or AV1, so Kutu converts those to H.264 at the same resolution instead of quietly giving you 1080p.

### Download only the part you need

Type a start and an end, like `1:10` to `3:10`. When the site allows it, Kutu only downloads that part instead of the whole video, and the cut lands on the exact timestamps you picked.

### Shrink to fit a size

Pick 10, 20 (Discord), 25 (Gmail) or 50 MB, or type your own. Kutu gives the busy, fast-moving parts of the video more of the bitrate, so it stays sharp where it counts, and it only lowers the resolution when it has to. It tells you the plan before you start, and if something is already small enough, it leaves it alone.

![The Download page: a video preview with Save thumbnail, a custom file name, quality, format, speed and size options, and the Spanish dub picked under Audio and subtitles](docs/download.png)

### Convert your files

Drop in up to 10 files at once and pick a format for each one. Kutu opens most image, video and audio files, including the AVIF images many websites use and the MTS files cameras record. Need a still for a thumbnail? Pick "PNG frame" on a video, type a time, and Kutu saves that exact frame as a full-size PNG.

- **Images:** PNG, JPG, WEBP
- **Video:** MP4, MKV, MOV, GIF
- **Audio:** MP3, M4A, WAV, FLAC, Opus

Cutting and shrinking work here too, and you can change the speed from 0.5× to 2× (the audio keeps its pitch).

![The Convert page: three files going to GIF, MP3 and WEBP, with the video cut to four seconds](docs/convert.png)

### When something stops working

Websites change. Downloads get interrupted. Sometimes a tool that worked yesterday suddenly stops working today.

Kutu checks its helpers when it starts, keeps them updated and tells you when something needs attention. If a helper is damaged, you can repair it directly from Settings without reinstalling Kutu.

FFmpeg updates are prepared separately, so an interrupted update doesn't have to cost you your working installation.

![Kutu Settings showing a missing FFprobe and the Repair button beside FFmpeg](docs/site/img/helpers-en.png)

### The small things

- Converts faster with your graphics card (NVIDIA, AMD or Intel) and falls back to the processor when it can't.
- Keeps a history of everything you downloaded or converted, with thumbnails. Open any file, copy its link or path, or see the full log.
- Never overwrites a file. Names look like `Title [1080p].mp4`, and repeats get ` (2)`.
- Lives in the system tray if you want, and tells you when a long job is done.
- Speaks English, Türkçe, Español, Português, Français and Русский.
- Works entirely from the keyboard too and with screen readers.
- Updates itself with one click. yt-dlp and FFmpeg, the tools doing the heavy lifting, update on their own.
- Uninstalling removes everything Kutu created. Your downloads stay where they are.

## Install

1. [Download Kutu-Setup.exe](https://github.com/MMT-Software/kutu/releases/latest/download/Kutu-Setup.exe). It's always the newest version.
2. Run it. It doesn't need admin rights. Accept the Responsible use page, choose whether you want a desktop shortcut, and you're done.
3. On first start, Kutu downloads its helpers (yt-dlp, FFmpeg and Deno, about 170 MB) from their official sources and checks each one against its published checksum.

Kutu runs on Windows 10 and 11 (64-bit).

<details>
<summary>How can I verify my download?</summary>

Every Kutu release includes a file called `SHA256SUMS`. You can use it to check that your installer matches the one published on GitHub.

1. Open the [release page](https://github.com/MMT-Software/kutu/releases/latest) and download `SHA256SUMS` from the same release as your installer.
2. Open PowerShell in the folder containing `Kutu-Setup.exe`.
3. Run the following command.

```powershell
Get-FileHash .\Kutu-Setup.exe -Algorithm SHA256
```

Compare the resulting hash with the one listed for `Kutu-Setup.exe` in `SHA256SUMS`. Uppercase and lowercase letters don't matter. If the hashes differ, don't run the installer.

</details>

### If your browser or Windows stops you

Kutu is new and its releases aren't digitally signed yet, so Windows and some browsers may warn you that the installer isn't commonly downloaded. Always download Kutu from Kutu's official GitHub releases. If your security software identifies a specific threat, don't ignore it. Please let me know so I can investigate.

- **Edge says "Kutu-Setup.exe isn't commonly downloaded"** and leaves it unfinished. If you downloaded it from Kutu's official GitHub releases and this is the only warning, open your downloads (Ctrl+J), point at the file and click **⋯**, then **Keep**. Click **Show more**, then **Keep anyway**.
- **Chrome warns that the file isn't commonly downloaded.** Open your downloads (Ctrl+J) and check the warning. If Chrome identifies the file as dangerous or malicious, don't run it.
- **Windows says "Windows protected your PC"** when you run it. Click **More info** and check that the file is Kutu-Setup.exe. If you've verified your download and trust its source, you can choose **Run anyway**.
- **Smart App Control blocks Kutu.** Windows doesn't offer a way to allow individual apps through Smart App Control. I'm working on getting Kutu digitally signed. See Kutu's [code signing policy](#code-signing-policy).

## Responsible use

Kutu is a tool. Only download content you own, that's shared under a license that allows it, or that you have permission to download. Follow the law where you live and the terms of the sites you use; many sites, YouTube included, don't allow downloading without their permission. You are responsible for what you download and how you use it. Kutu's authors are not.

Good uses include backing up your own uploads, saving clips your friends or clients sent you, editing footage you have the rights to, and downloading Creative Commons or public domain content. The installer asks you to accept this, and the full text is in [RESPONSIBLE_USE.md](RESPONSIBLE_USE.md).

## Questions

**Is Kutu really free?**
Yes, completely. Every feature works without paying or signing up, and there's nothing to unlock. Kutu is open source under the MIT License. If you want to give something back, you can [support Kutu](#support-kutu).

**Is it safe?**
The code is all here for anyone to read. Kutu doesn't track you and has no servers of its own. The tools it downloads come straight from their official sources, and Kutu refuses any file that doesn't match its published checksum. Kutu's own updates are checked the same way.

**Why does Edge say Kutu-Setup.exe "isn't commonly downloaded"?**
Kutu is new and its installer hasn't built up much reputation with Microsoft yet. This particular warning means Edge doesn't recognize the download as common. [Here's what to do if you see it](#if-your-browser-or-windows-stops-you).

**Which sites are supported?**
Every site [yt-dlp supports](https://github.com/yt-dlp/yt-dlp/blob/master/supportedsites.md), which is over a thousand.

**Will Kutu stop working when YouTube changes something?**
Sometimes, for a short while. When a site changes, downloads from it can fail until yt-dlp, the tool Kutu uses to read sites, releases a fix. Kutu gets that fix by itself, without a new version of Kutu. Settings also has a **Check for updates** button if you don't want to wait.

**Downloads stopped working. What should I do?**
Open Settings and click **Check for updates**. Kutu checks both itself and its helpers for available updates. If a helper needs repairing, you'll see a **Repair** button beside it.

**Why does FFmpeg say "Update ready"?**
The update has already been downloaded and verified. Kutu will start using it the next time you open the app, so it won't interrupt anything you're currently working on. If you keep Kutu in the system tray, quit it from there and open it again.

**How do I report a problem?**
Go to Settings → About → **Report a problem**. Kutu opens a GitHub issue draft with some useful technical details already filled in. Describe what happened and what you expected to happen. You can review and edit everything before posting.

If you've found a security vulnerability, please [report it privately](https://github.com/MMT-Software/kutu/security) instead.

**How do I download only part of a video?**
On the Download page, click **Download only part of it** under the preview and type the start and end, like `1:10` and `3:10`. Leave the first box empty to start at the beginning, or the second to go to the end.

**How do I make a video small enough for Discord or email?**
Pick a size under **Shrink to** on the Download or Convert page: 20 MB for Discord, 25 MB for Gmail, or type your own. For long videos, cut out the part you need first; a shorter clip can keep a much better quality.

**How do I get just the audio?**
For a link, use **Download audio** on the home screen. For a file you already have, drop it on the Convert page and pick MP3, M4A, WAV, FLAC or Opus.

**My video won't open in Premiere or CapCut.**
Keep **Edit-friendly (H.264)** turned on (it's on by default). It makes sure the video uses H.264, which every editor opens. For files you already have, convert them to MP4 on the Convert page.

**YouTube says "Sign in to confirm you're not a bot". What now?**
YouTube limits how many requests one internet connection can make in a short time, and after many downloads or previews it asks for a sign-in instead. It's about your connection, not Kutu, and it usually clears up within a few hours. Retrying over and over keeps it going for longer, so take a break and then try a single link.

**Can I download private, members-only or age-restricted videos?**
No. Kutu never asks you to sign in to any site, so it only sees what anyone without an account can see. Age-restricted videos need a signed-in account too, so they don't work for the same reason. This is on purpose: downloading through your own account can get it flagged, and you might never find out why.

**Can Kutu download YouTube's "1080p Premium" quality?**
Only sometimes. YouTube usually gives that version only to people signed in with a Premium account, and Kutu never signs in to anything. On some videos YouTube offers it to everyone, and then Kutu takes it by itself. When it doesn't, that isn't a big loss: Premium 1080p has the same resolution as normal 1080p, just with a higher bitrate. You'd mostly notice the difference in dark or fast-moving scenes.

**Where do my files go?**
To `Downloads\Kutu`, sorted into Videos, Audio and Images folders. You can change that in Settings.

**Does it work on Mac or Linux?**
Kutu is made for Windows. It can also run from source on macOS and Linux if yt-dlp and FFmpeg are installed. Automated tests run on Linux too, but neither platform is officially supported yet.

**How do I uninstall it?**
Windows Settings → Apps → Installed apps → Kutu → Uninstall. That removes Kutu, its helpers, its history and its settings. The files you downloaded or converted stay where they are.

## Privacy

Kutu doesn't track you. It has no accounts, analytics or servers of its own. Your download history, settings and logs stay on your computer.

Kutu connects to:

- The sites whose links you paste, to show the preview and download what you asked for.
- GitHub, to check for Kutu updates and download Kutu and its helpers.
- Deno's own servers, when Deno updates itself.
- gyan.dev, to download and update FFmpeg.

When you click **Report a problem**, Kutu opens a GitHub issue draft containing your Kutu version, operating system, system architecture, language, helper versions and statuses, and hardware encoding information. These details are sent to GitHub when the report page opens. You can review and edit the draft before publishing it. Kutu doesn't automatically attach your logs, files or download history.

## Code signing policy

Kutu is applying to the [SignPath Foundation](https://signpath.org)'s free code signing program for open source projects. Once accepted, Windows releases will carry this credit: Free code signing provided by [SignPath.io](https://signpath.io), certificate by [SignPath Foundation](https://signpath.org).

- Committers and reviewers: [MMT-ElectriX](https://github.com/MMT-ElectriX)
- Approvers: [MMT-ElectriX](https://github.com/MMT-ElectriX)

Releases are built from the source code in this repository. See [Privacy](#privacy) for what Kutu connects to.

## Who made Kutu?

I'm MMT-ElectriX, a Turkish content creator, I'm not a programmer. Ever since I first started posting videos 10 years ago, I kept needing to download a clip, cut it, or get it under a size limit like Discord's 20 MB. Every tool I could find either had ads everywhere, put 1080p behind a paywall, or looked like it would give my PC ebola. So in 2025 I made the first Kutu. That's it in the picture.

![The first Kutu from 2025: a small window with four buttons](docs/kutu_2025.png)

In 2026 I rebuilt it from scratch with Claude, Anthropic's AI. Claude wrote the original code, I decided what Kutu should and shouldn't be, tested every version on my own PC and on a clean Windows install, and kept working until it became what I envisioned it to be.

Today, I use both Claude and ChatGPT to develop Kutu, with each independently reviewing the other's work, and I take responsibility for what gets published.

More than 350 automated tests help catch problems before each release, covering everything from interrupted updates to the confetti animation, so you can rest easy.

So Kutu is made by a creator, for creators. If something gets in the way of your editing, [tell me](https://github.com/MMT-Software/kutu/issues).

All of the code is here for you to read.

## Support Kutu

Kutu is free and will stay free. If it saved you some time and you'd like to say thanks, you can buy me a coffee. It helps me keep working on Kutu. Telling a friend about it helps just as much.

<a href="https://buymeacoffee.com/mmtelectrix"><img src="docs/support-button.png" width="230" alt="Support Kutu on Buy Me a Coffee"></a>

## Build it yourself

- **Run from source:** double-click `Kutu.bat` (needs Python 3.10 or newer). The first run sets everything up.
- **Build the app and installer:** `build_exe.bat` (needs [Inno Setup](https://jrsoftware.org/isinfo.php) for the installer).
- **Run the tests:** `run_tests.bat`, or see [tests/README.md](tests/README.md).
- **Translate Kutu:** see [TRANSLATING.md](TRANSLATING.md). New languages and fixes are very welcome.
- **Found a bug?** Settings → About → **Report a problem** opens a GitHub draft with Kutu, OS, language, helper and encoder details. Review it before posting.

## Logo and screenshots

Making a video or writing about Kutu? The logo in high resolution, the screenshots and the colors are all in the [brand folder](brand/), free to use.

## License

Kutu is open source under the [MIT License](LICENSE). It's built on [yt-dlp](https://github.com/yt-dlp/yt-dlp), [FFmpeg](https://ffmpeg.org), [Deno](https://deno.com), [Qt](https://www.qt.io) and the [Inter](https://rsms.me/inter/) font; see [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md). Thanks to everyone who makes them.
