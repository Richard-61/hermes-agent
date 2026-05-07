"""Read-only local optimization summary for Hermes.

This command aggregates existing safe diagnostics into one Chinese-first dry-run
report. It never mutates files, starts services, or prints raw secret-like error
values.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from typing import Callable, Any

from rich.console import Console
from rich.table import Table

from hermes_constants import get_hermes_home

_SECRET_RE = re.compile(
    r"(?i)(sk-[A-Za-z0-9_\-]{8,}|(?:api[_-]?key|token|secret|oauth|cookie)\s*[:=]\s*[^\s`]+)"
)


@dataclass(frozen=True)
class OptimizeLocalItem:
    name: str
    status: str
    summary: str
    detail: dict[str, int | str] = field(default_factory=dict)


@dataclass(frozen=True)
class OptimizeLocalReport:
    items: list[OptimizeLocalItem]
    next_actions: list[str]
    summary: dict[str, int] = field(default_factory=dict)
    safety_note: str = "只读 dry-run：不会修改文件、不会启动服务、不会展示 token/cookie/API key 原文"

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, indent=2)


def _redact(text: str) -> str:
    return _SECRET_RE.sub("[redacted]", text)


def _safe_item(name: str, fn: Callable[[], Any], formatter: Callable[[Any], OptimizeLocalItem]) -> OptimizeLocalItem:
    try:
        return formatter(fn())
    except Exception as exc:  # pragma: no cover - exercised by tests; line coverage can vary by xdist
        return OptimizeLocalItem(
            name=name,
            status="error",
            summary=f"采集失败：{_redact(str(exc))}",
            detail={},
        )


def _status_from_bad_counts(errors: int = 0, warnings: int = 0) -> str:
    if errors:
        return "error"
    if warnings:
        return "warn"
    return "ok"


def _summary_get(report: Any, key: str, default: int = 0) -> int:
    summary = getattr(report, "summary", {}) or {}
    value = summary.get(key, default)
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _format_health(report: Any) -> OptimizeLocalItem:
    status = str(getattr(report, "overall_status", "warn") or "warn")
    return OptimizeLocalItem(
        name="health",
        status=status,
        summary=f"整体健康状态：{status}",
        detail={"overall_status": status},
    )


def _format_memory_audit(report: Any) -> OptimizeLocalItem:
    warnings = _summary_get(report, "warnings")
    secrets = _summary_get(report, "secret_like_findings")
    duplicates = _summary_get(report, "duplicate_lines")
    over_budget = _summary_get(report, "over_budget")
    status = _status_from_bad_counts(errors=secrets, warnings=warnings + duplicates + over_budget)
    return OptimizeLocalItem(
        name="memory",
        status=status,
        summary=f"warnings={warnings}, over_budget={over_budget}, duplicate_lines={duplicates}, secret_like={secrets}",
        detail={
            "warnings": warnings,
            "over_budget": over_budget,
            "duplicate_lines": duplicates,
            "secret_like_findings": secrets,
        },
    )


def _format_memory_compact(report: Any) -> OptimizeLocalItem:
    actions = _summary_get(report, "actions")
    saved = _summary_get(report, "estimated_saved_chars")
    files_modified = _summary_get(report, "files_modified")
    status = "ok" if files_modified == 0 else "error"
    return OptimizeLocalItem(
        name="memory_compact",
        status=status,
        summary=f"可选压缩动作={actions}, 预计节省={saved} chars, files_modified={files_modified}",
        detail={"actions": actions, "estimated_saved_chars": saved, "files_modified": files_modified},
    )


def _format_skills_quality(report: Any) -> OptimizeLocalItem:
    summary = getattr(report, "summary", None)
    if not isinstance(summary, dict):
        from hermes_cli.skills_quality import summarize_quality
        summary = summarize_quality(report)
    total = int(summary.get("total", 0))
    ok = int(summary.get("ok", 0))
    needs_work = int(summary.get("needs_work", 0))
    broken = int(summary.get("broken", 0))
    status = _status_from_bad_counts(errors=broken, warnings=needs_work)
    return OptimizeLocalItem(
        name="skills_quality",
        status=status,
        summary=f"{ok} ok / {total} total, {needs_work} need work, {broken} broken",
        detail={"total": total, "ok": ok, "needs_work": needs_work, "broken": broken},
    )


def _format_skills_slim(report: Any) -> OptimizeLocalItem:
    candidates = _summary_get(report, "candidates")
    files_modified = _summary_get(report, "files_modified")
    status = "warn" if candidates else "ok"
    if files_modified:
        status = "error"
    return OptimizeLocalItem(
        name="skills_slim",
        status=status,
        summary=f"瘦身候选={candidates}, files_modified={files_modified}",
        detail={"candidates": candidates, "files_modified": files_modified},
    )


def _default_health_fn() -> Any:
    from hermes_cli.health import collect_health
    return collect_health()


def _default_memory_audit_fn() -> Any:
    from hermes_cli.memory_audit import collect_memory_audit
    return collect_memory_audit()


def _default_memory_compact_fn() -> Any:
    from hermes_cli.memory_audit import collect_memory_compact_plan
    return collect_memory_compact_plan()


def _default_skills_report() -> Any:
    from hermes_cli.skills_quality import scan_skill_quality
    return scan_skill_quality([get_hermes_home() / "skills"])


def _default_skills_quality_fn() -> Any:
    report = _default_skills_report()
    from hermes_cli.skills_quality import summarize_quality

    class _SummaryReport:
        def __init__(self, summary: dict[str, int]) -> None:
            self.summary = summary

    return _SummaryReport(summarize_quality(report))


def _default_skills_slim_fn() -> Any:
    from hermes_cli.skills_quality import build_skill_slim_plan
    return build_skill_slim_plan(_default_skills_report(), top_n=8)


def collect_optimize_local(
    health_fn: Callable[[], Any] | None = None,
    memory_audit_fn: Callable[[], Any] | None = None,
    memory_compact_fn: Callable[[], Any] | None = None,
    skills_quality_fn: Callable[[], Any] | None = None,
    skills_slim_fn: Callable[[], Any] | None = None,
) -> OptimizeLocalReport:
    """Collect a no-side-effect local optimization report."""
    items = [
        _safe_item("health", health_fn or _default_health_fn, _format_health),
        _safe_item("memory", memory_audit_fn or _default_memory_audit_fn, _format_memory_audit),
        _safe_item("memory_compact", memory_compact_fn or _default_memory_compact_fn, _format_memory_compact),
        _safe_item("skills_quality", skills_quality_fn or _default_skills_quality_fn, _format_skills_quality),
        _safe_item("skills_slim", skills_slim_fn or _default_skills_slim_fn, _format_skills_slim),
    ]
    warnings = sum(1 for item in items if item.status == "warn")
    errors = sum(1 for item in items if item.status == "error")
    next_actions: list[str] = []
    for item in items:
        if item.status in {"error", "warn"}:
            next_actions.append(f"先处理 {item.name}: {item.summary}")
    if not next_actions:
        next_actions.append("当前本地 memory/skills 体检良好；下一步只需保持 dry-run 优先和备份后 apply。")
    summary = {
        "dry_run": 1,
        "files_modified": 0,
        "components": len(items),
        "warnings": warnings,
        "errors": errors,
        "next_actions": len(next_actions),
    }
    return OptimizeLocalReport(items=items, next_actions=next_actions, summary=summary)


def show_optimize_local(
    args: Any,
    console: Console | None = None,
    report: OptimizeLocalReport | None = None,
) -> OptimizeLocalReport:
    report = report or collect_optimize_local()
    if getattr(args, "json", False):
        print(report.to_json())
        return report

    c = console or Console()
    title_status = "ERROR" if report.summary["errors"] else ("WARN" if report.summary["warnings"] else "OK")
    table = Table(title=f"Hermes 本地优化体检: {title_status}（只读 dry-run）")
    table.add_column("组件", style="bold cyan")
    table.add_column("状态")
    table.add_column("摘要")
    for item in report.items:
        table.add_row(item.name, item.status, item.summary)
    c.print(table)

    action_table = Table(title="下一步建议")
    action_table.add_column("#")
    action_table.add_column("建议")
    for idx, action in enumerate(report.next_actions[:8], start=1):
        action_table.add_row(str(idx), action)
    c.print(action_table)
    c.print(report.safety_note)
    c.print("不会修改文件；如需实际 apply，必须使用显式 apply 命令并先备份。")
    return report
