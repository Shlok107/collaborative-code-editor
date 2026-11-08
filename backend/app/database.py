"""Small SQLite persistence layer using only the Python standard library."""

from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator
from uuid import uuid4


def database_path() -> Path:
    return Path(os.getenv("DATABASE_PATH", "./data/collab.sqlite3")).resolve()


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    path = database_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=5)
    db.row_factory = sqlite3.Row
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def initialize() -> None:
    with connect() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS rooms (
            id TEXT PRIMARY KEY, created_at TEXT NOT NULL,
            code TEXT NOT NULL DEFAULT '', language TEXT NOT NULL DEFAULT 'python'
        );
        CREATE TABLE IF NOT EXISTS messages (
            id TEXT PRIMARY KEY, room_id TEXT NOT NULL, client_id TEXT NOT NULL,
            username TEXT NOT NULL, text TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS versions (
            id TEXT PRIMARY KEY, room_id TEXT NOT NULL, client_id TEXT NOT NULL,
            username TEXT NOT NULL, code TEXT NOT NULL, language TEXT NOT NULL,
            created_at TEXT NOT NULL, file_id TEXT
        );
        CREATE TABLE IF NOT EXISTS room_files (
            id TEXT PRIMARY KEY, room_id TEXT NOT NULL, filename TEXT NOT NULL,
            language TEXT NOT NULL, contents TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
            UNIQUE(room_id, filename)
        );
        CREATE INDEX IF NOT EXISTS messages_room_time ON messages(room_id, created_at);
        CREATE INDEX IF NOT EXISTS versions_room_time ON versions(room_id, created_at);
        CREATE INDEX IF NOT EXISTS files_room_name ON room_files(room_id, filename);
        CREATE UNIQUE INDEX IF NOT EXISTS files_room_filename_ci ON room_files(room_id, filename COLLATE NOCASE);
        """)
        version_columns = {row["name"] for row in db.execute("PRAGMA table_info(versions)")}
        if "file_id" not in version_columns:
            db.execute("ALTER TABLE versions ADD COLUMN file_id TEXT")
        # Preserve the legacy room document by exposing it as main.py. Existing
        # rooms migrate lazily once, without touching room or version records.
        rooms = db.execute("SELECT id, code, language FROM rooms").fetchall()
        for room in rooms:
            if db.execute("SELECT 1 FROM room_files WHERE room_id = ? LIMIT 1", (room["id"],)).fetchone():
                continue
            extension = {"cpp": ".cpp", "javascript": ".js", "typescript": ".ts", "java": ".java"}.get(room["language"], ".py")
            filename = "main" + extension
            db.execute("INSERT INTO room_files(id, room_id, filename, language, contents, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                       (uuid4().hex, room["id"], filename, room["language"], room["code"], _now(), _now()))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def create_room(room_id: str | None = None) -> dict[str, Any]:
    room_id = room_id or uuid4().hex[:8]
    with connect() as db:
        db.execute("INSERT INTO rooms(id, created_at) VALUES (?, ?)", (room_id, _now()))
        now = _now()
        db.execute("INSERT INTO room_files(id, room_id, filename, language, contents, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                   (uuid4().hex, room_id, "main.py", "python", "", now, now))
        row = db.execute("SELECT * FROM rooms WHERE id = ?", (room_id,)).fetchone()
    return dict(row)


def get_room(room_id: str) -> dict[str, Any] | None:
    with connect() as db:
        row = db.execute("SELECT * FROM rooms WHERE id = ?", (room_id,)).fetchone()
    return dict(row) if row else None


def save_document(room_id: str, code: str, language: str | None = None) -> None:
    with connect() as db:
        if language:
            db.execute("UPDATE rooms SET code = ?, language = ? WHERE id = ?", (code, language, room_id))
        else:
            db.execute("UPDATE rooms SET code = ? WHERE id = ?", (code, room_id))
        file = db.execute("SELECT id FROM room_files WHERE room_id = ? AND filename IN ('main.py', 'main.cpp', 'main.js', 'main.ts', 'main.java') ORDER BY created_at LIMIT 1", (room_id,)).fetchone()
        if file:
            extension = {"cpp": ".cpp", "javascript": ".js", "typescript": ".ts", "java": ".java"}.get(language or "python", ".py")
            filename = "main" + extension
            db.execute("UPDATE room_files SET filename = ?, language = ?, contents = ?, updated_at = ? WHERE id = ?",
                       (filename, language or "python", code, _now(), file["id"]))


def add_message(room_id: str, client_id: str, username: str, text: str) -> dict[str, str]:
    item = {"id": uuid4().hex, "roomId": room_id, "clientId": client_id,
            "username": username, "text": text, "createdAt": _now()}
    with connect() as db:
        db.execute("INSERT INTO messages VALUES (?, ?, ?, ?, ?, ?)", tuple(item.values()))
    return item


def list_messages(room_id: str, limit: int = 100) -> list[dict[str, str]]:
    with connect() as db:
        rows = db.execute("SELECT * FROM messages WHERE room_id = ? ORDER BY created_at DESC LIMIT ?", (room_id, limit)).fetchall()
    return [{"id": row["id"], "roomId": row["room_id"], "clientId": row["client_id"],
             "username": row["username"], "text": row["text"], "createdAt": row["created_at"]}
            for row in reversed(rows)]


def create_version(room_id: str, client_id: str, username: str, code: str, language: str) -> dict[str, str]:
    item = {"id": uuid4().hex, "roomId": room_id, "clientId": client_id, "username": username,
            "code": code, "language": language, "createdAt": _now()}
    with connect() as db:
        db.execute("INSERT INTO versions(id, room_id, client_id, username, code, language, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                   (item["id"], room_id, client_id, username, code, language, item["createdAt"]))
    return item


def list_versions(room_id: str, limit: int = 50) -> list[dict[str, str]]:
    with connect() as db:
        rows = db.execute("SELECT id, room_id, client_id, username, language, created_at FROM versions WHERE room_id = ? AND file_id IS NULL ORDER BY created_at DESC LIMIT ?", (room_id, limit)).fetchall()
    return [dict(row) for row in rows]


def get_version(room_id: str, version_id: str) -> dict[str, Any] | None:
    with connect() as db:
        row = db.execute("SELECT * FROM versions WHERE room_id = ? AND id = ?", (room_id, version_id)).fetchone()
    if not row:
        return None
    item = dict(row)
    if item.get("file_id") is None:
        item.pop("file_id", None)
    return item


def list_files(room_id: str) -> list[dict[str, str]]:
    with connect() as db:
        rows = db.execute("SELECT * FROM room_files WHERE room_id = ? ORDER BY filename COLLATE NOCASE", (room_id,)).fetchall()
    return [dict(row) for row in rows]


def get_file(room_id: str, file_id: str) -> dict[str, str] | None:
    with connect() as db:
        row = db.execute("SELECT * FROM room_files WHERE room_id = ? AND id = ?", (room_id, file_id)).fetchone()
    return dict(row) if row else None


def create_file(room_id: str, filename: str, language: str) -> dict[str, str]:
    now = _now()
    item = {"id": uuid4().hex, "room_id": room_id, "filename": filename, "language": language,
            "contents": "", "created_at": now, "updated_at": now}
    with connect() as db:
        db.execute("INSERT INTO room_files VALUES (?, ?, ?, ?, ?, ?, ?)", tuple(item.values()))
    return item


def rename_file(room_id: str, file_id: str, filename: str, language: str) -> dict[str, str] | None:
    with connect() as db:
        db.execute("UPDATE room_files SET filename = ?, language = ?, updated_at = ? WHERE room_id = ? AND id = ?",
                   (filename, language, _now(), room_id, file_id))
        row = db.execute("SELECT * FROM room_files WHERE room_id = ? AND id = ?", (room_id, file_id)).fetchone()
    return dict(row) if row else None


def update_file(room_id: str, file_id: str, contents: str, language: str | None = None) -> dict[str, str] | None:
    with connect() as db:
        if language:
            db.execute("UPDATE room_files SET contents = ?, language = ?, updated_at = ? WHERE room_id = ? AND id = ?",
                       (contents, language, _now(), room_id, file_id))
        else:
            db.execute("UPDATE room_files SET contents = ?, updated_at = ? WHERE room_id = ? AND id = ?",
                       (contents, _now(), room_id, file_id))
        row = db.execute("SELECT * FROM room_files WHERE room_id = ? AND id = ?", (room_id, file_id)).fetchone()
        if row and row["filename"].startswith("main."):
            db.execute("UPDATE rooms SET code = ?, language = ? WHERE id = ?",
                       (contents, language or row["language"], room_id))
    return dict(row) if row else None


def delete_file(room_id: str, file_id: str) -> bool:
    with connect() as db:
        db.execute("DELETE FROM versions WHERE room_id = ? AND file_id = ?", (room_id, file_id))
        cursor = db.execute("DELETE FROM room_files WHERE room_id = ? AND id = ?", (room_id, file_id))
    return cursor.rowcount > 0


def create_file_version(room_id: str, file_id: str, client_id: str, username: str) -> dict[str, str] | None:
    file = get_file(room_id, file_id)
    if not file:
        return None
    item = {"id": uuid4().hex, "room_id": room_id, "client_id": client_id, "username": username,
            "code": file["contents"], "language": file["language"], "created_at": _now(), "file_id": file_id}
    with connect() as db:
        db.execute("INSERT INTO versions(id, room_id, client_id, username, code, language, created_at, file_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", tuple(item.values()))
    return item


def list_file_versions(room_id: str, file_id: str, limit: int = 50) -> list[dict[str, str]]:
    with connect() as db:
        rows = db.execute("SELECT id, room_id, client_id, username, language, created_at, file_id FROM versions WHERE room_id = ? AND file_id = ? ORDER BY created_at DESC LIMIT ?",
                          (room_id, file_id, limit)).fetchall()
    return [dict(row) for row in rows]


def restore_file_version(room_id: str, file_id: str, version_id: str) -> dict[str, str] | None:
    with connect() as db:
        row = db.execute("SELECT code, language FROM versions WHERE room_id = ? AND file_id = ? AND id = ?",
                         (room_id, file_id, version_id)).fetchone()
        if not row:
            return None
        db.execute("UPDATE room_files SET contents = ?, language = ?, updated_at = ? WHERE room_id = ? AND id = ?",
                   (row["code"], row["language"], _now(), room_id, file_id))
        filename = db.execute("SELECT filename FROM room_files WHERE room_id = ? AND id = ?", (room_id, file_id)).fetchone()["filename"]
        if filename.startswith("main."):
            db.execute("UPDATE rooms SET code = ?, language = ? WHERE id = ?",
                       (row["code"], row["language"], room_id))
        return {"code": row["code"], "language": row["language"]}
