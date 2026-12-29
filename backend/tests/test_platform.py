import asyncio
import contextvars
import json
import logging
import shutil
import subprocess

import pytest
from conftest import make_settings
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from pydantic import ValidationError
from pymongo.errors import OperationFailure

from app.config import REPO_ROOT, Settings
from app.errors import AppError
from app.main import create_app
from app.model_gateway import ModelError
from app.observability import (
    ContinueTrace,
    JsonFormatter,
    build_tracer_provider,
    error_category,
    span,
    step,
    use_tracer,
)


async def ok():
    return None


async def broken():
    raise ConnectionError("password=hunter2")


async def hangs():
    await asyncio.sleep(60)


def test_live(client):
    assert client.get("/health/live").json() == {"status": "alive"}


def test_ready_when_all_dependencies_are_up(settings):
    client = TestClient(create_app(settings, checks={"mongodb": ("login", ok)}))
    response = client.get("/health/ready")
    assert response.status_code == 200
    assert response.json()["status"] == "ready"


def test_not_ready_reports_each_dependency_without_leaking():
    checks = {"mongodb": ("login", ok), "postgres": ("login", broken), "rabbitmq": ("login", hangs)}
    client = TestClient(create_app(make_settings(health_timeout_seconds=0.1), checks=checks))
    response = client.get("/health/ready")
    assert response.status_code == 503
    states = {d["name"]: d["status"] for d in response.json()["dependencies"]}
    assert states == {"mongodb": "up", "postgres": "down", "rabbitmq": "down"}
    assert "hunter2" not in response.text


def test_correlation_id_is_kept_when_valid_and_replaced_when_not(client):
    kept = client.get("/health/live", headers={"X-Correlation-ID": "demo-123"})
    assert kept.headers["X-Correlation-ID"] == "demo-123"
    replaced = client.get("/health/live", headers={"X-Correlation-ID": 'bad id "}'})
    assert len(replaced.headers["X-Correlation-ID"]) == 32


def test_errors_share_one_envelope(client):
    response = client.post(
        "/api/v1/demo/token", json={"wrong": "secret-value"}, headers={"X-Correlation-ID": "e-1"}
    )
    assert response.status_code == 422
    error = response.json()["error"]
    assert (error["code"], error["correlation_id"]) == ("validation_error", "e-1")
    assert "secret-value" not in response.text
    assert client.get("/nope").json()["error"]["code"] == "http_error"


def test_unhandled_error_is_hidden_and_traced(settings):
    app = create_app(settings, checks={})
    exporter = InMemorySpanExporter()
    app.state.tracer_provider.add_span_processor(SimpleSpanProcessor(exporter))

    @app.get("/boom")
    async def boom():
        raise RuntimeError("internal detail")

    response = TestClient(app).get("/boom")
    assert response.status_code == 500
    assert "internal detail" not in response.text
    assert response.headers["X-Correlation-ID"]
    (span,) = exporter.get_finished_spans()
    assert span.name == "GET /boom"
    assert span.attributes["http.response.status_code"] == 500
    assert span.attributes["error.type"] == "RuntimeError"
    assert "internal detail" not in span.to_json()


def test_a_path_that_does_not_exist_is_not_copied_into_a_trace(settings):
    app, exporter = create_app(settings, checks={}), InMemorySpanExporter()
    app.state.tracer_provider.add_span_processor(SimpleSpanProcessor(exporter))
    TestClient(app).get("/typed-by-a-stranger")
    assert "stranger" not in exporter.get_finished_spans()[0].to_json()


def test_the_next_service_continues_the_trace(settings):
    provider, exporter = build_tracer_provider(settings, "mcp"), InMemorySpanExporter()
    provider.add_span_processor(SimpleSpanProcessor(exporter))

    async def tool(scope, receive, send):
        with span("mcp supplier_lookup"):
            pass

    trace = "0af7651916cd43dd8448eb211c80319c"
    headers = [(b"traceparent", f"00-{trace}-b7ad6b7169203331-01".encode())]
    scope = {"type": "http", "headers": headers}
    asyncio.run(ContinueTrace(tool, provider)(scope, None, None))
    (found,) = exporter.get_finished_spans()
    assert f"{found.context.trace_id:032x}" == trace


def test_a_missing_trace_collector_changes_nothing():
    app = create_app(make_settings(otel_endpoint="http://127.0.0.1:9"), checks={})
    with TestClient(app) as client:
        assert client.get("/health/live").status_code == 200


@pytest.mark.parametrize(
    ("error", "category"),
    [
        (TimeoutError(), "timeout"),
        (ModelError("status 529"), "model"),
        (OperationFailure("private text"), "dependency"),
        (AppError(404, "not_found", "Not found."), "refused"),
        (KeyError("x"), "internal"),
    ],
)
def test_errors_have_a_category_that_reveals_nothing(error, category):
    assert error_category(error) == category


def test_database_spans_exist_only_inside_a_trace():
    exporter, provider = InMemorySpanExporter(), TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))

    def work():
        use_tracer(provider)
        with step("alone"):
            pass
        with span("request"), step("inside"):
            pass

    contextvars.copy_context().run(work)  # The other tests keep their own tracer.
    assert [s.name for s in exporter.get_finished_spans()] == ["inside", "request"]


def test_logs_are_json():
    record = logging.LogRecord("app", logging.INFO, "", 0, "hello", None, None)
    record.client_id = "northstar"
    entry = json.loads(JsonFormatter().format(record))
    assert (entry["message"], entry["client_id"]) == ("hello", "northstar")


def test_claude_provider_without_a_key_fails_at_startup():
    with pytest.raises(RuntimeError, match="ANTHROPIC_API_KEY"):
        create_app(make_settings(model_provider="claude", anthropic_api_key=""), checks={})


def test_short_secret_is_refused():
    with pytest.raises(ValidationError):
        make_settings(jwt_secret="short")


def test_settings_never_reveal_secrets():
    settings = make_settings(jcds_password="super-secret-value")
    assert "super-secret-value" not in repr(settings) + str(settings.model_dump())


def test_missing_database_credentials_stop_startup(monkeypatch):
    monkeypatch.delenv("ERP_JCDS_PASSWORD", raising=False)
    with pytest.raises(ValidationError, match="jcds_password"):
        Settings(_env_file=None, jwt_secret="x" * 32)


def test_committed_files_contain_no_local_secrets():
    env_file = REPO_ROOT / ".env"
    if not env_file.exists():
        pytest.skip("no local .env")
    pairs = [line.split("=", 1) for line in env_file.read_text().splitlines() if "=" in line]
    secrets = [v.strip() for k, v in pairs if ("PASSWORD" in k or "SECRET" in k) and v.strip()]
    git = shutil.which("git")
    listed = subprocess.run(  # noqa: S603 - fixed arguments
        [git, "ls-files", "-co", "--exclude-standard"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()
    assert secrets and ".env" not in listed
    for name in listed:
        content = (REPO_ROOT / name).read_bytes() if (REPO_ROOT / name).exists() else b""
        assert not any(s.encode() in content for s in secrets), name
