from datetime import UTC, datetime, timedelta

import jwt
import pytest
from conftest import SECRET, make_settings
from fastapi.testclient import TestClient

from app.main import create_app
from app.security import AUDIENCE, ISSUER
from app.tenancy import TenantContext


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


def test_token_for_a_client_that_no_longer_exists_is_refused(client):
    headers = token(clients=["retired"]) | {"X-Client-ID": "retired"}
    assert client.get("/api/v1/client-context", headers=headers).status_code == 403


# These are refused before any database is contacted, so they need no services.
REFUSED = [
    ("nina.northstar", "/api/v1/suppliers", "bluewake", 403, "client_not_authorized"),
    ("nina.northstar", "/api/v1/suppliers/SUP-003", "bluewake", 403, "client_not_authorized"),
    ("nina.northstar", "/api/v1/registration-requests", "bluewake", 403, "client_not_authorized"),
    ("ben.bluewake", "/api/v1/purchase-transactions", "northstar", 403, "client_not_authorized"),
    ("joan.jcds", "/api/v1/purchase-transactions", "northstar", 403, "role_not_allowed"),
    ("sam.supplier", "/api/v1/suppliers", "northstar", 403, "role_not_allowed"),
    ("nina.northstar", "/api/v1/portal/transactions", "northstar", 403, "role_not_allowed"),
    ("nina.northstar", "/api/v1/suppliers/SUP-1'--", "northstar", 422, "validation_error"),
    ("nina.northstar", "/api/v1/purchase-transactions?limit=0", "northstar", 422, None),
    ("nina.northstar", "/api/v1/purchase-transactions?limit=101", "northstar", 422, None),
]


@pytest.mark.parametrize(("user", "path", "client_id", "status", "code"), REFUSED)
def test_requests_refused_before_data_access(client, sign_in, user, path, client_id, status, code):
    response = client.get(path, headers=sign_in(user) | {"X-Client-ID": client_id})
    assert response.status_code == status
    if code:
        assert response.json()["error"]["code"] == code


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/suppliers",
        "/api/v1/registration-requests",
        "/api/v1/purchase-transactions",
        "/api/v1/portal/transactions",
    ],
)
def test_data_needs_a_signed_token(client, path):
    # V3.1 trusted these headers. V3.3 must not.
    headers = {"X-Tenant-ID": "northstar", "X-Client-ID": "northstar", "X-User-ID": "boss"}
    assert client.get(path, headers=headers).status_code == 401


def test_supplier_role_without_a_linked_supplier_is_refused(client):
    headers = token(roles=["supplier"], clients=[])
    response = client.get("/api/v1/portal/transactions", headers=headers)
    assert response.json()["error"]["code"] == "supplier_not_linked"
