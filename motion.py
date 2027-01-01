"""Motion-graphics renderer for the daily wonder video.

Reuses video.py for timing, captions, music and sound effects. Visuals are new:
animated gradient backdrops with a slow camera push, drifting stars, drawn hero
illustrations (planet, waves, helix, lightning, towers, pulse), kinetic word
reveals, an animated count-up stat ring, staggered cards and a circular reveal
between scenes.
"""
import datetime
import json
import math
import random
import re
import subprocess

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

import video as V

W, H, FPS = V.W, V.H, V.FPS
END = 2.6        # seconds of end card after narration
TRN = 0.45       # reveal transition length
WHITE = (255, 255, 255)
DARK = (8, 10, 22)
SCENE_TYPES = {"hook", "statement", "stat", "cards", "cta"}

PALETTES = [
    {"top": (8, 12, 40), "bot": (50, 10, 84), "a": (0, 229, 255), "b": (255, 70, 170)},
    {"top": (4, 28, 36), "bot": (8, 84, 74), "a": (120, 255, 170), "b": (255, 214, 80)},
    {"top": (28, 8, 16), "bot": (100, 30, 14), "a": (255, 150, 60), "b": (255, 86, 86)},
    {"top": (8, 10, 32), "bot": (24, 48, 128), "a": (110, 170, 255), "b": (200, 130, 255)},
    {"top": (5, 5, 5), "bot": (22, 24, 20), "a": (190, 255, 40), "b": (255, 255, 255)},
    {"top": (60, 20, 70), "bot": (226, 108, 90), "a": (255, 230, 150), "b": (255, 120, 170)},
    {"top": (10, 10, 20), "bot": (34, 26, 8), "a": (255, 200, 80), "b": (120, 200, 255)},
    {"top": (2, 16, 48), "bot": (2, 70, 96), "a": (80, 255, 230), "b": (255, 80, 200)},
]
BG_STYLES = 4
TRANSITIONS = ["circle", "wipe", "slide", "split"]

# first matching pattern wins; keywords come from the scene text and title
KINDS = [
    ("planet", r"planet|space|star|moon|orbit|galax|\bsun\b|earth|rotat|sky|universe"),
    ("heart", r"heart|beat|pulse|circulat|blood flow"),
    ("lungs", r"lung|breath|oxygen|\bair\b|inhal|exhal|suffoc"),
    ("gauge", r"pressure|depth|metre|meter|dive|diving|scuba|descend|atmosphere|limit"),
    ("cells", r"cell|regenera|tissue|microscop|divid"),
    ("waves", r"ocean|\bsea\b|water|wave|deep|underwater|fish|whale|tide"),
    ("helix", r"body|muscle|brain|human|organ|bone|\bdna\b|gene"),
    ("bolt", r"rain|metal|storm|lightning|electr|volcan|fire|heat"),
    ("building", r"building|city|tower|structure|architect|wall|bridge|village"),
]
_BG = {}


def C(c, a=1.0):
    return (c[0], c[1], c[2], int(255 * V.clamp(a)))


def mix(c1, c2, t):
    return tuple(int(c1[i] * (1 - t) + c2[i] * t) for i in range(3))


def pop(x):
    return V.e_out(V.clamp(x))


# ------------------------------------------------------------------ backdrop

def _grad(p):
    t = np.linspace(0, 1, H).reshape(H, 1, 1)
    col = np.array(p["top"]) * (1 - t) + np.array(p["bot"]) * t
    return Image.fromarray(np.broadcast_to(col, (H, W, 3)).astype(np.uint8).copy())


