import csv
import io
import json
from datetime import date, datetime, timezone

from emily_matcher.formatter import format_csv, format_json, format_text
from emily_matcher.matcher import rank_offers
from emily_matcher.models import RatePlan, RoomOffer, SearchContext, SearchRequest, SearchResult


NOW = datetime(2026, 8, 10, tzinfo=timezone.utc)


def result() -> tuple[SearchRequest, SearchResult]:
    request = SearchRequest(
        check_in=date(2027, 8, 20),
        check_out=date(2027, 8, 22),
        adults=2,
        preferences={"lake_view", "refundable"},
    )
    context = SearchContext(
        check_in=request.check_in,
        check_out=request.check_out,
        nights=2,
        adults=2,
        children=0,
        rooms=1,
        currency="UAH",
        query_url="https://www.simplebooking.it/ibe2/hotel/9544?in=2027-08-20",
        checked_at=NOW,
    )
    offer = RoomOffer(
        name="Deluxe Lake View",
        amenities={"lake_view", "balcony"},
        images=["https://images.example.test/lake.jpg"],
        rates=[
            RatePlan(
                name="Best Rate Guaranteed",
                price=54_700,
                currency="UAH",
                refundable=True,
                meals=["Breakfast Included"],
                booking_url="https://www.simplebooking.it/ibe2/hotel/9544?in=2027-08-20",
                checked_at=NOW,
            ),
            RatePlan(name="Not Refundable", price=49_900, currency="UAH", refundable=False, checked_at=NOW),
        ],
        source_order=0,
    )
    search_result = SearchResult(status="available", context=context, offers=[offer])
    search_result.ranked = rank_offers(request, search_result.offers)
    return request, search_result


def test_json_has_stable_context_offers_and_ranking() -> None:
    _request, current = result()

    payload = json.loads(format_json(current))

    assert payload["status"] == "available"
    assert payload["context"]["check_in"] == "2027-08-20"
    assert payload["offers"][0]["rates"][0]["price"] == "54700"
    assert payload["ranked"][0]["offer"]["name"] == "Deluxe Lake View"


def test_csv_emits_one_row_per_rate() -> None:
    _request, current = result()

    rows = list(csv.DictReader(io.StringIO(format_csv(current))))

    assert len(rows) == 2
    assert rows[0]["room_name"] == "Deluxe Lake View"
    assert rows[0]["rate_name"] == "Best Rate Guaranteed"
    assert rows[1]["price"] == "49900"


def test_text_includes_timestamp_context_price_and_image() -> None:
    _request, current = result()

    output = format_text(current)

    assert "Live result checked" in output
    assert "20 Aug 2027" in output
    assert "Deluxe Lake View" in output
    assert "54,700 UAH" in output
    assert "https://images.example.test/lake.jpg" in output
