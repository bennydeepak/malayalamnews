import os, re, sys, time, html, asyncio, math, datetime as dt, email.utils
from pathlib import Path
from zoneinfo import ZoneInfo
import feedparser, requests, edge_tts
from mutagen.mp3 import MP3

TZ = ZoneInfo("America/Chicago")
ROOT = Path(__file__).parent
DOCS = ROOT / "docs"
EP = DOCS / "episodes"
EP.mkdir(parents=True, exist_ok=True)
VOICE = os.environ.get("VOICE", "ml-IN-MidhunNeural")  # or ml-IN-SobhanaNeural
RATE = os.environ.get("RATE", "+0%")
MAX_SECONDS = int(os.environ.get("MAX_SECONDS", "295"))  # hard cap just under 5 minutes
MIN_ML = float(os.environ.get("MIN_ML", "0.75"))        # share of Malayalam letters required
KEEP = 14
SITE = os.environ["SITE_URL"].rstrip("/")
now = dt.datetime.now(TZ)

CATS = ["kerala", "national", "world", "business", "sports", "movies"]
QUOTA = {"kerala": 5, "national": 4, "world": 3, "business": 3, "sports": 3, "movies": 2}  # 20 stories
NAME_ML = {"kerala": "കേരള", "national": "ദേശീയ", "world": "അന്താരാഷ്ട്ര", "business": "ബിസിനസ്",
           "sports": "കായിക", "movies": "സിനിമ"}
PATHS = {"kerala": ["/news/kerala"], "national": ["/news/india", "/news/national"],
         "world": ["/news/world"], "business": ["/business", "/money"],
         "sports": ["/sports"], "movies": ["/movies-music", "/movies", "/cinema"]}

# Scheduled runs fire twice a day (for DST). Only the 7am Chicago slot proceeds.
if os.environ.get("GITHUB_EVENT_NAME") == "schedule" and now.hour != 7:
    print("Not the 7am slot, skipping"); sys.exit(0)

def clean(t):
    t = re.sub(r"<[^>]+>", " ", html.unescape(t or ""))
    return re.sub(r"\s+", " ", t).strip()

def ml_ratio(s):
    letters = [c for c in s if c.isalpha()]
    return sum("\u0d00" <= c <= "\u0d7f" for c in letters) / len(letters) if letters else 0.0

def classify(link):
    for cat, subs in PATHS.items():
        if any(s in link for s in subs): return cat
    return None

def fetch():
    cutoff = time.time() - 24 * 3600 - 6 * 3600
    seen, by_cat = set(), {c: [] for c in CATS}
    for line in (ROOT / "feeds.txt").read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "|" not in line: continue
        label, url = line.split("|", 1)
        try:
            d = feedparser.parse(url, agent="Mozilla/5.0")
        except Exception as e:
            print("FAILED", url, e); continue
        used = 0
        for e in d.entries:
            ts = e.get("published_parsed") or e.get("updated_parsed")
            if ts and time.mktime(ts) < cutoff: continue
            cat = classify(e.get("link", "")) if label == "auto" else label
            if cat not in by_cat: continue
            title = re.sub(r"\s+-\s+[^-]+$", "", clean(e.get("title")))
            key = title[:40]
            if not title or key in seen or ml_ratio(title) < MIN_ML: continue
            seen.add(key)
            summ = clean(e.get("summary"))[:300]
            if ml_ratio(summ) < MIN_ML or summ[:30] == title[:30]: summ = ""
            by_cat[cat].append({"title": title, "summary": summ}); used += 1
        print(f"{label:9} {len(d.entries):3} entries, {used:3} used  {url[:80]}")
    print({c: len(v) for c, v in by_cat.items()})
    return by_cat

def story_plain(it):
    s = re.split(r"(?<=[.!?])\s", it["summary"])[0] if it["summary"] else ""
    return f"{it['title']}. {s}".strip()

def plain_script(by_cat):
    out = [("greeting", f"നമസ്കാരം. {now.day}-{now.month}-{now.year} ലെ പ്രധാന വാർത്തകൾ.")]
    for c in CATS:
        for i, it in enumerate(by_cat[c][:QUOTA[c]]):
            pre = f"{NAME_ML[c]} വാർത്തകൾ. " if i == 0 else ""
            out.append((c, pre + story_plain(it)))
    out.append(("closing", "വാർത്തകൾ ഇവിടെ അവസാനിക്കുന്നു. നന്ദി, നമസ്കാരം."))
    return out