def base_bg(pi, style=0):
    key = (pi, style)
    if key in _BG:
        return _BG[key]
    p = PALETTES[pi]
    if style == 0:
        img = _grad(p)
        for x, y, r, c, al in ((0.12 * W, 0.22 * H, 560, p["a"], 90), (0.92 * W, 0.78 * H, 640, p["b"], 80)):
            glow = Image.new("L", (W, H), 0)
            ImageDraw.Draw(glow).ellipse([x - r, y - r, x + r, y + r], fill=al)
            glow = glow.filter(ImageFilter.GaussianBlur(180))
            img = Image.composite(Image.new("RGB", (W, H), c), img, glow)
    elif style == 1:
        # flat colour field with one big disc and a bottom band
        img = Image.new("RGB", (W, H), p["top"])
        d = ImageDraw.Draw(img)
        d.ellipse([W * 0.35, -H * 0.05, W * 1.45, W * 1.15], fill=mix(p["top"], p["a"], 0.28))
        d.rectangle([0, H * 0.78, W, H], fill=mix(p["bot"], p["b"], 0.25))
    elif style == 2:
        # diagonal bands
        img = Image.new("RGB", (W, H), p["top"])
        d = ImageDraw.Draw(img)
        for k in range(-H, W + H, 110):
            d.line([(k, 0), (k + H, H)], fill=mix(p["top"], p["bot"], 0.55), width=52)
        d.line([(0, H * 0.5), (W, H * 0.5 - W)], fill=p["a"], width=10)
    else:
        # graph-paper grid over a gradient
        img = _grad(p).convert("RGBA")
        ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(ov)
        for x in range(0, W, 90):
            d.line([(x, 0), (x, H)], fill=(*p["a"], 55), width=2)
        for y in range(0, H, 90):
            d.line([(0, y), (W, y)], fill=(*p["a"], 55), width=2)
        img = Image.alpha_composite(img, ov).convert("RGB")
    _BG[key] = img
    return img


def camera_bg(pi, prog, t, style=0):
    z = 1.0 + 0.07 * V.clamp(prog)
    zw, zh = int(W * z), int(H * z)
    im = base_bg(pi, style).resize((zw, zh), Image.BILINEAR)
    ox, oy = (zw - W) // 2, (zh - H) // 2
    return im.crop((ox, oy, ox + W, oy + H)).convert("RGBA")


def stars(d, seed, t):
    rnd = random.Random(seed)
    for _ in range(70):
        x = rnd.random() * W
        y = (rnd.random() * H - (10 + rnd.random() * 30) * t) % H
        r = 1 + rnd.random() * 2.6
        tw = 0.5 + 0.5 * math.sin(t * 2 + rnd.random() * 6.3)
        d.ellipse([x - r, y - r, x + r, y + r], fill=C(WHITE, 0.25 + 0.55 * tw))


# ------------------------------------------------------------------ hero illustrations

def hero_planet(d, cx, cy, R, t, a, b):
    rx, ry = R * 1.55, R * 0.42
    d.arc([cx - rx, cy - ry, cx + rx, cy + ry], 180, 360, fill=C(b, 0.5), width=5)
    for k in range(int(R), 0, -4):
        f = k / R
        light, dark = mix(a, WHITE, 0.25), mix(a, DARK, 0.75)
        c = mix(light, dark, f)
        off = R * 0.22 * (1 - f)
        d.ellipse([cx - k - off, cy - k - off, cx + k - off, cy + k - off], fill=C(c))
    ang = (t * 90) % 360
    d.arc([cx - R + 10, cy - R + 10, cx + R - 10, cy + R - 10], ang, ang + 50, fill=C(WHITE, 0.55), width=8)
    d.arc([cx - rx, cy - ry, cx + rx, cy + ry], 0, 180, fill=C(b, 0.9), width=5)
    th = t * 1.1
    mx, my = cx + rx * math.cos(th), cy + ry * math.sin(th)
    m = R * 0.13
    d.ellipse([mx - m, my - m, mx + m, my + m], fill=C(b))


def hero_waves(d, cx, cy, R, t, a, b):
    w, h = R * 2.2, R * 1.2
    for layer in range(5):
        amp = h * (0.10 + 0.03 * layer)
        freq = 2 * math.pi / (w * (0.7 + 0.15 * layer))
        ph = t * (1.2 + 0.35 * layer)
        base_y = cy - h * 0.35 + layer * h * 0.18
        pts = [(cx - w / 2 + x, base_y + amp * math.sin(x * freq + ph)) for x in range(0, int(w) + 1, 8)]
        pts += [(cx + w / 2, cy + h), (cx - w / 2, cy + h)]
        d.polygon(pts, fill=C(mix(a, b, layer / 4), 0.35 + 0.12 * layer))


