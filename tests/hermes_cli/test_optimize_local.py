import json
import sys
import time
from types import SimpleNamespace

from rich.console import Console

from hermes_cli.optimize import (
    collect_backup_inventory,
    collect_optimize_doctor,
    collect_optimize_ledger,
    collect_optimize_local,
    collect_prune_plan,
    collect_restore_plan,
    show_backup_inventory,
    show_optimize_doctor,
    show_optimize_ledger,
    show_optimize_local,
    show_prune_plan,
    show_restore_plan,
)


class _Report:
    def __init__(self, summary):
        self.summary = summary


def test_collect_optimize_local_is_read_only_and_prioritizes_user_workflow():
    report = collect_optimize_local(
        health_fn=lambda: SimpleNamespace(overall_status="warn"),
        memory_audit_fn=lambda: _Report({
            "warnings": 0,
            "over_budget": 0,
            "duplicate_lines": 0,
            "secret_like_findings": 0,
        }),
        memory_compact_fn=lambda: _Report({
            "actions": 2,
            "estimated_saved_chars": 123,
            "files_modified": 0,
        }),
        skills_quality_fn=lambda: _Report({"total": 131, "ok": 131, "needs_work": 0, "broken": 0}),
        skills_slim_fn=lambda: _Report({"dry_run": 1, "candidates": 0, "files_modified": 0}),
    )

    assert report.summary == {
        "dry_run": 1,
        "files_modified": 0,
        "components": 5,
        "warnings": 1,
        "errors": 0,
        "next_actions": 1,
    }
    names = [item.name for item in report.items]
    assert names == ["health", "memory", "memory_compact", "skills_quality", "skills_slim"]
    assert report.items[0].status == "warn"
    assert report.next_actions[0].startswith("先处理 health")


def test_collect_optimize_local_redacts_secret_like_error_messages():
    def raises_secret():
        raise RuntimeError("token=sk-should-not-be-printed")

    report = collect_optimize_local(
        health_fn=raises_secret,
        memory_audit_fn=lambda: _Report({}),
        memory_compact_fn=lambda: _Report({}),
        skills_quality_fn=lambda: _Report({}),
        skills_slim_fn=lambda: _Report({}),
    )

    encoded = report.to_json()
    assert "sk-should-not-be-printed" not in encoded
    assert "[redacted]" in encoded
    assert report.summary["errors"] == 1


def test_show_optimize_local_json_and_table_are_chinese_and_read_only(capsys):
    report = collect_optimize_local(
        health_fn=lambda: SimpleNamespace(overall_status="ok"),
        memory_audit_fn=lambda: _Report({"warnings": 0, "secret_like_findings": 0}),
        memory_compact_fn=lambda: _Report({"actions": 0, "estimated_saved_chars": 0, "files_modified": 0}),
        skills_quality_fn=lambda: _Report({"total": 131, "ok": 131, "needs_work": 0, "broken": 0}),
        skills_slim_fn=lambda: _Report({"candidates": 0, "files_modified": 0}),
    )

    show_optimize_local(SimpleNamespace(json=True), report=report)
    data = json.loads(capsys.readouterr().out)
    assert data["summary"]["dry_run"] == 1
    assert data["summary"]["files_modified"] == 0

    console = Console(record=True, width=120, color_system=None)
    show_optimize_local(SimpleNamespace(json=False), console=console, report=report)
    output = console.export_text()
    assert "Hermes 本地优化体检" in output
    assert "只读 dry-run" in output
    assert "不会修改文件" in output


def test_cli_optimize_local_routes_to_optimize_command(monkeypatch):
    from hermes_cli.main import main

    captured = {}

    def fake_show(args):
        captured["json"] = args.json
        captured["optimize_action"] = args.optimize_action
        captured["dry_run"] = args.dry_run

    monkeypatch.setattr("hermes_cli.optimize.show_optimize_local", fake_show)
    monkeypatch.setattr(sys, "argv", ["hermes", "optimize", "local", "--dry-run", "--json"])

    main()

    assert captured == {"json": True, "optimize_action": "local", "dry_run": True}


