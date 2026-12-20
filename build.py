import os, re, sys, time, html, asyncio, datetime as dt, email.utils
from pathlib import Path
from zoneinfo import ZoneInfo
import feedparser, requests, edge_tts

TZ = ZoneInfo("America/Chicago")
ROOT = Path(__file__).parent
DOCS = ROOT / "docs"
EP = DOCS / "episodes"
EP.mkdir(parents=True, exist_ok=True)
VOICE = os.environ.get("VOICE", "ml-IN-MidhunNeural")  # or ml-IN-SobhanaNeural
MAX_ITEMS = int(os.environ.get("MAX_ITEMS", "10"))
KEEP = 14
SITE = os.environ["SITE_URL"].rstrip("/")  # e.g. https://USER.github.io/malayalam-news
now = dt.datetime.now(TZ)

# Gate: scheduled runs are fired twice a day (for DST). Only the one at 7am Chicago proceeds.
if os.environ.get("GITHUB_EVENT_NAME") == "schedule" and now.hour != 7:
    print("Not the 7am slot, skipping"); sys.exit(0)

def clean(t):
    t = re.sub(r"<[^>]+>", " ", html.unescape(t or ""))
    return re.sub(r"\s+", " ", t).strip()

def fetch():
    cutoff = time.time() - 24 * 3600
    seen, items = set(), []
    for url in (l.strip() for l in (ROOT / "feeds.txt").read_text().splitlines()):
        if not url or url.startswith("#"): continue
        try:
            d = feedparser.parse(url, agent="Mozilla/5.0")
        except Exception as e:
            print("feed failed", url, e); continue
        print(url, len(d.entries), "entries")
        for e in d.entries:
            ts = e.get("published_parsed") or e.get("updated_parsed")
            if ts and time.mktime(ts) < cutoff - 6 * 3600: continue  # allow tz slop
            title = clean(e.get("title"))
            title = re.sub(r"\s+-\s+[^-]+$", "", title)  # drop " - Source" suffix (Google News)
            key = title[:40]
            if not title or key in seen: continue
            seen.add(key)
            items.append({"title": title, "summary": clean(e.get("summary"))[:400]})
    return items

def script_plain(items):
    lines = [f"നമസ്കാരം. {now.day}-{now.month}-{now.year} ലെ പ്രധാന വാർത്തകൾ."]
    for i, it in enumerate(items[:MAX_ITEMS], 1):
        s = it["summary"]
        s = s if s and s[:30] != it["title"][:30] else ""
        s = re.split(r"(?<=[.!?])\s", s)[0] if s else ""
        lines.append(f"{i}. {it['title']}. {s}".strip())
    lines.append("വാർത്തകൾ ഇവിടെ അവസാനിക്കുന്നു. നന്ദി.")
    return "\n".join(lines)

def script_gemini(items):
    key = os.environ.get("GEMINI_API_KEY")
    if not key: return None
    model = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
    src = "\n".join(f"- {i['title']} | {i['summary']}" for i in items[:40])
    prompt = (
        "You are a Malayalam TV news anchor. From the items below (last 24 hours), pick the "
        f"{MAX_ITEMS} most important distinct stories. Write a morning bulletin in Malayalam: a short greeting, "
        "then each story as a numbered headline followed by one short explanatory sentence, then a closing line. "
        "Plain text only, no markdown, no English words except unavoidable names.\n\n" + src)
    try:
        r = requests.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
            headers={"x-goog-api-key": key}, timeout=120,
            json={"contents": [{"parts": [{"text": prompt}]}]})
        r.raise_for_status()
        return r.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
    except Exception as e:
        print("Gemini failed, using plain headlines:", e); return None

async def tts(text, path):
    await edge_tts.Communicate(text, VOICE, rate="+5%").save(str(path))

def write_feed():
    eps = sorted(EP.glob("*.mp3"), reverse=True)
    for old in eps[KEEP:]:
        old.unlink(); old.with_suffix(".txt").unlink(missing_ok=True)
    eps = eps[:KEEP]
    out = []
    for p in eps:
        d = dt.datetime.strptime(p.stem, "%Y-%m-%d").replace(hour=7, tzinfo=TZ)
        txt = p.with_suffix(".txt").read_text() if p.with_suffix(".txt").exists() else ""
        out.append(f"""<item><title>വാർത്തകൾ {p.stem}</title>
<description><![CDATA[{txt}]]></description>
<pubDate>{email.utils.format_datetime(d)}</pubDate>
<guid isPermaLink="false">{p.stem}</guid>
<enclosure url="{SITE}/episodes/{p.name}" length="{p.stat().st_size}" type="audio/mpeg"/>
</item>""")
    (DOCS / "feed.xml").write_text(f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd"><channel>
<title>Malayalam Morning Headlines</title><link>{SITE}</link>
<language>ml</language><description>Daily 7am Malayalam news headlines</description>
<itunes:author>Personal</itunes:author><itunes:explicit>false</itunes:explicit>
<itunes:category text="News"/>
{chr(10).join(out)}
</channel></rss>""", encoding="utf-8")

def main():
    items = fetch()
    if not items:
        print("No items fetched from any feed"); sys.exit(1)
    text = script_gemini(items) or script_plain(items)
    day = now.strftime("%Y-%m-%d")
    mp3 = EP / f"{day}.mp3"
    asyncio.run(tts(text, mp3))
    mp3.with_suffix(".txt").write_text(text, encoding="utf-8")
    write_feed()
    print("Built", mp3, mp3.stat().st_size, "bytes")

main()
