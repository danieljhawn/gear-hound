import subprocess
from pathlib import Path

PROJECT_ROOT = Path(__file__).parents[1]
DEPLOYER = PROJECT_ROOT / "ops" / "deploy-gear-hound"
INSTALLER = PROJECT_ROOT / "ops" / "install-deployer.sh"
SUDOERS = PROJECT_ROOT / "ops" / "gear-hound-deploy.sudoers"


def run_script(path: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(path)],
        cwd=PROJECT_ROOT,
        capture_output=True,
        check=False,
        text=True,
    )


def test_deployer_rejects_direct_non_root_execution() -> None:
    result = run_script(DEPLOYER)

    assert result.returncode != 0
    assert "must run as root via sudo" in result.stderr


def test_installer_rejects_direct_non_root_execution() -> None:
    result = run_script(INSTALLER)

    assert result.returncode != 0
    assert "run this installer as root" in result.stderr


def test_sudoers_rule_grants_only_fixed_deployer_command() -> None:
    meaningful_lines = [
        line.strip()
        for line in SUDOERS.read_text().splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]

    assert meaningful_lines == [
        "hermes ALL=(root) NOPASSWD: /usr/local/sbin/deploy-gear-hound"
    ]


def test_deployer_pins_project_and_rejects_arguments() -> None:
    script = DEPLOYER.read_text()

    assert "readonly REPO=/home/hermes/projects/gear-hound" in script
    assert '[[ $# -eq 0 ]]' in script
    assert "approved-infrastructure.sha256" in script
    assert '[[ "$local_head" == "$remote_head" ]]' in script
    assert "--force-recreate app collector" in script


def test_compose_runs_daily_collector_with_shared_data_volume() -> None:
    compose = (PROJECT_ROOT / "compose.yaml").read_text()

    assert "collector:" in compose
    assert "python -m app.cli collect --source all" in compose
    assert "sleep 86400" in compose
    assert "gear_hound_data:/data" in compose
