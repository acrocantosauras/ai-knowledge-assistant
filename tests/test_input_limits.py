"""Bad or oversized input gets a 4xx; metrics stay bounded; headers are set."""

import json
import re

import pytest
from fastapi.testclient import TestClient

from app.main import create_app

PASSWORD = "TestPassword123!"


@pytest.fixture
def client():
    with TestClient(create_app(), raise_server_exceptions=False) as test_client:
        yield test_client


@pytest.fixture
def headers(client) -> dict[str, str]:
    creds = {"email": "limits@example.com", "password": PASSWORD}
    client.post("/api/v1/auth/register", json=creds)
    token = client.post("/api/v1/auth/login", json=creds).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _conversation(client, headers) -> str:
    response = client.post(
        "/api/v1/conversations/", headers=headers, json={"title": "t"}
    )
    return response.json()["id"]


def _rejected(response) -> None:
    assert 400 <= response.status_code < 500, (
        response.status_code,
        response.text[:300],
    )


# --- Identifiers and paging -----------------------------------------------------


@pytest.mark.parametrize("method", ["get", "delete"])
def test_invalid_document_id(client, headers, method) -> None:
    _rejected(getattr(client, method)("/api/v1/documents/not-a-uuid", headers=headers))


@pytest.mark.parametrize("path", ["/api/v1/documents/", "/api/v1/conversations/"])
@pytest.mark.parametrize(
    "query",
    ["limit=-1", "limit=0", "limit=101", "offset=-1", "offset=99999999999999999999"],
)
def test_paging_out_of_range(client, headers, path, query) -> None:
    _rejected(client.get(f"{path}?{query}", headers=headers))


@pytest.mark.parametrize("path", ["/api/v1/documents/", "/api/v1/conversations/"])
def test_paging_in_range_still_works(client, headers, path) -> None:
    assert client.get(f"{path}?limit=100&offset=0", headers=headers).status_code == 200


@pytest.mark.parametrize("value", ["a%00b", "x" * 51])
def test_bad_status_filter(client, headers, value) -> None:
    _rejected(
        client.get(f"/api/v1/conversations/?status_filter={value}", headers=headers)
    )


# --- Text that cannot be stored, and blank questions ------------------------------


def _raw(client, method, url, headers, body: str):
    return client.request(
        method,
        url,
        headers={**headers, "Content-Type": "application/json"},
        content=body.encode(),
    )


@pytest.mark.parametrize("bad", [r"a\u0000b", r"a\ud800b"])
@pytest.mark.parametrize(
    ("method", "url", "template"),
    [
        ("POST", "/api/v1/conversations/", '{"title": "%s"}'),
        ("POST", "/api/v1/conversations/", '{"metadata": {"k": ["%s"]}}'),
        ("POST", "/api/v1/conversations/", '{"metadata": {"%s": 1}}'),
        ("POST", "/api/v1/qa/ask", '{"question": "%s"}'),
        ("POST", "/api/v1/qa/ask/stream", '{"question": "%s"}'),
        ("POST", "/api/v1/rag/search", '{"query": "%s"}'),
        ("POST", "/api/v1/rag/ask", '{"question": "%s"}'),
        ("PATCH", "/api/v1/users/me/preferences", '{"custom": {"k": "%s"}}'),
    ],
)
def test_unstorable_characters(client, headers, method, url, template, bad) -> None:
    _rejected(_raw(client, method, url, headers, template % bad))


@pytest.mark.parametrize("bad", [r"a\u0000b", r"a\ud800b"])
def test_unstorable_display_name(client, bad) -> None:
    body = (
        '{"email": "n@example.com", "password": "TestPassword123!", '
        f'"display_name": "{bad}"}}'
    )
    _rejected(_raw(client, "POST", "/api/v1/auth/register", {}, body))


@pytest.mark.parametrize("number", ["NaN", "Infinity"])
def test_non_finite_numbers(client, headers, number) -> None:
    body = '{"metadata": {"k": ' + number + "}}"
    _rejected(_raw(client, "POST", "/api/v1/conversations/", headers, body))


def test_deeply_nested_json(client, headers) -> None:
    body = '{"metadata": {"k": ' + "[" * 5000 + "]" * 5000 + "}}"
    _rejected(_raw(client, "POST", "/api/v1/conversations/", headers, body))


@pytest.mark.parametrize(
    "url", ["/api/v1/qa/ask", "/api/v1/qa/ask/stream", "/api/v1/rag/ask"]
)
def test_blank_question(client, headers, url) -> None:
    response = client.post(url, headers=headers, json={"question": "   \n "})
    assert response.status_code == 422, response.text[:200]


def test_validation_errors_do_not_echo_the_input(client) -> None:
    response = client.post(
        "/api/v1/auth/register",
        json={"email": "not-an-email", "password": "Secret-9"},
    )
    assert response.status_code == 422
    assert "Secret-9" not in response.text
    assert "not-an-email" not in response.text
    assert response.json()["detail"][0]["msg"]
    assert response.json()["detail"][0]["loc"]


# --- Sizes --------------------------------------------------------------------


