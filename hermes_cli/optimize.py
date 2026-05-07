"""Read-only local optimization summary for Hermes.

This command aggregates existing safe diagnostics into one Chinese-first dry-run
report. It never mutates files, starts services, or prints raw secret-like error
values.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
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
class BackupInventoryItem:
    name: str
    path: str
    category: str
    files: int
    bytes: int
    restore_hint: str


@dataclass(frozen=True)
class RestorePlanItem:
    source: str
    target: str
    status: str
    backup_bytes: int
    current_bytes: int
    added_lines: int
    removed_lines: int
    backup_sha256: str
    current_sha256: str


@dataclass(frozen=True)
class RestorePlanReport:
    items: list[RestorePlanItem]
    summary: dict[str, int] = field(default_factory=dict)
    safety_note: str = "只读回滚预案 dry-run：只输出 diff/stat 元数据；不会恢复、覆盖或删除任何文件"

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, indent=2)


@dataclass(frozen=True)
class PrunePlanItem:
    name: str
    category: str
    action: str
    files: int
    bytes: int
    age_days: int
    reason: str


@dataclass(frozen=True)
class PrunePlanReport:
    items: list[PrunePlanItem]
    summary: dict[str, int] = field(default_factory=dict)
    safety_note: str = "只读备份清理建议 dry-run：只建议候选；不会删除、移动或压缩任何备份"

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, indent=2)


@dataclass(frozen=True)
class BackupInventoryReport:
    items: list[BackupInventoryItem]
    summary: dict[str, int] = field(default_factory=dict)
    safety_note: str = "只读 dry-run：只列出备份元数据；不会恢复或删除任何文件；真正恢复前先看 diff"

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, indent=2)


@dataclass(frozen=True)
class OptimizeLedgerEntry:
    kind: str
    title: str
    summary: str
    detail: dict[str, int | str] = field(default_factory=dict)


@dataclass(frozen=True)
class OptimizeLedgerReport:
    entries: list[OptimizeLedgerEntry]
    summary: dict[str, int] = field(default_factory=dict)
    safety_note: str = "只读审计账本 dry-run：汇总本地体检和备份元数据；不会修改文件、不会读取备份正文"

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, indent=2)


@dataclass(frozen=True)
class OptimizeDoctorItem:
    kind: str
    status: str
    summary: str
    action: str
    detail: dict[str, int | str] = field(default_factory=dict)


@dataclass(frozen=True)
class OptimizeDoctorReport:
    items: list[OptimizeDoctorItem]
    summary: dict[str, int | str] = field(default_factory=dict)
    safety_note: str = "只读每日总览 dry-run：汇总本地体检、备份账本和清理建议；不会修改文件、不会读取备份正文、不会启动服务"

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, indent=2)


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


def _backup_category(name: str) -> str:
    lowered = name.lower()
    if lowered.startswith("memory"):
        return "memory"
    if lowered.startswith("skills"):
        return "skills"
    if lowered.startswith("skill"):
        return "skill"
    return "other"


def _restore_hint(category: str) -> str:
    if category == "memory":
        return "恢复前先 diff MEMORY.md/USER.md，再手工复制 .before 文件"
    if category in {"skill", "skills"}:
        return "恢复前先 diff SKILL.md/references，再按单个 skill 回滚"
    return "真正恢复前先看 diff，并只回滚明确需要的文件"


def _directory_size_and_files(path: Path) -> tuple[int, int]:
    files = 0
    size = 0
    for child in path.rglob("*"):
        if not child.is_file():
            continue
        files += 1
        try:
            size += child.stat().st_size
        except OSError:
            continue
    return files, size


def _is_safe_backup_name(name: str) -> bool:
    return bool(name) and name == Path(name).name and name not in {".", ".."}


def _sha256_prefix(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:12]


def _infer_restore_target(source: Path, backup_dir: Path, target_root: Path) -> Path:
    rel = source.relative_to(backup_dir)
    parts = list(rel.parts)
    filename = parts[-1]
    if filename.endswith(".before"):
        filename = filename[: -len(".before")]
    parts[-1] = filename
    if len(parts) == 1 and filename in {"MEMORY.md", "USER.md"}:
        return target_root / "memories" / filename
    return target_root.joinpath(*parts)


def _diff_line_stats(backup_text: str, current_text: str) -> tuple[int, int]:
    backup_lines = backup_text.splitlines()
    current_lines = current_text.splitlines()
    added = max(0, len(backup_lines) - len(current_lines))
    removed = max(0, len(current_lines) - len(backup_lines))
    overlap = min(len(backup_lines), len(current_lines))
    replacements = sum(1 for i in range(overlap) if backup_lines[i] != current_lines[i])
    return added + replacements, removed + replacements


def _empty_restore_plan(safety_note: str, errors: int = 0) -> RestorePlanReport:
    return RestorePlanReport(
        items=[],
        summary={
            "dry_run": 1,
            "files_modified": 0,
            "backup_files": 0,
            "changed_files": 0,
            "missing_current_files": 0,
            "unchanged_files": 0,
            "errors": errors,
        },
        safety_note=safety_note,
    )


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


def collect_backup_inventory(
    backup_root: Path | None = None,
    top_n: int = 12,
) -> BackupInventoryReport:
    """Collect metadata-only inventory of local Hermes backups."""
    root = Path(backup_root).expanduser() if backup_root is not None else Path.home() / ".hermes-backups"
    items: list[BackupInventoryItem] = []
    if root.exists():
        priority = {"memory": 0, "skills": 1, "skill": 1, "other": 2}
        dirs = [child for child in root.iterdir() if child.is_dir()]
        dirs.sort(key=lambda p: (priority.get(_backup_category(p.name), 9), -p.stat().st_mtime, p.name))
        for child in dirs[:top_n]:
            files, size = _directory_size_and_files(child)
            category = _backup_category(child.name)
            items.append(BackupInventoryItem(
                name=_redact(child.name),
                path=_redact(str(child)),
                category=category,
                files=files,
                bytes=size,
                restore_hint=_restore_hint(category),
            ))
    summary = {
        "dry_run": 1,
        "files_modified": 0,
        "backup_sets": len(items),
        "total_files": sum(item.files for item in items),
        "total_bytes": sum(item.bytes for item in items),
        "memory_sets": sum(1 for item in items if item.category == "memory"),
        "skill_sets": sum(1 for item in items if item.category in {"skill", "skills"}),
        "other_sets": sum(1 for item in items if item.category == "other"),
    }
    return BackupInventoryReport(items=items, summary=summary)


def collect_restore_plan(
    backup_name: str,
    backup_root: Path | None = None,
    target_root: Path | None = None,
    max_files: int = 100,
) -> RestorePlanReport:
    """Create a read-only, content-redacted restore plan for one backup set."""
    if not _is_safe_backup_name(backup_name):
        return _empty_restore_plan("非法备份名：只允许 ~/.hermes-backups 下的单个目录名；不会恢复任何文件", errors=1)
    root = Path(backup_root).expanduser() if backup_root is not None else Path.home() / ".hermes-backups"
    backup_dir = root / backup_name
    if not backup_dir.is_dir():
        return _empty_restore_plan(f"未找到备份集：{_redact(backup_name)}；不会恢复任何文件", errors=1)
    target = Path(target_root).expanduser() if target_root is not None else get_hermes_home()
    sources = [p for p in backup_dir.rglob("*") if p.is_file()]
    sources.sort(key=lambda p: str(p.relative_to(backup_dir)))
    items: list[RestorePlanItem] = []
    for source in sources[:max_files]:
        restore_target = _infer_restore_target(source, backup_dir, target)
        try:
            backup_bytes = source.read_bytes()
        except OSError:
            continue
        current_bytes = b""
        if restore_target.exists() and restore_target.is_file():
            try:
                current_bytes = restore_target.read_bytes()
            except OSError:
                current_bytes = b""
        backup_text = backup_bytes.decode("utf-8", errors="replace")
        current_text = current_bytes.decode("utf-8", errors="replace") if current_bytes else ""
        added, removed = _diff_line_stats(backup_text, current_text)
        if not restore_target.exists():
            status = "missing_current"
        elif backup_bytes == current_bytes:
            status = "unchanged"
        else:
            status = "would_change"
        items.append(RestorePlanItem(
            source=_redact(str(source.relative_to(backup_dir))),
            target=_redact(str(restore_target)),
            status=status,
            backup_bytes=len(backup_bytes),
            current_bytes=len(current_bytes),
            added_lines=added,
            removed_lines=removed,
            backup_sha256=_sha256_prefix(backup_bytes),
            current_sha256=_sha256_prefix(current_bytes) if current_bytes else "",
        ))
    summary = {
        "dry_run": 1,
        "files_modified": 0,
        "backup_files": len(items),
        "changed_files": sum(1 for item in items if item.status == "would_change"),
        "missing_current_files": sum(1 for item in items if item.status == "missing_current"),
        "unchanged_files": sum(1 for item in items if item.status == "unchanged"),
        "errors": 0,
    }
    note = "只读回滚预案 dry-run：读取备份和当前文件仅用于计算 diff/stat；不会恢复、覆盖或删除任何文件；不输出文件正文"
    return RestorePlanReport(items=items, summary=summary, safety_note=note)


def collect_prune_plan(
    backup_root: Path | None = None,
    keep_recent: int = 8,
    min_age_days: int = 14,
) -> PrunePlanReport:
    """Suggest old backup sets for possible pruning without deleting anything."""
    root = Path(backup_root).expanduser() if backup_root is not None else Path.home() / ".hermes-backups"
    keep_recent = max(0, int(keep_recent))
    min_age_days = max(0, int(min_age_days))
    dirs = [child for child in root.iterdir() if child.is_dir()] if root.exists() else []
    dirs.sort(key=lambda p: (-p.stat().st_mtime, p.name))
    now = time.time()
    items: list[PrunePlanItem] = []
    for idx, child in enumerate(dirs):
        files, size = _directory_size_and_files(child)
        age_days = max(0, int((now - child.stat().st_mtime) // 86400))
        category = _backup_category(child.name)
        if idx < keep_recent:
            action = "keep"
            reason = f"保留最近 {keep_recent} 个备份集"
        elif age_days < min_age_days:
            action = "keep"
            reason = f"未超过最小保留天数 {min_age_days} 天"
        else:
            action = "prune_candidate"
            reason = "候选：较旧且超过保留阈值；删除前必须手工确认并确认不再需要回滚"
        items.append(PrunePlanItem(
            name=_redact(child.name),
            category=category,
            action=action,
            files=files,
            bytes=size,
            age_days=age_days,
            reason=reason,
        ))
    summary = {
        "dry_run": 1,
        "files_modified": 0,
        "backup_sets": len(items),
        "keep_sets": sum(1 for item in items if item.action == "keep"),
        "candidate_sets": sum(1 for item in items if item.action == "prune_candidate"),
        "total_files": sum(item.files for item in items),
        "total_bytes": sum(item.bytes for item in items),
        "candidate_bytes": sum(item.bytes for item in items if item.action == "prune_candidate"),
    }
    note = "只读备份清理建议 dry-run：只给 prune_candidate 建议；不会删除、移动或压缩任何备份；真正删除前必须二次确认"
    return PrunePlanReport(items=items, summary=summary, safety_note=note)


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


def collect_optimize_ledger(
    local_report: OptimizeLocalReport | None = None,
    backup_report: BackupInventoryReport | None = None,
    top_n: int = 12,
) -> OptimizeLedgerReport:
    """Build a read-only audit ledger from local optimization and backup metadata."""
    local_report = local_report or collect_optimize_local()
    backup_report = backup_report or collect_backup_inventory(top_n=top_n)
    local_summary = local_report.summary
    backup_summary = backup_report.summary
    status = "ERROR" if local_summary.get("errors", 0) else ("WARN" if local_summary.get("warnings", 0) else "OK")
    entries = [
        OptimizeLedgerEntry(
            kind="local",
            title="本地优化体检",
            summary=f"status={status}, components={local_summary.get('components', 0)}, warnings={local_summary.get('warnings', 0)}, errors={local_summary.get('errors', 0)}",
            detail={
                "components": int(local_summary.get("components", 0)),
                "warnings": int(local_summary.get("warnings", 0)),
                "errors": int(local_summary.get("errors", 0)),
                "files_modified": int(local_summary.get("files_modified", 0)),
            },
        ),
        OptimizeLedgerEntry(
            kind="backups",
            title="备份清单",
            summary=f"backup_sets={backup_summary.get('backup_sets', 0)}, memory_sets={backup_summary.get('memory_sets', 0)}, skill_sets={backup_summary.get('skill_sets', 0)}",
            detail={
                "backup_sets": int(backup_summary.get("backup_sets", 0)),
                "memory_sets": int(backup_summary.get("memory_sets", 0)),
                "skill_sets": int(backup_summary.get("skill_sets", 0)),
                "total_files": int(backup_summary.get("total_files", 0)),
                "total_bytes": int(backup_summary.get("total_bytes", 0)),
            },
        ),
        OptimizeLedgerEntry(
            kind="safety",
            title="安全边界",
            summary="只读审计账本；不读取备份正文；不恢复、不删除、不启动服务",
            detail={"files_modified": 0, "dry_run": 1},
        ),
        OptimizeLedgerEntry(
            kind="next",
            title="下一步",
            summary=_redact(local_report.next_actions[0] if local_report.next_actions else "继续保持 dry-run 优先；真正 apply 前先备份并 diff。"),
            detail={"next_actions": int(local_summary.get("next_actions", 0))},
        ),
    ]
    summary = {
        "dry_run": 1,
        "files_modified": 0,
        "components": int(local_summary.get("components", 0)),
        "warnings": int(local_summary.get("warnings", 0)),
        "errors": int(local_summary.get("errors", 0)),
        "backup_sets": int(backup_summary.get("backup_sets", 0)),
        "memory_sets": int(backup_summary.get("memory_sets", 0)),
        "skill_sets": int(backup_summary.get("skill_sets", 0)),
        "ledger_entries": len(entries),
    }
    return OptimizeLedgerReport(entries=entries, summary=summary)


def collect_optimize_doctor(
    local_report: OptimizeLocalReport | None = None,
    ledger_report: OptimizeLedgerReport | None = None,
    prune_report: PrunePlanReport | None = None,
    top_n: int = 12,
    keep_recent: int = 8,
    min_age_days: int = 14,
) -> OptimizeDoctorReport:
    """Build a one-screen read-only daily optimization doctor summary."""
    local_report = local_report or collect_optimize_local()
    ledger_report = ledger_report or collect_optimize_ledger(local_report=local_report, top_n=top_n)
    prune_report = prune_report or collect_prune_plan(keep_recent=keep_recent, min_age_days=min_age_days)
    local_summary = local_report.summary
    ledger_summary = ledger_report.summary
    prune_summary = prune_report.summary
    errors = int(local_summary.get("errors", 0))
    warnings = int(local_summary.get("warnings", 0))
    status = "error" if errors else ("warn" if warnings else "ok")
    backup_sets = int(ledger_summary.get("backup_sets", 0))
    prune_candidates = int(prune_summary.get("candidate_sets", 0))
    first_prune_candidate = next((item.name for item in prune_report.items if item.action == "prune_candidate"), "")
    first_action = _redact(local_report.next_actions[0] if local_report.next_actions else "保持 dry-run 优先；真正 apply 前先备份并 diff。")
    items = [
        OptimizeDoctorItem(
            kind="local",
            status=status,
            summary=f"components={local_summary.get('components', 0)}, warnings={warnings}, errors={errors}",
            action=first_action,
            detail={
                "components": int(local_summary.get("components", 0)),
                "warnings": warnings,
                "errors": errors,
                "files_modified": int(local_summary.get("files_modified", 0)),
            },
        ),
        OptimizeDoctorItem(
            kind="backups",
            status="ok" if backup_sets else "warn",
            summary=f"backup_sets={backup_sets}, memory_sets={ledger_summary.get('memory_sets', 0)}, skill_sets={ledger_summary.get('skill_sets', 0)}",
            action="回滚前先运行 restore-plan；不要直接覆盖本地 memory/skills。",
            detail={
                "backup_sets": backup_sets,
                "memory_sets": int(ledger_summary.get("memory_sets", 0)),
                "skill_sets": int(ledger_summary.get("skill_sets", 0)),
            },
        ),
        OptimizeDoctorItem(
            kind="prune",
            status="warn" if prune_candidates else "ok",
            summary=f"prune_candidates={prune_candidates}, candidate_bytes={prune_summary.get('candidate_bytes', 0)}",
            action="仅作清理建议；真正删除前先看 ledger/restore-plan 并显式确认。",
            detail={
                "backup_sets": int(prune_summary.get("backup_sets", 0)),
                "prune_candidates": prune_candidates,
                "candidate_bytes": int(prune_summary.get("candidate_bytes", 0)),
                "first_candidate": first_prune_candidate,
            },
        ),
        OptimizeDoctorItem(
            kind="next",
            status="ok" if not errors else "warn",
            summary="每日一眼：先处理 error/warn；无异常则保持现有保守优化节奏。",
            action=first_action,
            detail={"dry_run": 1, "files_modified": 0},
        ),
    ]
    summary = {
        "dry_run": 1,
        "files_modified": 0,
        "status": status,
        "components": int(local_summary.get("components", 0)),
        "warnings": warnings,
        "errors": errors,
        "backup_sets": backup_sets,
        "prune_candidates": prune_candidates,
        "sections": len(items),
    }
    return OptimizeDoctorReport(items=items, summary=summary)


def show_optimize_doctor(
    args: Any,
    console: Console | None = None,
    report: OptimizeDoctorReport | None = None,
) -> OptimizeDoctorReport:
    top_n = int(getattr(args, "top", 12) or 12)
    keep_recent = int(getattr(args, "keep_recent", 8) or 8)
    min_age_days = int(getattr(args, "min_age_days", 14) or 14)
    report = report or collect_optimize_doctor(top_n=top_n, keep_recent=keep_recent, min_age_days=min_age_days)
    if getattr(args, "json", False):
        print(report.to_json())
        return report

    c = console or Console()
    status = str(report.summary.get("status", "warn")).upper()
    table = Table(title=f"Hermes 优化 Doctor: {status}（只读 dry-run）")
    table.add_column("模块", style="bold cyan")
    table.add_column("状态")
    table.add_column("摘要")
    table.add_column("下一步")
    for item in report.items:
        table.add_row(item.kind, item.status, item.summary, item.action)
    c.print(table)
    c.print(report.safety_note)
    c.print("不会修改文件；不会读取备份正文；不会删除/恢复/压缩备份；不会启动服务。")
    return report


def show_prune_plan(
    args: Any,
    console: Console | None = None,
    report: PrunePlanReport | None = None,
) -> PrunePlanReport:
    keep_recent = int(getattr(args, "keep_recent", 8) or 8)
    min_age_days = int(getattr(args, "min_age_days", 14) or 14)
    report = report or collect_prune_plan(keep_recent=keep_recent, min_age_days=min_age_days)
    if getattr(args, "json", False):
        print(report.to_json())
        return report

    c = console or Console()
    table = Table(title="Hermes 备份清理建议（只读 dry-run）")
    table.add_column("备份集", style="bold cyan")
    table.add_column("类型")
    table.add_column("建议")
    table.add_column("年龄/天")
    table.add_column("大小")
    table.add_column("原因")
    for item in report.items:
        table.add_row(item.name, item.category, item.action, str(item.age_days), str(item.bytes), item.reason)
    if not report.items:
        table.add_row("无", "-", "keep", "0", "0", "未发现备份集")
    c.print(table)
    c.print(report.safety_note)
    c.print("不会删除任何备份；如需真正清理，必须先确认 restore-plan/ledger 后再显式删除。")
    return report

def show_restore_plan(
    args: Any,
    console: Console | None = None,
    report: RestorePlanReport | None = None,
) -> RestorePlanReport:
    backup_name = str(getattr(args, "backup", "") or "")
    report = report or collect_restore_plan(backup_name=backup_name)
    if getattr(args, "json", False):
        print(report.to_json())
        return report

    c = console or Console()
    title_status = "ERROR" if report.summary.get("errors", 0) else "OK"
    table = Table(title=f"Hermes 回滚预案: {title_status}（只读 dry-run）")
    table.add_column("备份文件", style="bold cyan")
    table.add_column("目标文件")
    table.add_column("状态")
    table.add_column("backup/current bytes")
    table.add_column("diff 行数")
    for item in report.items:
        table.add_row(
            item.source,
            item.target,
            item.status,
            f"{item.backup_bytes}/{item.current_bytes}",
            f"+{item.added_lines}/-{item.removed_lines}",
        )
    if not report.items:
        table.add_row("无", "-", "-", "0/0", "+0/-0")
    c.print(table)
    c.print(report.safety_note)
    c.print("不会恢复、覆盖或删除任何文件；输出仅包含路径、大小、hash 前缀和 diff/stat。")
    return report

def show_optimize_ledger(
    args: Any,
    console: Console | None = None,
    report: OptimizeLedgerReport | None = None,
) -> OptimizeLedgerReport:
    top_n = int(getattr(args, "top", 12) or 12)
    report = report or collect_optimize_ledger(top_n=top_n)
    if getattr(args, "json", False):
        print(report.to_json())
        return report

    c = console or Console()
    title_status = "ERROR" if report.summary["errors"] else ("WARN" if report.summary["warnings"] else "OK")
    table = Table(title=f"Hermes 优化审计账本: {title_status}（只读 dry-run）")
    table.add_column("类型", style="bold cyan")
    table.add_column("标题")
    table.add_column("摘要")
    for entry in report.entries:
        table.add_row(entry.kind, entry.title, entry.summary)
    c.print(table)
    c.print(report.safety_note)
    c.print("不会修改文件；不会读取备份正文；真正恢复/清理前必须单项 diff。")
    return report

def show_backup_inventory(
    args: Any,
    console: Console | None = None,
    report: BackupInventoryReport | None = None,
) -> BackupInventoryReport:
    top_n = int(getattr(args, "top", 12) or 12)
    report = report or collect_backup_inventory(top_n=top_n)
    if getattr(args, "json", False):
        print(report.to_json())
        return report

    c = console or Console()
    table = Table(title="Hermes 备份清单（只读 dry-run）")
    table.add_column("备份集", style="bold cyan")
    table.add_column("类型")
    table.add_column("文件数")
    table.add_column("大小")
    table.add_column("恢复提示")
    for item in report.items:
        table.add_row(item.name, item.category, str(item.files), str(item.bytes), item.restore_hint)
    if not report.items:
        table.add_row("无", "-", "0", "0", "未发现 ~/.hermes-backups 下的备份集")
    c.print(table)
    c.print(report.safety_note)
    c.print("不会恢复或删除任何文件；如需回滚，先定位单个备份集并人工 diff。")
    return report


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
