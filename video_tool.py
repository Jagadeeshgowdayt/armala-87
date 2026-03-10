#!/usr/bin/env python3
"""
Armala Video Automation Tool
============================
Compose a Shorts/Reels-ready vertical video (1080×1920) from multiple clips,
a Kannada narration track, background music, and plain-text Kannada captions.

Usage – CLI:
    python video_tool.py --clips c1.mp4 c2.mp4 ... --narration voice.wav \
                         --music bgm.mp3 --captions captions.txt

Usage – GUI:
    python video_tool.py --gui
    python video_tool.py          # no arguments also launches the GUI

Requirements:
    • Python 3.8+  (standard-library only — no pip packages needed)
    • FFmpeg ≥ 4.3 installed and available on PATH
    • "Noto Sans Kannada" font installed on the system for correct caption rendering
    • Output format: 1080×1920  9:16 vertical  optimised for YouTube Shorts / Reels / TikTok
"""

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import threading
import unicodedata
from pathlib import Path

# ──────────────────────────────────────────────────────────────────────────────
# Low-level helpers
# ──────────────────────────────────────────────────────────────────────────────

def check_dependencies() -> None:
    """Abort early if FFmpeg / ffprobe are not on PATH."""
    missing = [t for t in ("ffmpeg", "ffprobe") if shutil.which(t) is None]
    if missing:
        sys.exit(
            f"ERROR: {', '.join(missing)} not found on PATH.\n"
            "Install FFmpeg (https://ffmpeg.org/download.html) and add it to PATH."
        )


def ffmpeg_escape_path(path: Path) -> str:
    """
    Escape a filesystem path for use inside an FFmpeg -vf / filter_complex string.

    FFmpeg uses ':' as the option delimiter inside filter strings.
    On Windows the drive-letter colon must be escaped as '\\:'.
    """
    p = str(path).replace("\\", "/")
    if platform.system() == "Windows" and len(p) >= 2 and p[1] == ":":
        p = p[0] + "\\:" + p[2:]
    return p


