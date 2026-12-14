"""可安全返回给调用方的业务错误。"""


class ZhivError(Exception):
    code = "INTERNAL_ERROR"
    message = "服务内部错误"
    status_code = 500

    def __init__(self, detail: str | None = None) -> None:
        super().__init__(self.message)
        self.detail = detail


class DeviceNotFound(ZhivError):
    code = "DEVICE_NOT_FOUND"
    message = "设备不存在"
    status_code = 404


class DeviceCodeDuplicated(ZhivError):
    code = "DEVICE_CODE_DUPLICATED"
    message = "设备编号已存在"
    status_code = 409


class ServiceUnavailable(ZhivError):
    code = "DEPENDENCY_UNAVAILABLE"
    message = "依赖服务暂时不可用"
    status_code = 503


class AuthenticationRequired(ZhivError):
    code = "AUTHENTICATION_REQUIRED"
    message = "需要有效的访问令牌"
    status_code = 401


class PermissionDenied(ZhivError):
    code = "PERMISSION_DENIED"
    message = "令牌权限不足"
    status_code = 403


class RateLimitExceeded(ZhivError):
    code = "RATE_LIMIT_EXCEEDED"
    message = "设备写入过于频繁"
    status_code = 429
