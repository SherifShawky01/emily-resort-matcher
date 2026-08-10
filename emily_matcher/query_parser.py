"""Deterministic bilingual parser for guest hotel requests."""

from __future__ import annotations

import re
import unicodedata
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from pydantic import ValidationError

from .models import ErrorCategory, MatcherError, SearchRequest


EN_MONTHS = {
    "january": 1,
    "february": 2,
    "march": 3,
    "april": 4,
    "may": 5,
    "june": 6,
    "july": 7,
    "august": 8,
    "september": 9,
    "october": 10,
    "november": 11,
    "december": 12,
}

UK_MONTHS = {
    "січня": 1,
    "січень": 1,
    "лютого": 2,
    "лютий": 2,
    "березня": 3,
    "березень": 3,
    "квітня": 4,
    "квітень": 4,
    "травня": 5,
    "травень": 5,
    "червня": 6,
    "червень": 6,
    "липня": 7,
    "липень": 7,
    "серпня": 8,
    "серпень": 8,
    "вересня": 9,
    "вересень": 9,
    "жовтня": 10,
    "жовтень": 10,
    "листопада": 11,
    "листопад": 11,
    "грудня": 12,
    "грудень": 12,
}

NUMBER_WORDS = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "один": 1,
    "одна": 1,
    "два": 2,
    "дві": 2,
    "три": 3,
    "чотири": 4,
    "п'ять": 5,
}

FEATURE_PHRASES: dict[str, tuple[str, ...]] = {
    "lake_view": ("lake view", "view of the lake", "вид на озеро", "краєвид на озеро"),
    "forest_view": ("forest view", "view of the forest", "вид на ліс", "краєвид на ліс"),
    "breakfast": ("breakfast", "зі сніданком", "сніданок", "сніданком"),
    "refundable": ("refundable", "free cancellation", "безкоштовне скасування", "з поверненням"),
    "non_refundable": ("non-refundable", "non refundable", "неповоротний", "без повернення"),
    "spa": ("spa", "спа"),
    "gym": ("gym", "fitness", "тренажерний зал", "фітнес"),
    "parking": ("parking", "паркінг", "парковка"),
    "balcony": ("balcony", "балкон"),
    "terrace": ("terrace", "тераса", "терасу"),
    "accessible": ("accessible", "wheelchair", "інклюзив", "кріслі колісному"),
    "double_bed": ("double bed", "king bed", "двоспальне ліжко", "king size"),
    "twin_beds": ("twin beds", "two single beds", "два односпальні", "окремі ліжка"),
    "cottage": ("cottage", "котедж"),
    "suite": ("suite", "люкс"),
}

HARD_MARKERS = (
    "must have",
    "required",
    "need ",
    "обов'язково",
    "обовʼязково",
    "потрібен",
    "потрібна",
    "потрібно",
)


def normalize_text(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).replace("ʼ", "'").replace("’", "'")
    text = text.lower().replace("–", "-").replace("—", "-")
    return " ".join(text.split())


def _language(text: str) -> str:
    return "uk" if re.search(r"[іїєґІЇЄҐа-яА-Я]", text) else "en"


def _number(value: str) -> int:
    value = value.strip().lower()
    if value.isdigit():
        return int(value)
    if value in NUMBER_WORDS:
        return NUMBER_WORDS[value]
    raise ValueError(value)


def _extract_dates(text: str, today: date) -> tuple[date, date] | None:
    iso = re.search(r"\b(20\d{2}-\d{2}-\d{2})\s*(?:to|until|through|-|до)\s*(20\d{2}-\d{2}-\d{2})\b", text)
    if iso:
        return date.fromisoformat(iso.group(1)), date.fromisoformat(iso.group(2))

    months = {**EN_MONTHS, **UK_MONTHS}
    month_words = "|".join(sorted(map(re.escape, months), key=len, reverse=True))

    month_first = re.search(
        rf"\b({month_words})\s+(\d{{1,2}})\s*-\s*(\d{{1,2}})(?:\s*,?\s*(20\d{{2}}))?\b",
        text,
    )
    day_first = re.search(
        rf"\b(\d{{1,2}})\s*-\s*(\d{{1,2}})\s+({month_words})(?:\s+(20\d{{2}}))?\b",
        text,
    )

    if month_first:
        month = months[month_first.group(1)]
        start_day, end_day = int(month_first.group(2)), int(month_first.group(3))
        year = int(month_first.group(4) or today.year)
    elif day_first:
        start_day, end_day = int(day_first.group(1)), int(day_first.group(2))
        month = months[day_first.group(3)]
        year = int(day_first.group(4) or today.year)
    else:
        return None

    try:
        check_in = date(year, month, start_day)
        check_out = date(year, month, end_day)
    except ValueError as exc:
        raise MatcherError(ErrorCategory.VALIDATION, f"Invalid date range: {exc}") from exc

    if not (month_first.group(4) if month_first else day_first.group(4)) and check_in < today:
        try:
            check_in = date(year + 1, month, start_day)
            check_out = date(year + 1, month, end_day)
        except ValueError as exc:
            raise MatcherError(ErrorCategory.VALIDATION, f"Invalid date range: {exc}") from exc
    return check_in, check_out


