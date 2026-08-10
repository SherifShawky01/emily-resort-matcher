"""Conservative extraction of verified SimpleBooking search results."""

from __future__ import annotations

import re
from datetime import datetime
from decimal import Decimal, InvalidOperation
from urllib.parse import parse_qs, urlparse

from bs4 import BeautifulSoup, Tag

from .models import (
    ErrorCategory,
    MatcherError,
    RatePlan,
    RoomOffer,
    SearchContext,
    SearchRequest,
    SearchResult,
)


_NO_AVAILABILITY_MARKERS = (
    "no availability",
    "no rooms available",
    "not available for the selected dates",
    "немає вільних",
    "немає доступних",
    "відсутні вільні",
)
_BLOCKED_MARKERS = ("captcha", "access denied", "verify you are human", "temporarily blocked")
_CURRENCY_SYMBOLS = {"UAH": "₴", "EUR": "€", "USD": "$", "GBP": "£"}
_AMENITIES = {
    "air conditioning": "air_conditioning",
    "кондиціонер": "air_conditioning",
    "soundproofing": "soundproofing",
    "звукоізоляція": "soundproofing",
    "balcony": "balcony",
    "балкон": "balcony",
    "terrace": "terrace",
    "тераса": "terrace",
    "lake view": "lake_view",
    "вид на озеро": "lake_view",
    "free wi-fi": "free_wi-fi",
    "free wifi": "free_wi-fi",
    "безкоштовний wi-fi": "free_wi-fi",
    "kitchen": "kitchen",
    "кухня": "kitchen",
    "bathtub": "bathtub",
    "ванна": "bathtub",
    "shower": "shower",
    "душ": "shower",
}


def _fail(message: str, **details: object) -> MatcherError:
    return MatcherError(ErrorCategory.EXTRACTION, message, details=details)


def _verify_context(final_url: str, request: SearchRequest) -> None:
    parsed = urlparse(final_url)
    if parsed.netloc.lower() != "www.simplebooking.it" or parsed.path.rstrip("/") != "/ibe2/hotel/9544":
        raise _fail("The response did not come from Emily Resort's public booking page", final_url=final_url)

    query = parse_qs(parsed.query, keep_blank_values=True)
    expected = {
        "in": request.check_in.isoformat(),
        "out": request.check_out.isoformat(),
        "cur": request.currency,
        "lang": "UK" if request.language == "uk" else "EN",
        "coupon": request.promo_code,
    }
    mismatches = {
        key: {"expected": value, "actual": query.get(key, [None])[0]}
        for key, value in expected.items()
        if query.get(key, [None])[0] != value
    }

    guest_tokens = query.get("guests", [""])[0].split("|")
    actual_rooms = len(guest_tokens) if guest_tokens != [""] else 0
    actual_adults = sum(room.split(",").count("A") for room in guest_tokens)
    actual_child_ages = [
        int(token)
        for room in guest_tokens
        for token in room.split(",")
        if token.isdigit()
    ]
    if actual_rooms != request.rooms:
        mismatches["rooms"] = {"expected": request.rooms, "actual": actual_rooms}
    if actual_adults != request.adults:
        mismatches["adults"] = {"expected": request.adults, "actual": actual_adults}
    if sorted(actual_child_ages) != sorted(request.child_ages):
        mismatches["child_ages"] = {
            "expected": sorted(request.child_ages),
            "actual": sorted(actual_child_ages),
        }
    if mismatches:
        raise _fail("The rendered result does not match the requested search", mismatches=mismatches)


def _text(node: Tag | None) -> str:
    return " ".join(node.stripped_strings) if node else ""


def _parse_price(text: str, currency: str) -> Decimal:
    symbol = _CURRENCY_SYMBOLS.get(currency)
    if symbol and symbol not in text:
        raise _fail("A rate price used an unexpected currency", expected_currency=currency, value=text)
    match = re.search(r"(?:₴|€|\$|£|UAH|EUR|USD|GBP)?\s*([\d][\d\s,.]*)", text)
    if not match:
        raise _fail("Could not parse a public rate price", value=text)
    value = match.group(1).replace(" ", "").replace(",", "")
    try:
        price = Decimal(value)
    except InvalidOperation as exc:
        raise _fail("Could not parse a public rate price", value=text) from exc
    if price <= 0:
        raise _fail("The public rate price was not positive", value=text)
    return price


def _images(card: Tag) -> list[str]:
    found: list[str] = []
    for image in card.select("img"):
        for attribute in ("src", "data-emily-src", "data-src", "data-lazy-src"):
            value = image.get(attribute)
            if isinstance(value, str) and value.startswith(("https://", "http://")) and value not in found:
                found.append(value)
        srcset = image.get("srcset") or image.get("data-srcset")
        if isinstance(srcset, str):
            for candidate in srcset.split(","):
                value = candidate.strip().split(" ")[0]
                if value.startswith(("https://", "http://")) and value not in found:
                    found.append(value)
    for styled in card.select('[style*="background-image"]'):
        style = str(styled.get("style", ""))
        for value in re.findall(r"url\([\"']?([^\"')]+)", style):
            if value.startswith(("https://", "http://")) and value not in found:
                found.append(value)
    return found


def _description(card: Tag, room_name: str) -> str:
    candidates = []
    for paragraph in card.select("p"):
        value = _text(paragraph)
        lowered = value.casefold()
        if value and value != room_name and not re.search(r"only\s+\d+\s+left", lowered):
            candidates.append(value)
    return max(candidates, key=len, default="")


