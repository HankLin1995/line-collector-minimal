import json
import logging

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request

from app.config import settings
from app.line_service import download_media, save_webhook_messages, verify_signature
from app.name_service import discover_names, refresh_line_name
from app.schemas import HealthResponse

router = APIRouter()
logger = logging.getLogger(__name__)


@router.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse(status="ok")


@router.post("/webhook")
async def line_webhook(request: Request, background_tasks: BackgroundTasks) -> dict[str, str]:
    if not settings.line_channel_secret:
        logger.error("LINE_CHANNEL_SECRET is not configured")
        raise HTTPException(status_code=503, detail="LINE webhook is not configured")

    body = await request.body()
    if not verify_signature(body, request.headers.get("x-line-signature", "")):
        logger.warning("Rejected LINE webhook with invalid signature")
        raise HTTPException(status_code=401, detail="Invalid LINE signature")

    try:
        payload = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=400, detail="Invalid JSON") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("events"), list):
        raise HTTPException(status_code=400, detail="Invalid webhook payload")

    media_ids = save_webhook_messages(payload["events"])
    groups, users = discover_names(payload["events"])
    for group_id in groups:
        background_tasks.add_task(refresh_line_name, "group", group_id)
    for group_id, user_id in users:
        background_tasks.add_task(refresh_line_name, "user", user_id, group_id)
    for message_id in media_ids:
        background_tasks.add_task(download_media, message_id)
    return {"status": "ok"}

