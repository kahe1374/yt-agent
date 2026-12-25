import array
import json
import math
import os
import re
import subprocess
import textwrap
import time
import wave

import numpy as np

from PIL import Image, ImageDraw, ImageFilter, ImageFont

OUT = "output"
CHANNEL = os.environ.get("CHANNEL_NAME", "ODDYSSEY")
W, H = 1080, 1920
FPS = 30
END_CARD = 2.5
TR = 0.30  # transition seconds

ORANGE = (0, 156, 235)  # brand blue/cyan (name kept for legacy code)
RED = (239, 68, 68)
INK = (27, 22, 20)

# ------------------------------------------------------------------ utils

def _font_path():
    for p in (
        "/usr/share/fonts/opentype/inter/Inter-ExtraBold.otf",
        "/usr/share/fonts/opentype/inter/Inter-Bold.otf",
        "/usr/share/fonts/truetype/inter/Inter-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ):
        if os.path.exists(p):
            return p
    raise RuntimeError("no font found")


FONT_PATH = _font_path()
_fonts = {}


CAP_FONT = {"path": None}
_cf = {}


def capfont(size):
    p = CAP_FONT["path"]
    if not p:
        return font(size)
    k = (p, int(size))
    if k not in _cf:
        _cf[k] = ImageFont.truetype(p, int(size))
    return _cf[k]


def font(size):
    s = max(8, int(round(size)))
    if s not in _fonts:
        _fonts[s] = ImageFont.truetype(FONT_PATH, s)
    return _fonts[s]


def clamp(x, a=0.0, b=1.0):
    return max(a, min(b, x))


# easing curves; main() picks new values per video so motion feels different from one video to the next
MOTION = {"pow": 3, "back_k": 1.9}


def e_out(x):
    x = clamp(x)
    return 1 - (1 - x) ** MOTION["pow"]


def e_back(x, k=None):
    x = clamp(x)
    k = MOTION["back_k"] if k is None else k
    return 1 + (k + 1) * (x - 1) ** 3 + k * (x - 1) ** 2


def lerp(a, b, t):
    return a + (b - a) * t


def mix(c1, c2, t):
    return tuple(int(lerp(c1[i], c2[i], t)) for i in range(3))


def audio_duration(path):
    out = subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", path])
    return float(out.decode().strip())


def speech_span(audio, total):
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", audio, "-ac", "1", "-ar", "8000", "-f", "s16le", "-"],
        capture_output=True, check=True).stdout
    a = array.array("h")
    a.frombytes(raw[: len(raw) // 2 * 2])
    step = 160
    rms = [math.sqrt(sum(s * s for s in a[i:i + step]) / step) for i in range(0, len(a) - step, step)]
    if not rms:
        return 0.0, total
    ref = sorted(rms)[int(len(rms) * 0.9)] or 1.0
    idx = [i for i, v in enumerate(rms) if v > ref * 0.06]
    if not idx:
        return 0.0, total
    return max(0.0, idx[0] * 0.02 - 0.05), min(total, (idx[-1] + 1) * 0.02 + 0.1)


def build_words(tokens, t_start, t_end):
    weights = []
    for w in tokens:
        base = len(w) + 1
        if w[-1] in ".!?":
            base += 7
        elif w[-1] in ",;:":
            base += 3
        weights.append(base)
    tot = sum(weights)
    out, t = [], t_start
    for w, wt in zip(tokens, weights):
        d = (t_end - t_start) * wt / tot
        out.append((w, t, t + d))
        t += d
    return out


def make_chunks(words, fnt, max_w=740, max_words=3):
    chunks, cur = [], []
    for item in words:
        cur.append(item)
        text = " ".join(x[0] for x in cur)
        if len(cur) >= max_words or item[0][-1] in ".!?,;:" or fnt.getlength(text) > max_w:
            chunks.append(cur)
            cur = []
    if cur:
        chunks.append(cur)
    merged = []
    for c in chunks:
        if merged and len(c) <= 1 and fnt.getlength(" ".join(x[0] for x in merged[-1] + c)) <= max_w:
            merged[-1] = merged[-1] + c
        else:
            merged.append(c)
    return merged


def wrap_px(text, fnt, max_w):
    words, lines, cur = text.split(), [], ""
    for w in words:
        t = (cur + " " + w).strip()
        if fnt.getlength(t) <= max_w or not cur:
            cur = t
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def fit_text(text, max_w, max_lines, sizes):
    for s in sizes:
        f = font(s)
        lines = wrap_px(text, f, max_w)
        if len(lines) <= max_lines and all(f.getlength(l) <= max_w for l in lines):
            return s, lines
    s = sizes[-1]
    return s, wrap_px(text, font(s), max_w)[:max_lines]


THEMES = {
    "cream": dict(bg0=(3, 9, 26), bg1=(8, 32, 78), fg=(255, 255, 255), sub=(160, 190, 225), accent=(0, 176, 240),
                  accent2=(99, 102, 241), card=(14, 34, 70), cardfg=(255, 255, 255), dark=True,
                  pill=(34, 211, 238), pill_fg=(3, 12, 30)),
    "dark": dict(bg0=(2, 6, 18), bg1=(12, 22, 62), fg=(255, 255, 255), sub=(170, 185, 225),
                 accent=(56, 189, 248), accent2=(139, 92, 246), card=(16, 26, 62), cardfg=(255, 255, 255),
                 dark=True, pill=(56, 189, 248), pill_fg=(3, 10, 28)),
    "sun": dict(bg0=(4, 14, 36), bg1=(6, 58, 98), fg=(255, 255, 255), sub=(170, 210, 235),
                accent=(45, 212, 191), accent2=(59, 130, 246), card=(10, 40, 72), cardfg=(255, 255, 255), dark=True,
                pill=(45, 212, 191), pill_fg=(2, 14, 26)),
    "violet": dict(bg0=(14, 4, 34), bg1=(52, 18, 96), fg=(255, 255, 255), sub=(205, 185, 240),
                   accent=(192, 132, 252), accent2=(236, 72, 153), card=(34, 16, 66), cardfg=(255, 255, 255),
                   dark=True, pill=(192, 132, 252), pill_fg=(20, 6, 40)),
    "emerald": dict(bg0=(2, 22, 20), bg1=(6, 64, 58), fg=(255, 255, 255), sub=(180, 230, 215),
                    accent=(52, 211, 153), accent2=(14, 165, 233), card=(8, 40, 38), cardfg=(255, 255, 255),
                    dark=True, pill=(52, 211, 153), pill_fg=(2, 22, 18)),
    "ember": dict(bg0=(24, 6, 6), bg1=(90, 26, 14), fg=(255, 255, 255), sub=(250, 205, 180),
                  accent=(251, 146, 60), accent2=(239, 68, 68), card=(52, 18, 14), cardfg=(255, 255, 255),
                  dark=True, pill=(251, 146, 60), pill_fg=(30, 10, 4)),
    "gold": dict(bg0=(18, 14, 4), bg1=(70, 52, 10), fg=(255, 255, 255), sub=(240, 225, 180),
                 accent=(250, 204, 21), accent2=(245, 158, 11), card=(44, 34, 10), cardfg=(255, 255, 255),
                 dark=True, pill=(250, 204, 21), pill_fg=(26, 18, 2)),
    "rose": dict(bg0=(26, 4, 18), bg1=(96, 14, 64), fg=(255, 255, 255), sub=(246, 200, 226),
                 accent=(244, 114, 182), accent2=(168, 85, 247), card=(52, 12, 40), cardfg=(255, 255, 255),
                 dark=True, pill=(244, 114, 182), pill_fg=(30, 4, 20)),
}
HUE = {"deg": 0.0}
LAYOUT = {"cap": 0, "trans": 0, "cin": 0, "hook": 0, "cards": 0, "card": 0, "news": 0, "stat": 0, "quote": 0, "align": 0, "kick": 0, "brand": 0, "family": 0}


def hue_rotate(im, deg):
    if abs(deg) < 1:
        return im
    c, s_ = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    m = (.213 + c * .787 - s_ * .213, .715 - c * .715 - s_ * .715, .072 - c * .072 + s_ * .928, 0,
         .213 - c * .213 + s_ * .143, .715 + c * .285 + s_ * .140, .072 - c * .072 - s_ * .283, 0,
         .213 - c * .213 - s_ * .787, .715 - c * .715 + s_ * .715, .072 + c * .928 + s_ * .072, 0)
    return im.convert("RGB", m)


DECORS = ["blobs", "grid", "rings", "floaters", "beams", "dots", "stripes", "waves", "halftone", "checker",
          "arcs", "spotlight", "diagonal", "scan", "bigword", "confetti"]


# ------------------------------------------------------------------ backgrounds

_cache = {}


def _gradient(c_top, c_bot):
    im = Image.new("RGB", (W, H))
    d = ImageDraw.Draw(im)
    for y in range(H):
        d.line([(0, y), (W, y)], fill=mix(c_top, c_bot, y / H))
    return im


def _blob_sprite(r):
    sp = Image.new("L", (r * 2, r * 2), 0)
    ImageDraw.Draw(sp).ellipse([r // 4, r // 4, r * 2 - r // 4, r * 2 - r // 4], fill=255)
    return sp.filter(ImageFilter.GaussianBlur(r // 4))


def base_bg(theme):
    key = ("base", theme)
    if key not in _cache:
        T = THEMES[theme]
        _cache[key] = _gradient(T["bg0"], T["bg1"])
    return _cache[key].copy()


def background(theme, decor, t, seed=0):
    T = THEMES[theme]
    im = base_bg(theme)
    d = ImageDraw.Draw(im)
    mid = mix(T["bg0"], T["bg1"], 0.5)
    c1 = mix(mid, (255, 255, 255) if theme != "cream" else T["accent"], 0.10 if theme != "cream" else 0.09)
    c2 = mix(mid, T["accent2"], 0.14)
    if decor == "blobs":
        key = ("blob", 380)
        if key not in _cache:
            _cache[key] = _blob_sprite(380)
        sp = _cache[key]
        cols = [c2, mix(mid, T["accent"], 0.22 if theme != "sun" else 0.0) if theme != "sun" else (40, 150, 225), c1]
        for i in range(3):
            bx = W / 2 + 420 * math.sin(t * (0.22 + 0.06 * i) + i * 2.1 + seed)
            by = H / 2 + 650 * math.sin(t * (0.17 + 0.05 * i) + i * 2.9 + seed * 0.7)
            im.paste(Image.new("RGB", sp.size, cols[i]), (int(bx - 380), int(by - 380)),
                     sp.point(lambda v_: int(v_ * 0.65)))
    elif decor == "grid":
        step = 108
        ox, oy = (t * 14) % step, (t * 9) % step
        for x in range(-step, W + step, step):
            d.line([(x + ox, 0), (x + ox, H)], fill=c1, width=2)
        for y in range(-step, H + step, step):
            d.line([(0, y + oy), (W, y + oy)], fill=c1, width=2)
    elif decor == "rings":
        cx, cy = (W * 0.9, H * 0.18) if seed % 2 else (W * 0.1, H * 0.82)
        for k in range(14):
            r = (k * 190 + t * 55) % 2300
            d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=c1 if k % 2 else c2, width=4)
    elif decor == "floaters":
        rnd = np.random.RandomState(seed + 3)
        for i in range(9):
            sz = int(rnd.randint(90, 230))
            bx = rnd.randint(0, W)
            by = rnd.randint(0, H)
            sp_ = 0.18 + 0.12 * (i % 3)
            x = (bx + 80 * math.sin(t * sp_ + i)) % W
            y = (by - t * 18 * (1 + i % 3)) % (H + 300) - 150
            col = c1 if i % 2 else c2
            if i % 3 == 0:
                d.ellipse([x - sz / 2, y - sz / 2, x + sz / 2, y + sz / 2], outline=col, width=5)
            elif i % 3 == 1:
                d.rounded_rectangle([x - sz / 2, y - sz / 2, x + sz / 2, y + sz / 2], radius=sz // 4, fill=col)
            else:
                d.rounded_rectangle([x - sz / 2, y - sz / 2, x + sz / 2, y + sz / 2], radius=sz // 4,
                                    outline=col, width=5)
    elif decor == "beams":
        for k in range(4):
            x0 = (k * 380 + t * 28 * (1 + k % 2)) % (W + 900) - 500
            d.polygon([(x0, 0), (x0 + 170, 0), (x0 + 170 - 1100, H), (x0 - 1100, H)], fill=c1 if k % 2 else c2)
    elif decor == "stripes":
        step = 130
        oy = (t * 22) % (step * 2)
        for k in range(-2, H // step + 3):
            y0 = k * step + oy
            if k % 2 == 0:
                d.rectangle([0, y0, W, y0 + step * 0.55], fill=c1)
    elif decor == "waves":
        for k in range(7):
            pts = [(x, H * (0.1 + 0.14 * k) + 60 * math.sin(x * 0.006 + t * 0.9 + k * 1.3)) for x in range(0, W + 30, 30)]
            d.line(pts, fill=c1 if k % 2 else c2, width=10)
    elif decor == "halftone":
        step = 70
        cx, cy = (0, 0) if seed % 2 else (W, H)
        for gy in range(0, H + step, step):
            for gx in range(0, W + step, step):
                dist = math.hypot(gx - cx, gy - cy) / math.hypot(W, H)
                r = max(0, 26 * (1 - dist * 1.25) + 4 * math.sin(t * 1.2 + dist * 6))
                if r > 1:
                    d.ellipse([gx - r, gy - r, gx + r, gy + r], fill=c1)
    elif decor == "checker":
        step = 180
        ox = (t * 20) % (step * 2)
        for gy in range(-1, H // step + 2):
            for gx in range(-2, W // step + 2):
                if (gx + gy) % 2 == 0:
                    x0, y0 = gx * step + ox, gy * step
                    d.rectangle([x0, y0, x0 + step, y0 + step], fill=c1)
    elif decor == "arcs":
        for k in range(6):
            r = 520 + 240 * k + 40 * math.sin(t * 0.5 + k)
            cx_ = W * (0.15 + 0.7 * ((k * 0.37) % 1))
            cy_ = H * (0.2 + 0.6 * ((k * 0.61) % 1))
            a0 = (t * 25 + k * 60) % 360
            d.arc([cx_ - r, cy_ - r, cx_ + r, cy_ + r], start=a0, end=a0 + 110, fill=c1 if k % 2 else c2, width=18)
    elif decor == "spotlight":
        key = ("blob", 900)
        if key not in _cache:
            _cache[key] = _blob_sprite(900)
        sp = _cache[key]
        gx_ = W * (0.5 + 0.35 * math.sin(t * 0.4 + seed))
        gy_ = H * (0.35 + 0.2 * math.cos(t * 0.3))
        im.paste(Image.new("RGB", sp.size, c1), (int(gx_ - 900), int(gy_ - 900)), sp.point(lambda v_: int(v_ * 0.8)))
    elif decor == "diagonal":
        step = 90
        off = (t * 30) % (step * 2)
        for k in range(-H // step - 4, W // step + H // step + 4):
            x0 = k * step + off
            d.line([(x0, 0), (x0 + H, H)], fill=c1 if k % 2 else c2, width=6)
    elif decor == "scan":
        for y_ in range(0, H, 12):
            d.line([(0, y_), (W, y_)], fill=c1, width=2)
        by_ = (t * 240) % (H + 400) - 200
        d.rectangle([0, by_, W, by_ + 8], fill=c2)
    elif decor == "bigword":
        d.text((W / 2, H * 0.5), "NEWS", font=font(400), fill=c1, anchor="mm", stroke_width=6, stroke_fill=c2)
    elif decor == "confetti":
        rnd = np.random.RandomState(seed + 11)
        for i in range(40):
            bx = int(rnd.randint(0, W))
            by = int(rnd.randint(0, H))
            s_ = int(rnd.randint(10, 26))
            y_ = (by + t * 40 * (1 + i % 3)) % H
            d.rectangle([bx, y_, bx + s_, y_ + s_ * 0.4], fill=c1 if i % 2 else c2)
    else:  # dots
        step = 74
        for gy in range(0, H + step, step):
            for gx in range(0, W + step, step):
                wv = math.sin(t * 1.4 + gx * 0.01 + gy * 0.008 + seed)
                r = 4 + 3.5 * wv
                d.ellipse([gx - r, gy - r, gx + r, gy + r], fill=c1)
    return im


def add_grain(im):
    """Final grade: crisp contrast + richer colour, soft vignette, almost no grain."""
    from PIL import ImageEnhance
    if "vig" not in _cache:
        yy, xx = np.mgrid[0:H, 0:W]
        d = np.sqrt(((xx - W / 2) / (W / 2)) ** 2 + ((yy - H / 2) / (H / 2)) ** 2)
        _cache["vig"] = (1.0 - 0.10 * np.clip(d - 0.55, 0, 1) ** 1.5)[..., None].astype(np.float32)
    im = ImageEnhance.Contrast(im).enhance(1.10)
    im = ImageEnhance.Color(im).enhance(1.18)
    a = np.asarray(im, dtype=np.float32) * _cache["vig"]
    return Image.fromarray(np.clip(a, 0, 255).astype(np.uint8))


# ------------------------------------------------------------------ icons

def _unit_icon(name, d, k, col, lw):
    def P(*xy):
        return [v * k for v in xy]

    lwk = int(lw * k)
    if name == "phone":
        d.rounded_rectangle(P(30, 8, 70, 92), radius=int(11 * k), outline=col, width=lwk)
        d.line(P(44, 19, 56, 19), fill=col, width=lwk)
        d.ellipse(P(46, 78, 54, 86), fill=col)
    elif name == "chip":
        d.rectangle(P(28, 28, 72, 72), outline=col, width=lwk)
        d.rectangle(P(41, 41, 59, 59), fill=col)
        for i in (38, 50, 62):
            d.line(P(i, 14, i, 28), fill=col, width=lwk)
            d.line(P(i, 72, i, 86), fill=col, width=lwk)
            d.line(P(14, i, 28, i), fill=col, width=lwk)
            d.line(P(72, i, 86, i), fill=col, width=lwk)
    elif name == "shield":
        d.polygon(P(50, 7, 85, 20, 85, 52, 50, 93, 15, 52, 15, 20), outline=col, width=lwk)
        d.line(P(34, 49, 46, 62, 68, 36), fill=col, width=lwk, joint="curve")
    elif name == "bolt":
        d.polygon(P(58, 5, 22, 56, 46, 56, 40, 95, 78, 40, 54, 40), fill=col)
    elif name == "globe":
        d.ellipse(P(12, 12, 88, 88), outline=col, width=lwk)
        d.ellipse(P(34, 12, 66, 88), outline=col, width=lwk)
        d.line(P(12, 50, 88, 50), fill=col, width=lwk)
    elif name == "server":
        for y in (14, 40, 66):
            d.rounded_rectangle(P(16, y, 84, y + 22), radius=int(6 * k), outline=col, width=lwk)
            d.ellipse(P(26, y + 7, 34, y + 15), fill=col)
    elif name == "camera":
        d.rounded_rectangle(P(10, 28, 90, 84), radius=int(10 * k), outline=col, width=lwk)
        d.ellipse(P(35, 40, 65, 72), outline=col, width=lwk)
        d.polygon(P(34, 28, 40, 16, 60, 16, 66, 28), fill=col)
    elif name == "spark":
        d.polygon(P(46, 6, 57, 38, 90, 49, 57, 60, 46, 94, 35, 60, 2, 49, 35, 38), fill=col)
        d.polygon(P(82, 6, 86, 18, 98, 22, 86, 26, 82, 38, 78, 26, 66, 22, 78, 18), fill=col)
    elif name == "lock":
        d.rounded_rectangle(P(22, 44, 78, 92), radius=int(9 * k), fill=col)
        d.arc(P(31, 8, 69, 64), 180, 360, fill=col, width=lwk)
        d.line(P(31, 36, 31, 46), fill=col, width=lwk)
        d.line(P(69, 36, 69, 46), fill=col, width=lwk)
    elif name == "warning":
        d.polygon(P(50, 10, 93, 87, 7, 87), outline=col, width=lwk)
        d.line(P(50, 38, 50, 62), fill=col, width=lwk)
        d.ellipse(P(45, 69, 55, 79), fill=col)
    elif name == "battery":
        d.rounded_rectangle(P(8, 30, 84, 70), radius=int(8 * k), outline=col, width=lwk)
        d.rectangle(P(86, 43, 94, 57), fill=col)
        d.rectangle(P(17, 39, 35, 61), fill=col)
        d.rectangle(P(42, 39, 60, 61), fill=col)
    elif name == "wifi":
        for r in (16, 32, 48):
            d.arc(P(50 - r, 78 - r, 50 + r, 78 + r), 225, 315, fill=col, width=lwk)
        d.ellipse(P(44, 72, 56, 84), fill=col)
    else:
        _unit_icon("bolt", d, k, col, lw)


_ICON_KEYS = [
    ("shield", ["security", "flaw", "vulnerab", "hack", "breach", "malware", "exploit", "attack", "cyber",
                "uefi", "firmware", "patch", "ransom", "leak"]),
    ("chip", ["chip", "cpu", "processor", "nvidia", "intel", "amd", "qualcomm", "mediatek", "snapdragon",
              "silicon", "gpu", "tsmc", "semiconductor"]),
    ("phone", ["iphone", "phone", "samsung", "galaxy", "pixel", "android", "foldable", "smartphone", "vivo",
               "xiaomi", "oneplus", "huawei", "apple", "ios"]),
    ("spark", [" ai ", "openai", "chatgpt", "gemini", "claude", "model", "llm", "robot", "copilot", "agent",
               "anthropic", "artificial"]),
    ("server", ["server", "cloud", "data center", "datacenter", "aws", "azure", "outage"]),
    ("camera", ["camera", "photo", "lens", "video"]),
    ("battery", ["battery", "charging", "charger", "power"]),
    ("wifi", ["wifi", "5g", "network", "internet", "router", "starlink", "satellite"]),
    ("lock", ["privacy", "lock", "password", "encrypt", "passkey"]),
    ("warning", ["warning", "recall", "crack", "issue", "problem", "bug", "fail"]),
    ("globe", ["web", "browser", "google", "chrome", "site", "search"]),
]


def icon_for(text):
    t = " " + (text or "").lower() + " "
    best, score = "bolt", 0
    for name, keys in _ICON_KEYS:
        s = sum(t.count(k) for k in keys)
        if s > score:
            best, score = name, s
    return best


def glyph(name, size, color):
    key = ("glyph", name, size, color)
    if key not in _cache:
        S = 4
        im = Image.new("RGBA", (size * S, size * S), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        _unit_icon(name, d, size * S / 100.0, color + (255,), 7)
        _cache[key] = im.resize((size, size), Image.LANCZOS)
    return _cache[key]


def gradient_tile(w, h, c0, c1, radius):
    key = ("tile", w, h, c0, c1, radius)
    if key not in _cache:
        g = Image.new("RGB", (w, h))
        gd = ImageDraw.Draw(g)
        for i in range(w + h):
            gd.line([(i, 0), (i - h, h)], fill=mix(c0, c1, i / (w + h)), width=2)
        m = Image.new("L", (w * 2, h * 2), 0)
        ImageDraw.Draw(m).rounded_rectangle([0, 0, w * 2 - 1, h * 2 - 1], radius=radius * 2, fill=255)
        _cache[key] = (g, m.resize((w, h), Image.LANCZOS))
    return _cache[key]


def icon_tile(im, name, cx, cy, size, c0, c1, scale=1.0, shadow=True):
    s = int(size * scale)
    if s < 8:
        return
    g, m = gradient_tile(s, s, c0, c1, s // 4)
    x, y = int(cx - s / 2), int(cy - s / 2)
    if shadow:
        key = ("tshadow", s)
        if key not in _cache:
            sp = Image.new("L", (s + 80, s + 80), 0)
            ImageDraw.Draw(sp).rounded_rectangle([40, 40, 40 + s, 40 + s], radius=s // 4, fill=110)
            _cache[key] = sp.filter(ImageFilter.GaussianBlur(14))
        sp = _cache[key]
        im.paste(Image.new("RGB", sp.size, (30, 14, 10)), (x - 40, y - 40 + 14), sp)
    im.paste(g, (x, y), m)
    gl = glyph(name, int(s * 0.58), (255, 255, 255))
    im.paste(gl, (int(cx - gl.size[0] / 2), int(cy - gl.size[1] / 2)), gl)


# ------------------------------------------------------------------ drawing helpers

GLASS = {"on": False}


def glass_panel(im, x, y, w, h, radius, tint=(255, 255, 255), amt=0.16):
    """Frosted glass: blurred backdrop + light tint + bright rim."""
    x, y, w, h, radius = int(x), int(y), int(w), int(h), int(radius)
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(W, x + w), min(H, y + h)
    if x1 <= x0 or y1 <= y0:
        return
    region = im.crop((x0, y0, x1, y1))
    bl = region.filter(ImageFilter.GaussianBlur(22))
    bl = Image.blend(bl, Image.new("RGB", bl.size, tint), amt)
    m = Image.new("L", (w * 2, h * 2), 0)
    ImageDraw.Draw(m).rounded_rectangle([0, 0, w * 2 - 1, h * 2 - 1], radius=radius * 2, fill=255)
    m = m.resize((w, h), Image.LANCZOS).crop((x0 - x, y0 - y, x1 - x, y1 - y))
    im.paste(bl, (x0, y0), m)
    d = ImageDraw.Draw(im)
    d.rounded_rectangle([x, y, x + w, y + h], radius=radius, outline=(255, 255, 255), width=3)
    d.rounded_rectangle([x + 3, y + 3, x + w - 3, y + h - 3], radius=max(2, radius - 3), outline=(150, 200, 240), width=1)


def _card_extra(im, x, y, w, h, T, st, radius):
    """Card shapes 4 to 9 (the first four are handled inside card())."""
    d = ImageDraw.Draw(im)
    acc = T["pill"]
    if st == 4:  # sharp corners with an accent bar on the left
        d.rectangle([x, y, x + w, y + h], fill=T["card"])
        d.rectangle([x, y, x + 10, y + h], fill=acc)
    elif st == 5:  # solid offset block behind the card
        d.rounded_rectangle([x + 16, y + 16, x + w + 16, y + h + 16], radius=radius, fill=acc)
        d.rounded_rectangle([x, y, x + w, y + h], radius=radius, fill=T["card"])
    elif st == 6:  # notched corners, like a ticket
        c = 36
        pts = [(x + c, y), (x + w - c, y), (x + w, y + c), (x + w, y + h - c),
               (x + w - c, y + h), (x + c, y + h), (x, y + h - c), (x, y + c)]
        d.polygon(pts, fill=T["card"], outline=acc, width=5)
    elif st == 7:  # double frame
        d.rounded_rectangle([x, y, x + w, y + h], radius=radius, fill=T["card"], outline=acc, width=6)
        d.rounded_rectangle([x + 20, y + 20, x + w - 20, y + h - 20], radius=max(4, radius - 16),
                            outline=(255, 255, 255), width=2)
    elif st == 8:  # coloured strip along the top edge
        d.rounded_rectangle([x, y, x + w, y + h], radius=radius, fill=acc)
        d.rounded_rectangle([x, y + 14, x + w, y + h], radius=radius, fill=T["card"])
    elif st == 9:  # diagonal gradient fill
        g, m = gradient_tile(w, h, T["card"], mix(T["card"], acc, 0.45), radius)
        im.paste(g, (x, y), m)
    elif st == 10:  # tab sticking out above the card
        d.rounded_rectangle([x, y, x + w, y + h], radius=radius, fill=T["card"])
        d.rounded_rectangle([x, y - 34, x + min(280, int(w * 0.45)), y + 6], radius=18, fill=acc)
    elif st == 11:  # speech-bubble tail at the bottom left
        d.rounded_rectangle([x, y, x + w, y + h], radius=radius, fill=T["card"])
        d.polygon([(x + 60, y + h - 4), (x + 120, y + h - 4), (x + 46, y + h + 46)], fill=T["card"])
    elif st == 12:  # polaroid: white frame with a thicker bottom edge
        d.rounded_rectangle([x - 14, y - 14, x + w + 14, y + h + 62], radius=14, fill=(244, 244, 240))
        d.rounded_rectangle([x, y, x + w, y + h], radius=6, fill=T["card"])
    elif st == 13:  # neon outline with a soft glow
        glow = mix(acc, T["card"], 0.55)
        d.rounded_rectangle([x - 6, y - 6, x + w + 6, y + h + 6], radius=radius + 6, outline=glow, width=14)
        d.rounded_rectangle([x, y, x + w, y + h], radius=radius, fill=T["card"], outline=acc, width=4)
    elif st == 14:  # two-tone: coloured top band, card below
        d.rounded_rectangle([x, y, x + w, y + h], radius=radius, fill=T["card"])
        d.rounded_rectangle([x, y, x + w, y + int(h * 0.38)], radius=radius, fill=acc)
    else:  # 15: stacked cards behind
        d.rounded_rectangle([x + 18, y - 18, x + w + 18, y + h - 18], radius=radius, fill=mix(T["card"], acc, 0.30))
        d.rounded_rectangle([x + 9, y - 9, x + w + 9, y + h - 9], radius=radius, fill=mix(T["card"], acc, 0.15))
        d.rounded_rectangle([x, y, x + w, y + h], radius=radius, fill=T["card"])


def card(im, x, y, w, h, T, radius=44):
    x, y, w, h = int(x), int(y), int(w), int(h)
    st = LAYOUT["card"]
    if st >= 4:
        _card_extra(im, x, y, w, h, T, st, radius)
        return
    if st == 3:
        radius = int(min(radius * 2, h / 2))
    elif st == 2:
        radius = int(radius * 0.45)
    if GLASS["on"] and st != 2:
        glass_panel(im, x, y, w, h, radius, tint=(120, 170, 235), amt=0.22)
        return
    if st != 2:
        key = ("shadow", w, h, radius)
        if key not in _cache:
            sp = Image.new("L", (w + 140, h + 140), 0)
            ImageDraw.Draw(sp).rounded_rectangle([70, 70, 70 + w, 70 + h], radius=radius, fill=150 if st != 1 else 90)
            _cache[key] = sp.filter(ImageFilter.GaussianBlur(26))
        sp = _cache[key]
        im.paste(Image.new("RGB", sp.size, (20, 8, 20) if T["dark"] else (60, 30, 10)),
                 (int(x - 70), int(y - 70 + 22)), sp)
    d = ImageDraw.Draw(im)
    if st == 1:
        region = im.crop((x, y, x + w, y + h))
        blended = Image.blend(region, Image.new("RGB", (w, h), T["card"]), 0.68)
        m = Image.new("L", (w * 2, h * 2), 0)
        ImageDraw.Draw(m).rounded_rectangle([0, 0, w * 2 - 1, h * 2 - 1], radius=radius * 2, fill=255)
        im.paste(blended, (x, y), m.resize((w, h), Image.LANCZOS))
        d.rounded_rectangle([x, y, x + w, y + h], radius=radius, outline=(255, 255, 255), width=3)
        return
    d.rounded_rectangle([x, y, x + w, y + h], radius=radius, fill=T["card"])
    if st == 2:
        c0 = T["accent"] if T["accent"] != INK else ORANGE
        d.rounded_rectangle([x, y, x + w, y + h], radius=radius, outline=c0, width=7)
        return
    edge = mix(T["card"], (255, 255, 255), 0.18) if T["dark"] else mix(T["card"], (0, 0, 0), 0.07)
    d.rounded_rectangle([x, y, x + w, y + h], radius=radius, outline=edge, width=2)


def line_with_accent(d, im, line, accent, cx, cy, size, fg, pill, pill_fg):
    f = font(size)
    words = line.split()
    space = f.getlength(" ")
    total = sum(f.getlength(w) for w in words) + space * (len(words) - 1)
    x = cx - total / 2
    if LAYOUT["align"] == 1 and abs(cx - W / 2) < 1:
        x = 90 + size * 0.22
    for w in words:
        wl = f.getlength(w)
        if accent_match(w, accent):
            pad = size * 0.22
            d.rounded_rectangle([x - pad, cy - size * 0.62, x + wl + pad, cy + size * 0.62],
                                radius=int(size * 0.3), fill=pill)
            d.text((x, cy), w, font=f, fill=pill_fg, anchor="lm")
        else:
            d.text((x, cy), w, font=f, fill=fg, anchor="lm")
        x += wl + space


def kicker(im, d, text, T, lt, y=300):
    if not text:
        return
    p = e_out(lt / 0.4)
    f = font(34)
    tw = f.getlength(text)
    w, h = tw + 96, 76
    x = (W - w) / 2 if LAYOUT["align"] == 0 else 80
    yy = y - (1 - p) * 40
    k = LAYOUT["kick"]
    c0 = T["accent"] if T["accent"] != INK else ORANGE
    if k == 0:
        d.rounded_rectangle([x, yy, x + w, yy + h], radius=38, fill=(24, 18, 30))
        d.ellipse([x + 28, yy + 29, x + 46, yy + 47], fill=RED)
        d.text((x + 64, yy + h / 2), text, font=f, fill=(255, 255, 255), anchor="lm")
    elif k == 1:
        d.rounded_rectangle([x, yy, x + w - 30, yy + h], radius=14, fill=c0)
        d.text((x + (w - 30) / 2, yy + h / 2), text, font=f, fill=(255, 255, 255), anchor="mm")
    else:
        d.text((x + 8, yy + h / 2), text, font=f, fill=T["fg"], anchor="lm")
        d.rounded_rectangle([x + 8, yy + h - 4, x + 8 + tw, yy + h + 4], radius=4, fill=c0)


def accent_match(word, accent):
    return bool(accent) and re.sub(r"\W", "", word).lower() == re.sub(r"\W", "", accent).lower()


# ------------------------------------------------------------------ scenes

DEFAULT_KICKER = {"hook": "ODDYSSEY DISCOVERY", "stat": "BY THE NUMBERS", "cards": "KEY POINTS",
                  "statement": "WHY IT MATTERS", "cta": ""}


def news_card_layer(T, title, icon):
    st = LAYOUT["news"]
    key = ("newscard", title, icon, T["accent"], st)
    if key in _cache:
        return _cache[key]
    LW, LH, cw, ch = 940, 520, 800, 400
    x0, y0 = 70, 50
    layer = Image.new("RGBA", (LW, LH), (0, 0, 0, 0))
    sh = Image.new("L", (LW, LH), 0)
    ImageDraw.Draw(sh).rounded_rectangle([x0, y0 + 22, x0 + cw, y0 + ch + 22], radius=48, fill=130)
    sh = sh.filter(ImageFilter.GaussianBlur(24))
    layer.paste(Image.new("RGBA", (LW, LH), (30, 14, 10, 255)), (0, 0), sh)
    d = ImageDraw.Draw(layer)
    bgc = (255, 255, 255, 255) if st != 1 else (26, 20, 38, 255)
    fgc = INK if st != 1 else (255, 255, 255)
    d.rounded_rectangle([x0, y0, x0 + cw, y0 + ch], radius=48 if st != 2 else 30, fill=bgc)
    # header
    d.ellipse([x0 + 30, y0 + 28, x0 + 82, y0 + 80], fill=ORANGE)
    g = glyph("bolt", 30, (255, 255, 255))
    layer.paste(g, (x0 + 41, y0 + 39), g)
    d.text((x0 + 98, y0 + 54), "Oddyssey", font=font(30), fill=fgc, anchor="lm")
    d.text((x0 + cw - 32, y0 + 54), "now", font=font(26), fill=(150, 140, 134), anchor="rm")
    # image area
    ix0, iy0, ix1, iy1 = x0 + 30, y0 + 102, x0 + cw - 30, y0 + 252
    if st == 2:
        ix1, iy1 = x0 + 290, y0 + ch - 30
    gt, gm = gradient_tile(ix1 - ix0, iy1 - iy0, T["accent"] if T["accent"] != INK else ORANGE,
                           T["accent2"], 30)
    layer.paste(gt.convert("RGBA"), (ix0, iy0), gm)
    gl = glyph(icon, 130, (255, 255, 255))
    layer.paste(gl, ((ix0 + ix1) // 2 - 65, (iy0 + iy1) // 2 - 65), gl)
    # headline
    if st == 2:
        s, lines = fit_text(title, cw - 370, 4, [38, 34, 30, 27])
        for i, ln in enumerate(lines):
            d.text((x0 + 320, y0 + 200 + (i - (len(lines) - 1) / 2) * s * 1.3), ln, font=font(s), fill=fgc, anchor="lm")
    else:
        s, lines = fit_text(title, cw - 70, 2, [40, 36, 32])
        for i, ln in enumerate(lines):
            d.text((x0 + 34, y0 + 282 + i * s * 1.25), ln, font=font(s), fill=fgc, anchor="lm")
    _cache[key] = layer
    return layer


def scene_hook(im, d, sc, T, lt, dur):
    kicker(im, d, sc.get("kicker", DEFAULT_KICKER["hook"]), T, lt, 250)
    size, lines = fit_text(sc.get("headline", ""), 900, 3, [150, 136, 122, 110, 98])
    lh = size * 1.18
    hy = 600 if LAYOUT["hook"] == 0 else 950
    top = hy - (len(lines) * lh) / 2 + lh / 2
    for i, ln in enumerate(lines):
        p = e_back((lt - 0.08 * i - 0.1) / 0.5)
        if p <= 0.01:
            continue
        s = size * (0.45 + 0.55 * p)
        line_with_accent(d, im, ln, sc.get("accent"), W / 2, top + i * lh + (1 - e_out(p)) * 50,
                         s, T["fg"], T["pill"], T["pill_fg"])
    icon = icon_for(sc.get("headline", "") + " " + sc.get("_context", ""))
    layer = news_card_layer(T, sc.get("_title") or sc.get("headline", ""), icon)
    pcard = e_back((lt - 0.45) / 0.65, 1.3)
    if pcard > 0.02:
        ang = -3.5 + 1.2 * math.sin(lt * 1.6)
        rot = layer.rotate(ang, resample=Image.BICUBIC, expand=True)
        scl = clamp(pcard, 0, 1.06)
        if abs(scl - 1) > 0.01:
            rot = rot.resize((int(rot.size[0] * scl), int(rot.size[1] * scl)), Image.BILINEAR)
        cy = (1050 if LAYOUT["hook"] == 0 else 560) + (1 - clamp(pcard, 0, 1)) * 260 + 8 * math.sin(lt * 2.1)
        im.paste(rot, (int(W / 2 - rot.size[0] / 2), int(cy - rot.size[1] / 2)), rot)


def scene_statement(im, d, sc, T, lt, dur):
    kicker(im, d, sc.get("kicker", DEFAULT_KICKER["statement"]), T, lt, 250)
    size, lines = fit_text(sc.get("headline", ""), 780, 5, [104, 94, 84, 74, 64])
    lh = size * 1.26
    ch = len(lines) * lh + 250
    cy0 = 800 - ch / 2
    p = e_back((lt - 0.05) / 0.55, 1.2)
    if p <= 0.02:
        return
    off = (1 - clamp(p, 0, 1)) * 160
    card(im, 70, cy0 + off, 940, ch, T, radius=56)
    d2 = ImageDraw.Draw(im)
    qc = T["accent"] if T["accent"] != INK else ORANGE
    xb = 130
    if LAYOUT["quote"] == 0:
        d2.text((120, cy0 + off + 20), "“", font=font(260), fill=T["accent"], anchor="la")
    elif LAYOUT["quote"] == 1:
        d2.rounded_rectangle([105, cy0 + off + 70, 121, cy0 + off + ch - 70], radius=8, fill=qc)
        xb = 160
    else:
        d2.ellipse([100, cy0 + off - 10, 220, cy0 + off + 110], fill=qc)
        d2.text((160, cy0 + off + 70), "“", font=font(150), fill=(255, 255, 255), anchor="mm")
    for i, ln in enumerate(lines):
        pp = e_out((lt - 0.2 - 0.09 * i) / 0.45)
        if pp <= 0:
            continue
        f = font(size)
        space = f.getlength(" ")
        x = xb - (1 - pp) * 80
        y = cy0 + off + 230 + i * lh
        for w in ln.split():
            wl = f.getlength(w)
            if accent_match(w, sc.get("accent")):
                d2.rounded_rectangle([x - 14, y - size * 0.6, x + wl + 14, y + size * 0.6],
                                     radius=int(size * 0.28), fill=T["pill"])
                d2.text((x, y), w, font=f, fill=T["pill_fg"], anchor="lm")
            else:
                d2.text((x, y), w, font=f, fill=T["cardfg"], anchor="lm")
            x += wl + space
    icon = icon_for(sc.get("headline", "") + " " + sc.get("voice", ""))
    tp = e_back((lt - 0.5) / 0.5)
    if tp > 0:
        icon_tile(im, icon, 880, cy0 + off + ch - 20, 150, T["accent"] if T["accent"] != INK else ORANGE,
                  T["accent2"], scale=clamp(tp, 0, 1.05))


def parse_value(v):
    m = re.search(r"\d[\d,]*\.?\d*", v)
    if not m:
        return None
    return v[:m.start()], m.group(0), v[m.end():]


def scene_stat(im, d, sc, T, lt, dur):
    kicker(im, d, sc.get("kicker", DEFAULT_KICKER["stat"]), T, lt, 250)
    value = str(sc.get("value", "")).strip()
    pv = parse_value(value)
    p = e_out((lt - 0.1) / 1.2)
    pct = 0.78
    if pv:
        pre, raw, suf = pv
        target = float(raw.replace(",", ""))
        decimals = len(raw.split(".")[1]) if "." in raw else 0
        cur = target * p
        num = f"{cur:,.{decimals}f}" if "," in raw else f"{cur:.{decimals}f}"
        shown = pre + num + suf
        if "%" in suf and target <= 100:
            pct = target / 100.0
    else:
        shown = value
    st = LAYOUT["stat"]
    c0 = T["accent"] if T["accent"] != INK else ORANGE
    cx, cy = W / 2, 700
    if st == 0:
        R, wd = 300, 40
        cx, cy = W / 2, 700
        S = 2
        box = (R + wd) * 2 + 20
        ring = Image.new("RGBA", (box * S, box * S), (0, 0, 0, 0))
        rd = ImageDraw.Draw(ring)
        bb = [10 * S, 10 * S, (box - 10) * S, (box - 10) * S]
        track = mix(T["bg0"], T["fg"], 0.16)
        rd.ellipse(bb, outline=track + (255,), width=wd * S)
        sweep = 360 * pct * p
        if sweep > 1:
            rd.arc(bb, -90, -90 + sweep, fill=T["accent"] + (255,), width=wd * S)
            a = math.radians(-90 + sweep)
            rr = (box / 2 - 10 - wd / 2) * S
            ex, ey = box * S / 2 + rr * math.cos(a), box * S / 2 + rr * math.sin(a)
            rd.ellipse([ex - wd * S / 2, ey - wd * S / 2, ex + wd * S / 2, ey + wd * S / 2],
                       fill=T["accent"] + (255,))
        ring = ring.resize((box, box), Image.LANCZOS)
        im.paste(ring, (int(cx - box / 2), int(cy - box / 2)), ring)
    elif st == 1:
        cy = 700
        bw, bh = 800, 56
        bx = W / 2 - bw / 2
        by = 930
        d.rounded_rectangle([bx, by, bx + bw, by + bh], radius=bh // 2, fill=mix(T["bg0"], T["fg"], 0.16))
        fw = max(bh, bw * pct * p)
        d.rounded_rectangle([bx, by, bx + fw, by + bh], radius=bh // 2, fill=c0)
        d.ellipse([bx + fw - bh + 8, by + 8, bx + fw - 8, by + bh - 8], fill=(255, 255, 255))
    else:
        rr = 310 * (0.9 + 0.1 * e_out((lt - 0.05) / 0.6))
        for k, (gr, ga) in enumerate(((rr + 70, 0.10), (rr + 36, 0.18))):
            d.ellipse([cx - gr, cy - gr, cx + gr, cy + gr], fill=mix(T["bg0"], c0, ga))
        d.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], fill=c0)
    size = 230
    while font(size).getlength(value) > 470 and size > 70:
        size -= 8
    pop = e_back((lt - 0.05) / 0.5)
    d.text((cx, cy - 4), shown, font=font(size * clamp(0.6 + 0.4 * pop, 0.6, 1.06)),
           fill=(255, 255, 255) if st == 2 else T["fg"], anchor="mm")
    ls, llines = fit_text(sc.get("label", ""), 900, 2, [76, 68, 60, 52])
    for i, ln in enumerate(llines):
        a = e_out((lt - 0.5 - 0.1 * i) / 0.4)
        if a > 0:
            d.text((W / 2, 1100 + i * ls * 1.25 + (1 - a) * 30), ln, font=font(ls),
                   fill=mix(T["bg0"], T["fg"], a), anchor="mm")


def scene_cards(im, d, sc, T, lt, dur):
    kicker(im, d, sc.get("kicker", DEFAULT_KICKER["cards"]), T, lt, 220)
    hs, hl = fit_text(sc.get("heading", ""), 900, 2, [88, 78, 70])
    for i, ln in enumerate(hl):
        a = e_out((lt - 0.05 * i) / 0.45)
        d.text((W / 2, 420 + i * hs * 1.2 + (1 - a) * 40), ln, font=font(hs), fill=T["fg"], anchor="mm")
    ub = e_out((lt - 0.2) / 0.5)
    ybar = 420 + len(hl) * hs * 1.2 - 10
    d.rounded_rectangle([W / 2 - 90 * ub, ybar, W / 2 + 90 * ub, ybar + 12], radius=6, fill=T["accent"])
    items = [str(x) for x in sc.get("items", [])][:3]
    ch, gap = 190, 24
    y0 = 560 if len(hl) == 1 else 620
    for i, it in enumerate(items):
        p = e_back((lt - 0.25 - 0.22 * i) / 0.55, 1.4)
        if p <= 0.02:
            continue
        y = y0 + i * (ch + gap) + (1 - clamp(p, 0, 1)) * 220
        zz = LAYOUT["cards"] == 1
        cx0 = (60 if i % 2 == 0 else 200) if zz else 80
        cw = 820 if zz else 920
        card(im, cx0, y, cw, ch, T, radius=46)
        c0 = T["accent"] if T["accent"] != INK else ORANGE
        icon_tile(im, icon_for(it), cx0 + 110, y + ch / 2, 120, c0, T["accent2"], scale=clamp(p, 0.3, 1.04), shadow=False)
        s, lines = fit_text(it, cw - 320, 3, [48, 44, 40, 36])
        lh = s * 1.22
        d2 = ImageDraw.Draw(im)
        for j, ln in enumerate(lines):
            d2.text((cx0 + 220, y + ch / 2 - (len(lines) - 1) * lh / 2 + j * lh), ln, font=font(s),
                    fill=T["cardfg"], anchor="lm")


def scene_cta(im, d, sc, T, lt, dur):
    size, lines = fit_text(sc.get("headline", "Follow Oddyssey for more wonders"), 900, 3, [124, 110, 96])
    for i, ln in enumerate(lines):
        p = e_back((lt - 0.1 * i) / 0.5)
        d.text((W / 2, 500 + i * size * 1.2), ln, font=font(size * clamp(0.5 + 0.5 * p, 0.5, 1.1)),
               fill=T["fg"], anchor="mm")
    p = e_back((lt - 0.5) / 0.5)
    pulse = 1 + 0.04 * math.sin(lt * 7)
    bw, bh = 700 * pulse * clamp(p, 0, 1.05), 170 * pulse * clamp(p, 0, 1.05)
    cy = 500 + len(lines) * size * 1.2 + 120
    if p > 0:
        d.rounded_rectangle([W / 2 - bw / 2, cy - bh / 2, W / 2 + bw / 2, cy + bh / 2], radius=60, fill=RED)
        d.text((W / 2, cy), "SUBSCRIBE", font=font(72 * clamp(p, 0.3, 1)), fill=(255, 255, 255), anchor="mm")
    d.text((W / 2, cy + 180), CHANNEL, font=font(52), fill=T["accent"] if T["accent"] != INK else T["fg"],
           anchor="mm")


SCENES = {"hook": scene_hook, "statement": scene_statement, "stat": scene_stat,
          "cards": scene_cards, "cta": scene_cta}


# ------------------------------------------------------------------ design families (poster / terminal)

MONO = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf"
_mf = {}


def mfont(size):
    s = int(size)
    if s not in _mf:
        try:
            _mf[s] = ImageFont.truetype(MONO, s)
        except Exception:  # noqa: BLE001
            _mf[s] = font(s)
    return _mf[s]


def wrap_font(text, f, maxw):
    lines, cur = [], ""
    for w in text.split():
        t = (cur + " " + w).strip()
        if f.getlength(t) <= maxw or not cur:
            cur = t
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def pick_size(text, sizes, maxw, maxlines, maxh, mono=False, lhk=1.18):
    for s in sizes:
        f = mfont(s) if mono else font(s)
        lines = wrap_font(text, f, maxw)
        if len(lines) <= maxlines and len(lines) * s * lhk <= maxh:
            return s, lines
    s = sizes[-1]
    f = mfont(s) if mono else font(s)
    return s, wrap_font(text, f, maxw)[:maxlines]


def _c0(T):
    return T["accent"] if T["accent"] != INK else ORANGE


def poster_panel(im, T, lt, top, bot, slant=90):
    slant = LAYOUT.get("slant", slant)  # tilt of the panel differs per video
    p = e_out(lt / 0.5)
    ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    od = ImageDraw.Draw(ov)
    dx = -W * (1 - p)
    c0 = _c0(T)
    od.polygon([(dx, top), (W + dx, top - slant), (W + dx, bot), (dx, bot + slant)], fill=c0 + ((205,) if GLASS["on"] else (255,)))
    sh = Image.new("L", (W, H), 0)
    ImageDraw.Draw(sh).polygon([(dx, top + 20), (W + dx, top - slant + 20), (W + dx, bot + 28), (dx, bot + slant + 28)], fill=90)
    sh = sh.filter(ImageFilter.GaussianBlur(22))
    im.paste(Image.new("RGB", (W, H), (20, 8, 20)), (0, 0), sh)
    im.paste(ov, (0, 0), ov)
    return c0


def draw_rich_line(d, line, accent, x, y, f, fg, pill, pill_fg, size, mono=False, pad=0.18):
    sp = f.getlength(" ")
    for w in line.split():
        wl = f.getlength(w)
        if accent_match(w, accent):
            pd = size * pad
            d.rounded_rectangle([x - pd, y - size * 0.6, x + wl + pd, y + size * 0.6], radius=int(size * 0.26), fill=pill)
            d.text((x, y), w, font=f, fill=pill_fg, anchor="lm")
        else:
            d.text((x, y), w, font=f, fill=fg, anchor="lm")
        x += wl + sp


def poster_statement(im, d, sc, T, lt, dur):
    top, bot = 360, 1100
    c0 = poster_panel(im, T, lt, top, bot)
    d = ImageDraw.Draw(im)
    d.text((W - 70, top - 70), "”", font=font(520), fill=mix(c0, (255, 255, 255), 0.22), anchor="ra")
    size, lines = pick_size(sc.get("headline", ""), [128, 116, 104, 94, 84, 74], 880, 6, bot - top - 150)
    lh = size * 1.2
    y0 = (top + bot) / 2 - (len(lines) - 1) * lh / 2 + 10
    f = font(size)
    for i, ln in enumerate(lines):
        pp = e_out((lt - 0.25 - 0.09 * i) / 0.45)
        if pp <= 0:
            continue
        draw_rich_line(d, ln, sc.get("accent"), 90 - (1 - pp) * 120, y0 + i * lh, f, (255, 255, 255), (24, 18, 30),
                       (255, 255, 255), size)
    tp = e_back((lt - 0.6) / 0.5)
    if tp > 0:
        icon = icon_for(sc.get("headline", "") + " " + sc.get("voice", ""))
        icon_tile(im, icon, 160, bot + 100, 130, c0, T["accent2"], scale=clamp(tp, 0, 1.05))


def poster_hook(im, d, sc, T, lt, dur):
    kicker(im, d, sc.get("kicker", DEFAULT_KICKER["hook"]), T, lt, 190)
    top, bot = 330, 1060
    c0 = poster_panel(im, T, lt, top, bot)
    d = ImageDraw.Draw(im)
    size, lines = pick_size(sc.get("headline", ""), [176, 160, 144, 128, 112, 98], 900, 4, bot - top - 130, lhk=1.12)
    lh = size * 1.14
    y0 = (top + bot) / 2 - (len(lines) - 1) * lh / 2 + 10
    f = font(size)
    for i, ln in enumerate(lines):
        pp = e_back((lt - 0.2 - 0.1 * i) / 0.5)
        if pp <= 0.02:
            continue
        draw_rich_line(d, ln, sc.get("accent"), 80, y0 + i * lh + (1 - clamp(pp, 0, 1)) * 60, f, (255, 255, 255),
                       (24, 18, 30), (255, 255, 255), size, pad=0.14)
    bp = e_back((lt - 0.7) / 0.5)
    if bp > 0:
        by = 1090 + (1 - clamp(bp, 0, 1)) * 200
        d.rounded_rectangle([60, by, W - 60, by + 120], radius=30, fill=(24, 18, 30))
        icon = icon_for(sc.get("headline", "") + " " + sc.get("_context", ""))
        icon_tile(im, icon, 140, by + 60, 84, c0, T["accent2"], shadow=False)
        d2 = ImageDraw.Draw(im)
        s, ls = fit_text(sc.get("_title") or sc.get("headline", ""), 780, 2, [36, 32, 28])
        for j, ln in enumerate(ls):
            d2.text((215, by + 60 + (j - (len(ls) - 1) / 2) * s * 1.2), ln, font=font(s), fill=(255, 255, 255), anchor="lm")


def poster_cards(im, d, sc, T, lt, dur):
    kicker(im, d, sc.get("kicker", DEFAULT_KICKER["cards"]), T, lt, 190)
    c0 = _c0(T)
    hs, hl = pick_size(sc.get("heading", ""), [100, 90, 80], 900, 2, 220)
    for i, ln in enumerate(hl):
        a = e_out((lt - 0.05 * i) / 0.45)
        d.text((80 - (1 - a) * 80, 380 + i * hs * 1.15), ln, font=font(hs), fill=T["fg"], anchor="lm")
    ybar = 380 + len(hl) * hs * 1.15 - 20
    d.rounded_rectangle([80, ybar, 80 + 220 * e_out((lt - 0.2) / 0.5), ybar + 14], radius=7, fill=(255, 255, 255) if T["accent"] == INK else c0)
    items = [str(x) for x in sc.get("items", [])][:3]
    y0 = ybar + 60
    rh = 195
    for i, it in enumerate(items):
        p = e_out((lt - 0.3 - 0.22 * i) / 0.5)
        if p <= 0.02:
            continue
        y = y0 + i * rh + (1 - p) * 120
        d.text((70 - (1 - p) * 60, y + rh / 2 - 20), str(i + 1), font=font(160), fill=(255, 255, 255) if T["accent"] == INK else c0, anchor="lm")
        s, lines = pick_size(it, [52, 46, 42, 38], 650, 3, rh - 40)
        for j, ln in enumerate(lines):
            d.text((300, y + rh / 2 - 20 + (j - (len(lines) - 1) / 2) * s * 1.22), ln, font=font(s), fill=T["fg"], anchor="lm")
        d.line([(80, y + rh - 10), (80 + (W - 160) * p, y + rh - 10)], fill=mix(T["bg0"], T["fg"], 0.22), width=3)


def term_window(im, y, h, title):
    x, w = 55, W - 110
    sh = Image.new("L", (W, H), 0)
    ImageDraw.Draw(sh).rounded_rectangle([x, y + 24, x + w, y + h + 24], radius=36, fill=140)
    sh = sh.filter(ImageFilter.GaussianBlur(26))
    im.paste(Image.new("RGB", (W, H), (10, 6, 16)), (0, 0), sh)
    if GLASS["on"]:
        glass_panel(im, x, y, w, h, 36, tint=(8, 20, 50), amt=0.55)
        d = ImageDraw.Draw(im)
    else:
        d = ImageDraw.Draw(im)
        d.rounded_rectangle([x, y, x + w, y + h], radius=36, fill=(17, 16, 28), outline=(70, 66, 96), width=3)
        d.rounded_rectangle([x, y, x + w, y + 84], radius=36, fill=(30, 28, 46))
        d.rectangle([x, y + 50, x + w, y + 84], fill=(30, 28, 46))
    for k, col in enumerate(((255, 95, 86), (255, 189, 46), (39, 201, 63))):
        d.ellipse([x + 36 + k * 46, y + 28, x + 62 + k * 46, y + 54], fill=col)
    d.text((x + w / 2, y + 42), title, font=mfont(28), fill=(150, 146, 176), anchor="mm")
    return d


def term_type(d, rows, x0, y0, lh, size, nchars, accent, T, lt):
    """rows: list of (text, color, is_headline). Types characters progressively."""
    left = nchars
    c0 = _c0(T)
    y = y0
    last = (x0, y0)
    adv = mfont(size).getlength("M")
    for text, col, rich in rows:
        rs = size if rich else min(size, 44)
        f = mfont(rs)
        adv = f.getlength("M")
        n = max(0, min(len(text), left))
        shown = text[:n]
        if rich:
            x = x0
            consumed = 0
            for w in text.split(" "):
                part = shown[consumed:consumed + len(w)]
                if part:
                    colr = c0 if accent_match(w, accent) else col
                    d.text((x, y), part, font=f, fill=colr, anchor="lm")
                x += (len(w) + 1) * adv
                consumed += len(w) + 1
        else:
            d.text((x0, y), shown, font=f, fill=col, anchor="lm")
        last = (x0 + len(shown) * adv, y)
        left -= len(text)
        y += lh if rich else lh * 0.9
        if left < 0:
            break
    if int(lt * 2.4) % 2 == 0:
        d.rectangle([last[0] + 4, last[1] - rs * 0.55, last[0] + 4 + adv * 0.7, last[1] + rs * 0.55], fill=c0)


def term_scene(im, d, sc, T, lt, cmd, rows_text, accent, title, sizes, maxw_chars=26, headline_color=(255, 255, 255)):
    size = sizes[0]
    for s_ in sizes:
        f = mfont(s_)
        adv = f.getlength("M")
        maxc = int(820 / adv)
        lines = []
        for t_ in rows_text:
            lines += [("  " + ln if k else ln) for k, ln in enumerate(wrap_font(t_, f, maxc * adv))]
        if len(lines) <= 8:
            size = s_
            break
    lh = size * 1.55
    h = 84 + 70 + 70 + (len(lines) + 1) * lh + 60
    y = 740 - h / 2
    p = e_back(lt / 0.5, 1.1)
    y += (1 - clamp(p, 0, 1)) * 200
    d = term_window(im, y, h, title)
    rows = [("$ " + cmd, (110, 231, 160), False)] + [(ln, headline_color, True) for ln in lines]
    n = int(max(0, lt - 0.35) * 48)
    term_type(d, rows, 100, y + 84 + 70, lh, size, n, accent, T, lt)


def term_statement(im, d, sc, T, lt, dur):
    kicker(im, d, sc.get("kicker", DEFAULT_KICKER["statement"]), T, lt, 190)
    term_scene(im, d, sc, T, lt, "cat insight.txt", [sc.get("headline", "")], sc.get("accent"), "insight.txt",
               [64, 58, 52, 46, 42])


def term_hook(im, d, sc, T, lt, dur):
    kicker(im, d, sc.get("kicker", DEFAULT_KICKER["hook"]), T, lt, 190)
    term_scene(im, d, sc, T, lt, "explore oddity --now", [sc.get("headline", "")], sc.get("accent"), "news.sh",
               [76, 68, 60, 54, 48])


def term_cards(im, d, sc, T, lt, dur):
    kicker(im, d, sc.get("kicker", DEFAULT_KICKER["cards"]), T, lt, 190)
    items = [f"[{i + 1}] {x}" for i, x in enumerate([str(x) for x in sc.get("items", [])][:3])]
    term_scene(im, d, sc, T, lt, "ls " + (sc.get("heading", "key_points").lower().replace(" ", "_")[:22] or "key_points"),
               items, None, "key_points.md", [46, 42, 38, 34])


_FAM = {1: {"hook": poster_hook, "statement": poster_statement, "cards": poster_cards},
        2: {"hook": term_hook, "statement": term_statement, "cards": term_cards}}
_ORIG = dict(SCENES)


def _wrap_scene(kind):
    def f(im, d, sc, T, lt, dur):
        fam = _FAM.get(LAYOUT["family"], {})
        return fam.get(kind, _ORIG[kind])(im, d, sc, T, lt, dur)
    return f


for _k in ("hook", "statement", "cards"):
    SCENES[_k] = _wrap_scene(_k)



# ------------------------------------------------------------------ AI photo backgrounds (Pollinations)

SHOTS = ["extreme close-up macro shot", "wide cinematic establishing shot", "dramatic studio product shot",
         "moody futuristic scene", "aerial view", "low angle hero shot"]
_ai = {}


def fetch_ai_image(prompt, path, seed):
    import urllib.parse
    import urllib.request
    key = os.environ.get("POLLINATIONS_API_KEY", "")
    if not key:
        return False
    url = ("https://gen.pollinations.ai/image/" + urllib.parse.quote(prompt) +
           f"?width=1080&height=1920&nologo=true&seed={seed}&key={key}")
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={"Authorization": "Bearer " + key, "User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=120) as r:
                data = r.read()
            if len(data) < 20000:
                raise RuntimeError("tiny response")
            with open(path, "wb") as f:
                f.write(data)
            Image.open(path).convert("RGB").load()
            return True
        except Exception as e:  # noqa
            print("image fetch failed:", type(e).__name__, str(e)[:80])
            time.sleep(4)
    return False


VISUAL_SUBJECTS = [
    (r"deep.?sea|ocean|anglerfish|jellyfish|shark|whale|underwater", "an eerie deep ocean scene with a rare bioluminescent sea creature"),
    (r"axolotl|regenerat|body|human|cell|organ", "a detailed scientific macro view of living cells and tissue regeneration"),
    (r"planet|space|star|sun|metal rain|astronom", "a dramatic distant planet in deep space with unusual atmospheric clouds"),
    (r"earth|rotation|gravity|orbit", "planet Earth viewed from space with luminous atmospheric edges"),
    (r"animal|creature|species|wildlife|nature", "an extraordinary rare animal in its natural habitat"),
    (r"building|architecture|structure", "an unusual architectural structure in a dramatic natural setting"),
    (r"weather|lightning|storm|aurora|phenomen", "a spectacular rare natural phenomenon in a cinematic landscape"),
    (r"record|extreme|mountain|desert|ice|volcano", "an extreme natural landscape with dramatic scale and atmosphere"),
]


def visual_subject(data):
    """Generic picture subject (no title words) chosen from the story's topic."""
    text = " ".join([data.get("title", "")] + list(data.get("keywords", []))).lower()
    for pat, subj in VISUAL_SUBJECTS:
        if re.search(pat, text):
            return subj
    return "a mysterious natural wonder in a cinematic dark environment"


def attach_images(scenes, data, seed):
    """Generate topic-matched photos; scenes without a photo keep the animated graphic background."""
    if not os.environ.get("POLLINATIONS_API_KEY"):
        print("no image key -> graphic backgrounds")
        return False
    import random
    from concurrent.futures import ThreadPoolExecutor
    rng = random.Random(seed)
    subject = visual_subject(data)
    n = min(4, len(scenes))
    shots = rng.sample(SHOTS, n)
    jobs = []
    for k in range(n):
        # never put the headline/title words in the prompt: image models paint them into the picture
        p = (f"{shots[k]} of {subject}, photorealistic, cinematic lighting, shallow depth of field, "
             "vertical composition, plain screens and surfaces, no text, no letters, no words, no numbers, "
             "no logos, no watermark, no captions")
        jobs.append((p, f"{OUT}/ai_{k}.jpg", seed + k))
    os.makedirs(OUT, exist_ok=True)
    with ThreadPoolExecutor(max_workers=2) as ex:
        res = list(ex.map(lambda j: fetch_ai_image(*j), jobs))
    ok = [k for k in range(n) if res[k]]
    print("ai images ok:", ok)
    if not ok:
        return False
    for i, sc in enumerate(scenes):
        k = i * n // len(scenes)
        if k not in ok:
            k = ok[i % len(ok)]
        sc["_img"] = f"{OUT}/ai_{k}.jpg"
        sc["_pal"] = "dark"
    GLASS["on"] = True
    return True


# ------------------------------------------------------------------ real product photos (Wikimedia Commons, free licences only)

COMMONS_PRODUCTS = ["deep-sea fish", "axolotl", "underwater diving", "earth rotation", "WASP-76b", "unusual buildings", "natural phenomenon", "volcano", "aurora", "jellyfish", "anglerfish", "ocean"]
COMMONS_UA = {"User-Agent": "OddysseyBot/1.0 (https://github.com/kahe1374/yt-agent; wonder video background)"}


def commons_license_ok(meta):
    """Only CC0 / public domain / CC BY / CC BY-SA (no NC, no ND)."""
    name = ((meta.get("LicenseShortName") or {}).get("value") or "").lower().strip()
    if not name or re.search(r"\b(nc|nd)\b", name.replace("-", " ")):
        return False
    return name.startswith(("cc0", "public domain", "pd", "cc by", "cc-by"))


def commons_queries(data):
    """Product names found in the title/keywords, e.g. 'iPhone 17', 'MacBook Pro' (model number kept when present)."""
    text = " ".join([data.get("title", "")] + list(data.get("keywords", [])) + [data.get("narration", "")[:300]])
    out = []
    for prod in COMMONS_PRODUCTS:
        m = re.search(r"\b" + re.escape(prod) + r"(?:\s+(?:pro max|pro|plus|ultra|max|air|mini|fold|\d+[a-z]*))?", text, re.I)
        if m and m.group(0).lower() not in [q.lower() for q in out]:
            out.append(m.group(0))
    return out[:2]


def commons_search(query):
    """Best matching free-licensed photo for the query or None. The file title must contain the product name."""
    import requests
    r = requests.get("https://commons.wikimedia.org/w/api.php", headers=COMMONS_UA, timeout=30, params={
        "action": "query", "format": "json", "generator": "search", "gsrnamespace": 6, "gsrlimit": 12,
        "gsrsearch": query + " filetype:bitmap", "prop": "imageinfo", "iiprop": "url|size|mime|extmetadata",
        "iiurlwidth": 1600})
    r.raise_for_status()
    pages = (r.json().get("query") or {}).get("pages") or {}
    prod = query.lower().split()[0] if query.lower().split()[0] not in ("apple", "vision", "nintendo", "steam", "tesla") else query.lower()
    best = None
    for pg in sorted(pages.values(), key=lambda x: x.get("index", 99)):
        info = (pg.get("imageinfo") or [{}])[0]
        title = pg.get("title", "").lower()
        if info.get("mime") not in ("image/jpeg", "image/png") or prod not in title:
            continue
        if min(info.get("width", 0), info.get("height", 0)) < 800 or not info.get("thumburl"):
            continue
        meta = info.get("extmetadata") or {}
        if not commons_license_ok(meta):
            continue
        artist = re.sub(r"<[^>]+>", "", (meta.get("Artist") or {}).get("value") or "Unknown author").strip()[:60]
        lic = (meta.get("LicenseShortName") or {}).get("value", "")
        best = {"url": info["thumburl"], "page": info.get("descriptionurl", ""),
                "credit": f"{pg.get('title', '').replace('File:', '')[:70]} by {artist} ({lic}), Wikimedia Commons {info.get('descriptionurl', '')}"}
        break
    return best


def attach_commons(scenes, data):
    """Put a real product photo behind the hook and one middle scene. Silent no-op when nothing matches / offline."""
    if os.environ.get("USE_COMMONS", "1") == "0":
        return False
    try:
        import requests
        found = []
        for q in commons_queries(data):
            hit = commons_search(q)
            if hit:
                found.append(hit)
        if not found:
            print("commons: no matching free photo")
            return False
        os.makedirs(OUT, exist_ok=True)
        credits, paths = [], []
        for k, hit in enumerate(found):
            img = requests.get(hit["url"], headers=COMMONS_UA, timeout=60).content
            path = f"{OUT}/commons_{k}.jpg"
            with open(path, "wb") as f:
                f.write(img)
            Image.open(path).convert("RGB").save(path, quality=92)
            paths.append(path)
            credits.append(hit["credit"])
        targets = [0] + ([len(scenes) // 2] if len(scenes) > 3 else [])
        for j, i in enumerate(targets):
            scenes[i]["_img"] = paths[j % len(paths)]
            scenes[i]["_pal"] = "dark"
        with open(f"{OUT}/credits.json", "w", encoding="utf-8") as f:
            json.dump(credits, f, ensure_ascii=False)
        GLASS["on"] = True
        print("commons photos:", credits)
        return True
    except Exception as e:  # noqa: BLE001
        print("commons skipped:", type(e).__name__, str(e)[:120])
        return False


def photo_bg(sc, lt, dur):
    path = sc["_img"]
    if path not in _ai:
        im = Image.open(path).convert("RGB")
        sc_ = max(W * 1.25 / im.size[0], H * 1.25 / im.size[1])
        from PIL import ImageEnhance
        im = ImageEnhance.Color(ImageEnhance.Contrast(ImageEnhance.Brightness(im).enhance(1.12)).enhance(1.12)).enhance(1.25)
        _ai[path] = im.resize((int(im.size[0] * sc_), int(im.size[1] * sc_)), Image.LANCZOS)
    big = _ai[path]
    p = clamp(lt / max(dur, 0.1))
    z = 1.0 - 0.14 * e_out(p) if sc["_seed"] % 2 else 0.86 + 0.14 * e_out(p)
    cw, ch = W * 1.25 * z, H * 1.25 * z
    cw, ch = min(cw, big.size[0]), min(ch, big.size[1])
    ox = (big.size[0] - cw) / 2 + (sc["_seed"] % 3 - 1) * 40 * p
    oy = (big.size[1] - ch) / 2
    im = big.crop((int(ox), int(oy), int(ox + cw), int(oy + ch))).resize((W, H), Image.BILINEAR)
    if "shade" not in _ai:
        sh = Image.new("L", (W, H))
        dd = ImageDraw.Draw(sh)
        for y in range(H):
            v = 0.22 + 0.30 * (y / H) ** 1.8 + 0.08 * math.exp(-((y - CAP_CY) / 260.0) ** 2)
            dd.line([(0, y), (W, y)], fill=int(255 * min(v, 0.85)))
        _ai["shade"] = sh
    im = Image.composite(Image.new("RGB", (W, H), (4, 8, 22)), im, _ai["shade"])
    return im


def render_scene(sc, lt, dur, t_abs):
    th = sc["_pal"]
    # each scene's background moves at its own speed, so motion differs between scenes and videos
    speed = 0.55 + 0.12 * (sc["_seed"] % 6)
    im = photo_bg(sc, lt, dur) if sc.get("_img") else background(th, sc["_style"], t_abs * speed, sc["_seed"])
    d = ImageDraw.Draw(im)
    SCENES[sc["type"]](im, d, sc, THEMES[th], lt, dur)
    return im


# ------------------------------------------------------------------ captions & chrome

CAP_CY = 1340  # safe zone: above the Shorts UI (channel handle sits at ~y1440-1520, title below)
CONTENT_MAX = 1250  # scene content must end above the caption pill (CAP_CY - 75)


def draw_chrome(im, t, full, chunks, th):
    d = ImageDraw.Draw(im)
    T = THEMES[th]
    bx = 60
    if LAYOUT["brand"] == 1:
        bx = int(W - 70 - 52 - 18 - font(32).getlength(CHANNEL))
    accent = T["pill"]  # every palette gets its own accent colour for logo, progress bar and highlights
    d.rounded_rectangle([bx, 130, bx + 52, 182], radius=14, fill=accent)
    g = glyph("bolt", 30, (255, 255, 255))
    im.paste(g, (bx + 11, 141), g)
    d.text((bx + 70, 156), CHANNEL, font=font(32), fill=T["sub"], anchor="lm")
    d.rectangle([0, 0, W * clamp(t / full), 10], fill=accent)
    cur = None
    for c in chunks:
        if c["t0"] <= t < c["t1"]:
            cur = c
            break
    if not cur:
        return
    fnt = capfont(66)
    words = [w[0] for w in cur["words"]]
    space = fnt.getlength(" ")
    tw = sum(fnt.getlength(w) for w in words) + space * (len(words) - 1)
    pw, ph = tw + 90, 150
    p = e_back((t - cur["t0"]) / 0.22, 1.2)
    pc = 1 - clamp(p, 0, 1)
    cx, cy = (W - 70) / 2, CAP_CY
    cin = LAYOUT.get("cin", 0)  # caption entrance: 0 rise, 1 drop, 2 appear, 3 slide from right
    if cin == 0:
        cy += pc * 40
    elif cin == 1:
        cy -= pc * 60
    elif cin == 3:
        cx += pc * 160
    cs = LAYOUT["cap"]
    if cs == 0:
        d.rounded_rectangle([cx - pw / 2, cy - ph / 2, cx + pw / 2, cy + ph / 2], radius=44, fill=(6, 14, 34),
                            outline=(40, 90, 150), width=3)
    elif cs == 1:
        d.rounded_rectangle([cx - pw / 2, cy - ph / 2, cx + pw / 2, cy + ph / 2], radius=44, fill=(255, 255, 255))
    x = cx - tw / 2
    for (w, a, b) in cur["words"]:
        wl = fnt.getlength(w)
        if a <= t < b:
            if cs == 4:  # no box: the spoken word gets an accent underline
                d.rectangle([x - 6, cy + 46, x + wl + 6, cy + 60], fill=accent)
            elif cs == 5:  # spoken word shown as a solid accent tag
                d.rectangle([x - 10, cy - 52, x + wl + 10, cy + 52], fill=accent)
            else:
                d.rounded_rectangle([x - 16, cy - 56, x + wl + 16, cy + 56], radius=28, fill=accent if cs != 3 else T["pill"])
        if cs == 3:
            d.text((x, cy + 2), w, font=fnt, fill=(3, 12, 30) if a <= t < b else (255, 255, 255), anchor="lm",
                   stroke_width=0 if a <= t < b else 8, stroke_fill=(3, 10, 28))
        elif cs == 5:
            d.text((x, cy + 2), w, font=fnt, fill=(3, 12, 30) if a <= t < b else (255, 255, 255), anchor="lm",
                   stroke_width=0 if a <= t < b else 7, stroke_fill=(3, 10, 28))
        elif cs in (2, 4):
            d.text((x, cy + 2), w, font=fnt, fill=(255, 255, 255), anchor="lm", stroke_width=9, stroke_fill=(20, 14, 26))
        else:
            d.text((x, cy + 2), w, font=fnt, fill=(255, 255, 255) if cs == 0 or a <= t < b else (28, 22, 32), anchor="lm")
        x += wl + space


# ------------------------------------------------------------------ sound design

SR = 44100


def _reverb(sig, seed, wet_len=1.1, decay=4.2):
    n = int(wet_len * SR)
    rs = np.random.RandomState(seed)
    ir = rs.randn(n) * np.exp(-np.arange(n) / SR * decay)
    ir[: int(0.012 * SR)] *= np.linspace(0, 1, int(0.012 * SR))
    size = 1
    while size < len(sig) + n:
        size *= 2
    out = np.fft.irfft(np.fft.rfft(sig, size) * np.fft.rfft(ir, size), size)[: len(sig)]
    return out / (np.max(np.abs(out)) + 1e-9) * (np.max(np.abs(sig)) + 1e-9)


def synth_music(length, seed):
    """Stereo lo-fi/electronic bed: pad + pluck arp (reverb), bass, kick, hats, kick-pump."""
    import random
    rng = random.Random(seed)
    style = rng.choice([0, 1, 2, 3, 4])  # 0 lofi beat, 1 ambient, 2 soft bells, 3 dreamy, 4 gentle pulse
    bpm = rng.choice([60, 66, 72, 78, 84, 90, 96]) if style in (1, 3) else rng.choice([76, 80, 84, 88, 92, 96, 100, 104, 108, 116, 120])
    kg = [0.5, 0.0, 0.3, 0.0, 0.4][style]
    hat_on = style in (0, 4)
    bass_g = [1.0, 0.45, 0.7, 0.45, 0.8][style]
    bell = style in (2, 3)
    print("music style:", style, "bpm", bpm)
    beat = 60.0 / bpm
    bar = beat * 4
    progs = [
        [[57, 60, 64, 67], [53, 57, 60, 64], [60, 64, 67, 71], [55, 59, 62, 67]],
        [[60, 64, 67, 72], [55, 59, 62, 67], [57, 60, 64, 69], [53, 57, 60, 65]],
        [[62, 65, 69, 72], [58, 62, 65, 70], [53, 57, 60, 65], [60, 64, 67, 72]],
        [[52, 55, 59, 62], [48, 52, 55, 59], [55, 59, 62, 66], [50, 54, 57, 62]],
    ]
    progs += [
        [[57, 60, 64, 69], [55, 59, 62, 67], [53, 57, 60, 65], [55, 59, 62, 67]],
        [[64, 67, 71, 74], [60, 64, 67, 71], [57, 60, 64, 67], [59, 62, 66, 69]],
        [[60, 63, 67, 70], [56, 60, 63, 67], [58, 62, 65, 70], [55, 58, 62, 65]],
        [[65, 69, 72, 76], [62, 65, 69, 72], [60, 64, 67, 72], [58, 62, 65, 69]],
    ]
    shift = rng.randint(-8, 8)  # wider key range so beds differ between videos
    prog = [[n + shift for n in ch] for ch in rng.choice(progs)]
    arp_style = rng.randint(0, 2)
    hat_step = rng.choice([1, 1, 2])
    pluck_mul = rng.choice([1.0, 1.0, 0.5])
    wave2 = rng.choice([0.15, 0.35, 0.6])
    N = int(length * SR) + SR
    pad = np.zeros((N, 2))
    pluck = np.zeros((N, 2))
    dry = np.zeros((N, 2))
    kicks = []

    def add(buf, sig, t, pan=0.5):
        i = int(t * SR)
        if i >= N:
            return
        j = min(N, i + len(sig))
        s = sig[: j - i]
        buf[i:j, 0] += s * (1 - pan) * 1.4
        buf[i:j, 1] += s * pan * 1.4

    def f(m):
        return 440.0 * 2 ** ((m - 69) / 12.0)

    nbars = int(length / bar) + 2
    for b in range(nbars):
        t0 = b * bar
        chord = prog[b % 4]
        n = int(bar * SR)
        tt = np.arange(n) / SR
        env = np.minimum(1, tt / 0.4) * np.clip((bar - tt) / 0.35, 0, 1)
        for ch_i in (0, 1):
            sig = np.zeros(n)
            for m in chord:
                fr = f(m) * (1.0045 if ch_i == 0 else 0.9955)
                sig += np.sin(2 * np.pi * fr * tt) + wave2 * np.sin(2 * np.pi * 2 * fr * tt) \
                    + 0.15 * np.sin(2 * np.pi * 3 * fr * tt)
            i = int(t0 * SR)
            if i < N:
                j = min(N, i + n)
                pad[i:j, ch_i] += (sig * env * 0.05)[: j - i]
        root = f(chord[0] - 24)
        for k, (pos, amp) in enumerate(((0, 0.26), (1.5, 0.14), (2.5, 0.2), (3.25, 0.12))):
            nn = int(beat * 1.3 * SR)
            tb = np.arange(nn) / SR
            bass = (np.sin(2 * np.pi * root * tb) + 0.2 * np.sin(2 * np.pi * 2 * root * tb)) \
                * np.exp(-tb * 3.2) * amp
            add(dry, bass * bass_g, t0 + pos * beat, 0.5)
        for pos in ((0, 1, 2, 3) if kg > 0 and style != 2 else ((0, 2) if kg > 0 else ())):
            tk = np.arange(int(0.3 * SR)) / SR
            phase = 2 * np.pi * np.cumsum(48 + 100 * np.exp(-tk * 30)) / SR
            add(dry, np.sin(phase) * np.exp(-tk * 9) * (0.34 if pos % 2 == 0 else 0.2) * kg * 2, t0 + pos * beat, 0.5)
            kicks.append(t0 + pos * beat)
        noise = np.random.RandomState(b).randn(int(0.05 * SR))
        hat = np.diff(noise, prepend=0) * np.exp(-np.arange(len(noise)) / SR * 110) * 0.6
        for pos in (range(1, 8, 2 if hat_step == 1 else 1) if hat_on else ()):
            add(dry, hat * 0.04, t0 + pos * beat / 2, 0.55)
        arps = [[0, 1, 2, 3, 2, 1, 3, 2], [0, 2, 1, 3, 0, 2, 3, 1], [3, 2, 1, 0, 1, 2, 3, 2]]
        arp = [chord[j] for j in arps[arp_style]]
        for k in range(8):
            if style == 1 and k % 2:
                continue
            tp = np.arange(int(0.9 * SR)) / SR
            fr = f(arp[k] + (24 if pluck_mul == 1.0 and style != 1 else 12))
            if bell:
                pl = np.sin(2 * np.pi * fr * tp + 1.6 * np.sin(2 * np.pi * 3.5 * fr * tp) * np.exp(-tp * 7)) * np.exp(-tp * 3.2)
            else:
                pl = (np.sin(2 * np.pi * fr * tp) + 0.3 * np.sin(2 * np.pi * 2 * fr * tp)) * np.exp(-tp * 6.5)
            add(pluck, pl * 0.06, t0 + k * beat / 2, 0.3 if k % 2 else 0.7)
    pump = np.ones(N)
    for kt in kicks[::2]:
        i = int(kt * SR)
        seg = min(N - i, int(0.3 * SR))
        if seg > 0:
            pump[i:i + seg] *= 1 - (0.45 if kg > 0 else 0.0) * np.exp(-np.arange(seg) / SR * 9)
    pad *= pump[:, None]
    bus = pad + pluck
    wet = np.stack([_reverb(bus[:, 0], 11), _reverb(bus[:, 1], 23)], axis=1)
    out = dry + pad + pluck + wet * 0.55
    out = out[: int(length * SR)]
    fade = np.ones(len(out))
    fi, fo = int(1.2 * SR), int(2.0 * SR)
    fade[:fi] = np.linspace(0, 1, fi)
    fade[-fo:] = np.linspace(1, 0, fo)
    out *= fade[:, None]
    return out / (np.max(np.abs(out)) + 1e-9)


def shift_pitch(sig, ratio):
    n = int(len(sig) / ratio)
    return np.interp(np.linspace(0, len(sig) - 1, n), np.arange(len(sig)), sig)


def sfx_whoosh(dur=0.6):
    n = int(dur * SR)
    x = np.random.RandomState(7).randn(n)
    y = np.zeros(n)
    p1 = p2 = 0.0
    for i in range(n):
        a = 0.004 + 0.07 * math.sin(math.pi * i / n) ** 2
        p1 += a * (x[i] - p1)
        p2 += a * (p1 - p2)
        y[i] = p2
    y = y * np.sin(np.pi * np.arange(n) / n) ** 2
    return y / (np.max(np.abs(y)) + 1e-9) * 0.5


def sfx_pop():
    n = int(0.12 * SR)
    t = np.arange(n) / SR
    return np.sin(2 * np.pi * (420 + 900 * t) * t) * np.exp(-t * 38) * 0.55


def sfx_thump():
    n = int(0.7 * SR)
    t = np.arange(n) / SR
    ph = 2 * np.pi * np.cumsum(38 + 80 * np.exp(-t * 14)) / SR
    return np.sin(ph) * np.exp(-t * 5.5) * 0.9


def sfx_rise():
    n = int(1.0 * SR)
    t = np.arange(n) / SR
    ph = 2 * np.pi * np.cumsum(300 + 700 * (t / 1.0) ** 2) / SR
    return np.sin(ph) * (t / 1.0) ** 1.5 * 0.35


def sfx_ding(freqs=(1318.5,), gap=0.0):
    n = int(1.0 * SR)
    out = np.zeros(n)
    for k, fr in enumerate(freqs):
        s = int(k * gap * SR)
        t = np.arange(n - s) / SR
        out[s:] += (np.sin(2 * np.pi * fr * t) + 0.25 * np.sin(2 * np.pi * 2 * fr * t)) * np.exp(-t * 4.5) * 0.4
    return out


def sfx_tick():
    n = int(0.04 * SR)
    t = np.arange(n) / SR
    return np.sin(2 * np.pi * 1900 * t) * np.exp(-t * 130) * 0.5


def decode_voice(path):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, dtype=np.float32).astype(np.float64)


def smooth(x, sec):
    n = max(1, int(sec * SR))
    c = np.cumsum(np.insert(x, 0, 0.0))
    y = (c[n:] - c[:-n]) / n
    return np.concatenate([y, np.full(len(x) - len(y), y[-1] if len(y) else 0.0)])


def build_audio_mix(voice_path, full, events, seed, out_path):
    voice = decode_voice(voice_path)
    N = int((full + 0.5) * SR)
    v = np.zeros(N)
    v[: min(N, len(voice))] = voice[:N]
    v = v / (np.max(np.abs(v)) or 1.0) * 0.85
    mix_ = np.stack([v, v], axis=1)

    if os.environ.get("MUSIC", "1") != "0":
        music = synth_music(N / SR, seed)
        if len(music) < N:
            music = np.pad(music, ((0, N - len(music)), (0, 0)))
        music = music[:N]
        mono_env = smooth(np.abs(v), 0.08)
        ref = np.percentile(mono_env, 95) or 1.0
        duck = 1.0 - 0.7 * smooth(np.clip(mono_env / ref, 0, 1), 0.3)
        mix_ += music[:N] * (duck * 0.19)[:, None]

    import random as _r
    sr_ = _r.Random(seed + 5)
    pr = lambda: sr_.choice([0.8, 0.9, 1.0, 1.12, 1.25, 1.4])
    lib = {"whoosh": (shift_pitch(sfx_whoosh(sr_.choice([0.45, 0.6, 0.8])), pr()), 0.45),
           "pop": (shift_pitch(sfx_pop(), pr()), 0.45), "thump": (shift_pitch(sfx_thump(), sr_.choice([0.85, 1.0, 1.2])), 0.45),
           "rise": (shift_pitch(sfx_rise(), sr_.choice([0.85, 1.0, 1.2])), 0.45),
           "ding": (shift_pitch(sfx_ding(), pr()), 0.45),
           "chime": (shift_pitch(sfx_ding((1046.5, 1318.5, 1568.0), 0.09), pr()), 0.45),
           "tick": (shift_pitch(sfx_tick(), sr_.choice([0.7, 1.0, 1.4])), 0.12)}
    for kind, t in events:
        s, g = lib[kind]
        i = int(max(0.0, t) * SR)
        j = min(N, i + len(s))
        if i < N:
            mix_[i:j, :] += (s[: j - i] * g)[:, None]

    pk = np.max(np.abs(mix_))
    if pk > 0.9:
        mix_ *= 0.9 / pk
    pcm = (np.clip(mix_, -1, 1) * 32767).astype("<i2")
    with wave.open(out_path, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())


# ------------------------------------------------------------------ script -> scenes

def fallback_scenes(data):
    sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+", data["narration"].strip()) if s.strip()]
    scenes = []
    for i, s in enumerate(sents):
        short = " ".join(s.split()[:9]) + ("..." if len(s.split()) > 9 else "")
        if i == 0:
            scenes.append({"type": "hook", "headline": data.get("title", short)[:60], "voice": s})
        elif i == len(sents) - 1:
            scenes.append({"type": "cta", "headline": "Follow Oddyssey for more wonders", "voice": s})
        else:
            m = re.search(r"[$€£]?\d[\d,\.]*\s?(%|percent|million|billion|GB|TB|inch|days|hours)?", s)
            if m and len(m.group(0).strip()) >= 2 and i % 2 == 0:
                scenes.append({"type": "stat", "value": m.group(0).strip(), "label": short, "voice": s})
            else:
                scenes.append({"type": "statement", "headline": short, "voice": s})
    return scenes


def prepare_scenes(data):
    import datetime
    import random
    scenes = data.get("scenes")
    ok = (isinstance(scenes, list) and len(scenes) >= 3
          and all(isinstance(s, dict) and s.get("voice") and s.get("type") in SCENES for s in scenes))
    if not ok:
        scenes = fallback_scenes(data)
    seed = int(datetime.datetime.now().timestamp()) % 1000003
    rng = random.Random(seed)
    names = list(THEMES)
    rng.shuffle(names)
    prefer = {"hook": names[0], "stat": names[1], "cards": names[2], "cta": names[1]}
    HUE["deg"] = rng.choice([0, 0, 0, 340, 20, 280, 60, 150, 200])
    print("hue shift:", HUE["deg"])
    LAYOUT.update(cap=rng.randint(0, 5), trans=rng.randint(0, 4), cin=rng.randint(0, 3), hook=0, cards=0,
                  card=rng.randint(0, 15), news=rng.randint(0, 2), stat=rng.randint(0, 2), quote=rng.randint(0, 2),
                  align=rng.randint(0, 1), kick=rng.randint(0, 2), brand=rng.randint(0, 1), family=rng.choice([0, 1, 2]))
    # per-video motion: easing strength, bounce amount and the tilt of poster panels
    MOTION.update(pow=rng.choice([2, 3, 4]), back_k=rng.choice([0.9, 1.9, 3.0]))
    LAYOUT["slant"] = rng.choice([-110, 40, 90, 160])
    print("motion:", MOTION, "slant:", LAYOUT["slant"])
    import glob
    fancy = [p for p in sorted(glob.glob("fonts/*.ttf") + glob.glob("fonts/*.otf")) if os.path.getsize(p) > 5000]
    CAP_FONT["path"] = rng.choice(fancy) if fancy else None
    print("caption font:", CAP_FONT["path"])
    global FONT_PATH
    cands = [p for p in ("/usr/share/fonts/opentype/inter/Inter-ExtraBold.otf", "/usr/share/fonts/opentype/inter/Inter-Black.otf",
                         "/usr/share/fonts/opentype/inter/InterDisplay-ExtraBold.otf") if os.path.exists(p)]
    if cands:
        FONT_PATH = rng.choice(cands)
        _fonts.clear()
    print("layout:", LAYOUT, os.path.basename(FONT_PATH))
    ctx = " ".join(s.get("voice", "") for s in scenes) + " " + " ".join(data.get("keywords", []))
    # every scene gets a different palette and background style; cycle through shuffled lists
    # so one video shows as many looks as possible (no repeats until the list runs out)
    pal_cycle = list(THEMES)
    rng.shuffle(pal_cycle)
    decor_cycle = list(DECORS)
    rng.shuffle(decor_cycle)
    prev_th = None
    for i, s in enumerate(scenes):
        th = pal_cycle[i % len(pal_cycle)]
        if th == prev_th:
            th = pal_cycle[(i + 1) % len(pal_cycle)]
        decor = decor_cycle[i % len(decor_cycle)]
        s["_pal"], s["_style"], s["_seed"] = th, decor, rng.randint(0, 9)
        s["_title"] = data.get("title", "")
        s["_context"] = ctx
        prev_th = th
    got_ai = attach_images(scenes, data, seed)
    got_real = attach_commons(scenes, data)
    if got_ai or got_real:
        HUE["deg"] = 0
    return scenes


def main():
    with open(f"{OUT}/script.json", encoding="utf-8") as f:
        data = json.load(f)
    audio = f"{OUT}/narration.mp3"
    total = audio_duration(audio)
    full = total + END_CARD

    scenes = prepare_scenes(data)
    tokens_per_scene = [s["voice"].split() for s in scenes]
    tokens = [t for ts in tokens_per_scene for t in ts]

    t_s, t_e = speech_span(audio, total)
    words = build_words(tokens, t_s, t_e)

    # scene boundaries from word timing
    bounds, k = [], 0
    for i, ts in enumerate(tokens_per_scene):
        start = 0.0 if i == 0 else words[k][1]
        k += len(ts)
        bounds.append(start)
    bounds.append(full)
    for i, s in enumerate(scenes):
        s["_t0"], s["_t1"] = bounds[i], bounds[i + 1]
    scenes[-1]["_t1"] = full

    # caption chunks (global)
    cap_font = capfont(66)
    raw_chunks = make_chunks(words, cap_font)
    chunks = []
    for ci, ch in enumerate(raw_chunks):
        t0 = ch[0][1] if ci > 0 else 0.0
        t1 = raw_chunks[ci + 1][0][1] if ci + 1 < len(raw_chunks) else total
        chunks.append({"words": ch, "t0": t0, "t1": t1, "next": {}})

    def scene_index(t):
        for i, s in enumerate(scenes):
            if t < s["_t1"]:
                return i
        return len(scenes) - 1

    def frame(t):
        i = scene_index(t)
        s = scenes[i]
        lt = t - s["_t0"]
        dur = s["_t1"] - s["_t0"]
        cur = render_scene(s, lt, dur, t)
        th = s["_pal"]
        if i + 1 < len(scenes) and s["_t1"] - t < TR:
            p = e_out(1 - (s["_t1"] - t) / TR)
            n = scenes[i + 1]
            nxt = render_scene(n, 0.0, n["_t1"] - n["_t0"], t)
            tr = LAYOUT["trans"]
            if tr == 0:
                canvas = Image.new("RGB", (W, H))
                canvas.paste(cur, (int(-W * 0.35 * p), 0))
                canvas.paste(nxt, (int(W * (1 - p)), 0))
            elif tr == 3:
                canvas = Image.new("RGB", (W, H))
                canvas.paste(cur, (int(W * 0.35 * p), 0))
                canvas.paste(nxt, (int(-W * (1 - p)), 0))
            elif tr == 1:
                canvas = Image.new("RGB", (W, H))
                canvas.paste(cur, (0, int(-H * 0.3 * p)))
                canvas.paste(nxt, (0, int(H * (1 - p))))
            elif tr == 4:
                # wipe: the next scene is revealed from the left
                canvas = cur.copy()
                canvas.paste(nxt.crop((0, 0, max(1, int(W * p)), H)), (0, 0))
            else:
                sc_ = 1.0 + 0.18 * (1 - p)
                z = nxt.resize((int(W * sc_), int(H * sc_)), Image.BILINEAR)
                z = z.crop(((z.size[0] - W) // 2, (z.size[1] - H) // 2, (z.size[0] - W) // 2 + W, (z.size[1] - H) // 2 + H))
                canvas = Image.blend(cur, z, p)
            cur = canvas
            th = n["_pal"] if p > 0.5 else th
        cur = add_grain(cur)
        draw_chrome(cur, t, full, chunks, th)
        return hue_rotate(cur, HUE["deg"])

    events = []
    for i, s in enumerate(scenes):
        t0 = s["_t0"]
        if i == 0:
            events.append(("thump", 0.05))
        else:
            events.append(("whoosh", t0 - TR - 0.05))
        if s["type"] == "cards":
            for k in range(min(3, len(s.get("items", [])))):
                events.append(("pop", t0 + 0.25 + 0.22 * k + 0.08))
        elif s["type"] == "stat":
            events.append(("rise", t0 + 0.1))
            events.append(("ding", t0 + 1.15))
        elif s["type"] == "cta":
            events.append(("chime", t0 + 0.55))
    for c in chunks:
        events.append(("tick", c["t0"]))
    import datetime
    seed = int(datetime.datetime.now().timestamp() * 7) % 9973
    print("mixing audio...")
    build_audio_mix(audio, full, events, seed, f"{OUT}/mix.wav")

    n_frames = int(full * FPS) + 1
    os.makedirs(OUT, exist_ok=True)
    enc = subprocess.Popen(
        ["ffmpeg", "-y", "-loglevel", "error",
         "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
         "-i", f"{OUT}/mix.wav",
         "-map", "0:v", "-map", "1:a",
         "-c:v", "libx264", "-preset", "fast", "-crf", "16", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-b:a", "160k", "-t", f"{full:.2f}", f"{OUT}/video.mp4"],
        stdin=subprocess.PIPE)
    for fi in range(n_frames):
        enc.stdin.write(frame(fi / FPS).tobytes())
    enc.stdin.close()
    if enc.wait() != 0:
        raise RuntimeError("ffmpeg failed")
    print("done:", f"{OUT}/video.mp4", f"({full:.1f}s, {len(scenes)} scenes)")


if __name__ == "__main__":
    # the motion-graphics renderer is the default; RENDER_STYLE=classic uses the older layouts
    if os.environ.get("RENDER_STYLE", "motion") == "motion":
        import motion
        motion.main()
    else:
        main()