def _bed_info(description: str) -> str:
    for sentence in re.split(r"(?<=[.!?])\s+", description):
        if any(word in sentence.casefold() for word in (" bed", "ліжк")):
            return sentence.strip()
    return ""


def _inventory(block: Tag) -> str:
    value = _text(block)
    match = re.search(r"(?:Only\s+\d+\s+left|Залишил(?:ося|ись)\s+лише\s+\d+)", value, re.IGNORECASE)
    return match.group(0) if match else ""


def _rate_plan(rate: Tag, request: SearchRequest, checked_at: datetime, final_url: str) -> RatePlan:
    heading = rate.select_one("h4")
    name = _text(heading)
    price_node = rate.select_one(".mainAmount, .Prices")
    if not name or price_node is None:
        raise _fail("A public rate was missing its name or price")

    cancellation = _text(rate.select_one(".Rate__CancellationPolicy"))
    cancellation_lower = cancellation.casefold()
    refundable: bool | None
    if any(marker in cancellation_lower for marker in ("not refundable", "non-refundable", "не поверта")):
        refundable = False
    elif any(marker in cancellation_lower for marker in ("free cancellation", "безкоштовне скасування")):
        refundable = True
    else:
        refundable = None

    meals = []
    meal = _text(rate.select_one(".RoomOption__MealPlan"))
    if meal:
        meals.append(meal)

    return RatePlan(
        name=name,
        price=_parse_price(_text(price_node), request.currency),
        currency=request.currency,
        cancellation=cancellation,
        refundable=refundable,
        meals=meals,
        inventory_message=_inventory(rate),
        booking_url=final_url,
        checked_at=checked_at,
    )


def _room_offer(
    block: Tag,
    request: SearchRequest,
    checked_at: datetime,
    final_url: str,
    source_order: int,
) -> RoomOffer:
    card = block.select_one(".RoomCard") or block
    name = _text(card.select_one("h3"))
    if not name:
        raise _fail("A public room block was missing its name", source_order=source_order)

    area_match = re.search(r"(\d+(?:[.,]\d+)?)\s*m²", _text(card), re.IGNORECASE)
    area = Decimal(area_match.group(1).replace(",", ".")) if area_match else None

    capacity = card.select_one('[aria-label*="Max guests"], [aria-label*="Максим"]')
    capacity_text = str(capacity.get("aria-label", "")) if capacity else ""
    adults_match = re.search(r"(\d+)\s+(?:Adults?|Доросл)", capacity_text, re.IGNORECASE)
    children_match = re.search(r"(\d+)\s+(?:Children|Kids|Діт)", capacity_text, re.IGNORECASE)

    card_text = _text(card)
    lowered = card_text.casefold()
    amenities = {canonical for phrase, canonical in _AMENITIES.items() if phrase in lowered}
    description = _description(card, name)
    image_urls = _images(card)

    rate_nodes = block.select("section.RateWithOptions")
    rates = [_rate_plan(rate, request, checked_at, final_url) for rate in rate_nodes]
    if not rates:
        raise _fail("A public room block had no complete bookable rates", room=name)

    inventory = _inventory(card) or next(
        (rate.inventory_message for rate in rates if rate.inventory_message), ""
    )
    return RoomOffer(
        name=name,
        description=description,
        area_sqm=area,
        max_adults=int(adults_match.group(1)) if adults_match else None,
        max_children=int(children_match.group(1)) if children_match else None,
        bed_info=_bed_info(description),
        amenities=amenities,
        inventory_message=inventory,
        primary_image=image_urls[0] if image_urls else None,
        images=image_urls,
        details_url=final_url,
        rates=rates,
        source_order=source_order,
    )


def extract_search_result(
    html: str,
    final_url: str,
    request: SearchRequest,
    checked_at: datetime,
) -> SearchResult:
    """Extract a result only when identity, context, and terminal state are verified."""

    _verify_context(final_url, request)
    soup = BeautifulSoup(html, "html.parser")
    title = _text(soup.title)
    body_text = _text(soup.body)
    lowered = body_text.casefold()
    if "emily resort" not in title.casefold() and "emily resort" not in lowered:
        raise _fail("Could not verify that the rendered page belongs to Emily Resort")
    if any(marker in lowered for marker in _BLOCKED_MARKERS):
        raise MatcherError(ErrorCategory.BLOCKED, "The public booking engine blocked automated access")

    context = SearchContext(
        check_in=request.check_in,
        check_out=request.check_out,
        nights=request.nights,
        adults=request.adults,
        children=request.children,
        child_ages=request.child_ages,
        rooms=request.rooms,
        currency=request.currency,
        promo_code=request.promo_code,
        query_url=final_url,
        checked_at=checked_at,
    )

    room_blocks = soup.select("section.RoomResultBlock")
    if room_blocks:
        offers = [
            _room_offer(block, request, checked_at, final_url, source_order)
            for source_order, block in enumerate(room_blocks)
        ]
        return SearchResult(status="available", context=context, offers=offers)

    if any(marker in lowered for marker in _NO_AVAILABILITY_MARKERS):
        return SearchResult(status="no_availability", context=context)

    raise _fail(
        "The public page did not contain a definitive availability result",
        title=title,
    )
