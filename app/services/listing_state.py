from collections.abc import Iterable
from datetime import datetime

from sqlalchemy import select, tuple_
from sqlalchemy.orm import Session

from app.collectors.types import CollectionResult, NormalizedListing
from app.models import Listing, ListingObservation, ListingState, utc_now

SUPPORTED_STATES = {"normal", "interested", "hidden"}


def sync_listings(session: Session, listings: Iterable[NormalizedListing]) -> None:
    for item in listings:
        listing = session.scalar(
            select(Listing).where(
                Listing.source == item.source,
                Listing.source_listing_id == item.source_listing_id,
            )
        )
        changed = listing is None or any(
            (
                listing.title != item.title,
                listing.price_cents != item.price_cents,
                listing.location != item.location,
                not listing.active,
            )
        )
        if listing is None:
            listing = Listing(
                source=item.source,
                source_listing_id=item.source_listing_id,
                url=item.url,
                title=item.title,
                price_cents=item.price_cents,
            )
            session.add(listing)
        listing.url = item.url
        listing.title = item.title
        listing.price_cents = item.price_cents
        listing.location = item.location
        listing.source_category = item.source_category
        listing.normalized_category = item.raw_metadata.get("category")
        listing.image_url = item.image_url
        listing.source_posted_at = item.source_posted_at
        listing.last_seen_at = utc_now()
        listing.active = True
        listing.consecutive_misses = 0
        listing.raw_metadata = item.raw_metadata
        if changed:
            session.flush()
            session.add(
                ListingObservation(
                    listing_id=listing.id,
                    price_cents=item.price_cents,
                    available=True,
                    title=item.title,
                    location=item.location,
                )
            )
    session.commit()


def apply_collection_result(
    session: Session,
    result: CollectionResult,
    *,
    archive_miss_threshold: int = 2,
) -> None:
    sync_listings(session, result.listings)
    if not result.complete:
        return

    seen_ids = {listing.source_listing_id for listing in result.listings}
    suppressed_ids = result.suppressed_listing_ids
    stored_listings = session.scalars(select(Listing).where(Listing.source == result.source))
    for listing in stored_listings:
        if listing.source_listing_id in suppressed_ids:
            listing.active = False
            listing.consecutive_misses = archive_miss_threshold
            continue
        if listing.source_listing_id in seen_ids:
            continue
        listing.consecutive_misses += 1
        if listing.consecutive_misses >= archive_miss_threshold:
            listing.active = False
    session.commit()


def load_active_listings(session: Session) -> list[NormalizedListing]:
    rows = session.scalars(
        select(Listing).where(Listing.active.is_(True)).order_by(Listing.first_seen_at.desc())
    )
    return [
        NormalizedListing(
            source=row.source,
            source_listing_id=row.source_listing_id,
            title=row.title,
            price_cents=row.price_cents,
            url=row.url,
            location=row.location,
            source_category=row.source_category,
            image_url=row.image_url,
            raw_metadata=row.raw_metadata,
            source_posted_at=row.source_posted_at,
        )
        for row in rows
    ]


def get_listing_states(
    session: Session, listings: Iterable[NormalizedListing]
) -> dict[tuple[str, str], str]:
    states: dict[tuple[str, str], str] = {}
    for item in listings:
        state = session.scalar(
            select(ListingState)
            .join(Listing, Listing.id == ListingState.listing_id)
            .where(
                Listing.source == item.source,
                Listing.source_listing_id == item.source_listing_id,
            )
        )
        states[(item.source, item.source_listing_id)] = state.state if state else "normal"
    return states


def get_listing_first_seen(
    session: Session, listings: Iterable[NormalizedListing]
) -> dict[tuple[str, str], datetime]:
    identities = {(item.source, item.source_listing_id) for item in listings}
    if not identities:
        return {}
    rows = session.execute(
        select(Listing.source, Listing.source_listing_id, Listing.first_seen_at).where(
            tuple_(Listing.source, Listing.source_listing_id).in_(identities)
        )
    )
    return {(source, source_listing_id): first_seen_at for source, source_listing_id, first_seen_at in rows}


def set_listing_state(
    session: Session, source: str, source_listing_id: str, state: str
) -> None:
    if state not in SUPPORTED_STATES:
        raise ValueError(f"Unsupported listing state: {state}")
    listing = session.scalar(
        select(Listing).where(
            Listing.source == source,
            Listing.source_listing_id == source_listing_id,
        )
    )
    if listing is None:
        raise LookupError(f"Listing not found: {source}/{source_listing_id}")
    listing_state = session.scalar(
        select(ListingState).where(ListingState.listing_id == listing.id)
    )
    if listing_state is None:
        listing_state = ListingState(listing_id=listing.id)
        session.add(listing_state)
    listing_state.state = state
    session.commit()
