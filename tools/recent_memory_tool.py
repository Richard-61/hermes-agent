"""Short-lived RECENT.md memory tools with TTL cleanup."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import time
from typing import Any

from hermes_constants import get_hermes_home
from tools.registry import registry


MAX_CHARS = 1000
SEPARATOR = "\n\u00a7\n"


def _recent_path() -> Path:
    return get_hermes_home() / "RECENT.md"


def _load_entries() -> list[dict[str, Any]]:
    """Parse RECENT.md into text/timestamp/ttl entries."""
    path = _recent_path()
    if not path.exists():
        return []

    raw = path.read_text(encoding="utf-8")
    entries: list[dict[str, Any]] = []
    for block in raw.split("\u00a7"):
        block = block.strip()
        if not block:
            continue
        parts = block.split("\n", 1)
        text = parts[-1].strip()
        meta = parts[0] if len(parts) > 1 else ""
        ts_match = re.search(r"ts=(\d+\.?\d*)", meta)
        ttl_match = re.search(r"ttl=(\d+)", meta)
        timestamp = float(ts_match.group(1)) if ts_match else time.time()
        ttl_days = int(ttl_match.group(1)) if ttl_match else 3
        entries.append({"text": text, "timestamp": timestamp, "ttl_days": ttl_days})
    return entries


def _chmod_recent_file(path: Path) -> None:
    try:
        if path.exists():
            os.chmod(path, 0o600)
    except OSError:
        pass


def _write_entries(entries: list[dict[str, Any]]) -> None:
    """Write entry list back to RECENT.md."""
    path = _recent_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    blocks = []
    now = time.time()
    for entry in entries:
        text = (entry.get("text") or "").strip()
        if not text:
            continue
        timestamp = entry.get("timestamp", now)
        ttl_days = entry.get("ttl_days", 3)
        blocks.append(f"<!-- ts={timestamp} ttl={ttl_days} -->\n{text}")

    if not blocks:
        path.write_text("", encoding="utf-8")
        _chmod_recent_file(path)
        return

    path.write_text(SEPARATOR.join(blocks) + "\n", encoding="utf-8")
    _chmod_recent_file(path)


def _cleanup(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Remove expired entries and trim to MAX_CHARS total text."""
    now = time.time()
    valid = [
        entry
        for entry in entries
        if (now - entry.get("timestamp", now))
        < entry.get("ttl_days", 3) * 86400
    ]

    while valid and sum(len(entry.get("text", "")) for entry in valid) > MAX_CHARS:
        valid.sort(key=lambda entry: entry.get("timestamp", 0))
        valid.pop(0)

    return valid


def recent_memory_store(text: str, ttl_days: int = 3) -> dict[str, Any]:
    """Store a short-term observation that auto-expires after ttl_days."""
    try:
        ttl = max(1, int(ttl_days))
    except (TypeError, ValueError):
        ttl = 3

    entries = _load_entries()
    entries.append({"text": text.strip(), "timestamp": time.time(), "ttl_days": ttl})
    entries = _cleanup(entries)
    _write_entries(entries)
    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    return {"status": "ok", "written": True, "total": len(entries), "ts": now_str}


def recent_memory_list() -> dict[str, Any]:
    """List all non-expired recent entries."""
    entries = _load_entries()
    entries = _cleanup(entries)
    _write_entries(entries)
    now = time.time()
    items = []
    for entry in entries:
        age_h = (now - entry.get("timestamp", now)) / 3600
        remaining_d = entry.get("ttl_days", 3) - age_h / 24
        items.append(
            {
                "text": entry.get("text", "")[:200],
                "age_hours": round(age_h, 1),
                "ttl_remaining_days": round(remaining_d, 1),
            }
        )
    return {
        "count": len(items),
        "items": items,
        "char_used": sum(len(item.get("text", "")) for item in items),
    }


def recent_memory_cleanup() -> dict[str, Any]:
    """Clean expired entries and enforce the size limit."""
    before = _load_entries()
    after = _cleanup(before)
    _write_entries(after)
    return {
        "status": "ok",
        "removed": len(before) - len(after),
        "remaining": len(after),
        "chars": sum(len(entry.get("text", "")) for entry in after),
    }


_RECENT_MEMORY_STORE_SCHEMA = {
    "description": (
        "Store a short-term observation that auto-expires after ttl_days. "
        "Recent memory is only available through explicit tool calls."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "text": {
                "type": "string",
                "description": "Observation text.",
            },
            "ttl_days": {
                "type": "integer",
                "description": "Days before auto-expiry.",
                "default": 3,
            },
        },
        "required": ["text"],
    },
}

_RECENT_MEMORY_LIST_SCHEMA = {
    "description": "List non-expired recent observations.",
    "parameters": {"type": "object", "properties": {}, "required": []},
}

_RECENT_MEMORY_CLEANUP_SCHEMA = {
    "description": "Force cleanup of expired recent observations and trim to limit.",
    "parameters": {"type": "object", "properties": {}, "required": []},
}

registry.register(
    name="recent_memory_store",
    toolset="memory",
    schema=_RECENT_MEMORY_STORE_SCHEMA,
    handler=lambda args, **kw: json.dumps(
        recent_memory_store(
            text=args.get("text", ""),
            ttl_days=args.get("ttl_days", 3),
        ),
        ensure_ascii=False,
    ),
    check_fn=lambda: True,
    description="Store short-lived recent memory",
)

registry.register(
    name="recent_memory_list",
    toolset="memory",
    schema=_RECENT_MEMORY_LIST_SCHEMA,
    handler=lambda args, **kw: json.dumps(recent_memory_list(), ensure_ascii=False),
    check_fn=lambda: True,
    description="List short-lived recent memory",
)

registry.register(
    name="recent_memory_cleanup",
    toolset="memory",
    schema=_RECENT_MEMORY_CLEANUP_SCHEMA,
    handler=lambda args, **kw: json.dumps(recent_memory_cleanup(), ensure_ascii=False),
    check_fn=lambda: True,
    description="Clean short-lived recent memory",
)


__all__ = [
    "recent_memory_cleanup",
    "recent_memory_list",
    "recent_memory_store",
]
