import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from urllib.request import Request, urlopen

from bs4 import BeautifulSoup

from app.collectors.types import CollectionResult, NormalizedListing
from app.services.classifier import classify_title

GUITAR_CENTER_BASE_URL = "https://www.guitarcenter.com"
GUITAR_CENTER_IMAGE_URL = "https://media.guitarcenter.com/is/image/MMGS7/{image_id}-00-600x600.jpg"


@dataclass(frozen=True, slots=True)
class ParsedStorePage:
    listings: list[NormalizedListing]
    page: int
    total_pages: int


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


def parse_store_page(
    html: str,
    *,
    expected_store: str,
    source_category: str,
    max_price_cents: int,
) -> ParsedStorePage:
    script = BeautifulSoup(html, "html.parser").select_one("#__NEXT_DATA__")
    if script is None or not script.string:
        raise ValueError("Guitar Center structured results are missing")
    try:
        result = _primary_results(json.loads(script.string))
    except json.JSONDecodeError as exc:
        raise ValueError("Guitar Center structured results are invalid JSON") from exc

    listings: list[NormalizedListing] = []
    for hit in result["hits"]:
        if not isinstance(hit, dict):
            continue
        stores = hit.get("stores") or []
        if expected_store not in stores:
            continue
        price_cents = _price_to_cents(hit.get("price"))
        if price_cents is None or price_cents > max_price_cents:
            continue
        sku = hit.get("skuId")
        title = hit.get("displayName")
        seo_url = hit.get("seoUrl")
        if not sku or not title or not seo_url:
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
    )


def fetch_store_html(url: str) -> str:
    request = Request(url, headers={"User-Agent": "GearHound/0.1 (+private local inventory monitor)"})
    with urlopen(request, timeout=30) as response:
        return response.read().decode("utf-8")


def _category_page_url(base_url: str, category: str, page_number: int) -> str:
    parts = urlsplit(base_url)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query.update(
        {
            "filters": f"categories.lvl0:{category}",
            "facetChangeCategory": category,
            "page": str(page_number),
        }
    )
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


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
    for store_name, store_url in zip(store_names, store_urls, strict=True):
        for category in categories:
            page_number = 1
            total_pages = 1
            while page_number <= total_pages:
                url = _category_page_url(store_url, category, page_number)
                try:
                    page = parse_store_page(
                        fetch_html(url),
                        expected_store=store_name,
                        source_category=category,
                        max_price_cents=max_price_cents,
                    )
                    expected_result_page = page_number - 1
                    if page.page != expected_result_page:
                        raise ValueError(
                            f"expected result page {expected_result_page} but received {page.page}"
                        )
                except (OSError, TimeoutError, ValueError) as exc:
                    return CollectionResult(
                        source="guitar-center",
                        listings=list(by_sku.values()),
                        complete=False,
                        error=(
                            f"{store_name} / {category} page {page_number} failed "
                            f"at {url}: {type(exc).__name__}: {exc}"
                        ),
                    )
                for listing in page.listings:
                    by_sku[listing.source_listing_id] = listing
                total_pages = page.total_pages
                page_number += 1
                if request_delay and page_number <= total_pages:
                    time.sleep(request_delay)

    return CollectionResult(
        source="guitar-center",
        listings=list(by_sku.values()),
        complete=True,
    )
