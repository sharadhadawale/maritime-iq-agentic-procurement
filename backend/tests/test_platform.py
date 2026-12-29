import asyncio
import json
import logging
import socket

import pytest
from conftest import make_settings
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from pydantic import ValidationError

from app.health import open_tcp
from app.main import create_app
from app.model_gateway import ModelRequest
from app.observability import JsonFormatter


async def ok():
    return None


async def broken():
    raise ConnectionError("password=hunter2")


async def hangs():
    await asyncio.sleep(60)


def test_live(client):
    assert client.get("/health/live").json() == {"status": "alive"}


def test_ready_when_all_dependencies_are_up(settings):
    client = TestClient(create_app(settings, checks={"mongodb": ("ping", ok)}))
    response = client.get("/health/ready")
    assert response.status_code == 200
    assert response.json()["status"] == "ready"


def test_not_ready_reports_each_dependency_without_leaking():
    checks = {"mongodb": ("ping", ok), "postgres": ("tcp", broken), "rabbitmq": ("tcp", hangs)}
    client = TestClient(create_app(make_settings(health_timeout_seconds=0.1), checks=checks))
    response = client.get("/health/ready")
    assert response.status_code == 503
    states = {d["name"]: d["status"] for d in response.json()["dependencies"]}
    assert states == {"mongodb": "up", "postgres": "down", "rabbitmq": "down"}
    assert "hunter2" not in response.text


def test_tcp_check_against_a_real_socket():
    with socket.create_server(("127.0.0.1", 0)) as server:
        asyncio.run(open_tcp("127.0.0.1", server.getsockname()[1]))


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


def test_logs_are_json():
    record = logging.LogRecord("app", logging.INFO, "", 0, "hello", None, None)
    record.client_id = "northstar"
    entry = json.loads(JsonFormatter().format(record))
    assert (entry["message"], entry["client_id"]) == ("hello", "northstar")


def test_mock_model_is_deterministic_and_labelled(settings):
    provider = create_app(settings, checks={}).state.model_provider

    def ask(client_id: str):
        request = ModelRequest(client_id=client_id, purpose="summary", prompt="Hi")
        return asyncio.run(provider.complete(request))

    assert ask("northstar") == ask("northstar")
    assert ask("northstar").text != ask("bluewake").text
    assert ask("northstar").mocked is True


def test_unbuilt_claude_provider_fails_at_startup():
    with pytest.raises(RuntimeError, match="P5"):
        create_app(make_settings(model_provider="claude"), checks={})


def test_short_secret_is_refused():
    with pytest.raises(ValidationError):
        make_settings(jwt_secret="short")
