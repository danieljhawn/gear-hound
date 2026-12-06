import json
from pathlib import Path
from urllib.error import HTTPError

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


def test_parse_store_page_excludes_skus_listed_under_dj_gear_taxonomy() -> None:
    payload = json.loads(FIXTURE.read_text())
    primary = payload["props"]["pageProps"]["serverState"]["initialResults"][
        "guitarcenter"
    ]["results"][0]
    primary["hits"] = [
        {
            "skuId": "site5124000001",
            "displayName": "Used RANE TTM57SL DJ Mixer",
            "imageId": "000000124000001",
            "seoUrl": "/Used/Rane/Used-RANE-TTM57SL-DJ-Mixer-124000001.gc",
            "price": 284.99,
            "storeName": "Round Rock, TX",
            "stores": ["Round Rock"],
            "condition": {"lvl0": "Used", "lvl1": "Used > Good"},
        },
        {
            "skuId": "site5124000002",
            "displayName": "Used PreSonus Studio Live 16.4.2 Digital Mixer",
            "imageId": "000000124000002",
            "seoUrl": "/Used/PreSonus/Used-PreSonus-Studio-Live-16.4.2-Digital-Mixer-124000002.gc",
            "price": 449.99,
            "storeName": "Round Rock, TX",
            "stores": ["Round Rock"],
            "condition": {"lvl0": "Used", "lvl1": "Used > Great"},
        },
    ]
    primary["nbPages"] = 1
    html = f'<script id="__NEXT_DATA__">{json.dumps(payload)}</script>'

    page = parse_store_page(
        html,
        expected_store="Round Rock",
        source_category="Pro Audio",
        max_price_cents=50_000,
        excluded_ids=frozenset({"site5124000001"}),
    )

    assert [listing.source_listing_id for listing in page.listings] == ["site5124000002"]
    assert page.suppressed_ids == ["site5124000001"]


def test_parse_store_page_does_not_suppress_excluded_skus_it_never_collected() -> None:
    payload = json.loads(FIXTURE.read_text())
    primary = payload["props"]["pageProps"]["serverState"]["initialResults"][
        "guitarcenter"
    ]["results"][0]
    primary["hits"] = [
        {
            "skuId": "site5124000003",
            "displayName": "Used Pioneer DJ CDJ2000 DJ Player",
            "imageId": "000000124000003",
            "seoUrl": "/Used/Pioneer/Used-Pioneer-DJ-CDJ2000-DJ-Player-124000003.gc",
            "price": 1499.99,
            "storeName": "Dallas, TX",
            "stores": ["Dallas"],
            "condition": {"lvl0": "Used", "lvl1": "Used > Good"},
        }
    ]
    primary["nbPages"] = 1
    html = f'<script id="__NEXT_DATA__">{json.dumps(payload)}</script>'

    page = parse_store_page(
        html,
        expected_store="Round Rock",
        source_category="Pro Audio",
        max_price_cents=50_000,
        excluded_ids=frozenset({"site5124000003"}),
    )

    assert page.listings == []
    assert page.suppressed_ids == []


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
        if "categories.lvl1" in url:
            return f'<script id="__NEXT_DATA__">{_payload_with([], nb_pages=0)}</script>'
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
    assert len(requested) == 3
    assert "categories.lvl1%3APro+Audio+%3E+DJ+Gear" in requested[0]
    assert "filters=categories.lvl0%3AKeyboards+%26+MIDI" in requested[1]
    assert "page=2" in requested[2]


def test_collector_marks_later_page_failure_partial_without_discarding_results() -> None:
    payload = json.loads(FIXTURE.read_text())
    primary = payload["props"]["pageProps"]["serverState"]["initialResults"][
        "guitarcenter"
    ]["results"][0]
    primary["hits"] = [primary["hits"][0]]
    primary["nbPages"] = 2

    def fetch(url: str) -> str:
        if "categories.lvl1" in url:
            return f'<script id="__NEXT_DATA__">{_payload_with([], nb_pages=0)}</script>'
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


def _payload_with(
    hits: list[dict],
    *,
    nb_pages: int = 1,
    page: int = 0,
    lvl1_facets: dict[str, int] | None = None,
) -> str:
    payload = json.loads(FIXTURE.read_text())
    primary = payload["props"]["pageProps"]["serverState"]["initialResults"][
        "guitarcenter"
    ]["results"][0]
    primary["hits"] = hits
    primary["nbPages"] = nb_pages
    primary["page"] = page
    if lvl1_facets is not None:
        primary["facets"] = {"categories.lvl1": lvl1_facets}
    else:
        primary.pop("facets", None)
    return json.dumps(payload)


def _hit(sku: str, name: str, price: float, *, store: str = "Round Rock") -> dict:
    return {
        "skuId": sku,
        "displayName": name,
        "imageId": f"000000{sku[-6:]}",
        "seoUrl": f"/Used/{name.replace(' ', '-')}-{sku[-6:]}.gc",
        "price": price,
        "storeName": f"{store}, TX",
        "stores": [store],
        "condition": {"lvl0": "Used", "lvl1": "Used > Good"},
    }


