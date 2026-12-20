"""Generates crisp anti-aliased N29XInput icon assets (.png and multi-size .ico)."""

from __future__ import annotations

from pathlib import Path
import sys

from PIL import Image, ImageDraw, ImageFilter, ImageFont

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_ASSETS_DIR = _PROJECT_ROOT / "assets"


def _load_bold_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        r"C:\Windows\Fonts\segoeuib.ttf",
        r"C:\Windows\Fonts\arialbd.ttf",
        r"C:\Windows\Fonts\calibrib.ttf",
        r"C:\Windows\Fonts\bahnschrift.ttf",
    )
    for path in candidates:
        if Path(path).is_file():
            try:
                return ImageFont.truetype(path, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def render_n29xinput_icon(size: int = 256) -> Image.Image:
    """Renders the N29XInput vector-style logo with 4x supersampling anti-aliasing."""
    scale = 4
    w = size * scale
    h = size * scale

    canvas = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)

    # Outer dark squircle badge
    pad = int(w * 0.04)
    radius = int(w * 0.22)
    draw.rounded_rectangle(
        (pad, pad, w - pad, h - pad),
        radius=radius,
        fill=(13, 18, 28, 255),
        outline=(28, 42, 64, 255),
        width=max(2, int(w * 0.015)),
    )

    # Subtle neon emerald/cyan accent rim
    rim_pad = int(w * 0.065)
    draw.rounded_rectangle(
        (rim_pad, rim_pad, w - rim_pad, h - rim_pad),
        radius=int(w * 0.19),
        outline=(16, 185, 129, 210),
        width=max(2, int(w * 0.012)),
    )

    # Soft glow behind controller and N29 text
    glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(glow)
    gdraw.ellipse(
        (int(w * 0.18), int(h * 0.36), int(w * 0.82), int(h * 0.86)),
        fill=(16, 185, 129, 70),
    )
    gdraw.ellipse(
        (int(w * 0.22), int(h * 0.10), int(w * 0.78), int(h * 0.44)),
        fill=(56, 189, 248, 55),
    )
    glow = glow.filter(ImageFilter.GaussianBlur(radius=int(w * 0.06)))
    canvas = Image.alpha_composite(canvas, glow)
    draw = ImageDraw.Draw(canvas)

    # Stylized "N29" header emblem
    font = _load_bold_font(int(w * 0.22))
    text = "N29"
    bbox = draw.textbbox((0, 0), text, font=font)
    tw = bbox[2] - bbox[0]
    tx = (w - tw) / 2 - bbox[0]
    ty = int(h * 0.11) - bbox[1]
    # Subtle drop shadow
    draw.text((tx, ty + int(w * 0.01)), text, font=font, fill=(6, 10, 18, 220))
    # Crisp bright white + neon accent bar
    draw.text((tx, ty), text, font=font, fill=(241, 245, 249, 255))

    bar_w = int(w * 0.38)
    bar_h = max(3, int(h * 0.018))
    bar_x0 = (w - bar_w) // 2
    bar_y0 = int(h * 0.375)
    draw.rounded_rectangle(
        (bar_x0, bar_y0, bar_x0 + bar_w, bar_y0 + bar_h),
        radius=bar_h // 2,
        fill=(34, 211, 238, 240),
    )

    # Stylized modern Xbox-style gamepad silhouette in lower half
    # Left grip, right grip, and central body
    left_grip = [
        (w * 0.22, h * 0.50),
        (w * 0.35, h * 0.48),
        (w * 0.38, h * 0.72),
        (w * 0.26, h * 0.85),
        (w * 0.16, h * 0.81),
        (w * 0.15, h * 0.64),
    ]
    right_grip = [
        (w * 0.78, h * 0.50),
        (w * 0.65, h * 0.48),
        (w * 0.62, h * 0.72),
        (w * 0.74, h * 0.85),
        (w * 0.84, h * 0.81),
        (w * 0.85, h * 0.64),
    ]
    body_box = (int(w * 0.22), int(h * 0.47), int(w * 0.78), int(h * 0.73))
    pad_fill = (24, 33, 49, 255)
    pad_outline = (52, 211, 153, 255)
    stroke_w = max(2, int(w * 0.016))

    draw.polygon(left_grip, fill=pad_fill)
    draw.polygon(right_grip, fill=pad_fill)
    draw.rounded_rectangle(body_box, radius=int(w * 0.10), fill=pad_fill)

    # Outline accent arc across top shoulders
    draw.rounded_rectangle(
        (int(w * 0.22), int(h * 0.47), int(w * 0.78), int(h * 0.73)),
        radius=int(w * 0.10),
        outline=pad_outline,
        width=stroke_w,
    )
    # Re-fill inner body to cover bottom overlap cleanly while keeping crisp handles
    draw.polygon(left_grip, fill=pad_fill, outline=pad_outline, width=stroke_w)
    draw.polygon(right_grip, fill=pad_fill, outline=pad_outline, width=stroke_w)
    draw.rounded_rectangle(
        (int(w * 0.24), int(h * 0.48), int(w * 0.76), int(h * 0.71)),
        radius=int(w * 0.09),
        fill=pad_fill,
    )

    # Left thumbstick (upper-left)
    ls_cx, ls_cy = int(w * 0.34), int(h * 0.58)
    ls_r = int(w * 0.055)
    draw.ellipse((ls_cx - ls_r, ls_cy - ls_r, ls_cx + ls_r, ls_cy + ls_r), fill=(15, 23, 42, 255), outline=(56, 189, 248, 255), width=max(2, int(w * 0.01)))

    # Right thumbstick (lower-right-center)
    rs_cx, rs_cy = int(w * 0.57), int(h * 0.65)
    rs_r = int(w * 0.048)
    draw.ellipse((rs_cx - rs_r, rs_cy - rs_r, rs_cx + rs_r, rs_cy + rs_r), fill=(15, 23, 42, 255), outline=(56, 189, 248, 255), width=max(2, int(w * 0.01)))

    # D-Pad (lower-left-center)
    dp_cx, dp_cy = int(w * 0.42), int(h * 0.66)
    dp_arm = int(w * 0.042)
    dp_thick = int(w * 0.017)
    draw.rounded_rectangle((dp_cx - dp_arm, dp_cy - dp_thick, dp_cx + dp_arm, dp_cy + dp_thick), radius=dp_thick // 2, fill=(148, 163, 184, 255))
    draw.rounded_rectangle((dp_cx - dp_thick, dp_cy - dp_arm, dp_cx + dp_thick, dp_cy + dp_arm), radius=dp_thick // 2, fill=(148, 163, 184, 255))

    # Colored Xbox ABXY dots (right cluster)
    abxy_cx, abxy_cy = int(w * 0.67), int(h * 0.575)
    spread = int(w * 0.044)
    dot_r = int(w * 0.020)
    dots = (
        (abxy_cx, abxy_cy + spread, (34, 197, 94, 255)),    # A - Green
        (abxy_cx + spread, abxy_cy, (239, 68, 68, 255)),    # B - Red
        (abxy_cx - spread, abxy_cy, (59, 130, 246, 255)),   # X - Blue
        (abxy_cx, abxy_cy - spread, (250, 204, 21, 255)),   # Y - Yellow
    )
    for dx, dy, color in dots:
        draw.ellipse((dx - dot_r, dy - dot_r, dx + dot_r, dy + dot_r), fill=color)

    # Center glowing X/N29 Guide dot
    gc_x, gc_y = int(w * 0.50), int(h * 0.54)
    gc_r = int(w * 0.026)
    draw.ellipse((gc_x - gc_r, gc_y - gc_r, gc_x + gc_r, gc_y + gc_r), fill=(16, 185, 129, 255), outline=(241, 245, 249, 240), width=max(1, int(w * 0.006)))

    return canvas.resize((size, size), Image.Resampling.LANCZOS)


def generate_all_icons(assets_dir: Path = _ASSETS_DIR) -> tuple[Path, Path]:
    """Writes ``n29xinput.png`` (256x256) and multi-resolution ``n29xinput.ico``."""
    assets_dir.mkdir(parents=True, exist_ok=True)
    png_path = assets_dir / "n29xinput.png"
    ico_path = assets_dir / "n29xinput.ico"

    master = render_n29xinput_icon(256)
    master.save(png_path, format="PNG")

    ico_sizes = [(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)]
    master.save(ico_path, format="ICO", sizes=ico_sizes)
    return png_path, ico_path


if __name__ == "__main__":
    png, ico = generate_all_icons()
    print(f"Generated PNG: {png} ({png.stat().st_size} bytes)")
    print(f"Generated ICO: {ico} ({ico.stat().st_size} bytes)")
