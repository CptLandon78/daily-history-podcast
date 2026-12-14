#!/usr/bin/env python3
"""Publish one Daily History episode: text -> Ryan TTS (enhanced renderer) -> MP3 -> episodes.json -> feed.xml (-> git push).

Examples
  # from a markdown story (headers/bold/etc. are stripped automatically)
  python3 scripts/publish_episode.py --year 1410 --text-file story.md \
      --title "Grunwald" --summary "One-line summary." --push

  # from an already-cleaned spoken script
  python3 scripts/publish_episode.py --year 1410 --spoken-file spoken.txt \
      --title "Grunwald" --summary "One-line summary." --push

  # just rebuild feed.xml from episodes.json
  python3 scripts/publish_episode.py --rebuild-feed
"""
import argparse, datetime as dt, email.utils, json, os, re, subprocess, sys, tempfile
import collections
from xml.sax.saxutils import escape

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE_URL = "https://CptLandon78.github.io/daily-history-podcast/"
EDGE_TTS = "/workspace/voice-samples-env/bin/edge-tts"
VOICE, RATE, PITCH = "en-GB-ThomasNeural", "-8%", "-3Hz"  # legacy renderer only (--legacy)
# Enhanced renderer (default since 2026-12-13): paragraph-by-paragraph, no pitch shift
ENH_VOICE, ENH_RATE, ENH_BITRATE = "en-GB-RyanNeural", "-5%", "64k"
PHX = dt.timezone(dt.timedelta(hours=-7))  # America/Phoenix, no DST

CHANNEL = {
    "title": "Daily History: 1400\u20131815",
    "author": "History Bot",
    "description": "Daily chronological stories through European and North American history, one year at a time.",
    "language": "en-us",
}

# ---------- number / year to words ----------
ONES = ["zero","one","two","three","four","five","six","seven","eight","nine","ten","eleven","twelve","thirteen",
        "fourteen","fifteen","sixteen","seventeen","eighteen","nineteen"]
TENS = {2:"twenty",3:"thirty",4:"forty",5:"fifty",6:"sixty",7:"seventy",8:"eighty",9:"ninety"}
ORD_ONES = ["zeroth","first","second","third","fourth","fifth","sixth","seventh","eighth","ninth","tenth","eleventh",
            "twelfth","thirteenth","fourteenth","fifteenth","sixteenth","seventeenth","eighteenth","nineteenth"]

def below_100(n):
    if n < 20: return ONES[n]
    t, o = divmod(n, 10)
    return TENS[t] + ("-" + ONES[o] if o else "")

def ordinal_below_100(n):
    if n < 20: return ORD_ONES[n]
    t, o = divmod(n, 10)
    if o == 0: return TENS[t][:-1] + "ieth"
    return TENS[t] + "-" + ORD_ONES[o]

def num_words(n):
    if n < 100: return below_100(n)
    if n < 1000:
        h, r = divmod(n, 100)
        return ONES[h] + " hundred" + (" and " + below_100(r) if r else "")
    th, r = divmod(n, 1000)
    return below_100(th) + " thousand" + (" " + num_words(r) if r else "")

def year_words(y):
    """1403 -> 'fourteen oh three', 1400 -> 'fourteen hundred', 1410 -> 'fourteen ten'."""
    if 1000 <= y <= 1999 or 1100 <= y <= 2099:
        hi, lo = divmod(y, 100)
        if y % 1000 == 0: return num_words(y)
        if lo == 0: return below_100(hi) + " hundred"
        if lo < 10: return below_100(hi) + " oh " + ONES[lo]
        return below_100(hi) + " " + below_100(lo)
    return num_words(y)

MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December"
ROMAN = {"I":"first","II":"second","III":"third","IV":"fourth","V":"fifth","VI":"sixth","VII":"seventh",
         "VIII":"eighth","IX":"ninth","X":"tenth"}

