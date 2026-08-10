from datetime import date, datetime, timezone

from typer.testing import CliRunner

import emily_matcher.cli as cli
from emily_matcher.models import RatePlan, RoomOffer, SearchContext, SearchResult


runner = CliRunner()
NOW = datetime(2026, 8, 10, tzinfo=timezone.utc)


def fake_result() -> SearchResult:
    context = SearchContext(
        check_in=date(2027, 8, 20),
        check_out=date(2027, 8, 22),
        nights=2,
        adults=2,
        children=0,
        rooms=1,
        currency="UAH",
        query_url="https://www.simplebooking.it/ibe2/hotel/9544?in=2027-08-20",
        checked_at=NOW,
    )
    offer = RoomOffer(
        name="Superior",
        rates=[RatePlan(name="Flexible", price=34_300, currency="UAH", checked_at=NOW)],
        source_order=0,
    )
    return SearchResult(status="available", context=context, offers=[offer])


class FakeClient:
    request = None
    options = None

    def search(self, request, **options):
        self.__class__.request = request
        self.__class__.options = options
        return fake_result()


def test_natural_language_search_outputs_json_and_passes_browser_flags(monkeypatch) -> None:
    monkeypatch.setattr(cli, "BookingClient", FakeClient)

    response = runner.invoke(
        cli.app,
        [
            "search",
            "2 adults, 20-22 August 2027, lake view",
            "--format",
            "json",
            "--fresh",
            "--headed",
        ],
    )

    assert response.exit_code == 0, response.output
    assert '"status": "available"' in response.output
    assert FakeClient.request.preferences == {"lake_view"}
    assert FakeClient.options == {"fresh": True, "headed": True}


def test_explicit_search_writes_csv_file(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(cli, "BookingClient", FakeClient)
    output = tmp_path / "offers.csv"

    response = runner.invoke(
        cli.app,
        [
            "search",
            "--check-in",
            "2027-08-20",
            "--check-out",
            "2027-08-22",
            "--adults",
            "2",
            "--format",
            "csv",
            "--output",
            str(output),
        ],
    )

    assert response.exit_code == 0, response.output
    assert output.read_text(encoding="utf-8").startswith("room_name,")


def test_validation_error_uses_distinct_exit_code() -> None:
    response = runner.invoke(cli.app, ["search", "lake view"])

    assert response.exit_code == 2
    assert "Missing required" in response.output
