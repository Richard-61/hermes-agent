"""Read-only audit and dry-run compaction planning for built-in Hermes memory.

Inspired by task-centric memory and skill-as-memory designs, this module is
conservative by default. It surfaces bloat, duplicates, secret-like strings, and
items that are better kept in skills or session history, but it never mutates
memory files and never prints raw secret-like values.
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
_CHINESE_HINTS = ("中文", "飞书", "微信", "小红书", "A股", "用户", "偏好", "Hermes")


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


@dataclass(frozen=True)
class MemoryCompactAction:
    store: str
    action: str
    reason: str
    count: int = 1
    estimated_saved_chars: int = 0


@dataclass(frozen=True)
class MemoryCompactPlan:
    actions: list[MemoryCompactAction]
    summary: dict[str, int] = field(default_factory=dict)

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, indent=2)


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return path.read_text(encoding="utf-8", errors="replace")


def _normalized_nonempty_lines(text: str) -> list[str]:
    # Ignore the built-in memory entry delimiter. It appears once between every
    # entry by design and should not be treated as duplicate user content.
    return [line.strip() for line in text.splitlines() if line.strip() and line.strip() != "§"]


def _duplicate_count(lines: Iterable[str]) -> int:
    seen: set[str] = set()
    duplicates = 0
    for line in lines:
        if line in seen:
            duplicates += 1
        else:
            seen.add(line)
    return duplicates


def _duplicate_saved_chars(lines: Iterable[str]) -> int:
    seen: set[str] = set()
    saved = 0
    for line in lines:
        if line in seen:
            saved += len(line) + 1
        else:
            seen.add(line)
    return saved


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


def _collect_compact_actions_for_store(mem_dir: Path, filename: str, store: str, budget: int) -> list[MemoryCompactAction]:
    path = mem_dir / filename
    if not path.exists():
        return []
    text = _read_text(path)
    lines = _normalized_nonempty_lines(text)
    actions: list[MemoryCompactAction] = []

    duplicate_lines = _duplicate_count(lines)
    if duplicate_lines:
        actions.append(MemoryCompactAction(
            store=store,
            action="合并重复记忆",
            reason="检测到重复行；建议只保留一条语义最完整的中文表述。",
            count=duplicate_lines,
            estimated_saved_chars=_duplicate_saved_chars(lines),
        ))

    if _SECRET_RE.search(text):
        actions.append(MemoryCompactAction(
            store=store,
            action="脱敏疑似凭据",
            reason="检测到疑似 token/API key/cookie；只提示数量，不展示原文。",
            count=len(_SECRET_RE.findall(text)),
            estimated_saved_chars=0,
        ))

    if _contains_any(text, _SOP_HINTS):
        actions.append(MemoryCompactAction(
            store=store,
            action="迁移到 skill",
            reason="流程、命令、验证、踩坑等 SOP 更适合放到中文 skill：trigger / steps / verification / pitfalls。",
            estimated_saved_chars=max(40, min(260, len(text) // 8)),
        ))

    if _contains_any(text, _TASK_HISTORY_HINTS):
        actions.append(MemoryCompactAction(
            store=store,
            action="交给 session_search",
            reason="已完成任务、分支、commit、临时进度不应长期常驻注入；需要时从历史会话检索。",
            estimated_saved_chars=max(30, min(180, len(text) // 10)),
        ))

    occupancy = int(round((len(text) / budget) * 100)) if budget else 0
    if occupancy >= 90:
        actions.append(MemoryCompactAction(
            store=store,
            action="压缩常驻记忆",
            reason=f"当前 {occupancy}% 接近满载；优先保留中文使用偏好、长期约束和稳定环境事实。",
            estimated_saved_chars=max(30, len(text) - int(budget * 0.8)),
        ))

    return actions


def collect_memory_compact_plan(
    mem_dir: Path | None = None,
    memory_budget: int = 2200,
    user_budget: int = 1375,
) -> MemoryCompactPlan:
    """Build a Chinese-first dry-run compaction plan without modifying files."""
    mem_dir = Path(mem_dir) if mem_dir is not None else get_hermes_home() / "memories"
    stores = [
        (_MEMORY_FILE, "memory", memory_budget),
        (_USER_FILE, "user", user_budget),
    ]
    actions: list[MemoryCompactAction] = []
    for filename, store, budget in stores:
        actions.extend(_collect_compact_actions_for_store(mem_dir, filename, store, budget))
    summary = {
        "dry_run": 1,
        "actions": len(actions),
        "estimated_saved_chars": sum(action.estimated_saved_chars for action in actions),
        "files_modified": 0,
    }
    return MemoryCompactPlan(actions=actions, summary=summary)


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


def show_memory_compact_plan(
    mem_dir: Path | None = None,
    console: Console | None = None,
    json_output: bool = False,
) -> MemoryCompactPlan:
    """Print a Chinese-first, read-only memory compaction preview."""
    plan = collect_memory_compact_plan(mem_dir=mem_dir)
    if json_output:
        print(plan.to_json())
        return plan

    c = console or Console()
    table = Table(title="Memory Compact 预览（只读 dry-run）")
    table.add_column("范围", style="bold cyan")
    table.add_column("建议动作", style="yellow")
    table.add_column("数量")
    table.add_column("预计节省")
    table.add_column("原因")
    for action in plan.actions:
        table.add_row(
            action.store,
            action.action,
            str(action.count),
            f"{action.estimated_saved_chars} chars",
            action.reason,
        )
    if not plan.actions:
        table.add_row("memory/user", "无需压缩", "0", "0 chars", "当前没有明显重复、超预算或迁移信号。")
    c.print(table)
    c.print(
        f"只读 dry-run：不会修改文件；预计最多可节省约 {plan.summary['estimated_saved_chars']} chars。"
    )
    c.print("安全说明：不会展示疑似 token/cookie/API key 原文；真正 apply 前必须先备份并显式确认。")
    return plan
