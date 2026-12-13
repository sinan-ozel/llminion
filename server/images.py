"""Image helpers: turn files referenced in the config into data URLs."""

import base64
import io
from functools import lru_cache
from pathlib import Path

from PIL import Image


@lru_cache(maxsize=64)
def image_file_to_data_url(
    path: Path, max_side: int = 512, quality: int = 60
) -> str:
    """Load an image, shrink it to ``max_side`` px, return a JPEG data URL."""
    if not path.exists():
        raise FileNotFoundError(f"Image not found: {path}")
    img = Image.open(path)
    if img.mode != "RGB":
        img = img.convert("RGB")
    img.thumbnail((max_side, max_side), Image.LANCZOS)
    buffer = io.BytesIO()
    img.save(buffer, format="JPEG", quality=quality, optimize=True)
    b64 = base64.b64encode(buffer.getvalue()).decode("ascii")
    return f"data:image/jpeg;base64,{b64}"


def resolve_image(
    base_dir: Path, image_path: str = "", image_url: str = ""
) -> str:
    """Return a URL for an image given either a path (relative to the config
    file) or a URL."""
    if image_url:
        return image_url
    return image_file_to_data_url((base_dir / image_path).resolve())


def user_message(text: str = "", images: list[str] | None = None) -> dict:
    """Build an OpenAI-style user message from text and image URLs."""
    images = images or []
    if not images:
        return {"role": "user", "content": text}
    parts: list[dict] = []
    if text:
        parts.append({"type": "text", "text": text})
    for url in images:
        parts.append({"type": "image_url", "image_url": {"url": url}})
    return {"role": "user", "content": parts}
