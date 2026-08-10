import json
from pathlib import Path

from emily_matcher.diagnostics import write_diagnostic_bundle
from emily_matcher.models import ErrorCategory, MatcherError


def test_diagnostic_bundle_redacts_secrets_and_records_fingerprint(tmp_path: Path) -> None:
    error = MatcherError(ErrorCategory.EXTRACTION, "layout changed", details={"attempt": 1})
    html = """
    <html><body>
      <form><input name="coupon" value="SECRET-CODE"></form>
      <main><h2>Rooms</h2><section class="RoomResultBlock"><h3>Superior</h3></section></main>
    </body></html>
    """

    bundle = write_diagnostic_bundle(
        tmp_path,
        error,
        url="https://example.test/search?coupon=SECRET-CODE&in=2026-08-20",
        html=html,
        screenshot=b"png-bytes",
        metadata={"mode": "test"},
    )

    metadata = json.loads((bundle / "metadata.json").read_text(encoding="utf-8"))
    sanitized = (bundle / "page.html").read_text(encoding="utf-8")
    assert metadata["error"]["category"] == "extraction"
    assert metadata["url"].endswith("coupon=REDACTED&in=2026-08-20")
    assert metadata["fingerprint"]["room_blocks"] == 1
    assert metadata["mode"] == "test"
    assert "SECRET-CODE" not in sanitized
    assert "REDACTED" in sanitized
    assert (bundle / "screenshot.png").read_bytes() == b"png-bytes"
