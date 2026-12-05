from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse

from app.api import router
from app.config import settings
from app.conversations_api import router as conversations_router
from app.database import initialize_database
from app.names_api import router as names_router


@asynccontextmanager
async def lifespan(_: FastAPI):
    settings.upload_dir.mkdir(parents=True, exist_ok=True)
    initialize_database()
    yield


app = FastAPI(title="LINE 群組資料收集 API", lifespan=lifespan)
app.include_router(router)
app.include_router(names_router)
app.include_router(conversations_router)


@app.get("/conversations", include_in_schema=False)
def conversation_page() -> FileResponse:
    return FileResponse(
        Path(__file__).with_name("conversations.html"),
        media_type="text/html",
        headers={"Cache-Control": "no-store"},
    )


@app.get("/", include_in_schema=False)
@app.get("/index.html", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(
        Path(__file__).with_name("index.html"),
        media_type="text/html",
        headers={"Cache-Control": "no-store"},
    )

