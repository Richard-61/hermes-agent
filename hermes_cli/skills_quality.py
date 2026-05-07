"""Local skill quality checks for execution-ready Hermes skills.

This is intentionally local-only and dependency-light. It does not update or
install skills; it reports whether SKILL.md files contain the execution contract
that makes skills reliable for agents: trigger, steps, verification, pitfalls.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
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
class SkillQualityFixAction:
    skill: str
    path: str
    action: str
    reason: str
    suggested_sections: list[str] = field(default_factory=list)
    priority: int = 0


@dataclass(frozen=True)
class SkillQualityFixPlan:
    actions: list[SkillQualityFixAction]
    summary: dict[str, int] = field(default_factory=dict)
    safety_note: str = "只读 dry-run：不会修改任何 skill 文件"

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, indent=2)


@dataclass(frozen=True)
class SkillFocusItem:
    skill: str
    path: str
    domain: str
    recommendation: str
    reason: str
    score: int = 0
    status: str = "ok"


@dataclass(frozen=True)
class SkillFocusPlan:
    items: list[SkillFocusItem]
    summary: dict[str, int] = field(default_factory=dict)
    safety_note: str = "只读 dry-run：不会修改任何 skill 文件"

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, indent=2)


@dataclass(frozen=True)
class SkillNextAction:
    skill: str
    path: str
    domain: str
    recommendation: str
    reason: str
    suggested_sections: list[str] = field(default_factory=list)
    command: str = ""
    score: int = 0


@dataclass(frozen=True)
class SkillNextPlan:
    next: SkillNextAction | None
    summary: dict[str, int] = field(default_factory=dict)
    safety_note: str = "只读 dry-run：不会修改任何 skill 文件；真正 apply 前必须备份并确认"

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, indent=2)


@dataclass(frozen=True)
class SkillRepairOnePlan:
    skill: str
    path: str
    action: str
    reason: str
    suggested_sections: list[str] = field(default_factory=list)
    patch_preview: str = ""
    summary: dict[str, int] = field(default_factory=dict)
    safety_note: str = "只读 dry-run：不会修改任何 skill 文件；真正 apply 前必须备份、看 diff 并确认"

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, indent=2)


@dataclass(frozen=True)
class SkillSlimItem:
    skill: str
    path: str
    bytes: int
    domain: str
    recommendation: str
    suggestion: str
    score: int = 0


@dataclass(frozen=True)
class SkillSlimPlan:
    items: list[SkillSlimItem]
    summary: dict[str, int] = field(default_factory=dict)
    safety_note: str = "只读 dry-run：只报告大 skill 瘦身建议，不读取/输出正文，不修改任何 skill 文件"

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, indent=2)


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


_SECTION_CN = {
    "trigger": "触发条件",
    "steps": "执行步骤",
    "verification": "验证方式",
    "pitfalls": "避坑提醒",
}


def _fix_priority(item: SkillQualityItem) -> int:
    score = len(item.missing_sections) * 10 + len(item.missing_metadata) * 6 + len(item.warnings) * 4
    name = item.name.lower()
    if any(key in name for key in ("hermes", "claude", "codex", "feishu", "ios", "a-share", "xiaohongshu")):
        score += 8
    return score


def build_quality_fix_plan(report: SkillQualityReport, top_n: int = 20) -> SkillQualityFixPlan:
    """Build a Chinese-first, read-only skill repair plan."""
    candidates = [item for item in report.skills if item.status != "ok"]
    actions: list[SkillQualityFixAction] = []
    for item in sorted(candidates, key=_fix_priority, reverse=True)[:top_n]:
        suggested = [_SECTION_CN.get(section, section) for section in item.missing_sections]
        if item.missing_metadata:
            suggested.append("补齐 metadata：" + ", ".join(item.missing_metadata))
        if item.warnings:
            suggested.append("清理异常文件/目录")
        reason_parts = []
        if item.missing_sections:
            reason_parts.append("缺少 " + ", ".join(suggested[: len(item.missing_sections)]))
        if item.missing_metadata:
            reason_parts.append("metadata 不完整")
        if item.warnings:
            reason_parts.append("存在非标准 linked files")
        actions.append(SkillQualityFixAction(
            skill=item.name,
            path=item.path,
            action="补齐中文执行契约",
            reason="；".join(reason_parts) or "需要人工复核",
            suggested_sections=suggested,
            priority=_fix_priority(item),
        ))
    summary = {
        "dry_run": 1,
        "files_modified": 0,
        "candidates": len(candidates),
        "shown": len(actions),
    }
    return SkillQualityFixPlan(actions=actions, summary=summary)


_FOCUS_DOMAINS: tuple[tuple[str, tuple[str, ...], int], ...] = (
    ("Hermes 核心", ("hermes", "gateway", "session", "memory"), 45),
    ("模型编排", ("claude", "codex", "doubao", "mimo", "provider", "relay"), 42),
    ("飞书/消息入口", ("feishu", "lark", "message", "gateway"), 40),
    ("iOS Remote", ("ios", "iphone", "remote", "tmux"), 38),
    ("A股自动化", ("a-share", "tushare", "stock", "trading", "quant"), 36),
    ("小红书增长", ("xiaohongshu", "xhs", "rednote"), 34),
    ("本地研发", ("github", "testing", "debug", "code", "python", "tdd"), 28),
    ("知识/文档", ("ocr", "document", "obsidian", "youtube", "blog", "research"), 20),
)

_LOW_RELEVANCE_KEYS = ("whatsapp", "hud", "ui hub")


def _focus_domain_and_score(item: SkillQualityItem) -> tuple[str, int]:
    path = Path(item.path)
    category = path.parent.parent.name if len(path.parents) >= 2 else ""
    haystack = f"{item.name} {category}".lower()
    best_domain = "通用/低频"
    best_score = 8
    for domain, keys, score in _FOCUS_DOMAINS:
        if any(key in haystack for key in keys):
            if score > best_score:
                best_domain = domain
                best_score = score
    if item.status != "ok":
        best_score += len(item.missing_sections) * 4 + len(item.missing_metadata) * 2 + len(item.warnings)
    if any(key in haystack for key in _LOW_RELEVANCE_KEYS):
        best_score -= 80
    return best_domain, best_score


def _focus_recommendation(item: SkillQualityItem, domain: str, score: int) -> tuple[str, str]:
    haystack = f"{item.name} {item.path}".lower()
    if any(key in haystack for key in _LOW_RELEVANCE_KEYS):
        return "暂不投入", "用户不使用或明确不需要该方向；仅保留，不主动优化"
    if item.status != "ok" and score >= 38:
        missing = ", ".join(_SECTION_CN.get(section, section) for section in item.missing_sections) or "执行契约"
        return "优先修", f"贴近你的高频工作流（{domain}），且需要补齐中文执行契约：{missing}"
    if score >= 34:
        return "重点保留", f"贴近你的高频工作流（{domain}），当前可作为核心能力保留"
    if item.status != "ok":
        return "低频待修", "不是当前最高频方向；先不批量修改，等真正用到再补齐"
    return "观察", "当前质量可用但不属于最高频方向；不主动投入"


def build_skill_focus_plan(report: SkillQualityReport, top_n: int = 20) -> SkillFocusPlan:
    """Rank local skills by this user's real workflows without modifying files."""
    items: list[SkillFocusItem] = []
    for skill in report.skills:
        domain, score = _focus_domain_and_score(skill)
        recommendation, reason = _focus_recommendation(skill, domain, score)
        items.append(SkillFocusItem(
            skill=skill.name,
            path=skill.path,
            domain=domain,
            recommendation=recommendation,
            reason=reason,
            score=score,
            status=skill.status,
        ))
    ranked = sorted(items, key=lambda item: item.score, reverse=True)[:top_n]
    summary = {
        "dry_run": 1,
        "files_modified": 0,
        "total": len(report.skills),
        "shown": len(ranked),
        "priority": sum(1 for item in items if item.recommendation == "优先修"),
        "deprioritized": sum(1 for item in items if item.recommendation == "暂不投入"),
    }
    return SkillFocusPlan(items=ranked, summary=summary)


