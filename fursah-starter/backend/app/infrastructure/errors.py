"""Every error code the API answers with, as one table: code -> (HTTP status, message)."""

from __future__ import annotations

from enum import StrEnum


class ErrorCode(StrEnum):
    REQUEST_VALIDATION = "FURSAH_REQUEST_VALIDATION_ERROR"
    OPPORTUNITY_NOT_FOUND = "FURSAH_OPPORTUNITY_NOT_FOUND"
    DATA = "FURSAH_DATA_ERROR"
    TOOL = "FURSAH_TOOL_ERROR"
    MODEL = "FURSAH_MODEL_ERROR"
    MODEL_NOT_CONFIGURED = "FURSAH_MODEL_NOT_CONFIGURED"
    MODEL_KEY_REJECTED = "FURSAH_MODEL_KEY_REJECTED"
    MODEL_NO_CREDITS = "FURSAH_MODEL_NO_CREDITS"
    MODEL_REQUEST_REFUSED = "FURSAH_MODEL_REQUEST_REFUSED"
    MODEL_RATE_LIMITED = "FURSAH_MODEL_RATE_LIMITED"
    MODEL_TIMEOUT = "FURSAH_MODEL_TIMEOUT"
    INVALID_MODEL_OUTPUT = "FURSAH_INVALID_MODEL_OUTPUT"
    VALIDATION = "FURSAH_VALIDATION_ERROR"
    ROUTE_NOT_FOUND = "FURSAH_ROUTE_NOT_FOUND"
    METHOD_NOT_ALLOWED = "FURSAH_METHOD_NOT_ALLOWED"
    INTERNAL = "FURSAH_INTERNAL_ERROR"


ERRORS: dict[ErrorCode, tuple[int, str]] = {
    ErrorCode.REQUEST_VALIDATION: (422, "The request body is invalid."),
    ErrorCode.OPPORTUNITY_NOT_FOUND: (404, "The requested opportunity was not found."),
    ErrorCode.DATA: (503, "The opportunity data could not be accessed right now."),
    ErrorCode.TOOL: (503, "A required application tool could not complete."),
    ErrorCode.MODEL: (503, "The configured model could not complete the request."),
    ErrorCode.MODEL_NOT_CONFIGURED: (503, "The model connection is not configured."),
    ErrorCode.MODEL_KEY_REJECTED: (503, "The model provider rejected the API key."),
    ErrorCode.MODEL_NO_CREDITS: (503, "The model provider account has no credits left."),
    ErrorCode.MODEL_REQUEST_REFUSED: (503, "The model provider did not accept the request."),
    ErrorCode.MODEL_RATE_LIMITED: (503, "The model provider is rate limiting requests. Wait a moment and try again."),
    ErrorCode.MODEL_TIMEOUT: (504, "The model did not answer in time. Try again."),
    ErrorCode.INVALID_MODEL_OUTPUT: (502, "The model returned an invalid structured result."),
    ErrorCode.VALIDATION: (503, "The proposed result could not be validated against the available evidence."),
    ErrorCode.ROUTE_NOT_FOUND: (404, "No such route."),
    ErrorCode.METHOD_NOT_ALLOWED: (405, "This route does not accept that method."),
    ErrorCode.INTERNAL: (500, "An unexpected backend error occurred."),
}


class FursahError(Exception):
    """An error with a public code. `detail` is for the server log only: it may name a setting."""

    def __init__(self, code: ErrorCode, detail: str = "", *, status: int | None = None, message: str | None = None):
        self.code, self.detail = code, detail
        self.status = status or ERRORS[code][0]
        self.message = message or ERRORS[code][1]
        super().__init__(self.message)

    def for_operator(self) -> str:
        """One line for whoever runs the server or a command: the code, the message and any detail kept out of replies."""
        return f"{self.code}: {self.message}" + (f" ({self.detail})" if self.detail else "")
