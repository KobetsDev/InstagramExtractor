<div align="center">

[🇷🇺 Русский](README.md) · [🇬🇧 English](README.en.md)

# 🎬 Instagram Extractor

**Instagram Reels → a portrait reference library — locally, on your Mac.**

It collects reels, splits them into frames, scores each frame with Apple Vision
and puts the best ones into a gallery for manual review.
No cloud, no paid APIs, no generative editing of appearance.

[![macOS 13+](https://img.shields.io/badge/macOS-13%2B-000000?logo=apple&logoColor=white)](https://www.apple.com/macos/)
[![Apple Vision](https://img.shields.io/badge/Apple%20Vision-on--device-0A84FF?logo=swift&logoColor=white)](https://developer.apple.com/documentation/vision)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![No cloud](https://img.shields.io/badge/cloud-none-2ea44f)](#-privacy)
[![License MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

</div>

---

## ✨ Why

You need 20–40 natural, varied photos of a person for a website, a profile or a
deck — and all you have is their video? Reviewing thousands of frames by hand
takes hours. This pipeline does the tedious part:

- 🎯 **Keeps only usable frames** — face in focus, sane exposure, no blur,
  no overexposure, no extra faces, no text over the face.
- 🧠 **Understands pose and expression** — frontal, 3/4, profile, smile,
  neutral, bust / waist / full-body framing.
- ♻️ **Survives interruptions** — every stage is idempotent, progress is written
  to disk, a rerun continues where it stopped.
- 🔒 **Sends nothing anywhere** — analysis, deduplication and crops run on-device.

---

## ⚙️ How it works

```mermaid
flowchart LR
    A["Instagram<br/>Reels"] --> B["Links<br/><code>sources.json</code>"]
    B --> C["Videos<br/>video-only, no re-encode"]
    C --> D["Frames<br/>2 fps, native resolution"]
    D --> E["Apple Vision<br/>face · sharpness · light · pose · text"]
    E --> F["Filters<br/>+ dHash dedupe"]
    F --> G["Local gallery<br/>manual review"]
    G --> H["<code>output/selected/</code><br/>by category"]
```

| Stage | Tool | Output |
|---|---|---|
| Link collection | Playwriter + authorized browser | `output/sources.json` |
| Download | yt-dlp or in-browser DASH path | video-only MP4, 720×1280 |
| Frames | FFmpeg `fps=N`, `-q:v 2` | JPEG + exact timecodes |
| Analysis | Swift + Apple Vision | per-frame metrics |
| Curation | Python + dHash | candidates, categories, crops |
| Review | local server + HTML | `decisions.json`, export |

---

## 🚀 Quick start

### 1. Dependencies

```bash
brew install ffmpeg yt-dlp
npm i -g playwriter        # + the Playwriter browser extension
```

Requires macOS 13+, Python 3.11+ (bundled with macOS) and Xcode Command Line
Tools for `swiftc`.

### 2. Configuration

```bash
git clone https://github.com/KobetsDev/InstagramExtractor.git
cd InstagramExtractor

cp config.example.json config.json
# open config.json and set profile_url
```

`config.json` and all of `output/` are gitignored — your data and settings stay
on your machine.

### 3. Check the environment

```bash
python3 src/cli.py doctor
```

<sub>CLI messages are currently in Russian; sample output:</sub>

```text
Окружение:
  ffmpeg     OK  /opt/homebrew/bin/ffmpeg
  ffprobe    OK  /opt/homebrew/bin/ffprobe
  yt-dlp     OK  /opt/homebrew/bin/yt-dlp
  swiftc     OK  /usr/bin/swiftc
  playwriter OK  ~/.nvm/versions/node/v24/bin/playwriter
  swift      Apple Swift version 6.4.2
  python     3.15.2
```

### 4. First batch — keep it small

```bash
python3 src/cli.py collect              # collect reel links
python3 src/cli.py download --limit 5   # 5 reels to validate the pipeline
python3 src/cli.py frames               # extract frames
python3 src/cli.py analyze              # Apple Vision metrics
python3 src/cli.py curate               # filters, duplicates, categories
python3 src/cli.py serve                # open the gallery
```

Once the frame quality and thresholds look right, run the whole profile:

```bash
python3 src/cli.py run --serve
```

> ⏱ On Apple Silicon analysis runs at ~2–3k frames per minute.
> A 300–350 reel profile means ~40–50k frames and a few gigabytes on disk
> (video + frames).

---

## 🖼 Gallery

Opens at `http://127.0.0.1:8765/`. No auth, no admin panel — just you and the
photos.

- Grid with incremental loading, sort by quality.
- Filters: pose, expression, framing, text presence, decision status.
- Search by video, bulk selection, export.
- Lightbox: original frame, portrait crop, source, timecode and metrics.

| Key | Action |
|---|---|
| `A` | approve |
| `R` | reject |
| `←` / `→` | previous / next frame |
| `Esc` | close the lightbox |

Export copies approved photos into `output/selected/`:

```text
selected/
├── frontal/            frontal
├── three-quarter/      3/4
├── profile/            profile
├── expressions/
│   ├── neutral/        neutral expression
│   └── smile/          smile
├── body/
│   ├── bust/           bust
│   ├── waist/          waist-up
│   └── full/           full body
├── crops/              portrait crops
└── selected.json       source and timecode for every photo
```

---

## 🧰 Commands

| Command | What it does |
|---|---|
| `collect [--limit N]` | scrolls the Reels tab and appends links to `sources.json` |
| `download [--limit N] [--retry-failed] [--method auto\|browser\|ytdlp]` | downloads videos (video-only) |
| `download --import-dir PATH` | registers local video files |
| `frames [--video ID] [--force]` | extracts frames with FFmpeg |
| `analyze [--video ID] [--force]` | computes Apple Vision metrics |
| `curate` | filters, dedupe, categories, crops, `metadata.json` |
| `gallery` | rebuilds `gallery.html` |
| `serve [--port N] [--no-open]` | starts the local gallery server |
| `export [--ids a,b]` | copies approved photos into `selected/` |
| `status` | pipeline status |
| `doctor` | environment check |
| `cookies` | exports Instagram cookies from the browser for yt-dlp |
| `run [--limit N] [--serve]` | full cycle in one command |

All stages are idempotent: already processed videos and frames are skipped,
`--force` recomputes them.

---

## 🔬 What is measured

`src/analyze.swift` computes, per frame:

| Group | Metrics |
|---|---|
| Face | count, size, position, whether it is clipped by the frame edge |
| Quality | `VNDetectFaceCaptureQuality`, Laplacian variance, contrast |
| Light | face brightness, over/underexposed ratio, saturation |
| Pose | yaw / roll, visible body joints (`VNDetectHumanBodyPose`) |
| Expression | smile and mouth openness from lip landmarks |
| Text | OCR boxes, overlap with the face, total caption area |
| Scene | local `VNClassifyImageRequest` labels (incl. medical) |
| Dedupe | 64-bit dHash of the frame and of the face |

Thresholds live in `config.json → analysis` and are tuned per profile.

**The filter rejects:** no face, multiple faces, face too small or clipped,
low quality, blur, over/underexposure, extreme tilt or yaw, text over the face,
incomplete landmarks, monochrome frames, medical scenes or text. The rejection
reason is written to `output/rejected/manifest.json`.

**Dedupe** compares dHash and pose: neighbouring frames of the same video are
dropped when hashes are close and the pose matches; repeats across videos are
dropped on nearly identical hashes. Frames with a different angle or expression
are kept.

---

## ⚡ Why two download paths

Instagram may be unreachable from the command line while working fine in the
browser (VPN, corporate network, geo restrictions). Therefore:

1. **yt-dlp** with browser cookies — the fast default path.
2. **Browser mode** — when the CLI cannot reach Instagram. The signed DASH
   manifest is parsed from the page HTML, the highest-resolution
   **video-only** representation is selected, and the bytes are fetched inside
   the already authorized tab.

This is not a restriction bypass: it uses the same access as normal viewing.
Private, deleted or restricted reels are simply marked as errors with a reason —
CAPTCHAs are never solved.

---

## 📁 Layout

```text
InstagramExtractor/
├── src/
│   ├── cli.py              entry point and commands
│   ├── common.py           config, paths, logging, Playwriter
│   ├── collect.py          link collection
│   ├── collect_reels.js    Reels tab scrolling
│   ├── download.py         yt-dlp / browser download
│   ├── browser_download.js DASH manifest and in-page fetch
│   ├── frames.py           FFmpeg + timecodes
│   ├── analyze.py          runs the Swift analyzer
│   ├── analyze.swift       Apple Vision: faces, pose, text, dHash
│   ├── curate.py           filters, dedupe, categories
│   ├── crop.swift          portrait crops and thumbnails
│   ├── gallery.py          HTML build
│   ├── gallery.html        gallery UI
│   └── serve.py            local API and export
├── config.example.json     settings template
├── config.json             your settings (gitignored)
├── .build/                 compiled binaries (gitignored)
└── output/                 all data (gitignored)
    ├── sources.json        links
    ├── videos/             source MP4s
    ├── frames/             frames + frames_meta.json
    ├── analysis/           raw Vision metrics
    ├── candidates/         frames that passed filters (+ crops/, thumbs/)
    ├── rejected/           rejected frames + manifest.json
    ├── selected/           export by category
    ├── metadata.json       candidates and metrics
    ├── decisions.json      manual decisions
    ├── gallery.html
    └── logs/run.log
```

`candidates/` and `rejected/` are hard links to files in `frames/`, so nothing
is duplicated on disk.

---

## 🔒 Privacy

- **Everything is local.** Apple Vision, FFmpeg, dHash and the gallery run on
  your Mac. The only outbound traffic is requests to Instagram for videos,
  exactly like normal viewing.
- **No identity recognition.** The tool does not know who is in a frame; a human
  confirms the match in the gallery.
- **No data committed.** `config.json`, `output/`, cookies, videos, frames and
  decisions are excluded via `.gitignore`. The repository contains code only.
- **No generative editing.** Frames are not enhanced, redrawn or altered —
  crops are cut without changing proportions.

Use only material you have the rights to. You are responsible for complying with
copyright and personal data laws.

---

## ❓ FAQ

<details>
<summary><b>The gallery is empty</b></summary>

Run `curate` first. Check that `output/metadata.json` is not empty and that
`output/analysis` contains results.
</details>

<details>
<summary><b>yt-dlp: Connection timed out</b></summary>

Direct access to Instagram is blocked. Set `download.mode = "browser"` in
`config.json` — downloads will go through the authorized tab.
</details>

<details>
<summary><b>"No new videos"</b></summary>

Every link is already downloaded or marked as failed. Retry with:
`python3 src/cli.py download --retry-failed`.
</details>

<details>
<summary><b>Too few angles or full-body shots</b></summary>

That is a property of the source reels. Add your own videos:
`python3 src/cli.py download --import-dir ~/Movies/refs`, then
`frames && analyze && curate`. Or relax the thresholds in `config.json`.
</details>

<details>
<summary><b>I want a different fps or JPEG quality</b></summary>

Set `frames.fps` and `frames.jpeg_quality` in `config.json`. After changing
them, delete `output/frames/` and run `frames` again.
</details>

<details>
<summary><b>Where do I get Playwriter</b></summary>

`npm i -g playwriter`, install the browser extension and sign in to Instagram.
Verify with `python3 src/cli.py doctor`.
</details>

---

## 🛠 Tech

`Python 3` (stdlib only) · `Swift 6` · `Apple Vision` · `FFmpeg` · `yt-dlp` ·
`Playwriter` · plain `HTML/CSS/JS`.

---

## 📄 License

[MIT](LICENSE). Provided as is, without warranty.