def make_prompt(by_cat):
    src = []
    for c in CATS:
        src.append(f"## {c.upper()} (newest first)")
        src += [f"- {i['title']} | {i['summary']}" for i in by_cat[c][:15]]
    quota = ", ".join(f"{c.upper()} {QUOTA[c]}" for c in CATS)
    return (
        "You are the lead anchor of a Malayalam morning television news bulletin. Write a professional, neutral, "
        "authoritative 5-minute script using ONLY the items below (last 24 hours, all from Mathrubhumi).\n"
        f"Selection: choose exactly this many stories per section: {quota}. Pick the stories with the widest public impact "
        "(policy, economy, safety, major events, big results); merge near-duplicates; skip minor local incidents, "
        "gossip, promotions and sensational crime; for MOVIES prefer releases, awards and box office. Do not invent facts "
        "that are not in the items. If a section has fewer items, use what exists.\n"
        "Style: formal broadcast Malayalam, short sentences, each story is one tight headline sentence with the key fact, plus a short second sentence only "
        "when essential (about 20 to 25 words per story in total, because 20 stories must fit in 5 minutes). Write everything in Malayalam script only: transliterate English names and words, write numbers as digits.\n"
        "Output format: plain text, one line per item, each line starting with a tag and a colon. Tags in this order: "
        "GREETING (one line: greeting, today's date, and a one-line preview), then stories tagged KERALA, NATIONAL, WORLD, "
        "BUSINESS, SPORTS, MOVIES (the first story of each section begins with a short spoken section transition, "
        "for example introducing the national news), then CLOSING (one line sign-off). No markdown, no numbering. "
        f"Today's date is {now.day}-{now.month}-{now.year}.\n\n" + "\n".join(src))

TAG = re.compile(r"^\s*\**(GREETING|KERALA|NATIONAL|WORLD|BUSINESS|SPORTS|MOVIES|CLOSING)\**\s*[:|]\s*(.+)$", re.I)

def parse(text):
    out = []
    for l in text.splitlines():
        m = TAG.match(l)
        if m: out.append((m.group(1).lower(), m.group(2).strip()))
    n = sum(1 for t, _ in out if t in CATS)
    if n < 4 or out[0][0] != "greeting" or out[-1][0] != "closing" or ml_ratio(" ".join(t for _, t in out)) < 0.8:
        return None
    return out

def llm_script(by_cat):
    prompt = make_prompt(by_cat)
    text = None
    nk = os.environ.get("NVIDIA_API_KEY", "").strip()
    gk = os.environ.get("GEMINI_API_KEY", "").strip()
    if nk:
        try:
            r = requests.post("https://integrate.api.nvidia.com/v1/chat/completions", timeout=240,
                headers={"Authorization": nk if nk.lower().startswith("bearer ") else "Bearer " + nk,
                         "Accept": "application/json"},
                json={"model": os.environ.get("NVIDIA_MODEL", "moonshotai/kimi-k3.1-pro"),
                      "messages": [{"role": "user", "content": prompt}],
                      "max_tokens": 8192, "stream": False, "reasoning_effort": "low"})
            r.raise_for_status()
            text = (r.json()["choices"][0]["message"].get("content") or "").strip()
        except Exception as e:
            print("NVIDIA call failed:", e)
        s = parse(text) if text else None
        if s: print("Script by NVIDIA"); return s
        if text: print("NVIDIA output did not match the required format")
    if gk:
        try:
            m = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
            r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent",
                headers={"x-goog-api-key": gk}, timeout=120,
                json={"contents": [{"parts": [{"text": prompt}]}]})
            r.raise_for_status()
            s = parse(r.json()["candidates"][0]["content"]["parts"][0]["text"])
            if s: print("Script by Gemini"); return s
            print("Gemini output did not match the required format")
        except Exception as e:
            print("Gemini failed:", e)
    return None

