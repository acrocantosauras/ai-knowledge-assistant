"""Registration allow-list, daily question limit, and title generation."""

import asyncio
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.services.llm import MockProvider

PASSWORD = "TestPassword123!"
QUESTION_ENDPOINTS = [
    "/api/v1/qa/ask",
    "/api/v1/qa/ask/stream",
    "/api/v1/rag/ask",
    "/api/v1/rag/ask/stream",
]


@pytest.fixture
def set_env(monkeypatch):
    """Set APP_* environment variables as an operator would."""

    def apply(name: str, value: str) -> None:
        monkeypatch.setenv(name, value)
        get_settings.cache_clear()

    yield apply
    monkeypatch.undo()
    get_settings.cache_clear()


def _register(client: TestClient, email: str):
    return client.post(
        "/api/v1/auth/register", json={"email": email, "password": PASSWORD}
    )


def _headers(client: TestClient, email: str) -> dict[str, str]:
    _register(client, email)
    token = client.post(
        "/api/v1/auth/login", json={"email": email, "password": PASSWORD}
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _ask(client, headers, endpoint="/api/v1/qa/ask", **extra):
    return client.post(
        endpoint, headers=headers, json={"question": "anything?", **extra}
    )


# --- Registration -------------------------------------------------------------


def test_unlisted_email_cannot_register(client, set_env) -> None:
    set_env("APP_ALLOWED_EMAILS", "friend@example.com")

    response = _register(client, "stranger@example.com")

    assert response.status_code == 403, response.text
    assert "invitation" in response.json()["detail"].lower()
    login = client.post(
        "/api/v1/auth/login",
        json={"email": "stranger@example.com", "password": PASSWORD},
    )
    assert login.status_code == 401  # no account was created


def test_listed_email_can_register_ignoring_case_and_spaces(client, set_env) -> None:
    set_env("APP_ALLOWED_EMAILS", " Friend@Example.com , other@example.com ")

    assert _register(client, "friend@example.com").status_code == 201
    assert _register(client, "OTHER@example.com").status_code == 201


def test_refusal_does_not_reveal_whether_an_account_exists(client, set_env) -> None:
    assert _register(client, "earlier@example.com").status_code == 201
    set_env("APP_ALLOWED_EMAILS", "friend@example.com")

    existing = _register(client, "earlier@example.com")
    unknown = _register(client, "nobody@example.com")

    assert (existing.status_code, existing.json()) == (
        unknown.status_code,
        unknown.json(),
    )


@pytest.mark.parametrize("environment", ["production", "staging"])
def test_empty_list_closes_registration_when_deployed(
    client, monkeypatch, environment
) -> None:
    monkeypatch.setattr(get_settings(), "environment", environment)

    assert _register(client, "anyone@example.com").status_code == 403


# --- Daily question limit -----------------------------------------------------


def test_limit_is_shared_by_every_question_endpoint(client, set_env) -> None:
    set_env("APP_DAILY_QUESTION_LIMIT", "4")
    headers = _headers(client, "quota@example.com")

    for endpoint in QUESTION_ENDPOINTS:
        assert _ask(client, headers, endpoint).status_code == 200

    for endpoint in QUESTION_ENDPOINTS:
        blocked = _ask(client, headers, endpoint)
        assert blocked.status_code == 429, endpoint
        assert "Daily question limit reached (4)" in blocked.json()["detail"]


def test_limit_is_per_user(client, set_env) -> None:
    set_env("APP_DAILY_QUESTION_LIMIT", "1")
    first = _headers(client, "one@example.com")
    second = _headers(client, "two@example.com")
    assert _ask(client, first).status_code == 200
    assert _ask(client, first).status_code == 429

    assert _ask(client, second).status_code == 200


def test_deleting_chats_does_not_reset_the_count(client, set_env) -> None:
    set_env("APP_DAILY_QUESTION_LIMIT", "1")
    headers = _headers(client, "delete@example.com")
    conversation_id = _ask(client, headers).json()["conversation_id"]

    client.delete(f"/api/v1/conversations/{conversation_id}", headers=headers)

    assert _ask(client, headers).status_code == 429


def test_blocked_question_leaves_no_chat_and_calls_no_ai(
    client, set_env, monkeypatch
) -> None:
    set_env("APP_DAILY_QUESTION_LIMIT", "1")
    headers = _headers(client, "blocked@example.com")
    _ask(client, headers)

    def fail(*args, **kwargs):
        raise AssertionError("retrieval ran for a blocked question")

    monkeypatch.setattr("app.api.routes.qa.ask_question_stream", fail)
    assert _ask(client, headers, "/api/v1/qa/ask/stream").status_code == 429

    listing = client.get("/api/v1/conversations/", headers=headers).json()
    assert len(listing["conversations"]) == 1


def test_invalid_request_does_not_use_up_a_question(client, set_env) -> None:
    set_env("APP_DAILY_QUESTION_LIMIT", "1")
    headers = _headers(client, "invalid@example.com")
    empty = client.post("/api/v1/qa/ask", headers=headers, json={"question": ""})
    assert empty.status_code == 422

    assert _ask(client, headers).status_code == 200


def test_failed_answer_still_counts(client, set_env, monkeypatch) -> None:
    """A failed answer may already have cost money at the provider."""
    set_env("APP_DAILY_QUESTION_LIMIT", "1")
    headers = _headers(client, "failed@example.com")

    async def boom(**kwargs):
        raise RuntimeError("simulated provider failure")
        yield  # pragma: no cover

    with monkeypatch.context() as patched:
        patched.setattr("app.api.routes.qa.ask_question_stream", boom)
        assert _ask(client, headers, "/api/v1/qa/ask/stream").status_code == 200

    assert _ask(client, headers).status_code == 429


def test_count_resets_on_the_next_utc_day(client, set_env, monkeypatch) -> None:
    set_env("APP_DAILY_QUESTION_LIMIT", "1")
    headers = _headers(client, "reset@example.com")
    monkeypatch.setattr("app.services.usage.today_utc", lambda: date(2030, 1, 1))
    assert _ask(client, headers).status_code == 200
    assert _ask(client, headers).status_code == 429

    monkeypatch.setattr("app.services.usage.today_utc", lambda: date(2030, 1, 2))

    assert _ask(client, headers).status_code == 200


def test_simultaneous_questions_cannot_exceed_the_limit(client, set_env) -> None:
    from sqlalchemy import select

    from app.db.models.user import User
    from app.db.session import async_session_factory
    from app.services.usage import try_consume_question

    set_env("APP_DAILY_QUESTION_LIMIT", "5")
    _register(client, "race@example.com")

    async def race() -> list[bool]:
        async with async_session_factory() as session:
            user_id = await session.scalar(select(User.id))

        async def attempt() -> bool:
            async with async_session_factory() as session:
                return await try_consume_question(session, user_id, limit=5)

        return await asyncio.gather(*(attempt() for _ in range(20)))

    assert sum(asyncio.run(race())) == 5


# --- Titles --------------------------------------------------------------------


@pytest.mark.parametrize("endpoint", QUESTION_ENDPOINTS[:2])
def test_new_chat_title_needs_no_extra_ai_call(client, monkeypatch, endpoint) -> None:
    title_calls: list[str] = []
    original = MockProvider.generate

    async def spy(self, prompt, *args, **kwargs):
        title_calls.append(prompt)
        return await original(self, prompt, *args, **kwargs)

    monkeypatch.setattr(MockProvider, "generate", spy)
    headers = _headers(client, "title@example.com")
    question = "  What is our\n holiday policy for the year-end break, exactly?  "

    assert (
        client.post(endpoint, headers=headers, json={"question": question}).status_code
        == 200
    )

    [chat] = client.get("/api/v1/conversations/", headers=headers).json()[
        "conversations"
    ]
    assert chat["title"] == "What is our holiday policy for the year-end bre..."
    assert len(chat["title"]) == 50
    assert title_calls == []
