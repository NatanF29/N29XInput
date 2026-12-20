"""Runtime asset resolution and fallback icon generation for N29XInput."""

from __future__ import annotations

from pathlib import Path
import sys

from PIL import Image, ImageDraw


def resolve_assets_dir() -> Path:
    """Resolves the ``assets`` directory for both source and PyInstaller frozen builds."""
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            bundled = Path(meipass) / "assets"
            if bundled.is_dir():
                return bundled
        adjacent = Path(sys.executable).resolve().parent / "assets"
        if adjacent.is_dir():
            return adjacent
    return Path(__file__).resolve().parent.parent.parent / "assets"


def get_app_icon_ico_path() -> Path | None:
    candidate = resolve_assets_dir() / "n29xinput.ico"
    return candidate if candidate.is_file() else None


def get_app_icon_png_path() -> Path | None:
    candidate = resolve_assets_dir() / "n29xinput.png"
    return candidate if candidate.is_file() else None


def load_tray_icon_image(size: int = 64) -> Image.Image:
    """Loads ``n29xinput.png`` (resized if needed), or renders a clean fallback badge."""
    png_path = get_app_icon_png_path()
    if png_path is not None:
        try:
            with Image.open(png_path) as img:
                return img.convert("RGBA").resize((size, size), Image.Resampling.LANCZOS)
        except Exception:
            pass

    # Clean in-memory fallback if assets directory is absent.
    img = Image.new("RGBA", (size, size), (13, 18, 28, 255))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle(
        (2, 2, size - 3, size - 3),
        radius=size // 5,
        fill=(13, 18, 28, 255),
        outline=(16, 185, 129, 255),
        width=3,
    )
    draw.text((size // 6, size // 3), "N29", fill=(241, 245, 249, 255))
    return img
