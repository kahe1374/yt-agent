import asyncio
import datetime
import json
import os
import random
import re
import time

import edge_tts
import feedparser
import requests

NEWS_URL = "https://news.google.com/rss/headlines/section/topic/TECHNOLOGY?hl=en-US&gl=US&ceid=US:en"
MODELS = [m.strip() for m in (os.environ.get("MODELS") or "google/gemma-4-26b-a4b-it:free,google/gemma-4-31b-it:free,openrouter/free"
).split(",") if m.strip()]
EXTRA_MODELS = ["meta-llama/llama-3.3-70b-instruct:free", "qwen/qwen3-235b-a22b:free", "deepseek/deepseek-chat-v3.1:free"]
API_KEY = os.environ["OPENROUTER_API_KEY"]
# A different narrator and pace per video (set VOICE / RATE env vars to pin one).
VOICE_POOL = ["en-US-AriaNeural", "en-US-GuyNeural", "en-US-JennyNeural", "en-US-ChristopherNeural",
              "en-US-EricNeural", "en-GB-RyanNeural", "en-GB-SoniaNeural", "en-AU-NatashaNeural", "en-AU-WilliamNeural"]
RATE_POOL = ["-6%", "-3%", "+0%", "+4%", "+8%", "+12%"]
VOICE = os.environ.get("VOICE") or random.choice(VOICE_POOL)
RATE = os.environ.get("RATE") or random.choice(RATE_POOL)
print("narrator:", VOICE, "rate:", RATE)
OUT = "output"
# Focus on a narrower niche: prefer stories mentioning these words (set NICHE_KEYWORDS to change; empty = any story)
NICHE_KEYWORDS = [k.strip().lower() for k in (os.environ.get("NICHE_KEYWORDS") or
    "ai,openai,chatgpt,gemini,claude,nvidia,apple,iphone,macbook,google,android,pixel,samsung,microsoft,windows,meta,tesla").split(",") if k.strip()]
SCENE_TYPES = {"hook", "stat", "cards", "statement", "cta"}

SYSTEM_PROMPT = """You write short vertical videos for a faceless English YouTube channel called Oddyssey about astonishing oddities in nature, science, space, and the human body.
You receive one curiosity topic and a factual source excerpt. Explain the topic in a clear, surprising, entertaining way.
STRICT RULES
- Every factual claim, number, date, name and explanation must be supported by the provided source. Never invent details.
- If the source does not support a detail, leave it out. Do not exaggerate mysteries.
- Plain ASCII English only. No emojis, markdown, or hashtags.
- Do not mention Wikipedia or the source in the narration.
- Distinguish established facts from hypotheses and unanswered questions.
STYLE
- Make the title curiosity-driven, specific, and accurate. Maximum 70 characters.
- First spoken sentence: no more than 10 words; create curiosity without revealing the whole answer.
- Use simple conversational English and short sentences. No filler.
- Description: 2-3 short lines explaining the wonder, then a concise source credit.
OUTPUT: one valid JSON object, nothing else:
{
  "title": "curiosity-driven YouTube title, max 70 characters",
  "description": "2-3 short lines, including a source credit",
  "keywords": ["3 to 5 short topic words"],
  "tags": ["5 to 8 relevant tags"],
  "scenes": [
    {"type":"hook","headline":"3-6 word curiosity hook","accent":"one word from the headline","voice":"spoken sentence(s)"},
    {"type":"stat","value":"a number that appears in the source","label":"max 8 words explaining the number","voice":"spoken sentence(s)"},
    {"type":"cards","heading":"max 5 words","items":["fact 1","fact 2","fact 3"],"voice":"spoken sentence(s)"},
    {"type":"statement","headline":"a complete grammatical sentence","accent":"one word from the headline","voice":"spoken sentence(s)"},
    {"type":"cta","headline":"Follow Oddyssey for more wonders","voice":"one short outro sentence asking viewers to subscribe"}
  ]
}
SCENE PLAN
- 6 to 8 scenes. First scene is hook, last scene is cta.
- Use a stat scene only if the source contains a meaningful number. Otherwise omit it.
- Use at most one cards scene with exactly 3 source-supported facts.
- The combined narration should be 100 to 140 words, about 40 to 55 seconds.
- Every on-screen statement must match its spoken narration.
- End with a natural invitation to follow Oddyssey for more strange discoveries."""


