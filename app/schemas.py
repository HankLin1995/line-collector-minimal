from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator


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
    is_archived: bool = False
    tags: list[str] = Field(default_factory=list)
    note: str = ""
    tag_source: Literal["human", "ai", "none"] = "none"


class PhotoArchiveUpdate(BaseModel):
    message_ids: list[int] = Field(min_length=1, max_length=100)
    archived: bool

    @field_validator("message_ids")
    @classmethod
    def validate_ids(cls, ids: list[int]) -> list[int]:
        if any(message_id <= 0 for message_id in ids) or len(ids) != len(set(ids)):
            raise ValueError("message_ids must contain unique positive integers")
        return ids


class PhotoArchiveResult(BaseModel):
    changed_count: int


class PhotoAnnotationUpdate(BaseModel):
    tags: list[str] = Field(default_factory=list, max_length=10)
    note: str = Field(default="", max_length=500)

    @field_validator("tags")
    @classmethod
    def clean_tags(cls, tags: list[str]) -> list[str]:
        cleaned = [tag.strip() for tag in tags]
        if any(not tag or len(tag) > 30 for tag in cleaned) or len(set(cleaned)) != len(cleaned):
            raise ValueError("Tags must be unique, nonempty, and at most 30 characters")
        return cleaned

    @field_validator("note")
    @classmethod
    def clean_note(cls, note: str) -> str:
        return note.strip()


class AgentPhoto(BaseModel):
    id: int
    group_id: str
    line_timestamp: int
    media_url: str
    ai_status: Literal["pending", "failed"]
    ai_error: str | None = None


class AgentAnalysisUpdate(BaseModel):
    status: Literal["success", "failed"]
    tags: list[str] = Field(default_factory=list, max_length=10)
    model: str = Field(min_length=1, max_length=80)
    error: str | None = Field(default=None, max_length=300)

    @field_validator("tags")
    @classmethod
    def clean_tags(cls, tags: list[str]) -> list[str]:
        return PhotoAnnotationUpdate.clean_tags(tags)

    @model_validator(mode="after")
    def check_result(self) -> "AgentAnalysisUpdate":
        self.model = self.model.strip()
        if not self.model:
            raise ValueError("model cannot be blank")
        if self.status == "success" and self.error:
            raise ValueError("Successful analysis cannot contain an error")
        if self.status == "failed" and (self.tags or not self.error):
            raise ValueError("Failed analysis needs an error and no tags")
        return self


class ReportPhoto(BaseModel):
    id: int
    group_id: str
    group_name: str
    line_timestamp: int
    media_url: str
    has_media: bool
    tags: list[str]
    note: str
    tag_source: Literal["human", "ai", "none"]

