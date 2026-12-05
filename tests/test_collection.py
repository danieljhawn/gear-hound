from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.collection import run_collection
from app.collectors.types import CollectionResult, NormalizedListing
from app.config import Settings
from app.models import Base, CollectionRun, Listing


def test_run_collection_persists_listings_and_source_status() -> None:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    listing = NormalizedListing(
        source="guitar-center",
        source_listing_id="site5123000001",
        title="Used Korg Minilogue XD Synthesizer",
        price_cents=44_999,
        url="https://www.guitarcenter.com/Used/Korg/example.gc",
        location="Round Rock, TX",
        source_category="Keyboards & MIDI",
        image_url=None,
        raw_metadata={"category": "Synths/Keys", "store": "Round Rock"},
    )

    results = run_collection(
        engine,
        Settings(_env_file=None),
        sources=("guitar-center",),
        collector_overrides={
            "guitar-center": lambda: CollectionResult(
                source="guitar-center", listings=[listing], complete=True
            )
        },
    )

    assert results[0].complete is True
    with Session(engine) as session:
        stored = session.scalar(select(Listing))
        run = session.scalar(select(CollectionRun))
        assert stored is not None
        assert stored.source_listing_id == "site5123000001"
        assert run is not None
        assert run.source == "guitar-center"
        assert run.complete is True
        assert run.listing_count == 1
        assert run.error is None
