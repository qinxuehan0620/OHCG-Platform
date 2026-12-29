"""安全与健壮性回归：安全响应头、跨站修改防护、请求限制、错误脱敏、405/413。"""

from __future__ import annotations

import pytest


def test_security_headers_on_page_and_api(client):
    for path in ("/", "/api/health", "/api/state"):
        response = client.get(path)
        assert response.status_code == 200
        assert response.headers["X-Content-Type-Options"] == "nosniff"
        assert response.headers["X-Frame-Options"] == "SAMEORIGIN"
        assert response.headers["Referrer-Policy"] == "no-referrer"
        csp = response.headers["Content-Security-Policy"]
        assert "default-src 'self'" in csp
        assert "script-src 'self'" in csp
        assert "object-src 'none'" in csp
        assert "frame-ancestors 'self'" in csp
        assert "Permissions-Policy" in response.headers
    assert "no-store" in client.get("/api/state").headers["Cache-Control"]
    assert "no-cache" in client.get("/").headers["Cache-Control"]


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "http://evil.example"},
        {"Origin": "null"},
        {"Sec-Fetch-Site": "cross-site"},
        {"Sec-Fetch-Site": "same-site"},
    ],
)
def test_cross_origin_state_changes_are_blocked(client, headers):
    response = client.post("/api/reset", json={"mode": "draft"}, headers=headers)
    assert response.status_code == 403
    assert response.get_json()["error"]["code"] == "CROSS_ORIGIN_BLOCKED"
    # 跨站请求不得产生任何状态变化
    state = client.get("/api/state").get_json()
    assert state["project"]["cards"][1]["state"] == "generated"


def test_same_origin_and_non_browser_clients_can_mutate(client):
    same_origin = client.post("/api/reset", json={"mode": "draft"}, headers={"Origin": "http://localhost"})
    assert same_origin.status_code == 200
    assert same_origin.get_json()["project"]["cards"][1]["state"] == "draft"
    # 非浏览器/API 客户端不带 Origin/Sec-Fetch-Site：仍可调用（本原型无账号体系）
    plain = client.post("/api/reset", json={"mode": "ready"})
    assert plain.status_code == 200
    assert plain.get_json()["active_report"]["status"] == "awaiting_writeback"


def test_cross_origin_read_is_not_blocked_by_csrf_guard(client):
    response = client.get("/api/state", headers={"Origin": "http://evil.example", "Sec-Fetch-Site": "cross-site"})
    assert response.status_code == 200


def test_oversized_request_is_rejected_with_json_413(client):
    payload = {"scenario": "jitter", "padding": "x" * (1024 * 1024 + 64)}
    response = client.post("/api/cards/current-trend/tuning/analyze", json=payload)
    assert response.status_code == 413
    assert response.get_json()["error"]["code"] == "PAYLOAD_TOO_LARGE"


def test_method_not_allowed_returns_json(client):
    response = client.get("/api/reset")
    assert response.status_code == 405
    assert response.get_json()["error"]["code"] == "METHOD_NOT_ALLOWED"


def test_unexpected_error_does_not_leak_internal_details(app, monkeypatch):
    service = app.extensions["ohcg"]
    secret = "SUPER_SECRET_INTERNAL_TOKEN"

    def boom():
        raise RuntimeError(secret)

    monkeypatch.setattr(service, "snapshot", boom)
    app.config["TESTING"] = False
    try:
        response = app.test_client().get("/api/state")
    finally:
        app.config["TESTING"] = True
    assert response.status_code == 500
    text = response.get_data(as_text=True)
    assert secret not in text
    error = response.get_json()["error"]
    assert error["code"] == "INTERNAL_ERROR"
    assert error["message"] == "服务内部错误，请查看服务端日志"
    assert "details" not in error
