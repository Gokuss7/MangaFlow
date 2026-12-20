import os
from typing import Optional
from urllib.parse import urlparse

import requests

from . import database

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
}
MAX_COVER_BYTES = 10 * 1024 * 1024  # 10 MB

CONTENT_TYPE_EXT = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
}


def get_covers_dir() -> str:
    data_dir = os.getenv("DATA_DIR", database.DATA_DIR)
    covers_dir = os.path.join(data_dir, "covers")
    os.makedirs(covers_dir, exist_ok=True)
    return covers_dir


def is_local_cover(url: Optional[str]) -> bool:
    return bool(url and str(url).startswith("/covers/"))


def cache_cover_image(manga_id: str, image_url: str) -> Optional[str]:
    """
    Downloads an external cover image URL into /app/data/covers/<manga_id>.<ext>
    and returns the local URL path '/covers/<manga_id>.<ext>'.
    Returns None if download fails (caller can keep original URL).
    """
    if not image_url or is_local_cover(image_url):
        return image_url
    if not image_url.startswith(("http://", "https://")):
        return None

    try:
        resp = requests.get(image_url, headers=HEADERS, timeout=15, stream=True)
        if resp.status_code != 200:
            resp.close()
            return None

        ctype = (resp.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        ext = CONTENT_TYPE_EXT.get(ctype)
        if not ext:
            path_ext = os.path.splitext(urlparse(image_url).path)[1].lower()
            ext = path_ext if path_ext in (".jpg", ".jpeg", ".png", ".webp", ".gif") else ".jpg"
            if ext == ".jpeg":
                ext = ".jpg"

        chunks = []
        total = 0
        for chunk in resp.iter_content(chunk_size=16384):
            if not chunk:
                continue
            total += len(chunk)
            if total > MAX_COVER_BYTES:
                resp.close()
                return None
            chunks.append(chunk)
        resp.close()

        if total < 256:
            return None

        covers_dir = get_covers_dir()
        # Clean up any previous extension for this manga_id
        delete_cached_cover(manga_id)

        filename = f"{manga_id}{ext}"
        filepath = os.path.join(covers_dir, filename)
        with open(filepath, "wb") as f:
            for c in chunks:
                f.write(c)

        return f"/covers/{filename}"
    except Exception:
        return None


def delete_cached_cover(manga_id: str) -> None:
    covers_dir = get_covers_dir()
    for ext in (".jpg", ".jpeg", ".png", ".webp", ".gif"):
        path = os.path.join(covers_dir, f"{manga_id}{ext}")
        if os.path.exists(path):
            try:
                os.remove(path)
            except Exception:
                pass
