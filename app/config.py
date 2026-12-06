import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class Settings:
    database_path: Path = Path(os.getenv("DATABASE_PATH", "data/app.db"))
    upload_dir: Path = Path(os.getenv("UPLOAD_DIR", "uploads"))
    line_channel_secret: str = os.getenv("LINE_CHANNEL_SECRET", "")
    line_channel_access_token: str = os.getenv("LINE_CHANNEL_ACCESS_TOKEN", "")
    hermes_agent_token: str = os.getenv("HERMES_AGENT_TOKEN", "")


settings = Settings()

