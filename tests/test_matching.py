from datetime import date, datetime, timezone
from decimal import Decimal

from emily_matcher.matcher import rank_offers
from emily_matcher.models import RatePlan, RoomOffer, SearchRequest


NOW = datetime(2026, 8, 10, tzinfo=timezone.utc)


def rate(
    name: str,
    price: int,
    *,
    refundable: bool | None = None,
    breakfast: bool = False,
) -> RatePlan:
    return RatePlan(
        name=name,
        price=Decimal(price),
        currency="UAH",
        refundable=refundable,
        meals=["Breakfast Included"] if breakfast else [],
        checked_at=NOW,
    )


def room(
    name: str,
    price: int,
    *,
    amenities: set[str] | None = None,
    refundable: bool | None = None,
    breakfast: bool = False,
    max_adults: int = 2,
    source_order: int = 0,
    extra_rates: list[RatePlan] | None = None,
) -> RoomOffer:
    rates = [rate("Public rate", price, refundable=refundable, breakfast=breakfast)]
    rates.extend(extra_rates or [])
    return RoomOffer(
        name=name,
        amenities=amenities or set(),
        max_adults=max_adults,
        rates=rates,
        source_order=source_order,
    )


def request(**changes: object) -> SearchRequest:
    values = {
        "check_in": date(2026, 8, 20),
        "check_out": date(2026, 8, 22),
        "adults": 2,
    }
    values.update(changes)
    return SearchRequest(**values)


def test_required_lake_view_filters_nonmatching_rooms() -> None:
    lake = room("Deluxe Lake View", 54_700, amenities={"lake_view"}, source_order=1)
    forest = room("Forest Room", 30_000, amenities={"forest_view"})

    ranked = rank_offers(request(requirements={"lake_view"}), [forest, lake])

    assert [item.offer.name for item in ranked] == ["Deluxe Lake View"]


def test_required_refundable_and_breakfast_choose_compatible_rate() -> None:
    offer = room(
        "Superior",
        30_000,
        refundable=False,
        extra_rates=[rate("Flexible breakfast", 34_000, refundable=True, breakfast=True)],
    )

    ranked = rank_offers(
        request(requirements={"refundable", "breakfast"}),
        [offer],
    )

    assert ranked[0].selected_rate.name == "Flexible breakfast"


def test_budget_and_capacity_are_hard_constraints() -> None:
    too_expensive = room("Suite", 70_000, max_adults=3)
    too_small = room("Single", 20_000, max_adults=1, source_order=1)
    valid = room("Superior", 40_000, max_adults=2, source_order=2)

    ranked = rank_offers(request(budget=50_000), [too_expensive, too_small, valid])

    assert [item.offer.name for item in ranked] == ["Superior"]


def test_preferred_refundable_rate_can_outrank_cheaper_nonrefundable_room() -> None:
    cheaper = room("Economy", 30_000, refundable=False)
    flexible = room("Flexible Superior", 34_000, refundable=True, source_order=1)

    ranked = rank_offers(request(preferences={"refundable"}), [cheaper, flexible])

    assert ranked[0].offer.name == "Flexible Superior"
    assert "refundable" in " ".join(ranked[0].reasons).casefold()
    assert ranked[1].unmet_preferences == ["refundable"]


def test_soft_amenities_produce_explainable_component_scores() -> None:
    lake_balcony = room("Lake Deluxe", 50_000, amenities={"balcony", "terrace"})
    lake_only = room("Lake Standard", 40_000, amenities={"terrace"}, source_order=1)

    ranked = rank_offers(
        request(preferences={"terrace", "balcony"}),
        [lake_only, lake_balcony],
    )

    assert ranked[0].offer.name == "Lake Deluxe"
    assert ranked[0].breakdown["amenities"] == 1.0
    assert ranked[1].breakdown["amenities"] == 0.5
    assert ranked[1].unmet_preferences == ["balcony"]


def test_ties_use_source_order_then_normalized_name() -> None:
    second = room("Beta", 30_000, source_order=1)
    first = room("Zulu", 30_000, source_order=0)

    ranked = rank_offers(request(), [second, first])

    assert [item.offer.name for item in ranked] == ["Zulu", "Beta"]