def run_ffprobe(file: Path) -> dict:
    """Return parsed ffprobe JSON for a media file."""
    cmd = [
        "ffprobe", "-v", "quiet",
        "-print_format", "json",
        "-show_format", "-show_streams",
        str(file),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
    if result.returncode != 0:
        sys.exit(f"ERROR: ffprobe failed on '{file}':\n{result.stderr.strip()}")
    return json.loads(result.stdout)


def get_duration(file: Path) -> float:
    """Return media file duration in seconds (float)."""
    info = run_ffprobe(file)
    try:
        return float(info["format"]["duration"])
    except (KeyError, ValueError) as exc:
        sys.exit(f"ERROR: Cannot read duration of '{file}': {exc}")


def run_ffmpeg(args: list, desc: str = "", cwd: str = None) -> None:
    """
    Execute an FFmpeg command, streaming its output to the terminal.
    Uses -loglevel warning so only warnings/errors are shown (stats still appear).
    cwd: optional working directory for the subprocess (used to pass relative
         paths to FFmpeg, avoiding Windows drive-letter colon parsing issues).
    """
    if desc:
        print(f"\n  → {desc} …")
    cmd = ["ffmpeg", "-loglevel", "warning", "-stats"] + args
    result = subprocess.run(cmd, cwd=cwd)
    if result.returncode != 0:
        sys.exit(f"\nERROR: FFmpeg failed during: {desc or '(unknown step)'}")


# ──────────────────────────────────────────────────────────────────────────────
# Pipeline steps
# ──────────────────────────────────────────────────────────────────────────────

DEFAULT_FONT = "Noto Sans Kannada"

# Font search order: bold variants preferred so glyphs are thick and clear.
_FONT_CANDIDATES = [
    ("Noto Sans Kannada", [
        "NotoSansKannada-Bold.ttf",
        "NotoSansKannada-Regular.ttf",
        "NotoSansKannada[wdth,wght].ttf",
        "NotoSansKannada.ttf",
    ]),
    ("Noto Serif Kannada", [
        "NotoSerifKannada-Bold.ttf",
        "NotoSerifKannada-Regular.ttf",
        "NotoSerifKannada.ttf",
    ]),
    ("Tunga",      ["Tunga.ttf", "tunga.ttf", "TUNGA.TTF"]),
    ("Nirmala UI", ["NirmalaUI.ttf", "NirmalaB.ttf"]),
]


def find_kannada_font() -> tuple:
    """
    Locate a Kannada-capable Unicode font on the host system.

    Returns (face_name, absolute_path) on success, or (None, None) when no
    matching font file is found.  face_name is the ASS Fontname value.

    libass (used by FFmpeg's ass filter) discovers fonts by scanning the
    directory passed via fontsdir=<dir>.  Copying the font file into
    work_dir and passing fontsdir=. is the most portable approach on
    Windows, where system font enumeration via fontconfig is unreliable.
    """
    if platform.system() == "Windows":
        search_dirs = [
            Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts",
            Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "Windows" / "Fonts",
        ]
    elif platform.system() == "Darwin":
        search_dirs = [
            Path("/Library/Fonts"),
            Path("/System/Library/Fonts"),
            Path.home() / "Library" / "Fonts",
        ]
    else:
        search_dirs = [
            Path("/usr/share/fonts"),
            Path("/usr/local/share/fonts"),
            Path.home() / ".fonts",
            Path.home() / ".local" / "share" / "fonts",
        ]

    for face_name, filenames in _FONT_CANDIDATES:
        for d in search_dirs:
            if not d.exists():
                continue
            for fn in filenames:
                fp = d / fn
                if fp.exists():
                    return face_name, str(fp)
            # Recursive scan — needed on Linux where fonts live in subdirs
            for fn in filenames:
                hits = list(d.rglob(fn))
                if hits:
                    return face_name, str(hits[0])

    return None, None

def mute_and_normalize(
    clips: list,
    work_dir: Path,
    width: int,
    height: int,
) -> list:
    """
    Step 1 – Remove audio from every clip and normalize to a uniform resolution,
    frame-rate (30 fps), pixel format, and sample-aspect-ratio.
    Returns a list of Path objects pointing to the processed clips.
    """
    out_clips = []
    total = len(clips)
    for i, clip in enumerate(clips, 1):
        out = work_dir / f"norm_{i:02d}.mp4"
        print(f"    [{i:02d}/{total:02d}] {Path(clip).name}")
        # Smart-crop to vertical format (9:16):
        #   1. scale so the frame fills AT LEAST the target dimensions
        #      (force_original_aspect_ratio=increase)
        #   2. center-crop exactly to target  → no black bars, no stretching
        # Landscape 16:9 → portrait 9:16 zooms into the horizontal centre,
        # which is the correct behaviour for Shorts/Reels.
        vf = (
            f"scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height},"
            f"fps=30,format=yuv420p,setsar=1"
        )
        run_ffmpeg(
            [
                "-y", "-i", str(clip),
                "-an",          # strip all original audio
                "-vf", vf,
                "-c:v", "libx264", "-preset", "fast", "-crf", "18",
                str(out),
            ],
        )
        out_clips.append(out)
    return out_clips


def merge_with_transitions(
    clips: list,
    work_dir: Path,
    td: float,
) -> Path:
    """
    Step 2 – Concatenate clips using FFmpeg's xfade (crossfade) filter.

    For N clips with durations d₀…dₙ₋₁ and transition length td:
        offset[k] = Σ(d[j] for j in 0..k-1) − k × td

    Returns the path to the merged video.
    """
    out = work_dir / "merged.mp4"

    if len(clips) == 1:
        shutil.copy(str(clips[0]), str(out))
        return out

    # Validate transition duration against shortest clip
    durations = [get_duration(c) for c in clips]
    min_dur = min(durations)
    if td >= min_dur:
        td = max(0.1, min_dur * 0.3)
        print(f"  WARNING: Transition reduced to {td:.2f}s to fit shortest clip ({min_dur:.2f}s).")

    # Build -i arguments
    inputs: list = []
    for c in clips:
        inputs += ["-i", str(c)]

    # Build chained xfade filter
    filter_parts: list = []
    prev_label = "[0:v]"
    cumulative = 0.0

    for k in range(1, len(clips)):
        cumulative += durations[k - 1] - td
        out_label = "[vout]" if k == len(clips) - 1 else f"[xf{k}]"
        filter_parts.append(
            f"{prev_label}[{k}:v]"
            f"xfade=transition=fade:duration={td:.4f}:offset={cumulative:.4f}"
            f"{out_label}"
        )
        prev_label = out_label

    run_ffmpeg(
        ["-y"] + inputs + [
            "-filter_complex", ";".join(filter_parts),
            "-map", "[vout]",
            "-c:v", "libx264", "-preset", "fast", "-crf", "18",
            str(out),
        ],
        desc="Merging clips with crossfade transitions",
    )
    return out


def seconds_to_ass(s: float) -> str:
    """Convert a float number of seconds to ASS timestamp format  H:MM:SS.cc"""
    cs = int(round((s % 1) * 100))
    total = int(s)
    h, rem = divmod(total, 3600)
    m, sec = divmod(rem, 60)
    return f"{h}:{m:02d}:{sec:02d}.{cs:02d}"


def _split_into_chunks(text: str, n: int) -> list:
    """
    Split *text* into groups of at most *n* space-delimited word tokens.

    Kannada (and all Indic scripts) use ordinary Unicode space (U+0020) as
    the word separator, the same as Latin text.  Python's str.split() always
    splits on those boundaries, so no glyph cluster is ever broken mid-word.
    Each returned chunk is a well-formed Unicode string (NFC normalised by
    the caller) and is safe to pass directly into an ASS Dialogue line.
    """
    words = text.split()
    return [
        " ".join(words[i : i + n])
        for i in range(0, len(words), n)
        if words[i : i + n]
    ]


def generate_ass_subtitles(
    text_file: str,
    total_duration: float,
    out_path: Path,
    font: str,
    font_size: int,
    words_per_chunk: int = 4,
) -> Path | None:
    """
    Step 3 – Parse plain-text Kannada captions and generate a Shorts-style
    ASS subtitle file optimised for 1080×1920 vertical video.

    Unicode / glyph safety
    ----------------------
    • Every source line is NFC-normalised before processing.  This resolves
      inconsistencies in how Kannada combining characters (e.g. vowel signs,
      virama) arrive from different text editors, preventing the "half letter"
      display bug where libass receives decomposed codepoint sequences.
    • Chunking splits only at Unicode space boundaries, so no consonant
      cluster is split across two caption events.
    • The ASS file is written in UTF-8-with-BOM so that libass and FFmpeg
      both detect the encoding unambiguously on Windows.

    Timing
    ------
    Caption display time is proportional to word count: a chunk with more
    words stays on screen longer than a short one, giving the viewer just
    enough time to read each phrase naturally.

    Returns the Path to the ASS file, or None if the caption file is empty.
    """
    raw = Path(text_file).read_text(encoding="utf-8")
    # NFC-normalise every line: ensures Kannada combining characters are in
    # canonical composed form, preventing broken-glyph rendering in libass.
    source_lines = [
        unicodedata.normalize("NFC", ln.strip())
        for ln in raw.splitlines()
        if ln.strip()
    ]

    if not source_lines:
        print("  WARNING: caption file is empty — subtitles will be skipped.")
        return None

    # Split each line into short word-boundary chunks
    segments: list = []
    for line in source_lines:
        segments.extend(_split_into_chunks(line, words_per_chunk))

    # Proportional timing: a chunk with k words gets (k / total_words) * duration
    word_counts = [max(1, len(s.split())) for s in segments]
    total_words = sum(word_counts)
    slot_durations = [total_duration * (wc / total_words) for wc in word_counts]

    gap = 0.08   # brief silence between consecutive captions (seconds)

    # ── ASS header ────────────────────────────────────────────────────────────
    # PlayRes must match the output resolution (1080×1920 portrait).
    # WrapStyle 1 = end-of-line wrap only (no smart-wrap that can reorder
    # multi-word Kannada phrases mid-display).
    # Alignment 2 = bottom-centre.
    # MarginV 200 px keeps captions above the Shorts/Reels platform UI.
    header = (
        "[Script Info]\n"
        "Title: Armala Kannada Shorts Subtitles\n"
        "ScriptType: v4.00+\n"
        "WrapStyle: 1\n"
        "PlayResX: 1080\n"
        "PlayResY: 1920\n"
        "ScaledBorderAndShadow: yes\n"
        "\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
        "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, "
        "ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        # PrimaryColour  &H00FFFFFF  → white
        # OutlineColour  &H00000000  → black 4px outline
        # BackColour     &H00000000  → black 2px shadow
        # Bold -1, BorderStyle 1 (outline+shadow), Alignment 2 (bottom-centre)
        f"Style: Default,{font},{font_size},"
        "&H00FFFFFF,&H000000FF,&H00000000,&H00000000,"
        "-1,0,0,0,100,100,1,0,1,4,2,2,60,60,200,1\n"
        "\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )

    events: list = []
    cursor = 0.0
    for chunk, slot in zip(segments, slot_durations):
        start = cursor
        end   = cursor + slot - gap
        cursor += slot
        # Pop-in animation:
        #   \fad(150,180)                → fade-in 150 ms, fade-out 180 ms
        #   \t(0,180,\fscx108\fscy108)   → scale to 108% during first 180 ms
        #   \t(180,320,\fscx100\fscy100) → settle to 100% by 320 ms
        anim = (
            "{\\fad(150,180)"
            "\\t(0,180,\\fscx108\\fscy108)"
            "\\t(180,320,\\fscx100\\fscy100)}"
        )
        events.append(
            f"Dialogue: 0,{seconds_to_ass(start)},{seconds_to_ass(end)},"
            f"Default,,0,0,0,,{anim}{chunk}"
        )

    # Write UTF-8-with-BOM so Windows tools (and libass on Windows) detect
    # encoding automatically and render Kannada glyphs correctly.
    out_path.write_bytes((header + "\n".join(events) + "\n").encode("utf-8-sig"))
    print(
        f"  {len(source_lines)} source lines → {len(segments)} caption chunks"
        f"  (proportional timing, NFC-normalised, UTF-8-BOM)"
    )
    return out_path


def compose_final(
    merged_video: Path,
    narration: str,
    music: str,
    ass_file: Path | None,
    output: Path,
    music_vol: float,
    work_dir: Path,
) -> None:
    """
    Step 4 – Combine everything into the final MP4.

    Two-pass strategy (avoids the Windows path bug in FFmpeg's ass filter
    when embedded inside -filter_complex):

      Pass 1 — audio mix:
        • -filter_complex handles narration + background music only.
        • Video stream is copied as-is (fast, lossless for this step).
        • -shortest trims the output to narration length.

      Pass 2 — subtitle burn (only when captions are present):
        • Plain -vf ass=... (NOT inside filter_complex).
        • ffmpeg_escape_path() correctly handles the Windows C:\\ drive colon
          in this context (\\: → literal :).
        • Audio stream is copied from pass-1 output unchanged.
    """
    audio_fc = (
        "[1:a]aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo,"
        "volume=1.0[narr];"
        f"[2:a]aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo,"
        f"volume={music_vol:.4f}[bgm];"
        "[narr][bgm]amix=inputs=2:duration=first:dropout_transition=3[aout]"
    )

    if ass_file:
        # ── Pass 1: mix audio; copy video (fast intermediate) ────────────────
        pass1 = work_dir / "audio_mixed.mp4"
        run_ffmpeg(
            [
                "-y",
                "-i", str(merged_video),
                "-i", str(narration),
                "-stream_loop", "-1", "-i", str(music),
                "-filter_complex", audio_fc,
                "-map", "0:v",
                "-map", "[aout]",
                "-c:v", "copy",
                "-c:a", "aac", "-b:a", "192k",
                "-shortest",
                str(pass1),
            ],
            desc="Pass 1/2 — mixing audio tracks",
        )

        # ── Pass 2: burn subtitles ────────────────────────────────────────────
        # cwd=work_dir + bare filename "subtitles.ass" avoids the Windows
        # drive-letter colon bug in FFmpeg's ass filter.
        # fontsdir=. tells libass to scan work_dir for font files; the
        # Kannada font is copied there by run_pipeline before this call.
        run_ffmpeg(
            [
                "-y",
                "-i", str(pass1),
                "-vf", "ass=subtitles.ass:fontsdir=.",
                "-c:v", "libx264", "-preset", "medium", "-crf", "20",
                "-c:a", "copy",
                "-movflags", "+faststart",
                str(output),
            ],
            desc="Pass 2/2 — burning Kannada subtitles",
            cwd=str(work_dir),
        )

    else:
        # No subtitles: single pass, audio mix + encode
        run_ffmpeg(
            [
                "-y",
                "-i", str(merged_video),
                "-i", str(narration),
                "-stream_loop", "-1", "-i", str(music),
                "-filter_complex", audio_fc,
                "-map", "0:v",
                "-map", "[aout]",
                "-c:v", "libx264", "-preset", "medium", "-crf", "20",
                "-c:a", "aac", "-b:a", "192k",
                "-movflags", "+faststart",
                "-shortest",
                str(output),
            ],
            desc="Composing final video (audio mix)",
        )


# ──────────────────────────────────────────────────────────────────────────────
# Orchestrator
# ──────────────────────────────────────────────────────────────────────────────

def _section(n: int, total: int, title: str) -> None:
    print(f"\n{'─' * 62}")
    print(f"  Step {n}/{total}: {title}")
    print(f"{'─' * 62}")


def run_pipeline(
    clips: list,
    narration: str,
    music: str,
    captions: str,
    output: str,
    transition: float = 0.3,
    music_vol: float = 0.08,
    font: str = "Noto Sans Kannada",
    font_size: int = 58,
    width: int = 1080,
    height: int = 1920,
    progress_callback=None,   # optional callable(step: int, total: int, msg: str)
) -> str:
    """
    Execute the full four-step pipeline.
    Returns the resolved absolute path to the output file as a string.
    """
    check_dependencies()

    out_path   = Path(output).resolve()   # must be absolute — pass 2 runs with a different cwd
    work_dir   = Path(tempfile.mkdtemp(prefix="armala_"))
    TOTAL_STEPS = 4

    # ── Auto-detect Kannada font ──────────────────────────────────────────────
    # We override the caller-supplied `font` name with the detected face name
    # so the ASS Fontname matches what libass will actually load from work_dir.
    # The font file is copied into work_dir; compose_final passes fontsdir=.
    # to FFmpeg so libass scans that directory — bypassing the unreliable
    # Windows fontconfig path entirely.
    detected_font_name, detected_font_path = find_kannada_font()
    if detected_font_path:
        font = detected_font_name
        font_dest = work_dir / Path(detected_font_path).name
        shutil.copy2(detected_font_path, font_dest)
        font_info = f"{font}  ({Path(detected_font_path).name})"
    else:
        font_dest = None
        font_info = f"{font}  (WARNING: font file not found — glyphs may not render)"
        print(
            "  WARNING: No Kannada font found on this system.\n"
            "  Install 'Noto Sans Kannada' from https://fonts.google.com/noto\n"
            "  for correct subtitle rendering."
        )

    def progress(step: int, msg: str) -> None:
        _section(step, TOTAL_STEPS, msg)
        if progress_callback:
            progress_callback(step, TOTAL_STEPS, msg)

    print(f"\n{'═' * 62}")
    print("  Armala Video Automation Tool  •  Pipeline starting")
    print(f"{'═' * 62}")
    print(f"  Clips        : {len(clips)}")
    print(f"  Narration    : {Path(narration).name}")
    print(f"  Music        : {Path(music).name}")
    print(f"  Captions     : {Path(captions).name}")
    print(f"  Output       : {out_path}")
    print(f"  Resolution   : {width}\u00d7{height} @ 30 fps  (9:16 vertical)")
    print(f"  Transition   : {transition}s crossfade")
    print(f"  Music volume : {int(music_vol * 100)}%  (narration dominant)")
    print(f"  Font         : {font_info}  {font_size}px")
    print(f"  Temp dir     : {work_dir}")

    try:
        progress(1, "Muting & normalising video clips")
        normalised = mute_and_normalize(clips, work_dir, width, height)

        progress(2, "Merging clips with crossfade transitions")
        merged = merge_with_transitions(normalised, work_dir, transition)

        progress(3, "Generating Kannada ASS subtitle file")
        narr_dur = get_duration(narration)
        print(f"  Narration duration : {narr_dur:.2f}s")
        ass_file = generate_ass_subtitles(
            captions, narr_dur, work_dir / "subtitles.ass", font, font_size,
            words_per_chunk=4,
        )

        progress(4, "Composing final video")
        compose_final(merged, narration, music, ass_file, out_path, music_vol, work_dir)

        resolved = str(out_path.resolve())
        print(f"\n{'═' * 62}")
        print(f"  Done!  Output: {resolved}")
        print(f"{'═' * 62}\n")
        return resolved

    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


# ──────────────────────────────────────────────────────────────────────────────
# Tkinter GUI
# ──────────────────────────────────────────────────────────────────────────────

def run_gui() -> None:
    """Launch the graphical file-picker interface."""
    try:
        import tkinter as tk
        from tkinter import ttk, filedialog, messagebox, scrolledtext
    except ImportError:
        sys.exit("ERROR: tkinter is not available. Use CLI mode instead.")

    # ── colour palette (dark) ─────────────────────────────────────────────────
    BG    = "#1e1e2e"
    BG2   = "#313244"
    FG    = "#cdd6f4"
    BLUE  = "#89b4fa"
    GREEN = "#a6e3a1"
    RED   = "#f38ba8"
    FONT  = ("Segoe UI", 10)
    FONTB = ("Segoe UI", 10, "bold")

    root = tk.Tk()
    root.title("Armala Video Automation Tool")
    root.geometry("790x660")
    root.resizable(True, True)
    root.configure(bg=BG)

    style = ttk.Style()
    style.theme_use("clam")
    for cls in ("TFrame", "TLabelframe", "TLabelframe.Label"):
        style.configure(cls, background=BG, foreground=FG)
    style.configure("TLabel",  background=BG,  foreground=FG,   font=FONT)
    style.configure("TButton", background=BLUE, foreground=BG,  font=FONTB, padding=5)
    style.map("TButton", background=[("active", "#74c7ec"), ("disabled", BG2)])
    style.configure("TEntry",  fieldbackground=BG2, foreground=FG, font=FONT,
                    insertcolor=FG)
    style.configure("Horizontal.TProgressbar",
                    troughcolor=BG2, background=BLUE, bordercolor=BG, lightcolor=BLUE,
                    darkcolor=BLUE)

    # ── state ─────────────────────────────────────────────────────────────────
    selected_clips: list = []
    clips_label  = tk.StringVar(value="No clips selected")
    narration_v  = tk.StringVar()
    music_v      = tk.StringVar()
    captions_v   = tk.StringVar()
    output_v     = tk.StringVar(value="final_shorts.mp4")
    transition_v = tk.StringVar(value="0.3")
    musvol_v     = tk.StringVar(value="8")
    font_v       = tk.StringVar(value="Noto Sans Kannada")
    fontsize_v   = tk.StringVar(value="58")

    # ── file pickers ──────────────────────────────────────────────────────────
    def pick_clips():
        files = filedialog.askopenfilenames(
            title="Select Video Clips (in order)",
            filetypes=[("Video files", "*.mp4 *.mov *.avi *.mkv"), ("All files", "*.*")],
        )
        if files:
            selected_clips.clear()
            selected_clips.extend(files)
            clips_label.set(f"{len(files)} clip(s) selected")

    def pick(var: tk.StringVar, title: str, types: list) -> None:
        f = filedialog.askopenfilename(title=title, filetypes=types)
        if f:
            var.set(f)

    def pick_output() -> None:
        f = filedialog.asksaveasfilename(
            title="Save Output As", defaultextension=".mp4",
            filetypes=[("MP4 Video", "*.mp4")],
        )
        if f:
            output_v.set(f)

    # ── layout ────────────────────────────────────────────────────────────────
    tk.Label(
        root, text="Armala Video Automation Tool",
        font=("Segoe UI", 15, "bold"), bg=BG, fg=BLUE,
    ).pack(pady=(14, 2))
    tk.Label(
        root, text="YouTube Shorts / Reels / TikTok  \u2022  1080\u00d71920 vertical  \u2022  Kannada captions  \u2022  Powered by FFmpeg",
        font=FONT, bg=BG, fg=FG,
    ).pack(pady=(0, 10))

    # Input files
    io_frm = ttk.LabelFrame(root, text=" Input Files ", padding=10)
    io_frm.pack(fill="x", padx=18, pady=4)

    def file_row(parent, label: str, var, btn_lbl: str, cmd, readonly=False):
        row = ttk.Frame(parent)
        row.pack(fill="x", pady=3)
        ttk.Label(row, text=label, width=19, anchor="w").pack(side="left")
        if readonly:
            ttk.Label(row, textvariable=var, width=44, anchor="w",
                      foreground=BLUE).pack(side="left", padx=4)
        else:
            ttk.Entry(row, textvariable=var, width=44).pack(side="left", padx=4)
        ttk.Button(row, text=btn_lbl, command=cmd).pack(side="left")

    file_row(io_frm, "Video Clips:", clips_label,
             "Select Clips", pick_clips, readonly=True)
    file_row(io_frm, "Narration Audio:", narration_v, "Browse",
             lambda: pick(narration_v, "Narration Audio",
                          [("Audio", "*.wav *.mp3 *.aac *.ogg"), ("All", "*.*")]))
    file_row(io_frm, "Background Music:", music_v, "Browse",
             lambda: pick(music_v, "Background Music",
                          [("Audio", "*.mp3 *.wav *.aac"), ("All", "*.*")]))
    file_row(io_frm, "Captions (.txt):", captions_v, "Browse",
             lambda: pick(captions_v, "Caption Text File",
                          [("Text files", "*.txt"), ("All", "*.*")]))
    file_row(io_frm, "Output File:", output_v, "Save As", pick_output)

    # Settings
    cfg_frm = ttk.LabelFrame(root, text=" Settings ", padding=10)
    cfg_frm.pack(fill="x", padx=18, pady=4)
    cfg_row = ttk.Frame(cfg_frm)
    cfg_row.pack(fill="x")

    def cfg_col(parent, label: str, var, width=9):
        f = ttk.Frame(parent)
        f.pack(side="left", padx=12)
        ttk.Label(f, text=label).pack(anchor="w")
        ttk.Entry(f, textvariable=var, width=width).pack()

    cfg_col(cfg_row, "Transition (s)", transition_v)
    cfg_col(cfg_row, "Music Volume (%)", musvol_v)
    cfg_col(cfg_row, "Caption Font", font_v, width=26)
    cfg_col(cfg_row, "Font Size", fontsize_v)

    # Progress + log
    prog_frm = ttk.LabelFrame(root, text=" Progress ", padding=8)
    prog_frm.pack(fill="both", expand=True, padx=18, pady=4)

    progressbar = ttk.Progressbar(
        prog_frm, mode="determinate", maximum=4,
        style="Horizontal.TProgressbar",
    )
    progressbar.pack(fill="x", pady=(0, 6))

    log_box = scrolledtext.ScrolledText(
        prog_frm, height=8, bg=BG2, fg=FG,
        font=("Consolas", 9), insertbackground=FG, relief="flat", state="disabled",
    )
    log_box.pack(fill="both", expand=True)

    def log(msg: str, colour: str = FG) -> None:
        log_box.config(state="normal")
        log_box.insert("end", msg + "\n")
        log_box.tag_add("last_line", "end-2l", "end-1l")
        log_box.tag_config("last_line", foreground=colour)
        log_box.see("end")
        log_box.config(state="disabled")
        root.update_idletasks()

    def on_progress(step: int, total: int, msg: str) -> None:
        progressbar["value"] = step
        log(f"[{step}/{total}] {msg}", colour=BLUE)

    # Render button + status
    btn_frm = ttk.Frame(root)
    btn_frm.pack(pady=8)
    status_v = tk.StringVar(value="Ready")
    ttk.Label(btn_frm, textvariable=status_v).pack(side="right", padx=12)
    render_btn = ttk.Button(btn_frm, text="▶  Start Rendering")
    render_btn.pack(side="left", padx=12)

    # ── render logic (runs in a background thread) ────────────────────────────
    def validate() -> bool:
        errs = []
        if not selected_clips:
            errs.append("• Select at least one video clip.")
        if not narration_v.get():
            errs.append("• Select a narration audio file.")
        if not music_v.get():
            errs.append("• Select a background music file.")
        if not captions_v.get():
            errs.append("• Select a captions .txt file.")
        if errs:
            messagebox.showerror("Missing Input", "\n".join(errs))
            return False
        return True

    def do_render() -> None:
        if not validate():
            return
        try:
            transition = float(transition_v.get())
            music_vol  = float(musvol_v.get()) / 100.0
            fs         = int(fontsize_v.get())
        except ValueError:
            messagebox.showerror(
                "Invalid Input",
                "Transition, music volume, and font size must be numbers.",
            )
            return

        render_btn.config(state="disabled")
        status_v.set("Rendering…")
        log_box.config(state="normal")
        log_box.delete("1.0", "end")
        log_box.config(state="disabled")
        progressbar["value"] = 0

        def worker() -> None:
            try:
                result = run_pipeline(
                    clips=selected_clips,
                    narration=narration_v.get(),
                    music=music_v.get(),
                    captions=captions_v.get(),
                    output=output_v.get(),
                    transition=transition,
                    music_vol=music_vol,
                    font=font_v.get(),
                    font_size=fs,
                    width=1080,
                    height=1920,
                    progress_callback=lambda s, t, m: root.after(0, on_progress, s, t, m),
                )
                root.after(0, on_done, result, None)
            except SystemExit as exc:
                root.after(0, on_done, None, str(exc))
            except Exception as exc:
                root.after(0, on_done, None, str(exc))

        def on_done(result, error) -> None:
            render_btn.config(state="normal")
            if error:
                status_v.set("Failed.")
                log(f"ERROR: {error}", colour=RED)
                messagebox.showerror("Rendering Failed", str(error))
            else:
                status_v.set("Done!")
                progressbar["value"] = 4
                log(f"Saved: {result}", colour=GREEN)
                messagebox.showinfo("Done!", f"Video saved to:\n{result}")

        threading.Thread(target=worker, daemon=True).start()

    render_btn.config(command=do_render)
    root.mainloop()


# ──────────────────────────────────────────────────────────────────────────────
# CLI entry-point
# ──────────────────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Armala — Compose videos with Kannada narration and captions.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:

  # Basic usage
  python video_tool.py \\
      --clips clip1.mp4 clip2.mp4 clip3.mp4 \\
      --narration voice.wav \\
      --music bgm.mp3 \\
      --captions captions.txt \\
      --output final.mp4

  # Custom settings
  python video_tool.py \\
      --clips *.mp4 \\
      --narration voice.wav \\
      --music bgm.mp3 \\
      --captions captions.txt \\
      --transition 1.0 \\
      --music-volume 0.05 \\
      --font-size 60 \\
      --width 1280 --height 720

  # Launch GUI
  python video_tool.py --gui
        """,
    )
    parser.add_argument(
        "--clips", nargs="+", metavar="FILE",
        help="Video clip files in playback order (mp4/mov/avi/mkv)",
    )
    parser.add_argument(
        "--narration", metavar="FILE",
        help="Kannada narration audio file (wav/mp3/aac)",
    )
    parser.add_argument(
        "--music", metavar="FILE",
        help="Background music file (mp3/wav/aac)",
    )
    parser.add_argument(
        "--captions", metavar="FILE",
        help="Plain-text caption file in UTF-8 (one caption line per row)",
    )
    parser.add_argument(
        "--output", metavar="FILE", default="final_output.mp4",
        help="Output MP4 path (default: final_output.mp4)",
    )
    parser.add_argument(
        "--transition", type=float, default=0.3, metavar="S",
        help="Crossfade duration in seconds (default: 0.3)",
    )
    parser.add_argument(
        "--music-volume", type=float, default=0.08, metavar="F",
        help="Background music volume 0.0–1.0 (default: 0.08 = 8%%)",
    )
    parser.add_argument(
        "--font", default="Noto Sans Kannada",
        help="Caption font name (default: 'Noto Sans Kannada')",
    )
    parser.add_argument(
        "--font-size", type=int, default=58,
        help="Caption font size in pixels (default: 58)",
    )
    parser.add_argument(
        "--width", type=int, default=1080,
        help="Output video width in pixels (default: 1080, portrait 9:16)",
    )
    parser.add_argument(
        "--height", type=int, default=1920,
        help="Output video height in pixels (default: 1920, portrait 9:16)",
    )
    parser.add_argument(
        "--gui", action="store_true",
        help="Launch the graphical Tkinter interface",
    )

    args = parser.parse_args()

    # No arguments supplied → open GUI
    if args.gui or not any([args.clips, args.narration, args.music, args.captions]):
        run_gui()
        return

    # CLI mode — validate required arguments
    missing = [
        flag
        for flag, val in [
            ("--clips",     args.clips),
            ("--narration", args.narration),
            ("--music",     args.music),
            ("--captions",  args.captions),
        ]
        if not val
    ]
    if missing:
        parser.error(f"The following arguments are required: {', '.join(missing)}")

    run_pipeline(
        clips=args.clips,
        narration=args.narration,
        music=args.music,
        captions=args.captions,
        output=args.output,
        transition=args.transition,
        music_vol=args.music_volume,
        font=args.font,
        font_size=args.font_size,
        width=args.width,
        height=args.height,
    )


if __name__ == "__main__":
    main()
