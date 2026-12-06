import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal
from urllib.error import HTTPError
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from urllib.request import Request, urlopen

from bs4 import BeautifulSoup

from app.collectors.types import CollectionResult, NormalizedListing
from app.services.classifier import classify_title

GUITAR_CENTER_BASE_URL = "https://www.guitarcenter.com"
GUITAR_CENTER_IMAGE_URL = "https://media.guitarcenter.com/is/image/MMGS7/{image_id}-00-600x600.jpg"
DJ_GEAR_FILTER = "categories.lvl1:Pro Audio > DJ Gear"
DJ_GEAR_FACET_LABEL = "DJ Gear"
DJ_GEAR_PARENT_CATEGORY = "Pro Audio"
DJ_GEAR_FACET_PATH = "Pro Audio > DJ Gear"


@dataclass(frozen=True, slots=True)
class ParsedStorePage:
    listings: list[NormalizedListing]
    page: int
    total_pages: int
    suppressed_ids: list[str] = field(default_factory=list)
    lvl1_facets: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class PageBatch:
    listings: list[NormalizedListing]
    suppressed_ids: list[str]
    lvl1_facets: dict[str, int]


def _price_to_cents(value: object) -> int | None:
    if value is None:
        return None
    try:
        return int(Decimal(str(value)) * 100)
    except (ArithmeticError, ValueError):
        return None


def _primary_results(payload: dict) -> dict:
    try:
        results = payload["props"]["pageProps"]["serverState"]["initialResults"][
            "guitarcenter"
        ]["results"]
    except (KeyError, TypeError) as exc:
        raise ValueError("Guitar Center structured results are missing") from exc
    candidates = [
        result
        for result in results
        if isinstance(result, dict)
        and isinstance(result.get("hits"), list)
        and int(result.get("hitsPerPage", 0)) > 0
    ]
    if not candidates:
        raise ValueError("Guitar Center structured results contain no inventory page")
    return max(candidates, key=lambda result: len(result["hits"]))


def _lvl1_facets(result: dict) -> dict[str, int]:
    facets = result.get("facets")
    if not isinstance(facets, dict):
        return {}
    lvl1 = facets.get("categories.lvl1")
    if not isinstance(lvl1, dict):
        return {}
    return {str(name): int(count) for name, count in lvl1.items() if isinstance(count, int)}


def parse_store_page(
    html: str,
    *,
    expected_store: str,
    source_category: str,
    max_price_cents: int | None = None,
    excluded_ids: frozenset[str] = frozenset(),
) -> ParsedStorePage:
    script = BeautifulSoup(html, "html.parser").select_one("#__NEXT_DATA__")
    if script is None or not script.string:
        raise ValueError("Guitar Center structured results are missing")
    try:
        result = _primary_results(json.loads(script.string))
    except json.JSONDecodeError as exc:
        raise ValueError("Guitar Center structured results are invalid JSON") from exc

    listings: list[NormalizedListing] = []
    suppressed_ids: list[str] = []
    for hit in result["hits"]:
        if not isinstance(hit, dict):
            continue
        stores = hit.get("stores") or []
        if expected_store not in stores:
            continue
        price_cents = _price_to_cents(hit.get("price"))
        if price_cents is None:
            continue
        if max_price_cents is not None and price_cents > max_price_cents:
            continue
        sku = hit.get("skuId")
        title = hit.get("displayName")
        seo_url = hit.get("seoUrl")
        if not sku or not title or not seo_url:
            continue
        if str(sku) in excluded_ids:
            # Guitar Center files this item under its own excluded taxonomy
            # (for example Pro Audio > DJ Gear). Report it so any copy already
            # stored is retired immediately.
            suppressed_ids.append(str(sku))
            continue
        image_id = hit.get("imageId")
        condition = hit.get("condition")
        if not isinstance(condition, dict):
            condition = {}
        listings.append(
            NormalizedListing(
                source="guitar-center",
                source_listing_id=str(sku),
                title=str(title),
                price_cents=price_cents,
                url=f"{GUITAR_CENTER_BASE_URL}{seo_url}",
                location=hit.get("storeName") or expected_store,
                source_category=source_category,
                image_url=(
                    GUITAR_CENTER_IMAGE_URL.format(image_id=image_id) if image_id else None
                ),
                raw_metadata={
                    "category": classify_title(str(title)),
                    "condition": condition.get("lvl1") or condition.get("lvl0"),
                    "store": expected_store,
                },
            )
        )

    return ParsedStorePage(
        listings=listings,
        page=int(result.get("page", 0)),
        total_pages=int(result.get("nbPages", 1)),
        suppressed_ids=suppressed_ids,
        lvl1_facets=_lvl1_facets(result),
    )