def hero_helix(d, cx, cy, R, t, a, b):
    h = R * 2.0
    top, n, amp = cy - h / 2, 18, R * 0.55
    for i in range(n + 1):
        y = top + h * i / n
        ph = t * 2 + i * 0.45
        x1, x2 = cx + amp * math.sin(ph), cx - amp * math.sin(ph)
        d.line([(x1, y), (x2, y)], fill=C(WHITE, 0.25), width=5)
        depth = 0.5 + 0.5 * math.cos(ph)
        r = 9 + 7 * depth
        d.ellipse([x1 - r, y - r, x1 + r, y + r], fill=C(a, 0.6 + 0.4 * depth))
        d.ellipse([x2 - r, y - r, x2 + r, y + r], fill=C(b, 0.6 + 0.4 * (1 - depth)))


def hero_bolt(d, cx, cy, R, t, a, b):
    rnd = random.Random(int(t * 4))
    h = R * 2.0
    pts = [(cx, cy - h / 2)]
    for k in range(1, 8):
        pts.append((cx + rnd.uniform(-R * 0.5, R * 0.5), cy - h / 2 + h * k / 7))
    d.line(pts, fill=C(a, 0.45), width=34, joint="curve")
    d.line(pts, fill=C(a, 0.95), width=14, joint="curve")
    d.line(pts, fill=C(WHITE, 0.95), width=5, joint="curve")


def hero_pulse(d, cx, cy, R, t, a, b):
    for k in range(3):
        p = (t * 0.6 + k / 3) % 1
        r = R * (0.3 + 0.9 * p)
        d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=C(a, (1 - p) * 0.9), width=8)
    r0 = R * 0.22
    d.ellipse([cx - r0, cy - r0, cx + r0, cy + r0], fill=C(b, 0.95))


