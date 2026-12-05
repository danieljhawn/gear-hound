import argparse
from collections.abc import Sequence

from sqlalchemy import create_engine

from app.collection import run_collection
from app.config import Settings
from app.db import create_database_engine
from app.models import Base


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="gear-hound")
    subparsers = parser.add_subparsers(dest="command", required=True)
    collect = subparsers.add_parser("collect", help="collect marketplace listings")
    collect.add_argument(
        "--source",
        choices=("all", "craigslist", "guitar-center"),
        default="all",
    )
    collect.add_argument("--dry-run", action="store_true")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = Settings()
    if args.dry_run:
        engine = create_engine("sqlite+pysqlite:///:memory:")
        Base.metadata.create_all(engine)
    else:
        engine = create_database_engine(settings.database_url)

    sources = (
        ("craigslist", "guitar-center") if args.source == "all" else (args.source,)
    )
    results = run_collection(engine, settings, sources=sources)
    for result in results:
        state = "complete" if result.complete else "partial/failed"
        print(f"{result.source}: {state}, {len(result.listings)} listings")
        if result.error:
            print(f"  error: {result.error}")
    return 0 if all(result.complete for result in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
