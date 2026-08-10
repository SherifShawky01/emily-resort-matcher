from datetime import date, datetime, timezone

import pytest
from pydantic import ValidationError

from emily_matcher.models import RatePlan, SearchRequest


def test_search_request_rejects_checkout_before_checkin() -> None:
    with pytest.raises(ValidationError):
        SearchRequest(
            check_in=date(2026, 8, 22),
            check_out=date(2026, 8, 20),
            adults=2,
        )


def test_search_request_requires_one_age_per_child() -> None:
    with pytest.raises(ValidationError):
        SearchRequest(
            check_in=date(2026, 8, 20),
            check_out=date(2026, 8, 22),
            adults=2,
            children=1,
        )


def test_search_request_normalizes_currency_and_preferences() -> None:
    request = SearchRequest(
        check_in=date(2026, 8, 20),
        check_out=date(2026, 8, 22),
        adults=2,
        currency="uah",
        preferences={" Lake View ", "breakfast"},
    )

    assert request.currency == "UAH"
    assert request.preferences == {"lake_view", "breakfast"}
    assert request.nights == 2


def test_rate_plan_rejects_non_positive_prices() -> None:
    with pytest.raises(ValidationError):
        RatePlan(
            name="Best Rate Guaranteed",
            price=0,
            currency="UAH",
            checked_at=datetime.now(timezone.utc),
        )

