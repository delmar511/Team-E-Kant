"""제네릭 표준 응답 스키마 APIResponse[T]."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Generic, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class ErrorDetail(BaseModel):
    field: str | None = Field(None, description="오류가 난 필드 경로 (예: body.question)")
    message: str
    type: str | None = None


class APIResponse(BaseModel, Generic[T]):
    success: bool
    code: str
    message: str
    data: T | None = None
    errors: list[ErrorDetail] | None = None
    timestamp: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    @classmethod
    def ok(cls, data: T | None = None, message: str = "요청이 성공적으로 처리되었습니다.") -> "APIResponse[T]":
        return cls(success=True, code="SUCCESS", message=message, data=data)

    @classmethod
    def fail(
        cls,
        code: str,
        message: str,
        errors: list[ErrorDetail] | None = None,
        data: Any = None,
    ) -> "APIResponse[Any]":
        return cls(success=False, code=code, message=message, errors=errors, data=data)
