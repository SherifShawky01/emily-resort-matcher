"""Read-only adapter for Emily Resort's public SimpleBooking page."""

from __future__ import annotations

import random
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable
from urllib.parse import urlencode

from .cache import DiskCache
from .models import ErrorCategory, MatcherError, SearchRequest, SearchResult


HOTEL_ID = 9544
BOOKING_BASE_URL = f"https://www.simplebooking.it/ibe2/hotel/{HOTEL_ID}"

PageLoader = Callable[[str, bool, int], tuple[str, str, bytes | None]]
Extractor = Callable[[str, str, SearchRequest, datetime], SearchResult]


def build_guest_allocation(request: SearchRequest) -> str:
    if request.adults < request.rooms:
        raise MatcherError(
            ErrorCategory.VALIDATION,
            "Every room requires at least one adult",
            details={"adults": request.adults, "rooms": request.rooms},
        )

    allocations: list[list[str]] = [["A"] for _ in range(request.rooms)]
    for index in range(request.adults - request.rooms):
        allocations[index % request.rooms].append("A")
    for index, age in enumerate(request.child_ages):
        allocations[index % request.rooms].append(str(age))
    return "|".join(",".join(room) for room in allocations)


def build_booking_url(request: SearchRequest) -> str:
    params = {
        "lang": "UK" if request.language == "uk" else "EN",
        "cur": request.currency,
        "guests": build_guest_allocation(request),
        "in": request.check_in.isoformat(),
        "out": request.check_out.isoformat(),
        "coupon": request.promo_code,
    }
    return f"{BOOKING_BASE_URL}?{urlencode(params)}"


def _hydrate_gallery_images(page: object) -> None:
    """Visit each public carousel slide so lazy image URLs enter rendered HTML."""

    room_blocks = page.locator("section.RoomResultBlock")  # type: ignore[attr-defined]
    for room_index in range(room_blocks.count()):
        block = room_blocks.nth(room_index)
        images = block.locator(".SpringImageCarousel img")
        image_count = images.count()
        next_button = block.locator("button.SpringImageCarousel__NextSlide")
        if next_button.count() == 0:
            next_button = block.locator('button[aria-label="Next"]')
        if next_button.count() == 0:
            continue
        discovered: dict[int, str] = {}
        slide_status = block.locator('[aria-live="polite"]').first
        for _ in range(image_count + 1):
            for image_index in range(image_count):
                image = images.nth(image_index)
                source = image.get_attribute("src")
                if source:
                    discovered[image_index] = source
            previous_status = slide_status.inner_text() if slide_status.count() else ""
            advanced = False
            for _attempt in range(3):
                try:
                    next_button.first.evaluate("element => element.click()")
                    for _poll in range(10):
                        page.wait_for_timeout(50)  # type: ignore[attr-defined]
                        if not previous_status or slide_status.inner_text() != previous_status:
                            advanced = True
                            break
                    if advanced:
                        break
                except Exception:
                    continue
            if not advanced and previous_status:
                break
        if len(discovered) != image_count:
            raise MatcherError(
                ErrorCategory.EXTRACTION,
                "Could not verify the complete public room gallery",
                details={
                    "room_index": room_index,
                    "expected_images": image_count,
                    "captured_images": len(discovered),
                },
            )
        for image_index in range(image_count):
            image = images.nth(image_index)
            source = discovered.get(image_index)
            if source:
                image.evaluate("(element, value) => element.setAttribute('data-emily-src', value)", source)
    page.wait_for_timeout(300)  # type: ignore[attr-defined]


def _default_page_loader(url: str, headed: bool, timeout_seconds: int) -> tuple[str, str, bytes | None]:
    try:
        from playwright.sync_api import TimeoutError as PlaywrightTimeout
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise MatcherError(
            ErrorCategory.INTERNAL,
            "Playwright is not installed. Run: pip install -e . and playwright install chromium",
        ) from exc

    timeout_ms = timeout_seconds * 1000
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=not headed)
        page = browser.new_page(locale="en-GB")
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
            page.wait_for_function(
                """
                () => {
                  const body = (document.body?.innerText || '').toLowerCase();
                  const roomHeadings = document.querySelectorAll('main h3').length;
                  const noAvailability = /no availability|no rooms|not available|немає вільних|немає доступних/.test(body);
                  const blocked = /captcha|access denied|temporarily blocked|verify you are human/.test(body);
                  return roomHeadings > 0 || noAvailability || blocked;
                }
                """,
                timeout=timeout_ms,
            )
            visible_text = page.locator("body").inner_text(timeout=timeout_ms).lower()
            if any(marker in visible_text for marker in ("captcha", "access denied", "verify you are human")):
                raise MatcherError(ErrorCategory.BLOCKED, "The public booking engine blocked automated access")
            _hydrate_gallery_images(page)
            html = page.content()
            screenshot = page.screenshot(full_page=True)
            return html, page.url, screenshot
        except PlaywrightTimeout as exc:
            screenshot = page.screenshot(full_page=True)
            raise MatcherError(
                ErrorCategory.TIMEOUT,
                "Timed out waiting for a definitive public booking result",
                details={"final_url": page.url, "screenshot": screenshot},
            ) from exc
        finally:
            browser.close()


class BookingClient:
    _lock = threading.Lock()
    _last_request_at = 0.0

    def __init__(
        self,
        *,
        cache: DiskCache | None = None,
        page_loader: PageLoader | None = None,
        extractor: Extractor | None = None,
        minimum_delay_seconds: float = 1.0,
    ):
        self.cache = cache or DiskCache(Path(".cache") / "live", ttl_seconds=300)
        self.page_loader = page_loader or _default_page_loader
        if extractor is None:
            from .extractor import extract_search_result

            extractor = extract_search_result
        self.extractor = extractor
        self.minimum_delay_seconds = max(0.0, minimum_delay_seconds)

    def _respect_rate_limit(self) -> None:
        with self._lock:
            elapsed = time.monotonic() - self.__class__._last_request_at
            delay = self.minimum_delay_seconds - elapsed
            if delay > 0:
                time.sleep(delay)
            self.__class__._last_request_at = time.monotonic()

    def search(
        self,
        request: SearchRequest,
        *,
        fresh: bool = False,
        headed: bool = False,
        timeout_seconds: int = 45,
    ) -> SearchResult:
        if not fresh:
            cached = self.cache.get(request)
            if cached is not None:
                return cached

        url = build_booking_url(request)
        last_error: MatcherError | None = None
        for attempt in range(3):
            self._respect_rate_limit()
            try:
                html, final_url, _screenshot = self.page_loader(url, headed, timeout_seconds)
                result = self.extractor(html, final_url, request, datetime.now(timezone.utc))
                self.cache.put(request, result)
                return result
            except MatcherError as exc:
                last_error = exc
                if exc.category in {
                    ErrorCategory.BLOCKED,
                    ErrorCategory.VALIDATION,
                    ErrorCategory.EXTRACTION,
                }:
                    raise
                if attempt < 2:
                    time.sleep((2**attempt) + random.uniform(0.05, 0.25))

        if last_error is not None:
            raise last_error
        raise MatcherError(ErrorCategory.INTERNAL, "Booking search failed without a reported cause")
