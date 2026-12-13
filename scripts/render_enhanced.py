#!/usr/bin/env python3
"""Enhanced renderer for Daily History episodes (EXPERIMENTAL - not wired into publish_episode.py).

Paragraph-by-paragraph edge-tts rendering (no pitch shift), inserted silences at paragraph and
section boundaries, then gentle mastering (80 Hz high-pass + two-pass loudnorm to -16 LUFS / -1.5 dBTP)
and a single MP3 encode (mono 24 kHz, 64 kbps by default).

Examples
  # full episode
  python3 scripts/render_enhanced.py --markdown story.md --year 1410 --out out.mp3
  # first ~3 minutes, cut at a paragraph boundary with a fade-out
  python3 scripts/render_enhanced.py --markdown story.md --year 1410 --out s.mp3 --max-seconds 180
  # other voice / rate / bitrate
  python3 scripts/render_enhanced.py --markdown story.md --voice en-US-AndrewMultilingualNeural --rate=-5% --bitrate 96k --out x.mp3
"""
import argparse, json, os, re, shutil, subprocess, sys, tempfile, time
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import publish_episode as pe  # reuse the existing text cleaner

EDGE_TTS = "/workspace/voice-samples-env/bin/edge-tts"
SR = 24000

def sh(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("failed: %s\n%s" % (" ".join(map(str, cmd)), r.stderr[-1500:]))
    return r

# ---------- structure: paragraphs + where section breaks were ----------
def segments_from_markdown(md, year=None):
    """Return list of (spoken_text, major_break_before). Uses publish_episode.markdown_to_spoken."""
    lines = md.replace("\r\n", "\n").split("\n")
    # find the title line index (first H1) and mark headings after it
    marked, seen_title = [], False
    for ln in lines:
        s = ln.strip()
        if not seen_title and re.match(r"^#\s+", s):
            seen_title = True; marked.append(ln); continue
        if re.match(r"^#{2,6}\s+", s) or re.match(r"^(-{3,}|\*{3,}|_{3,})$", s):
            marked.append(""); marked.append("SECTIONBREAKMARKER"); marked.append("")
        else:
            marked.append(ln)
    spoken = pe.markdown_to_spoken("\n".join(marked), year)
    paras = [p.strip() for p in re.split(r"\n\s*\n", spoken) if p.strip()]
    segs, major_next = [], False
    for p in paras:
        if p.replace(" ", "") == "SECTIONBREAKMARKER":
            major_next = True; continue
        segs.append([p, major_next]); major_next = False
    if segs: segs[0][1] = False
    # major pause before the closing "That was ..." line
    for i in range(len(segs) - 1, 0, -1):
        if re.match(r"^That was\b", segs[i][0]):
            segs[i][1] = True; break
    # major pause after the opening title line (segment 0 = "Fourteen ten. Title.")
    if len(segs) > 1: segs[1][1] = True
    return segs

def segments_from_spoken(text, raw_text=None):
    """Split plain spoken text (blank-line-separated paragraphs) into (text, major_break_before).

    Section breaks are detected where detectable: 2+ blank lines between paragraphs, a markdown
    heading/divider line (## ..., ---) before a paragraph, after the opening line, and before the
    closing "That was ..." line. 'text' is the cleaned spoken text; 'raw_text' (optional) is the
    original file, used only to spot heading lines."""
    src = (raw_text if raw_text is not None else text).replace("\r\n", "\n").strip("\n")
    blocks = []  # (raw_block, blank_lines_before, heading_before)
    cur, blanks, pending_blanks, major_flag = [], 0, 0, False
    for ln in src.split("\n"):
        if not ln.strip():
            if cur:
                blocks.append(("\n".join(cur), pending_blanks, major_flag)); cur = []
                pending_blanks = blanks + 1; major_flag = False
            else:
                pending_blanks += 1
            blanks += 1
            continue
        blanks = 0
        s = ln.strip()
        if re.match(r"^#{1,6}\s+", s) or re.match(r"^(-{3,}|\*{3,}|_{3,})$", s):
            if cur: blocks.append(("\n".join(cur), pending_blanks, major_flag)); cur = []; pending_blanks = 0
            major_flag = True
            continue
        cur.append(ln)
    if cur: blocks.append(("\n".join(cur), pending_blanks, major_flag))

    paras = [p.strip() for p in re.split(r"\n\s*\n", text.replace("\r\n", "\n")) if p.strip()]
    paras = [p for p in paras if not re.match(r"^(#{1,6}\s|(-{3,}|\*{3,}|_{3,})$)", p)]
    if len(paras) == len(blocks):
        segs = [[p, (bl >= 2 or mf)] for p, (_, bl, mf) in zip(paras, blocks)]
    else:
        segs = [[p, False] for p in paras]
    if segs: segs[0][1] = False
    if len(segs) > 1: segs[1][1] = True          # after the opening line
    for i in range(len(segs) - 1, 0, -1):        # before the closing line
        if re.match(r"^That was\b", segs[i][0]):
            segs[i][1] = True; break
    return segs

# ---------- TTS with retries ----------
def tts(text, out_mp3, voice, rate, retries=5):
    txt = out_mp3 + ".txt"
    open(txt, "w", encoding="utf-8").write(text)
    last = ""
    for attempt in range(1, retries + 1):
        try:
            if os.path.exists(out_mp3): os.remove(out_mp3)
            r = subprocess.run([EDGE_TTS, "--voice", voice, "--rate=" + rate, "-f", txt, "--write-media", out_mp3],
                               capture_output=True, text=True, timeout=180)
            if r.returncode == 0 and os.path.exists(out_mp3) and os.path.getsize(out_mp3) > 1000:
                # make sure it decodes
                subprocess.run(["ffmpeg", "-v", "error", "-i", out_mp3, "-f", "null", "-"], check=True, capture_output=True)
                return
            last = r.stderr[-500:]
        except Exception as e:
            last = str(e)
        time.sleep(2 * attempt)
    raise RuntimeError("edge-tts failed after %d attempts: %s" % (retries, last))

def to_wav_trimmed(mp3, wav, keep=0.06):
    """Decode native MP3 to PCM WAV and trim edge-tts's leading/trailing silence, keeping a small margin."""
    sh(["ffmpeg", "-y", "-v", "error", "-i", mp3,
        "-af", "silenceremove=start_periods=1:start_threshold=-50dB:start_silence=%.3f,"
               "areverse,silenceremove=start_periods=1:start_threshold=-50dB:start_silence=%.3f,areverse" % (keep, keep),
        "-ac", "1", "-ar", str(SR), "-c:a", "pcm_s16le", wav])

def duration(path):
    return float(sh(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path]).stdout.strip())

