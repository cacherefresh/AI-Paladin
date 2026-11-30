#!/usr/bin/env python3
"""128x128 animated "AI-Paladin" badge (design 3, chosen 2026-11-29), in two colourways: teal and green.

Layout (thirds of the square):
    +---------------------+----------+
    |  "AI-Paladin"       |  shield  |   top third
    +---------------------+----------+
    |  flapping dove +    |    S     |
    |  raven, ℂ ℝ and     |    E     |   bottom two thirds; "SECURITY FOSS" stacked
    |  ℂACHE ℝEFRESH      |    C ... |   one upright letter per line, in green
    +---------------------+----------+
The shield is the ai-paladin firewall shield from web-os (src/ai-paladin.svg, already local); its glow pulses
with the wingbeat. Everything is composed at 4x (512 px) and downsampled once to 128 px.

Usage:  python3 make_ai_paladin_gifs.py     (Pillow + ImageMagick `convert`)
Output: ai-paladin-{128,256,512}-{teal,green}.gif, preview-sheet.png (3x zoom, for checking only)
"""
import subprocess, sys, tempfile
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter, ImageFont

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
for d in ("animated-logo", "animated-logo-raven", "animated-logo-raven-circle"):
    sys.path.insert(0, str(HERE.parent / d))
import make_flapping_gif as flap      # noqa: E402
import make_circle_version as circ    # noqa: E402
import make_raven_gif as rav          # noqa: E402

S = 512                     # working size (4x)
OUT = 128                   # preview-sheet size; GIFs are written at every size in SIZES
SIZES = (128, 256, 512)     # 512 = the 4x working canvas itself, no resampling
T = S // 3                  # one third = 170 px at 4x
TEXT_BOX = (0, 0, S - T, T)          # top-left two thirds
SHIELD_BOX = (S - T, 0, S, T)        # top-right third
SIDE_BOX = (S - T, T, S, S)          # bottom-right third: "SECURITY FOSS"
LOGO_BOX = (0, T, S - T, S)          # bottom-left two thirds (342 x 342)
LOGO_SCALE = 1.2           # logo 20% bigger than a plain fit to its box (spills right, toward the letter column)
LOGO_LEFT = 4              # px (at 4x) from the left edge once it no longer fits centred
LOGO_TOP = 14              # px (at 4x) below the top third: logo sits high in its box, wordmark fully in frame
EMBLEM_MAX_Y = 400          # the source art's wordmark starts below this line

SANS = "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"
NARROW = "/usr/share/fonts/truetype/liberation/LiberationSansNarrow-Bold.ttf"
DJ_SANS = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
GOLD = (245, 196, 81)

SHIELD_PATH = "M128 18 L170 32 L170 66 C170 92 152 108 128 118 C104 108 86 92 86 66 L86 32 Z"
BRICKS = """<g stroke="#050816" stroke-width="3" fill="none" stroke-linecap="round">
    <line x1="92" y1="52" x2="164" y2="52"/><line x1="92" y1="74" x2="164" y2="74"/>
    <line x1="100" y1="96" x2="156" y2="96"/><line x1="128" y1="34" x2="128" y2="52"/>
    <line x1="110" y1="52" x2="110" y2="74"/><line x1="146" y1="52" x2="146" y2="74"/>
    <line x1="128" y1="74" x2="128" y2="96"/></g>"""
SHIELD_GOLD_T = """<svg xmlns="http://www.w3.org/2000/svg" width="200" height="232" viewBox="78 10 100 116">
  <path d="{path}" fill="{fill}" stroke="#f5c451" stroke-width="4" stroke-linejoin="round"/>{bricks}</svg>"""


def shield_gold(fill):
    return SHIELD_GOLD_T.format(path=SHIELD_PATH, fill=fill, bricks=BRICKS)
def svg_to_png(svg, height):
    with tempfile.TemporaryDirectory() as td:
        s, p = Path(td, "in.svg"), Path(td, "out.png")
        s.write_text(svg)
        subprocess.run(["convert", "-background", "none", "-density", "600", str(s), "-resize", f"x{height}", str(p)],
                       check=True)
        return Image.open(p).convert("RGBA")