def test_collect_backup_inventory_is_metadata_only_and_chinese_restore_hint(tmp_path):
    backup_root = tmp_path / "backups"
    memory = backup_root / "memory-compact-20260507-162029"
    skill = backup_root / "skills-bulk-slim-20260507-160952"
    memory.mkdir(parents=True)
    skill.mkdir(parents=True)
    (memory / "MEMORY.md.before").write_text("token=sk-should-not-be-read", encoding="utf-8")
    (skill / "SKILL.md.before").write_text("old skill body", encoding="utf-8")

    report = collect_backup_inventory(backup_root=backup_root, top_n=10)

    assert report.summary["dry_run"] == 1
    assert report.summary["files_modified"] == 0
    assert report.summary["backup_sets"] == 2
    assert report.summary["memory_sets"] == 1
    assert report.summary["skill_sets"] == 1
    assert [item.category for item in report.items] == ["memory", "skills"]
    encoded = report.to_json()
    assert "sk-should-not-be-read" not in encoded
    assert "真正恢复前先看 diff" in encoded


def test_show_backup_inventory_json_and_table_are_read_only(tmp_path, capsys):
    backup_root = tmp_path / "backups"
    one = backup_root / "skills-final-polish-20260507-165350"
    one.mkdir(parents=True)
    (one / "SKILL.md.before").write_text("safe placeholder", encoding="utf-8")
    report = collect_backup_inventory(backup_root=backup_root)

    show_backup_inventory(SimpleNamespace(json=True), report=report)
    data = json.loads(capsys.readouterr().out)
    assert data["summary"]["dry_run"] == 1
    assert data["summary"]["files_modified"] == 0

    console = Console(record=True, width=120, color_system=None)
    show_backup_inventory(SimpleNamespace(json=False), console=console, report=report)
    output = console.export_text()
    assert "Hermes 备份清单" in output
    assert "只读 dry-run" in output
    assert "不会恢复或删除任何文件" in output


def test_cli_optimize_backups_routes_to_backup_inventory(monkeypatch):
    from hermes_cli.main import main

    captured = {}

    def fake_show(args):
        captured["json"] = args.json
        captured["optimize_action"] = args.optimize_action
        captured["dry_run"] = args.dry_run
        captured["top"] = args.top

    monkeypatch.setattr("hermes_cli.optimize.show_backup_inventory", fake_show)
    monkeypatch.setattr(sys, "argv", ["hermes", "optimize", "backups", "--dry-run", "--json", "--top", "5"])

    main()

    assert captured == {"json": True, "optimize_action": "backups", "dry_run": True, "top": 5}


def test_collect_optimize_ledger_combines_local_and_backup_summaries_without_content_leak(tmp_path):
    backup_root = tmp_path / "backups"
    memory = backup_root / "memory-profile-compact-20260507-164042"
    skills = backup_root / "skills-final-polish-20260507-165350"
    memory.mkdir(parents=True)
    skills.mkdir(parents=True)
    (memory / "MEMORY.md.before").write_text("token=sk-sho...ledger", encoding="utf-8")
    (skills / "SKILL.md.before").write_text("private skill body", encoding="utf-8")

    local_report = collect_optimize_local(
        health_fn=lambda: SimpleNamespace(overall_status="ok"),
        memory_audit_fn=lambda: _Report({"warnings": 0, "secret_like_findings": 0}),
        memory_compact_fn=lambda: _Report({"actions": 0, "estimated_saved_chars": 0, "files_modified": 0}),
        skills_quality_fn=lambda: _Report({"total": 132, "ok": 132, "needs_work": 0, "broken": 0}),
        skills_slim_fn=lambda: _Report({"candidates": 0, "files_modified": 0}),
    )
    backup_report = collect_backup_inventory(backup_root=backup_root, top_n=12)

    ledger = collect_optimize_ledger(local_report=local_report, backup_report=backup_report)

    assert ledger.summary == {
        "dry_run": 1,
        "files_modified": 0,
        "components": 5,
        "warnings": 0,
        "errors": 0,
        "backup_sets": 2,
        "memory_sets": 1,
        "skill_sets": 1,
        "ledger_entries": 4,
    }
    assert [entry.kind for entry in ledger.entries] == ["local", "backups", "safety", "next"]
    encoded = ledger.to_json()
    assert "sk-sho...ledger" not in encoded
    assert "private skill body" not in encoded
    assert "只读审计账本" in encoded