def build_skill_next_plan(report: SkillQualityReport) -> SkillNextPlan:
    """Pick the single most useful next skill repair action for this user."""
    focus = build_skill_focus_plan(report, top_n=max(1, len(report.skills)))
    by_name = {item.name: item for item in report.skills}
    candidates = [item for item in focus.items if item.recommendation == "优先修"]
    if not candidates:
        candidates = [item for item in focus.items if item.recommendation != "暂不投入"]
    chosen = candidates[0] if candidates else None
    if chosen is None:
        return SkillNextPlan(
            next=None,
            summary={"dry_run": 1, "files_modified": 0, "candidates": 0, "shown": 0},
        )

    quality = by_name.get(chosen.skill)
    sections = [_SECTION_CN.get(section, section) for section in (quality.missing_sections if quality else [])]
    if quality and quality.missing_metadata:
        sections.append("补齐 metadata：" + ", ".join(quality.missing_metadata))
    if quality and quality.warnings:
        sections.append("清理异常文件/目录")
    if not sections:
        sections = ["人工复核触发条件", "补充中文验证方式"]
    reason = (
        f"这是当前最贴近你高频工作流的可改进 skill（{chosen.domain}），"
        f"建议先补齐中文执行契约，避免批量乱改。"
    )
    action = SkillNextAction(
        skill=chosen.skill,
        path=chosen.path,
        domain=chosen.domain,
        recommendation="下一步优先修" if chosen.recommendation == "优先修" else chosen.recommendation,
        reason=reason,
        suggested_sections=sections,
        command="hermes skills quality && hermes skills next --dry-run",
        score=chosen.score,
    )
    summary = {
        "dry_run": 1,
        "files_modified": 0,
        "candidates": len(focus.items),
        "shown": 1,
        "deprioritized": focus.summary.get("deprioritized", 0),
    }
    return SkillNextPlan(next=action, summary=summary)


