"""Human and machine-readable search result formatting."""

from __future__ import annotations

import csv
import io

from .models import SearchResult


def format_json(result: SearchResult) -> str:
    return result.model_dump_json(indent=2)


def format_csv(result: SearchResult) -> str:
    output = io.StringIO(newline="")
    fields = [
        "room_name",
        "rate_name",
        "price",
        "currency",
        "refundable",
        "cancellation",
        "meals",
        "inventory",
        "area_sqm",
        "max_adults",
        "amenities",
        "primary_image",
        "booking_url",
        "checked_at",
    ]
    writer = csv.DictWriter(output, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    for offer in result.offers:
        for rate in offer.rates:
            writer.writerow(
                {
                    "room_name": offer.name,
                    "rate_name": rate.name,
                    "price": str(rate.price),
                    "currency": rate.currency,
                    "refundable": "" if rate.refundable is None else str(rate.refundable).lower(),
                    "cancellation": rate.cancellation,
                    "meals": " | ".join(rate.meals),
                    "inventory": offer.inventory_message or rate.inventory_message,
                    "area_sqm": "" if offer.area_sqm is None else str(offer.area_sqm),
                    "max_adults": "" if offer.max_adults is None else offer.max_adults,
                    "amenities": " | ".join(sorted(offer.amenities)),
                    "primary_image": str(offer.primary_image or ""),
                    "booking_url": str(rate.booking_url or result.context.query_url),
                    "checked_at": rate.checked_at.isoformat(),
                }
            )
    return output.getvalue()


def format_text(result: SearchResult, *, top: int | None = None) -> str:
    context = result.context
    lines = [
        f"Live result checked {context.checked_at.isoformat()}",
        (
            f"Emily Resort · {context.check_in:%d %b %Y} to {context.check_out:%d %b %Y}"
            f" · {context.nights} night(s) · {context.adults} adult(s)"
            f" · {context.children} child(ren) · {context.rooms} room(s)"
        ),
        f"Official search: {context.query_url}",
    ]
    if result.status == "no_availability":
        lines.append("No availability was returned for this exact search.")
        return "\n".join(lines)

    ranked = result.ranked[:top] if top is not None else result.ranked
    if ranked:
        displayed = [(item.offer, item.selected_rate, item.score, item.reasons) for item in ranked]
    else:
        offers = result.offers[:top] if top is not None else result.offers
        displayed = [(offer, min(offer.rates, key=lambda rate: rate.price), None, []) for offer in offers]

    for index, (offer, rate, score, reasons) in enumerate(displayed, start=1):
        heading = f"{index}. {offer.name}"
        if score is not None:
            heading += f" — match {score * 100:.0f}%"
        lines.extend(["", heading, f"   {rate.name}: {rate.price:,.0f} {rate.currency}"])
        if rate.meals:
            lines.append(f"   Meals: {', '.join(rate.meals)}")
        if rate.cancellation:
            lines.append(f"   Cancellation: {rate.cancellation}")
        if offer.inventory_message:
            lines.append(f"   Availability note: {offer.inventory_message}")
        if reasons:
            lines.append(f"   Why it matches: {'; '.join(reasons)}")
        image = offer.primary_image or (offer.images[0] if offer.images else None)
        if image:
            lines.append(f"   Image: {image}")
        lines.append(f"   Book/check details: {rate.booking_url or context.query_url}")
    return "\n".join(lines)
