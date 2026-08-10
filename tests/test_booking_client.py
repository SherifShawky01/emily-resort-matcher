from datetime import date, datetime, timezone
from urllib.parse import parse_qs, urlparse

from emily_matcher.booking_client import BookingClient, build_booking_url
from emily_matcher.cache import DiskCache
from emily_matcher.models import RatePlan, RoomOffer, SearchContext, SearchRequest, SearchResult


def make_request(**changes) -> SearchRequest:
    values = {
        "check_in": date(2026, 8, 20),
        "check_out": date(2026, 8, 22),
        "adults": 2,
        "rooms": 1,
        "currency": "UAH",
    }
    values.update(changes)
    return SearchRequest(**values)


def make_result(request: SearchRequest, query_url: str) -> SearchResult:
    checked_at = datetime.now(timezone.utc)
    rate = RatePlan(name="Best Rate", price=34300, currency=request.currency, checked_at=checked_at)
    offer = RoomOffer(name="Superior", rates=[rate], source_order=0)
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
        query_url=query_url,
        checked_at=checked_at,
    )
    return SearchResult(status="available", context=context, offers=[offer])


def test_booking_url_encodes_context() -> None:
    parsed = urlparse(build_booking_url(make_request()))
    query = parse_qs(parsed.query)

    assert parsed.path == "/ibe2/hotel/9544"
    assert query["guests"] == ["A,A"]
    assert query["in"] == ["2026-08-20"]
    assert query["out"] == ["2026-08-22"]
    assert query["cur"] == ["UAH"]


def test_guest_allocation_supports_children_and_multiple_rooms() -> None:
    parsed = urlparse(
        build_booking_url(make_request(adults=4, rooms=2, children=2, child_ages=[7, 11]))
    )

    assert parse_qs(parsed.query)["guests"] == ["A,A,7|A,A,11"]


def test_booking_client_reuses_valid_cache(tmp_path) -> None:
    calls: list[str] = []
    request = make_request()

    def loader(url: str, headed: bool, timeout_seconds: int):
        calls.append(url)
        return "<html>fixture</html>", url, None

    def extractor(html: str, final_url: str, req: SearchRequest, checked_at: datetime):
        return make_result(req, final_url)

    client = BookingClient(
        cache=DiskCache(tmp_path, ttl_seconds=300),
        page_loader=loader,
        extractor=extractor,
        minimum_delay_seconds=0,
    )

    first = client.search(request)
    second = client.search(request)

    assert len(calls) == 1
    assert first.context.cached is False
    assert second.context.cached is True


def test_fresh_search_bypasses_cache(tmp_path) -> None:
    calls: list[str] = []
    request = make_request()

    def loader(url: str, headed: bool, timeout_seconds: int):
        calls.append(url)
        return "<html>fixture</html>", url, None

    client = BookingClient(
        cache=DiskCache(tmp_path, ttl_seconds=300),
        page_loader=loader,
        extractor=lambda html, url, req, checked: make_result(req, url),
        minimum_delay_seconds=0,
    )

    client.search(request)
    client.search(request, fresh=True)

    assert len(calls) == 2


def test_cache_key_changes_with_child_age(tmp_path) -> None:
    cache = DiskCache(tmp_path, ttl_seconds=300)

    assert cache.key_for(make_request(children=1, child_ages=[7])) != cache.key_for(
        make_request(children=1, child_ages=[8])
    )


def test_cache_key_changes_with_interface_language(tmp_path) -> None:
    cache = DiskCache(tmp_path, ttl_seconds=300)

    assert cache.key_for(make_request(language="en")) != cache.key_for(make_request(language="uk"))
