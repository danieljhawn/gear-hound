from collections.abc import Callable
from datetime import datetime

from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.collectors.craigslist import collect_craigslist
from app.collectors.guitar_center import collect_guitar_center
from app.collectors.types import CollectionResult
from app.config import Settings
from app.models import CollectionRun, utc_now
from app.services.listing_state import apply_collection_result

Collector = Callable[[], CollectionResult]


def _default_collectors(settings: Settings) -> dict[str, Collector]:
    return {
        "craigslist": lambda: collect_craigslist(
            area=settings.region,
            max_price_cents=settings.max_price * 100,
        ),
        "guitar-center": lambda: collect_guitar_center(
            store_names=settings.guitar_center_store_names,
            store_urls=settings.guitar_center_store_urls,
            categories=settings.guitar_center_categories,
            max_price_cents=settings.max_price * 100,
        ),
    }


def run_collection(
    engine: Engine,
    settings: Settings,
    *,
    sources: tuple[str, ...] = ("craigslist", "guitar-center"),
    collector_overrides: dict[str, Collector] | None = None,
) -> list[CollectionResult]:
    collectors = _default_collectors(settings)
    collectors.update(collector_overrides or {})
    results: list[CollectionResult] = []

    for source in sources:
        if source not in collectors:
            raise ValueError(f"Unsupported collection source: {source}")
        started_at: datetime = utc_now()
        try:
            result = collectors[source]()
        except (OSError, TimeoutError, ValueError) as exc:
            result = CollectionResult(
                source=source,
                listings=[],
                complete=False,
                error=f"{type(exc).__name__}: {exc}",
            )
        finished_at = utc_now()
        with Session(engine) as session:
            apply_collection_result(session, result)
            session.add(
                CollectionRun(
                    source=source,
                    started_at=started_at,
                    finished_at=finished_at,
                    complete=result.complete,
                    listing_count=len(result.listings),
                    error=result.error,
                )
            )
            session.commit()
        results.append(result)

    return results
