"""Read-only conversation queries; the frontend never opens SQLite."""

import hashlib
import json
import logging
from pathlib import Path
from uuid import uuid4

from PIL import Image, ImageOps, UnidentifiedImageError

from app.config import settings
from app.database import get_connection
from app.schemas import ConversationGroup, ConversationMessage, PhotoAnnotationUpdate

logger = logging.getLogger(__name__)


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
            is_archived=bool(row["is_archived"]) if "is_archived" in row.keys() else False,
            tags=json.loads(row["tags_json"]) if "tags_json" in row.keys() and row["tags_json"] else [],
            note=row["note"] if "note" in row.keys() and row["note"] else "",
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
                      a.message_id IS NOT NULL AS is_archived,
                      COALESCE(n.custom_name, n.line_name, m.user_id, '未知使用者') AS sender_name
               FROM messages AS m
               LEFT JOIN names AS n ON n.kind = 'user' AND n.line_id = m.user_id
               LEFT JOIN approved_photos AS a ON a.message_id = m.id
               WHERE m.group_id = ? AND m.message_type = 'image'
               ORDER BY m.line_timestamp DESC, m.id DESC
               LIMIT ? OFFSET ?""",
            (group_id, limit, offset),
        ).fetchall()
    return _message_rows(rows)


def list_approved_photos(group_id: str, limit: int, offset: int) -> list[ConversationMessage]:
    with get_connection() as connection:
        rows = connection.execute(
            """SELECT m.id, m.user_id, m.message_type, m.text_content,
                      m.file_name, m.file_size, m.file_path, m.line_timestamp,
                      1 AS is_archived,
                      COALESCE(p.tags_json, '[]') AS tags_json,
                      COALESCE(p.note, '') AS note,
                      COALESCE(n.custom_name, n.line_name, m.user_id, '未知使用者') AS sender_name
               FROM approved_photos AS a
               JOIN messages AS m ON m.id = a.message_id
               LEFT JOIN photo_annotations AS p ON p.message_id = m.id
               LEFT JOIN names AS n ON n.kind = 'user' AND n.line_id = m.user_id
               WHERE m.group_id = ? AND m.message_type = 'image'
               ORDER BY m.line_timestamp DESC, m.id DESC
               LIMIT ? OFFSET ?""",
            (group_id, limit, offset),
        ).fetchall()
    return _message_rows(rows)


def update_photo_archive(group_id: str, message_ids: list[int], archived: bool) -> int:
    placeholders = ",".join("?" for _ in message_ids)
    with get_connection() as connection:
        rows = connection.execute(
            f"SELECT id, file_path FROM messages WHERE group_id = ? AND message_type = 'image' "
            f"AND id IN ({placeholders})",
            (group_id, *message_ids),
        ).fetchall()
        if len(rows) != len(message_ids):
            raise ValueError("Some photos do not belong to this group or do not exist")
        if archived and any(_stored_media(row["file_path"]) is None for row in rows):
            raise ValueError("Some photo files are unavailable")
        changed = 0
        for message_id in message_ids:
            if archived:
                cursor = connection.execute(
                    "INSERT OR IGNORE INTO approved_photos (message_id) VALUES (?)", (message_id,)
                )
            else:
                cursor = connection.execute(
                    "DELETE FROM approved_photos WHERE message_id = ?", (message_id,)
                )
            changed += cursor.rowcount
    logger.info("%s %s construction photos in group %s", "Archived" if archived else "Removed", changed, group_id)
    return changed


def update_photo_annotation(group_id: str, message_id: int, body: PhotoAnnotationUpdate) -> None:
    with get_connection() as connection:
        approved = connection.execute(
            """SELECT 1 FROM approved_photos AS a
               JOIN messages AS m ON m.id = a.message_id
               WHERE m.id = ? AND m.group_id = ? AND m.message_type = 'image'""",
            (message_id, group_id),
        ).fetchone()
        if approved is None:
            raise ValueError("Photo is not archived in this group")
        connection.execute(
            """INSERT INTO photo_annotations (message_id, tags_json, note)
               VALUES (?, ?, ?)
               ON CONFLICT(message_id) DO UPDATE SET
                 tags_json = excluded.tags_json,
                 note = excluded.note,
                 updated_at = CURRENT_TIMESTAMP""",
            (message_id, json.dumps(body.tags, ensure_ascii=False), body.note),
        )
    logger.info("Updated annotation for construction photo %s in group %s", message_id, group_id)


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
