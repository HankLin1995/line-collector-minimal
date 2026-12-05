"""API for group and user display names."""

from fastapi import APIRouter, HTTPException

from app.config import settings
from app.name_service import (
    get_name,
    list_names,
    recent_group_for_user,
    refresh_line_name,
    set_custom_name,
)
from app.schemas import NameResponse, NameUpdate

router = APIRouter(prefix="/api", tags=["Names"])


@router.get("/groups", response_model=list[NameResponse])
def groups() -> list[NameResponse]:
    return list_names("group")


@router.get("/users", response_model=list[NameResponse])
def users() -> list[NameResponse]:
    return list_names("user")


def _set_name(kind: str, line_id: str, body: NameUpdate) -> NameResponse:
    result = set_custom_name(kind, line_id, body.custom_name)
    if result is None:
        raise HTTPException(status_code=404, detail="ID not found")
    return result


@router.patch("/groups/{group_id}", response_model=NameResponse)
def rename_group(group_id: str, body: NameUpdate) -> NameResponse:
    return _set_name("group", group_id, body)


@router.patch("/users/{user_id}", response_model=NameResponse)
def rename_user(user_id: str, body: NameUpdate) -> NameResponse:
    return _set_name("user", user_id, body)


async def _refresh(kind: str, line_id: str, group_id: str | None = None) -> NameResponse:
    if get_name(kind, line_id) is None:
        raise HTTPException(status_code=404, detail="ID not found")
    if not settings.line_channel_access_token:
        raise HTTPException(status_code=503, detail="LINE access token is not configured")
    if kind == "user" and not group_id:
        raise HTTPException(status_code=409, detail="No group message from this user yet")
    if not await refresh_line_name(kind, line_id, group_id):
        raise HTTPException(status_code=502, detail="Could not fetch name from LINE")
    return get_name(kind, line_id)


@router.post("/groups/{group_id}/refresh", response_model=NameResponse)
async def refresh_group(group_id: str) -> NameResponse:
    return await _refresh("group", group_id)


@router.post("/users/{user_id}/refresh", response_model=NameResponse)
async def refresh_user(user_id: str) -> NameResponse:
    return await _refresh("user", user_id, recent_group_for_user(user_id))
