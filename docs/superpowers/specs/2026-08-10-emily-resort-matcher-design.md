# Emily Resort Matcher Design

## Purpose

Build a standalone Python command-line application that accepts English or Ukrainian hotel requests, queries Emily Resort's public SimpleBooking booking engine for current guest-facing availability, extracts complete room and rate data including official images, ranks the valid choices, and returns explainable results with official booking links.

The application is read-only. It will not create, modify, cancel, or inspect reservations and will not access private hotel or guest data.

## Reliability Contract

No external website can be guaranteed to remain available or structurally unchanged. The application therefore guarantees one of two explicit outcomes:

1. A validated result tied to the requested hotel, dates, guests, and currency, marked with the time it was checked.
2. A structured failure explaining why current availability could not be verified.

It must never invent availability, silently substitute dates or guest counts, or present stale cached inventory as live.

## Scope

### Supported input

- Natural-language requests in English and Ukrainian.
- Explicit command-line fields for check-in, check-out, adults, children and their ages, number of rooms, budget, currency, room preferences, rate preferences, and promo code.
- ISO dates and common written date forms in both supported languages.
- Preferences including room or cottage type, lake or forest view, bed configuration, room size, accessibility, terrace or balcony, breakfast, SPA access, gym access, parking, refundable or non-refundable rates, and amenities exposed by the public booking engine.

### Returned data

- Confirmed search context: hotel, check-in, check-out, nights, rooms, adults, children, ages, currency, promo code, query URL, and check timestamp.
- Every publicly returned available room and cottage.
- Room name, description, area, maximum occupancy, bed information when exposed, amenities, inclusions, and remaining-inventory messages.
- Every publicly returned rate option, including price, currency, stay total, meal inclusion, cancellation or refund conditions, and official booking action URL when exposed.
- Official room image URLs, a primary image, and a full deduplicated gallery.
- A match score and plain-language reasons for each ranked result.
- Human-readable terminal output and optional JSON or CSV output.
- Optional image gallery downloads into `output/images/<search-id>/<safe-room-name>/`.

### Non-goals

- Creating, modifying, or cancelling bookings.
- Submitting guest contact, identity, payment, or medical information.
- Accessing private SimpleBooking or Emily Resort administration features.
- Bypassing authentication, CAPTCHAs, blocking, rate limits, or other access controls.
- Claiming that a room remains available after the time of the completed search.

## Architecture

The project uses a hybrid public-data design:

1. The hotel website supplies bilingual descriptive catalogue data and stable public links.
2. A controlled Playwright browser loads the public SimpleBooking search URL for hotel ID `9544` using the requested dates, currency, promo code, and guest allocation.
3. A semantic extractor reads the rendered booking result DOM rather than screen coordinates.
4. Typed validators reject incomplete, contradictory, or mismatched data.
5. A deterministic matcher applies hard constraints and then ranks preferences.
6. Formatters produce terminal, JSON, and CSV representations.
7. An optional image downloader retrieves validated public room images with bounded concurrency and size limits.

The booking client is isolated behind an interface so an authorized SimpleBooking API can replace browser extraction later without changing parsing, ranking, or output behavior.

## Project Structure

```text
D:\emily-resort-matcher\
├── emily_matcher\
│   ├── __init__.py
│   ├── __main__.py
│   ├── cli.py
│   ├── models.py
│   ├── query_parser.py
│   ├── booking_client.py
│   ├── extractor.py
│   ├── matcher.py
│   ├── formatter.py
│   ├── cache.py
│   ├── images.py
│   └── diagnostics.py
├── tests\
│   ├── fixtures\
│   ├── test_query_parser.py
│   ├── test_booking_url.py
│   ├── test_extractor.py
│   ├── test_matching.py
│   ├── test_validation.py
│   ├── test_images.py
│   └── test_live_booking.py
├── output\
├── docs\superpowers\specs\
├── pyproject.toml
├── README.md
└── .gitignore
```

## Domain Model

### `SearchRequest`

Contains normalized check-in and check-out dates, adults, child ages, rooms, currency, optional total budget, promo code, hard requirements, soft preferences, original text, and detected language.

