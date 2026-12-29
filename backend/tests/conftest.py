import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

SECRET = "test-only-secret-" + "x" * 32


def make_settings(**overrides) -> Settings:
    values = {
        "environment": "test",
        "jwt_secret": SECRET,
        "model_provider": "mock",
        "rabbitmq_password": "unit-test",
        "jcds_password": "unit-test",
        "registry_northstar_password": "unit-test",
        "registry_bluewake_password": "unit-test",
        "sql_northstar_password": "unit-test",
        "sql_bluewake_password": "unit-test",
    }
    return Settings(_env_file=None, **(values | overrides))


@pytest.fixture
def settings():
    return make_settings()


@pytest.fixture
def client(settings):
    return TestClient(create_app(settings, checks={}))


@pytest.fixture
def sign_in(client):
    def _sign_in(user_id: str) -> dict[str, str]:
        response = client.post("/api/v1/demo/token", json={"user_id": user_id})
        assert response.status_code == 200
        return {"Authorization": f"Bearer {response.json()['access_token']}"}

    return _sign_in