def silence_wav(path, secs):
    sh(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=%d:cl=mono" % SR, "-t", "%.3f" % secs,
        "-c:a", "pcm_s16le", path])

# ---------- mastering ----------
def master(in_wav, out_mp3, bitrate, target_i=-16.0, target_tp=-1.5, target_lra=11.0, fade_out=None, tags=None):
    pre = "highpass=f=80"
    meas = sh(["ffmpeg", "-hide_banner", "-nostats", "-i", in_wav, "-af",
               "%s,loudnorm=I=%s:TP=%s:LRA=%s:print_format=json" % (pre, target_i, target_tp, target_lra), "-f", "null", "-"])
    m = json.loads(re.findall(r"\{[^{}]*\"input_i\"[^{}]*\}", meas.stderr)[-1])
    ln = ("loudnorm=I=%s:TP=%s:LRA=%s:measured_I=%s:measured_TP=%s:measured_LRA=%s:measured_thresh=%s:offset=%s:linear=true"
          % (target_i, target_tp, target_lra, m["input_i"], m["input_tp"], m["input_lra"], m["input_thresh"], m["target_offset"]))
    af = "%s,%s" % (pre, ln)
    if fade_out:
        d = duration(in_wav)
        af += ",afade=t=out:st=%.3f:d=%.3f" % (max(0, d - fade_out), fade_out)
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", in_wav, "-af", af, "-ac", "1", "-ar", str(SR),
           "-c:a", "libmp3lame", "-b:a", bitrate, "-map_metadata", "-1"]
    for k, v in (tags or {}).items(): cmd += ["-metadata", "%s=%s" % (k, v)]
    sh(cmd + [out_mp3])