def test_show_optimize_ledger_json_and_table_are_read_only(capsys):
    local_report = collect_optimize_local(
        health_fn=lambda: SimpleNamespace(overall_status="ok"),
        memory_audit_fn=lambda: _Report({"warnings": 0, "secret_like_findings": 0}),
        memory_compact_fn=lambda: _Report({"actions": 0, "estimated_saved_chars": 0, "files_modified": 0}),
        skills_quality_fn=lambda: _Report({"total": 132, "ok": 132, "needs_work": 0, "broken": 0}),
        skills_slim_fn=lambda: _Report({"candidates": 0, "files_modified": 0}),
    )
    backup_report = collect_backup_inventory(backup_root=None, top_n=0)
    ledger = collect_optimize_ledger(local_report=local_report, backup_report=backup_report)

    show_optimize_ledger(SimpleNamespace(json=True), report=ledger)
    data = json.loads(capsys.readouterr().out)
    assert data["summary"]["dry_run"] == 1
    assert data["summary"]["files_modified"] == 0

    console = Console(record=True, width=120, color_system=None)
    show_optimize_ledger(SimpleNamespace(json=False), console=console, report=ledger)
    output = console.export_text()
    assert "Hermes 优化审计账本" in output
    assert "只读 dry-run" in output
    assert "不会修改文件" in output


def test_cli_optimize_ledger_routes_to_ledger(monkeypatch):
    from hermes_cli.main import main

    captured = {}

    def fake_show(args):
        captured["json"] = args.json
        captured["optimize_action"] = args.optimize_action
        captured["dry_run"] = args.dry_run
        captured["top"] = args.top

    monkeypatch.setattr("hermes_cli.optimize.show_optimize_ledger", fake_show)
    monkeypatch.setattr(sys, "argv", ["hermes", "optimize", "ledger", "--dry-run", "--json", "--top", "8"])

    main()

    assert captured == {"json": True, "optimize_action": "ledger", "dry_run": True, "top": 8}


def test_collect_restore_plan_is_diff_stat_only_and_does_not_restore_or_leak_contents(tmp_path):
    backup_root = tmp_path / "backups"
    backup = backup_root / "memory-profile-compact-20260507-164042"
    backup.mkdir(parents=True)
    (backup / "MEMORY.md.before").write_text("old secret token=sk-sho...restore\nkeep\n", encoding="utf-8")
    target_root = tmp_path / "current"
    (target_root / "memories").mkdir(parents=True)
    (target_root / "memories" / "MEMORY.md").write_text("new public\nkeep\nextra\n", encoding="utf-8")

    plan = collect_restore_plan(
        backup_name="memory-profile-compact-20260507-164042",
        backup_root=backup_root,
        target_root=target_root,
    )

    assert plan.summary["dry_run"] == 1
    assert plan.summary["files_modified"] == 0
    assert plan.summary["backup_files"] == 1
    assert plan.summary["changed_files"] == 1
    assert plan.items[0].status == "would_change"
    assert plan.items[0].target.endswith("MEMORY.md")
    encoded = plan.to_json()
    assert "sk-sho...restore" not in encoded
    assert "new public" not in encoded
    assert "old secret" not in encoded
    assert "不会恢复" in encoded


def test_collect_restore_plan_rejects_path_traversal_backup_name(tmp_path):
    backup_root = tmp_path / "backups"
    backup_root.mkdir()

    plan = collect_restore_plan(backup_name="../MEMORY.md", backup_root=backup_root, target_root=tmp_path)

    assert plan.summary["errors"] == 1
    assert plan.summary["files_modified"] == 0
    assert plan.items == []
    assert "非法备份名" in plan.safety_note


def test_show_restore_plan_json_and_table_are_read_only(tmp_path, capsys):
    backup_root = tmp_path / "backups"
    backup = backup_root / "skills-final-polish-20260507-165350"
    backup.mkdir(parents=True)
    (backup / "SKILL.md.before").write_text("old skill", encoding="utf-8")
    target_root = tmp_path / "current"
    target_root.mkdir()

    plan = collect_restore_plan(
        backup_name="skills-final-polish-20260507-165350",
        backup_root=backup_root,
        target_root=target_root,
    )
    show_restore_plan(SimpleNamespace(json=True, backup="skills-final-polish-20260507-165350"), report=plan)
    data = json.loads(capsys.readouterr().out)
    assert data["summary"]["dry_run"] == 1
    assert data["summary"]["files_modified"] == 0

    console = Console(record=True, width=120, color_system=None)
    show_restore_plan(SimpleNamespace(json=False, backup="skills-final-polish-20260507-165350"), console=console, report=plan)
    output = console.export_text()
    assert "Hermes 回滚预案" in output
    assert "只读 dry-run" in output
    assert "不会恢复" in output


