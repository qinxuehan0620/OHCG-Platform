"""统一的业务异常，供 API 层翻译为结构化 JSON 错误。"""

from __future__ import annotations

from typing import Any


class OHCGError(Exception):
    """带错误码与 HTTP 状态码的业务异常基类。"""

    def __init__(
        self,
        message: str,
        *,
        code: str = "OHCG_ERROR",
        status: int = 400,
        details: Any = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status = status
        self.details = details

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.details is not None:
            payload["details"] = self.details
        return {"error": payload}


class NotFoundError(OHCGError):
    def __init__(self, message: str, *, code: str = "NOT_FOUND") -> None:
        super().__init__(message, code=code, status=404)


class ConflictError(OHCGError):
    def __init__(self, message: str, *, code: str = "CONFLICT", details: Any = None) -> None:
        super().__init__(message, code=code, status=409, details=details)


class InvalidInputError(OHCGError):
    def __init__(self, message: str, *, code: str = "INVALID_INPUT", details: Any = None) -> None:
        super().__init__(message, code=code, status=422, details=details)


class ValidationFailedError(OHCGError):
    """卡片描述存在阻断级校验错误。"""

    def __init__(self, message: str, issues: list[dict[str, Any]], *, status: int = 422) -> None:
        super().__init__(
            message,
            code="VALIDATION_FAILED",
            status=status,
            details={"issues": issues},
        )
        self.issues = issues


class RollbackError(OHCGError):
    """调优回写校验失败，已回滚到上一版本。"""

    def __init__(self, message: str, issues: list[dict[str, Any]]) -> None:
        super().__init__(
            message,
            code="WRITEBACK_ROLLED_BACK",
            status=422,
            details={"rolled_back": True, "issues": issues},
        )
        self.issues = issues


class TemplateError(OHCGError):
    def __init__(self, message: str, *, code: str = "TEMPLATE_ERROR", details: Any = None) -> None:
        super().__init__(message, code=code, status=500, details=details)
