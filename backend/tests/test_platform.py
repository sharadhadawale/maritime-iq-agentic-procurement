import asyncio
import json
import logging
import shutil
import subprocess

import pytest
from conftest import make_settings
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from pydantic import ValidationError

from app.config import REPO_ROOT, Settings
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
