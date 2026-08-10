import os
from datetime import date
from pathlib import Path

import pytest

from emily_matcher.booking_client import BookingClient
from emily_matcher.cache import DiskCache
from emily_matcher.images import download_galleries
from emily_matcher.models import SearchRequest


pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(
        os.getenv("EMILY_LIVE_TESTS") != "1",
        reason="Set EMILY_LIVE_TESTS=1 to query the public booking engine",
    ),
]


@pytest.mark.parametrize(
    "search_request",
    [
        SearchRequest(check_in=date(2026, 8, 20), check_out=date(2026, 8, 22), adults=2),
        SearchRequest(
            check_in=date(2026, 8, 20),
            check_out=date(2026, 8, 22),
            adults=2,
            children=1,
            child_ages=[7],
        ),
        SearchRequest(check_in=date(2026, 8, 25), check_out=date(2026, 8, 27), adults=1),
    ],
    ids=["two-adults", "family", "alternative-dates"],
)
def test_live_public_search_is_verified_and_read_only(search_request: SearchRequest, tmp_path: Path) -> None:
    client = BookingClient(
        cache=DiskCache(tmp_path / "cache", ttl_seconds=300),
        minimum_delay_seconds=0,
    )

    result = client.search(search_request, fresh=True, timeout_seconds=45)

    assert result.status in {"available", "no_availability"}
    assert result.context.hotel_id == 9544
    assert result.context.check_in == search_request.check_in
    assert result.context.check_out == search_request.check_out
    assert result.context.adults == search_request.adults
    assert result.context.children == search_request.children
    assert result.context.child_ages == search_request.child_ages
    assert result.context.rooms == search_request.rooms
    assert result.context.currency == search_request.currency
    if result.status == "available":
        assert result.offers
        assert all(offer.rates for offer in result.offers)
        assert all(rate.price > 0 for offer in result.offers for rate in offer.rates)
        assert all(rate.currency == search_request.currency for offer in result.offers for rate in offer.rates)
        assert all(
            str(image).startswith(("https://", "http://"))
            for offer in result.offers
            for image in offer.images
        )


def test_live_representative_public_image_download(tmp_path: Path) -> None:
    request = SearchRequest(check_in=date(2026, 8, 20), check_out=date(2026, 8, 22), adults=2)
    result = BookingClient(
        cache=DiskCache(tmp_path / "cache", ttl_seconds=300),
        minimum_delay_seconds=0,
    ).search(request, fresh=True, timeout_seconds=45)
    if result.status == "no_availability" or not result.offers[0].images:
        pytest.skip("The verified live result exposed no image")

    sample = result.model_copy(deep=True)
    sample.offers = [sample.offers[0]]
    sample.offers[0].images = [sample.offers[0].images[0]]
    downloads = download_galleries(sample, tmp_path / "images")
    item = downloads[sample.offers[0].name][0]

    assert item.status == "downloaded", item.error
    assert item.byte_count > 0
    assert item.path is not None and Path(item.path).is_file()


def test_live_ukrainian_search_collects_lazy_gallery_images(tmp_path: Path) -> None:
    request = SearchRequest(
        check_in=date(2026, 8, 20),
        check_out=date(2026, 8, 22),
        adults=2,
        language="uk",
    )
    result = BookingClient(
        cache=DiskCache(tmp_path / "cache", ttl_seconds=300),
        minimum_delay_seconds=0,
    ).search(request, fresh=True, timeout_seconds=45)

    if result.status == "no_availability":
        pytest.skip("The verified Ukrainian live result has no available rooms")
    assert any(len(offer.images) > 3 for offer in result.offers)
