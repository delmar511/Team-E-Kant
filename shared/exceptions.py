"""커스텀 예외 계층과 3단계 전역 예외 처리기.

1단계 비즈니스 예외(SharedException 계열) -> 각 예외의 status_code
2단계 입력값 검증 실패(RequestValidationError) -> 422 + 필드별 오류 목록
3단계 미처리 시스템 예외(Exception) -> 500
모든 경우 APIResponse.fail 형식으로 응답한다.
"""
from __future__ import annotations

import logging

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from shared.schemas.response import APIResponse, ErrorDetail

logger = logging.getLogger(__name__)


class SharedException(Exception):
    status_code: int = status.HTTP_400_BAD_REQUEST
    code: str = "BUSINESS_ERROR"

    def __init__(self, message: str, *, code: str | None = None, details: list[ErrorDetail] | None = None):
        super().__init__(message)
        self.message = message
        if code:
            self.code = code
        self.details = details


class NotFoundException(SharedException):
    status_code = status.HTTP_404_NOT_FOUND
    code = "NOT_FOUND"


class InvalidRequestException(SharedException):
    status_code = status.HTTP_400_BAD_REQUEST
    code = "INVALID_REQUEST"


class DataSourceException(SharedException):
    """샘플/입력 데이터 파일이 없거나 형식이 잘못됨."""
    status_code = 422
    code = "DATA_SOURCE_ERROR"


class ExternalServiceException(SharedException):
    """LLM·임베딩 등 외부 API 호출 실패."""
    status_code = status.HTTP_502_BAD_GATEWAY
    code = "EXTERNAL_SERVICE_ERROR"


class DatabaseException(SharedException):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    code = "DATABASE_ERROR"


class ConfigurationException(SharedException):
    status_code = status.HTTP_500_INTERNAL_SERVER_ERROR
    code = "CONFIGURATION_ERROR"


def _json(status_code: int, body: APIResponse) -> JSONResponse:
    return JSONResponse(status_code=status_code, content=body.model_dump(mode="json"))


async def shared_exception_handler(request: Request, exc: SharedException) -> JSONResponse:
    logger.warning("[%s] %s %s -> %s", exc.code, request.method, request.url.path, exc.message)
    return _json(exc.status_code, APIResponse.fail(exc.code, exc.message, exc.details))


async def validation_exception_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    errors = []
    for err in exc.errors():
        loc = [str(p) for p in err.get("loc", ())]
        errors.append(ErrorDetail(field=".".join(loc) or None, message=err.get("msg", ""), type=err.get("type")))
    logger.warning("[VALIDATION_ERROR] %s %s -> %d field error(s): %s",
                   request.method, request.url.path, len(errors), [e.field for e in errors])
    return _json(
        422,
        APIResponse.fail("VALIDATION_ERROR", "요청 값 검증에 실패했습니다.", errors),
    )


async def http_exception_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    """라우팅 단계 오류(404 경로 없음, 405 메서드 불일치)도 같은 규격으로 맞춘다."""
    return _json(exc.status_code, APIResponse.fail(f"HTTP_{exc.status_code}", str(exc.detail)))


async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("[INTERNAL_SERVER_ERROR] %s %s", request.method, request.url.path)
    return _json(
        status.HTTP_500_INTERNAL_SERVER_ERROR,
        APIResponse.fail("INTERNAL_SERVER_ERROR", "서버 내부 오류가 발생했습니다.",
                         [ErrorDetail(message=type(exc).__name__, type="system")]),
    )


def register_exception_handlers(app: FastAPI) -> None:
    app.add_exception_handler(SharedException, shared_exception_handler)
    app.add_exception_handler(RequestValidationError, validation_exception_handler)
    app.add_exception_handler(StarletteHTTPException, http_exception_handler)
    app.add_exception_handler(Exception, unhandled_exception_handler)