def test_collect_guitar_center_excludes_the_dj_gear_taxonomy_without_false_positives() -> None:
    dj_hit = _hit("site5125000001", "Used RANE TTM57SL DJ Mixer", 284.99)
    wanted_sampler = _hit("site5125000002", "Used Pioneer DJ Toraiz SP-16 Sampler", 479.99)
    wanted_mixer = _hit("site5125000003", "Used PreSonus Studio Live 16.4.2 Digital Mixer", 449.99)
    requested: list[str] = []

    def fetch(url: str) -> str:
        requested.append(url)
        if "categories.lvl1" in url:
            return (
                '<script id="__NEXT_DATA__">'
                f"{_payload_with([dj_hit], lvl1_facets={'Pro Audio > DJ Gear': 1})}"
                "</script>"
            )
        return (
            '<script id="__NEXT_DATA__">'
            f"{_payload_with([dj_hit, wanted_sampler, wanted_mixer], lvl1_facets={'Pro Audio > DJ Gear': 1})}"
            "</script>"
        )

    result = collect_guitar_center(
        store_names=("Round Rock",),
        store_urls=("https://www.guitarcenter.com/Round-Rock/Used",),
        categories=("Pro Audio",),
        max_price_cents=50_000,
        fetch_html=fetch,
        request_delay=0,
    )

    assert result.complete is True
    assert result.error is None
    assert [listing.source_listing_id for listing in result.listings] == [
        "site5125000002",
        "site5125000003",
    ]
    assert result.suppressed_listing_ids == frozenset({"site5125000001"})
    assert any("categories.lvl1%3APro+Audio+%3E+DJ+Gear" in url for url in requested)


def test_collect_guitar_center_treats_missing_dj_gear_page_as_no_dj_inventory() -> None:
    wanted = _hit("site5126000001", "Used Fender Mustang I Guitar Combo Amp", 199.99)
    requested: list[str] = []

    def fetch(url: str) -> str:
        requested.append(url)
        if "categories.lvl1" in url:
            raise HTTPError(url, 404, "Not Found", None, None)
        return f'<script id="__NEXT_DATA__">{_payload_with([wanted])}</script>'

    result = collect_guitar_center(
        store_names=("Round Rock",),
        store_urls=("https://www.guitarcenter.com/Round-Rock/Used",),
        categories=("Amplifiers & Effects",),
        max_price_cents=50_000,
        fetch_html=fetch,
        request_delay=0,
    )

    assert result.complete is True
    assert result.error is None
    assert [listing.source_listing_id for listing in result.listings] == ["site5126000001"]
    assert result.suppressed_listing_ids == frozenset()
    assert any("categories.lvl1" in url for url in requested)


def test_dj_gear_harvest_failure_never_leaks_excluded_listings() -> None:
    dj_hit = _hit("site5127000001", "Used RANE TTM57SL DJ Mixer", 284.99)
    wanted = _hit("site5127000002", "Used Fender Mustang I Guitar Combo Amp", 199.99)

    def fetch(url: str) -> str:
        if "categories.lvl1" in url:
            if "page=2" in url:
                raise TimeoutError("timed out")
            return f'<script id="__NEXT_DATA__">{_payload_with([dj_hit], nb_pages=2)}</script>'
        return f'<script id="__NEXT_DATA__">{_payload_with([wanted])}</script>'

    result = collect_guitar_center(
        store_names=("Round Rock",),
        store_urls=("https://www.guitarcenter.com/Round-Rock/Used",),
        categories=("Amplifiers & Effects",),
        max_price_cents=50_000,
        fetch_html=fetch,
        request_delay=0,
    )

    assert result.complete is False
    assert result.error is not None
    assert "DJ Gear" in result.error
    assert result.listings == []
    assert result.suppressed_listing_ids == frozenset()


def test_dj_gear_harvest_404_on_later_page_is_not_treated_as_empty() -> None:
    dj_hit = _hit("site5128000001", "Used RANE TTM57SL DJ Mixer", 284.99)

    def fetch(url: str) -> str:
        if "categories.lvl1" in url:
            if "page=2" in url:
                raise HTTPError(url, 404, "Not Found", None, None)
            return f'<script id="__NEXT_DATA__">{_payload_with([dj_hit], nb_pages=2)}</script>'
        return f'<script id="__NEXT_DATA__">{_payload_with([dj_hit])}</script>'

    result = collect_guitar_center(
        store_names=("Round Rock",),
        store_urls=("https://www.guitarcenter.com/Round-Rock/Used",),
        categories=("Pro Audio",),
        max_price_cents=50_000,
        fetch_html=fetch,
        request_delay=0,
    )

    assert result.complete is False
    assert result.error is not None
    assert "DJ Gear" in result.error
    assert result.listings == []
    assert result.suppressed_listing_ids == frozenset()