def spoken_numbers(t):
    # "27 April, 1404" / "1 October"  -> "the twenty-seventh of April"
    t = re.sub(r"\b(\d{1,2})(?:st|nd|rd|th)? (%s)\b" % MONTHS, lambda m: "the %s of %s" % (ordinal_below_100(int(m.group(1))), m.group(2)), t)
    # "April 15" -> "April the fifteenth"
    t = re.sub(r"\b(%s) (\d{1,2})(?:st|nd|rd|th)?\b(?!\d)" % MONTHS, lambda m: "%s the %s" % (m.group(1), ordinal_below_100(int(m.group(2)))), t)
    # regnal numerals: "Henry IV" -> "Henry the Fourth"
    t = re.sub(r"\b([A-Z][a-z]+) (I{1,3}|IV|VI{0,3}|IX|X)\b(?!\.)", lambda m: "%s the %s" % (m.group(1), ROMAN[m.group(2)].capitalize()), t)
    # years
    t = re.sub(r"\b(1[0-9]{3}|20[0-9]{2})\b", lambda m: year_words(int(m.group(1))), t)
    t = re.sub(r"\b(\d{1,3}(?:,\d{3})+|\d+)\b", lambda m: num_words(int(m.group(1).replace(",", ""))), t)
    return t

# ---------- markdown -> spoken text ----------
def markdown_to_spoken(md, year=None):
    lines = md.replace("\r\n", "\n").split("\n")
    title_line = None
    out = []
    for ln in lines:
        s = ln.strip()
        if re.match(r"^(-{3,}|\*{3,}|_{3,})$", s):  # dividers
            out.append(""); continue
        m = re.match(r"^#\s+(.*)$", s)
        if m and title_line is None:
            title_line = m.group(1); continue
        if re.match(r"^#{1,6}\s+", s):  # section headers: dropped, paragraph break kept
            out.append(""); continue
        out.append(ln)
    text = "\n".join(out)
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)            # images
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)       # links -> text
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"`+([^`]*)`+", r"\1", text)
    text = re.sub(r"(\*\*|__)(.+?)\1", r"\2", text)             # bold
    text = re.sub(r"(?<![\w*])[*_](?!\s)(.+?)(?<!\s)[*_](?![\w*])", r"\1", text)  # italics
    text = re.sub(r"^\s*>\s?", "", text, flags=re.M)             # blockquotes
    text = re.sub(r"^\s*[-*+]\s+", "", text, flags=re.M)         # bullets
    text = text.replace("*", "").replace("#", "").replace("_", " ")
    text = text.replace("\u2014", ", ").replace("\u2013", " to ").replace(" -- ", ", ")
    # drop a leading "1404." year token (opening is generated below)
    text = re.sub(r"^\s*\d{4}\.\s+", "", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    # spoken opening: "Fourteen oh three. Shrewsbury: The Day Hotspur Fell."
    opening = ""
    # Don't prepend "Fourteen ten. Title." if the story already opens with the year in words.
    body_starts_with_year = False
    if year or title_line:
        ym = re.match(r"^(\d{4})", title_line or "")
        yy = int(ym.group(1)) if ym else year
        if yy:
            yw = year_words(yy)
            alts = {yw, yw.replace(" oh ", " hundred and "), yw.replace(" hundred", " hundred and")}
            first = text.lstrip().lower()
            body_starts_with_year = any(re.match(re.escape(a.lower()) + r"\b", first) for a in alts)
    if title_line and not body_starts_with_year:
        m = re.match(r"^(\d{4})\s*[:\u2014\u2013-]+\s*(.+)$", title_line)
        if m:
            y, ttl = int(m.group(1)), m.group(2)
        else:
            y, ttl = year, title_line
        if y:
            opening = "%s. %s.\n\n" % (year_words(y).capitalize(), ttl.rstrip("."))
        else:
            opening = ttl.rstrip(".") + ".\n\n"
    return spoken_numbers(opening + text) + "\n"

# ---------- audio ----------
def run(cmd, **kw):
    r = subprocess.run(cmd, capture_output=True, text=True, **kw)
    if r.returncode != 0:
        sys.exit("command failed: %s\n%s" % (" ".join(cmd), r.stderr[-2000:]))
    return r.stdout

def synthesize(spoken_text, out_mp3, tags):
    with tempfile.TemporaryDirectory() as td:
        txt = os.path.join(td, "spoken.txt"); raw = os.path.join(td, "raw.mp3")
        open(txt, "w", encoding="utf-8").write(spoken_text)
        run([EDGE_TTS, "--voice", VOICE, "--rate=" + RATE, "--pitch=" + PITCH, "-f", txt, "--write-media", raw])
        os.makedirs(os.path.dirname(out_mp3), exist_ok=True)
        cmd = ["ffmpeg", "-y", "-v", "error", "-i", raw, "-ac", "1", "-ar", "24000", "-b:a", "40k", "-map_metadata", "-1"]
        for k, v in tags.items(): cmd += ["-metadata", "%s=%s" % (k, v)]
        run(cmd + [out_mp3])

def probe(path):
    d = float(run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path]).strip())
    return os.path.getsize(path), d

