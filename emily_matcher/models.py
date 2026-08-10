"""Typed domain objects and fail-closed validation rules."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, computed_field, field_validator, model_validator


def _slug_preference(value: str) -> str:
    return "_".join(value.strip().lower().replace("&", " and ").split())


class ErrorCategory(StrEnum):
    VALIDATION = "validation"
    UPSTREAM = "upstream"
    BLOCKED = "blocked"
    EXTRACTION = "extraction"
    TIMEOUT = "timeout"
    INTERNAL = "internal"


class MatcherError(Exception):
    """Expected application failure with a stable machine-readable category."""

    def __init__(self, category: ErrorCategory, message: str, *, details: dict | None = None):
        super().__init__(message)
        self.category = category
        self.message = message
        self.details = details or {}

    def as_dict(self) -> dict:
        return {"category": self.category.value, "message": self.message, "details": self.details}


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    check_in: date
    check_out: date
    adults: int = Field(ge=1, le=20)
    children: int = Field(default=0, ge=0, le=16)
    child_ages: list[int] = Field(default_factory=list)
    rooms: int = Field(default=1, ge=1, le=8)
    budget: Decimal | None = Field(default=None, gt=0)
    currency: str = "UAH"
    promo_code: str = ""
    requirements: set[str] = Field(default_factory=set)
    preferences: set[str] = Field(default_factory=set)
    original_text: str = ""
    language: Literal["en", "uk"] = "en"

    @field_validator("currency")
    @classmethod
    def normalize_currency(cls, value: str) -> str:
        value = value.strip().upper()
        if len(value) != 3 or not value.isalpha():
            raise ValueError("currency must be a three-letter ISO code")
        return value

    @field_validator("requirements", "preferences")
    @classmethod
    def normalize_preferences(cls, values: set[str]) -> set[str]:
        return {_slug_preference(value) for value in values if value.strip()}

    @model_validator(mode="after")
    def validate_request(self) -> "SearchRequest":
        if self.check_out <= self.check_in:
            raise ValueError("check_out must be after check_in")
        if self.children != len(self.child_ages):
            raise ValueError("one child age is required for every child")
        if any(age < 0 or age > 17 for age in self.child_ages):
            raise ValueError("child ages must be between 0 and 17")
        overlap = self.requirements & {f"not_{item}" for item in self.preferences}
        if overlap:
            raise ValueError(f"conflicting requirements and preferences: {sorted(overlap)}")
        return self

    @computed_field
    @property
    def nights(self) -> int:
        return (self.check_out - self.check_in).days


class SearchContext(BaseModel):
    model_config = ConfigDict(extra="forbid")

    hotel_id: int = 9544
    hotel_name: str = "Emily Resort"
    check_in: date
    check_out: date
    nights: int = Field(gt=0)
    adults: int = Field(ge=1)
    children: int = Field(ge=0)
    child_ages: list[int] = Field(default_factory=list)
    rooms: int = Field(ge=1)
    currency: str
    promo_code: str = ""
    query_url: HttpUrl
    checked_at: datetime
    cached: bool = False


class RatePlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    price: Decimal = Field(gt=0)
    currency: str
    cancellation: str = ""
    refundable: bool | None = None
    meals: list[str] = Field(default_factory=list)
    inclusions: list[str] = Field(default_factory=list)
    inventory_message: str = ""
    booking_url: HttpUrl | None = None
    checked_at: datetime

    @field_validator("currency")
    @classmethod
    def normalize_rate_currency(cls, value: str) -> str:
        return value.strip().upper()


class RoomOffer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    description: str = ""
    area_sqm: Decimal | None = Field(default=None, gt=0)
    max_adults: int | None = Field(default=None, ge=1)
    max_children: int | None = Field(default=None, ge=0)
    bed_info: str = ""
    amenities: set[str] = Field(default_factory=set)
    inclusions: list[str] = Field(default_factory=list)
    inventory_message: str = ""
    primary_image: HttpUrl | None = None
    images: list[HttpUrl] = Field(default_factory=list)
    details_url: HttpUrl | None = None
    rates: list[RatePlan] = Field(min_length=1)
    source_order: int = Field(ge=0)

    @field_validator("amenities")
    @classmethod
    def normalize_amenities(cls, values: set[str]) -> set[str]:
        return {_slug_preference(value) for value in values if value.strip()}

    @model_validator(mode="after")
    def ensure_primary_image_is_in_gallery(self) -> "RoomOffer":
        if self.primary_image and str(self.primary_image) not in {str(url) for url in self.images}:
            self.images.insert(0, self.primary_image)
        return self


class RankedOffer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    offer: RoomOffer
    selected_rate: RatePlan
    score: float = Field(ge=0, le=1)
    breakdown: dict[str, float]
    reasons: list[str] = Field(default_factory=list)
    unmet_preferences: list[str] = Field(default_factory=list)

    @field_validator("breakdown")
    @classmethod
    def validate_breakdown(cls, values: dict[str, float]) -> dict[str, float]:
        if any(value < 0 or value > 1 for value in values.values()):
            raise ValueError("component scores must be between zero and one")
        return values


class SearchResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["available", "no_availability"]
    context: SearchContext
    offers: list[RoomOffer] = Field(default_factory=list)
    ranked: list[RankedOffer] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_status(self) -> "SearchResult":
        if self.status == "available" and not self.offers:
            raise ValueError("available results require at least one offer")
        if self.status == "no_availability" and self.offers:
            raise ValueError("no_availability results cannot contain offers")
        return self