def test_page_count_shrinking_mid_scan_is_reported_instead_of_truncating() -> None:
    dj_page_one = _hit("site5129000001", "Used RANE TTM57SL DJ Mixer", 284.99)
    dj_page_two = _hit("site5129000002", "Used Pioneer DJ CDJ2000 DJ Player", 399.99)
    dj_page_three = _hit("site5129000003", "Used Behringer DDM4000 DJ Mixer", 349.99)

    def fetch(url: str) -> str:
        if "categories.lvl1" in url:
            if "page=2" in url:
                return (
                    '<script id="__NEXT_DATA__">'
                    f"{_payload_with([dj_page_two], nb_pages=1, page=1)}"
                    "</script>"
                )
            return f'<script id="__NEXT_DATA__">{_payload_with([dj_page_one], nb_pages=3)}</script>'
        return (
            '<script id="__NEXT_DATA__">'
            f"{_payload_with([dj_page_one, dj_page_two, dj_page_three])}"
            "</script>"
        )

    result = collect_guitar_center(
        store_names=("Round Rock",),
        store_urls=("https://www.guitarcenter.com/Round-Rock/Used",),
        categories=("Pro Audio",),
        max_price_cents=50_000,
        fetch_html=fetch,
        request_delay=0,
    )

    assert result.complete is False
    assert result.error is not None
    assert "DJ Gear" in result.error
    assert result.listings == []
    assert result.suppressed_listing_ids == frozenset()


def test_unverifiable_dj_gear_exclusion_fails_the_store_instead_of_leaking() -> None:
    dj_hit = _hit("site5130000001", "Used RANE TTM57SL DJ Mixer", 284.99)
    wanted = _hit("site5130000002", "Used Fender Mustang I Guitar Combo Amp", 199.99)

    def fetch(url: str) -> str:
        if "categories.lvl1" in url:
            # Taxonomy renamed or filter rejected: the harvest sees nothing.
            raise HTTPError(url, 404, "Not Found", None, None)
        return (
            '<script id="__NEXT_DATA__">'
            f"{_payload_with([dj_hit, wanted], lvl1_facets={'Pro Audio > DJ Gear': 11})}"
            "</script>"
        )

    result = collect_guitar_center(
        store_names=("Round Rock",),
        store_urls=("https://www.guitarcenter.com/Round-Rock/Used",),
        categories=("Pro Audio",),
        max_price_cents=50_000,
        fetch_html=fetch,
        request_delay=0,
    )

    assert result.complete is False
    assert result.error is not None
    assert "DJ Gear" in result.error
    assert result.listings == []
    assert result.suppressed_listing_ids == frozenset()


def test_partially_enumerated_dj_gear_exclusion_fails_the_store() -> None:
    dj_enumerated = _hit("site9200000011", "Used RANE TTM57SL DJ Mixer", 284.99)
    dj_missed = _hit("site9200000012", "Used Pioneer DJ CDJ2000 DJ Player", 399.99)

    def fetch(url: str) -> str:
        if "categories.lvl1" in url:
            if "page=2" in url:
                # A well-formed page that simply carries no records: the
                # harvest sees a subset of the family with no error signalled.
                return (
                    '<script id="__NEXT_DATA__">'
                    f"{_payload_with([], nb_pages=2, page=1)}"
                    "</script>"
                )
            return f'<script id="__NEXT_DATA__">{_payload_with([dj_enumerated], nb_pages=2)}</script>'
        return (
            '<script id="__NEXT_DATA__">'
            f"{_payload_with([dj_enumerated, dj_missed], lvl1_facets={'Pro Audio > DJ Gear': 2})}"
            "</script>"
        )

    result = collect_guitar_center(
        store_names=("Round Rock",),
        store_urls=("https://www.guitarcenter.com/Round-Rock/Used",),
        categories=("Pro Audio",),
        max_price_cents=50_000,
        fetch_html=fetch,
        request_delay=0,
    )

    assert result.complete is False
    assert result.error is not None
    assert "DJ Gear" in result.error
    assert result.listings == []
    assert result.suppressed_listing_ids == frozenset()


def test_collect_guitar_center_fails_visibly_when_dj_gear_taxonomy_is_unreachable() -> None:
    def fetch(url: str) -> str:
        if "categories.lvl1" in url:
            raise TimeoutError("timed out")
        return f'<script id="__NEXT_DATA__">{_payload_with([])}</script>'

    result = collect_guitar_center(
        store_names=("Round Rock",),
        store_urls=("https://www.guitarcenter.com/Round-Rock/Used",),
        categories=("Pro Audio",),
        max_price_cents=50_000,
        fetch_html=fetch,
        request_delay=0,
    )

    assert result.complete is False
    assert result.error is not None
    assert "DJ Gear" in result.error
    assert "timed out" in result.error
