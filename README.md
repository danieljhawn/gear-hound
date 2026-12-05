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

Repository initialized. Implementation will follow the MVP plan using test-driven development.

The working implementation plan currently lives at:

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
