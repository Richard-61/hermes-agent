"""Concise local health summary for Hermes.

`hermes status` is intentionally detailed. This module provides a smaller,
automation-friendly snapshot that answers: is my local Hermes usable right now?
It never prints secret values.
"""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Optional

from rich.console import Console
from rich.table import Table

from hermes_cli.config import get_hermes_home, load_config


Status = str


@dataclass(frozen=True)
class HealthItem:
    component: str
    status: Status
    summary: str
    details: dict[str, object] = field(default_factory=dict)

    def to_dict(self) -> dict[str, object]:
        return {
            "component": self.component,
            "status": self.status,
            "summary": self.summary,
            "details": self.details,
        }


@dataclass(frozen=True)
class HealthReport:
    items: list[HealthItem]

    @property
    def overall_status(self) -> Status:
        statuses = {item.status for item in self.items}
        if "error" in statuses:
            return "error"
        if "warn" in statuses:
            return "warn"
        return "ok"

    def to_dict(self) -> dict[str, object]:
        return {
            "overall_status": self.overall_status,
            "items": [item.to_dict() for item in self.items],
        }


def _status_rank(status: Status) -> int:
    return {"ok": 0, "warn": 1, "error": 2}.get(status, 1)


def _model_item(config: dict) -> HealthItem:
    model_cfg = config.get("model")
    if isinstance(model_cfg, dict):
        model = (model_cfg.get("default") or model_cfg.get("name") or "").strip()
        provider = (model_cfg.get("provider") or config.get("provider") or "auto")
    elif isinstance(model_cfg, str):
        model = model_cfg.strip()
        provider = config.get("provider") or "auto"
    else:
        model = ""
        provider = config.get("provider") or "auto"
    if not model:
        return HealthItem("model", "warn", "default model not configured", {"provider": str(provider)})
    return HealthItem("model", "ok", f"{model} via {provider}", {"provider": str(provider), "model": model})


def _gateway_item(gateway_snapshot_fn: Optional[Callable[[], object]]) -> HealthItem:
    try:
        if gateway_snapshot_fn is None:
            from hermes_cli.gateway import get_gateway_runtime_snapshot
            gateway_snapshot_fn = get_gateway_runtime_snapshot
        snapshot = gateway_snapshot_fn()
        running = bool(getattr(snapshot, "running", False))
        manager = str(getattr(snapshot, "manager", "unknown"))
        pids = list(getattr(snapshot, "gateway_pids", []) or [])
        if running:
            return HealthItem(
                "gateway",
                "ok",
                f"running via {manager}",
                {"manager": manager, "pid_count": len(pids)},
            )
        return HealthItem("gateway", "warn", f"stopped via {manager}", {"manager": manager})
    except Exception as exc:
        return HealthItem("gateway", "warn", "status unavailable", {"error": type(exc).__name__})


def _messaging_item() -> HealthItem:
    configured = []
    if os.getenv("FEISHU_APP_ID"):
        configured.append("Feishu configured")
    if os.getenv("WEIXIN_ACCOUNT_ID"):
        configured.append("Weixin configured")
    if os.getenv("TELEGRAM_BOT_TOKEN"):
        configured.append("Telegram configured")
    if not configured:
        return HealthItem("messaging", "warn", "no messaging platform configured")
    return HealthItem("messaging", "ok", ", ".join(configured), {"configured_count": len(configured)})


def _cron_item(hermes_home: Path) -> HealthItem:
    jobs_file = hermes_home / "cron" / "jobs.json"
    if not jobs_file.exists():
        return HealthItem("cron", "ok", "0 active / 0 total")
    try:
        data = json.loads(jobs_file.read_text(encoding="utf-8"))
        jobs = data.get("jobs", []) if isinstance(data, dict) else []
        enabled = [j for j in jobs if j.get("enabled", True)]
        last_errors = [j for j in enabled if j.get("last_status") == "error"]
        status = "error" if last_errors else "ok"
        suffix = f", {len(last_errors)} last error" if last_errors else ""
        return HealthItem(
            "cron",
            status,
            f"{len(enabled)} active / {len(jobs)} total{suffix}",
            {"active": len(enabled), "total": len(jobs), "last_errors": len(last_errors)},
        )
    except Exception as exc:
        return HealthItem("cron", "warn", "jobs file unreadable", {"error": type(exc).__name__})


