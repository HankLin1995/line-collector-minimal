from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api import router
from app.config import settings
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

