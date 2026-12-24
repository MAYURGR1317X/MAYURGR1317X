#!/usr/bin/env python3
"""
love_globe_portrait.py - the "I love you" globe, whose dots then fly off and
assemble into a portrait made of thousands of tiny characters (one 1080x1920 MP4).

Combines i_love_you_globe.py (globe, tour, quote) and living_ascii.py (characters
and their physics); keep all three files in the same folder.
No blinking and no cursor effects: once assembled, the portrait only shimmers.

    pip install numpy pillow shapely        (ffmpeg must be on PATH)
    python love_globe_portrait.py portrait.png
    python love_globe_portrait.py portrait.png --stills 34.5 36 40

The photo works best as a 9:16 cut-out on a black background.
"""
import argparse
import subprocess
from types import SimpleNamespace

import numpy as np
from PIL import Image, ImageChops, ImageFilter, ImageDraw, ImageOps

import i_love_you_globe as globe
import living_ascii as ascii_art

W, H, FPS = 1080, 1920, 30
SCALE = W / globe.W                      # the globe is drawn at 720x1280
CELL_W, CELL_H, FONT_SIZE = 4, 6, 7      # character cell of the portrait
GAMMA = 1.45                             # >1 deepens shadows
FADE = 1.3                               # seconds for the globe scene to fade out
LEAVE = 1.5                              # dots leave the globe over this many seconds
HEAT_LEVELS = 8                          # colour steps from "flying" to "settled"
FLY_COLOR, REST_COLOR = (255, 104, 168), (255, 238, 246)


def brightness_grid(path, cols, rows):
    gray = ImageOps.grayscale(ImageOps.fit(Image.open(path).convert("RGB"), (W, H), Image.LANCZOS))
    b = np.asarray(gray.resize((cols, rows), Image.LANCZOS), np.float32) / 255
    b = np.clip(b / max(np.percentile(b, 99.5), 1e-3), 0, 1) ** GAMMA
    return b * 0.6 + (b * b * (3 - 2 * b)) * 0.4


def glyph_atlas():
    """(character, y, x) coverage 0..1, characters ordered from light to dense."""
    font, cells = globe.font("mono", FONT_SIZE * 4), []
    for ch in ascii_art.RAMP:
        im = Image.new("L", (CELL_W * 4, CELL_H * 4), 0)
        ImageDraw.Draw(im).text((CELL_W * 2, CELL_H * 2), ch, font=font, fill=255, anchor="mm",
                                stroke_width=1, stroke_fill=255)
        cells.append(np.asarray(im.resize((CELL_W, CELL_H), Image.BOX), np.float32) / 255)
    cells.sort(key=lambda c: c.sum())
    return np.stack(cells)


