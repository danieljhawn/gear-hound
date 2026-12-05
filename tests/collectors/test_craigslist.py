from pathlib import Path

from app.collectors.craigslist import collect_craigslist, parse_search_results


def test_parse_search_results_normalizes_and_filters_static_cards() -> None:
    fixture = Path("tests/fixtures/craigslist/search.html").read_text(encoding="utf-8")

    listings = parse_search_results(fixture, max_price_cents=50000)

    assert len(listings) == 1
    listing = listings[0]
    assert listing.source == "craigslist"
    assert listing.source_listing_id == "abc123"
    assert listing.title == "Fender Standard Fat Strat MIM HSS"
    assert listing.price_cents == 39000
    assert listing.location == "Austin"
    assert listing.image_url == "https://images.example/fender.jpg"
    assert listing.url.endswith("/abc123")


def test_collect_craigslist_wraps_parser_in_complete_result() -> None:
    fixture = Path("tests/fixtures/craigslist/search.html").read_text(encoding="utf-8")
    requested: list[str] = []

    def fetch(url: str) -> str:
        requested.append(url)
        return fixture

    result = collect_craigslist(
        area="austin",
        max_price_cents=50_000,
        fetch_html=fetch,
    )

    assert result.complete is True
    assert result.source == "craigslist"
    assert len(result.listings) == 1
    assert requested == [
        "https://www.craigslist.org/search/area/austin?cat=msa&max_price=500&sort=date"
    ]


def test_collect_craigslist_treats_zero_cards_as_health_failure() -> None:
    result = collect_craigslist(
        area="austin",
        max_price_cents=50_000,
        fetch_html=lambda _url: "<html></html>",
    )

    assert result.complete is False
    assert result.listings == []
    assert result.error == "Craigslist returned no recognizable listing cards"
