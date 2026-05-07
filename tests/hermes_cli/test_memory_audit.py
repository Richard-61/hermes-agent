import sys
from pathlib import Path

from rich.console import Console

from hermes_cli.memory_audit import (
    collect_memory_audit,
    collect_memory_compact_plan,
    show_memory_audit,
    show_memory_compact_plan,
)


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


def test_memory_entry_delimiter_is_not_reported_as_duplicate_line(tmp_path):
    mem_dir = tmp_path / "memories"
    mem_dir.mkdir()
    (mem_dir / "MEMORY.md").write_text(
        "第一条稳定记忆\n§\n第二条稳定记忆\n§\n第三条稳定记忆\n",
        encoding="utf-8",
    )
    (mem_dir / "USER.md").write_text("用户中文优先。\n§\n用户偏好直接推进。\n", encoding="utf-8")

    report = collect_memory_audit(mem_dir=mem_dir, memory_budget=1000, user_budget=1000)

    assert report.summary["duplicate_lines"] == 0
    assert not any(s.kind == "dedupe_duplicate_lines" for s in report.suggestions)
    assert all(item.status == "ok" for item in report.items)


def test_show_memory_audit_is_read_only_and_redacts_secret_values(tmp_path):
    mem_dir = tmp_path / "memories"
    mem_dir.mkdir()
    memory_file = mem_dir / "MEMORY.md"
    memory_file.write_text("api_key=***\n重复内容\n重复内容\n", encoding="utf-8")
    before = memory_file.read_text(encoding="utf-8")
    console = Console(record=True, width=120, color_system=None)

    show_memory_audit(mem_dir=mem_dir, console=console)

    output = console.export_text()
    assert "Memory Audit" in output
    assert "secret-like values" in output
    assert "***" not in output
    assert "No files were modified" in output
    assert memory_file.read_text(encoding="utf-8") == before


def test_collect_memory_compact_plan_is_chinese_dry_run_and_read_only(tmp_path):
    mem_dir = tmp_path / "memories"
    mem_dir.mkdir()
    memory_file = mem_dir / "MEMORY.md"
    memory_file.write_text(
        "\n".join([
            "用户强调中文优先。",
            "用户强调中文优先。",
            "Hermes 调试 SOP：先查日志，再跑测试，再提交。",
            "已完成：昨天推送了 local-health-summary 分支。",
        ]),
        encoding="utf-8",
    )
    (mem_dir / "USER.md").write_text("用户是中文使用者。\n用户是中文使用者。\n", encoding="utf-8")
    before = memory_file.read_text(encoding="utf-8")

    plan = collect_memory_compact_plan(mem_dir=mem_dir, memory_budget=40, user_budget=20)

    assert plan.summary["dry_run"] == 1
    assert plan.summary["estimated_saved_chars"] > 0
    assert any(action.action == "合并重复记忆" for action in plan.actions)
    assert any(action.action == "迁移到 skill" for action in plan.actions)
    assert any(action.action == "交给 session_search" for action in plan.actions)
    assert "中文" in plan.to_json()
    assert memory_file.read_text(encoding="utf-8") == before


def test_show_memory_compact_plan_outputs_chinese_and_never_prints_secret(tmp_path):
    mem_dir = tmp_path / "memories"
    mem_dir.mkdir()
    memory_file = mem_dir / "MEMORY.md"
    memory_file.write_text("token=sk-secret-value\n重复\n重复\n", encoding="utf-8")
    console = Console(record=True, width=120, color_system=None)

    show_memory_compact_plan(mem_dir=mem_dir, console=console)

    output = console.export_text()
    assert "Memory Compact 预览" in output
    assert "只读 dry-run" in output
    assert "不会修改文件" in output
    assert "sk-secret-value" not in output
    assert "token=" not in output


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


def test_cli_memory_compact_requires_dry_run_and_routes(monkeypatch):
    from hermes_cli.main import main

    captured = {}

    def fake_show_memory_compact_plan(**kwargs):
        captured["called"] = True
        captured["json_output"] = kwargs.get("json_output")

    monkeypatch.setattr("hermes_cli.memory_audit.show_memory_compact_plan", fake_show_memory_compact_plan)
    monkeypatch.setattr(sys, "argv", ["hermes", "memory", "compact", "--dry-run", "--json"])

    main()

    assert captured == {"called": True, "json_output": True}