def test_cli_optimize_restore_plan_routes_to_restore_plan(monkeypatch):
    from hermes_cli.main import main

    captured = {}

    def fake_show(args):
        captured["json"] = args.json
        captured["optimize_action"] = args.optimize_action
        captured["dry_run"] = args.dry_run
        captured["backup"] = args.backup

    monkeypatch.setattr("hermes_cli.optimize.show_restore_plan", fake_show)
    monkeypatch.setattr(sys, "argv", ["hermes", "optimize", "restore-plan", "--backup", "memory-profile-compact-20260507-164042", "--dry-run", "--json"])

    main()

    assert captured == {
        "json": True,
        "optimize_action": "restore-plan",
        "dry_run": True,
        "backup": "memory-profile-compact-20260507-164042",
    }


def test_collect_prune_plan_keeps_recent_and_suggests_old_backups_without_deleting(tmp_path):
    backup_root = tmp_path / "backups"
    backup_root.mkdir()
    now = time.time()
    names = [
        "memory-profile-compact-20260507-164042",
        "skills-final-polish-20260507-165350",
        "skills-bulk-slim-20260507-160952",
        "old-other-token=sk-sho...prune",
    ]
    for idx, name in enumerate(names):
        path = backup_root / name
        path.mkdir()
        (path / "payload.txt").write_text("private backup body", encoding="utf-8")
        ts = now - idx * 86400
        path.touch()
        import os
        os.utime(path, (ts, ts))

    plan = collect_prune_plan(backup_root=backup_root, keep_recent=2, min_age_days=0)

    assert plan.summary["dry_run"] == 1
    assert plan.summary["files_modified"] == 0
    assert plan.summary["backup_sets"] == 4
    assert plan.summary["keep_sets"] == 2
    assert plan.summary["candidate_sets"] == 2
    assert [item.action for item in plan.items] == ["keep", "keep", "prune_candidate", "prune_candidate"]
    encoded = plan.to_json()
    assert "private backup body" not in encoded
    assert "sk-sho...prune" not in encoded
    assert "不会删除" in encoded


def test_show_prune_plan_json_and_table_are_read_only(tmp_path, capsys):
    backup_root = tmp_path / "backups"
    one = backup_root / "skills-final-polish-20260507-165350"
    one.mkdir(parents=True)
    (one / "SKILL.md.before").write_text("safe placeholder", encoding="utf-8")
    plan = collect_prune_plan(backup_root=backup_root, keep_recent=1)

    show_prune_plan(SimpleNamespace(json=True, keep_recent=1, min_age_days=0), report=plan)
    data = json.loads(capsys.readouterr().out)
    assert data["summary"]["dry_run"] == 1
    assert data["summary"]["files_modified"] == 0

    console = Console(record=True, width=120, color_system=None)
    show_prune_plan(SimpleNamespace(json=False, keep_recent=1, min_age_days=0), console=console, report=plan)
    output = console.export_text()
    assert "Hermes 备份清理建议" in output
    assert "只读 dry-run" in output
    assert "不会删除" in output


def test_cli_optimize_prune_plan_routes_to_prune_plan(monkeypatch):
    from hermes_cli.main import main

    captured = {}

    def fake_show(args):
        captured["json"] = args.json
        captured["optimize_action"] = args.optimize_action
        captured["dry_run"] = args.dry_run
        captured["keep_recent"] = args.keep_recent
        captured["min_age_days"] = args.min_age_days

    monkeypatch.setattr("hermes_cli.optimize.show_prune_plan", fake_show)
    monkeypatch.setattr(sys, "argv", ["hermes", "optimize", "prune-plan", "--dry-run", "--json", "--keep-recent", "3", "--min-age-days", "7"])

    main()

    assert captured == {
        "json": True,
        "optimize_action": "prune-plan",
        "dry_run": True,
        "keep_recent": 3,
        "min_age_days": 7,
    }


