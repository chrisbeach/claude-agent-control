#!/usr/bin/env python3
"""Renders every scene to out/*.png plus a side-by-side sheet. Run via `make png`.
`render.py --gif` plays the demos through the simulator's touch screen instead and saves each as
out/<demo>.gif, a circle marking where the finger touched. Run via `make gif`.
`render.py --raw FILE OUT.png` converts one raw RGB565 frame instead (a device /screenshot).
`render.py --check golden.sha256` renders the PNGs and checks each one's pixels against the file, and
`render.py --golden golden.sha256` writes it. Run via `make check-png` and `make golden`.
The screen's size is SIM_SIZE=WIDTHxHEIGHT in the environment, else the 800x480 of the board the
README shows (../src/boards/waveshare_esp32s3_touch_lcd_7.h): for drawing the UI at another board's
size, and for --raw on another board's /screenshot."""
import hashlib
import os
import pathlib
import subprocess
import sys

from PIL import Image, ImageDraw

HERE = pathlib.Path(__file__).parent
OUT = HERE / "out"
SIZE = os.environ.get("SIM_SIZE") or "800x480"
W, H = (int(n) for n in SIZE.split("x"))
# On the Wi-Fi panel (../shared/ui_wifi.c) at 800x480: the first network, then "Engage-1701" on its keyboard
TYPE_PASSWORD = ";".join(["tap:at:300,180", "wait:300"] + [f"tap:at:{x},{y}" for x, y in (
    (70, 386), (206, 280), (558, 386), (440, 333), (90, 333), (440, 333), (206, 280),  # SHIFT E n g a g e
    (180, 440), (50, 226), (516, 226), (748, 226), (50, 226))] + ["wait:200"])
# scene -> (fixture or link state, action); after "play:", its last frame
SCENES = {
    "calm": ("fixtures/fleet_calm.json", "none"),
    "mixed": ("fixtures/fleet_mixed.json", "none"),
    "tap-opening": ("fixtures/fleet_mixed.json", "tap:1"),
    "tap-raised": ("fixtures/fleet_mixed.json", "raised:1"),
    "tap-refused": ("fixtures/fleet_mixed.json", "refused:3"),
    "tap-waiting": ("fixtures/fleet_mixed.json", "tap:0"),
    "tap-last-row": ("fixtures/fleet_mixed.json", "raised:6"),
    "new-opening": ("fixtures/fleet_mixed.json", "new"),
    "new-opened": ("fixtures/fleet_mixed.json", "new-opened"),
    "new-refused": ("fixtures/fleet_mixed.json", "new-refused"),
    "filter": ("fixtures/fleet_many.json", "filter:BUILDBOX"),
    "many": ("fixtures/fleet_many.json", "none"),
    "many-scrolled": ("fixtures/fleet_many.json", "scroll:400"),
    "idle": ("fixtures/fleet_idle.json", "none"),
    "empty": ("fixtures/fleet_empty.json", "none"),
    "wifi": ("wifi", "none"),
    "fetching": ("fetching", "none"),
    "lost": ("lost", "none"),
    "error": ("error", "none"),
    "setup": ("setup", "none"),
    "setup-password": ("setup", "play:" + TYPE_PASSWORD),
    "setup-wrong": ("setup", "play:" + TYPE_PASSWORD + ";tap:at:722,96;wait:400;wrong;wait:200"),
    "setup-symbols": ("setup", "play:" + TYPE_PASSWORD + ";tap:at:70,440;wait:200"),
    "hub-needed": ("hub-needed", "none"),
}
# demo -> (fixture, steps): see sim_main.c for the steps. A tap goes through LVGL as a press and a
# release where the row, host block or "+" is drawn; raised/opened are the hub's answers.
DEMOS = {
    "calm": ("fixtures/fleet_calm.json", "wait:4600"),  # two passes of the WORKING pills' glint
    "mixed": ("fixtures/fleet_mixed.json", "wait:4800"),  # three pulses of NEEDS INPUT
    "tap": ("fixtures/fleet_mixed.json", "wait:1200;tap:row:1;wait:800;raised;wait:5800"),
    "hosts": ("fixtures/fleet_many.json",
              "wait:1200;tap:host:BUILDBOX;wait:2200;tap:host:NAS;wait:2200;tap:host:NAS;wait:1400"),
    "new": ("fixtures/fleet_mixed.json", "wait:1200;tap:plus;wait:1800;opened;wait:6000"),
    "setup": ("setup", "wait:1600;" + TYPE_PASSWORD + ";wait:600;tap:at:722,96;wait:1600;joined;wait:2600"),
}
FRAME_MS = 40  # sim_main.c's FRAME_MS: one frame per LVGL pump
FINGER_R = 28  # px: the circle shown while the finger is down ...
RIPPLE_FRAMES = 9  # ... which then spreads and fades over this many frames


def rgb565_to_image(raw: bytes) -> Image.Image:
    out = bytearray(W * H * 3)
    for i in range(W * H):
        px = raw[2 * i] | (raw[2 * i + 1] << 8)
        r, g, b = (px >> 11) & 0x1F, (px >> 5) & 0x3F, px & 0x1F
        out[3 * i], out[3 * i + 1], out[3 * i + 2] = (r << 3) | (r >> 2), (g << 2) | (g >> 4), (b << 3) | (b >> 2)
    return Image.frombytes("RGB", (W, H), bytes(out))


def render(scene: str) -> Image.Image:
    what, action = SCENES[scene]
    raw = OUT / f"{scene}.raw"
    subprocess.run([str(HERE / "build/sim"), SIZE, what, action, str(raw)], check=True, cwd=HERE, stdout=subprocess.DEVNULL)
    img = rgb565_to_image(raw.read_bytes()[-W * H * 2:])
    raw.unlink()
    return img