WONDER_TOPICS = [
    ("Why Don't We Feel Earth's Rotation?", "Rotation of the Earth"),
    ("The Strangest Creatures in the Deep Ocean", "Deep-sea fish"),
    ("Can Humans Breathe Underwater?", "Underwater diving"),
    ("The Human Body's Strange Regeneration Powers", "Regeneration (biology)"),
    ("Planets Where It Rains Metal", "WASP-76b"),
    ("The World's Strangest Buildings", "Unusual buildings"),
    ("Natural Phenomena Scientists Still Study", "Unexplained phenomena"),
    ("Nature's Most Extraordinary Records", "Extreme points of Earth"),
    ("The Animal That Can Regrow Its Body", "Axolotl"),
    ("What If the Sun Disappeared for One Hour?", "Sun"),
]

def get_news(limit=8):
    """Select one rotating wonder and retrieve its factual source text."""
    day = datetime.date.today().toordinal()
    title, page = WONDER_TOPICS[day % len(WONDER_TOPICS)]
    response = requests.get(
        "https://en.wikipedia.org/w/api.php",
        params={"action": "query", "format": "json", "prop": "extracts",
                "explaintext": 1, "redirects": 1, "titles": page},
        headers={"User-Agent": "OddysseyBot/1.0 (educational video source)"},
        timeout=40,
    )
    response.raise_for_status()
    pages = (response.json().get("query") or {}).get("pages") or {}
    article = next(iter(pages.values()), {})
    source = re.sub(r"\s+", " ", article.get("extract", "")).strip()
    if len(source) < 1200:
        raise RuntimeError(f"source text too short for wonder: {page}")
    source = source[:12000]
    print("wonder:", title, "| source:", article.get("title", page))
    return [(title, "Wikipedia", source)]



def news_prompt(items):
    n = min(6, len(items))
    day = datetime.date.today().toordinal()
    niche = [i for i, (t, _src, sm) in enumerate(items[:n])
             if NICHE_KEYWORDS and any(re.search(r"\b" + re.escape(k) + r"\b", (t + " " + sm).lower()) for k in NICHE_KEYWORDS)]
    focus = niche[day % len(niche)] if niche else day % n
    lines = []
    for i, (title, src, summ) in enumerate(items):
        tag = "  <== FOCUS" if i == focus else ""
        lines.append(f"{i + 1}. {title} ({src}) {summ}{tag}")
    return "\n".join(lines), items[focus][0]


def normalize(text):
    rep = {"’": "'", "‘": "'", "“": '"', "”": '"', "–": "-", "—": "-",
           "…": "...", " ": " ", "•": "-"}
    for a, b in rep.items():
        text = text.replace(a, b)
    return re.sub(r"\s+", " ", text).strip()


def is_ascii(s):
    return all(ord(c) < 128 for c in s)


def digits_in(s):
    return re.sub(r"\D", "", s)


def validate(data, source_text):
    scenes = data.get("scenes")
    if not isinstance(scenes, list) or not (5 <= len(scenes) <= 9):
        raise ValueError("bad scenes count")
    clean = []
    for s in scenes:
        if not isinstance(s, dict) or s.get("type") not in SCENE_TYPES:
            raise ValueError("bad scene type")
        s = {k: (normalize(v) if isinstance(v, str) else v) for k, v in s.items()}
        if isinstance(s.get("items"), list):
            s["items"] = [normalize(str(x)) for x in s["items"]][:3]
        if not s.get("voice"):
            raise ValueError("scene without voice")
        for key in ("voice", "headline", "heading", "label", "value", "accent"):
            if key in s and isinstance(s[key], str) and not is_ascii(s[key]):
                raise ValueError("non-ascii text")
        # anti-hallucination: a stat number must exist in the source text
        if s["type"] == "stat":
            d = digits_in(s.get("value", ""))
            if not d or d not in digits_in(source_text):
                s = {"type": "statement", "headline": s.get("label", "")[:60] or s["voice"][:60],
                     "voice": s["voice"]}
        if s["type"] == "cards" and len(s.get("items", [])) < 2:
            s = {"type": "statement", "headline": s.get("heading", "")[:60] or s["voice"][:60],
                 "voice": s["voice"]}
        if s.get("accent") and s.get("headline"):
            wl = [re.sub(r"\W", "", w).lower() for w in s["headline"].split()]
            if re.sub(r"\W", "", s["accent"]).lower() not in wl:
                s["accent"] = None
        clean.append(s)
    if clean[0]["type"] != "hook":
        clean[0]["type"] = "hook"
        clean[0].setdefault("headline", normalize(data.get("title", ""))[:50])
    if clean[-1]["type"] != "cta":
        clean.append({"type": "cta", "headline": "Follow Oddyssey for more wonders",
                      "voice": "Follow Oddyssey for more strange discoveries."})
    narration = " ".join(s["voice"] for s in clean)
    if len(narration) < 400 or len(narration) > 1600:
        raise ValueError(f"narration length {len(narration)}")
    title = normalize(str(data.get("title", "")))
    if not title or not is_ascii(title):
        raise ValueError("bad title")
    return {
        "title": title[:100],
        "description": normalize(str(data.get("description", ""))),
        "keywords": [normalize(str(k)) for k in data.get("keywords", [])][:5],
        "tags": [normalize(str(t)) for t in data.get("tags", [])][:10],
        "narration": narration,
        "scenes": clean,
    }