Validation rules:

- Check-in must be today or later.
- Check-out must be after check-in.
- At least one adult and one room are required.
- Child ages must be within the public engine's accepted range and match the child count.
- Budget must be positive when present.
- Explicit command-line fields override values extracted from natural language.
- Conflicting explicit fields produce a validation error rather than being reconciled silently.

### `SearchContext`

Contains the hotel identity, canonical public query URL, confirmed dates, nights, guest allocation, currency, promo code, retrieval timestamp, and source label.

### `RoomOffer`

Contains the normalized room identity, title, description, area, capacity, bed information, amenities, inclusions, primary image, gallery, inventory message, rate plans, source order, and official details URL.

### `RatePlan`

Contains the rate name, total price, currency, meal information, cancellation text, refundable classification, inclusions, inventory message, and official booking URL when exposed.

### `RankedOffer`

Contains a `RoomOffer`, total score from zero to one, component scores, matched preferences, unmet soft preferences, and human-readable ranking reasons.

## Bilingual Query Parsing

The parser is deterministic and testable. It performs Unicode normalization, case folding, Ukrainian apostrophe normalization, whitespace cleanup, and synonym mapping before extracting fields.

It recognizes:

- English and Ukrainian month names and common date-range forms.
- Adult, child, age, room, night, budget, and currency expressions.
- English and Ukrainian synonyms for room types, views, beds, accessibility, meals, refundability, SPA, gym, parking, balconies, terraces, and other supported amenities.
- Negative requirements such as “not non-refundable” or Ukrainian equivalents.

If dates, adults, or rooms cannot be established, the parser returns a field-specific error with examples. It does not call an LLM and does not guess required fields.

## Public Booking Query

The client builds an Emily Resort SimpleBooking URL using the documented guest-facing URL shape observed on the public site:

```text
https://www.simplebooking.it/ibe2/hotel/9544
```

The query carries language, currency, guest allocation, check-in, check-out, and promo code. Adults use the public engine's `A` allocation token; children use the age values accepted by the same public form.

The browser must wait for an authoritative terminal condition:

- A rendered list of room offers for the confirmed search context.
- A visible no-availability state for the confirmed search context.
- A recognized validation or upstream error.
- A timeout, access block, CAPTCHA, or unexpected layout.

Only the first two are successful search responses. CAPTCHA or blocking is reported without bypass attempts.

## Semantic Extraction and Validation

Extraction uses accessible roles, headings, labelled regions, and structural relationships within each rendered room card. Screen coordinates and brittle global element indexes are prohibited.

For every room, the extractor collects all visible guest-facing fields and all official image sources exposed by its gallery. Each rate plan remains attached to its parent room.

The complete result is rejected if any of these checks fail:

- The page hotel is not Emily Resort or the public hotel ID is not `9544`.
- Confirmed dates, nights, rooms, or guest counts differ from the request.
- The currency differs from the requested currency.
- A room has no name or no rate plan when the page claims availability.
- A price is non-positive, malformed, or not associated with a currency.
- Extracted image URLs are not HTTP(S) or do not originate from the rendered public result.
- Duplicate room cards conflict on material fields without a deterministic merge.

## Matching

Matching has two stages.

### Hard constraints

An offer is removed when it violates an explicit requirement for capacity, total budget, room or cottage type, accessibility, required bed arrangement, required amenity, meal inclusion, or refundable policy.

Availability for the requested dates and guest allocation is inherently a hard constraint because only offers returned by the confirmed live search enter matching.

### Weighted ranking

Remaining offers receive graded scores:

- Price and budget fit: 30%.
- Required and preferred amenities: 25%.
- Room type, view, and bed preferences: 20%.
- Capacity and room-size fit: 15%.
- Rate flexibility, meals, and other rate preferences: 10%.

When no preference exists for a component, that component is neutral and its weight is redistributed across stated preferences. Exact matches rank above partial matches. Every non-zero component produces an explanation.

## Images

The extractor returns the primary image and full official gallery for each room. Images are deduplicated by canonical URL and, when downloaded, by content hash.

`--download-images` performs bounded parallel downloads with these controls:

