"""Logs must stay useful without containing private data or secrets."""

import asyncio
import io
import logging
import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import text

from app.config import Settings
from app.db.session import async_engine, async_session_factory
from app.main import create_app

DOC_MARKER = "PRIVATE-DOC-salary-9931"
EMAIL_MARKER = "private.person@example.com"
PASSWORD = "Private-password-5521"


@pytest.fixture
def logs():
    """Everything written to the logs, formatted as a real handler would."""
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter("%(levelname)s %(name)s %(message)s"))
    root = logging.getLogger()
    root.addHandler(handler)
    yield stream
    root.removeHandler(handler)


@pytest.fixture
def quiet_client():
    """Returns the 500 response instead of re-raising into the test."""
    with TestClient(create_app(), raise_server_exceptions=False) as client:
        yield client


def _sql(*statements: str) -> None:
    async def run():
        async with async_session_factory() as session:
            for statement in statements:
                await session.execute(text(statement))
            await session.commit()

    asyncio.run(run())


def _headers(client) -> dict[str, str]:
    creds = {"email": "logs@example.com", "password": PASSWORD}
    client.post("/api/v1/auth/register", json=creds)
    token = client.post("/api/v1/auth/login", json=creds).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _assert_private_data_absent(output: str) -> None:
    for secret in (DOC_MARKER, EMAIL_MARKER, "$argon2", PASSWORD):
        assert secret not in output, f"{secret!r} reached the logs"


def test_failed_document_insert_does_not_log_its_text(quiet_client, logs) -> None:
    headers = _headers(quiet_client)
    # PostgreSQL's error detail for this includes the whole failing row.
    _sql("ALTER TABLE documents ADD CONSTRAINT force_failure CHECK (false)")

    response = quiet_client.post(
        "/api/v1/documents/upload",
        headers=headers,
        files={"file": ("a.txt", f"{DOC_MARKER} text".encode(), "text/plain")},
    )

    assert response.status_code == 500
    output = logs.getvalue()
    _assert_private_data_absent(output)
    # Still enough to diagnose: which request, which error, where.
    assert "POST /api/v1/documents/upload" in output
    assert "IntegrityError" in output
    assert "sqlstate=23514" in output
    assert "documents.py" in output


def test_database_message_quoting_user_data_is_not_logged(quiet_client, logs) -> None:
    # The error message itself (not just query parameters) carries the data.
    _sql(
        "CREATE FUNCTION leak() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN "
        "RAISE EXCEPTION 'rejected % %', NEW.email, NEW.password_hash; END $$",
        "CREATE TRIGGER leak BEFORE INSERT ON users "
        "FOR EACH ROW EXECUTE FUNCTION leak()",
    )
    try:
        response = quiet_client.post(
            "/api/v1/auth/register",
            json={"email": EMAIL_MARKER, "password": PASSWORD},
        )
        assert response.status_code == 500
        _assert_private_data_absent(logs.getvalue())
        assert "sqlstate=P0001" in logs.getvalue()
    finally:
        _sql("DROP TRIGGER leak ON users", "DROP FUNCTION leak()")


def test_any_logger_drops_exception_messages_but_keeps_the_chain(logs) -> None:
    """Covers the server's own 'Exception in ASGI application' log too."""
    try:
        try:
            raise KeyError(DOC_MARKER)
        except KeyError as inner:
            raise ValueError(f"bad value {EMAIL_MARKER}") from inner
    except ValueError:
        logging.getLogger("uvicorn.error").exception("Exception in ASGI application")

    output = logs.getvalue()
    _assert_private_data_absent(output)
    assert "KeyError" in output and "ValueError" in output
    assert "test_log_privacy.py" in output


def test_grouped_exceptions_are_redacted(logs) -> None:
    try:
        raise ExceptionGroup(DOC_MARKER, [ValueError(EMAIL_MARKER)])
    except ExceptionGroup:
        logging.getLogger("some.library").exception("failed")

    _assert_private_data_absent(logs.getvalue())
    assert "ValueError" in logs.getvalue()


def test_engine_hides_query_parameters() -> None:
    assert async_engine.sync_engine.hide_parameters is True


def test_invalid_configuration_error_shows_no_values() -> None:
    with pytest.raises(ValidationError) as caught:
        Settings(
            _env_file=None,
            environment="production",
            jwt_secret_key="FAKE-JWT-SECRET",
            metrics_token="FAKE-METRICS-TOKEN-VALUE",
            openai_api_key="FAKE-PROVIDER-KEY",
        )

    message = str(caught.value)
    assert "APP_JWT_SECRET_KEY must be at least 32 characters" in message
    assert "FAKE-" not in message
    assert "input_value" not in message


def test_redis_failure_reports_only_the_error_type(monkeypatch) -> None:
    from app.core import redis as redis_module

    class Broken:
        async def ping(self):
            raise ConnectionError("redis://user:FAKE-REDIS-PASSWORD@host failed")

    async def client():
        return Broken()

    monkeypatch.setattr(redis_module, "is_redis_configured", lambda: True)
    monkeypatch.setattr(redis_module, "get_redis_client", client)

    result = asyncio.run(redis_module.check_redis_health())

    assert result == {"status": "error", "error": "ConnectionError"}


def test_debug_level_does_not_log_what_is_sent_to_the_ai_provider(logs) -> None:
    """The provider SDK logs full request bodies at DEBUG."""
    import httpx
    import openai

    from app.logging_config import configure_logging

    def reply(request):
        return httpx.Response(
            200,
            json={
                "object": "list",
                "model": "m",
                "data": [{"object": "embedding", "index": 0, "embedding": [0.1]}],
                "usage": {"prompt_tokens": 1, "total_tokens": 1},
            },
        )

    async def call():
        client = openai.AsyncOpenAI(
            api_key="sk-test-not-real",
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(reply)),
        )
        await client.embeddings.create(model="m", input=[DOC_MARKER])

    root = logging.getLogger()
    previous = root.level
    root.setLevel(logging.DEBUG)  # as APP_LOG_LEVEL=DEBUG would
    try:
        configure_logging(Settings(_env_file=None, log_level="DEBUG"))
        asyncio.run(call())
    finally:
        root.setLevel(previous)

    _assert_private_data_absent(logs.getvalue())


def test_sdk_debug_switch_cannot_reenable_payload_logging() -> None:
    """Fresh process, so the SDK is first imported the way the app does it."""
    program = (
        "import logging; from app.config import Settings; "
        "from app.logging_config import configure_logging; "
        "configure_logging(Settings(_env_file=None, log_level='DEBUG')); "
        "import openai; "
        "print(logging.getLogger('openai._base_client').isEnabledFor(logging.DEBUG))"
    )
    source = str(Path(__file__).resolve().parent.parent / "src")
    result = subprocess.run(
        [sys.executable, "-c", program],
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, "OPENAI_LOG": "debug", "PYTHONPATH": source},
    )

    assert result.stdout.strip() == "False"
