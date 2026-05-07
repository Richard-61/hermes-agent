import sys
from pathlib import Path

from rich.console import Console

from hermes_cli.skills_hub import do_quality
from hermes_cli.skills_quality import (
    build_quality_fix_plan,
    build_skill_focus_plan,
    build_skill_next_plan,
    build_skill_repair_one_plan,
    build_skill_slim_plan,
    scan_skill_quality,
    summarize_quality,
)


def _write_skill(root: Path, rel: str, content: str) -> None:
    path = root / rel / "SKILL.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def test_scan_skill_quality_marks_missing_execution_contract_sections(tmp_path):
    skills_dir = tmp_path / "skills"
    _write_skill(
        skills_dir,
        "good-skill",
        """---
name: good-skill
description: Good skill
---
# Good Skill

## When to Use
Use this for repeatable work.

## Workflow
1. Inspect context.
2. Execute the task.

## Verification
Run the focused tests and inspect output.

## Pitfalls
- Do not leak secrets.
""",
    )
    _write_skill(
        skills_dir,
        "weak-skill",
        """---
name: weak-skill
description: Weak skill
---
# Weak Skill

Some notes only.
""",
    )

    report = scan_skill_quality([skills_dir])

    by_name = {item.name: item for item in report.skills}
    assert by_name["good-skill"].status == "ok"
    assert by_name["good-skill"].missing_sections == []
    assert by_name["weak-skill"].status == "needs_work"
    assert by_name["weak-skill"].missing_sections == [
        "trigger",
        "steps",
        "verification",
        "pitfalls",
    ]


def test_scan_skill_quality_reports_metadata_and_linked_file_hygiene(tmp_path):
    skills_dir = tmp_path / "skills"
    _write_skill(
        skills_dir,
        "bad-meta",
        """---
name: bad-meta
---
# Bad Meta

## When to Use
Use this.
## Steps
Do it.
## Verification
Check it.
## Pitfalls
Avoid bad output.
""",
    )
    (skills_dir / "bad-meta" / "notes.md").write_text("stray", encoding="utf-8")
    (skills_dir / "bad-meta" / "references").mkdir()
    (skills_dir / "bad-meta" / "references" / "ref.md").write_text("ok", encoding="utf-8")

    report = scan_skill_quality([skills_dir])

    item = report.skills[0]
    assert item.name == "bad-meta"
    assert "description" in item.missing_metadata
    assert "notes.md" in item.warnings
    assert summarize_quality(report) == {
        "total": 1,
        "ok": 0,
        "needs_work": 1,
        "broken": 0,
    }


def test_build_quality_fix_plan_is_chinese_first_and_prioritizes_high_impact_skills(tmp_path):
    skills_dir = tmp_path / "skills"
    _write_skill(
        skills_dir,
        "weak-skill",
        """---
name: weak-skill
description: Weak skill
---
# Weak Skill
""",
    )
    _write_skill(
        skills_dir,
        "ok-skill",
        """---
name: ok-skill
description: OK skill
---
# OK Skill
## When to Use
Use this.
## Steps
1. Do it.
## Verification
Verify it.
## Pitfalls
Do not leak secrets.
""",
    )

    report = scan_skill_quality([skills_dir])
    plan = build_quality_fix_plan(report, top_n=5)

    assert plan.summary["dry_run"] == 1
    assert plan.summary["files_modified"] == 0
    assert plan.summary["candidates"] == 1
    assert plan.actions[0].skill == "weak-skill"
    assert plan.actions[0].action == "补齐中文执行契约"
    assert "触发条件" in plan.actions[0].suggested_sections
    assert "验证方式" in plan.actions[0].suggested_sections
    assert "只读" in plan.to_json()


def test_do_quality_prints_chinese_actionable_summary_without_mutating_skills(tmp_path):
    skills_dir = tmp_path / "skills"
    _write_skill(
        skills_dir,
        "weak-skill",
        """---
name: weak-skill
description: Weak skill
---
# Weak Skill
""",
    )
    console = Console(record=True, width=120, color_system=None)

    do_quality(skill_dirs=[skills_dir], console=console)

    output = console.export_text()
    assert "Skill Quality" in output
    assert "中文修复建议" in output
    assert "weak-skill" in output
    assert "补齐中文执行契约" in output
    assert "trigger, steps, verification, pitfalls" in output
    assert "No files were modified" in output