GOOGLE_VOICE = os.environ.get("GOOGLE_VOICE", "ml-IN-Chirp3-HD-Charon")

def chunks(text, limit=3500):
    """Split on line boundaries so each request stays under the API byte limit."""
    out, cur = [], ""
    for line in text.splitlines():
        if cur and len((cur + "\n" + line).encode()) > limit:
            out.append(cur); cur = line
        else:
            cur = (cur + "\n" + line) if cur else line
    if cur: out.append(cur)
    return out

def tts_google(text, path):
    import base64
    audio = b""
    for part in chunks(text):
        r = requests.post("https://texttospeech.googleapis.com/v1/text:synthesize", timeout=120,
            headers={"x-goog-api-key": os.environ["GOOGLE_TTS_API_KEY"].strip()},
            json={"input": {"text": part},
                  "voice": {"languageCode": "ml-IN", "name": GOOGLE_VOICE},
                  "audioConfig": {"audioEncoding": "MP3"}})
        r.raise_for_status()
        audio += base64.b64decode(r.json()["audioContent"])
    Path(path).write_bytes(audio)

def tts(text, path):
    if os.environ.get("GOOGLE_TTS_API_KEY"):
        try:
            tts_google(text, path); return
        except Exception as e:
            print("Google TTS failed, falling back to edge-tts:", e)
    asyncio.run(edge_tts.Communicate(text, VOICE, rate=RATE).save(str(path)))

def render(script): return "\n".join(t for _, t in script)

def trim_one(script):
    """Remove the last story of the section that has the most stories (keeps every section covered)."""
    counts = {c: sum(1 for t, _ in script if t == c) for c in CATS}
    c = max(CATS[::-1], key=lambda k: counts[k])  # ties: drop from the later section first
    if counts[c] <= 1: return script
    idx = max(i for i, (t, _) in enumerate(script) if t == c)
    return script[:idx] + script[idx + 1:]

def fit_audio(script, mp3):
    for _ in range(10):
        tts(render(script), mp3)
        dur = MP3(str(mp3)).info.length
        n = sum(1 for t, _ in script if t in CATS)
        print(f"{n} stories, {dur:.0f}s")
        if dur <= MAX_SECONDS or n <= len(CATS): return script
        for _ in range(max(1, math.ceil(n * (1 - MAX_SECONDS / dur)))):
            script = trim_one(script)
    return script

def write_feed():
    eps = sorted(EP.glob("*.mp3"), reverse=True)
    for old in eps[KEEP:]:
        old.unlink(); old.with_suffix(".txt").unlink(missing_ok=True)
    out = []
    for p in eps[:KEEP]:
        d = dt.datetime.strptime(p.stem, "%Y-%m-%d").replace(hour=7, tzinfo=TZ)
        txt = p.with_suffix(".txt").read_text(encoding="utf-8") if p.with_suffix(".txt").exists() else ""
        out.append(f"""<item><title>വാർത്തകൾ {p.stem}</title>
<description><![CDATA[{txt}]]></description>
<pubDate>{email.utils.format_datetime(d)}</pubDate>
<guid isPermaLink="false">{p.stem}</guid>
<enclosure url="{SITE}/episodes/{p.name}" length="{p.stat().st_size}" type="audio/mpeg"/>
</item>""")
    (DOCS / "feed.xml").write_text(f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd"><channel>
<title>Malayalam Morning Headlines</title><link>{SITE}</link>
<language>ml</language><description>Daily 7am Malayalam news bulletin from Mathrubhumi</description>
<itunes:author>Personal</itunes:author><itunes:explicit>false</itunes:explicit>
<itunes:category text="News"/>
{chr(10).join(out)}
</channel></rss>""", encoding="utf-8")

def main():
    by_cat = fetch()
    if sum(len(v) for v in by_cat.values()) < 3:
        print("Too few items fetched"); sys.exit(1)
    script = llm_script(by_cat) or plain_script(by_cat)
    mp3 = EP / f"{now.strftime('%Y-%m-%d')}.mp3"
    script = fit_audio(script, mp3)
    mp3.with_suffix(".txt").write_text(render(script), encoding="utf-8")
    write_feed()
    print("Built", mp3, mp3.stat().st_size, "bytes")

main()
