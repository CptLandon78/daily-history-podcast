# Daily History podcast

Personal podcast feed. Publish an episode with `scripts/publish_episode.py` (see `--help`).
Feed: https://CptLandon78.github.io/daily-history-podcast/feed.xml

## Voice and rendering

- **New episodes (from 2026-12-13):** enhanced renderer (`scripts/render_enhanced.py`), voice `en-GB-RyanNeural`, rate `-5%`, no pitch shift.
  Each paragraph is rendered separately; ~0.7 s silence between paragraphs and ~1.6 s at major transitions
  (after the opening line, at section breaks, before the closing "That was ..."). Mastering: 80 Hz high-pass and
  two-pass loudness normalisation (about -16 LUFS, -1.5 dBTP). Output: MP3 mono 24 kHz, 64 kbps.
- **Episodes 1400-1410:** original renderer, voice `en-GB-ThomasNeural`, rate `-8%`, pitch `-3Hz`, 40 kbps.
  These are left as published. `--legacy` still uses that old renderer.
- Both `--text-file` (markdown) and `--spoken-file` (plain text, paragraphs separated by blank lines) work.
  In a spoken file, two or more blank lines in a row mark a section break.
- `--repo DIR` writes output to another folder instead of this repo (for testing).