def play(demo: str) -> tuple[list[Image.Image], list[tuple[int, int, int, int]]]:
    """The demo's frames, and its touches as (first frame, last frame, x, y)."""
    fixture, steps = DEMOS[demo]
    raw = OUT / f"{demo}.raw"
    run = subprocess.run([str(HERE / "build/sim"), SIZE, fixture, "play:" + steps, str(raw)],
                         check=True, cwd=HERE, capture_output=True, text=True)
    data = raw.read_bytes()
    raw.unlink()
    size = W * H * 2
    frames = [Image.frombytes("RGB", (W, H), data[i:i + size], "raw", "BGR;16") for i in range(0, len(data), size)]
    touches = [tuple(int(v) for v in line.split()[1:]) for line in run.stdout.splitlines() if line.startswith("touch ")]
    return frames, touches


def mark_touches(frames, touches):
    """A pale disc under the finger while it is down, then a ring spreading out from it and fading."""
    for first, last, x, y in touches:
        for i in range(first, min(last + RIPPLE_FRAMES + 1, len(frames))):
            layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            draw = ImageDraw.Draw(layer)
            if i <= last:
                r = FINGER_R
                draw.ellipse((x - r, y - r, x + r, y + r), fill=(255, 255, 255, 130), outline=(255, 255, 255, 220), width=3)
            else:
                t = (i - last) / RIPPLE_FRAMES
                r = int(FINGER_R + 30 * t)
                draw.ellipse((x - r, y - r, x + r, y + r), outline=(255, 255, 255, int(220 * (1 - t))), width=3)
            frames[i] = Image.alpha_composite(frames[i].convert("RGBA"), layer).convert("RGB")


def save_gif(frames, path):
    # one palette for the whole animation, taken from frames across it, so no colour flickers
    # between frames; no dither, so the flat LCARS colours stay flat and compress well
    picks = frames[:: max(1, len(frames) // 12)]
    strip = Image.new("RGB", (W, H * len(picks)))
    for i, frame in enumerate(picks):
        strip.paste(frame, (0, H * i))
    palette = strip.quantize(256, method=Image.Quantize.MEDIANCUT)
    indexed = [frame.quantize(palette=palette, dither=Image.Dither.NONE) for frame in frames]
    indexed[0].save(path, save_all=True, append_images=indexed[1:], duration=FRAME_MS, loop=0)


def sheet(images, path, scale=0.5):
    pad, label_h = 24, 28
    tw, th = int(W * scale), int(H * scale)
    cols = min(3, len(images))
    rows = (len(images) + cols - 1) // cols
    canvas = Image.new("RGB", (pad + cols * (tw + pad), pad + rows * (th + label_h + pad)), (40, 40, 40))
    draw = ImageDraw.Draw(canvas)
    for i, (name, img) in enumerate(images):
        x, y = pad + (i % cols) * (tw + pad), pad + (i // cols) * (th + label_h + pad)
        draw.text((x, y + 6), name, fill=(220, 220, 220))
        canvas.paste(img.resize((tw, th), Image.LANCZOS), (x, y + label_h))
    canvas.save(path)


def pixels_sha256(img: Image.Image) -> str:
    """Of the pixels, not the PNG file: the file's bytes change with the zlib and Pillow that wrote it."""
    return hashlib.sha256(img.tobytes()).hexdigest()


GOLDEN_HEADER = ("# sha256 of each screenshot's pixels (RGB, row by row), not of its PNG file, at 800x480 in UTC:\n"
                 "# `make check-png` checks them and `make golden` writes them afresh\n")


def check(rendered, path):
    want = {}
    for line in path.read_text().splitlines():
        if line and not line.startswith("#"):
            digest, name = line.split()
            want[name] = digest
    got = {f"{scene}.png": pixels_sha256(img) for scene, img in rendered}
    bad = sorted(name for name in got.keys() | want.keys() if got.get(name) != want.get(name))
    for name in bad:
        print(f"{name}: {'not in ' + path.name if name not in want else 'not drawn' if name not in got else 'pixels differ'}")
    print(f"{len(got) - len(bad)} of {len(got)} screenshots as {path.name} has them")
    return 1 if bad else 0


def main():
    args = sys.argv[1:]
    if len(args) == 3 and args[0] == "--raw":
        rgb565_to_image(pathlib.Path(args[1]).read_bytes()[: W * H * 2]).save(args[2])
        return 0
    if not (args == [] or args == ["--gif"] or (len(args) == 2 and args[0] in ("--check", "--golden"))):
        print(__doc__, file=sys.stderr)
        return 2
    OUT.mkdir(exist_ok=True)
    if args == ["--gif"]:
        for demo in DEMOS:
            frames, touches = play(demo)
            mark_touches(frames, touches)
            save_gif(frames, OUT / f"{demo}.gif")
            print(f"{demo}.gif: {len(frames)} frames, {(OUT / f'{demo}.gif').stat().st_size // 1024} KB")
        return 0
    rendered = []
    for scene in SCENES:
        img = render(scene)
        img.save(OUT / f"{scene}.png")
        rendered.append((scene, img))
    sheet(rendered, OUT / "all-states.png", 0.5)
    print(f"wrote {len(rendered)} screenshots to {OUT}")
    if args[:1] == ["--check"]:
        return check(rendered, pathlib.Path(args[1]))
    if args[:1] == ["--golden"]:
        lines = [f"{pixels_sha256(img)}  {scene}.png\n" for scene, img in rendered]
        pathlib.Path(args[1]).write_text(GOLDEN_HEADER + "".join(lines))
        print(f"wrote {args[1]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
