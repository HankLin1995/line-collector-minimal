"""LINE webhook verification, storage, and media downloads."""

import base64
import asyncio
import hashlib
import hmac
import logging
import mimetypes
import uuid
from pathlib import Path

import httpx

from app.config import settings
from app.database import get_connection

logger = logging.getLogger(__name__)
MEDIA_TYPES = {"image", "video", "file"}
MESSAGE_TYPES = MEDIA_TYPES | {"text"}
CONTENT_URL = "https://api-data.line.me/v2/bot/message/{message_id}/content"


def verify_signature(body: bytes, signature: str) -> bool:
    expected = base64.b64encode(
        hmac.new(settings.line_channel_secret.encode("utf-8"), body, hashlib.sha256).digest()
    ).decode("ascii")
    return hmac.compare_digest(expected, signature)


def save_webhook_messages(events: list[object]) -> list[str]:
    """Store supported group messages; return media IDs needing a download."""
    media_ids: list[str] = []
    with get_connection() as connection:
        for event in events:
            if not isinstance(event, dict) or event.get("type") != "message":
                continue
            source = event.get("source")
            message = event.get("message")
            if not isinstance(source, dict) or not isinstance(message, dict):
                logger.warning("Skipping malformed LINE message event")
                continue
            if source.get("type") != "group" or not isinstance(source.get("groupId"), str):
                continue
            message_type = message.get("type")
            message_id = message.get("id")
            timestamp = event.get("timestamp")
            if (
                message_type not in MESSAGE_TYPES
                or not isinstance(message_id, str)
                or not message_id
                or not isinstance(timestamp, int)
            ):
                logger.warning("Skipping unsupported or malformed LINE message")
                continue
            if message_type == "text" and not isinstance(message.get("text"), str):
                logger.warning("Skipping LINE text message without text")
                continue

            file_name = message.get("fileName") if message_type == "file" else None
            if not isinstance(file_name, str):
                file_name = None
            user_id = source.get("userId")
            if not isinstance(user_id, str):
                user_id = None
            connection.execute(
                """INSERT OR IGNORE INTO messages
                (line_message_id, group_id, user_id, message_type, text_content,
                 file_name, file_size, line_timestamp)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    message_id,
                    source["groupId"],
                    user_id,
                    message_type,
                    message.get("text") if message_type == "text" else None,
                    file_name,
                    message.get("fileSize") if isinstance(message.get("fileSize"), int) else None,
                    timestamp,
                ),
            )
            if message_type in MEDIA_TYPES:
                row = connection.execute(
                    "SELECT file_path FROM messages WHERE line_message_id = ?", (message_id,)
                ).fetchone()
                available = row and row["file_path"] and (settings.upload_dir / row["file_path"]).is_file()
                if row and not available and message_id not in media_ids:
                    media_ids.append(message_id)
            logger.info("Stored LINE %s message %s", message_type, message_id)
    return media_ids


async def download_media(message_id: str) -> None:
    if not settings.line_channel_access_token:
        logger.error("Cannot download LINE media %s: access token is not configured", message_id)
        return

    with get_connection() as connection:
        row = connection.execute(
            "SELECT file_name, file_path, message_type FROM messages WHERE line_message_id = ?",
            (message_id,),
        ).fetchone()
    if row is None or (row["file_path"] and (settings.upload_dir / row["file_path"]).is_file()):
        return

    # The LINE message ID becomes a digest so no user-controlled path is used.
    file_stem = hashlib.sha256(message_id.encode("utf-8")).hexdigest()
    temporary_path = settings.upload_dir / f"{file_stem}.{uuid.uuid4().hex}.part"
    settings.upload_dir.mkdir(parents=True, exist_ok=True)
    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            for attempt in range(5):
                async with client.stream(
                    "GET",
                    CONTENT_URL.format(message_id=message_id),
                    headers={"Authorization": f"Bearer {settings.line_channel_access_token}"},
                ) as response:
                    if response.status_code == 202:
                        ready = False
                    else:
                        response.raise_for_status()
                        if response.status_code != 200:
                            logger.error("Unexpected LINE media status %s for %s", response.status_code, message_id)
                            return
                        ready = True
                        mime_type = response.headers.get("content-type", "application/octet-stream").split(";", 1)[0]
                        extension = Path(row["file_name"] or "").suffix.lower()
                        if not extension or len(extension) > 12 or not extension[1:].isalnum():
                            extension = mimetypes.guess_extension(mime_type) or ""
                        file_name = f"{file_stem}{extension}"
                        content_hash = hashlib.sha256() if row["message_type"] == "image" else None
                        file_size = 0
                        with temporary_path.open("wb") as output:
                            async for chunk in response.aiter_bytes():
                                output.write(chunk)
                                if content_hash is not None:
                                    content_hash.update(chunk)
                                file_size += len(chunk)
                if ready:
                    break
                if attempt < 4:
                    await asyncio.sleep(2 * (attempt + 1))
            else:
                logger.error("LINE media %s was still being prepared after retries", message_id)
                return
        if content_hash is not None:
            digest = content_hash.hexdigest()
            file_name = f"images/{digest}{extension}"
        else:
            digest = None
        final_path = settings.upload_dir / file_name
        final_path.parent.mkdir(parents=True, exist_ok=True)
        reused = final_path.exists()
        if reused:
            temporary_path.unlink()
        else:
            temporary_path.replace(final_path)
        with get_connection() as connection:
            connection.execute(
                """UPDATE messages SET file_path = ?, mime_type = ?, file_size = ?,
                content_sha256 = ?
                WHERE line_message_id = ?""",
                (file_name, mime_type, file_size, digest, message_id),
            )
        logger.info("Saved LINE media %s (%s bytes, reused=%s)", message_id, file_size, reused)
    except (httpx.HTTPError, OSError) as exc:
        temporary_path.unlink(missing_ok=True)
        logger.exception("Failed to download LINE media %s: %s", message_id, exc)

