"""Bounded, content-validated downloads for public room galleries."""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

import httpx

from .models import SearchResult


MAX_IMAGE_BYTES = 20 * 1024 * 1024
_CONTENT_EXTENSIONS = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
}


@dataclass(frozen=True, slots=True)
class ImageDownload:
    url: str
    status: str
    path: str | None = None
    sha256: str = ""
    byte_count: int = 0
    error: str = ""


@dataclass(frozen=True, slots=True)
class _FetchedImage:
    url: str
    content: bytes | None = None
    extension: str = ""
    sha256: str = ""
    error: str = ""


def _safe_name(value: str, fallback: str = "room") -> str:
    normalized = unicodedata.normalize("NFKD", value)
    slug = re.sub(r"[^\w-]+", "-", normalized, flags=re.UNICODE).strip("-_.")
    return (slug or fallback)[:80]


def _fetch(client: httpx.Client, raw_url: object) -> _FetchedImage:
    url = str(raw_url)
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return _FetchedImage(url=url, error="Only HTTP(S) image URLs are accepted")
    try:
        with client.stream("GET", url) as response:
            response.raise_for_status()
            content_type = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
            extension = _CONTENT_EXTENSIONS.get(content_type)
            if extension is None:
                return _FetchedImage(url=url, error=f"Unsupported image content type: {content_type or 'missing'}")
            declared = response.headers.get("content-length")
            if declared and int(declared) > MAX_IMAGE_BYTES:
                return _FetchedImage(url=url, error="Image exceeds the 20 MiB limit")
            chunks: list[bytes] = []
            total = 0
            digest = hashlib.sha256()
            for chunk in response.iter_bytes():
                total += len(chunk)
                if total > MAX_IMAGE_BYTES:
                    return _FetchedImage(url=url, error="Image exceeds the 20 MiB limit")
                chunks.append(chunk)
                digest.update(chunk)
            if total == 0:
                return _FetchedImage(url=url, error="Image response was empty")
            return _FetchedImage(
                url=url,
                content=b"".join(chunks),
                extension=extension,
                sha256=digest.hexdigest(),
            )
    except (httpx.HTTPError, OSError, ValueError) as exc:
        return _FetchedImage(url=url, error=f"Image download failed: {exc}")


def _atomic_write(path: Path, content: bytes) -> None:
    descriptor, temporary = tempfile.mkstemp(prefix=".image-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except Exception:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


def download_galleries(
    result: SearchResult,
    output_dir: Path,
    *,
    client: httpx.Client | None = None,
    max_workers: int = 4,
) -> dict[str, list[ImageDownload]]:
    """Download every exposed gallery URL while preserving per-image failures."""

    root = output_dir.resolve()
    root.mkdir(parents=True, exist_ok=True)
    owns_client = client is None
    active_client = client or httpx.Client(
        follow_redirects=True,
        max_redirects=5,
        timeout=httpx.Timeout(20.0, connect=10.0),
        headers={"User-Agent": "EmilyResortMatcher/1.0 (+read-only public gallery downloader)"},
    )
    galleries: dict[str, list[ImageDownload]] = {}
    known_hashes: dict[str, Path] = {}
    try:
        for offer in result.offers:
            key = offer.name
            if key in galleries:
                key = f"{offer.name} #{offer.source_order + 1}"
            room_dir = (root / f"{offer.source_order + 1:02d}-{_safe_name(offer.name)}").resolve()
            if not room_dir.is_relative_to(root):
                raise ValueError("Generated image directory escaped the requested output directory")
            room_dir.mkdir(parents=True, exist_ok=True)

            urls = list(dict.fromkeys(offer.images))
            with ThreadPoolExecutor(max_workers=max(1, min(max_workers, 8))) as pool:
                fetched = list(pool.map(lambda url: _fetch(active_client, url), urls))

            entries: list[ImageDownload] = []
            for index, item in enumerate(fetched, start=1):
                if item.error or item.content is None:
                    entries.append(ImageDownload(url=item.url, status="failed", error=item.error))
                    continue
                existing = known_hashes.get(item.sha256)
                if existing is not None:
                    entries.append(
                        ImageDownload(
                            url=item.url,
                            status="downloaded",
                            path=str(existing),
                            sha256=item.sha256,
                            byte_count=len(item.content),
                        )
                    )
                    continue
                target = (room_dir / f"{index:02d}-{item.sha256[:12]}{item.extension}").resolve()
                if not target.is_relative_to(root):
                    raise ValueError("Generated image path escaped the requested output directory")
                if not target.exists():
                    _atomic_write(target, item.content)
                known_hashes[item.sha256] = target
                entries.append(
                    ImageDownload(
                        url=item.url,
                        status="downloaded",
                        path=str(target),
                        sha256=item.sha256,
                        byte_count=len(item.content),
                    )
                )
            galleries[key] = entries
    finally:
        if owns_client:
            active_client.close()
    return galleries
