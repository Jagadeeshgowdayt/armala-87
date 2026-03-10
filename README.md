# Armala Video Automation Tool

Automatically composes a single polished MP4 from multiple video clips, a
Kannada narration track, background music, and plain-text Kannada captions.

---

## Features

| Feature | Detail |
|---|---|
| Clip merging | Sequential concat with smooth **crossfade** transitions |
| Audio | Narration at 100 % + background music at **8 %** (configurable) |
| Captions | Plain Kannada text → timed **ASS subtitles** with fade-in animation |
| Unicode | Full UTF-8 / Kannada script support via ASS subtitle encoding |
| Interface | **CLI** for scripts and batch use, **GUI** (Tkinter) for ease of use |
| Export | H.264 / AAC MP4, web-optimised (`-movflags +faststart`) |

---

## Requirements

### Python
Python **3.8 or later** is required.  
No third-party Python packages are needed — only the standard library is used.

### FFmpeg
FFmpeg **4.3 or later** must be installed and available on `PATH`.

**Windows:**
1. Download a build from <https://www.gyan.dev/ffmpeg/builds/> (choose the *full* build).
2. Extract the archive and add the `bin\` folder to your system `PATH`.
3. Verify: open a new terminal and run `ffmpeg -version`.

**macOS (Homebrew):**
```
brew install ffmpeg
```

**Ubuntu / Debian:**
```
sudo apt update && sudo apt install ffmpeg
```

### Kannada Font
For captions to render correctly install **Noto Sans Kannada**:

- **Windows:** Download from [Google Fonts](https://fonts.google.com/noto/specimen/Noto+Sans+Kannada), double-click the `.ttf` file, click *Install*.
- **macOS:** Same download, drag into Font Book.
- **Linux:** `sudo apt install fonts-noto` or `fc-cache -fv` after copying the `.ttf` to `~/.fonts/`.

If the font is not installed, FFmpeg will fall back to a default font that may
not render Kannada glyphs correctly.

---

## Quick Start

### GUI mode (recommended for first-time use)

```bash
python video_tool.py
```

Or explicitly:

```bash
python video_tool.py --gui
```

The GUI lets you:
- Pick video clips (in order) via a file dialog
- Browse for narration audio, background music, and caption text file
- Adjust transition duration, music volume, font name and size
- Watch per-step progress in a log window
- Start rendering with one click

### CLI mode

```bash
python video_tool.py \
    --clips clip01.mp4 clip02.mp4 clip03.mp4 clip04.mp4 clip05.mp4 \
             clip06.mp4 clip07.mp4 clip08.mp4 clip09.mp4 clip10.mp4 \
    --narration voice.wav \
    --music background.mp3 \
    --captions captions.txt \
    --output final.mp4
```

Windows PowerShell (use backtick for line continuation):

```powershell
python video_tool.py `
    --clips clip01.mp4 clip02.mp4 `
    --narration voice.wav `
    --music background.mp3 `
    --captions captions.txt `
    --output final.mp4
```

---

## All Options

```
--clips FILE [FILE ...]   Video clip files in playback order (mp4/mov/avi/mkv)
--narration FILE          Kannada narration audio (wav/mp3/aac)
--music FILE              Background music (mp3/wav/aac)
--captions FILE           Plain-text caption file, UTF-8, one line per caption
--output FILE             Output MP4 path  [default: final_output.mp4]
--transition S            Crossfade duration in seconds  [default: 0.5]
--music-volume F          Music volume 0.0–1.0  [default: 0.08]
--font NAME               Caption font name  [default: Noto Sans Kannada]
--font-size N             Caption font size in pixels  [default: 52]
--width N                 Output width   [default: 1920]
--height N                Output height  [default: 1080]
--gui                     Launch the graphical interface
```

---

## Caption File Format

Create a plain `.txt` file saved as **UTF-8** with one Kannada phrase per line.
Empty lines are ignored.  
Caption timing is automatically distributed across the narration duration.

**Example (`captions.txt`):**
```
ನಮಸ್ಕಾರ, ಇದು ಅರ್ಮಲಾ ವೀಡಿಯೋ ಸಾಧನ.
ಈ ಉಪಕರಣವು ಅನೇಕ ವೀಡಿಯೋ ಕ್ಲಿಪ್‌ಗಳನ್ನು ಒಂದಾಗಿ ಮಾಡುತ್ತದೆ.
ಕನ್ನಡ ನಿರೂಪಣೆಯ ಧ್ವನಿಯನ್ನು ಸೇರಿಸಲಾಗುತ್ತದೆ.
ಅಂತಿಮ ವೀಡಿಯೋ MP4 ಫಾರ್ಮ್ಯಾಟ್‌ನಲ್ಲಿ ರಫ್ತಾಗುತ್ತದೆ.
```

A sample file is included: `captions_sample.txt`.

---

## Pipeline Overview

```
Input clips (muted)
      │
      ▼ Step 1 — Mute & normalise
      │  • Strip original audio
      │  • Scale to target resolution (default 1920×1080)
      │  • Set 30 fps, yuv420p, SAR=1
      │
      ▼ Step 2 — Merge with crossfade transitions
      │  • FFmpeg xfade filter (fade between each pair of clips)
      │
      ▼ Step 3 — Generate Kannada subtitles
      │  • Parse plain-text captions
      │  • Distribute timing evenly across narration duration
      │  • Write ASS subtitle file with fade-in animation
      │
      ▼ Step 4 — Compose final video
         • Burn ASS subtitles into video frames
         • Mix narration (100 %) + looped background music (8 %)
         • Export H.264 / AAC MP4
```

---

## Troubleshooting

| Problem | Solution |
|---|---|
| `ffmpeg` not found | Install FFmpeg and add its `bin/` folder to `PATH`. |
| Kannada text shows boxes | Install **Noto Sans Kannada** font and restart. |
| Clips out of order | Pass `--clips` in the exact desired playback order. |
| Transition artefacts | Reduce `--transition` (e.g. `0.3`) or ensure clips are longer than the transition. |
| Final video too short | The output is `-shortest`: it ends when the narration ends. Trim/extend your narration accordingly. |
| Audio out of sync | Ensure the narration file does not have a long silent lead-in. |
| Subtitle timing off | Add more caption lines to get shorter, more frequent segments. |
