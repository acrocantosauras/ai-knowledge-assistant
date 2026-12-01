"""The QA stream must tell the client which conversation it is writing to."""

import json

from fastapi.testclient import TestClient


def _headers(client: TestClient) -> dict[str, str]:
    creds = {"email": "chat@example.com", "password": "TestPassword123!"}
    client.post("/api/v1/auth/register", json=creds)
    token = client.post("/api/v1/auth/login", json=creds).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _ask(client, headers, question, conversation_id=None) -> list[dict]:
    response = client.post(
        "/api/v1/qa/ask/stream",
        headers=headers,
        json={"question": question, "conversation_id": conversation_id},
    )
    assert response.status_code == 200
    return [
        json.loads(line[6:])
        for line in response.text.splitlines()
        if line.startswith("data: ")
    ]


def _conversations(client, headers) -> list[dict]:
    return client.get("/api/v1/conversations/", headers=headers).json()["conversations"]


def test_every_event_carries_the_saved_conversation_id(client: TestClient) -> None:
    headers = _headers(client)

    events = _ask(client, headers, "first question")

    [conversation] = _conversations(client, headers)
    assert {e.get("conversation_id") for e in events} == {conversation["id"]}


def test_follow_up_with_that_id_stays_in_one_conversation(client: TestClient) -> None:
    headers = _headers(client)
    first = _ask(client, headers, "first question")

    _ask(client, headers, "second question", first[0].get("conversation_id"))

    [conversation] = _conversations(client, headers)
    assert conversation["message_count"] == 4


def test_failed_answer_keeps_the_conversation_usable(
    client: TestClient, monkeypatch
) -> None:
    headers = _headers(client)

    async def boom(**kwargs):
        raise RuntimeError("simulated provider failure")
        yield  # pragma: no cover

    with monkeypatch.context() as patched:
        patched.setattr("app.api.routes.qa.ask_question_stream", boom)
        events = _ask(client, headers, "this answer fails")

    assert events[-1]["type"] == "error"
    conversation_id = events[-1].get("conversation_id")
    [conversation] = _conversations(client, headers)
    assert conversation["id"] == conversation_id
    assert conversation["message_count"] == 1  # the question was kept

    retry = _ask(client, headers, "try again", conversation_id)
    assert not [e for e in retry if e["type"] == "error"]
