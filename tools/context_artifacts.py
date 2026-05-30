"""Local context artifact store and small incremental text index."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import time

from hermes_constants import get_hermes_home
from tools.registry import registry


@dataclass(frozen=True)
class ArtifactRecord:
    sha256: str
    path: Path
    size: int
    tool_name: str
    tool_use_id: str
    session_id: str | None = None
    preview: str = ""


@dataclass(frozen=True)
class IndexResult:
    path: Path
    snippet: str


class ContextArtifactStore:
    """Content-addressed local store for large tool outputs."""

    def __init__(self, db_path: Path | None = None, artifact_dir: Path | None = None):
        root = get_hermes_home() / "context"
        self.db_path = Path(db_path) if db_path is not None else root / "artifacts.db"
        self.artifact_dir = (
            Path(artifact_dir) if artifact_dir is not None else root / "artifacts"
        )
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.artifact_dir.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=5)
        conn.execute("PRAGMA journal_mode=WAL")
        self._chmod_db_files()
        return conn

    def _chmod_db_files(self) -> None:
        db_files = (
            self.db_path,
            self.db_path.with_name(f"{self.db_path.name}-wal"),
            self.db_path.with_name(f"{self.db_path.name}-shm"),
        )
        for path in db_files:
            try:
                if path.exists():
                    os.chmod(path, 0o600)
            except OSError:
                pass

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS artifacts (
                    sha256 TEXT PRIMARY KEY,
                    path TEXT NOT NULL,
                    size INTEGER NOT NULL,
                    tool_name TEXT NOT NULL,
                    tool_use_id TEXT NOT NULL,
                    session_id TEXT,
                    preview TEXT NOT NULL,
                    created_at REAL NOT NULL
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_artifacts_tool_use_id "
                "ON artifacts(tool_use_id)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_artifacts_session_id "
                "ON artifacts(session_id)"
            )
        self._chmod_db_files()

    @staticmethod
    def _preview(content: str, max_chars: int = 2_000) -> str:
        if len(content) <= max_chars:
            return content
        truncated = content[:max_chars]
        last_nl = truncated.rfind("\n")
        if last_nl > max_chars // 2:
            truncated = truncated[: last_nl + 1]
        return truncated

    def put(
        self,
        content: str,
        tool_name: str,
        tool_use_id: str,
        session_id: str | None = None,
    ) -> ArtifactRecord:
        digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
        path = self.artifact_dir / f"{digest}.txt"
        if not path.exists():
            path.write_text(content, encoding="utf-8")
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass

        preview = self._preview(content)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO artifacts
                    (sha256, path, size, tool_name, tool_use_id, session_id,
                     preview, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    digest,
                    str(path),
                    len(content),
                    tool_name,
                    tool_use_id,
                    session_id,
                    preview,
                    time.time(),
                ),
            )
            row = conn.execute(
                """
                SELECT sha256, path, size, tool_name, tool_use_id, session_id,
                       preview
                FROM artifacts
                WHERE sha256=?
                """,
                (digest,),
            ).fetchone()

        return ArtifactRecord(
            sha256=row[0],
            path=Path(row[1]),
            size=row[2],
            tool_name=row[3],
            tool_use_id=row[4],
            session_id=row[5],
            preview=row[6],
        )

    @staticmethod
    def _escape_like(query: str) -> str:
        return query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")

    def search(self, query: str, limit: int = 10) -> list[ArtifactRecord]:
        safe_limit = max(1, int(limit))
        like = f"%{self._escape_like(query)}%"
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT sha256, path, size, tool_name, tool_use_id, session_id,
                       preview
                FROM artifacts
                WHERE preview LIKE ? ESCAPE '\\'
                   OR tool_name LIKE ? ESCAPE '\\'
                   OR tool_use_id LIKE ? ESCAPE '\\'
                   OR session_id LIKE ? ESCAPE '\\'
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (like, like, like, like, safe_limit),
            ).fetchall()
        return [
            ArtifactRecord(
                sha256=row[0],
                path=Path(row[1]),
                size=row[2],
                tool_name=row[3],
                tool_use_id=row[4],
                session_id=row[5],
                preview=row[6],
            )
            for row in rows
        ]

    def get(self, artifact_id: str) -> ArtifactRecord | None:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT sha256, path, size, tool_name, tool_use_id, session_id,
                       preview
                FROM artifacts
                WHERE sha256=?
                """,
                (artifact_id,),
            ).fetchone()
        if not row:
            return None
        return ArtifactRecord(
            sha256=row[0],
            path=Path(row[1]),
            size=row[2],
            tool_name=row[3],
            tool_use_id=row[4],
            session_id=row[5],
            preview=row[6],
        )


def store_tool_artifact(
    content: str,
    tool_name: str,
    tool_use_id: str,
    session_id: str | None = None,
) -> ArtifactRecord:
    return ContextArtifactStore().put(content, tool_name, tool_use_id, session_id)


def context_artifact_search(query: str, limit: int = 10) -> str:
    """Search locally persisted tool-output artifacts."""
    try:
        results = ContextArtifactStore().search(query, limit=limit)
        return json.dumps(
            {
                "success": True,
                "results": [
                    {
                        "artifact_id": r.sha256,
                        "path": str(r.path),
                        "size": r.size,
                        "tool_name": r.tool_name,
                        "tool_use_id": r.tool_use_id,
                        "session_id": r.session_id,
                        "preview": r.preview,
                    }
                    for r in results
                ],
            },
            ensure_ascii=False,
        )
    except Exception as exc:
        return json.dumps({"success": False, "error": str(exc)}, ensure_ascii=False)