def test_collect_optimize_doctor_combines_daily_signals_without_reading_backup_bodies(tmp_path):
    backup_root = tmp_path / "backups"
    fresh = backup_root / "memory-profile-compact-20260507-164042"
    old = backup_root / "old-other-token=sk-sho...doctor"
    fresh.mkdir(parents=True)
    old.mkdir(parents=True)
    (fresh / "MEMORY.md.before").write_text("token=sk-sho...doctor", encoding="utf-8")
    (old / "payload.txt").write_text("private backup body", encoding="utf-8")
    now = time.time()
    import os
    os.utime(fresh, (now, now))
    os.utime(old, (now - 30 * 86400, now - 30 * 86400))

    local_report = collect_optimize_local(
        health_fn=lambda: SimpleNamespace(overall_status="warn"),
        memory_audit_fn=lambda: _Report({"warnings": 0, "secret_like_findings": 0}),
        memory_compact_fn=lambda: _Report({"actions": 0, "estimated_saved_chars": 0, "files_modified": 0}),
        skills_quality_fn=lambda: _Report({"total": 132, "ok": 132, "needs_work": 0, "broken": 0}),
        skills_slim_fn=lambda: _Report({"candidates": 0, "files_modified": 0}),
    )
    ledger = collect_optimize_ledger(
        local_report=local_report,
        backup_report=collect_backup_inventory(backup_root=backup_root, top_n=10),
    )
    prune = collect_prune_plan(backup_root=backup_root, keep_recent=1, min_age_days=14)

    doctor = collect_optimize_doctor(local_report=local_report, ledger_report=ledger, prune_report=prune)

    assert doctor.summary == {
        "dry_run": 1,
        "files_modified": 0,
        "status": "warn",
        "components": 5,
        "warnings": 1,
        "errors": 0,
        "backup_sets": 2,
        "prune_candidates": 1,
        "sections": 4,
    }
    assert [item.kind for item in doctor.items] == ["local", "backups", "prune", "next"]
    encoded = doctor.to_json()
    assert "private backup body" not in encoded
    assert "sk-sho...doctor" not in encoded
    assert "[redacted]" in encoded
    assert "只读每日总览" in encoded


def test_show_optimize_doctor_json_and_table_are_read_only(capsys):
    local_report = collect_optimize_local(
        health_fn=lambda: SimpleNamespace(overall_status="ok"),
        memory_audit_fn=lambda: _Report({"warnings": 0, "secret_like_findings": 0}),
        memory_compact_fn=lambda: _Report({"actions": 0, "estimated_saved_chars": 0, "files_modified": 0}),
        skills_quality_fn=lambda: _Report({"total": 132, "ok": 132, "needs_work": 0, "broken": 0}),
        skills_slim_fn=lambda: _Report({"candidates": 0, "files_modified": 0}),
    )
    ledger = collect_optimize_ledger(
        local_report=local_report,
        backup_report=collect_backup_inventory(backup_root=None, top_n=0),
    )
    prune = collect_prune_plan(backup_root=None, keep_recent=8, min_age_days=14)
    doctor = collect_optimize_doctor(local_report=local_report, ledger_report=ledger, prune_report=prune)

    show_optimize_doctor(SimpleNamespace(json=True, top=8, keep_recent=8, min_age_days=14), report=doctor)
    data = json.loads(capsys.readouterr().out)
    assert data["summary"]["dry_run"] == 1
    assert data["summary"]["files_modified"] == 0

    console = Console(record=True, width=120, color_system=None)
    show_optimize_doctor(SimpleNamespace(json=False, top=8, keep_recent=8, min_age_days=14), console=console, report=doctor)
    output = console.export_text()
    assert "Hermes 优化 Doctor" in output
    assert "只读 dry-run" in output
    assert "不会修改文件" in output


def test_cli_optimize_doctor_routes_to_doctor(monkeypatch):
    from hermes_cli.main import main

    captured = {}

    def fake_show(args):
        captured["json"] = args.json
        captured["optimize_action"] = args.optimize_action
        captured["dry_run"] = args.dry_run
        captured["top"] = args.top
        captured["keep_recent"] = args.keep_recent
        captured["min_age_days"] = args.min_age_days

    monkeypatch.setattr("hermes_cli.optimize.show_optimize_doctor", fake_show)
    monkeypatch.setattr(sys, "argv", ["hermes", "optimize", "doctor", "--dry-run", "--json", "--top", "6", "--keep-recent", "4", "--min-age-days", "21"])

    main()

    assert captured == {
        "json": True,
        "optimize_action": "doctor",
        "dry_run": True,
        "top": 6,
        "keep_recent": 4,
        "min_age_days": 21,
    }
