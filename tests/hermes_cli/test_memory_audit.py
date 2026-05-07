import sys
from pathlib import Path

from rich.console import Console

from hermes_cli.memory_audit import collect_memory_audit, show_memory_audit


def test_collect_memory_audit_reports_occupancy_duplicates_and_safe_recommendations(tmp_path):
    mem_dir = tmp_path / "memories"
    mem_dir.mkdir()
    (mem_dir / "MEMORY.md").write_text(
        """
Hermes relay token is sk-should-not-be-printed.
A股策略 SOP：先下载数据，再回测，再验证。
A股策略 SOP：先下载数据，再回测，再验证。
临时进度：昨天已经完成 health 命令推送。
""".strip(),
        encoding="utf-8",
    )
    (mem_dir / "USER.md").write_text(
        "用户偏好中文交流。\n用户偏好中文交流。\n",
        encoding="utf-8",
    )

    report = collect_memory_audit(mem_dir=mem_dir, memory_budget=100, user_budget=20)

    assert report.summary["stores"] == 2
    assert report.summary["over_budget"] == 2
    assert report.summary["secret_like_findings"] == 1
    assert any(item.store == "memory" and item.status == "warn" for item in report.items)
    assert any("duplicate" in suggestion.kind for suggestion in report.suggestions)
    assert any(suggestion.kind == "migrate_to_skill" for suggestion in report.suggestions)
    assert any(suggestion.kind == "session_search_only" for suggestion in report.suggestions)
    assert "sk-should-not-be-printed" not in report.to_json()


def test_show_memory_audit_is_read_only_and_redacts_secret_values(tmp_path):
    mem_dir = tmp_path / "memories"
    mem_dir.mkdir()
    memory_file = mem_dir / "MEMORY.md"
    memory_file.write_text("api_key=sk-secret-value\n重复内容\n重复内容\n", encoding="utf-8")
    before = memory_file.read_text(encoding="utf-8")
    console = Console(record=True, width=120, color_system=None)

    show_memory_audit(mem_dir=mem_dir, console=console)

    output = console.export_text()
    assert "Memory Audit" in output
    assert "secret-like values" in output
    assert "sk-secret-value" not in output
    assert "No files were modified" in output
    assert memory_file.read_text(encoding="utf-8") == before


def test_cli_memory_audit_routes_to_memory_command(monkeypatch):
    from hermes_cli.main import main

    captured = {}

    def fake_show_memory_audit(**kwargs):
        captured["called"] = True
        captured["json_output"] = kwargs.get("json_output")

    monkeypatch.setattr("hermes_cli.memory_audit.show_memory_audit", fake_show_memory_audit)
    monkeypatch.setattr(sys, "argv", ["hermes", "memory", "audit", "--json"])

    main()

    assert captured == {"called": True, "json_output": True}
