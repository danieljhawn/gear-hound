from app import cli
from app.collectors.types import CollectionResult


def test_collect_cli_dry_run_selects_source_and_reports_result(
    monkeypatch, capsys
) -> None:
    captured: dict[str, object] = {}

    def fake_run_collection(engine, settings, *, sources):
        captured["sources"] = sources
        return [
            CollectionResult(
                source="guitar-center",
                listings=[],
                complete=True,
            )
        ]

    monkeypatch.setattr(cli, "run_collection", fake_run_collection)

    exit_code = cli.main(["collect", "--source", "guitar-center", "--dry-run"])

    assert exit_code == 0
    assert captured["sources"] == ("guitar-center",)
    assert "guitar-center: complete, 0 listings" in capsys.readouterr().out
