# Emily Resort Matcher Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a standalone bilingual Python CLI that validates hotel requests, queries Emily Resort's public SimpleBooking result page, extracts all guest-facing rooms, rates, and images, ranks valid matches, and fails explicitly when live data cannot be verified.

**Architecture:** Deterministic parsing and typed domain models feed an isolated Playwright booking adapter. Rendered result data is validated before a two-stage matcher applies hard constraints and preference scoring; formatters and an optional image downloader expose the results without performing reservations.

**Tech Stack:** Python 3.11+, Playwright, BeautifulSoup4, Pydantic 2, Typer, httpx, dateparser, RapidFuzz, pytest, pytest-asyncio, respx.

## Global Constraints

- The application is read-only and never creates, modifies, or cancels reservations.
- Live data must match Emily Resort hotel ID `9544`, requested dates, guests, rooms, and currency.
- A failed or ambiguous verification returns a structured error and never guessed availability.
- English and Ukrainian inputs are supported.
- Public booking requests are rate-limited, cached for at most five minutes, and never bypass blocks or CAPTCHAs.
- Room results preserve every rendered rate plan and every public gallery image.
- Image downloads accept HTTP(S) image responses only and enforce a 20 MiB per-image limit.

---

### Task 1: Package foundation and typed models

**Files:**
- Create: `pyproject.toml`
- Create: `.gitignore`
- Create: `emily_matcher/__init__.py`
- Create: `emily_matcher/__main__.py`
- Create: `emily_matcher/models.py`
- Test: `tests/test_models.py`

**Interfaces:**
- Produces: `SearchRequest`, `SearchContext`, `RatePlan`, `RoomOffer`, `RankedOffer`, `SearchResult`, and `MatcherError` types used by all later tasks.

- [ ] **Step 1: Write failing model validation tests**

```python
from datetime import date
import pytest
from pydantic import ValidationError
from emily_matcher.models import SearchRequest

def test_search_request_rejects_invalid_dates():
    with pytest.raises(ValidationError):
        SearchRequest(check_in=date(2026, 8, 22), check_out=date(2026, 8, 20), adults=2)

def test_search_request_requires_child_ages():
    with pytest.raises(ValidationError):
        SearchRequest(check_in=date(2026, 8, 20), check_out=date(2026, 8, 22), adults=2, children=1)
```

- [ ] **Step 2: Run tests and verify import/validation failures**

Run: `python -m pytest tests/test_models.py -v`

Expected: FAIL because `emily_matcher.models` does not exist.

- [ ] **Step 3: Implement package metadata and complete domain models**

Implement Pydantic models with date ordering, positive adults/rooms/budget/prices, child count/age consistency, HTTP(S) image and booking URLs, normalized currency, retrieval timestamps, component score bounds, and serializable error categories.

- [ ] **Step 4: Run model tests**

Run: `python -m pytest tests/test_models.py -v`

Expected: PASS.

- [ ] **Step 5: Commit foundation**

```powershell
git add pyproject.toml .gitignore emily_matcher tests/test_models.py
git commit -m "feat: add typed matcher domain models"
```

### Task 2: English and Ukrainian query parser

**Files:**
- Create: `emily_matcher/query_parser.py`
- Test: `tests/test_query_parser.py`

**Interfaces:**
- Consumes: `SearchRequest`.
- Produces: `parse_query(text: str, overrides: dict | None = None, today: date | None = None) -> SearchRequest`.

- [ ] **Step 1: Write representative failing parser tests**

```python
from datetime import date
from emily_matcher.query_parser import parse_query

TODAY = date(2026, 8, 10)

def test_english_query():
    req = parse_query("Two adults, August 20-22 2026, lake view, refundable, under 60000 UAH", today=TODAY)
    assert req.check_in == date(2026, 8, 20)
    assert req.check_out == date(2026, 8, 22)
    assert req.adults == 2
    assert req.budget == 60000
    assert {"lake_view", "refundable"} <= req.preferences

def test_ukrainian_query():
    req = parse_query("2 дорослих, 20-22 серпня 2026, вид на озеро, зі сніданком", today=TODAY)
    assert req.adults == 2
    assert req.language == "uk"
    assert {"lake_view", "breakfast"} <= req.preferences
```

