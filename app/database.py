import sqlite3
from pathlib import Path

from app.config import settings


def get_connection() -> sqlite3.Connection:
    connection = sqlite3.connect(settings.database_path)
    connection.row_factory = sqlite3.Row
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
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_messages_content_sha256 "
            "ON messages (content_sha256)"
        )