def fetch_store_html(url: str) -> str:
    request = Request(url, headers={"User-Agent": "GearHound/0.1 (+private local inventory monitor)"})
    with urlopen(request, timeout=30) as response:
        return response.read().decode("utf-8")


def _filtered_page_url(
    base_url: str, filters: str, facet_label: str, page_number: int
) -> str:
    parts = urlsplit(base_url)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query.update(
        {
            "filters": filters,
            "facetChangeCategory": facet_label,
            "page": str(page_number),
        }
    )
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


class PageCollectionError(ValueError):
    """A page failure that still carries whatever was collected before it."""

    def __init__(
        self,
        message: str,
        listings: list[NormalizedListing],
        suppressed: list[str],
        status_code: int | None = None,
        page_number: int = 0,
    ) -> None:
        super().__init__(message)
        self.listings = listings
        self.suppressed = suppressed
        self.status_code = status_code
        self.page_number = page_number


def _collect_filtered_pages(
    *,
    store_name: str,
    store_url: str,
    filters: str,
    facet_label: str,
    source_category: str,
    max_price_cents: int | None,
    excluded_ids: frozenset[str],
    fetch_html: Callable[[str], str],
    request_delay: float,
) -> PageBatch:
    listings: list[NormalizedListing] = []
    suppressed: list[str] = []
    lvl1_facets: dict[str, int] = {}
    page_number = 1
    total_pages = 1
    while page_number <= total_pages:
        url = _filtered_page_url(store_url, filters, facet_label, page_number)
        try:
            page = parse_store_page(
                fetch_html(url),
                expected_store=store_name,
                source_category=source_category,
                max_price_cents=max_price_cents,
                excluded_ids=excluded_ids,
            )
        except HTTPError as exc:
            raise PageCollectionError(
                f"{facet_label} page {page_number} failed at {url}: "
                f"{type(exc).__name__}: {exc}",
                listings,
                suppressed,
                status_code=exc.code,
                page_number=page_number,
            ) from exc
        except (OSError, TimeoutError, ValueError) as exc:
            raise PageCollectionError(
                f"{facet_label} page {page_number} failed at {url}: "
                f"{type(exc).__name__}: {exc}",
                listings,
                suppressed,
                page_number=page_number,
            ) from exc
        expected_result_page = page_number - 1
        if page.page != expected_result_page:
            raise PageCollectionError(
                f"{facet_label} page {page_number} at {url}: "
                f"expected result page {expected_result_page} but received {page.page}",
                listings,
                suppressed,
                page_number=page_number,
            )
        if page_number > 1 and page.total_pages < total_pages:
            # A page count that shrinks mid-scan means the source answered from
            # an inconsistent snapshot. Silently following the smaller count
            # would truncate the scan and report it as complete.
            raise PageCollectionError(
                f"{facet_label} page {page_number} at {url}: source reported "
                f"{page.total_pages} pages after {total_pages}, so the scan cannot "
                f"be completed consistently",
                listings,
                suppressed,
                page_number=page_number,
            )
        listings.extend(page.listings)
        suppressed.extend(page.suppressed_ids)
        if page_number == 1:
            lvl1_facets = page.lvl1_facets
        # Follow the page count the source reports for this scan.
        total_pages = page.total_pages
        page_number += 1
        if request_delay and page_number <= total_pages:
            time.sleep(request_delay)
    return PageBatch(listings=listings, suppressed_ids=suppressed, lvl1_facets=lvl1_facets)


