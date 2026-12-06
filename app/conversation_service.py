"""Read-only conversation queries; the frontend never opens SQLite."""

import hashlib
from pathlib import Path
from uuid import uuid4

from PIL import Image, ImageOps, UnidentifiedImageError

from app.config import settings
from app.database import get_connection
from app.schemas import ConversationGroup, ConversationMessage


def _stored_media(file_path: str | None) -> Path | None:
    if not file_path:
        return None
    root = settings.upload_dir.resolve()
    path = (root / file_path).resolve()
    return path if path.is_relative_to(root) and path.is_file() else None


def list_conversations() -> list[ConversationGroup]:
    with get_connection() as connection:
        rows = connection.execute(
            """SELECT m.group_id, COUNT(*) AS message_count,
                      MAX(m.line_timestamp) AS last_timestamp,
                      COALESCE(n.custom_name, n.line_name, m.group_id) AS display_name,
                      (SELECT CASE latest.message_type
                          WHEN 'text' THEN SUBSTR(latest.text_content, 1, 80)
                          WHEN 'image' THEN '照片'
                          WHEN 'video' THEN '影片'
                          ELSE COALESCE(latest.file_name, '檔案')
                       END
                       FROM messages AS latest
                       WHERE latest.group_id = m.group_id
                       ORDER BY latest.line_timestamp DESC, latest.id DESC
                       LIMIT 1) AS last_preview
               FROM messages AS m
               LEFT JOIN names AS n ON n.kind = 'group' AND n.line_id = m.group_id
               GROUP BY m.group_id
               ORDER BY last_timestamp DESC, m.group_id"""
        ).fetchall()
    return [
        ConversationGroup(
            id=row["group_id"],
            display_name=row["display_name"],
            message_count=row["message_count"],
            last_timestamp=row["last_timestamp"],
            last_preview=row["last_preview"] or "",
        )
        for row in rows
    ]


def _message_rows(rows) -> list[ConversationMessage]:
    return [
        ConversationMessage(
            id=row["id"],
            user_id=row["user_id"],
            sender_name=row["sender_name"],
            message_type=row["message_type"],
            text_content=row["text_content"],
            file_name=row["file_name"],
            file_size=row["file_size"],
            line_timestamp=row["line_timestamp"],
            has_media=_stored_media(row["file_path"]) is not None,
        )
        for row in rows
    ]


def list_messages(group_id: str, limit: int, offset: int) -> list[ConversationMessage]:
    with get_connection() as connection:
        rows = connection.execute(
            """SELECT m.id, m.user_id, m.message_type, m.text_content,
                      m.file_name, m.file_size, m.file_path, m.line_timestamp,
                      COALESCE(n.custom_name, n.line_name, m.user_id, '未知使用者') AS sender_name
               FROM messages AS m
               LEFT JOIN names AS n ON n.kind = 'user' AND n.line_id = m.user_id
               WHERE m.group_id = ?
               ORDER BY m.line_timestamp DESC, m.id DESC
               LIMIT ? OFFSET ?""",
            (group_id, limit, offset),
        ).fetchall()
    return _message_rows(rows)


def list_photos(group_id: str, limit: int, offset: int) -> list[ConversationMessage]:
    with get_connection() as connection:
        rows = connection.execute(
            """SELECT m.id, m.user_id, m.message_type, m.text_content,
                      m.file_name, m.file_size, m.file_path, m.line_timestamp,
                      COALESCE(n.custom_name, n.line_name, m.user_id, '未知使用者') AS sender_name
               FROM messages AS m
               LEFT JOIN names AS n ON n.kind = 'user' AND n.line_id = m.user_id
               WHERE m.group_id = ? AND m.message_type = 'image'
               ORDER BY m.line_timestamp DESC, m.id DESC
               LIMIT ? OFFSET ?""",
            (group_id, limit, offset),
        ).fetchall()
    return _message_rows(rows)


def list_files(group_id: str, limit: int, offset: int) -> list[ConversationMessage]:
    with get_connection() as connection:
        rows = connection.execute(
            """SELECT m.id, m.user_id, m.message_type, m.text_content,
                      m.file_name, m.file_size, m.file_path, m.line_timestamp,
                      COALESCE(n.custom_name, n.line_name, m.user_id, '未知使用者') AS sender_name
               FROM messages AS m
               LEFT JOIN names AS n ON n.kind = 'user' AND n.line_id = m.user_id
               WHERE m.group_id = ? AND m.message_type = 'file'
               ORDER BY m.line_timestamp DESC, m.id DESC
               LIMIT ? OFFSET ?""",
            (group_id, limit, offset),
        ).fetchall()
    return _message_rows(rows)


def search_messages(group_id: str, query: str, limit: int = 50) -> list[ConversationMessage]:
    escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    with get_connection() as connection:
        rows = connection.execute(
            """SELECT m.id, m.user_id, m.message_type, m.text_content,
                      m.file_name, m.file_size, m.file_path, m.line_timestamp,
                      COALESCE(n.custom_name, n.line_name, m.user_id, '未知使用者') AS sender_name
               FROM messages AS m
               LEFT JOIN names AS n ON n.kind = 'user' AND n.line_id = m.user_id
               WHERE m.group_id = ? AND m.message_type = 'text'
                 AND m.text_content LIKE ? ESCAPE '\\'
               ORDER BY m.line_timestamp DESC, m.id DESC
               LIMIT ?""",
            (group_id, f"%{escaped}%", limit),
        ).fetchall()
    return _message_rows(rows)


def media_file(message_id: int) -> tuple[Path, str, str | None, str] | None:
    with get_connection() as connection:
        row = connection.execute(
            "SELECT message_type, file_path, mime_type, file_name "
            "FROM messages WHERE id = ?",
            (message_id,),
        ).fetchone()
    if row is None or row["message_type"] == "text":
        return None
    path = _stored_media(row["file_path"])
    if path is None:
        return None
    return path, row["mime_type"] or "application/octet-stream", row["file_name"], row["message_type"]


def photo_thumbnail(message_id: int) -> Path | None:
    media = media_file(message_id)
    if media is None or media[3] != "image":
        return None
    path = media[0]
    root = settings.upload_dir.resolve()
    relative = path.relative_to(root).as_posix()
    digest = hashlib.sha256(relative.encode("utf-8")).hexdigest()
    thumbnail = root / "thumbnails" / f"{digest}.jpg"
    if thumbnail.is_file() and thumbnail.stat().st_mtime_ns >= path.stat().st_mtime_ns:
        return thumbnail
    thumbnail.parent.mkdir(parents=True, exist_ok=True)
    temporary = thumbnail.with_name(f"{digest}.{uuid4().hex}.part")
    try:
        with Image.open(path) as source:
            source = ImageOps.exif_transpose(source)
            source.thumbnail((400, 400))
            source.convert("RGB").save(temporary, format="JPEG", quality=82)
        temporary.replace(thumbnail)
    except (OSError, UnidentifiedImageError):
        temporary.unlink(missing_ok=True)
        return None
    return thumbnail