class Portrait:
    """The photo's characters, starting on the globe's dots and flying home."""

    def __init__(self, path, renderer, t_end):
        ascii_art.CELL_W, ascii_art.CELL_H = CELL_W, CELL_H
        ascii_art.MIN_BRIGHTNESS = 0.045                         # keep the dark hair visible
        ascii_art.SPRING, ascii_art.DAMPING = 0.012, 0.86        # slower, more graceful than the interactive toy
        cols, rows = W // CELL_W, H // CELL_H
        self.field = f = ascii_art.ParticleField(brightness_grid(path, cols, rows), (0, 0))
        self.atlas = glyph_atlas()
        self.ink = self.atlas.mean((1, 2))                       # how bright each character looks

        st = renderer.tl.state(t_end)
        cam, fwd, right, up = globe.make_cam(st["lat"], st["lon"], st["dist"], st["tilt"], st["look"])
        P = renderer.world.P[renderer.world.P @ cam > 1.002]
        sx, sy, _ = globe.project(P, cam, fwd, right, up)
        rng = f.rng
        pick = rng.integers(0, len(sx), f.n)
        f.pos = (np.stack([sx[pick], sy[pick]], 1) * SCALE + rng.normal(0, 1.2, (f.n, 2))).astype(np.float32)
        out = f.pos - np.array([globe.VCX, globe.VCY]) * SCALE
        ang = np.arctan2(out[:, 1], out[:, 0]) + 0.9             # leave outwards with a slight swirl
        speed = rng.uniform(6, 26, f.n)
        f.vel = np.stack([np.cos(ang) * speed, np.sin(ang) * speed], 1).astype(np.float32)
        f.delay = rng.uniform(0, LEAVE, f.n).astype(np.float32)

    def draw(self):
        f = self.field
        age = np.clip((f.t - f.delay) / 0.4, 0, 1)
        last = len(self.atlas) - 1
        char = np.where(age <= 0, 1, np.clip(f.base_char + f.shimmer, 1, last))
        dist = np.hypot(*(f.pos - f.home).T)
        heat = np.round(np.clip(dist / 160, 0, 1) * HEAT_LEVELS) / HEAT_LEVELS
        # dim each character so that its ink x glow matches the photo's brightness
        settled = np.clip(f.b_open * self.ink[-1] / self.ink[char], 0.12, 1)
        glow = settled * (1 - heat) + 0.75 * heat
        glow *= np.clip(f.t / 0.3, 0, 1)
        color = (np.array(REST_COLOR) * (1 - heat[:, None]) + np.array(FLY_COLOR) * heat[:, None]) * glow[:, None]
        wob = np.sin(f.t * 2.2 + f.phase) * 0.6
        xy = np.round(f.pos + wob - (CELL_W / 2, CELL_H / 2)).astype(int)
        img = np.zeros((H, W, 3), np.float32)
        for dy in range(CELL_H):
            for dx in range(CELL_W):
                a = self.atlas[char, dy, dx]
                x, y = xy[:, 0] + dx, xy[:, 1] + dy
                m = (a > 0.02) & (x >= 0) & (x < W) & (y >= 0) & (y < H)
                np.maximum.at(img, (y[m], x[m]), color[m] * a[m][:, None])
        return Image.fromarray(np.clip(img, 0, 255).astype(np.uint8))

    def advance(self):
        for _ in range(60 // FPS):
            self.field.step(1.0)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("photo")
    ap.add_argument("--countries", nargs="+", default=globe.DEFAULT_TOUR, metavar="ISO3")
    ap.add_argument("--portrait", type=float, default=9.0, help="seconds of portrait, fly-in included")
    ap.add_argument("--out", default="love_globe_portrait")
    ap.add_argument("--stills", nargs="+", type=float, metavar="SEC", help="write PNGs instead of the video")
    args = ap.parse_args()

    r = globe.Renderer([c.upper() for c in args.countries],
                       SimpleNamespace(intro=6.0, dive=1.8, dwell=1.8, travel=0.9, outro=3.0, hold=2.5))
    n_globe = round(r.tl.total * FPS)
    n = n_globe + round(args.portrait * FPS)
    last_t = (n_globe - 1) / FPS
    portrait = Portrait(args.photo, r, last_t)
    print(f"{portrait.field.n:,} characters, {n / FPS:.1f}s", flush=True)
    final = r.frame(last_t).resize((W, H), Image.LANCZOS)
    background = Image.new("RGB", (W, H), ascii_art.BG_COLOR)
    wanted = {round(s * FPS): s for s in args.stills} if args.stills else None

    def frames():
        for i in range(n):
            if i < n_globe:
                if wanted is None or i in wanted:
                    yield i, r.frame(i / FPS).resize((W, H), Image.LANCZOS)
                continue
            if wanted is None or i in wanted:
                k = globe.smooth((i - n_globe) / (FADE * FPS))
                chars = portrait.draw()
                glow = chars.filter(ImageFilter.GaussianBlur(4)).point(lambda v: int(v * 0.45))
                yield i, ImageChops.add(ImageChops.add(Image.blend(final, background, k), chars), glow)
            portrait.advance()

    if wanted:
        for i, img in frames():
            img.save(f"{args.out}_{wanted[i]:05.1f}s.png")
        return
    cmd = [globe.find_ffmpeg(), "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
           "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "20", "-preset", "medium",
           "-movflags", "+faststart", args.out + ".mp4"]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    for i, img in frames():
        proc.stdin.write(img.tobytes())
        if i % (FPS * 5) == 0:
            print(f"  {i / n:4.0%}", flush=True)
    proc.stdin.close()
    if proc.wait():
        raise SystemExit("ffmpeg failed")
    print(f"Done -> {args.out}.mp4")


if __name__ == "__main__":
    main()
