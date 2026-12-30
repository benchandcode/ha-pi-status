#!/usr/bin/env python3
"""Render documentation images with example data. Requires Pillow."""
import time
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageFont

from test_pi_status import ROOT, make_display
import oled


def to_image(canvas):
    im = Image.new("RGB", (128, 32))
    im.putdata([
        (235, 244, 255) if canvas.p[y][x] else (8, 10, 14)
        for y in range(32) for x in range(128)
    ])
    return im


def main():
    d = make_display()
    now = time.monotonic()
    d.started = now
    samples = [0, 0, 8, 240, 0, 0, 16, 600, 1200, 80, 0, 30]
    for i in range(64):
        d.history.append((samples[i % 12], samples[i % 12] >= 256))
    d.system = lambda: (48.5, 0.32, 12.0, 2.1, 7.6)

    frames = []
    with patch("oled.read_text", side_effect=lambda path: "273600 0" if path == "/proc/uptime" else "0"):
        for page, title in [
            ("ha", "Home Assistant"), ("network", "Network"),
            ("system", "System"), ("disk", "SD card activity"),
        ]:
            frames.append((title, to_image(d.render(now, page)[0])))
        d.monitor.data["batteries"] = [["Wireless Sensor", 15]]
        frames.append(("Alert", to_image(d.render(now)[0])))
        d.set_message("Print finished successfully!")
        frames.append(("Message", to_image(d.render(now)[0])))

    scale, pad, label = 4, 20, 32
    w, h = 128 * scale, 32 * scale
    out = Image.new("RGB", (2 * w + 3 * pad, 3 * (h + label) + 4 * pad), (28, 32, 40))
    draw = ImageDraw.Draw(out)
    try:
        font = ImageFont.load_default(size=20)
    except TypeError:
        font = ImageFont.load_default()
    for i, (title, im) in enumerate(frames):
        x = pad + (i % 2) * (w + pad)
        y = pad + (i // 2) * (h + label + pad)
        draw.text((x, y), title, fill=(220, 226, 235), font=font)
        out.paste(im.resize((w, h), Image.Resampling.NEAREST), (x, y + label))
    dest = ROOT / "pi_status" / "images"
    dest.mkdir(exist_ok=True)
    out.save(dest / "preview.png", optimize=True)

    bg = (22, 40, 74)
    icon = Image.new("RGBA", (128, 128), (0, 0, 0, 0))
    dr = ImageDraw.Draw(icon)
    dr.rounded_rectangle((0, 0, 127, 127), radius=24, fill=bg)
    dr.rounded_rectangle((28, 12, 99, 51), radius=6, fill=(8, 10, 14), outline=(190, 205, 230), width=2)

    def paste_text(target, text, x, y, scale, color):
        c = oled.Canvas()
        c.text(0, 0, text)
        for cy in range(8):
            for cx in range(128):
                if c.p[cy][cx]:
                    ImageDraw.Draw(target).rectangle(
                        (x + cx * scale, y + cy * scale,
                         x + (cx + 1) * scale - 1, y + (cy + 1) * scale - 1),
                        fill=color,
                    )

    # Preserve aspect ratio by drawing individual pixels.
    pi_width = oled.text_width("PI", 4)
    paste_text(icon, "PI", (128 - pi_width) // 2, 18, 4, (235, 244, 255))
    dr.ellipse((46, 68, 82, 104), fill=(40, 120, 255), outline=(150, 195, 255), width=2)
    icon.save(ROOT / "pi_status" / "icon.png", optimize=True)

    logo = Image.new("RGBA", (250, 100), (0, 0, 0, 0))
    ld = ImageDraw.Draw(logo)
    ld.rounded_rectangle((0, 0, 249, 99), radius=14, fill=bg)
    ld.rectangle((11, 11, 140, 44), outline=(190, 205, 230), width=1)
    logo.paste(frames[0][1], (12, 12))
    paste_text(logo, "Pi Status", 12, 57, 2, (255, 255, 255))
    paste_text(logo, "LED + OLED", 12, 79, 1, (190, 205, 230))
    ld.ellipse((184, 34, 228, 78), fill=(40, 120, 255), outline=(150, 195, 255), width=3)
    logo.save(ROOT / "pi_status" / "logo.png", optimize=True)


if __name__ == "__main__":
    main()
