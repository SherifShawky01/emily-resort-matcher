"""Small content-addressed disk cache for verified live search results."""

from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path

from .models import SearchRequest, SearchResult


class DiskCache:
    def __init__(self, directory: Path, ttl_seconds: int = 300):
        self.directory = Path(directory)
        self.ttl_seconds = ttl_seconds

    def key_for(self, request: SearchRequest) -> str:
        payload = {
            "hotel_id": 9544,
            "check_in": request.check_in.isoformat(),
            "check_out": request.check_out.isoformat(),
            "adults": request.adults,
            "children": request.children,
            "child_ages": request.child_ages,
            "rooms": request.rooms,
            "currency": request.currency,
            "promo_code": request.promo_code,
            "language": request.language,
        }
        raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()

    def _path(self, request: SearchRequest) -> Path:
        return self.directory / f"{self.key_for(request)}.json"

    def get(self, request: SearchRequest) -> SearchResult | None:
        path = self._path(request)
        try:
            stat = path.stat()
            if time.time() - stat.st_mtime > self.ttl_seconds:
                path.unlink(missing_ok=True)
                return None
            result = SearchResult.model_validate_json(path.read_text(encoding="utf-8"))
        except (FileNotFoundError, OSError, ValueError):
            return None

        context = result.context.model_copy(update={"cached": True})
        return result.model_copy(update={"context": context})

    def put(self, request: SearchRequest, result: SearchResult) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        path = self._path(request)
        temporary = path.with_suffix(f".{os.getpid()}.tmp")
        temporary.write_text(result.model_dump_json(indent=2), encoding="utf-8")
        temporary.replace(path)
