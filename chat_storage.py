import json
import os
import sqlite3
import time
import uuid
from pathlib import Path
from typing import List, Optional

DB_FILE = str((Path(__file__).resolve().parent / "chat_app.db").resolve())
LEGACY_SESSION_FILE = "sessions.json"


def get_connection():
    last_error = None
    for _ in range(5):
        try:
            conn = sqlite3.connect(DB_FILE, timeout=10)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("PRAGMA busy_timeout = 5000")
            return conn
        except sqlite3.OperationalError as exc:
            last_error = exc
            time.sleep(0.2)
    if last_error is not None:
        raise last_error
    conn = sqlite3.connect(DB_FILE, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def get_message_columns(conn):
    return [row["name"] for row in conn.execute("PRAGMA table_info(messages)").fetchall()]


def init_db():
    try:
        with get_connection() as conn:
            conn.execute("PRAGMA busy_timeout = 5000")
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    mode TEXT NOT NULL DEFAULT 'training',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    source_refs TEXT NOT NULL DEFAULT '[]',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY(session_id) REFERENCES sessions(id) ON DELETE CASCADE
                )
                """
            )
            ensure_source_refs_column(conn)
            conn.commit()
    except sqlite3.OperationalError:
        # Keep the app usable if the database is briefly locked or being upgraded.
        pass

    migrate_legacy_sessions()


def ensure_source_refs_column(conn):
    columns = get_message_columns(conn)
    if "source_refs" in columns:
        return

    try:
        conn.execute("ALTER TABLE messages ADD COLUMN source_refs TEXT NOT NULL DEFAULT '[]'")
    except sqlite3.OperationalError as exc:
        if "duplicate column" in str(exc).lower():
            return
        raise


def migrate_legacy_sessions():
    if not os.path.exists(LEGACY_SESSION_FILE):
        return

    try:
        with get_connection() as conn:
            existing = conn.execute("SELECT COUNT(*) AS count FROM sessions").fetchone()["count"]
            if existing:
                return
    except sqlite3.OperationalError:
        return

    try:
        with open(LEGACY_SESSION_FILE, "r", encoding="utf-8") as handle:
            legacy_sessions = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return

    if not isinstance(legacy_sessions, list):
        return

    for legacy in legacy_sessions:
        session = create_session(
            title=legacy.get("title", "Imported Chat"),
            mode="training",
            session_id=legacy.get("id") or str(uuid.uuid4()),
        )
        for message in legacy.get("messages", []):
            role = message.get("role", "user")
            mapped_role = "assistant" if role in {"ai", "assistant"} else "user"
            add_message(session["id"], mapped_role, message.get("content", ""))


def list_sessions() -> List[dict]:
    try:
        with get_connection() as conn:
            session_rows = conn.execute(
                """
                SELECT id, title, mode, created_at, updated_at
                FROM sessions
                ORDER BY updated_at DESC, created_at DESC
                """
            ).fetchall()

            sessions = []
            message_columns = get_message_columns(conn)
            refs_select = "source_refs AS source_refs_json," if "source_refs" in message_columns else "'[]' AS source_refs_json,"
            for row in session_rows:
                messages = conn.execute(
                    f"""
                    SELECT role, content, {refs_select} created_at
                    FROM messages
                    WHERE session_id = ?
                    ORDER BY id ASC
                    """,
                    (row["id"],),
                ).fetchall()
                sessions.append(
                    {
                        "id": row["id"],
                        "title": row["title"],
                        "mode": row["mode"],
                        "created_at": row["created_at"],
                        "updated_at": row["updated_at"],
                        "messages": [normalize_message_row(dict(message)) for message in messages],
                    }
                )
            return sessions
    except sqlite3.OperationalError:
        return []


def create_session(title="New Chat", mode="training", session_id: Optional[str] = None) -> dict:
    session_id = session_id or str(uuid.uuid4())
    try:
        with get_connection() as conn:
            conn.execute(
                """
                INSERT INTO sessions (id, title, mode)
                VALUES (?, ?, ?)
                """,
                (session_id, title, mode),
            )
            conn.commit()
    except sqlite3.OperationalError:
        return {
            "id": session_id,
            "title": title,
            "mode": mode,
            "created_at": None,
            "updated_at": None,
            "messages": [],
        }

    session = get_session(session_id)
    if session is not None:
        return session
    return {
        "id": session_id,
        "title": title,
        "mode": mode,
        "created_at": None,
        "updated_at": None,
        "messages": [],
    }


def get_session(session_id: str) -> Optional[dict]:
    try:
        with get_connection() as conn:
            message_columns = get_message_columns(conn)
            refs_select = "source_refs AS source_refs_json," if "source_refs" in message_columns else "'[]' AS source_refs_json,"
            row = conn.execute(
                """
                SELECT id, title, mode, created_at, updated_at
                FROM sessions
                WHERE id = ?
                """,
                (session_id,),
            ).fetchone()
            if row is None:
                return None

            messages = conn.execute(
                f"""
                SELECT role, content, {refs_select} created_at
                FROM messages
                WHERE session_id = ?
                ORDER BY id ASC
                """,
                (session_id,),
            ).fetchall()
            return {
                "id": row["id"],
                "title": row["title"],
                "mode": row["mode"],
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
                "messages": [normalize_message_row(dict(message)) for message in messages],
            }
    except sqlite3.OperationalError:
        return None


def normalize_message_row(message: dict) -> dict:
    raw_references = message.get("source_refs_json", message.get("references", "[]"))
    if isinstance(raw_references, str):
        try:
            message["references"] = json.loads(raw_references)
        except json.JSONDecodeError:
            message["references"] = []
    elif raw_references is None:
        message["references"] = []
    message.pop("source_refs_json", None)
    return message


def add_message(session_id: str, role: str, content: str, references=None):
    references_json = json.dumps(references or [], ensure_ascii=False)
    with get_connection() as conn:
        message_columns = get_message_columns(conn)
        if "source_refs" in message_columns:
            conn.execute(
                """
                INSERT INTO messages (session_id, role, content, source_refs)
                VALUES (?, ?, ?, ?)
                """,
                (session_id, role, content, references_json),
            )
        else:
            conn.execute(
                """
                INSERT INTO messages (session_id, role, content)
                VALUES (?, ?, ?)
                """,
                (session_id, role, content),
            )
        conn.execute(
            """
            UPDATE sessions
            SET updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (session_id,),
        )
        conn.commit()


def update_session_title(session_id: str, title: str):
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE sessions
            SET title = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (title, session_id),
        )
        conn.commit()


def update_session_mode(session_id: str, mode: str):
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE sessions
            SET mode = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (mode, session_id),
        )
        conn.commit()


def clear_session_messages(session_id: str):
    with get_connection() as conn:
        conn.execute("DELETE FROM messages WHERE session_id = ?", (session_id,))
        conn.execute(
            """
            UPDATE sessions
            SET title = 'New Chat', updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (session_id,),
        )
        conn.commit()


def delete_session(session_id: str):
    with get_connection() as conn:
        conn.execute("DELETE FROM messages WHERE session_id = ?", (session_id,))
        conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
        conn.commit()