- [ ] **Step 2: Run parser tests and verify failure**

Run: `python -m pytest tests/test_query_parser.py -v`

Expected: FAIL because `parse_query` does not exist.

- [ ] **Step 3: Implement deterministic parsing**

Implement Unicode normalization; English/Ukrainian number words, month names, date ranges, adults, children and ages, rooms, budgets and currencies; positive/negative preference phrases; and explicit override precedence. Missing dates/adults/rooms raise field-specific `QueryValidationError` messages.

- [ ] **Step 4: Add edge-case tests and run the suite**

Cover ISO dates, year rollover, Ukrainian apostrophes, multiple rooms, child ages, promo codes, invalid ranges, past dates, contradictory explicit fields, negated non-refundable rates, and ambiguous missing years.

Run: `python -m pytest tests/test_query_parser.py -v`

Expected: PASS.

- [ ] **Step 5: Commit parser**

```powershell
git add emily_matcher/query_parser.py tests/test_query_parser.py
git commit -m "feat: parse English and Ukrainian hotel requests"
```

### Task 3: Public booking URL, cache, and browser client

**Files:**
- Create: `emily_matcher/cache.py`
- Create: `emily_matcher/booking_client.py`
- Test: `tests/test_booking_client.py`

**Interfaces:**
- Consumes: `SearchRequest`.
- Produces: `build_booking_url(request: SearchRequest) -> str` and `BookingClient.search(request: SearchRequest, fresh: bool = False) -> SearchResult`.
- `BookingClient` accepts an extractor callable so fixture tests do not require a browser.

- [ ] **Step 1: Write failing URL and cache tests**

```python
from datetime import date
from urllib.parse import parse_qs, urlparse
from emily_matcher.booking_client import build_booking_url
from emily_matcher.models import SearchRequest

def test_booking_url_encodes_context():
    request = SearchRequest(check_in=date(2026, 8, 20), check_out=date(2026, 8, 22), adults=2, rooms=1, currency="UAH")
    parsed = urlparse(build_booking_url(request))
    query = parse_qs(parsed.query)
    assert parsed.path == "/ibe2/hotel/9544"
    assert query["guests"] == ["A,A"]
    assert query["in"] == ["2026-08-20"]
    assert query["out"] == ["2026-08-22"]
```

- [ ] **Step 2: Run tests and verify failure**

Run: `python -m pytest tests/test_booking_client.py -v`

Expected: FAIL because the booking client does not exist.

- [ ] **Step 3: Implement URL generation, five-minute disk cache, rate limit, and Playwright lifecycle**

Use the public base URL `https://www.simplebooking.it/ibe2/hotel/9544`. Encode adults as `A`, children by age, and rooms as comma-separated allocations accepted by the public form. Browser navigation waits for room results, a no-availability state, an upstream error, blocking/CAPTCHA, or timeout. Retry temporary navigation failures at most twice; never retry blocks blindly.

- [ ] **Step 4: Test cache isolation and retry policy**

Assert cache keys include dates, rooms, every guest age, currency, and promo code; `fresh=True` bypasses cache; and failed extractions are not cached.

Run: `python -m pytest tests/test_booking_client.py -v`

Expected: PASS.

- [ ] **Step 5: Commit booking client**

```powershell
git add emily_matcher/cache.py emily_matcher/booking_client.py tests/test_booking_client.py
git commit -m "feat: query public Emily booking engine"
```

### Task 4: Rendered result extraction and validation

**Files:**
- Create: `emily_matcher/extractor.py`
- Create: `tests/fixtures/available_search.html`
- Create: `tests/fixtures/no_availability.html`
- Create: `tests/fixtures/malformed_search.html`
- Test: `tests/test_extractor.py`
- Test: `tests/test_validation.py`

**Interfaces:**
- Consumes: rendered HTML, final URL, requested `SearchRequest`, retrieval timestamp.
- Produces: `extract_search_result(html: str, final_url: str, request: SearchRequest, checked_at: datetime) -> SearchResult`.

- [ ] **Step 1: Save representative sanitized fixtures and write failing extraction tests**

