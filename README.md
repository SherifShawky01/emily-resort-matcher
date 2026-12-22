# Emily Resort Matcher

A read-only Python command-line tool that queries Emily Resort's public booking page, verifies the exact search context, extracts current rooms, rates and public gallery images, then ranks the best matches. It supports English and Ukrainian requests.

`Python` · `Playwright` · `pytest`

```
"Two adults, 20-22 August 2027, lake view, refundable, under 60000 UAH"
        │
        ▼
query parser ─► booking page (Playwright) ─► extractor + context check ─► matcher ─► table, JSON or CSV
                                                      │
                                                      └─ anything unverified ─► clear error, never a guess
```

It never creates, changes, or cancels a reservation. A result is reported only when the public page can be verified; blocks, timeouts, or changed markup produce an explicit error instead of guessed availability.

## Windows setup

```powershell
git clone https://github.com/SherifShawky01/emily-resort-matcher
cd emily-resort-matcher
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
python -m playwright install chromium
```

## Usage

Natural-language English search:

```powershell
python -m emily_matcher search "Two adults, 20-22 August 2027, lake view, refundable, under 60000 UAH" --fresh
```

Ukrainian search:

```powershell
python -m emily_matcher search "2 дорослих, 20-22 серпня 2027, вид на озеро, зі сніданком" --fresh
```

Explicit fields:

```powershell
python -m emily_matcher search --check-in 2027-08-20 --check-out 2027-08-22 --adults 2 --rooms 1 --budget 60000 --currency UAH --preferences "lake view,refundable,breakfast"
```

JSON, CSV, and full image galleries:

```powershell
python -m emily_matcher search "2 adults, 20-22 August 2027" --format json --output output\offers.json
python -m emily_matcher search "2 adults, 20-22 August 2027" --format csv --output output\offers.csv
python -m emily_matcher search "2 adults, 20-22 August 2027, lake view" --download-images --image-output output\images --top 3
```

Run `python -m emily_matcher search --help` for every explicit option.

## Behavior

- Live requests use Emily Resort hotel ID `9544` on SimpleBooking.
- Dates, guests, rooms, child ages, currency, promo code, and hotel identity are verified.
- Every rendered room and rate is preserved. Lazy galleries are traversed so every exposed image URL can be collected.
- Explicit requirements are hard filters. Preferences use explainable weighted matching.
- Results are cached for no more than five minutes. Use `--fresh` to bypass the cache.
- Image downloads accept only JPEG, PNG, and WebP over HTTP(S), with a 20 MiB limit per image.
- `--headed` displays the browser for troubleshooting.

## Exit codes

- `0`: verified availability or verified no availability.
- `2`: invalid or incomplete request.
- `3`: automated access was blocked.
- `4`: upstream or timeout failure.
- `5`: result layout or context could not be safely verified.
- `1`: internal failure.

Public websites and availability can change at any time, so no scraper can truthfully guarantee uninterrupted operation. This tool's reliability contract is to return verified live data or a clear failure—never fabricated or silently stale results. Booking must be completed on the official page linked in the output.

## Tests

```powershell
python -m pytest -m "not live" -q
$env:EMILY_LIVE_TESTS="1"
python -m pytest -m live -q
```

Live tests are opt-in because they open the real public booking page and traverse its galleries. They remain read-only.

## Project layout

| Module | Role |
|---|---|
| `query_parser.py` | English and Ukrainian requests to structured dates, guests, budget and preferences |
| `booking_client.py` | Drives the public booking page |
| `extractor.py` | Rooms, rates and galleries from the rendered page |
| `matcher.py` | Hard filters and explainable weighted ranking |
| `cache.py`, `images.py`, `diagnostics.py` | Short-lived cache, safe image downloads, saved evidence when a page cannot be read |
| `cli.py`, `formatter.py` | Command line and output formats |

This is an independent project. It is not affiliated with or endorsed by Emily Resort or SimpleBooking.
