"""The API: settings and data set up once, the four routes, and the one place every error becomes a JSON answer."""

from __future__ import annotations

from contextlib import asynccontextmanager
import json
import logging
from pathlib import Path
import re
import time
from typing import Any, TypeGuard
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import llm
from .cards import details
from .data import Deps, OpportunityRepository, catalog_cities
from .infrastructure.config import get_settings
from .infrastructure.errors import ERRORS, ErrorCode, FursahError
from .infrastructure.observability import setup_observability
from .text import BASE_CITY_ALIASES
from .schemas import (
    ApiErrorDetail,
    ApiErrorResponse,
    DiscoveryRequest,
    DiscoveryResponse,
    DiscoveryStatus,
    HealthResponse,
    OpportunityDetailsResponse,
    ReadinessResponse,
)
from .workflow import discover

logger = logging.getLogger(__name__)
settings = get_settings()
repository = OpportunityRepository(settings.data_dir)


@asynccontextmanager
async def lifespan(app):
    setup_observability()
    if problem := llm.setup_problem(settings):
        logger.warning("Searches will answer FURSAH_MODEL_NOT_CONFIGURED until this is fixed: %s", problem)
    try:
        yield
    finally:
        await llm.close()


app = FastAPI(title="FURSAH API", version="1.0.0", lifespan=lifespan)


def valid_request_id(value: str | None) -> TypeGuard[str]:
    """Whether the client sent a request ID that is safe to log and echo."""
    return bool(value and re.fullmatch(r"[A-Za-z0-9._-]{1,120}", value))


def trace_event(request_id: str, step: str, outcome: str, **extra: Any) -> None:
    """One JSON line per step of a request, to the terminal and to FURSAH_TRACE_JSONL_PATH when it is set."""
    line = json.dumps({"request_id": request_id, "step": step, "outcome": outcome, **extra}, ensure_ascii=False)
    print(line, flush=True)
    if path := settings.trace_jsonl_path:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(line + "\n")


def error_answer(request_id: str, code: ErrorCode, *, status: int | None = None, message: str | None = None, **more):
    """The JSON body every error is answered with, from the table in errors.py."""
    default_status, default_message = ERRORS[code]
    payload = ApiErrorResponse(request_id=request_id, error_code=code, message=message or default_message, **more)
    return JSONResponse(status_code=status or default_status, content=payload.model_dump(mode="json"))


@app.middleware("http")
async def request_id_and_error_boundary(request: Request, call_next):
    header_id = request.headers.get("x-request-id")
    request.state.request_id = header_id if valid_request_id(header_id) else str(uuid4())
    try:
        response = await call_next(request)
    except Exception as exc:
        response = await request.app.exception_handlers[Exception](request, exc)
    response.headers["x-request-id"] = request.state.request_id
    return response


@app.exception_handler(Exception)
async def internal_error_handler(request: Request, exc: Exception):
    logger.error("Unhandled error for request_id=%s", request.state.request_id, exc_info=exc)
    return error_answer(request.state.request_id, ErrorCode.INTERNAL)


app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origin_list,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["x-request-id"],
)


@app.exception_handler(RequestValidationError)
async def request_validation_handler(request: Request, exc: RequestValidationError):
    problems = [
        ApiErrorDetail(
            field=".".join(str(part) for part in item.get("loc", []) if part != "body") or None,
            message=item.get("msg", "Invalid value."),
        )
        for item in exc.errors()
    ]
    return error_answer(request.state.request_id, ErrorCode.REQUEST_VALIDATION, details=problems)


@app.exception_handler(StarletteHTTPException)
async def http_error_handler(request: Request, exc: StarletteHTTPException):
    """An unknown route and a wrong method answer in the same shape as every other error."""
    code = {404: ErrorCode.ROUTE_NOT_FOUND, 405: ErrorCode.METHOD_NOT_ALLOWED}.get(exc.status_code)
    if code is None:
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail}, headers=exc.headers)
    answer = error_answer(request.state.request_id, code)
    answer.headers.update(exc.headers or {})
    return answer


@app.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse(status="ok", service="fursah-api")


@app.get("/ready", response_model=ReadinessResponse)
def ready():
    try:
        catalog_cities(settings.data_dir)
        catalog_ok = True
    except FursahError:
        catalog_ok = False
    problem = llm.setup_problem(settings)
    checks = {"storage": catalog_ok and repository.is_ready(), "application": problem is None}
    explanations = {
        "storage": "Check the prepared snapshot and raw source fingerprint.",
        "application": problem or "",
    }
    payload = ReadinessResponse(
        status="ready" if all(checks.values()) else "not_ready",
        checks=checks,
        details={name: explanations[name] for name, passed in checks.items() if not passed},
    )
    return payload if all(checks.values()) else JSONResponse(status_code=503, content=payload.model_dump(mode="json"))


@app.post("/api/v1/discover", response_model=DiscoveryResponse)
async def discover_route(body: DiscoveryRequest, request: Request):
    request_id = body.request_id if valid_request_id(body.request_id) else request.state.request_id
    request.state.request_id = request_id
    body = body.model_copy(update={"request_id": request_id})
    started = time.perf_counter()
    trace_event(request_id, "request_received", "success")
    try:
        catalog = catalog_cities(settings.data_dir)
        deps = Deps(
            settings,
            repository,
            settings.resolve_evaluation_time(),
            tuple(dict.fromkeys([*catalog, *BASE_CITY_ALIASES])),
            tuple(dict.fromkeys(catalog or BASE_CITY_ALIASES)),
        )
        result = await discover(body, deps)
    except FursahError as exc:
        trace_event(request_id, "request_failed", exc.code, elapsed_ms=(time.perf_counter() - started) * 1000)
        if exc.code == ErrorCode.DATA:
            logger.warning("Search failed: %s", exc.for_operator())
        failure = DiscoveryResponse(
            request_id=request_id,
            status=DiscoveryStatus.ERROR,
            message=exc.message,
            error_code=exc.code,
        )
        return JSONResponse(status_code=exc.status, content=failure.model_dump(mode="json"))
    except Exception:
        trace_event(request_id, "request_failed", ErrorCode.INTERNAL, elapsed_ms=(time.perf_counter() - started) * 1000)
        raise
    trace_event(
        request_id,
        "response_ready",
        result.status.value,
        elapsed_ms=(time.perf_counter() - started) * 1000,
        evidence_ids=[source_id for rec in result.recommendations for source_id in rec.source_ids],
    )
    return result


@app.get("/api/v1/opportunities/{opportunity_id}", response_model=OpportunityDetailsResponse)
def opportunity_details(opportunity_id: str, request: Request):
    now = settings.resolve_evaluation_time()
    try:
        group = repository.snapshot(now).groups.get(opportunity_id)
    except FursahError as exc:
        return error_answer(request.state.request_id, exc.code, status=exc.status, message=exc.message)
    if group is None:
        return error_answer(request.state.request_id, ErrorCode.OPPORTUNITY_NOT_FOUND)
    return details(group, now)
