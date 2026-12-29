from datetime import UTC, datetime, timedelta

import jwt
import pytest
from conftest import SECRET, make_settings
from fastapi.testclient import TestClient

from app.main import create_app
from app.security import AUDIENCE, ISSUER, TenantContext


def token(**overrides) -> dict[str, str]:
    claims = {
        "sub": "nina.northstar",
        "roles": ["client_staff"],
        "clients": ["northstar"],
        "iss": ISSUER,
        "aud": AUDIENCE,
        "exp": datetime.now(UTC) + timedelta(minutes=5),
    }
    secret = overrides.pop("secret", SECRET)
    return {"Authorization": f"Bearer {jwt.encode(claims | overrides, secret, 'HS256')}"}


@pytest.mark.parametrize(
    ("user", "expected"),
    [
        ("nina.northstar", ["northstar"]),
        ("ben.bluewake", ["bluewake"]),
        ("joan.jcds", ["bluewake", "northstar"]),
    ],
)
def test_user_sees_only_authorized_clients(client, sign_in, user, expected):
    body = client.get("/api/v1/me", headers=sign_in(user)).json()
    assert [c["id"] for c in body["clients"]] == expected


def test_authorized_client_is_selected(client, sign_in):
    headers = sign_in("nina.northstar") | {"X-Client-ID": "northstar"}
    response = client.get("/api/v1/client-context", headers=headers)
    assert response.status_code == 200
    assert response.json()["id"] == "northstar"


@pytest.mark.parametrize("other", ["bluewake", "does-not-exist", "northstar'; DROP"])
def test_other_clients_are_refused_identically(client, sign_in, other):
    headers = sign_in("nina.northstar") | {"X-Client-ID": other}
    response = client.get("/api/v1/client-context", headers=headers)
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "client_not_authorized"


def test_client_must_be_chosen(client, sign_in):
    response = client.get("/api/v1/client-context", headers=sign_in("nina.northstar"))
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "client_required"


def test_valid_handmade_token_is_accepted(client):
    assert client.get("/api/v1/me", headers=token()).status_code == 200


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer nonsense"},
        token(secret="another-secret-" + "y" * 32),
        token(exp=datetime.now(UTC) - timedelta(minutes=1)),
        token(aud="another-api"),
        token(iss="someone-else"),
    ],
    ids=["missing", "garbage", "forged", "expired", "wrong-audience", "wrong-issuer"],
)
def test_bad_tokens_are_rejected(client, headers):
    assert client.get("/api/v1/me", headers=headers).status_code == 401


def test_demo_sign_in_does_not_exist_in_production():
    client = TestClient(create_app(make_settings(environment="production"), checks={}))
    assert client.post("/api/v1/demo/token", json={"user_id": "joan.jcds"}).status_code == 404
    assert client.get("/api/v1/demo/users").status_code == 404


def test_tenant_names_and_cache_keys_do_not_overlap():
    a, b = TenantContext("northstar"), TenantContext("bluewake")
    assert a.registry_database == "registry_northstar"
    assert a.registry_database != b.registry_database
    assert a.cache_key("supplier", "1") != b.cache_key("supplier", "1")
    assert a.cache_key("a:b", "c") != a.cache_key("a", "b:c")
    assert a.cache_key("a|1:b") != a.cache_key("a", "b")


@pytest.mark.parametrize("bad", ["", "../admin", "North", "a b", "northstar\n"])
def test_tenant_context_rejects_unsafe_ids(bad):
    with pytest.raises(ValueError):
        TenantContext(bad)