- HTTP(S) only.
- Redirect and timeout limits.
- Accepted image content types only.
- Maximum response size of 20 MiB per image.
- Safe generated filenames and no path traversal.
- Existing identical files are reused.
- A failed image download is recorded on the result but does not invalidate otherwise verified availability.

## Cache and Rate Discipline

- Static catalogue content may use a 24-hour cache.
- Live booking results may use a five-minute cache keyed by hotel, dates, rooms, complete guest allocation, currency, and promo code.
- Cached live results are explicitly labelled with their retrieval timestamp.
- A `--fresh` option bypasses the live cache.
- The client allows one active live search at a time by default and applies a minimum delay between upstream searches.
- Temporary navigation errors receive at most two retries with exponential backoff and jitter.
- Access blocks, CAPTCHAs, validation errors, and structural mismatches are not retried blindly.

## Diagnostics

On extraction or validation failure, the application creates a diagnostic bundle containing:

- Error category and message.
- Sanitized request parameters.
- Source URL without secrets.
- Timestamp and application version.
- Browser page title and final URL.
- Rendered HTML snapshot.
- Screenshot when available.
- Extractor fingerprint showing which expected semantic markers were present.

Diagnostics never contain submitted guest identity or payment information because the application does not collect either.

## Command-Line Interface

Primary form:

```powershell
python -m emily_matcher search "Two adults, August 20–22 2026, lake view, refundable, under 60000 UAH"
```

Explicit form:

```powershell
python -m emily_matcher search --check-in 2026-08-20 --check-out 2026-08-22 --adults 2 --rooms 1 --budget 60000 --currency UAH --preferences "lake view,refundable,breakfast"
```

Output controls:

- `--format text|json|csv`, default `text`.
- `--output <path>` to write structured output.
- `--top <n>` to limit displayed ranked offers without limiting extraction.
- `--download-images` to download galleries.
- `--fresh` to bypass the live cache.
- `--headed` to show the browser for diagnostics; headless is the default.
- `--timeout <seconds>` within safe configured bounds.

The process exits with code zero only for a validated available or validated no-availability response. Validation, upstream, blocked, extraction, and internal failures use distinct non-zero exit codes.

## Testing Strategy

### Offline tests

- English and Ukrainian parser cases for all supported fields, synonyms, date formats, negations, invalid dates, missing fields, and conflicting explicit values.
- Guest-allocation and booking-URL generation, including adults, multiple rooms, children, ages, currencies, and promo codes.
- Extraction fixtures for multiple room cards, multiple rate plans, galleries, “only N left” messages, no availability, malformed prices, missing fields, and changed layout markers.
- Validation tests proving mismatched dates, guests, currency, or hotel identity fail closed.
- Matching tests for hard exclusions, weight redistribution, deterministic tie-breaking, and explainable scores.
- Image tests for galleries, duplicate URLs, safe paths, size limits, invalid content types, redirects, timeouts, and partial failures.
- Cache-key, TTL, `--fresh`, retry, and diagnostic-bundle tests.

### Live smoke tests

Live tests query future dates through the public booking engine without selecting or reserving a rate. They verify:

- The search context matches the request.
- The response is either a validated offer list or a validated no-availability state.
- Each available room has a name, at least one valid rate, a positive price, currency, and an official source URL.
- Image URLs, when present, are valid public HTTP(S) resources; one representative image can be downloaded successfully.
- Two different guest/date queries do not leak or reuse each other's results.

Live tests are marked separately because external availability and network health are not deterministic. Offline fixtures provide deterministic regression coverage; live tests prove current integration health.

## Acceptance Criteria

- All offline tests pass.
- English and Ukrainian example queries produce equivalent normalized requests.
- At least three different live future-date searches complete with validated outcomes.
- A live result includes every rendered room, rate plan, and gallery image found on the result page.
- Matching returns deterministic best-first results with explanations.
- JSON and CSV outputs preserve the confirmed search context and source timestamp.
- Image download mode writes safe, deduplicated galleries and reports partial download failures.
- Simulated mismatches, malformed pages, blocked pages, and timeouts produce explicit failures and diagnostics.
- No test or production path creates or modifies a reservation.

