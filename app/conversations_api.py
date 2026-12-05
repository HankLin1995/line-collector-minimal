"""Admin-only conversation history and media API."""

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import FileResponse

from app.conversation_service import list_conversations, list_messages, media_file
from app.names_api import require_admin_key
from app.schemas import ConversationGroup, ConversationMessage

router = APIRouter(prefix="/api", tags=["Conversations"], dependencies=[Depends(require_admin_key)])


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
