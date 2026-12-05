from pydantic import BaseModel, Field, field_validator


class HealthResponse(BaseModel):
    status: str


class NameUpdate(BaseModel):
    custom_name: str | None = Field(..., max_length=80)

    @field_validator("custom_name")
    @classmethod
    def clean_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("Name cannot be blank; use null to reset it")
        return value


class NameResponse(BaseModel):
    id: str
    line_name: str | None
    custom_name: str | None
    display_name: str


class ConversationGroup(BaseModel):
    id: str
    display_name: str
    message_count: int
    last_timestamp: int
    last_preview: str


class ConversationMessage(BaseModel):
    id: int
    user_id: str | None
    sender_name: str
    message_type: str
    text_content: str | None
    file_name: str | None
    file_size: int | None
    line_timestamp: int
    has_media: bool

