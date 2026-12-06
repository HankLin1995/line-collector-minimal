"""Conversation history and media API."""

import hmac
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response
from fastapi.responses import FileResponse

from app.conversation_service import (
    list_agent_pending_photos, list_approved_photos, list_conversations, list_files,
    list_messages, list_photos, list_report_photos, media_file, photo_thumbnail,
    search_messages, update_agent_analysis, update_photo_annotation, update_photo_archive,
)
from app.config import settings
from app.schemas import (
    AgentAnalysisUpdate, AgentPhoto, ConversationGroup, ConversationMessage,
    PhotoAnnotationUpdate, PhotoArchiveResult, PhotoArchiveUpdate, ReportPhoto,
)

router = APIRouter(prefix="/api", tags=["Conversations"])


def require_agent_token(x_hermes_token: str | None = Header(default=None)) -> None:
    if not settings.hermes_agent_token:
        raise HTTPException(status_code=503, detail="Agent API is not configured")
    if not x_hermes_token or not hmac.compare_digest(x_hermes_token, settings.hermes_agent_token):
        raise HTTPException(status_code=401, detail="Invalid agent token")


@router.get("/conversations", response_model=list[ConversationGroup])
def conversations(response: Response) -> list[ConversationGroup]:
    response.headers["Cache-Control"] = "no-store"
    return list_conversations()


@router.get("/conversations/{group_id}/messages", response_model=list[ConversationMessage])
def messages(
    group_id: str,
    response: Response,
    limit: int = Query(default=30, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> list[ConversationMessage]:
    response.headers["Cache-Control"] = "no-store"
    return list_messages(group_id, limit, offset)


@router.get("/conversations/{group_id}/photos", response_model=list[ConversationMessage])
def photos(
    group_id: str,
    response: Response,
    limit: int = Query(default=60, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> list[ConversationMessage]:
    response.headers["Cache-Control"] = "no-store"
    return list_photos(group_id, limit, offset)


@router.get("/conversations/{group_id}/approved-photos", response_model=list[ConversationMessage])
def approved_photos(
    group_id: str,
    response: Response,
    limit: int = Query(default=60, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> list[ConversationMessage]:
    response.headers["Cache-Control"] = "no-store"
    return list_approved_photos(group_id, limit, offset)


@router.patch("/conversations/{group_id}/photo-archive", response_model=PhotoArchiveResult)
def photo_archive(group_id: str, body: PhotoArchiveUpdate) -> PhotoArchiveResult:
    try:
        changed = update_photo_archive(group_id, body.message_ids, body.archived)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return PhotoArchiveResult(changed_count=changed)


@router.patch("/conversations/{group_id}/approved-photos/{message_id}", response_model=PhotoAnnotationUpdate)
def photo_annotation(group_id: str, message_id: int, body: PhotoAnnotationUpdate) -> PhotoAnnotationUpdate:
    try:
        update_photo_annotation(group_id, message_id, body)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return body


@router.get("/agent/photos/pending", response_model=list[AgentPhoto], dependencies=[Depends(require_agent_token)])
def agent_pending_photos(
    response: Response,
    limit: int = Query(default=50, ge=1, le=100),
    after_id: int = Query(default=0, ge=0),
    include_failed: bool = False,
) -> list[AgentPhoto]:
    response.headers["Cache-Control"] = "no-store"
    return list_agent_pending_photos(limit, after_id, include_failed)


@router.put("/agent/photos/{message_id}/analysis", response_model=AgentAnalysisUpdate,
            dependencies=[Depends(require_agent_token)])
def agent_photo_analysis(message_id: int, body: AgentAnalysisUpdate) -> AgentAnalysisUpdate:
    try:
        update_agent_analysis(message_id, body)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return body


@router.get("/report-photos", response_model=list[ReportPhoto])
def report_photos(
    response: Response,
    group_id: str | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    tag: str | None = Query(default=None, max_length=30),
    limit: int = Query(default=100, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> list[ReportPhoto]:
    if from_date and to_date and from_date > to_date:
        raise HTTPException(status_code=422, detail="from_date must not be after to_date")
    taipei = ZoneInfo("Asia/Taipei")
    start = int(datetime.combine(from_date, time.min, taipei).timestamp() * 1000) if from_date else None
    end = int(datetime.combine(to_date + timedelta(days=1), time.min, taipei).timestamp() * 1000) if to_date else None
    response.headers["Cache-Control"] = "no-store"
    return list_report_photos(group_id, start, end, tag.strip() if tag else None, limit, offset)


@router.get("/conversations/{group_id}/files", response_model=list[ConversationMessage])
def files(
    group_id: str,
    response: Response,
    limit: int = Query(default=60, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> list[ConversationMessage]:
    response.headers["Cache-Control"] = "no-store"
    return list_files(group_id, limit, offset)


@router.get("/conversations/{group_id}/search", response_model=list[ConversationMessage])
def search(group_id: str, response: Response, q: str = Query(min_length=1, max_length=100)) -> list[ConversationMessage]:
    response.headers["Cache-Control"] = "no-store"
    return search_messages(group_id, q.strip()) if q.strip() else []


@router.get("/messages/{message_id}/media")
def media(message_id: int) -> FileResponse:
    result = media_file(message_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Media not found")
    path, mime_type, original_name, message_type = result
    return FileResponse(
        path,
        media_type=mime_type,
        filename=original_name or path.name,
        content_disposition_type="attachment" if message_type == "file" else "inline",
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.get("/messages/{message_id}/thumbnail")
def thumbnail(message_id: int) -> FileResponse:
    path = photo_thumbnail(message_id)
    if path is None:
        raise HTTPException(status_code=404, detail="Photo not found")
    return FileResponse(path, media_type="image/jpeg", headers={"X-Content-Type-Options": "nosniff"})