def _fallback_skill_summary(dirs: Iterable[Path]) -> dict[str, int]:
    """Small built-in skill scan used when the richer quality checker is absent."""
    total = ok = needs_work = broken = 0
    required_patterns = ("use this", "## when", "## workflow", "## steps", "verify", "## verification", "do not", "avoid")
    for root in dirs:
        root = Path(root).expanduser()
        if not root.exists():
            continue
        for skill_md in sorted(root.rglob("SKILL.md")):
            if any(part in {".git", ".github", ".hub"} for part in skill_md.parts):
                continue
            total += 1
            try:
                text = skill_md.read_text(encoding="utf-8").lower()
            except UnicodeDecodeError:
                broken += 1
                continue
            if all(pattern in text for pattern in ("name:", "description:")) and any(pattern in text for pattern in required_patterns):
                ok += 1
            else:
                needs_work += 1
    return {"total": total, "ok": ok, "needs_work": needs_work, "broken": broken}


def _skills_item(skill_dirs: Optional[Iterable[Path]]) -> HealthItem:
    try:
        from agent.skill_utils import get_external_skills_dirs
        dirs = list(skill_dirs) if skill_dirs is not None else [get_hermes_home() / "skills", *get_external_skills_dirs()]
        try:
            from hermes_cli.skills_quality import scan_skill_quality, summarize_quality
            report = scan_skill_quality(dirs)
            summary = summarize_quality(report)
        except ModuleNotFoundError:
            summary = _fallback_skill_summary(dirs)
        status = "ok" if summary.get("needs_work", 0) == 0 and summary.get("broken", 0) == 0 else "warn"
        if summary.get("broken", 0):
            status = "error"
        return HealthItem(
            "skills",
            status,
            f"{summary['ok']} ok / {summary['total']} total, {summary['needs_work']} need work, {summary['broken']} broken",
            summary,
        )
    except Exception as exc:
        return HealthItem("skills", "warn", "quality scan unavailable", {"error": type(exc).__name__})


def default_repo_status(repo_root: Path | None = None) -> tuple[Status, str]:
    root = repo_root or Path(__file__).resolve().parent.parent
    try:
        output = subprocess.check_output(
            ["git", "status", "--porcelain"],
            cwd=root,
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
    except Exception:
        return "warn", "git status unavailable"
    changed = [line for line in output.splitlines() if line.strip()]
    if not changed:
        return "ok", "clean"
    return "warn", f"{len(changed)} changed files"


def _repo_item(repo_status_fn: Optional[Callable[[], tuple[Status, str]]]) -> HealthItem:
    try:
        status, summary = (repo_status_fn or default_repo_status)()
        return HealthItem("repo", status, summary)
    except Exception as exc:
        return HealthItem("repo", "warn", "git status unavailable", {"error": type(exc).__name__})


def collect_health(
    *,
    hermes_home: Path | None = None,
    config: Optional[dict] = None,
    gateway_snapshot_fn: Optional[Callable[[], object]] = None,
    skill_dirs: Optional[Iterable[Path]] = None,
    repo_status_fn: Optional[Callable[[], tuple[Status, str]]] = None,
) -> HealthReport:
    home = Path(hermes_home) if hermes_home is not None else get_hermes_home()
    if config is None:
        try:
            config = load_config()
        except Exception:
            config = {}

    items = [
        _model_item(config),
        _gateway_item(gateway_snapshot_fn),
        _messaging_item(),
        _cron_item(home),
        _skills_item(skill_dirs),
        _repo_item(repo_status_fn),
    ]
    return HealthReport(items=items)


def show_health(args, *, console: Console | None = None, report: HealthReport | None = None) -> None:
    c = console or Console()
    report = report or collect_health()
    if getattr(args, "json", False):
        c.print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
        return

    table = Table(title=f"Hermes Health: {report.overall_status.upper()}")
    table.add_column("Component", style="bold cyan")
    table.add_column("Status")
    table.add_column("Summary")
    status_style = {"ok": "green", "warn": "yellow", "error": "red"}
    for item in sorted(report.items, key=lambda i: (_status_rank(i.status), i.component)):
        table.add_row(item.component, f"[{status_style.get(item.status, 'yellow')}]{item.status}[/]", item.summary)
    c.print()
    c.print(table)
    c.print("[dim]No secrets are shown. Use `hermes status --all` for detailed redacted diagnostics.[/]")