@pytest.mark.parametrize(
    "message",
    [
        {"role": "system", "content": "hi"},
        {"role": "user", "content": "z" * 20_001},
        {"role": "user", "content": "hi", "token_count": 10**30},
        {"role": "user", "content": "hi", "metadata": {"b": "z" * 10_001}},
    ],
)
def test_message_limits(client, headers, message) -> None:
    conversation_id = _conversation(client, headers)
    _rejected(
        client.post(
            f"/api/v1/conversations/{conversation_id}/messages",
            headers=headers,
            json=message,
        )
    )


def test_normal_message_is_still_accepted(client, headers) -> None:
    conversation_id = _conversation(client, headers)
    response = client.post(
        f"/api/v1/conversations/{conversation_id}/messages",
        headers=headers,
        json={"role": "user", "content": "z" * 20_000, "metadata": {"a": 1}},
    )
    assert response.status_code == 201, response.text[:200]


@pytest.mark.parametrize(
    "update",
    [
        {"custom": {"blob": "z" * 10_001}},
        {"unexpected_key": "z" * 10_001},
        {"theme": "z" * 51},
    ],
)
def test_preference_limits(client, headers, update) -> None:
    _rejected(
        client.patch("/api/v1/users/me/preferences", headers=headers, json=update)
    )


def test_custom_preferences_from_two_updates_are_both_saved(client, headers) -> None:
    for update in ({"custom": {"a": 1}}, {"custom": {"b": 2}}):
        client.patch("/api/v1/users/me/preferences", headers=headers, json=update)

    saved = client.get("/api/v1/users/me/preferences", headers=headers).json()

    assert saved["custom"] == {"a": 1, "b": 2}


def test_preferences_cannot_grow_without_bound(client, headers) -> None:
    codes = [
        client.patch(
            "/api/v1/users/me/preferences",
            headers=headers,
            json={"custom": {f"k{i}": "z" * 8_000}},
        ).status_code
        for i in range(4)
    ]
    assert codes == [200, 200, 422, 422]


def test_conversation_metadata_cannot_grow_without_bound(client, headers) -> None:
    conversation_id = _conversation(client, headers)
    codes = [
        client.put(
            f"/api/v1/conversations/{conversation_id}",
            headers=headers,
            json={"metadata": {f"k{i}": "z" * 8_000}},
        ).status_code
        for i in range(4)
    ]
    assert codes == [200, 200, 422, 422]


@pytest.mark.parametrize("url", ["/api/v1/auth/login", "/api/v1/conversations/"])
def test_large_json_body_is_refused(client, url) -> None:
    response = client.post(url, content=b"x" * (256 * 1024 + 1))
    assert response.status_code == 413, response.status_code


def test_oversized_upload_is_refused_before_authentication(client) -> None:
    response = client.post(
        "/api/v1/documents/upload",
        files={"file": ("big.txt", b"x" * (12 * 1024 * 1024), "text/plain")},
    )
    assert response.status_code == 413, response.status_code


def test_body_without_declared_length_is_still_limited(client) -> None:
    def chunks():
        for _ in range(40):
            yield b"x" * 10_000

    response = client.post("/api/v1/auth/login", content=chunks())

    assert response.status_code == 413, response.status_code


def test_small_streamed_body_still_works(client) -> None:
    body = json.dumps({"email": "s@example.com", "password": PASSWORD}).encode()
    response = client.post(
        "/api/v1/auth/register",
        content=iter([body[:10], body[10:]]),
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 201, response.text


def test_refusal_keeps_cors_and_security_headers(client) -> None:
    response = client.post(
        "/api/v1/auth/login",
        content=b"x" * 300_000,
        headers={"Origin": "http://localhost:3000"},
    )
    assert response.status_code == 413
    assert response.headers["access-control-allow-origin"] == "http://localhost:3000"
    assert response.headers["x-content-type-options"] == "nosniff"


# --- Metrics ------------------------------------------------------------------


def _labels(client, name: str) -> set[str]:
    return set(re.findall(rf'{name}="([^"]*)"', client.get("/metrics").text))


def test_metric_labels_are_bounded(client, headers) -> None:
    before = _labels(client, "endpoint")
    for i in range(25):
        client.get(f"/api/v1/nope-{i}")
        client.post(f"/random-{i}/deeper")
        client.get(f"/assets/missing-{i}.js")
        client.get(f"/api/v1/documents/junk-{i}", headers=headers)
        client.request(f"WEIRD{i}", "/health")

    endpoints = _labels(client, "endpoint")
    new = endpoints - before

    assert len(new) <= 4, new
    assert not [e for e in endpoints if re.search(r"(nope|random|junk|missing)-", e)]
    assert "/api/v1/documents/{id}" in endpoints
    assert not [m for m in _labels(client, "method") if m.startswith("WEIRD")]


# --- Security headers ------------------------------------------------------------


@pytest.mark.parametrize("path", ["/health", "/api/v1/documents/", "/no-such-page"])
def test_security_headers(client, path) -> None:
    response = client.get(path)

    assert response.headers.get("x-content-type-options") == "nosniff"
    assert response.headers.get("x-frame-options") == "DENY"
    assert response.headers.get("referrer-policy") == "no-referrer"
    policy = response.headers.get("content-security-policy", "")
    assert "default-src 'self'" in policy
    assert "script-src 'self';" in policy
    assert "frame-ancestors 'none'" in policy


def test_development_api_docs_are_not_broken_by_the_policy(client) -> None:
    response = client.get("/docs")
    assert response.status_code == 200
    assert "content-security-policy" not in response.headers
