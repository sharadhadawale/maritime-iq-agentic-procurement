"""JSON logs, correlation ids and OpenTelemetry request spans."""

import json
import logging
import re
import time
import uuid
from contextvars import ContextVar
from datetime import UTC, datetime

from fastapi import FastAPI, Request
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import ConsoleSpanExporter, SimpleSpanProcessor
from opentelemetry.trace import SpanKind, Status, StatusCode

correlation_id: ContextVar[str] = ContextVar("correlation_id", default="-")
_VALID_ID = re.compile(r"[A-Za-z0-9._-]{1,64}")
_EXTRA_FIELDS = ("method", "path", "status", "duration_ms", "client_id")

logger = logging.getLogger("app.request")


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "correlation_id": correlation_id.get(),
        }
        entry |= {k: getattr(record, k) for k in _EXTRA_FIELDS if hasattr(record, k)}
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry)


def configure_logging(level: str) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    app_logger = logging.getLogger("app")
    app_logger.handlers = [handler]
    app_logger.setLevel(level)
    app_logger.propagate = False


def build_tracer_provider(console: bool) -> TracerProvider:
    provider = TracerProvider(resource=Resource.create({"service.name": "maritime-erp-api"}))
    if console:
        provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()))
    return provider


def install_request_middleware(app: FastAPI, provider: TracerProvider) -> None:
    from app.errors import error_response

    tracer = provider.get_tracer("app")

    @app.middleware("http")
    async def observe(request: Request, call_next):
        supplied = request.headers.get("X-Correlation-ID", "")
        request_id = supplied if _VALID_ID.fullmatch(supplied) else uuid.uuid4().hex
        token = correlation_id.set(request_id)
        started = time.perf_counter()
        try:
            with tracer.start_as_current_span(
                f"{request.method} {request.url.path}", kind=SpanKind.SERVER
            ) as span:
                try:
                    response = await call_next(request)
                except Exception as exc:
                    logger.exception("unhandled error")
                    span.record_exception(exc)
                    response = error_response(500, "internal_error", "Something went wrong.")
                if response.status_code >= 500:
                    span.set_status(Status(StatusCode.ERROR))
                span.set_attribute("http.response.status_code", response.status_code)
                span.set_attribute("app.correlation_id", request_id)
            response.headers["X-Correlation-ID"] = request_id
            logger.info(
                "request completed",
                extra={
                    "method": request.method,
                    "path": request.url.path,
                    "status": response.status_code,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 2),
                    "client_id": getattr(request.state, "client_id", None),
                },
            )
            return response
        finally:
            correlation_id.reset(token)
