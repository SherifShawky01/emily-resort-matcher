"""Sanitized failure bundles for diagnosing upstream layout changes."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from bs4 import BeautifulSoup

from .models import MatcherError


_SECRET_KEYS = {"coupon", "promo", "promo_code", "token", "key", "secret", "password"}


def _redact_url(url: str) -> str:
    if not url:
        return ""
    parsed = urlsplit(url)
    query = [
        (key, "REDACTED" if key.casefold() in _SECRET_KEYS else value)
        for key, value in parse_qsl(parsed.query, keep_blank_values=True)
    ]
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, urlencode(query), ""))


def _sanitize_html(html: str) -> tuple[str, dict[str, object]]:
    soup = BeautifulSoup(html, "html.parser")
    for element in soup.select("script"):
        element.decompose()
    for element in soup.select("input, textarea"):
        name = str(element.get("name", "")).casefold()
        if any(key in name for key in _SECRET_KEYS):
            if element.name == "input":
                element["value"] = "REDACTED"
            else:
                element.string = "REDACTED"
    for link in soup.select("a[href]"):
        link["href"] = _redact_url(str(link.get("href", "")))

    fingerprint = {
        "title": " ".join(soup.title.stripped_strings) if soup.title else "",
        "headings": [" ".join(node.stripped_strings) for node in soup.select("h1, h2, h3, h4")][:50],
        "room_blocks": len(soup.select("section.RoomResultBlock")),
        "rate_blocks": len(soup.select("section.RateWithOptions")),
        "image_count": len(soup.select("img")),
    }
    sanitized = str(soup)
    sanitized = re.sub(
        r"(?i)(coupon|promo(?:_code)?|token|secret|password)(\s*[=:]\s*)([^&\s<\"']+)",
        r"\1\2REDACTED",
        sanitized,
    )
    return sanitized, fingerprint


def write_diagnostic_bundle(
    output_dir: Path,
    error: MatcherError,
    *,
    url: str = "",
    html: str = "",
    screenshot: bytes | None = None,
    metadata: dict[str, object] | None = None,
) -> Path:
    """Write a redacted page snapshot and machine-readable failure context."""

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    bundle = output_dir.resolve() / f"failure-{timestamp}"
    bundle.mkdir(parents=True, exist_ok=False)
    sanitized, fingerprint = _sanitize_html(html)
    payload: dict[str, object] = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "error": error.as_dict(),
        "url": _redact_url(url),
        "fingerprint": fingerprint,
    }
    payload.update(metadata or {})
    (bundle / "metadata.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=str),
        encoding="utf-8",
    )
    if html:
        (bundle / "page.html").write_text(sanitized, encoding="utf-8")
    if screenshot:
        (bundle / "screenshot.png").write_bytes(screenshot)
    return bundle
