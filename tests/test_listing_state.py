import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.collectors.types import CollectionResult, NormalizedListing
from app.models import Base, Listing, ListingObservation, ListingState
from app.services.listing_state import (
    apply_collection_result,
    get_listing_first_seen,
    get_listing_states,
    load_active_listings,
    set_listing_state,
    sync_listings,
)


def sample_listing(*, title: str = "Fender Fat Strat", price_cents: int = 39000):
    return NormalizedListing(
        source="craigslist",
        source_listing_id="abc123",
        title=title,
        price_cents=price_cents,
        url="https://example.test/abc123",
        location="Austin",
        source_category="musical-instruments",
        image_url="https://images.example/fender.jpg",
        raw_metadata={"category": "Guitar"},
    )


def gc_listing():
    return NormalizedListing(
        source="guitar-center",
        source_listing_id="site5124000001",
        title="Used Pioneer DJ PLX-1000 Turntable",
        price_cents=49_999,
        url="https://www.guitarcenter.com/Used/Pioneer/example.gc",
        location="Round Rock, TX",
        source_category="Pro Audio",
        image_url="https://media.guitarcenter.com/is/image/MMGS7/000000124000001-00-600x600.jpg",
        raw_metadata={"category": "Recording", "store": "Round Rock"},
    )


def test_listing_state_survives_listing_refreshes() -> None:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)

    with Session(engine) as session:
        sync_listings(session, [sample_listing()])
        set_listing_state(session, "craigslist", "abc123", "interested")
        sync_listings(session, [sample_listing(title="Fender Fat Strat - reduced", price_cents=35000)])

        states = get_listing_states(session, [sample_listing()])
        stored = session.scalar(select(Listing).where(Listing.source_listing_id == "abc123"))

        assert states[("craigslist", "abc123")] == "interested"
        assert stored is not None
        assert stored.title == "Fender Fat Strat - reduced"
        assert stored.price_cents == 35000


def test_hidden_state_is_persisted_separately_from_listing() -> None:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)

    with Session(engine) as session:
        sync_listings(session, [sample_listing()])
        set_listing_state(session, "craigslist", "abc123", "hidden")

        state = session.scalar(select(ListingState))
        assert state is not None
        assert state.state == "hidden"


def test_invalid_listing_state_is_rejected() -> None:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)

    with Session(engine) as session:
        sync_listings(session, [sample_listing()])
        with pytest.raises(ValueError, match="Unsupported listing state"):
            set_listing_state(session, "craigslist", "abc123", "deleted")


def test_get_listing_first_seen_returns_persisted_timestamp() -> None:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    listing = sample_listing()

    with Session(engine) as session:
        sync_listings(session, [listing])
        persisted = session.scalar(select(Listing))
        assert persisted is not None

        timestamps = get_listing_first_seen(session, [listing])

        assert timestamps[(listing.source, listing.source_listing_id)] == persisted.first_seen_at


def test_complete_collection_archives_only_after_two_misses() -> None:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)

    with Session(engine) as session:
        apply_collection_result(
            session,
            CollectionResult(source="craigslist", listings=[sample_listing()], complete=True),
        )
        apply_collection_result(
            session,
            CollectionResult(source="craigslist", listings=[], complete=False, error="blocked"),
        )
        stored = session.scalar(select(Listing))
        assert stored is not None
        assert stored.consecutive_misses == 0
        assert stored.active is True

        apply_collection_result(
            session,
            CollectionResult(source="craigslist", listings=[], complete=True),
        )
        assert stored.consecutive_misses == 1
        assert stored.active is True

        apply_collection_result(
            session,
            CollectionResult(source="craigslist", listings=[], complete=True),
        )
        assert stored.consecutive_misses == 2
        assert stored.active is False


def test_collection_immediately_retires_actively_suppressed_listings() -> None:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)

    with Session(engine) as session:
        apply_collection_result(
            session,
            CollectionResult(source="guitar-center", listings=[gc_listing()], complete=True),
        )
        stored = session.scalar(select(Listing))
        assert stored is not None
        assert stored.active is True

        apply_collection_result(
            session,
            CollectionResult(
                source="guitar-center",
                listings=[],
                complete=True,
                suppressed_listing_ids=frozenset({"site5124000001"}),
            ),
        )

        assert stored.active is False


def test_incomplete_scan_does_not_retire_suppressed_listings() -> None:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)

    with Session(engine) as session:
        apply_collection_result(
            session,
            CollectionResult(source="guitar-center", listings=[gc_listing()], complete=True),
        )
        apply_collection_result(
            session,
            CollectionResult(
                source="guitar-center",
                listings=[],
                complete=False,
                error="page 2 failed",
                suppressed_listing_ids=frozenset({"site5124000001"}),
            ),
        )

        stored = session.scalar(select(Listing))
        assert stored is not None
        assert stored.active is True
        assert stored.consecutive_misses == 0


def test_load_active_listings_returns_persisted_normalized_records() -> None:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    listing = sample_listing()

    with Session(engine) as session:
        sync_listings(session, [listing])
        loaded = load_active_listings(session)

    assert loaded == [listing]


def test_collection_records_observation_only_when_listing_changes() -> None:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)

    with Session(engine) as session:
        first = sample_listing(price_cents=39_000)
        apply_collection_result(
            session,
            CollectionResult(source="craigslist", listings=[first], complete=True),
        )
        apply_collection_result(
            session,
            CollectionResult(source="craigslist", listings=[first], complete=True),
        )
        changed = sample_listing(price_cents=35_000)
        apply_collection_result(
            session,
            CollectionResult(source="craigslist", listings=[changed], complete=True),
        )

        observations = session.scalars(
            select(ListingObservation).order_by(ListingObservation.id)
        ).all()

    assert [observation.price_cents for observation in observations] == [39_000, 35_000]
    assert all(observation.available for observation in observations)