def hms(sec):
    sec = int(round(sec)); return "%02d:%02d:%02d" % (sec // 3600, sec % 3600 // 60, sec % 60)

# ---------- covers (regions line) ----------
TIMELINE_EVENTS = "/cursor/stores/store-ac006938-79b5-4031-ad4b-bf0582d2e00e/timeline/events.json"
COVERS_FRIENDLY = {
    "Poland-Lithuania": "Poland & Lithuania", "Teutonic Order": "Prussia", "Muscovy & the Steppe": "Muscovy",
    "Ottomans & Byzantium": "Byzantium & the Ottomans", "Atlantic & Greenland": "Greenland",
    "Holy Roman Empire": "Germany", "Iberia": "Spain & Portugal", "Low Countries": "the Low Countries",
}
COVERS_MERGE = {"Papacy": "Italy"}   # the papacy is shown as Italy
COVERS_DROP = {"Europe-wide"}       # not a place
COVERS_MAX = 7

def parse_covers(s):
    """'Scotland, England, France' -> ['Scotland', 'England', 'France'] (deduplicated, order kept)."""
    out = []
    for part in re.split(r"[,;]", s or ""):
        part = part.strip()
        if part and part not in out: out.append(part)
    return out

def derive_covers(slug, year=None, path=TIMELINE_EVENTS):
    """Regions for an episode from the timeline events.json: headline event's regions first, then by
    event count (ties: primary-region count, then first appearance). Returns None if unavailable."""
    try:
        d = json.load(open(path, encoding="utf-8"))
    except Exception:
        return None
    eps = {str(e.get("slug")): e for e in d.get("episodes", [])}
    ep = eps.get(str(slug))
    if ep is None and year is not None:
        ep = next((e for e in d.get("episodes", []) if e.get("year") == year), None)
    if ep is None:
        return None
    evs = [e for e in d.get("events", []) if e.get("year") == ep.get("year")]
    if not evs:
        return None
    def norm(r):
        r = COVERS_MERGE.get(r, r)
        return None if r in COVERS_DROP else r
    cnt, prim, first = collections.Counter(), collections.Counter(), {}
    for i, e in enumerate(evs):
        seen = set()
        for j, r in enumerate(e.get("regions", [])):
            r = norm(r)
            if not r or r in seen: continue
            seen.add(r); cnt[r] += 1; first.setdefault(r, i)
            if j == 0: prim[r] += 1
    head = []
    for e in evs:
        if e.get("id") == ep.get("headline_event"):
            for r in e.get("regions", []):
                r = norm(r)
                if r and r not in head: head.append(r)
    rest = sorted([r for r in cnt if r not in head], key=lambda r: (-cnt[r], -prim[r], first[r]))
    order = (head + rest)[:COVERS_MAX]
    return [COVERS_FRIENDLY.get(r, r) for r in order] or None

def covers_line(e):
    c = e.get("covers")
    return "Covers: %s." % ", ".join(c) if c else ""

def cdata(s):
    return "<![CDATA[%s]]>" % s.replace("]]>", "]]]]><![CDATA[>")

def html_escape(s):
    return escape(s, {'"': "&quot;"})

# ---------- feed ----------
def build_feed(episodes):
    eps = sorted(episodes, key=lambda e: e["pub_date"], reverse=True)
    last = eps[0]["pub_date"] if eps else dt.datetime.now(PHX).isoformat()
    L = []
    a = L.append
    a('<?xml version="1.0" encoding="UTF-8"?>')
    a('<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd" xmlns:atom="http://www.w3.org/2005/Atom" xmlns:content="http://purl.org/rss/1.0/modules/content/">')
    a("<channel>")
    a("  <title>%s</title>" % escape(CHANNEL["title"]))
    a("  <link>%s</link>" % BASE_URL)
    a("  <description>%s</description>" % escape(CHANNEL["description"]))
    a("  <language>%s</language>" % CHANNEL["language"])
    a('  <atom:link href="%sfeed.xml" rel="self" type="application/rss+xml"/>' % BASE_URL)
    a("  <lastBuildDate>%s</lastBuildDate>" % email.utils.format_datetime(dt.datetime.fromisoformat(last)))
    a("  <itunes:author>%s</itunes:author>" % escape(CHANNEL["author"]))
    a("  <itunes:summary>%s</itunes:summary>" % escape(CHANNEL["description"]))
    a("  <itunes:explicit>false</itunes:explicit>")
    a("  <itunes:type>episodic</itunes:type>")
    a('  <itunes:image href="%scover-v2.jpg"/>' % BASE_URL)
    a("  <image><url>%scover-v2.jpg</url><title>%s</title><link>%s</link></image>" % (BASE_URL, escape(CHANNEL["title"]), BASE_URL))
    a('  <itunes:category text="History"/>')
    a("  <itunes:owner><itunes:name>%s</itunes:name></itunes:owner>" % escape(CHANNEL["author"]))
    for e in eps:
        url = BASE_URL + "episodes/%s.mp3" % e["slug"]
        a("  <item>")
        a("    <title>%s</title>" % escape(e["title"]))
        a("    <link>%s</link>" % BASE_URL)
        a('    <guid isPermaLink="false">%s</guid>' % escape(e["guid"]))
        a("    <pubDate>%s</pubDate>" % email.utils.format_datetime(dt.datetime.fromisoformat(e["pub_date"])))
        cl = covers_line(e)
        if cl:
            # HTML in CDATA: a paragraph break renders reliably in Apple Podcasts / Overcast / Pocket Casts
            a("    <description>%s</description>" % cdata("<p>%s</p><p>%s</p>" % (html_escape(cl), html_escape(e["summary"]))))
            a("    <itunes:summary>%s</itunes:summary>" % escape(cl + "\n\n" + e["summary"]))
            a("    <itunes:subtitle>%s</itunes:subtitle>" % escape(cl))
        else:
            a("    <description>%s</description>" % escape(e["summary"]))
            a("    <itunes:summary>%s</itunes:summary>" % escape(e["summary"]))
        a('    <enclosure url="%s" length="%d" type="audio/mpeg"/>' % (url, e["bytes"]))
        a("    <itunes:duration>%s</itunes:duration>" % hms(e["duration_sec"]))
        a('    <itunes:image href="%scover-v2.jpg"/>' % BASE_URL)
        a("    <itunes:explicit>false</itunes:explicit>")
        a("    <itunes:episodeType>full</itunes:episodeType>")
        a("  </item>")
    a("</channel>")
    a("</rss>")
    return "\n".join(L) + "\n"

def load_eps():
    p = os.path.join(REPO, "episodes.json")
    return json.load(open(p, encoding="utf-8")) if os.path.exists(p) else []

def save_eps_and_feed(eps):
    json.dump(sorted(eps, key=lambda e: e["pub_date"]), open(os.path.join(REPO, "episodes.json"), "w", encoding="utf-8"), indent=2, ensure_ascii=False)
    open(os.path.join(REPO, "feed.xml"), "w", encoding="utf-8").write(build_feed(eps))

def git(*a):
    return run(["git", "-C", REPO] + list(a))

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--year", type=int, help="story year, e.g. 1410")
    ap.add_argument("--slug", help="file/guid slug (default: the year); use e.g. 1410-part2 for multi-part years")
    ap.add_argument("--title", help="episode title (default: from markdown H1)")
    ap.add_argument("--summary", default="", help="short episode description")
    ap.add_argument("--date", help="ISO publish date, e.g. 2026-12-12T18:25:00-07:00 (default: now, Phoenix time)")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--text-file", help="markdown story file (cleaned automatically)")
    g.add_argument("--spoken-file", help="pre-cleaned plain spoken text (used as-is)")
    ap.add_argument("--rebuild-feed", action="store_true", help="only regenerate feed.xml from episodes.json")
    ap.add_argument("--push", action="store_true", help="git add/commit/pull --rebase/push")
    ap.add_argument("--legacy", action="store_true", help="use the old whole-block Thomas renderer (-8 percent, -3Hz, 40 kbps)")
    ap.add_argument("--voice", help="override TTS voice (enhanced default: " + ENH_VOICE + ")")
    ap.add_argument("--rate", help="override TTS rate (enhanced default: " + ENH_RATE.replace("%", " percent") + ")")
    ap.add_argument("--bitrate", help="override MP3 bitrate (enhanced default: " + ENH_BITRATE + ")")
    ap.add_argument("--covers", help="comma-separated regions this episode covers, e.g. \"Scotland, England, France\" (optional; otherwise derived from the timeline events.json)")
    ap.add_argument("--backfill-covers", action="store_true", help="fill covers for existing episodes.json entries that lack it, from the timeline (no audio changes)")
    ap.add_argument("--force-covers", action="store_true", help="with --backfill-covers: recompute covers even where already set")
    ap.add_argument("--repo", help="write episodes/, episodes.json and feed.xml here instead of this repo (testing)")
    a = ap.parse_args()

    global REPO
    if a.repo:
        REPO = os.path.abspath(a.repo)
        os.makedirs(os.path.join(REPO, "episodes"), exist_ok=True)

    eps = load_eps()
    if a.backfill_covers:
        for e in eps:
            if e.get("covers") and not a.force_covers: continue
            c = derive_covers(e["slug"], e.get("year"))
            if c: e["covers"] = c
            print("%s: %s" % (e["slug"], covers_line(e) or "(no covers)"))
        save_eps_and_feed(eps)
    elif a.rebuild_feed and not (a.text_file or a.spoken_file):
        save_eps_and_feed(eps)
    else:
        if not (a.year and (a.text_file or a.spoken_file)):
            ap.error("--year and one of --text-file/--spoken-file are required")
        slug = a.slug or str(a.year)
        if a.text_file:
            md = open(a.text_file, encoding="utf-8").read()
            spoken = markdown_to_spoken(md, a.year)
            if not a.title:
                m = re.match(r"^#\s*\d{4}\s*[:\u2014\u2013-]+\s*(.+)$", md.strip().split("\n")[0])
                a.title = m.group(1).strip() if m else None
        else:
            spoken = spoken_numbers(open(a.spoken_file, encoding="utf-8").read())
        if not a.title:
            ap.error("--title is required (could not derive it)")
        left = re.findall(r"\S*\d\S*", spoken)
        if left: print("warning: digits left in spoken text:", left[:10], file=sys.stderr)
        pub = dt.datetime.fromisoformat(a.date) if a.date else dt.datetime.now(PHX).replace(microsecond=0)
        if pub.tzinfo is None: pub = pub.replace(tzinfo=PHX)
        full_title = "%d \u2014 %s" % (a.year, a.title)
        out = os.path.join(REPO, "episodes", slug + ".mp3")
        tags = {"title": full_title, "artist": CHANNEL["author"], "album": CHANNEL["title"], "genre": "Podcast", "date": str(pub.year)}
        if a.legacy:
            synthesize(spoken, out, tags)
        else:
            import render_enhanced as rx
            if a.text_file:
                segs = rx.segments_from_markdown(md, a.year)
            else:
                segs = rx.segments_from_spoken(spoken, raw_text=open(a.spoken_file, encoding="utf-8").read())
            info = rx.render(segs, out, voice=a.voice or ENH_VOICE, rate=a.rate or ENH_RATE,
                             bitrate=a.bitrate or ENH_BITRATE, tags=tags)
            print("rendered %d paragraphs (%d major breaks) with %s" % (info["paragraphs_used"], info["major_breaks"], a.voice or ENH_VOICE))
        size, dur = probe(out)
        rec = {"slug": slug, "year": a.year, "title": full_title, "summary": a.summary or a.title,
               "pub_date": pub.isoformat(), "bytes": size, "duration_sec": round(dur, 2), "guid": "daily-history-" + slug}
        prev = next((e for e in eps if e["slug"] == slug), None)
        covers = parse_covers(a.covers) if a.covers else None
        if not covers: covers = derive_covers(slug, a.year)
        if not covers and prev: covers = prev.get("covers")
        if covers: rec["covers"] = covers
        print("covers: %s" % (covers_line(rec) or "(none)"))
        eps = [e for e in eps if e["slug"] != slug] + [rec]
        save_eps_and_feed(eps)
        print("episode %s: %d bytes, %s" % (slug, size, hms(dur)))

    if a.push:
        git("add", "-A")
        if git("status", "--porcelain").strip():
            git("commit", "-m", "Publish episode %s" % (a.slug or a.year or "feed"))
        try: git("pull", "--rebase", "origin", "main")
        except SystemExit: pass
        git("push", "origin", "HEAD:main")
        print("pushed")

if __name__ == "__main__":
    main()
