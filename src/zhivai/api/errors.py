"""请求追踪和统一错误响应。"""

import logging
import re
from time import perf_counter
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from sqlalchemy.exc import DisconnectionError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from zhivai.core.exceptions import ServiceUnavailable, ZhivError

logger = logging.getLogger(__name__)
REQUEST_ID = re.compile(r"[a-zA-Z0-9._-]{1,64}")


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request = Request(scope)
        provided = request.headers.get("x-request-id", "")
        request_id = provided if REQUEST_ID.fullmatch(provided) else uuid4().hex
        request.state.request_id = request_id
        request.state.started_at = perf_counter()

        async def send_response(message: Message) -> None:
            if message["type"] == "http.response.start":
                elapsed = (perf_counter() - request.state.started_at) * 1000
                headers = list(message.get("headers", []))
                headers.extend(
                    [
                        (b"x-request-id", request_id.encode()),
                        (b"x-process-time-ms", f"{elapsed:.2f}".encode()),
                    ]
                )
                message["headers"] = headers
                logger.info(
                    "%s %s %s %.2fms request_id=%s",
                    request.method,
                    request.url.path,
                    message["status"],
                    elapsed,
                    request_id,
                )
            await send(message)

        await self.app(scope, receive, send_response)


def _error(request: Request, status: int, code: str, message: str, detail: object = None) -> JSONResponse:
    request_id = getattr(request.state, "request_id", None) or uuid4().hex
    return JSONResponse(
        status_code=status,
        headers={"x-request-id": request_id} if status == 500 else None,
        content={"code": code, "message": message, "request_id": request_id, "detail": detail},
    )


async def business_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, ZhivError)
    response = _error(request, exc.status_code, exc.code, exc.message, exc.detail)
    if exc.status_code == 401:
        response.headers["www-authenticate"] = "Bearer"
    if exc.status_code == 429:
        response.headers["retry-after"] = "60"
    return response


async def validation_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    detail = [{"loc": item["loc"], "type": item["type"]} for item in exc.errors()]
    return _error(request, 422, "VALIDATION_ERROR", "请求参数无效", detail)


async def http_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, HTTPException)
    response = _error(request, exc.status_code, f"HTTP_{exc.status_code}", "HTTP 请求失败")
    if exc.headers:
        response.headers.update(exc.headers)
    return response


async def dependency_error(request: Request, exc: Exception) -> JSONResponse:
    logger.warning("数据库操作不可用 request_id=%s type=%s", request.state.request_id, type(exc).__name__)
    return await business_error(request, ServiceUnavailable())


async def internal_error(request: Request, exc: Exception) -> JSONResponse:
    logger.error("请求执行失败 request_id=%s", getattr(request.state, "request_id", None), exc_info=exc)
    return _error(request, 500, "INTERNAL_ERROR", "服务内部错误")


def install_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(ZhivError, business_error)
    app.add_exception_handler(RequestValidationError, validation_error)
    app.add_exception_handler(HTTPException, http_error)
    for kind in (OperationalError, DisconnectionError, PoolTimeoutError):
        app.add_exception_handler(kind, dependency_error)
    app.add_exception_handler(Exception, internal_error)