def hero_building(d, cx, cy, R, t, a, b):
    rnd = random.Random(7)
    base_y, h = cy + R, R * 2.0
    for i in range(5):
        x = cx - h * 0.5 + i * h * 0.22
        hh = rnd.uniform(0.4, 1.0)
        p = pop((t - 0.1 * i) / 0.8)
        bh = hh * h * 0.9 * p
        bw = h * 0.18
        d.rectangle([x, base_y - bh, x + bw, base_y], fill=C(mix(a, DARK, 0.2 + 0.12 * i), 0.92))
        for wy in range(int(bh // 24)):
            if rnd.random() < 0.5:
                blink = 0.5 + 0.5 * math.sin(t * 3 + i + wy)
                y0 = base_y - bh + 12 + wy * 24
                d.rectangle([x + bw * 0.3, y0, x + bw * 0.7, y0 + 10], fill=C(b, 0.35 + 0.65 * blink))


def hero_heart(d, cx, cy, R, t, a, b):
    ph = (t * 1.2) % 1.0
    s = 1 + 0.12 * math.sin(math.pi * min(ph * 2, 1)) * math.exp(-2 * ph) + 0.04 * math.exp(-60 * (ph - 0.35) ** 2)
    k = R / 17 * s
    pts = []
    for i in range(240):
        q = 2 * math.pi * i / 240
        x = 16 * math.sin(q) ** 3
        y = -(13 * math.cos(q) - 5 * math.cos(2 * q) - 2 * math.cos(3 * q) - math.cos(4 * q))
        pts.append((cx + x * k, cy + y * k))
    glow = [(cx + (x - cx) * 1.12, cy + (y - cy) * 1.12) for x, y in pts]
    d.polygon(glow, fill=C(b, 0.18))
    d.polygon(pts, fill=C(b, 0.95))
    hl = [(cx + (x - cx) * 0.5 - R * 0.18, cy + (y - cy) * 0.5 - R * 0.12) for x, y in pts]
    d.polygon(hl, fill=C(WHITE, 0.25))


def hero_lungs(d, cx, cy, R, t, a, b):
    s = 1 + 0.08 * math.sin(t * 2 * math.pi / 4)
    d.line([(cx, cy - R * 1.05), (cx, cy - R * 0.2)], fill=C(WHITE, 0.6), width=16)
    for dx in (-1, 1):
        d.line([(cx, cy - R * 0.2), (cx + dx * R * 0.35, cy + R * 0.05)], fill=C(WHITE, 0.6), width=10)
    for dx in (-1, 1):
        lx = cx + dx * R * 0.45
        rx, ry = R * 0.38 * s, R * 0.72 * s
        d.ellipse([lx - rx, cy - ry + R * 0.1, lx + rx, cy + ry + R * 0.1], fill=C(mix(a, b, 0.3), 0.9))
        for k in range(4):
            ang = math.radians(-60 + k * 40 + dx * 10)
            ex = lx + rx * 0.7 * math.cos(ang) * dx
            ey = cy + R * 0.1 + ry * 0.7 * math.sin(ang)
            d.line([(lx, cy + R * 0.1), (ex, ey)], fill=C(WHITE, 0.35), width=4)


def hero_gauge(d, cx, cy, R, t, a, b):
    box = [cx - R, cy - R, cx + R, cy + R]
    d.arc(box, 150, 390, fill=C(WHITE, 0.2), width=26)
    v = (math.sin(t * 0.9) + 1) / 2
    end = 150 + 240 * v
    d.arc(box, 150, end, fill=C(b, 0.95), width=26)
    ang = math.radians(end)
    r = R * 0.78
    d.line([(cx, cy), (cx + r * math.cos(ang), cy + r * math.sin(ang))], fill=C(WHITE, 0.95), width=10)
    h = R * 0.14
    d.ellipse([cx - h, cy - h, cx + h, cy + h], fill=C(a, 0.95))


def hero_cells(d, cx, cy, R, t, a, b):
    rnd = random.Random(21)
    spots = [(-0.5, -0.35), (0.35, -0.45), (-0.1, 0.05), (0.55, 0.2), (-0.55, 0.45), (0.1, 0.55)]
    for i, (sx, sy) in enumerate(spots):
        wob = math.sin(t * 1.3 + i * 1.7) * R * 0.04
        x, y = cx + sx * R * 1.2 + wob, cy + sy * R * 1.2 + wob
        r = R * (0.26 + 0.03 * rnd.random())
        d.ellipse([x - r, y - r, x + r, y + r], fill=C(a, 0.45), outline=C(WHITE, 0.7), width=4)
        nr = r * 0.35
        d.ellipse([x - nr, y - nr, x + nr, y + nr], fill=C(b, 0.95))


HEROES = {"planet": hero_planet, "waves": hero_waves, "helix": hero_helix,
          "bolt": hero_bolt, "building": hero_building, "pulse": hero_pulse,
          "heart": hero_heart, "lungs": hero_lungs, "gauge": hero_gauge, "cells": hero_cells}


def pick_kind(text):
    low = text.lower()
    for name, pat in KINDS:
        if re.search(pat, low):
            return name
    return "pulse"


# ------------------------------------------------------------------ text

def wrap(text, f, maxw):
    lines, cur = [], ""
    for w in text.split():
        cand = (cur + " " + w).strip()
        if f.getlength(cand) <= maxw or not cur:
            cur = cand
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def fit(text, maxw, maxlines, sizes):
    for s in sizes:
        f = V.font(s)
        ls = wrap(text, f, maxw)
        if len(ls) <= maxlines:
            return f, ls, s
    f = V.font(sizes[-1])
    return f, wrap(text, f, maxw)[:maxlines], sizes[-1]


def kinetic(d, lines, f, cx, y0, lh, lt, t0, color, stagger=0.07):
    """Each word rises in and fades in, one after another."""
    k = 0
    for li, line in enumerate(lines):
        x = cx - f.getlength(line) / 2
        for w in line.split():
            p = pop((lt - t0 - k * stagger) / 0.5)
            d.text((x, y0 + li * lh + (1 - p) * 46), w, font=f, fill=C(color, p), anchor="ls")
            x += f.getlength(w + " ")
            k += 1


def captions(d, chunks, t, a):
    cur = next((c for c in chunks if c["t0"] <= t < c["t1"]), None)
    if not cur:
        return
    f = V.capfont(60)
    words = [w for w, _, _ in cur["words"]]
    sp = f.getlength(" ")
    tw = sum(f.getlength(w) for w in words) + sp * (len(words) - 1)
    cy = 1640
    d.rounded_rectangle([W / 2 - tw / 2 - 44, cy - 58, W / 2 + tw / 2 + 44, cy + 58], radius=40, fill=(0, 0, 0, 150))
    x = W / 2 - tw / 2
    for w, s0, s1 in cur["words"]:
        on = s0 <= t < s1
        d.text((x, cy), w, font=f, fill=C(a, 1) if on else C(WHITE, 1), anchor="lm")
        x += f.getlength(w) + sp


def chrome(d, t, full, a):
    d.rectangle([0, H - 12, W * V.clamp(t / full), H], fill=C(a))
    d.rounded_rectangle([60, 130, 112, 182], radius=14, fill=C(a))
    d.text((130, 156), V.CHANNEL, font=V.font(32), fill=C(WHITE, 0.85), anchor="lm")


# ------------------------------------------------------------------ scenes

def scene_text(d, s, lt, a, b, big):
    hero = HEROES[s["_kind"]]
    hero(d, W / 2, H * 0.36, 230 if big else 190, lt, a, b)
    f, lines, sz = fit(s.get("headline", ""), 920, 3, [120, 104, 92, 80] if big else [96, 86, 76])
    kinetic(d, lines, f, W / 2, 1010, sz * 1.18, lt, 0.2, WHITE)


def scene_stat(d, s, lt, a, b):
    parsed = V.parse_value(s.get("value", ""))
    pre, num, suf = parsed if parsed else ("", s.get("value", ""), "")
    prog = pop(lt / 1.3)
    shown = num
    try:
        target = float(num.replace(",", ""))
        dec = len(num.split(".")[1]) if "." in num else 0
        val = target * prog
        shown = f"{val:,.{dec}f}" if "," in num else f"{val:.{dec}f}"
    except ValueError:
        pass
    txt = pre + shown + suf
    f = V.font(210 if len(txt) <= 5 else 150 if len(txt) <= 9 else 110)
    cx, cy, R = W / 2, 860, 330
    d.ellipse([cx - R, cy - R, cx + R, cy + R], outline=C(WHITE, 0.12), width=18)
    d.arc([cx - R, cy - R, cx + R, cy + R], -90, -90 + 360 * prog, fill=C(a, 0.95), width=18)
    d.text((cx, cy), txt, font=f, fill=C(WHITE, 1), anchor="mm")
    f2, lines, sz = fit(s.get("label", ""), 900, 3, [64, 56, 50])
    kinetic(d, lines, f2, W / 2, 1290, sz * 1.2, lt, 0.9, WHITE)


def scene_cards(d, s, lt, a, b):
    head = s.get("heading", "") or s.get("kicker", "")
    f, lines, sz = fit(head, 920, 2, [88, 78, 70])
    kinetic(d, lines, f, W / 2, 330, sz * 1.2, lt, 0.0, WHITE)
    for i, it in enumerate([str(x) for x in s.get("items", [])][:3]):
        p = pop((lt - (0.5 + 0.28 * i)) / 0.5)
        y = 560 + i * 330 + (1 - p) * 120
        x0, x1 = 90, W - 90
        d.rounded_rectangle([x0, y, x1, y + 260], radius=40, fill=C(WHITE, 0.08 * p), outline=C(a, 0.8 * p), width=4)
        d.ellipse([x0 + 36, y + 90, x0 + 116, y + 170], fill=C(a, p))
        d.text((x0 + 76, y + 130), str(i + 1), font=V.font(48), fill=C(DARK, p), anchor="mm")
        fi, ls, szi = fit(it, x1 - x0 - 200, 3, [56, 50, 44])
        for li, ln in enumerate(ls):
            d.text((x0 + 150, y + 130 + (li - (len(ls) - 1) / 2) * szi * 1.2), ln, font=fi, fill=C(WHITE, p), anchor="lm")


def scene_cta(d, s, lt, a, b):
    hero_pulse(d, W / 2, 640, 170, lt, a, b)
    f, lines, sz = fit(s.get("headline", ""), 920, 3, [104, 92, 80])
    kinetic(d, lines, f, W / 2, 960, sz * 1.18, lt, 0.2, WHITE)
    p = pop(lt / 0.5)
    pulse = 1 + 0.04 * math.sin(lt * 6)
    bw, bh = 520 * pulse, 130 * pulse
    d.rounded_rectangle([W / 2 - bw / 2, 1280 - bh / 2, W / 2 + bw / 2, 1280 + bh / 2], radius=65, fill=C(a, p))
    d.text((W / 2, 1280), "FOLLOW", font=V.font(64), fill=C(DARK, p), anchor="mm")


def end_card(d, lt, a, b):
    p = pop(lt / 0.6)
    d.text((W / 2, 860), V.CHANNEL, font=V.font(150), fill=C(WHITE, p), anchor="mm")
    d.text((W / 2, 1010), "Follow for more wonders", font=V.font(54), fill=C(a, p), anchor="mm")
    hero_pulse(d, W / 2, 1320, 120, lt, a, b)


def render(s, lt, dur, t):
    pi = s["_pi"]
    a, b = PALETTES[pi]["a"], PALETTES[pi]["b"]
    style = s.get("_bg", 0)
    im = camera_bg(pi, lt / dur if dur else 0.0, t, style)
    ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)
    if style == 0:
        stars(d, s["_seed"], t)
    typ = s["type"]
    if typ == "end":
        end_card(d, lt, a, b)
    elif typ == "stat":
        scene_stat(d, s, lt, a, b)
    elif typ == "cards":
        scene_cards(d, s, lt, a, b)
    elif typ == "cta":
        scene_cta(d, s, lt, a, b)
    else:
        scene_text(d, s, lt, a, b, typ == "hook")
    return Image.alpha_composite(im, ov)


def reveal(cur, nxt, p, mode="circle"):
    m = Image.new("L", (W, H), 0)
    dm = ImageDraw.Draw(m)
    if mode == "wipe":
        dm.rectangle([0, 0, W * p, H], fill=255)
    elif mode == "slide":
        dm.rectangle([0, 0, W, H * p], fill=255)
    elif mode == "split":
        dm.rectangle([0, 0, W * p / 2, H], fill=255)
        dm.rectangle([W - W * p / 2, 0, W, H], fill=255)
    else:
        r = p * math.hypot(W / 2, H / 2)
        dm.ellipse([W / 2 - r, H / 2 - r, W / 2 + r, H / 2 + r], fill=255)
    return Image.composite(nxt, cur, m)


# ------------------------------------------------------------------ assembly

def valid_scenes(data):
    sc = data.get("scenes")
    return (isinstance(sc, list) and len(sc) >= 3
            and all(isinstance(s, dict) and s.get("voice") and s.get("type") in SCENE_TYPES for s in sc))


def main():
    with open(f"{V.OUT}/script.json", encoding="utf-8") as f:
        data = json.load(f)
    audio = f"{V.OUT}/narration.mp3"
    total = V.audio_duration(audio)
    full = total + END

    scenes = data["scenes"] if valid_scenes(data) else V.fallback_scenes(data)
    rng = random.Random(int(datetime.datetime.now().timestamp()))
    title = data.get("title", "")
    for i, s in enumerate(scenes):
        s["_pi"] = (i + rng.randint(0, 3)) % len(PALETTES)
        if i and s["_pi"] == scenes[i - 1]["_pi"]:
            s["_pi"] = (s["_pi"] + 1) % len(PALETTES)
        s["_acc"], s["_acc2"] = PALETTES[s["_pi"]]["a"], PALETTES[s["_pi"]]["b"]
        s["_kind"] = pick_kind(" ".join([s.get("voice", ""), s.get("headline", ""), s.get("label", "")]))
        if s["_kind"] == "pulse":
            s["_kind"] = pick_kind(title)
        if i and s["_kind"] == scenes[i - 1]["_kind"] and s["_kind"] != "pulse":
            s["_kind"] = "pulse"
        s["_seed"] = rng.randint(0, 9999)
        s["_bg"] = rng.randrange(BG_STYLES)
        if i and s["_bg"] == scenes[i - 1]["_bg"]:
            s["_bg"] = (s["_bg"] + 1) % BG_STYLES
        s["_tr"] = TRANSITIONS[i % len(TRANSITIONS)]

    tokens_per = [s["voice"].split() for s in scenes]
    tokens = [t for ts in tokens_per for t in ts]
    t_s, t_e = V.speech_span(audio, total)
    words = V.build_words(tokens, t_s, t_e)
    bounds, k = [], 0
    for i, ts in enumerate(tokens_per):
        bounds.append(0.0 if i == 0 else words[k][1])
        k += len(ts)
    bounds.append(total)
    for i, s in enumerate(scenes):
        s["_t0"], s["_t1"] = bounds[i], bounds[i + 1]
    segs = scenes + [{"type": "end", "_pi": scenes[-1]["_pi"], "_seed": 1, "_t0": total, "_t1": full,
                      "_kind": "pulse", "_bg": 0, "_tr": "circle"}]

    raw = V.make_chunks(words, V.capfont(60), max_w=900, max_words=3)
    chunks = []
    for ci, ch in enumerate(raw):
        t0 = ch[0][1] if ci > 0 else 0.0
        t1 = raw[ci + 1][0][1] if ci + 1 < len(raw) else total
        chunks.append({"words": ch, "t0": t0, "t1": t1})

    def seg_index(t):
        for i, s in enumerate(segs):
            if t < s["_t1"]:
                return i
        return len(segs) - 1

    def frame(t):
        i = seg_index(t)
        s = segs[i]
        lt, dur = t - s["_t0"], s["_t1"] - s["_t0"]
        cur = render(s, lt, dur, t)
        if i + 1 < len(segs) and s["_t1"] - t < TRN:
            p = V.e_out(1 - (s["_t1"] - t) / TRN)
            n = segs[i + 1]
            cur = reveal(cur, render(n, 0.0, n["_t1"] - n["_t0"], t), p, n.get("_tr", "circle"))
        ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(ov)
        chrome(d, t, full, s["_acc"] if "_acc" in s else PALETTES[s["_pi"]]["a"])
        captions(d, chunks, t, PALETTES[s["_pi"]]["a"])
        return Image.alpha_composite(cur, ov).convert("RGB")

    events = []
    for i, s in enumerate(scenes):
        t0 = s["_t0"]
        events.append(("thump", 0.05) if i == 0 else ("whoosh", t0 - TRN - 0.05))
        if s["type"] == "cards":
            for j in range(min(3, len(s.get("items", [])))):
                events.append(("pop", t0 + 0.25 + 0.22 * j + 0.08))
        elif s["type"] == "stat":
            events.append(("rise", t0 + 0.1))
            events.append(("ding", t0 + 1.15))
        elif s["type"] == "cta":
            events.append(("chime", t0 + 0.55))
    for c in chunks:
        events.append(("tick", c["t0"]))
    print("mixing audio...")
    V.build_audio_mix(audio, full, events, rng.randint(0, 9999), f"{V.OUT}/mix.wav")

    n_frames = int(full * FPS) + 1
    enc = subprocess.Popen(
        ["ffmpeg", "-y", "-loglevel", "error",
         "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
         "-i", f"{V.OUT}/mix.wav", "-map", "0:v", "-map", "1:a",
         "-c:v", "libx264", "-preset", "fast", "-crf", "16", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-b:a", "160k", "-t", f"{full:.2f}", f"{V.OUT}/video.mp4"],
        stdin=subprocess.PIPE)
    for fi in range(n_frames):
        enc.stdin.write(frame(fi / FPS).tobytes())
    enc.stdin.close()
    if enc.wait() != 0:
        raise RuntimeError("ffmpeg failed")
    print("done:", f"{V.OUT}/video.mp4", f"({full:.1f}s, {len(scenes)} scenes, motion renderer)")


if __name__ == "__main__":
    main()
