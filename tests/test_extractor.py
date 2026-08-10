from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from emily_matcher.extractor import extract_search_result
from emily_matcher.models import ErrorCategory, MatcherError, SearchRequest


FIXTURES = Path(__file__).parent / "fixtures"
QUERY_URL = (
    "https://www.simplebooking.it/ibe2/hotel/9544"
    "?lang=EN&cur=UAH&guests=A%2CA&in=2026-08-20&out=2026-08-22&coupon="
)
CHECKED_AT = datetime(2026, 8, 10, 12, 0, tzinfo=timezone.utc)


def request() -> SearchRequest:
    return SearchRequest(
        check_in=date(2026, 8, 20),
        check_out=date(2026, 8, 22),
        adults=2,
        currency="UAH",
    )


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def test_extracts_room_rates_capacity_amenities_and_images() -> None:
    result = extract_search_result(fixture("booking_available.html"), QUERY_URL, request(), CHECKED_AT)

    assert result.status == "available"
    assert result.context.check_in == date(2026, 8, 20)
    assert result.context.check_out == date(2026, 8, 22)
    assert result.context.adults == 2
    assert result.context.currency == "UAH"
    assert result.context.checked_at == CHECKED_AT

    room = result.offers[0]
    assert room.name == "Deluxe Lake View"
    assert room.area_sqm == Decimal("66")
    assert room.max_adults == 3
    assert room.amenities >= {"air_conditioning", "terrace", "lake_view", "free_wi-fi"}
    assert room.inventory_message == "Only 2 left"
    assert [str(url) for url in room.images] == [
        "https://cdn.example.test/deluxe-1.jpg",
        "https://cdn.example.test/deluxe-2.jpg",
    ]

    assert len(room.rates) == 2
    flexible, non_refundable = room.rates
    assert flexible.name == "Best Rate Guaranteed"
    assert flexible.price == Decimal("54700")
    assert flexible.currency == "UAH"
    assert flexible.refundable is True
    assert flexible.meals == ["Breakfast Included"]
    assert non_refundable.price == Decimal("49900")
    assert non_refundable.refundable is False


def test_extracts_definitive_no_availability() -> None:
    result = extract_search_result(
        fixture("booking_no_availability.html"), QUERY_URL, request(), CHECKED_AT
    )

    assert result.status == "no_availability"
    assert result.offers == []


def test_extracts_ukrainian_price_with_nonbreaking_thousands_and_suffix_symbol() -> None:
    html = fixture("booking_available.html").replace(
        "₴ <span>54,700</span>",
        "<span>54&nbsp;700</span> ₴",
        1,
    )
    ukrainian_request = request().model_copy(update={"language": "uk"})
    ukrainian_url = QUERY_URL.replace("lang=EN", "lang=UK")

    result = extract_search_result(html, ukrainian_url, ukrainian_request, CHECKED_AT)

    assert result.offers[0].rates[0].price == Decimal("54700")


def test_rejects_response_for_different_search_context() -> None:
    wrong_url = QUERY_URL.replace("out=2026-08-22", "out=2026-08-23")

    with pytest.raises(MatcherError) as raised:
        extract_search_result(fixture("booking_available.html"), wrong_url, request(), CHECKED_AT)

    assert raised.value.category == ErrorCategory.EXTRACTION


def test_rejects_incomplete_or_changed_markup() -> None:
    html = "<html><head><title>Emily Resort</title></head><body>Loading...</body></html>"

    with pytest.raises(MatcherError) as raised:
        extract_search_result(html, QUERY_URL, request(), CHECKED_AT)

    assert raised.value.category == ErrorCategory.EXTRACTION
