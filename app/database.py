import sqlite3
from pathlib import Path

from app.config import settings


def get_connection() -> sqlite3.Connection:
    connection = sqlite3.connect(settings.database_path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def initialize_database() -> None:
    settings.database_path.parent.mkdir(parents=True, exist_ok=True)
    schema_path = Path(__file__).with_name("schema.sql")

    with get_connection() as connection:
        connection.executescript(schema_path.read_text(encoding="utf-8"))
        columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(messages)")
        }
        if "content_sha256" not in columns:
            connection.execute("ALTER TABLE messages ADD COLUMN content_sha256 TEXT")
        annotation_columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(photo_annotations)")
        }
        if "human_tags_override" not in annotation_columns:
            connection.execute(
                "ALTER TABLE photo_annotations ADD COLUMN human_tags_override INTEGER NOT NULL DEFAULT 0"
            )
            connection.execute("UPDATE photo_annotations SET human_tags_override = 1")
        for name, sql_type in (
            ("ai_tags_json", "TEXT NOT NULL DEFAULT '[]'"),
            ("ai_status", "TEXT NOT NULL DEFAULT 'pending'"),
            ("ai_model", "TEXT"),
            ("ai_error", "TEXT"),
            ("ai_updated_at", "TEXT"),
        ):
            if name not in annotation_columns:
                connection.execute(f"ALTER TABLE photo_annotations ADD COLUMN {name} {sql_type}")
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_messages_content_sha256 "
            "ON messages (content_sha256)"
        )
        connection.execute(
            "INSERT OR IGNORE INTO names (kind, line_id) "
            "SELECT 'group', group_id FROM messages"
        )
        connection.execute(
            "INSERT OR IGNORE INTO names (kind, line_id) "
            "SELECT 'user', user_id FROM messages WHERE user_id IS NOT NULL"
        )

