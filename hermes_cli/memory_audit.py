"""Read-only audit for built-in Hermes memory files.

Inspired by task-centric memory and skill-as-memory designs, this module does
not mutate memory. It surfaces bloat, duplicates, secret-like strings, and items
that are better kept in skills or session history.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Iterable

from rich.console import Console
from rich.table import Table

from hermes_constants import get_hermes_home

_MEMORY_FILE = "MEMORY.md"
_USER_FILE = "USER.md"
_SECRET_RE = re.compile(
    r"(?i)(sk-[A-Za-z0-9_\-]{8,}|(?:api[_-]?key|token|secret|oauth|cookie)\s*[:=]\s*[^\s`]+)"
)
_SOP_HINTS = (
    "步骤", "流程", "SOP", "命令", "脚本", "验证", "踩坑", "pitfall", "workflow",
    "run ", "python ", "pytest", "launchagent", "ssh ", "git ",
)
_TASK_HISTORY_HINTS = (
    "已完成", "完成了", "推送", "commit", "branch", "昨天", "今天", "临时进度",
    "本轮", "上次", "latest commit",
)


@dataclass(frozen=True)
class MemoryAuditItem:
    store: str
    path: str
    exists: bool
    bytes: int = 0
    chars: int = 0
    lines: int = 0
    budget: int = 0
    occupancy_pct: int = 0
    status: str = "missing"
    duplicate_lines: int = 0
    secret_like_findings: int = 0


@dataclass(frozen=True)
class MemoryAuditSuggestion:
    kind: str
    store: str
    summary: str
    count: int = 1


@dataclass(frozen=True)
class MemoryAuditReport:
    items: list[MemoryAuditItem]
    suggestions: list[MemoryAuditSuggestion]
    summary: dict[str, int] = field(default_factory=dict)

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, indent=2)


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return path.read_text(encoding="utf-8", errors="replace")


def _normalized_nonempty_lines(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if line.strip()]


def _duplicate_count(lines: Iterable[str]) -> int:
    seen: set[str] = set()
    duplicates = 0
    for line in lines:
        if line in seen:
            duplicates += 1
        else:
            seen.add(line)
    return duplicates


def _contains_any(text: str, hints: tuple[str, ...]) -> bool:
    lowered = text.lower()
    return any(hint.lower() in lowered for hint in hints)


def _audit_store(mem_dir: Path, filename: str, store: str, budget: int) -> tuple[MemoryAuditItem, list[MemoryAuditSuggestion]]:
    path = mem_dir / filename
    if not path.exists():
        return MemoryAuditItem(store=store, path=str(path), exists=False, budget=budget), []

    text = _read_text(path)
    lines = _normalized_nonempty_lines(text)
    duplicate_lines = _duplicate_count(lines)
    secret_like = len(_SECRET_RE.findall(text))
    chars = len(text)
    occupancy = int(round((chars / budget) * 100)) if budget else 0

    status = "ok"
    if secret_like or occupancy >= 90 or duplicate_lines:
        status = "warn"

    item = MemoryAuditItem(
        store=store,
        path=str(path),
        exists=True,
        bytes=path.stat().st_size,
        chars=chars,
        lines=len(lines),
        budget=budget,
        occupancy_pct=occupancy,
        status=status,
        duplicate_lines=duplicate_lines,
        secret_like_findings=secret_like,
    )

    suggestions: list[MemoryAuditSuggestion] = []
    if duplicate_lines:
        suggestions.append(MemoryAuditSuggestion(
            kind="dedupe_duplicate_lines",
            store=store,
            summary=f"{duplicate_lines} repeated line(s) can likely be merged.",
            count=duplicate_lines,
        ))
    if secret_like:
        suggestions.append(MemoryAuditSuggestion(
            kind="redact_secret_like_values",
            store=store,
            summary=f"{secret_like} secret-like values detected; redact, do not print raw values.",
            count=secret_like,
        ))
    if _contains_any(text, _SOP_HINTS):
        suggestions.append(MemoryAuditSuggestion(
            kind="migrate_to_skill",
            store=store,
            summary="Procedural/SOP content is better stored as a skill with trigger, steps, verification, pitfalls.",
        ))
    if _contains_any(text, _TASK_HISTORY_HINTS):
        suggestions.append(MemoryAuditSuggestion(
            kind="session_search_only",
            store=store,
            summary="Completed task progress/history should usually live in session_search, not always-injected memory.",
        ))
    if occupancy >= 90:
        suggestions.append(MemoryAuditSuggestion(
            kind="compact_over_budget",
            store=store,
            summary=f"{store} is {occupancy}% of the recommended budget; compact stable facts and move SOPs to skills.",
        ))
    return item, suggestions


def collect_memory_audit(
    mem_dir: Path | None = None,
    memory_budget: int = 2200,
    user_budget: int = 1375,
) -> MemoryAuditReport:
    """Collect read-only audit data for built-in memory files."""
    mem_dir = Path(mem_dir) if mem_dir is not None else get_hermes_home() / "memories"
    stores = [
        (_MEMORY_FILE, "memory", memory_budget),
        (_USER_FILE, "user", user_budget),
    ]
    items: list[MemoryAuditItem] = []
    suggestions: list[MemoryAuditSuggestion] = []
    for filename, store, budget in stores:
        item, item_suggestions = _audit_store(mem_dir, filename, store, budget)
        items.append(item)
        suggestions.extend(item_suggestions)

    summary = {
        "stores": len(items),
        "existing": sum(1 for item in items if item.exists),
        "warnings": sum(1 for item in items if item.status == "warn"),
        "over_budget": sum(1 for item in items if item.occupancy_pct >= 90),
        "duplicate_lines": sum(item.duplicate_lines for item in items),
        "secret_like_findings": sum(item.secret_like_findings for item in items),
        "suggestions": len(suggestions),
    }
    return MemoryAuditReport(items=items, suggestions=suggestions, summary=summary)


def show_memory_audit(
    mem_dir: Path | None = None,
    console: Console | None = None,
    json_output: bool = False,
) -> MemoryAuditReport:
    """Print a read-only, redacted memory audit report."""
    report = collect_memory_audit(mem_dir=mem_dir)
    if json_output:
        print(report.to_json())
        return report

    c = console or Console()
    title_status = "WARN" if report.summary.get("warnings") else "OK"
    table = Table(title=f"Memory Audit: {title_status}")
    table.add_column("Store", style="bold cyan")
    table.add_column("Status")
    table.add_column("Occupancy")
    table.add_column("Lines")
    table.add_column("Signals")

    for item in report.items:
        if not item.exists:
            table.add_row(item.store, "missing", "-", "0", "file not found")
            continue
        signals = []
        if item.duplicate_lines:
            signals.append(f"{item.duplicate_lines} duplicate line(s)")
        if item.secret_like_findings:
            signals.append(f"{item.secret_like_findings} secret-like values")
        if not signals:
            signals.append("clean")
        table.add_row(
            item.store,
            item.status,
            f"{item.occupancy_pct}% ({item.chars}/{item.budget} chars)",
            str(item.lines),
            ", ".join(signals),
        )

    c.print(table)
    if report.suggestions:
        suggestions_table = Table(title="Suggested safe actions (dry-run only)")
        suggestions_table.add_column("Kind", style="yellow")
        suggestions_table.add_column("Store")
        suggestions_table.add_column("Summary")
        for suggestion in report.suggestions[:12]:
            suggestions_table.add_row(suggestion.kind, suggestion.store, suggestion.summary)
        c.print(suggestions_table)
    c.print("No files were modified. Secret-like values are counted but never shown.")
    return report
