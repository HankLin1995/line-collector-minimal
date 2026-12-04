"""Group and user labels, with LINE names kept separate from custom names."""

import logging
from urllib.parse import quote

import httpx

from app.config import settings
from app.database import get_connection
from app.schemas import NameResponse

logger = logging.getLogger(__name__)


def _to_response(row) -> NameResponse:
    return NameResponse(
        id=row["line_id"],
        line_name=row["line_name"],
        custom_name=row["custom_name"],
        display_name=row["custom_name"] or row["line_name"] or row["line_id"],
    )


def list_names(kind: str) -> list[NameResponse]:
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT * FROM names WHERE kind = ? "
            "ORDER BY COALESCE(custom_name, line_name, line_id) COLLATE NOCASE",
            (kind,),
        ).fetchall()
    return [_to_response(row) for row in rows]


def get_name(kind: str, line_id: str) -> NameResponse | None:
    with get_connection() as connection:
        row = connection.execute(
            "SELECT * FROM names WHERE kind = ? AND line_id = ?", (kind, line_id)
        ).fetchone()
    return _to_response(row) if row else None


def set_custom_name(kind: str, line_id: str, name: str | None) -> NameResponse | None:
    with get_connection() as connection:
        cursor = connection.execute(
            "UPDATE names SET custom_name = ?, updated_at = CURRENT_TIMESTAMP "
            "WHERE kind = ? AND line_id = ?",
            (name, kind, line_id),
        )
        if cursor.rowcount == 0:
            return None
        row = connection.execute(
            "SELECT * FROM names WHERE kind = ? AND line_id = ?", (kind, line_id)
        ).fetchone()
    logger.info("Updated custom %s name for %s", kind, line_id)
    return _to_response(row)


def discover_names(events: list[object]) -> tuple[set[str], set[tuple[str, str]]]:
    """Register observed IDs and return missing LINE names to fetch."""
    groups: set[str] = set()
    users: set[tuple[str, str]] = set()
    with get_connection() as connection:
        for event in events:
            if not isinstance(event, dict):
                continue
            source = event.get("source")
            if not isinstance(source, dict) or source.get("type") != "group":
                continue
            group_id = source.get("groupId")
            if not isinstance(group_id, str) or not group_id:
                continue
            connection.execute(
                "INSERT OR IGNORE INTO names (kind, line_id) VALUES ('group', ?)",
                (group_id,),
            )
            group_row = connection.execute(
                "SELECT line_name FROM names WHERE kind = 'group' AND line_id = ?",
                (group_id,),
            ).fetchone()
            if group_row and not group_row["line_name"]:
                groups.add(group_id)

            user_id = source.get("userId")
            if not isinstance(user_id, str) or not user_id:
                continue
            connection.execute(
                "INSERT OR IGNORE INTO names (kind, line_id) VALUES ('user', ?)",
                (user_id,),
            )
            user_row = connection.execute(
                "SELECT line_name FROM names WHERE kind = 'user' AND line_id = ?",
                (user_id,),
            ).fetchone()
            if user_row and not user_row["line_name"]:
                users.add((group_id, user_id))
    return groups, users


async def refresh_line_name(kind: str, line_id: str, group_id: str | None = None) -> bool:
    if not settings.line_channel_access_token:
        logger.error("Cannot fetch LINE %s name: access token is not configured", kind)
        return False
    if kind == "group":
        path = f"/v2/bot/group/{quote(line_id, safe='')}/summary"
        name_field = "groupName"
    else:
        if not group_id:
            logger.warning("No group known for LINE user %s", line_id)
            return False
        path = f"/v2/bot/group/{quote(group_id, safe='')}/member/{quote(line_id, safe='')}"
        name_field = "displayName"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.get(
                f"https://api.line.me{path}",
                headers={"Authorization": f"Bearer {settings.line_channel_access_token}"},
            )
            response.raise_for_status()
            value = response.json().get(name_field)
        if not isinstance(value, str) or not value.strip():
            logger.warning("LINE returned no %s name for %s", kind, line_id)
            return False
        with get_connection() as connection:
            connection.execute(
                "UPDATE names SET line_name = ?, updated_at = CURRENT_TIMESTAMP "
                "WHERE kind = ? AND line_id = ?",
                (value, kind, line_id),
            )
        logger.info("Fetched LINE %s name for %s", kind, line_id)
        return True
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("Failed to fetch LINE %s name for %s: %s", kind, line_id, exc)
        return False


def recent_group_for_user(user_id: str) -> str | None:
    with get_connection() as connection:
        row = connection.execute(
            "SELECT group_id FROM messages WHERE user_id = ? "
            "ORDER BY line_timestamp DESC LIMIT 1",
            (user_id,),
        ).fetchone()
    return row["group_id"] if row else None
