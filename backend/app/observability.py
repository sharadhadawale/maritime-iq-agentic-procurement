"""JSON logs, correlation ids and OpenTelemetry traces.

One trace follows a question through the API, the agent, the MCP server and the model
gateway. A span holds names, counts and times. It never holds a question, an answer, a
passage, a price or the text of an error.
"""

import json
import logging
import re
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime

from fastapi import FastAPI, Request
from opentelemetry import context, propagate, trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    ConsoleSpanExporter,
    SimpleSpanProcessor,
)
from opentelemetry.trace import NoOpTracer, Span, SpanKind, Status, StatusCode, Tracer
from pymongo import monitoring

from app.config import Settings

_tracer: ContextVar[Tracer] = ContextVar("tracer", default=NoOpTracer())  # noqa: B039
correlation_id: ContextVar[str] = ContextVar("correlation_id", default="-")
_VALID_ID = re.compile(r"[A-Za-z0-9._-]{1,64}")
_EXTRA_FIELDS = (
    "method", "path", "status", "duration_ms", "client_id", "event_type", "attempt",
    "error_category",
)  # fmt: skip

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


def build_tracer_provider(settings: Settings, service: str) -> TracerProvider:
    provider = TracerProvider(resource=Resource.create({"service.name": f"maritime-erp-{service}"}))
    if settings.otel_console:
        provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()))
    if settings.otel_endpoint:
        # Sent in the background. If the collector is away, traces are dropped and
        # nothing else changes, so its error messages are not worth a log line each.
        logging.getLogger("opentelemetry").setLevel(logging.CRITICAL)
        exporter = OTLPSpanExporter(endpoint=f"{settings.otel_endpoint}/v1/traces", timeout=3)
        provider.add_span_processor(BatchSpanProcessor(exporter))
    return provider


def use_tracer(provider: TracerProvider) -> None:
    """From here on, spans of this task and of the tasks it starts go to `provider`."""
    _tracer.set(provider.get_tracer("app"))


def error_category(exc: BaseException) -> str:
    """A few fixed words, so that failures can be counted without reading their text."""
    names = {c.__name__ for c in type(exc).__mro__}
    if names & {"TimeoutError", "CancelledError", "ServerSelectionTimeoutError"}:
        return "timeout"
    if names & {"ModelError"}:
        return "model"
    if names & {"PyMongoError", "AMQPError", "ConnectionError"} or type(exc).__module__.split(".")[
        0
    ] in ("mssql_python", "psycopg", "aiormq"):
        return "dependency"
    if names & {"AppError", "ValidationError", "PermanentError", "ParseError", "ToolError"}:
        return "refused"
    return "internal"


@contextmanager
def span(name: str, kind: SpanKind = SpanKind.INTERNAL, **attributes) -> Iterator[Span]:
    """A step inside the current trace. An error leaves only the name of its type."""
    with _tracer.get().start_as_current_span(
        name,
        kind=kind,
        attributes=attributes,
        record_exception=False,
        set_status_on_exception=False,
    ) as current:
        try:
            yield current
        except Exception as exc:
            current.set_attribute("error.type", type(exc).__name__)
            current.set_attribute("app.error_category", error_category(exc))
            current.set_status(Status(StatusCode.ERROR))
            raise


def in_trace() -> bool:
    return trace.get_current_span().get_span_context().is_valid


@contextmanager
def step(name: str, kind: SpanKind = SpanKind.INTERNAL, **attributes) -> Iterator[Span]:
    """Like `span`, but only inside a trace. The worker's polling alone starts none."""
    if in_trace():
        with span(name, kind, **attributes) as current:
            yield current
    else:
        yield trace.INVALID_SPAN


class MongoSpans(monitoring.CommandListener):
    """Command name and time only. The command itself holds business data."""

    def started(self, event) -> None: ...

    def succeeded(self, event) -> None:
        self._write(event, None)

    def failed(self, event) -> None:
        self._write(event, "dependency")

    def _write(self, event, category: str | None) -> None:
        if not in_trace():
            return
        end = time.time_ns()
        done = _tracer.get().start_span(
            f"mongodb {event.command_name}",
            kind=SpanKind.CLIENT,
            start_time=end - event.duration_micros * 1000,
            attributes={"db.system.name": "mongodb"},
        )
        if category:
            done.set_attribute("app.error_category", category)
            done.set_status(Status(StatusCode.ERROR))
        done.end(end)


def outgoing_headers() -> dict[str, str]:
    """Lets the next service continue this trace and use the same correlation id."""
    headers: dict[str, str] = {}
    propagate.inject(headers)
    if correlation_id.get() != "-":
        headers["X-Correlation-ID"] = correlation_id.get()
    return headers


class ContinueTrace:
    """For the MCP server: takes over the trace and the correlation id of the caller."""

    def __init__(self, app, provider: TracerProvider):
        self._app, self._provider = app, provider

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        headers = {k.decode("latin-1"): v.decode("latin-1") for k, v in scope["headers"]}
        given = headers.get("x-correlation-id", "")
        use_tracer(self._provider)
        parent = context.attach(propagate.extract(headers))
        token = correlation_id.set(given if _VALID_ID.fullmatch(given) else uuid.uuid4().hex)
        try:
            await self._app(scope, receive, send)
        finally:
            correlation_id.reset(token)
            context.detach(parent)


def install_request_middleware(app: FastAPI, provider: TracerProvider) -> None:
    from app.errors import error_response

    @app.middleware("http")
    async def observe(request: Request, call_next):
        supplied = request.headers.get("X-Correlation-ID", "")
        request_id = supplied if _VALID_ID.fullmatch(supplied) else uuid.uuid4().hex
        token = correlation_id.set(request_id)
        started = time.perf_counter()
        use_tracer(provider)
        try:
            with span(request.method, SpanKind.SERVER) as current:
                try:
                    response = await call_next(request)
                except Exception as exc:
                    logger.exception("unhandled error")
                    current.set_attribute("error.type", type(exc).__name__)
                    current.set_attribute("app.error_category", error_category(exc))
                    response = error_response(500, "internal_error", "Something went wrong.")
                if response.status_code >= 500:
                    current.set_status(Status(StatusCode.ERROR))
                if route := getattr(request.scope.get("route"), "path", None):
                    # The pattern, not the path: a path may hold anything a caller typed.
                    current.update_name(f"{request.method} {route}")
                current.set_attribute("http.response.status_code", response.status_code)
                current.set_attribute("app.correlation_id", request_id)
                if client := getattr(request.state, "client_id", None):
                    current.set_attribute("app.client_id", client)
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
