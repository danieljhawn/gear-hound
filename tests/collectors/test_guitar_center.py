import json
from pathlib import Path

from app.collectors.guitar_center import collect_guitar_center, parse_store_page

FIXTURE = Path(__file__).parents[1] / "fixtures" / "guitar_center" / "algolia_page.json"


def fixture_html() -> str:
    payload = FIXTURE.read_text()
    return f'<html><script id="__NEXT_DATA__" type="application/json">{payload}</script></html>'


def test_parse_store_page_normalizes_only_local_items_under_price_limit() -> None:
    page = parse_store_page(
        fixture_html(),
        expected_store="Round Rock",
        source_category="Keyboards & MIDI",
        max_price_cents=50_000,
    )

    assert page.page == 0
    assert page.total_pages == 2
    assert len(page.listings) == 1
    listing = page.listings[0]
    assert listing.source == "guitar-center"
    assert listing.source_listing_id == "site5123000001"
    assert listing.title == "Used Korg Minilogue XD Synthesizer"
    assert listing.price_cents == 44_999
    assert listing.location == "Round Rock, TX"
    assert listing.source_category == "Keyboards & MIDI"
    assert listing.url == (
        "https://www.guitarcenter.com/Used/Korg/"
        "Used-Korg-Minilogue-XD-Synthesizer-123000001.gc"
    )
    assert listing.image_url == (
        "https://media.guitarcenter.com/is/image/MMGS7/000000123000001-00-600x600.jpg"
    )
    assert listing.raw_metadata == {
        "category": "Synths/Keys",
        "condition": "Used > Excellent",
        "store": "Round Rock",
    }


def test_parse_store_page_rejects_missing_structured_results() -> None:
    try:
        parse_store_page(
            "<html></html>",
            expected_store="Round Rock",
            source_category="Bass",
            max_price_cents=50_000,
        )
    except ValueError as exc:
        assert "Guitar Center structured results" in str(exc)
    else:
        raise AssertionError("missing structured data should fail visibly")


def test_parse_store_page_tolerates_malformed_optional_condition() -> None:
    payload = json.loads(FIXTURE.read_text())
    primary = payload["props"]["pageProps"]["serverState"]["initialResults"][
        "guitarcenter"
    ]["results"][0]
    primary["hits"] = [primary["hits"][0]]
    primary["hits"][0]["condition"] = "Used"
    html = f'<script id="__NEXT_DATA__">{json.dumps(payload)}</script>'

    page = parse_store_page(
        html,
        expected_store="Round Rock",
        source_category="Keyboards & MIDI",
        max_price_cents=50_000,
    )

    assert len(page.listings) == 1
    assert page.listings[0].raw_metadata["condition"] is None


def test_parse_store_page_accepts_legitimate_zero_result_category() -> None:
    payload = json.loads(FIXTURE.read_text())
    primary = payload["props"]["pageProps"]["serverState"]["initialResults"][
        "guitarcenter"
    ]["results"][0]
    primary["hits"] = []
    primary["nbHits"] = 0
    primary["nbPages"] = 0
    html = f'<script id="__NEXT_DATA__">{json.dumps(payload)}</script>'

    page = parse_store_page(
        html,
        expected_store="Round Rock",
        source_category="Bass",
        max_price_cents=50_000,
    )

    assert page.listings == []
    assert page.total_pages == 0


def test_collector_traverses_category_pages_and_deduplicates_skus() -> None:
    payload = json.loads(FIXTURE.read_text())
    primary = payload["props"]["pageProps"]["serverState"]["initialResults"][
        "guitarcenter"
    ]["results"][0]
    primary["hits"] = [primary["hits"][0]]
    primary["nbPages"] = 2
    requested: list[str] = []

    def fetch(url: str) -> str:
        requested.append(url)
        current = json.loads(json.dumps(payload))
        result = current["props"]["pageProps"]["serverState"]["initialResults"][
            "guitarcenter"
        ]["results"][0]
        if "page=2" in url:
            result["page"] = 1
            result["hits"][0]["skuId"] = "site5123000002"
            result["hits"][0]["objectID"] = "site5123000002"
            result["hits"][0]["displayName"] = "Used Arturia MicroFreak Synthesizer"
        return (
            '<html><script id="__NEXT_DATA__" type="application/json">'
            + json.dumps(current)
            + "</script></html>"
        )

    result = collect_guitar_center(
        store_names=("Round Rock",),
        store_urls=("https://www.guitarcenter.com/Round-Rock/Used",),
        categories=("Keyboards & MIDI",),
        max_price_cents=50_000,
        fetch_html=fetch,
        request_delay=0,
    )

    assert result.complete is True
    assert result.error is None
    assert [listing.source_listing_id for listing in result.listings] == [
        "site5123000001",
        "site5123000002",
    ]
    assert len(requested) == 2
    assert "filters=categories.lvl0%3AKeyboards+%26+MIDI" in requested[0]
    assert "page=2" in requested[1]


def test_collector_marks_later_page_failure_partial_without_discarding_results() -> None:
    payload = json.loads(FIXTURE.read_text())
    primary = payload["props"]["pageProps"]["serverState"]["initialResults"][
        "guitarcenter"
    ]["results"][0]
    primary["hits"] = [primary["hits"][0]]
    primary["nbPages"] = 2

    def fetch(url: str) -> str:
        if "page=2" in url:
            raise TimeoutError("timed out")
        return (
            '<html><script id="__NEXT_DATA__" type="application/json">'
            + json.dumps(payload)
            + "</script></html>"
        )

    result = collect_guitar_center(
        store_names=("Round Rock",),
        store_urls=("https://www.guitarcenter.com/Round-Rock/Used",),
        categories=("Keyboards & MIDI",),
        max_price_cents=50_000,
        fetch_html=fetch,
        request_delay=0,
    )

    assert result.complete is False
    assert len(result.listings) == 1
    assert result.error is not None
    assert "page 2 failed" in result.error
    assert "https://www.guitarcenter.com/Round-Rock/Used" in result.error


def test_collector_rejects_repeated_first_page_as_partial_scan() -> None:
    payload = json.loads(FIXTURE.read_text())
    primary = payload["props"]["pageProps"]["serverState"]["initialResults"][
        "guitarcenter"
    ]["results"][0]
    primary["hits"] = [primary["hits"][0]]
    primary["nbPages"] = 2
    html = (
        '<html><script id="__NEXT_DATA__" type="application/json">'
        + json.dumps(payload)
        + "</script></html>"
    )

    result = collect_guitar_center(
        store_names=("Round Rock",),
        store_urls=("https://www.guitarcenter.com/Round-Rock/Used",),
        categories=("Keyboards & MIDI",),
        max_price_cents=50_000,
        fetch_html=lambda _url: html,
        request_delay=0,
    )

    assert result.complete is False
    assert result.error is not None
    assert "expected result page 1 but received 0" in result.error


def test_fixture_is_valid_json() -> None:
    assert json.loads(FIXTURE.read_text())["props"]["pageProps"]
