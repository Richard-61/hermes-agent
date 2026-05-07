"""Local skill quality checks for execution-ready Hermes skills.

This is intentionally local-only and dependency-light. It does not update or
install skills; it reports whether SKILL.md files contain the execution contract
that makes skills reliable for agents: trigger, steps, verification, pitfalls.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

from tools.skills_tool import _parse_frontmatter


SECTION_PATTERNS: dict[str, tuple[str, ...]] = {
    "trigger": (
        "## when to use",
        "## use when",
        "## trigger",
        "use this when",
        "when helping",
    ),
    "steps": (
        "## workflow",
        "## steps",
        "## procedure",
        "## process",
        "1.",
    ),
    "verification": (
        "## verification",
        "## validate",
        "## testing",
        "run tests",
        "verify",
    ),
    "pitfalls": (
        "## pitfalls",
        "## warnings",
        "## common errors",
        "do not",
        "avoid",
        "never",
    ),
}

_ALLOWED_LINKED_DIRS = {"references", "templates", "scripts", "assets"}


@dataclass(frozen=True)
class SkillQualityItem:
    name: str
    path: str
    status: str
    missing_metadata: list[str] = field(default_factory=list)
    missing_sections: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class SkillQualityReport:
    skills: list[SkillQualityItem]


def _has_section(text: str, patterns: Iterable[str]) -> bool:
    lowered = text.lower()
    return any(pattern in lowered for pattern in patterns)


def _linked_file_warnings(skill_dir: Path) -> list[str]:
    warnings: list[str] = []
    for child in sorted(skill_dir.iterdir(), key=lambda p: p.name):
        if child.name == "SKILL.md" or child.name.startswith("."):
            continue
        if child.is_dir():
            if child.name not in _ALLOWED_LINKED_DIRS:
                warnings.append(f"unexpected directory: {child.name}")
            continue
        warnings.append(child.name)
    return warnings


def audit_skill_file(skill_md: Path) -> SkillQualityItem:
    try:
        content = skill_md.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return SkillQualityItem(
            name=skill_md.parent.name,
            path=str(skill_md),
            status="broken",
            warnings=["SKILL.md is not valid UTF-8"],
        )

    frontmatter, body = _parse_frontmatter(content)
    name = str(frontmatter.get("name") or skill_md.parent.name).strip() or skill_md.parent.name

    missing_metadata = []
    for key in ("name", "description"):
        value = frontmatter.get(key)
        if not isinstance(value, str) or not value.strip():
            missing_metadata.append(key)

    missing_sections = [
        section for section, patterns in SECTION_PATTERNS.items()
        if not _has_section(body, patterns)
    ]
    warnings = _linked_file_warnings(skill_md.parent)

    status = "ok"
    if missing_metadata or missing_sections or warnings:
        status = "needs_work"

    return SkillQualityItem(
        name=name,
        path=str(skill_md),
        status=status,
        missing_metadata=missing_metadata,
        missing_sections=missing_sections,
        warnings=warnings,
    )


def scan_skill_quality(skill_dirs: Iterable[Path]) -> SkillQualityReport:
    items: list[SkillQualityItem] = []
    seen_paths: set[Path] = set()
    for root in skill_dirs:
        root = Path(root).expanduser()
        if not root.exists():
            continue
        for skill_md in sorted(root.rglob("SKILL.md")):
            resolved = skill_md.resolve()
            if resolved in seen_paths:
                continue
            seen_paths.add(resolved)
            if any(part in {".git", ".github", ".hub"} for part in skill_md.parts):
                continue
            items.append(audit_skill_file(skill_md))
    return SkillQualityReport(skills=items)


def summarize_quality(report: SkillQualityReport) -> dict[str, int]:
    summary = {"total": len(report.skills), "ok": 0, "needs_work": 0, "broken": 0}
    for item in report.skills:
        summary[item.status] = summary.get(item.status, 0) + 1
    return summary