```python
def test_extracts_room_rates_and_gallery(available_result):
    result = available_result
    deluxe = next(room for room in result.offers if room.name == "Deluxe Lake View")
    assert deluxe.area_sqm == 66
    assert deluxe.inventory_message == "Only 2 left"
    assert len(deluxe.images) >= 2
    assert deluxe.rates[0].price > 0
    assert deluxe.rates[0].currency == "UAH"
```

- [ ] **Step 2: Run extraction tests and verify failure**

Run: `python -m pytest tests/test_extractor.py tests/test_validation.py -v`

Expected: FAIL because the extractor does not exist.

- [ ] **Step 3: Implement semantic extraction and strict validation**

Parse confirmed context and room cards using headings, labelled content, and per-card structural relationships. Extract all rate plans and image sources, canonicalize and deduplicate URLs, preserve source order, classify refundability and meals, and reject mismatched hotel, dates, guests, rooms, currency, missing room names, or non-positive prices.

- [ ] **Step 4: Cover no-availability and malformed/change-detection paths**

Assert a confirmed no-availability page is a successful empty result, while unrecognized layouts and contradictory fields raise `ExtractionError` with a structural fingerprint.

Run: `python -m pytest tests/test_extractor.py tests/test_validation.py -v`

Expected: PASS.

- [ ] **Step 5: Commit extractor**

```powershell
git add emily_matcher/extractor.py tests/fixtures tests/test_extractor.py tests/test_validation.py
git commit -m "feat: extract and validate live room offers"
```

### Task 5: Matching and explainable ranking

**Files:**
- Create: `emily_matcher/matcher.py`
- Test: `tests/test_matching.py`

**Interfaces:**
- Consumes: `SearchRequest` and `list[RoomOffer]`.
- Produces: `rank_offers(request: SearchRequest, offers: list[RoomOffer]) -> list[RankedOffer]`.

- [ ] **Step 1: Write failing hard-filter and ranking tests**

```python
def test_required_lake_view_filters_nonmatching_rooms(request, lake_room, forest_room):
    request.requirements.add("lake_view")
    ranked = rank_offers(request, [forest_room, lake_room])
    assert [item.offer.name for item in ranked] == [lake_room.name]

def test_preferred_refundable_rate_affects_rank(request, refundable_room, cheaper_nonref_room):
    request.preferences.add("refundable")
    ranked = rank_offers(request, [cheaper_nonref_room, refundable_room])
    assert ranked[0].offer.name == refundable_room.name
    assert "refundable" in " ".join(ranked[0].reasons).lower()
```

- [ ] **Step 2: Run matching tests and verify failure**

Run: `python -m pytest tests/test_matching.py -v`

Expected: FAIL because `rank_offers` does not exist.

- [ ] **Step 3: Implement hard filters, weighted scoring, weight redistribution, and deterministic ties**

Use the approved 30/25/20/15/10 component weights. Compare requested preferences against normalized room/rate fields, select the best compatible rate per room, explain every component, and use source order then normalized room name as deterministic tie-breakers.

- [ ] **Step 4: Run comprehensive matching tests**

Cover budgets, capacity, accessibility, room type, bed arrangement, amenities, meals, refundable policy, partial preference matches, neutral components, and stable ordering.

Run: `python -m pytest tests/test_matching.py -v`

Expected: PASS.

- [ ] **Step 5: Commit matcher**

```powershell
git add emily_matcher/matcher.py tests/test_matching.py
git commit -m "feat: rank hotel offers with explanations"
```

### Task 6: Image galleries and diagnostics

**Files:**
- Create: `emily_matcher/images.py`
- Create: `emily_matcher/diagnostics.py`
- Test: `tests/test_images.py`
- Test: `tests/test_diagnostics.py`

**Interfaces:**
- Consumes: room image URLs and failure context.
- Produces: `download_galleries(result: SearchResult, output_dir: Path) -> dict[str, list[ImageDownload]]` and `write_diagnostic_bundle(...) -> Path`.

- [ ] **Step 1: Write failing safety and partial-failure tests**

Use `respx` to assert valid JPEG/PNG/WebP files download, duplicate bytes reuse files, non-image content and responses over 20 MiB are rejected, filenames cannot escape the output directory, and one failed image does not erase successful downloads.

- [ ] **Step 2: Run tests and verify failure**

Run: `python -m pytest tests/test_images.py tests/test_diagnostics.py -v`

