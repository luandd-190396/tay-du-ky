from __future__ import annotations

from pathlib import Path

from PIL import Image

LOGO_FILE_NAME = "logo.png"
APP_ICON_FILE_NAME = "app.ico"
ICON_SIZES = [(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]


def logo_png_path(images_dir: Path) -> Path:
    return images_dir / LOGO_FILE_NAME


def app_ico_path(images_dir: Path) -> Path:
    return images_dir / APP_ICON_FILE_NAME


def generate_app_icon(images_dir: Path) -> Path:
    png_path = logo_png_path(images_dir)
    ico_path = app_ico_path(images_dir)
    if not png_path.exists():
        raise FileNotFoundError(f"Missing logo file: {png_path}")

    source = Image.open(png_path).convert("RGBA")
    ico_path.parent.mkdir(parents=True, exist_ok=True)
    # Pillow embeds all sizes only when saving from the source image with `sizes=`.
    source.save(ico_path, format="ICO", sizes=ICON_SIZES)
    return ico_path


def resolve_app_icon_path(images_dir: Path, *, auto_generate: bool = True) -> Path | None:
    ico_path = app_ico_path(images_dir)
    if ico_path.exists():
        return ico_path

    png_path = logo_png_path(images_dir)
    if auto_generate and png_path.exists():
        try:
            return generate_app_icon(images_dir)
        except OSError:
            return png_path

    return png_path if png_path.exists() else None
