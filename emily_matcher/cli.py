"""Command-line orchestration for the read-only Emily Resort matcher."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import typer

from .booking_client import BookingClient
from .formatter import format_csv, format_json, format_text
from .images import download_galleries
from .matcher import rank_offers
from .models import ErrorCategory, MatcherError
from .query_parser import parse_query


app = typer.Typer(help="Search and rank verified public Emily Resort room offers.", no_args_is_help=True)

_EXIT_CODES = {
    ErrorCategory.VALIDATION: 2,
    ErrorCategory.BLOCKED: 3,
    ErrorCategory.UPSTREAM: 4,
    ErrorCategory.TIMEOUT: 4,
    ErrorCategory.EXTRACTION: 5,
    ErrorCategory.INTERNAL: 1,
}


def _comma_set(value: Optional[str]) -> Optional[set[str]]:
    if value is None:
        return None
    return {item.strip() for item in value.split(",") if item.strip()}


def _child_age_list(value: Optional[str]) -> Optional[list[int]]:
    if value is None:
        return None
    try:
        return [int(item.strip()) for item in value.split(",") if item.strip()]
    except ValueError as exc:
        raise MatcherError(ErrorCategory.VALIDATION, "Child ages must be comma-separated numbers") from exc


@app.callback()
def main() -> None:
    """Search and rank verified public Emily Resort room offers."""


@app.command()
def search(
    query: Optional[str] = typer.Argument(None, help="English or Ukrainian hotel request"),
    check_in: Optional[str] = typer.Option(None, "--check-in", help="YYYY-MM-DD"),
    check_out: Optional[str] = typer.Option(None, "--check-out", help="YYYY-MM-DD"),
    adults: Optional[int] = typer.Option(None, min=1),
    children: Optional[int] = typer.Option(None, min=0),
    child_ages: Optional[str] = typer.Option(None, help="Comma-separated ages"),
    rooms: Optional[int] = typer.Option(None, min=1),
    budget: Optional[float] = typer.Option(None, min=0.01),
    currency: Optional[str] = typer.Option(None),
    promo_code: Optional[str] = typer.Option(None, "--promo-code"),
    preferences: Optional[str] = typer.Option(None, help="Comma-separated soft preferences"),
    requirements: Optional[str] = typer.Option(None, help="Comma-separated hard requirements"),
    language: Optional[str] = typer.Option(None, help="en or uk"),
    output_format: str = typer.Option("text", "--format", help="text, json, or csv"),
    output: Optional[Path] = typer.Option(None, help="Write output to a file"),
    top: int = typer.Option(5, min=1, help="Maximum ranked rooms in text output"),
    fresh: bool = typer.Option(False, help="Bypass the five-minute cache"),
    headed: bool = typer.Option(False, help="Show the booking browser"),
    download_images: bool = typer.Option(False, "--download-images"),
    image_output: Path = typer.Option(Path("output/images"), "--image-output"),
) -> None:
    """Run an exact, read-only public availability search."""

    try:
        ages = _child_age_list(child_ages)
        overrides = {
            "check_in": check_in,
            "check_out": check_out,
            "adults": adults,
            "children": children if children is not None else (len(ages) if ages is not None else None),
            "child_ages": ages,
            "rooms": rooms,
            "budget": budget,
            "currency": currency,
            "promo_code": promo_code,
            "preferences": _comma_set(preferences),
            "requirements": _comma_set(requirements),
            "language": language,
        }
        request = parse_query(query or "", overrides=overrides)
        result = BookingClient().search(request, fresh=fresh, headed=headed)
        result.ranked = rank_offers(request, result.offers)

        normalized_format = output_format.casefold()
        if normalized_format == "json":
            rendered = format_json(result)
        elif normalized_format == "csv":
            rendered = format_csv(result)
        elif normalized_format == "text":
            rendered = format_text(result, top=top)
        else:
            raise MatcherError(ErrorCategory.VALIDATION, "--format must be text, json, or csv")

        if output is not None:
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(rendered, encoding="utf-8", newline="")
            typer.echo(f"Wrote {output}")
        else:
            typer.echo(rendered)

        if download_images and result.status == "available":
            selected = result.model_copy(deep=True)
            if result.ranked:
                selected.offers = [item.offer for item in result.ranked[:top]]
            galleries = download_galleries(selected, image_output)
            successful = sum(
                item.status == "downloaded" for entries in galleries.values() for item in entries
            )
            failed = sum(item.status == "failed" for entries in galleries.values() for item in entries)
            typer.echo(
                f"Images: {successful} downloaded, {failed} failed; folder: {image_output}",
                err=output is None and normalized_format in {"json", "csv"},
            )
    except MatcherError as exc:
        typer.echo(f"Error [{exc.category.value}]: {exc.message}", err=True)
        raise typer.Exit(_EXIT_CODES.get(exc.category, 1)) from exc


if __name__ == "__main__":
    app()