STRUCTURES = [
    "hook, statement, statement, cards, cta",
    "hook, cards, statement, statement, statement, cta",
    "hook, statement, stat (only if a real number exists), statement, cards, cta",
    "hook, statement, cards, stat (only if a real number exists), statement, cta",
    "hook, statement, statement, statement, cta",
    "hook, stat (only if a real number exists), cards, statement, statement, cta",
]


def _clean(t):
    t = normalize(t).encode("ascii", "ignore").decode()
    return re.sub(r"\s+-\s+[^-]{2,40}$", "", t).strip()


def fallback_script(items, focus):
    """Rule-based script (no AI) used when every free model fails."""
    title, src, summ = items[focus]
    t0 = _clean(title)
    words = t0.split()
    head = ""
    for w_ in words[:7]:
        if len(head) + len(w_) > 40 and head:
            break
        head = (head + " " + w_).strip()
    accent = max(head.split(), key=len) if head else ""
    accent = re.sub(r"\W", "", accent)
    others = [_clean(i[0]) for k, i in enumerate(items) if k != focus][:3]
    scenes = [{"type": "hook", "headline": head, "accent": accent,
               "voice": f"Here is a strange discovery worth knowing. {t0}."}]
    s1 = _clean(summ) or t0
    scenes.append({"type": "statement", "headline": " ".join(s1.split()[:9]).rstrip(".,"),
                   "accent": re.sub(r"\W", "", max(s1.split()[:9], key=len, default="")),
                   "voice": s1 if s1.endswith(".") else s1 + "."})
    for o in others:
        w = o.split()
        scenes.append({"type": "statement", "headline": " ".join(w[:9]),
                       "accent": re.sub(r"\W", "", max(w[:9], key=len, default="")),
                       "voice": f"Also in the news today. {o}."})
    scenes.append({"type": "cta", "headline": "Follow Oddyssey for more wonders",
                   "voice": "Follow Oddyssey for more strange discoveries."})
    narration = " ".join(s["voice"] for s in scenes)
    return {"title": t0[:90] or "A strange discovery", "description": f"Today's tech headlines. Source: {src}.",
            "keywords": [accent] if accent else [], "tags": ["odd facts", "strange nature", "science wonders", "shorts"],
            "narration": narration, "scenes": scenes}


def write_script(news_text, source_text, items=None, focus=0):
    import random
    news_text = news_text + "\n\nSCENE ORDER FOR THIS VIDEO (follow it, skip stat if no real number): " + random.choice(STRUCTURES)
    last = None
    models = MODELS + [m for m in EXTRA_MODELS if m not in MODELS]
    for attempt in range(10):
        model = models[attempt % len(models)]
        try:
            r = requests.post(
                "https://openrouter.ai/api/v1/chat/completions",
                headers={"Authorization": f"Bearer {API_KEY}"},
                json={"model": model, "temperature": 0.5,
                      "messages": [{"role": "system", "content": SYSTEM_PROMPT},
                                   {"role": "user", "content": news_text}]},
                timeout=90,
            )
            if r.status_code != 200:
                raise RuntimeError(f"{model}: HTTP {r.status_code} {r.text[:120]}")
            raw = r.json()["choices"][0]["message"]["content"] or ""
            clean = re.sub(r"```json|```", "", raw).strip()
            s, e = clean.find("{"), clean.rfind("}")
            if s < 0 or e < 0:
                raise ValueError(f"{model}: no JSON in reply ({raw[:80]!r})")
            data = json.loads(clean[s:e + 1])
            return validate(data, source_text)
        except Exception as ex:  # noqa: BLE001
            last = ex
            print(f"attempt {attempt + 1} failed ({model}): {ex}")
            time.sleep(4)
    raise RuntimeError(f"script generation failed; no unreviewed fallback will be published: {last}")


async def make_audio(text, path):
    await edge_tts.Communicate(text, VOICE, rate=RATE).save(path)


def main():
    os.makedirs(OUT, exist_ok=True)
    items = get_news()
    news_text, focus_title = news_prompt(items)
    focus_idx = 0
    print("focus:", focus_title)
    source_text = items[0][2]
    data = write_script(news_text, source_text, items, focus_idx)
    with open(f"{OUT}/script.json", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    asyncio.run(make_audio(data["narration"], f"{OUT}/narration.mp3"))
    print("title:", data["title"])
    print("scenes:", [s["type"] for s in data["scenes"]])


if __name__ == "__main__":
    main()
