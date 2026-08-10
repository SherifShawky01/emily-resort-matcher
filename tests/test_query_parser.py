from datetime import date

import pytest

from emily_matcher.models import ErrorCategory, MatcherError
from emily_matcher.query_parser import parse_query


TODAY = date(2026, 8, 10)


def test_parses_english_query() -> None:
    request = parse_query(
        "Two adults, August 20-22 2026, lake view, refundable, under 60000 UAH",
        today=TODAY,
    )

    assert request.check_in == date(2026, 8, 20)
    assert request.check_out == date(2026, 8, 22)
    assert request.adults == 2
    assert request.budget == 60000
    assert request.language == "en"
    assert {"lake_view", "refundable"} <= request.preferences


def test_parses_ukrainian_query() -> None:
    request = parse_query(
        "2 дорослих, 20-22 серпня 2026, вид на озеро, зі сніданком",
        today=TODAY,
    )

    assert request.check_in == date(2026, 8, 20)
    assert request.check_out == date(2026, 8, 22)
    assert request.adults == 2
    assert request.language == "uk"
    assert {"lake_view", "breakfast"} <= request.preferences


def test_parses_iso_dates_children_rooms_and_promo() -> None:
    request = parse_query(
        "2026-09-01 to 2026-09-05, 2 adults, 1 child age 7, 2 rooms, promo SUMMER",
        today=TODAY,
    )

    assert request.check_in == date(2026, 9, 1)
    assert request.check_out == date(2026, 9, 5)
    assert request.children == 1
    assert request.child_ages == [7]
    assert request.rooms == 2
    assert request.promo_code == "SUMMER"


def test_explicit_overrides_win() -> None:
    request = parse_query(
        "2 adults, August 20-22 2026",
        overrides={"adults": 3, "currency": "EUR"},
        today=TODAY,
    )

    assert request.adults == 3
    assert request.currency == "EUR"


def test_required_phrase_becomes_hard_requirement() -> None:
    request = parse_query(
        "2 adults, August 20-22 2026, must have lake view and breakfast",
        today=TODAY,
    )

    assert {"lake_view", "breakfast"} <= request.requirements


def test_missing_dates_fail_with_structured_error() -> None:
    with pytest.raises(MatcherError) as caught:
        parse_query("Two adults with lake view", today=TODAY)

    assert caught.value.category == ErrorCategory.VALIDATION
    assert "date" in caught.value.message.lower()


def test_past_checkin_is_rejected() -> None:
    with pytest.raises(MatcherError, match="past"):
        parse_query("2 adults, August 1-3 2026", today=TODAY)

