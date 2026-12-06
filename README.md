# Gear Hound

Gear Hound is a private, single-user dashboard for discovering used music gear and local barter opportunities.

## MVP scope

- Daily Austin/Cedar Park Craigslist collection
- Local Guitar Center used inventory
- Music gear priced at $500 or less
- FSOT/WTT discovery across all local Craigslist categories, especially Electronics and Barter
- Explainable matching against saved interests and a personal My Gear inventory
- Responsive phone and desktop interface
- Interested, Hidden, Barter, and Archived views
- Password-protected deployment at `gear.overstimulationstation.com`

## Planned stack

- Python 3.12 and FastAPI
- Jinja2 and HTMX
- SQLite and SQLAlchemy
- HTTPX with Playwright fallback
- Docker Compose

## Status

The production dashboard supports persisted Craigslist and Guitar Center listings, combined filtering, Favorite/Ignore state, first-seen dates, and per-source collection health. Guitar Center collection covers Round Rock, Austin, and South Austin used inventory in Guitars, Bass, Amplifiers & Effects, Pro Audio, and Keyboards & MIDI, capped at $500.

Guitar Center items that Guitar Center itself files under `Pro Audio > DJ Gear` are excluded. The rule is taxonomy-based, not keyword-based: the collector reads the store's DJ Gear facet before each scan and drops exactly those SKUs, so MIDI and production controllers, samplers, synths, live/studio mixers, and stage pianos are unaffected. A previously collected DJ listing is retired from the feed on the next complete scan.

A dedicated Compose collector runs both sources immediately on startup and then once every 24 hours. Manual collection commands are:

```bash
python -m app.cli collect --source all
python -m app.cli collect --source guitar-center --dry-run
```

The broader working implementation plan lives at:

`/home/hermes/.hermes/plans/2026-11-22_054511-gear-hound-mvp.md`

## Restricted production deployment

Production Docker access remains root-owned. A one-time installer grants the `hermes` account permission to run one fixed Gear Hound deployer without granting general sudo or Docker access.

Install or refresh the deployer from a root shell:

```bash
cd /home/hermes/projects/gear-hound
bash ops/install-deployer.sh
```

After installation, deploy from the `hermes` account with:

```bash
sudo -n /usr/local/sbin/deploy-gear-hound
```

The deployer requires a clean `main` branch matching `origin/main`, verifies that `Dockerfile` and `compose.yaml` still match the root-approved copies, recreates only the app service, and waits for its health check. If either infrastructure file changes intentionally, rerun the installer as root to approve and install the new version.