Expected: FAIL because the modules do not exist.

- [ ] **Step 3: Implement bounded downloads and diagnostic bundles**

Use `httpx` streaming with HTTP(S)-only validation, redirect/timeout limits, content-type allowlist, byte limit, SHA-256 deduplication, bounded concurrency, safe generated paths, and atomic final filenames. Diagnostics write metadata JSON, sanitized HTML, screenshot bytes when available, and semantic marker fingerprints.

- [ ] **Step 4: Run image and diagnostic tests**

Run: `python -m pytest tests/test_images.py tests/test_diagnostics.py -v`

Expected: PASS.

- [ ] **Step 5: Commit images and diagnostics**

```powershell
git add emily_matcher/images.py emily_matcher/diagnostics.py tests/test_images.py tests/test_diagnostics.py
git commit -m "feat: download galleries and preserve diagnostics"
```

### Task 7: CLI, output formats, and documentation

**Files:**
- Create: `emily_matcher/formatter.py`
- Create: `emily_matcher/cli.py`
- Create: `README.md`
- Test: `tests/test_cli.py`
- Test: `tests/test_formatter.py`

**Interfaces:**
- Consumes: parser, client, matcher, images, and `SearchResult`.
- Produces: `python -m emily_matcher search ...` with text, JSON, and CSV output and documented exit codes.

- [ ] **Step 1: Write failing CLI and serialization tests**

Use Typer's `CliRunner` with an injected fake booking client. Assert natural-language and explicit inputs, JSON schema stability, CSV row-per-rate output, `--top`, `--fresh`, `--headed`, `--download-images`, output paths, and distinct exit codes.

- [ ] **Step 2: Run tests and verify failure**

Run: `python -m pytest tests/test_cli.py tests/test_formatter.py -v`

Expected: FAIL because CLI modules do not exist.

- [ ] **Step 3: Implement orchestration and complete README**

The CLI parses input, validates overrides, searches, ranks, optionally downloads images, writes selected output format, and returns zero only for a validated available or no-availability result. Document Windows installation, `playwright install chromium`, English/Ukrainian examples, output fields, cache behavior, diagnostics, safe read-only scope, and current public-engine limitations.

- [ ] **Step 4: Run CLI tests and manual help command**

Run: `python -m pytest tests/test_cli.py tests/test_formatter.py -v`

Run: `python -m emily_matcher --help`

Expected: tests PASS and help lists the `search` command.

- [ ] **Step 5: Commit CLI and docs**

```powershell
git add emily_matcher/formatter.py emily_matcher/cli.py emily_matcher/__main__.py README.md tests/test_cli.py tests/test_formatter.py
git commit -m "feat: add bilingual matcher command line interface"
```

### Task 8: Live smoke tests and final verification

**Files:**
- Create: `tests/test_live_booking.py`
- Modify: `pyproject.toml`
- Modify: `README.md`

**Interfaces:**
- Consumes: complete application.
- Produces: separately marked integration health tests that never select or reserve a rate.

- [ ] **Step 1: Add opt-in live tests for three query shapes**

Test two adults, a family with a child age, and an alternative date range. Each test accepts either validated offers or a validated no-availability result and asserts exact search-context matching, valid rates, URLs, and representative image download when images exist.

- [ ] **Step 2: Run all offline tests**

Run: `python -m pytest -m "not live" -v`

Expected: PASS.

- [ ] **Step 3: Run live tests**

Run: `python -m pytest -m live -v`

Expected: three validated live outcomes with no booking side effects.

- [ ] **Step 4: Run real English and Ukrainian CLI searches**

Run: `python -m emily_matcher search "Two adults, 20-22 August 2026, lake view" --format json --fresh`

Run: `python -m emily_matcher search "2 дорослих, 20-22 серпня 2026, вид на озеро" --fresh --download-images --top 3`

Expected: both requests confirm the same context, return valid ranked outcomes, and the second writes safe image galleries when matched rooms expose images.

- [ ] **Step 5: Final repository checks and commit**

Run: `python -m pytest -v`

Run: `git status --short`

Expected: all enabled tests pass and the worktree is clean after commit.

```powershell
git add tests/test_live_booking.py pyproject.toml README.md
git commit -m "test: verify live Emily booking integration"
```

