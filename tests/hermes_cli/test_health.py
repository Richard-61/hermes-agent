import json
import sys
from pathlib import Path
from types import SimpleNamespace

from rich.console import Console

from hermes_cli.health import collect_health, show_health


def test_collect_health_summarizes_gateway_cron_skills_and_repo(tmp_path):
    cron_dir = tmp_path / "cron"
    cron_dir.mkdir()
    (cron_dir / "jobs.json").write_text(
        json.dumps(
            {
                "jobs": [
                    {"id": "ok", "enabled": True, "last_status": "ok"},
                    {"id": "bad", "enabled": True, "last_status": "error"},
                    {"id": "off", "enabled": False, "last_status": "ok"},
                ]
            }
        ),
        encoding="utf-8",
    )
    skills_dir = tmp_path / "skills"
    skill = skills_dir / "weak" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("---\nname: weak\ndescription: Weak\n---\n# Weak\n", encoding="utf-8")

    report = collect_health(
        hermes_home=tmp_path,
        config={"model": {"default": "gpt-5.5", "provider": "openai-codex"}},
        gateway_snapshot_fn=lambda: SimpleNamespace(running=True, manager="launchd", gateway_pids=[1234]),
        skill_dirs=[skills_dir],
        repo_status_fn=lambda: ("warn", "3 changed files"),
    )

    by_component = {item.component: item for item in report.items}
    assert report.overall_status == "error"
    assert by_component["model"].status == "ok"
    assert by_component["gateway"].summary == "running via launchd"
    assert by_component["cron"].status == "error"
    assert by_component["cron"].summary == "2 active / 3 total, 1 last error"
    assert by_component["skills"].status == "warn"
    assert "1 need work" in by_component["skills"].summary
    assert by_component["repo"].status == "warn"


def test_collect_health_does_not_expose_secret_env_values(monkeypatch, tmp_path):
    monkeypatch.setenv("FEISHU_APP_ID", "cli_xxx_secret_should_not_print")
    monkeypatch.setenv("FEISHU_APP_SECRET", "very-secret-value")
    monkeypatch.setenv("WEIXIN_ACCOUNT_ID", "wx-secret-value")

    report = collect_health(
        hermes_home=tmp_path,
        config={"model": "gpt-5.5"},
        gateway_snapshot_fn=lambda: SimpleNamespace(running=False, manager="launchd", gateway_pids=[]),
        skill_dirs=[],
        repo_status_fn=lambda: ("ok", "clean"),
    )

    encoded = json.dumps(report.to_dict(), ensure_ascii=False)
    assert "very-secret-value" not in encoded
    assert "cli_xxx_secret_should_not_print" not in encoded
    assert "wx-secret-value" not in encoded
    assert "Feishu configured" in encoded
    assert "Weixin configured" in encoded


def test_show_health_prints_actionable_table(tmp_path):
    console = Console(record=True, width=120, color_system=None)

    show_health(
        SimpleNamespace(json=False),
        console=console,
        report=collect_health(
            hermes_home=tmp_path,
            config={"model": "gpt-5.5"},
            gateway_snapshot_fn=lambda: SimpleNamespace(running=True, manager="manual", gateway_pids=[]),
            skill_dirs=[],
            repo_status_fn=lambda: ("ok", "clean"),
        ),
    )

    output = console.export_text()
    assert "Hermes Health" in output
    assert "gateway" in output
    assert "cron" in output
    assert "No secrets are shown" in output


def test_cli_health_routes_to_health_command(monkeypatch):
    from hermes_cli.main import main

    captured = {}

    def fake_show_health(args):
        captured["json"] = args.json

    monkeypatch.setattr("hermes_cli.health.show_health", fake_show_health)
    monkeypatch.setattr(sys, "argv", ["hermes", "health", "--json"])

    main()

    assert captured == {"json": True}