def context_artifact_read(artifact_id: str, offset: int = 1, limit: int = 500) -> str:
    """Read a persisted artifact by id with line-number pagination."""
    try:
        record = ContextArtifactStore().get(artifact_id)
        if record is None:
            return json.dumps(
                {"success": False, "error": "artifact not found"},
                ensure_ascii=False,
            )
        lines = record.path.read_text(encoding="utf-8").splitlines()
        safe_offset = max(1, int(offset))
        safe_limit = max(1, int(limit))
        selected = lines[safe_offset - 1 : safe_offset - 1 + safe_limit]
        content = "\n".join(
            f"{safe_offset + i}|{line}" for i, line in enumerate(selected)
        )
        return json.dumps(
            {
                "success": True,
                "artifact_id": record.sha256,
                "content": content,
                "offset": safe_offset,
                "limit": safe_limit,
                "total_lines": len(lines),
            },
            ensure_ascii=False,
        )
    except Exception as exc:
        return json.dumps({"success": False, "error": str(exc)}, ensure_ascii=False)


class IncrementalTextIndex:
    """Content-hash index for local text files."""

    def __init__(self, db_path: Path | None = None):
        self.db_path = (
            Path(db_path)
            if db_path is not None
            else get_hermes_home() / "context" / "text_index.db"
        )
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=5)
        conn.execute("PRAGMA journal_mode=WAL")
        self._chmod_db_files()
        return conn

    def _chmod_db_files(self) -> None:
        db_files = (
            self.db_path,
            self.db_path.with_name(f"{self.db_path.name}-wal"),
            self.db_path.with_name(f"{self.db_path.name}-shm"),
        )
        for path in db_files:
            try:
                if path.exists():
                    os.chmod(path, 0o600)
            except OSError:
                pass

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS documents (
                    path TEXT PRIMARY KEY,
                    sha256 TEXT NOT NULL,
                    size INTEGER NOT NULL,
                    mtime_ns INTEGER NOT NULL,
                    content TEXT NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_documents_sha256 "
                "ON documents(sha256)"
            )
        self._chmod_db_files()

    def update_file(self, path: Path | str) -> bool:
        path = Path(path).resolve()
        stat = path.stat()
        content = path.read_text(encoding="utf-8")
        digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT sha256 FROM documents WHERE path=?",
                (str(path),),
            ).fetchone()
            if existing and existing[0] == digest:
                return False
            conn.execute(
                """
                INSERT INTO documents
                    (path, sha256, size, mtime_ns, content, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(path) DO UPDATE SET
                    sha256=excluded.sha256,
                    size=excluded.size,
                    mtime_ns=excluded.mtime_ns,
                    content=excluded.content,
                    updated_at=excluded.updated_at
                """,
                (str(path), digest, stat.st_size, stat.st_mtime_ns, content, time.time()),
            )
        return True

    def search(self, query: str, limit: int = 10) -> list[IndexResult]:
        safe_limit = max(1, int(limit))
        like = f"%{query}%"
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT path, content
                FROM documents
                WHERE content LIKE ?
                ORDER BY updated_at DESC
                LIMIT ?
                """,
                (like, safe_limit),
            ).fetchall()
        return [
            IndexResult(Path(path), self._snippet(content, query))
            for path, content in rows
        ]

    @staticmethod
    def _snippet(content: str, query: str, radius: int = 80) -> str:
        pos = content.lower().find(query.lower())
        if pos < 0:
            return content[: radius * 2]
        start = max(0, pos - radius)
        end = min(len(content), pos + len(query) + radius)
        return content[start:end]


_CONTEXT_ARTIFACT_SEARCH_SCHEMA = {
    "description": (
        "Search locally persisted large tool-output artifacts by preview, "
        "tool name, tool call id, or session id."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "Search query."},
            "limit": {
                "type": "integer",
                "description": "Maximum number of results.",
                "default": 10,
            },
        },
        "required": ["query"],
    },
}

_CONTEXT_ARTIFACT_READ_SCHEMA = {
    "description": (
        "Read a locally persisted large tool-output artifact by artifact id "
        "with line-number pagination."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "artifact_id": {
                "type": "string",
                "description": (
                    "Artifact SHA-256 id returned by context_artifact_search "
                    "or a persisted-output block."
                ),
            },
            "offset": {
                "type": "integer",
                "description": "1-indexed starting line.",
                "default": 1,
            },
            "limit": {
                "type": "integer",
                "description": "Maximum lines to read.",
                "default": 500,
            },
        },
        "required": ["artifact_id"],
    },
}

registry.register(
    name="context_artifact_search",
    toolset="file",
    schema=_CONTEXT_ARTIFACT_SEARCH_SCHEMA,
    handler=lambda args, **kw: context_artifact_search(
        query=args.get("query", ""),
        limit=args.get("limit", 10),
    ),
    check_fn=lambda: True,
    description="Search persisted large tool-output artifacts",
)

registry.register(
    name="context_artifact_read",
    toolset="file",
    schema=_CONTEXT_ARTIFACT_READ_SCHEMA,
    handler=lambda args, **kw: context_artifact_read(
        artifact_id=args.get("artifact_id", ""),
        offset=args.get("offset", 1),
        limit=args.get("limit", 500),
    ),
    check_fn=lambda: True,
    description="Read persisted large tool-output artifacts",
)


__all__ = [
    "ArtifactRecord",
    "ContextArtifactStore",
    "IncrementalTextIndex",
    "IndexResult",
    "context_artifact_read",
    "context_artifact_search",
    "store_tool_artifact",
]