def test_build_skill_focus_plan_ranks_user_workflows_and_deprioritizes_irrelevant(tmp_path):
    skills_dir = tmp_path / "skills"
    _write_skill(
        skills_dir,
        "hermes-feishu-setup",
        """---
name: hermes-feishu-setup
description: Hermes Feishu setup
---
# Hermes Feishu Setup
""",
    )
    _write_skill(
        skills_dir,
        "whatsapp-bridge",
        """---
name: whatsapp-bridge
description: WhatsApp bridge
---
# WhatsApp Bridge
## When to Use
Use this.
## Steps
1. Do it.
## Verification
Verify it.
## Pitfalls
Do not leak secrets.
""",
    )
    _write_skill(
        skills_dir,
        "a-share-high-winrate",
        """---
name: a-share-high-winrate
description: A share trading
---
# A Share
## When to Use
Use this.
## Steps
1. Do it.
## Verification
Verify it.
## Pitfalls
Do not leak secrets.
""",
    )

    report = scan_skill_quality([skills_dir])
    plan = build_skill_focus_plan(report, top_n=10)

    assert plan.summary["dry_run"] == 1
    assert plan.summary["files_modified"] == 0
    assert plan.summary["shown"] == 3
    assert plan.items[0].skill == "hermes-feishu-setup"
    assert plan.items[0].domain in {"Hermes 核心", "飞书/消息入口"}
    assert plan.items[0].recommendation == "优先修"
    assert "中文" in plan.items[0].reason
    low = {item.skill: item for item in plan.items}["whatsapp-bridge"]
    assert low.recommendation == "暂不投入"
    assert "用户不使用" in low.reason
    assert "只读" in plan.to_json()


def test_do_focus_prints_chinese_focus_plan_without_mutating_skills(tmp_path):
    from hermes_cli.skills_hub import do_focus

    skills_dir = tmp_path / "skills"
    _write_skill(
        skills_dir,
        "ios-hermes-remote",
        """---
name: ios-hermes-remote
description: iOS remote
---
# iOS Remote
""",
    )
    console = Console(record=True, width=120, color_system=None)

    do_focus(skill_dirs=[skills_dir], console=console, top=5)

    output = console.export_text()
    assert "中文优先 Skill 聚焦计划" in output
    assert "ios-hermes-remote" in output
    assert "优先修" in output
    assert "只读 dry-run" in output
    assert "No files were modified" in output


def test_build_skill_next_plan_selects_single_safe_next_action(tmp_path):
    skills_dir = tmp_path / "skills"
    _write_skill(
        skills_dir,
        "claude-code",
        """---
name: claude-code
description: Claude Code
---
# Claude Code
""",
    )
    _write_skill(
        skills_dir,
        "whatsapp-bridge",
        """---
name: whatsapp-bridge
description: WhatsApp bridge
---
# WhatsApp Bridge
""",
    )

    report = scan_skill_quality([skills_dir])
    plan = build_skill_next_plan(report)

    assert plan.summary["dry_run"] == 1
    assert plan.summary["files_modified"] == 0
    assert plan.summary["candidates"] == 2
    assert plan.next.skill == "claude-code"
    assert plan.next.recommendation == "下一步优先修"
    assert plan.next.command.startswith("hermes skills quality")
    assert "触发条件" in plan.next.suggested_sections
    assert "中文" in plan.next.reason
    assert "只读" in plan.to_json()


def test_do_next_prints_single_chinese_next_step_and_json(tmp_path, capsys):
    from hermes_cli.skills_hub import do_next

    skills_dir = tmp_path / "skills"
    _write_skill(
        skills_dir,
        "hermes-feishu-setup",
        """---
name: hermes-feishu-setup
description: Hermes Feishu setup
---
# Hermes Feishu Setup
""",
    )
    console = Console(record=True, width=120, color_system=None)

    do_next(skill_dirs=[skills_dir], console=console)
    output = console.export_text()
    assert "下一步 Skill 优化建议" in output
    assert "hermes-feishu-setup" in output
    assert "下一步优先修" in output
    assert "只读 dry-run" in output
    assert "No files were modified" in output

    do_next(skill_dirs=[skills_dir], console=console, json_output=True)
    json_output = capsys.readouterr().out
    assert '"files_modified": 0' in json_output
    assert "hermes-feishu-setup" in json_output


def test_build_skill_repair_one_plan_generates_chinese_patch_preview_without_writes(tmp_path):
    skills_dir = tmp_path / "skills"
    _write_skill(
        skills_dir,
        "claude-code",
        """---
name: claude-code
description: Claude Code
---
# Claude Code
""",
    )

    report = scan_skill_quality([skills_dir])
    plan = build_skill_repair_one_plan(report, skill_name="claude-code")

    assert plan.summary["dry_run"] == 1
    assert plan.summary["files_modified"] == 0
    assert plan.skill == "claude-code"
    assert plan.action == "补丁预览"
    assert "触发条件" in plan.suggested_sections
    assert "## 触发条件" in plan.patch_preview
    assert "## 验证方式" in plan.patch_preview
    assert "不会修改" in plan.safety_note
    assert "claude-code" in plan.to_json()


