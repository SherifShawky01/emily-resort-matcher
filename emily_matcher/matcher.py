"""Hard filtering and explainable, deterministic offer ranking."""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Iterable

from rapidfuzz.fuzz import partial_ratio

from .models import RankedOffer, RatePlan, RoomOffer, SearchRequest


_WEIGHTS = {
    "price": 0.30,
    "amenities": 0.25,
    "room": 0.20,
    "capacity": 0.15,
    "rate": 0.10,
}
_RATE_FEATURES = {"refundable", "non_refundable", "breakfast"}
_ROOM_FEATURES = {
    "lake_view",
    "forest_view",
    "city_view",
    "mountain_view",
    "cottage",
    "suite",
    "apartment",
    "king_bed",
    "twin_beds",
}


def _words(value: str) -> str:
    return re.sub(r"[^\w]+", " ", value.casefold().replace("_", " ")).strip()


def _room_corpus(offer: RoomOffer) -> str:
    values = [
        offer.name,
        offer.description,
        offer.bed_info,
        *offer.amenities,
        *offer.inclusions,
    ]
    return _words(" ".join(values))


def _feature_score(feature: str, offer: RoomOffer) -> float:
    target = _words(feature)
    exact_values = {_words(value) for value in offer.amenities | set(offer.inclusions)}
    if target in exact_values:
        return 1.0
    corpus = _room_corpus(offer)
    if target and target in corpus:
        return 1.0
    similarity = partial_ratio(target, corpus) / 100 if target and corpus else 0.0
    return similarity if similarity >= 0.80 else 0.0


def _rate_has(feature: str, rate: RatePlan) -> bool:
    if feature == "refundable":
        return rate.refundable is True
    if feature == "non_refundable":
        return rate.refundable is False
    if feature == "breakfast":
        return "breakfast" in _words(" ".join([*rate.meals, *rate.inclusions]))
    return False


def _rate_compatible(rate: RatePlan, requirements: set[str], budget: object | None) -> bool:
    if budget is not None and rate.price > budget:
        return False
    return all(_rate_has(feature, rate) for feature in requirements & _RATE_FEATURES)


def _room_compatible(request: SearchRequest, offer: RoomOffer) -> bool:
    adults_per_room = math.ceil(request.adults / request.rooms)
    children_per_room = math.ceil(request.children / request.rooms) if request.children else 0
    if offer.max_adults is not None and offer.max_adults < adults_per_room:
        return False
    if children_per_room and offer.max_children is not None and offer.max_children < children_per_room:
        return False

    room_requirements = request.requirements - _RATE_FEATURES
    return all(_feature_score(feature, offer) >= 0.99 for feature in room_requirements)


def _select_rate(request: SearchRequest, offer: RoomOffer) -> RatePlan | None:
    candidates = [
        rate
        for rate in offer.rates
        if rate.currency == request.currency
        and _rate_compatible(rate, request.requirements, request.budget)
    ]
    if not candidates:
        return None

    soft_rate = request.preferences & _RATE_FEATURES
    return min(
        candidates,
        key=lambda rate: (
            -sum(_rate_has(feature, rate) for feature in soft_rate),
            rate.price,
            _words(rate.name),
        ),
    )


def _ratio(features: Iterable[str], predicate: Callable[[str], float]) -> tuple[float, list[str]]:
    requested = sorted(set(features))
    if not requested:
        return 0.0, []
    scores = [float(predicate(feature)) for feature in requested]
    unmet = [feature for feature, score in zip(requested, scores, strict=True) if score < 0.99]
    return sum(scores) / len(scores), unmet


def _rank_one(request: SearchRequest, offer: RoomOffer, rate: RatePlan) -> RankedOffer:
    all_features = request.requirements | request.preferences
    amenity_features = all_features - _RATE_FEATURES - _ROOM_FEATURES
    room_features = all_features & _ROOM_FEATURES
    rate_features = all_features & _RATE_FEATURES

    amenity_score, unmet_amenities = _ratio(
        amenity_features, lambda feature: _feature_score(feature, offer)
    )
    room_score, unmet_room = _ratio(room_features, lambda feature: _feature_score(feature, offer))
    rate_score, unmet_rate = _ratio(rate_features, lambda feature: 1.0 if _rate_has(feature, rate) else 0.0)

    adults_per_room = math.ceil(request.adults / request.rooms)
    if offer.max_adults is None:
        capacity_score = 0.0
        capacity_active = False
    else:
        spare = max(0, offer.max_adults - adults_per_room)
        capacity_score = max(0.75, 1.0 - spare * 0.05)
        capacity_active = True

    price_active = request.budget is not None
    price_score = (
        max(0.0, 1.0 - float(rate.price / request.budget) * 0.5)
        if request.budget is not None
        else 0.0
    )
    breakdown = {
        "price": round(price_score, 6),
        "amenities": round(amenity_score, 6),
        "room": round(room_score, 6),
        "capacity": round(capacity_score, 6),
        "rate": round(rate_score, 6),
    }
    active = {
        "price": price_active,
        "amenities": bool(amenity_features),
        "room": bool(room_features),
        "capacity": capacity_active,
        "rate": bool(rate_features),
    }
    active_weight = sum(_WEIGHTS[key] for key, enabled in active.items() if enabled)
    score = (
        sum(_WEIGHTS[key] * breakdown[key] for key, enabled in active.items() if enabled)
        / active_weight
        if active_weight
        else 1.0
    )

    reasons: list[str] = []
    if price_active:
        reasons.append(f"Total {rate.price:g} {rate.currency} is within the {request.budget:g} budget")
    matched_features = sorted(
        feature
        for feature in all_features
        if feature not in {*unmet_amenities, *unmet_room, *unmet_rate}
    )
    if matched_features:
        reasons.append("Matches " + ", ".join(feature.replace("_", " ") for feature in matched_features))
    if capacity_active:
        reasons.append(f"Capacity supports {adults_per_room} adult(s) per room")
    if not reasons:
        reasons.append("Meets all verified hard constraints")

    unmet_soft = sorted(
        request.preferences & set([*unmet_amenities, *unmet_room, *unmet_rate])
    )
    return RankedOffer(
        offer=offer,
        selected_rate=rate,
        score=round(score, 6),
        breakdown=breakdown,
        reasons=reasons,
        unmet_preferences=unmet_soft,
    )


def rank_offers(request: SearchRequest, offers: list[RoomOffer]) -> list[RankedOffer]:
    """Remove incompatible offers, select the best rate, and rank remaining rooms."""

    ranked: list[RankedOffer] = []
    for offer in offers:
        if not _room_compatible(request, offer):
            continue
        selected_rate = _select_rate(request, offer)
        if selected_rate is None:
            continue
        ranked.append(_rank_one(request, offer, selected_rate))

    return sorted(
        ranked,
        key=lambda item: (-item.score, item.offer.source_order, _words(item.offer.name)),
    )