def glow_layer(img, colour, radius, alpha):
    g = Image.new("RGBA", img.size, colour + (0,))
    g.putalpha(img.getchannel("A").filter(ImageFilter.MaxFilter(5)).filter(ImageFilter.GaussianBlur(radius))
               .point(lambda v: min(255, int(v * alpha))))
    return g


def place_centered(canvas, img, box):
    x0, y0, x1, y1 = box
    canvas.alpha_composite(img, (x0 + (x1 - x0 - img.width) // 2, y0 + (y1 - y0 - img.height) // 2))


# ---------- logo frames (all 16, original 512 layout) ----------
LETTER_SCALE = 1.1          # the big ℂ, the big ℝ and the raven: 10% bigger than in the source art
RAVEN_SCALE = 1.15          # raven only: a further 15% on top of LETTER_SCALE (feet stay on the ℝ)


def frames_big_letters():
    """Flapping dove + raven like circ.frames_with_raven(), but the emblem's ℂ and ℝ are each scaled about their
    own centre and the raven (scaled about its feet) moves with the ℝ's top bar. Dove, branch and the
    wordmark (below EMBLEM_MAX_Y, whose small ℂ ℝ are also purple) are unchanged."""
    base = Image.open(flap.SRC).convert("RGB")
    mask = flap.purple_mask(base)
    layers = flap.Layers(Image.composite(Image.new("RGB", base.size), base, mask))

    big = Image.new("RGBA", base.size, (0, 0, 0, 0))          # scaled ℂ and ℝ, with their glow, as one layer
    centres = []
    for x0, x1 in ((0, S // 2), (S // 2, S)):                 # ℂ is left of centre, ℝ right
        m = Image.new("L", base.size, 0)
        m.paste(mask.crop((x0, 0, x1, EMBLEM_MAX_Y)), (x0, 0))
        bb = m.getbbox()
        cx, cy = (bb[0] + bb[2]) / 2, (bb[1] + bb[3]) / 2
        centres.append((cx, cy))
        letter = base.crop(bb).convert("RGBA")
        letter.putalpha(m.crop(bb))
        w, h = round(letter.width * LETTER_SCALE), round(letter.height * LETTER_SCALE)
        big.alpha_composite(letter.resize((w, h), Image.LANCZOS), (round(cx - w / 2), round(cy - h / 2)))

    # raven: scale about its feet, then put the feet where the scaled ℝ's top bar now is
    rcx, rcy = centres[1]
    px, py = rav.PERCH_X, rav.PERCH_Y
    npx, npy = rcx + (px - rcx) * LETTER_SCALE, rcy + (py - rcy) * LETTER_SCALE
    rv, at = rav.draw_raven()
    fx, fy = px - at[0], py - at[1]                           # feet inside the raven image
    rk = LETTER_SCALE * RAVEN_SCALE
    rv = rv.resize((round(rv.width * rk), round(rv.height * rk)), Image.LANCZOS)
    rv_at = (round(npx - fx * rk), round(npy - fy * rk))

    wordmark = Image.new("L", base.size, 0)                   # the wordmark's own purple ℂ ℝ stay as they were
    wordmark.paste(mask.crop((0, EMBLEM_MAX_Y, S, S)), (0, EMBLEM_MAX_Y))
    out = []
    for i in range(flap.FRAMES):
        f = layers.base.copy()
        for j, w in enumerate(flap.WINGS):
            f.paste(flap.frame(layers.src[j], flap.stroke(i / flap.FRAMES), w), (0, 0), layers.dest[j])
        f = Image.composite(base, flap.black_floor(f), wordmark).convert("RGBA")
        f.alpha_composite(big)
        f.alpha_composite(rv, rv_at)
        out.append(f.convert("RGB"))
    return out


def fit_logo(frames, emblem_only, margin=10):
    """Crop every frame to the union bbox of the artwork (all wing poses), scale into LOGO_BOX, return RGBA tiles."""
    union = Image.new("L", (S, S), 0)
    for f in frames:
        union = Image.composite(Image.new("L", union.size, 255), union,
                                f.convert("L").point(lambda v: 255 if v > circ.CONTENT_LUM else 0))
    if emblem_only:
        union.paste(0, (0, EMBLEM_MAX_Y, S, S))
    x0, y0, x1, y1 = union.getbbox()
    pad = 8                                                   # keep a little of the soft glow
    box = (max(0, x0 - pad), max(0, y0 - pad), min(S, x1 + pad), min(S, y1 + pad))
    bw, bh = LOGO_BOX[2] - LOGO_BOX[0] - 2 * margin, LOGO_BOX[3] - LOGO_BOX[1] - 2 * margin
    w, h = box[2] - box[0], box[3] - box[1]
    k = min(bw / w, bh / h) * LOGO_SCALE
    size = (round(w * k), round(h * k))
    tiles = []
    for f in frames:
        c = f.crop(box)
        if emblem_only and EMBLEM_MAX_Y < box[3]:             # blank anything below the cut (wordmark)
            ImageDraw.Draw(c).rectangle((0, EMBLEM_MAX_Y - box[1], c.width, c.height), fill=(0, 0, 0))
        tiles.append(c.resize(size, Image.LANCZOS).convert("RGBA"))
    return tiles


# ---------- text ----------
def text_img(font_path, fill, glow=None, rule=None, max_w=None, max_h=None):
    """Render "AI-Paladin" as large as fits the text box (minus margins). Returns RGBA, tightly padded."""
    max_w = max_w or (TEXT_BOX[2] - TEXT_BOX[0] - 28)
    max_h = max_h or (TEXT_BOX[3] - TEXT_BOX[1] - 56)
    size = 200
    while True:
        font = ImageFont.truetype(font_path, size)
        l, t, r, b = font.getbbox("AI-Paladin")
        if r - l <= max_w and b - t <= max_h:
            break
        size -= 2
    pad = 24
    W, H = r - l + 2 * pad, b - t + 2 * pad + (20 if rule else 0)
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.text((pad - l, pad - t), "AI-Paladin", font=font, fill=fill + (255,))
    if rule:
        y = pad + (b - t) + 12
        d.line((pad, y, W - pad, y), fill=rule + (255,), width=5)
    if glow:
        g = glow_layer(im, *glow)
        g.alpha_composite(im)
        im = g
    return im


# ---------- designs ----------
def build(frames_rgba, text, side, shield_fn, name):
    """shield_fn(i) -> RGBA shield image for frame i (lets the glow pulse)."""
    out = []
    for i, logo in enumerate(frames_rgba):
        c = Image.new("RGBA", (S, S), (0, 0, 0, 255))
        c.alpha_composite(logo, (LOGO_BOX[0] + max(LOGO_LEFT, (LOGO_BOX[2] - LOGO_BOX[0] - logo.width) // 2),
                                 LOGO_BOX[1] + LOGO_TOP))
        place_centered(c, text, TEXT_BOX)
        place_centered(c, shield_fn(i), SHIELD_BOX)
        place_centered(c, side, SIDE_BOX)
        out.append(c.convert("RGB"))                          # full 512; save() downsamples per size
    return name, out


def with_glow(img, colour, radius, alpha, pad=24):
    big = Image.new("RGBA", (img.width + 2 * pad, img.height + 2 * pad), (0, 0, 0, 0))
    big.alpha_composite(img, (pad, pad))
    g = glow_layer(big, colour, radius, alpha)
    g.alpha_composite(big)
    return g


def save(frames, path, accents=()):
    """Shared palette from the middle frame + enlarged copies of the small coloured parts (text, shield, snakes),
    so tiny accents still get their own palette slots."""
    mid = frames[len(frames) // 2]
    big = max(mid.width, OUT * 3)
    parts = [mid.resize((big, big), Image.LANCZOS)] + [a.convert("RGB") for a in accents]
    sample = Image.new("RGB", (max(p.width for p in parts), sum(p.height for p in parts)))
    y = 0
    for p in parts:
        sample.paste(p, (0, y))
        y += p.height
    pal = sample.quantize(colors=255, method=Image.MEDIANCUT)
    q = [f.quantize(palette=pal, dither=Image.Dither.NONE) for f in frames]
    q[0].save(path, save_all=True, append_images=q[1:], duration=flap.FRAME_MS, loop=0, optimize=True, disposal=1)
    print("wrote", path.name, f"({path.stat().st_size // 1024} KB)")


def side_text(fill, glow):
    """ "SECURITY FOSS" stacked one upright letter per line, reading down the bottom-right third.
    Narrow bold font so the letters can be as tall as the column allows (~6 px tall at 128)."""
    words = ["SECURITY", "FOSS"]
    word_gap = 0.6                                            # blank space between the words, in rows
    rows = sum(len(w) for w in words) + word_gap * (len(words) - 1)
    avail = SIDE_BOX[3] - SIDE_BOX[1] - 24
    pitch = avail / rows
    size = 200
    while ImageFont.truetype(NARROW, size).getbbox("M")[3] - ImageFont.truetype(NARROW, size).getbbox("M")[1] > pitch * 0.86:
        size -= 1
    font = ImageFont.truetype(NARROW, size)
    W, pad = SIDE_BOX[2] - SIDE_BOX[0], 12
    im = Image.new("RGBA", (W, round(avail) + 2 * pad), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    y = pad
    for wi, word in enumerate(words):
        for ch in word:
            l, t, r, b = font.getbbox(ch)
            d.text((W / 2 - (l + r) / 2, y + pitch / 2 - (t + b) / 2), ch, font=font, fill=fill + (255,))
            y += pitch
        y += pitch * word_gap
    g = glow_layer(im, *glow)
    g.alpha_composite(im)
    return g


COLOURWAYS = {
    # name: (text, text glow, shield fill, shield pulse glow, "SECURITY FOSS" colour, its glow)
    "teal":  ((120, 180, 255), (37, 99, 235), "#4fd1ff", (79, 209, 255), (110, 231, 160), (22, 163, 74)),
    "green": ((110, 231, 160), (22, 163, 74), "#34d399", (52, 211, 153), (110, 231, 160), (22, 163, 74)),
}


def main():
    raven = frames_big_letters()
    logo = fit_logo(raven, emblem_only=False)
    pulse = [flap.stroke(i / flap.FRAMES) for i in range(flap.FRAMES)]
    sh_h = T - 30 - 16                                        # shield height, room left for the glow

    designs = []
    for name, (txt, txt_glow, fill, sh_glow, side, side_glow) in COLOURWAYS.items():
        shield = svg_to_png(shield_gold(fill), sh_h)
        pulsing = [with_glow(shield, sh_glow, 9, 1.2 + 1.6 * p) for p in pulse]
        frames = build(logo, text_img(SANS, txt, glow=(txt_glow, 7, 0.75)),
                       side_text(side, (side_glow, 5, 0.7)), lambda i, p=pulsing: p[i], name)[1]
        for size in SIZES:
            sized = frames if size == S else [f.resize((size, size), Image.LANCZOS) for f in frames]
            save(sized, HERE / f"ai-paladin-{size}-{name}.gif", [shield.resize((shield.width * 2, shield.height * 2))])
        designs.append((name, [f.resize((OUT, OUT), Image.LANCZOS) for f in frames]))

    # preview sheet: frame 0 (wings up) and frame 6 (bottom of stroke), zoomed 3x (not part of the GIFs)
    Z, pad = OUT * 3, 16
    sheet = Image.new("RGB", (len(designs) * (Z + pad) + pad, 2 * (Z + pad) + pad + 30), (24, 24, 30))
    d = ImageDraw.Draw(sheet)
    lf = ImageFont.truetype(DJ_SANS, 18)
    for col, (name, frames) in enumerate(designs):
        x = pad + col * (Z + pad)
        d.text((x, 8), name, font=lf, fill=(220, 220, 230))
        for row, k in enumerate((0, 6)):
            sheet.paste(frames[k].resize((Z, Z), Image.NEAREST), (x, 34 + row * (Z + pad)))
    sheet.save(HERE / "preview-sheet.png")
    print("wrote preview-sheet.png")


if __name__ == "__main__":
    main()