def test_do_repair_one_prints_chinese_patch_preview_and_json(tmp_path, capsys):
    from hermes_cli.skills_hub import do_repair_one

    skills_dir = tmp_path / "skills"
    _write_skill(
        skills_dir,
        "hermes-feishu-setup",
        """---
name: hermes-feishu-setup
description: Hermes Feishu setup
---
# Hermes Feishu Setup
""",
    )
    console = Console(record=True, width=120, color_system=None)

    do_repair_one(skill="hermes-feishu-setup", skill_dirs=[skills_dir], console=console)
    output = console.export_text()
    assert "单个 Skill 补丁预览" in output
    assert "hermes-feishu-setup" in output
    assert "## 触发条件" in output
    assert "只读 dry-run" in output
    assert "No files were modified" in output

    do_repair_one(skill="hermes-feishu-setup", skill_dirs=[skills_dir], console=console, json_output=True)
    json_output = capsys.readouterr().out
    assert '"files_modified": 0' in json_output
    assert '"patch_preview"' in json_output
    assert "hermes-feishu-setup" in json_output


def test_build_skill_slim_plan_prioritizes_large_high_value_skills_without_content_leak(tmp_path):
    skills_dir = tmp_path / "skills"
    large_body = "\n".join(f"Long operational note {i}" for i in range(900))
    _write_skill(
        skills_dir,
        "hermes-core-md-audit-rewrite",
        f"""---
name: hermes-core-md-audit-rewrite
description: Hermes core audit rewrite
---
# Hermes Core Audit Rewrite
{large_body}
""",
    )
    _write_skill(
        skills_dir,
        "tiny-ok",
        """---
name: tiny-ok
description: Tiny OK
---
# Tiny OK
## When to Use
Use this.
## Steps
1. Do it.
## Verification
Verify it.
## Pitfalls
Do not leak secrets.
""",
    )

    report = scan_skill_quality([skills_dir])
    plan = build_skill_slim_plan(report, top_n=5, min_bytes=1000)

    assert plan.summary["dry_run"] == 1
    assert plan.summary["files_modified"] == 0
    assert plan.summary["candidates"] == 1
    assert plan.items[0].skill == "hermes-core-md-audit-rewrite"
    assert plan.items[0].recommendation == "优先瘦身"
    assert plan.items[0].bytes > 1000
    assert "references/" in plan.items[0].suggestion
    assert "Long operational note" not in plan.to_json()
    assert "只读" in plan.safety_note


def test_do_slim_prints_chinese_slim_plan_and_json(tmp_path, capsys):
    from hermes_cli.skills_hub import do_slim

    skills_dir = tmp_path / "skills"
    large_body = "\n".join(f"repeatable details {i}" for i in range(800))
    _write_skill(
        skills_dir,
        "claude-code",
        f"""---
name: claude-code
description: Claude Code
---
# Claude Code
{large_body}
""",
    )
    console = Console(record=True, width=120, color_system=None)

    do_slim(skill_dirs=[skills_dir], console=console, top=5, min_bytes=1000)
    output = console.export_text()
    assert "Skill 瘦身计划" in output
    assert "claude-code" in output
    assert "优先瘦身" in output
    assert "references/" in output
    assert "No files were modified" in output
    assert "repeatable details" not in output

    do_slim(skill_dirs=[skills_dir], console=console, top=5, min_bytes=1000, json_output=True)
    json_output = capsys.readouterr().out
    assert '"files_modified": 0' in json_output
    assert "claude-code" in json_output
    assert "repeatable details" not in json_output


def test_cli_skills_quality_focus_next_repair_one_and_slim_route_to_skills_command(monkeypatch):
    from hermes_cli.main import main

    captured = []

    def fake_skills_command(args):
        captured.append((args.skills_action, getattr(args, "skill", None)))

    monkeypatch.setattr("hermes_cli.skills_hub.skills_command", fake_skills_command)
    monkeypatch.setattr(sys, "argv", ["hermes", "skills", "quality"])
    main()
    monkeypatch.setattr(sys, "argv", ["hermes", "skills", "focus", "--dry-run", "--top", "7"])
    main()
    monkeypatch.setattr(sys, "argv", ["hermes", "skills", "next", "--dry-run", "--json"])
    main()
    monkeypatch.setattr(sys, "argv", ["hermes", "skills", "repair-one", "claude-code", "--dry-run", "--json"])
    main()
    monkeypatch.setattr(sys, "argv", ["hermes", "skills", "slim", "--dry-run", "--json", "--top", "3"])
    main()

    assert captured == [
        ("quality", None),
        ("focus", None),
        ("next", None),
        ("repair-one", "claude-code"),
        ("slim", None),
    ]