def _section_template(section: str, skill_name: str) -> str:
    if section == "trigger":
        return (
            "## 触发条件\n"
            f"当任务明确涉及 `{skill_name}` 对应工作流，且需要可重复执行、可验证结果时加载本 skill。\n"
        )
    if section == "steps":
        return (
            "## 执行步骤\n"
            "1. 先确认输入、权限、目标路径和副作用范围。\n"
            "2. 优先使用已有工具读取事实，不凭记忆猜测。\n"
            "3. 小步执行，每步保留可审计证据。\n"
        )
    if section == "verification":
        return (
            "## 验证方式\n"
            "- 运行与本 skill 相关的最小验证命令。\n"
            "- 检查输出、文件 diff、日志或状态是否与预期一致。\n"
            "- 最终汇报验证范围，不夸大全仓通过。\n"
        )
    if section == "pitfalls":
        return (
            "## 避坑提醒\n"
            "- 不输出 token、cookie、API key 或可复用凭据。\n"
            "- 不批量修改无关文件；需要 apply 前先备份并展示 diff。\n"
            "- 如果命令失败，先定位根因再重试，避免重复破坏性操作。\n"
        )
    return f"## {_SECTION_CN.get(section, section)}\n- 待补齐。\n"


def _build_patch_preview(item: SkillQualityItem, sections: list[str]) -> str:
    additions = "\n".join(_section_template(section, item.name).rstrip() for section in sections)
    if not additions:
        additions = "## 人工复核\n- 当前结构基本完整，建议人工补充更贴近用户工作流的中文示例。"
    return (
        f"--- current/{item.name}/SKILL.md\n"
        f"+++ proposed/{item.name}/SKILL.md\n"
        "@@ append Chinese execution contract @@\n"
        f"+\n{''.join('+' + line + chr(10) for line in additions.splitlines()).rstrip()}"
    )


def build_skill_repair_one_plan(report: SkillQualityReport, skill_name: str | None = None) -> SkillRepairOnePlan:
    """Create a read-only Chinese patch preview for exactly one skill."""
    by_name = {item.name: item for item in report.skills}
    if skill_name:
        item = by_name.get(skill_name)
        if item is None:
            return SkillRepairOnePlan(
                skill=skill_name,
                path="",
                action="未找到",
                reason="没有在已扫描的本地 skills 中找到该名称；不会修改任何文件。",
                suggested_sections=[],
                patch_preview="",
                summary={"dry_run": 1, "files_modified": 0, "found": 0, "shown": 0},
            )
    else:
        next_plan = build_skill_next_plan(report)
        if next_plan.next is None:
            return SkillRepairOnePlan(
                skill="",
                path="",
                action="无需处理",
                reason="当前没有需要立即修复的 skill。",
                suggested_sections=[],
                patch_preview="",
                summary={"dry_run": 1, "files_modified": 0, "found": 0, "shown": 0},
            )
        item = by_name[next_plan.next.skill]

    missing = list(item.missing_sections)
    if not missing:
        missing = ["trigger", "verification", "pitfalls"]
    suggested = [_SECTION_CN.get(section, section) for section in missing]
    patch_preview = _build_patch_preview(item, missing)
    reason = "仅生成单个 skill 的中文补丁预览，便于人工审阅；不直接写入文件。"
    return SkillRepairOnePlan(
        skill=item.name,
        path=item.path,
        action="补丁预览",
        reason=reason,
        suggested_sections=suggested,
        patch_preview=patch_preview,
        summary={"dry_run": 1, "files_modified": 0, "found": 1, "shown": 1},
    )


def _skill_size(path: str) -> int:
    try:
        return Path(path).stat().st_size
    except OSError:
        return 0


def build_skill_slim_plan(report: SkillQualityReport, top_n: int = 20, min_bytes: int = 12000) -> SkillSlimPlan:
    """Find large local skills that should be split into references without reading body content."""
    candidates: list[SkillSlimItem] = []
    for item in report.skills:
        size = _skill_size(item.path)
        if size < min_bytes:
            continue
        domain, focus_score = _focus_domain_and_score(item)
        score = focus_score + min(size // 2000, 30)
        recommendation = "优先瘦身" if focus_score >= 34 else "低频瘦身候选"
        suggestion = (
            "把长背景、案例、日志、命令清单移到 references/；"
            "SKILL.md 只保留触发条件、执行步骤、验证方式、避坑提醒。"
        )
        candidates.append(SkillSlimItem(
            skill=item.name,
            path=item.path,
            bytes=size,
            domain=domain,
            recommendation=recommendation,
            suggestion=suggestion,
            score=score,
        ))
    ranked = sorted(candidates, key=lambda x: x.score, reverse=True)[:top_n]
    summary = {
        "dry_run": 1,
        "files_modified": 0,
        "candidates": len(candidates),
        "shown": len(ranked),
        "min_bytes": min_bytes,
    }
    return SkillSlimPlan(items=ranked, summary=summary)
