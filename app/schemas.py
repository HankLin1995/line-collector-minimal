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