def _collect_excluded_ids(
    *,
    store_name: str,
    store_url: str,
    fetch_html: Callable[[str], str],
    request_delay: float,
) -> frozenset[str]:
    try:
        batch = _collect_filtered_pages(
            store_name=store_name,
            store_url=store_url,
            filters=DJ_GEAR_FILTER,
            facet_label=DJ_GEAR_FACET_LABEL,
            source_category="Pro Audio",
            # Exclude the whole family, not just the part inside the price cap:
            # the facet count used to verify this harvest is not price-limited.
            max_price_cents=None,
            excluded_ids=frozenset(),
            fetch_html=fetch_html,
            request_delay=request_delay,
        )
    except PageCollectionError as exc:
        # Guitar Center answers a store/facet combination with no local
        # inventory using HTTP 404 on the first page. A 404 on any later page
        # means the enumeration is incomplete, and a partial exclusion set
        # would let excluded items through, so only the first page is
        # tolerated. Every other failure stays visible.
        if exc.status_code == 404 and exc.page_number == 1:
            return frozenset()
        raise
    return frozenset(listing.source_listing_id for listing in batch.listings)


def _dj_gear_drift(lvl1_facets: dict[str, int], excluded_ids: frozenset[str]) -> str | None:
    reported = lvl1_facets.get(DJ_GEAR_FACET_PATH, 0)
    enumerated = len(excluded_ids)
    if enumerated < reported:
        return (
            f"{DJ_GEAR_FACET_LABEL} exclusion could not be verified: the "
            f"{DJ_GEAR_PARENT_CATEGORY} facet reports {reported} items filed under "
            f"{DJ_GEAR_FACET_PATH} but only {enumerated} were enumerated"
        )
    return None


def collect_guitar_center(
    *,
    store_names: tuple[str, ...],
    store_urls: tuple[str, ...],
    categories: tuple[str, ...],
    max_price_cents: int,
    fetch_html: Callable[[str], str] = fetch_store_html,
    request_delay: float = 0.25,
) -> CollectionResult:
    if len(store_names) != len(store_urls):
        raise ValueError("Guitar Center store names and URLs must have the same length")

    by_sku: dict[str, NormalizedListing] = {}
    suppressed: set[str] = set()
    excluded_ids: set[str] = set()
    for store_name, store_url in zip(store_names, store_urls, strict=True):
        try:
            store_excluded_ids = _collect_excluded_ids(
                store_name=store_name,
                store_url=store_url,
                fetch_html=fetch_html,
                request_delay=request_delay,
            )
        except PageCollectionError as exc:
            # The exclusion set is unknowable for this store, so nothing it
            # harvested may be treated as wanted inventory.
            return CollectionResult(
                source="guitar-center",
                listings=[listing for key, listing in by_sku.items() if key not in excluded_ids],
                complete=False,
                error=f"{store_name} / {exc}",
            )
        excluded_ids.update(store_excluded_ids)
        store_keys_before = set(by_sku)

        for category in categories:
            try:
                batch = _collect_filtered_pages(
                    store_name=store_name,
                    store_url=store_url,
                    filters=f"categories.lvl0:{category}",
                    facet_label=category,
                    source_category=category,
                    max_price_cents=max_price_cents,
                    excluded_ids=frozenset(store_excluded_ids),
                    fetch_html=fetch_html,
                    request_delay=request_delay,
                )
            except PageCollectionError as exc:
                for listing in exc.listings:
                    by_sku[listing.source_listing_id] = listing
                suppressed.update(exc.suppressed)
                return CollectionResult(
                    source="guitar-center",
                    listings=[
                        listing for key, listing in by_sku.items() if key not in excluded_ids
                    ],
                    complete=False,
                    error=f"{store_name} / {exc}",
                )
            if category == DJ_GEAR_PARENT_CATEGORY:
                drift = _dj_gear_drift(batch.lvl1_facets, store_excluded_ids)
                if drift is not None:
                    # The parent category still reports the family, but the
                    # harvest enumerated nothing, so the exclusion cannot be
                    # trusted. Drop this store's listings entirely rather than
                    # admit items that should have been excluded.
                    return CollectionResult(
                        source="guitar-center",
                        listings=[
                            listing
                            for key, listing in by_sku.items()
                            if key in store_keys_before
                        ],
                        complete=False,
                        error=f"{store_name} / {drift}",
                    )
            for listing in batch.listings:
                by_sku[listing.source_listing_id] = listing
            suppressed.update(batch.suppressed_ids)

    return CollectionResult(
        source="guitar-center",
        listings=[listing for key, listing in by_sku.items() if key not in excluded_ids],
        complete=True,
        suppressed_listing_ids=frozenset(suppressed),
    )
