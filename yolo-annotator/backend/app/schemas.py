from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    @field_validator("*", mode="before")
    @classmethod
    def trim_text(cls, value, info):
        return value.strip() if isinstance(value, str) and info.field_name not in {
            "password", "access_key", "secret_key"} else value


class Login(Input):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=256)


class NewUser(Input):
    username: str = Field(min_length=1, max_length=80, pattern=r"^[a-zA-Z0-9_.@-]+$")
    password: str = Field(min_length=12, max_length=256)
    display_name: str = Field(default="", max_length=100)
    is_admin: bool = False


class NewProject(Input):
    name: str = Field(min_length=1, max_length=150)
    description: str = Field(default="", max_length=3000)


class NewMember(Input):
    user_id: int = Field(gt=0)


class NewCategory(Input):
    name: str = Field(min_length=1, max_length=100)
    color: str = Field(pattern=r"^#[0-9a-fA-F]{6}$")


class EditCategory(Input):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    color: str | None = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")
    archived: bool | None = None


class LeaseRequest(Input):
    token: str | None = Field(default=None, max_length=100)


class ReleaseLease(Input):
    token: str = Field(min_length=1, max_length=100)


class Box(Input):
    id: str = Field(min_length=1, max_length=100)
    class_id: int = Field(ge=0)
    x: float = Field(ge=0)
    y: float = Field(ge=0)
    width: float = Field(gt=0)
    height: float = Field(gt=0)


class SaveAnnotation(Input):
    version: int = Field(ge=0)
    lease_token: str = Field(min_length=1, max_length=100)
    boxes: list[Box] = Field(max_length=10000)
    status: Literal["draft", "completed"]
    empty_confirmed: bool = False


class CloudImport(Input):
    prefix: str = Field(min_length=1, max_length=900)
    storage_id: int | None = Field(default=None, gt=0)


class NewStorage(Input):
    name: str = Field(min_length=1, max_length=150)
    endpoint: str = Field(min_length=1, max_length=1024)
    bucket: str = Field(min_length=1, max_length=255)
    region: str = Field(default="us-east-1", min_length=1, max_length=100)
    access_key: str = Field(min_length=1, max_length=1024)
    secret_key: str = Field(min_length=1, max_length=4096)
    allowed_prefix: str = Field(default="", max_length=900)
    enabled: bool = True


class EditStorage(Input):
    name: str | None = Field(default=None, min_length=1, max_length=150)
    endpoint: str | None = Field(default=None, min_length=1, max_length=1024)
    bucket: str | None = Field(default=None, min_length=1, max_length=255)
    region: str | None = Field(default=None, min_length=1, max_length=100)
    access_key: str | None = Field(default=None, max_length=1024)
    secret_key: str | None = Field(default=None, max_length=4096)
    allowed_prefix: str | None = Field(default=None, max_length=900)
    enabled: bool | None = None


class StorageProjects(Input):
    project_ids: list[int] = Field(max_length=10000)


class DefaultStorage(Input):
    storage_id: int = Field(gt=0)


class Export(Input):
    train_ratio: float = Field(default=.8, ge=0, le=1)
    seed: int = Field(default=42, ge=0, le=2147483647)


class UserOutput(BaseModel):
    id: int
    username: str
    display_name: str
    is_admin: bool


class ProjectOutput(BaseModel):
    id: int
    name: str
    description: str
    owner_id: int
    default_storage_id: int | None = None
    created_at: str
    total: int
    pending: int
    draft: int
    completed: int


class CategoryOutput(BaseModel):
    id: int
    class_id: int
    name: str
    color: str
    archived: bool


class MemberOutput(BaseModel):
    user_id: int
    username: str
    display_name: str
    role: Literal["owner", "member"]


class ImageOutput(BaseModel):
    id: int
    project_id: int
    filename: str
    width: int
    height: int
    status: Literal["pending", "draft", "completed", "invalid"]
    version: int
    box_count: int
    source: Literal["upload", "cloud"]
    created_at: str


class ImagePageOutput(BaseModel):
    items: list[ImageOutput]
    total: int
    page: int
    per_page: int


class AnnotationOutput(BaseModel):
    boxes: list[Box]
    version: int
    status: Literal["pending", "draft", "completed", "invalid"]
    empty_confirmed: bool


class LeaseOutput(BaseModel):
    token: str
    expires_at: str
    username: str


class JobError(BaseModel):
    filename: str
    message: str


class JobErrorPageOutput(BaseModel):
    items: list[JobError]
    total: int
    page: int
    per_page: int


class JobOutput(BaseModel):
    id: int
    project_id: int
    kind: Literal["upload", "cloud", "export"]
    status: Literal["queued", "running", "completed", "failed", "expired"]
    total: int
    processed: int
    succeeded: int
    failed: int
    errors: list[JobError]
    created_at: str
    finished_at: str | None
    expires_at: str | None
