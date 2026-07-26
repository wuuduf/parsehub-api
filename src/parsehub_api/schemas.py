from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class ResolveRequest(BaseModel):
    input: str = Field(min_length=1)
    delivery: Literal["direct", "proxy", "auto"] = "direct"
    include_content: bool = True


class JobCreateRequest(BaseModel):
    input: str = Field(min_length=1)


class APIKeyCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    daily_quota: int | None = Field(default=None, ge=1)


class APIKeyUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    enabled: bool | None = None
    daily_quota: int | None = Field(default=None, ge=1)
    clear_daily_quota: bool = False


class CredentialUpdateRequest(BaseModel):
    cookie: str | None = Field(default=None, max_length=100_000)
    proxy: str | None = Field(default=None, max_length=2048)


class ShowcaseConfigRequest(BaseModel):
    enabled: bool | None = None
    item_limit: int | None = Field(default=None, ge=1, le=50)


class YouTubeRegionsRequest(BaseModel):
    regions: list[str] = Field(default_factory=list, max_length=20)