def _extract_count(text: str, nouns: str) -> int | None:
    token = r"\d+|one|two|three|four|five|один|одна|два|дві|три|чотири|п'ять"
    match = re.search(rf"\b({token})\s+(?:{nouns})\b", text)
    return _number(match.group(1)) if match else None


def _extract_budget(text: str) -> tuple[Decimal | None, str | None]:
    pattern = re.search(
        r"(?:under|up to|max(?:imum)?|budget(?: of)?|до|бюджет(?: до)?)\s*[:=]?\s*([\d\s,.]+)\s*(uah|eur|usd|грн|₴|€|\$)?",
        text,
    )
    if not pattern:
        return None, None
    raw = pattern.group(1).replace(" ", "").replace(",", "")
    try:
        budget = Decimal(raw)
    except InvalidOperation as exc:
        raise MatcherError(ErrorCategory.VALIDATION, "Budget is not a valid number") from exc
    currency_token = (pattern.group(2) or "UAH").lower()
    currency = {"грн": "UAH", "₴": "UAH", "€": "EUR", "$": "USD"}.get(currency_token, currency_token.upper())
    return budget, currency


def _extract_features(text: str) -> tuple[set[str], set[str]]:
    requirements: set[str] = set()
    preferences: set[str] = set()
    hard_context = any(marker in text for marker in HARD_MARKERS)

    if "not non-refundable" in text or "not non refundable" in text:
        text = text.replace("not non-refundable", "refundable").replace("not non refundable", "refundable")

    for key, phrases in FEATURE_PHRASES.items():
        positions = [text.find(phrase) for phrase in phrases if phrase in text]
        if not positions:
            continue
        position = min(positions)
        nearby = text[max(0, position - 30) : position]
        if hard_context and any(marker in nearby or marker in text[: position + 1] for marker in HARD_MARKERS):
            requirements.add(key)
        else:
            preferences.add(key)
    return requirements, preferences


def _coerce_override_date(value: Any, field: str) -> Any:
    if value is None or isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except ValueError as exc:
        raise MatcherError(ErrorCategory.VALIDATION, f"{field} must use YYYY-MM-DD") from exc


def parse_query(text: str, overrides: dict[str, Any] | None = None, today: date | None = None) -> SearchRequest:
    """Parse a bilingual hotel request without guessing required fields."""

    today = today or date.today()
    overrides = {key: value for key, value in (overrides or {}).items() if value is not None}
    normalized = normalize_text(text)
    language = _language(text)

    dates = _extract_dates(normalized, today)
    check_in = dates[0] if dates else None
    check_out = dates[1] if dates else None

    adults = _extract_count(normalized, r"adults?|дорослих|дорослі")
    children = _extract_count(normalized, r"children|child|kids?|дітей|дитини|дитина") or 0
    rooms = _extract_count(normalized, r"rooms?|номери|номерів|кімнати") or 1

    ages = [int(value) for value in re.findall(r"(?:age|aged|віком)\s*(\d{1,2})", normalized)]
    if children and not ages:
        age_list = re.search(r"(?:child ages?|ages?|вік дітей)\s*[:=]?\s*([\d,\s]+)", normalized)
        if age_list:
            ages = [int(value) for value in re.findall(r"\d{1,2}", age_list.group(1))]

    budget, detected_currency = _extract_budget(normalized)
    promo = re.search(r"(?:promo(?: code)?|промокод)\s*[:=]?\s*([a-z0-9_-]+)", normalized, re.IGNORECASE)
    requirements, preferences = _extract_features(normalized)

    values: dict[str, Any] = {
        "check_in": check_in,
        "check_out": check_out,
        "adults": adults,
        "children": children,
        "child_ages": ages,
        "rooms": rooms,
        "budget": budget,
        "currency": detected_currency or "UAH",
        "promo_code": promo.group(1).upper() if promo else "",
        "requirements": requirements,
        "preferences": preferences,
        "original_text": text,
        "language": language,
    }

    for key, value in overrides.items():
        if key in {"check_in", "check_out"}:
            value = _coerce_override_date(value, key)
        if key in {"requirements", "preferences"} and isinstance(value, str):
            value = {item.strip() for item in value.split(",") if item.strip()}
        values[key] = value

    missing = [field for field in ("check_in", "check_out", "adults") if values.get(field) is None]
    if missing:
        labels = ", ".join(missing).replace("check_in", "check-in date").replace("check_out", "check-out date")
        raise MatcherError(
            ErrorCategory.VALIDATION,
            f"Missing required {labels}. Include dates and the number of adults.",
            details={"missing_fields": missing},
        )

    if values["check_in"] < today:
        raise MatcherError(ErrorCategory.VALIDATION, "Check-in date cannot be in the past")

    try:
        return SearchRequest(**values)
    except ValidationError as exc:
        messages = "; ".join(error["msg"] for error in exc.errors())
        raise MatcherError(ErrorCategory.VALIDATION, messages, details={"errors": exc.errors()}) from exc

