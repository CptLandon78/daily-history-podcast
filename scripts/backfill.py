#!/usr/bin/env python3
"""One-off backfill of 1403-1409 from the store's story files + daily-history-log.md."""
import re, subprocess, sys, glob, os
STORE = "/cursor/stores/store-ac006938-79b5-4031-ad4b-bf0582d2e00e"
log = open(STORE + "/daily-history-log.md", encoding="utf-8").read()
HERE = os.path.dirname(os.path.abspath(__file__))
for f in sorted(glob.glob(STORE + "/stories/14*.md")):
    year = int(os.path.basename(f)[:4])
    m = re.search(r"\*\*(\d{4}-\d{2}-\d{2})\*\* \| \*\*%d\*\* \| \*(.+?)\* — (.*)" % year, log)
    date, title, summ = m.group(1), m.group(2), m.group(3)
    summ = re.sub(r"\s*File: \S+\s*$", "", summ)
    parts = [p.strip() for p in summ.split(";")]
    short = "; ".join(parts[:4]).rstrip(".") + "."
    if len(short) > 420: short = short[:417].rsplit(" ", 1)[0] + "..."
    print(year, date, title, flush=True)
    subprocess.run([sys.executable, HERE + "/publish_episode.py", "--year", str(year), "--text-file", f, "--title", title,
                    "--summary", short, "--date", date + "T18:25:00-07:00"], check=True)
