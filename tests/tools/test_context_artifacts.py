"""Tests for local context artifact storage and incremental text indexing."""

import sqlite3
import json
import stat
from pathlib import Path

from tools.context_artifacts import (
    ContextArtifactStore,
    IncrementalTextIndex,
    context_artifact_read,
    context_artifact_search,
    store_tool_artifact,
)


def test_store_tool_artifact_writes_content_addressed_file_and_metadata(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    content = "alpha\nbeta\n" * 10

    record = store_tool_artifact(
        content=content,
        tool_name="terminal",
        tool_use_id="tc_1",
        session_id="sess_1",
    )

    assert record.size == len(content)
    assert record.sha256
    assert record.path.read_text(encoding="utf-8") == content
    assert record.path.is_relative_to(tmp_path / "context" / "artifacts")

    db_path = tmp_path / "context" / "artifacts.db"
    with sqlite3.connect(db_path) as conn:
        rows = conn.execute(
            "SELECT sha256, tool_name, tool_use_id, session_id, size FROM artifacts"
        ).fetchall()
    assert rows == [(record.sha256, "terminal", "tc_1", "sess_1", len(content))]
    assert stat.S_IMODE(db_path.stat().st_mode) == 0o600
    sidecars = list(db_path.parent.glob("artifacts.db-*"))
    assert sidecars
    assert all(stat.S_IMODE(p.stat().st_mode) == 0o600 for p in sidecars)


def test_store_search_treats_percent_and_underscore_as_literals(tmp_path):
    store = ContextArtifactStore(tmp_path / "artifacts.db", tmp_path / "artifacts")
    store.put("literal 100% match", "terminal", "tc_percent")
    store.put("literal 100x match", "terminal", "tc_x")
    store.put("literal under_score", "terminal", "tc_literal")
    store.put("literal underAscore", "terminal", "tc_plain")

    assert [r.tool_use_id for r in store.search("100%")] == ["tc_percent"]
    assert [r.tool_use_id for r in store.search("under_")] == ["tc_literal"]


def test_store_tool_artifact_is_content_addressed_and_idempotent(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    first = store_tool_artifact("same content", "terminal", "tc_a")
    second = store_tool_artifact("same content", "browser_snapshot", "tc_b")

    assert second.sha256 == first.sha256
    assert second.path == first.path

    with sqlite3.connect(tmp_path / "context" / "artifacts.db") as conn:
        assert conn.execute("SELECT COUNT(*) FROM artifacts").fetchone()[0] == 1
        row = conn.execute(
            "SELECT tool_name, tool_use_id FROM artifacts WHERE sha256=?",
            (first.sha256,),
        ).fetchone()
    # Metadata for existing content should keep the first writer to preserve provenance.
    assert row == ("terminal", "tc_a")


def test_artifact_store_searches_metadata_and_preview(tmp_path):
    store = ContextArtifactStore(tmp_path / "artifacts.db", tmp_path / "artifacts")
    store.put("important apple banana", "terminal", "tc_1")
    store.put("other content", "read_file", "tc_2")

    results = store.search("banana")

    assert len(results) == 1
    assert results[0].tool_use_id == "tc_1"
    assert "apple banana" in results[0].preview


def test_context_artifact_search_and_read_tools_return_json(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    record = store_tool_artifact("line1\nline2\nline3\n", "terminal", "tc_read")

    search_payload = json.loads(context_artifact_search("line2"))
    assert search_payload["success"] is True
    assert search_payload["results"][0]["artifact_id"] == record.sha256

    read_payload = json.loads(context_artifact_read(record.sha256, offset=2, limit=1))
    assert read_payload == {
        "success": True,
        "artifact_id": record.sha256,
        "content": "2|line2",
        "offset": 2,
        "limit": 1,
        "total_lines": 3,
    }


def test_incremental_text_index_skips_unchanged_file_and_updates_changed_content(tmp_path):
    db_path = tmp_path / "index.db"
    target = tmp_path / "note.txt"
    target.write_text("Hermes context mode spike\n", encoding="utf-8")
    index = IncrementalTextIndex(db_path)

    assert index.update_file(target) is True
    assert index.update_file(target) is False
    assert [r.path for r in index.search("context")] == [target]

    target.write_text("Hermes cocoindex style delta update\n", encoding="utf-8")
    assert index.update_file(target) is True

    assert index.search("context") == []
    results = index.search("delta")
    assert len(results) == 1
    assert results[0].path == target
    assert "delta update" in results[0].snippet
