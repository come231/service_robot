from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from cs_framework.api.app import build_app
from cs_framework.pipeline import PipelineConfig
from cs_framework.profiles import build_registry

TOKEN = "test-admin-secret-123456"
KB = Path(__file__).parent / "fixtures/toy_kb"
ROUTES = [
    ("GET", "/api/admin/dashboard", None),
    ("GET", "/api/admin/sessions", None),
    ("GET", "/api/admin/sessions/sample", None),
    ("DELETE", "/api/admin/sessions/sample", None),
    ("PATCH", "/api/admin/sessions/sample", {"title": "changed"}),
    ("GET", "/api/admin/models", None),
    ("GET", "/api/admin/rag", None),
    ("POST", "/api/admin/knowledge/index", {"path": str(KB)}),
    ("GET", "/api/admin/knowledge/stats", None),
    ("GET", "/api/admin/prompts", None),
    ("GET", "/api/admin/functions", None),
    ("GET", "/api/admin/skills", None),
    ("GET", "/api/admin/security-events", None),
    ("POST", "/api/admin/index", {"path": str(KB)}),
]


@pytest.fixture
def app(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CS_ADMIN_TOKEN", TOKEN)
    app = build_app(kb_path=str(KB), registry=build_registry(with_models=False),
                    config=PipelineConfig(vectorstore="memory"), checkpointer_kind="memory")
    app.state.pipeline.memory.append("sample", "user", "hello")
    return app


@pytest.mark.parametrize("method,path,body", ROUTES)
@pytest.mark.parametrize("authorization,expected", [(None, 401), ("Basic abc", 401), ("Bearer wrong", 403)])
def test_each_management_route_rejects_unauthorized(app, method, path, body, authorization, expected):
    with TestClient(app) as client:
        response = client.request(method, path, json=body,
                                  headers={"Authorization": authorization} if authorization else {})
    assert response.status_code == expected
    assert TOKEN not in response.text
    if expected == 401:
        assert response.headers["www-authenticate"] == "Bearer"


@pytest.mark.parametrize("method,path,body", ROUTES)
def test_correct_bearer_reaches_management_handler(app, method, path, body):
    with TestClient(app) as client:
        response = client.request(method, path, json=body, headers={"Authorization": f"Bearer {TOKEN}"})
    assert response.status_code == 200, response.text
    assert TOKEN not in response.text


def test_route_inventory_is_complete(app):
    actual = {(method.upper(), path.replace("{thread_id}", "sample"))
              for path, operations in app.openapi()["paths"].items() if path.startswith("/api/admin")
              for method in operations if method in {"get", "post", "patch", "delete"}}
    assert actual == {(method, path) for method, path, _ in ROUTES}


@pytest.mark.parametrize("token", [None, "", "   "])
def test_unconfigured_management_is_disabled(monkeypatch, tmp_path, token):
    monkeypatch.chdir(tmp_path)
    if token is None:
        monkeypatch.delenv("CS_ADMIN_TOKEN", raising=False)
    else:
        monkeypatch.setenv("CS_ADMIN_TOKEN", token)
    app = build_app(kb_path=str(KB), registry=build_registry(with_models=False),
                    config=PipelineConfig(vectorstore="memory"), checkpointer_kind="memory")
    with TestClient(app) as client:
        assert client.get("/api/admin/dashboard", headers={"Authorization": f"Bearer {TOKEN}"}).status_code == 503


def test_request_injection_is_not_a_query_parameter_and_public_routes_work(app):
    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200
        response = client.post("/api/chat", json={"message": "营业时间"})
        assert response.status_code == 200
        schema = client.get("/openapi.json").json()
    for path, operations in schema["paths"].items():
        if path.startswith("/api/admin"):
            for operation in operations.values():
                assert not any(p["name"] == "request" for p in operation.get("parameters", []))


def test_index_errors_do_not_echo_exception_credentials(app, monkeypatch):
    def fail_index(*args, **kwargs):
        raise RuntimeError("private-password-should-not-be-returned")
    monkeypatch.setattr(app.state.pipeline, "index", fail_index)
    with TestClient(app) as client:
        response = client.post("/api/admin/knowledge/index", json={"path": str(KB)},
                               headers={"Authorization": f"Bearer {TOKEN}"})
    assert response.status_code == 500
    assert "private-password" not in response.text


def test_security_events_do_not_return_arbitrary_arguments(app):
    from cs_framework.tools import SecurityEvent
    app.state.gateway.security_events.append(SecurityEvent("identity_spoofing", "untrusted-secret-name", TOKEN))
    with TestClient(app) as client:
        response = client.get("/api/admin/security-events", headers={"Authorization": f"Bearer {TOKEN}"})
    assert response.status_code == 200
    assert TOKEN not in response.text
    assert "untrusted-secret-name" not in response.text