def render(segs, out_mp3, voice="en-GB-ThomasNeural", rate="-5%", para_gap=0.7, major_gap=1.6,
           lead_in=0.4, tail=0.8, bitrate="64k", max_seconds=None, fade_out=1.5, jobs=4, keep_work=None, tags=None):
    work = keep_work or tempfile.mkdtemp(prefix="render-enh-")
    os.makedirs(work, exist_ok=True)
    def one(i):
        mp3 = os.path.join(work, "p%03d.mp3" % i); wav = os.path.join(work, "p%03d.wav" % i)
        tts(segs[i][0], mp3, voice, rate); to_wav_trimmed(mp3, wav)
        return wav
    with ThreadPoolExecutor(jobs) as ex:
        wavs = list(ex.map(one, range(len(segs))))
    durs = [duration(w) for w in wavs]
    # choose how many paragraphs fit in max_seconds (cut at a paragraph boundary)
    n = len(segs); timeline = []; t = lead_in
    for i in range(len(segs)):
        gap = 0 if i == 0 else (major_gap if segs[i][1] else para_gap)
        t += gap + durs[i]
        timeline.append((i, gap, t))
    cut = False
    if max_seconds:
        for i, gap, end in timeline:
            if end > max_seconds and i > 0:
                n = i; cut = True; break
    parts = [("lead", lead_in)]
    listing = []
    silence_wav(os.path.join(work, "lead.wav"), lead_in); listing.append("lead.wav")
    for i in range(n):
        gap = 0 if i == 0 else (major_gap if segs[i][1] else para_gap)
        if gap:
            g = "gap_%03d.wav" % i
            silence_wav(os.path.join(work, g), gap); listing.append(g)
        listing.append(os.path.basename(wavs[i]))
    silence_wav(os.path.join(work, "tail.wav"), tail); listing.append("tail.wav")
    with open(os.path.join(work, "list.txt"), "w") as f:
        for p in listing: f.write("file '%s'\n" % p)
    joined = os.path.join(work, "joined.wav")
    sh(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", os.path.join(work, "list.txt"), "-c", "copy", joined])
    os.makedirs(os.path.dirname(os.path.abspath(out_mp3)), exist_ok=True)
    master(joined, out_mp3, bitrate, fade_out=fade_out if cut else None,
           tags=tags or {"artist": "History Bot", "album": pe.CHANNEL["title"]})
    if not keep_work: shutil.rmtree(work, ignore_errors=True)
    return {"paragraphs_total": len(segs), "paragraphs_used": n, "cut_for_sample": cut,
            "major_breaks": sum(1 for s in segs[:n] if s[1])}

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--markdown"); g.add_argument("--spoken-file")
    ap.add_argument("--year", type=int)
    ap.add_argument("--out", required=True)
    ap.add_argument("--voice", default="en-GB-ThomasNeural")
    ap.add_argument("--rate", default="-5%")
    ap.add_argument("--para-gap", type=float, default=0.7)
    ap.add_argument("--major-gap", type=float, default=1.6)
    ap.add_argument("--bitrate", default="64k")
    ap.add_argument("--max-seconds", type=float)
    ap.add_argument("--fade-out", type=float, default=1.5)
    ap.add_argument("--dump-segments", action="store_true")
    a = ap.parse_args()
    if a.markdown:
        segs = segments_from_markdown(open(a.markdown, encoding="utf-8").read(), a.year)
    else:
        segs = segments_from_spoken(pe.spoken_numbers(open(a.spoken_file, encoding="utf-8").read()))
    if a.dump_segments:
        for i, (t, m) in enumerate(segs): print(i, "[MAJOR]" if m else "       ", t[:90])
        return
    info = render(segs, a.out, voice=a.voice, rate=a.rate, para_gap=a.para_gap, major_gap=a.major_gap,
                  bitrate=a.bitrate, max_seconds=a.max_seconds, fade_out=a.fade_out)
    print(json.dumps(info))

if __name__ == "__main__":
    main()
