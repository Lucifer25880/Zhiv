"""Safe, provider-independent upstream error categories."""

from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from math import isfinite

import httpx
from openai import APIConnectionError, APIStatusError, APITimeoutError

from zhivai.core.exceptions import ZhivError


class ProviderError(ZhivError):
    def __init__(
        self,
        kind: str,
        *,
        status: int | None = None,
        retryable: bool = False,
        retry_after: float | None = None,
    ) -> None:
        self.kind = kind
        self.upstream_status = status
        self.retryable = retryable
        self.retry_after = retry_after
        self.code = f"MODEL_{kind.upper()}"
        self.status_code = 429 if kind == "rate_limit" else 503 if retryable else 502
        self.message = {
            "auth": "模型服务鉴权失败，请检查 API Key。",
            "forbidden": "当前密钥没有模型访问权限。",
            "not_found": "模型或接口不存在，请检查模型配置。",
            "invalid_request": "模型接口拒绝了请求参数。",
            "quota": "模型服务额度不足。",
            "rate_limit": "模型服务请求频率过高，请稍后重试。",
            "timeout": "模型服务响应超时。",
            "network": "无法连接模型服务。",
        }.get(kind, "模型服务暂时不可用或返回不完整。")
        super().__init__()


def retry_after(headers: httpx.Headers) -> float | None:
    value = headers.get("retry-after")
    if not value:
        return None
    try:
        seconds = float(value)
        return max(0.0, seconds) if isfinite(seconds) else None
    except ValueError:
        try:
            return max(0.0, (parsedate_to_datetime(value) - datetime.now(UTC)).total_seconds())
        except (TypeError, ValueError):
            return None


def classify_error(exc: Exception) -> ProviderError:
    if isinstance(exc, ProviderError):
        return exc
    if isinstance(exc, (APITimeoutError, httpx.TimeoutException, TimeoutError)):
        return ProviderError("timeout", retryable=True)
    if isinstance(exc, (APIConnectionError, httpx.TransportError)):
        return ProviderError("network", retryable=True)
    if isinstance(exc, (APIStatusError, httpx.HTTPStatusError)):
        status = exc.response.status_code
        code = str(getattr(exc, "code", "") or "").lower()
        if isinstance(exc, httpx.HTTPStatusError):
            try:
                details = exc.response.json().get("error", {})
                code = str(details.get("code") or details.get("type") or "").lower()
            except (ValueError, AttributeError):
                pass
        if status == 402 or (status == 429 and any(word in code for word in ("quota", "balance", "billing"))):
            return ProviderError("quota", status=status)
        kind = {
            400: "invalid_request",
            401: "auth",
            403: "forbidden",
            404: "not_found",
            413: "too_large",
            422: "invalid_request",
            429: "rate_limit",
            503: "overloaded",
            529: "overloaded",
        }.get(status, "server" if status >= 500 else "invalid_request")
        return ProviderError(
            kind,
            status=status,
            retryable=status == 429 or status >= 500,
            retry_after=retry_after(exc.response.headers),
        )
    return ProviderError("invalid_response")
