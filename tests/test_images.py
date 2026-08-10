from datetime import date, datetime, timezone
from pathlib import Path

import httpx

from emily_matcher.images import download_galleries
from emily_matcher.models import RatePlan, RoomOffer, SearchContext, SearchResult


NOW = datetime(2026, 8, 10, tzinfo=timezone.utc)


def result() -> SearchResult:
    context = SearchContext(
        check_in=date(2026, 8, 20),
        check_out=date(2026, 8, 22),
        nights=2,
        adults=2,
        children=0,
        rooms=1,
        currency="UAH",
        query_url="https://www.simplebooking.it/ibe2/hotel/9544?in=2026-08-20",
        checked_at=NOW,
    )
    offer = RoomOffer(
        name="../../Deluxe Lake View",
        images=[
            "https://images.example.test/one.jpg",
            "https://images.example.test/duplicate.jpg",
            "https://images.example.test/not-image",
            "https://images.example.test/too-large.jpg",
        ],
        rates=[RatePlan(name="Flexible", price=100, currency="UAH", checked_at=NOW)],
        source_order=0,
    )
    return SearchResult(status="available", context=context, offers=[offer])


def handler(request: httpx.Request) -> httpx.Response:
    if request.url.path in {"/one.jpg", "/duplicate.jpg"}:
        return httpx.Response(200, headers={"content-type": "image/jpeg"}, content=b"jpeg-content")
    if request.url.path == "/too-large.jpg":
        return httpx.Response(
            200,
            headers={"content-type": "image/jpeg", "content-length": str(20 * 1024 * 1024 + 1)},
            content=b"x",
        )
    return httpx.Response(200, headers={"content-type": "text/html"}, content=b"not an image")


def test_downloads_images_safely_deduplicates_bytes_and_preserves_failures(tmp_path: Path) -> None:
    client = httpx.Client(transport=httpx.MockTransport(handler))

    downloads = download_galleries(result(), tmp_path, client=client)

    items = downloads["../../Deluxe Lake View"]
    successful = [item for item in items if item.status == "downloaded"]
    failed = [item for item in items if item.status == "failed"]
    assert len(successful) == 2
    assert successful[0].path == successful[1].path
    assert len(list(tmp_path.rglob("*.jpg"))) == 1
    assert len(failed) == 2
    assert any("content type" in item.error.lower() for item in failed)
    assert any("20 MiB" in item.error for item in failed)
    assert all(Path(item.path).resolve().is_relative_to(tmp_path.resolve()) for item in successful)


def test_rejects_non_http_image_urls_without_requesting_them(tmp_path: Path) -> None:
    current = result()
    current.offers[0].images = ["https://images.example.test/one.jpg"]
    # Pydantic prevents invalid schemes in normal results; this checks a tampered runtime object.
    current.offers[0].images[0] = "file:///etc/passwd"  # type: ignore[list-item]
    client = httpx.Client(transport=httpx.MockTransport(handler))

    items = download_galleries(current, tmp_path, client=client)["../../Deluxe Lake View"]

    assert items[0].status == "failed"
    assert "HTTP(S)" in items[0].error
