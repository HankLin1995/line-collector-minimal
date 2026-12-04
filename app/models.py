from dataclasses import dataclass


@dataclass
class Message:
    line_message_id: str
    group_id: str
    user_id: str | None
    message_type: str
    line_timestamp: int
    text_content: str | None = None
    file_name: str | None = None
    file_path: str | None = None
    mime_type: str | None = None
    file_size: int | None = None
    content_sha256: str | None = None

