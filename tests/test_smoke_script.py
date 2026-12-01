"""Run scripts/smoke-test.sh against the real app served over HTTP.

Checks that the smoke test passes when the app works and FAILS when retrieval or
answering is broken. Needs bash and curl (skipped if they are missing).
"""

import os
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
import uvicorn
from fastapi.responses import HTMLResponse, PlainTextResponse

from app.core.metrics import generate_metrics
from app.main import create_app

ROOT = Path(__file__).resolve().parent.parent


def _find_bash() -> str | None:
    if sys.platform == "win32":
        # The "bash" on the Windows PATH may be WSL; use the one shipped with Git.
        git = shutil.which("git")
        if git:
            for parent in Path(git).resolve().parents:
                candidate = parent / "bin" / "bash.exe"
                if candidate.is_file():
                    return str(candidate)
        return None
    return shutil.which("bash")


BASH = _find_bash()
pytestmark = pytest.mark.skipif(
    BASH is None or shutil.which("curl") is None, reason="needs bash and curl"
)


def _app_with_frontend_stub():
    """The built frontend is absent in backend tests; stand in for its pages."""
    app = create_app()
    page = '<html><script src="/assets/index-test.js"></script></html>'
    for path in ("/", "/documents"):
        app.add_api_route(path, lambda: HTMLResponse(page), methods=["GET"])
    app.add_api_route(
        "/assets/index-test.js", lambda: PlainTextResponse("1"), methods=["GET"]
    )
    return app


@pytest.fixture
def base_url():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    server = uvicorn.Server(
        uvicorn.Config(
            _app_with_frontend_stub(),
            host="127.0.0.1",
            port=port,
            log_level="warning",
        )
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 30
    while not server.started:
        assert time.time() < deadline and thread.is_alive(), "server did not start"
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(timeout=30)


def _smoke(base_url: str, **env: str) -> tuple[int, list[str], str]:
    result = subprocess.run(
        [BASH, "scripts/smoke-test.sh", base_url],
        cwd=ROOT,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
        env={**os.environ, "SMOKE_SKIP_CONTAINERS": "1", **env},
    )
    failures = [line.strip() for line in result.stdout.splitlines() if "✗" in line]
    return result.returncode, failures, result.stdout


def test_passes_against_a_working_app(base_url) -> None:
    code, failures, output = _smoke(base_url)

    assert (code, failures) == (0, []), output


def test_passes_when_metrics_output_is_large(base_url, monkeypatch) -> None:
    padding = b"# filler\n" * 40_000
    monkeypatch.setattr(
        "app.api.routes.metrics.generate_metrics",
        lambda: generate_metrics() + padding,
    )

    code, failures, output = _smoke(base_url)

    assert (code, failures) == (0, []), output


def test_fails_when_retrieval_finds_nothing(base_url, monkeypatch) -> None:
    async def nothing(*args, **kwargs):
        return []

    for module in ("app.services.qa", "app.api.routes.rag"):
        monkeypatch.setattr(f"{module}.search_document_chunks_with_embeddings", nothing)

    code, failures, output = _smoke(base_url)

    assert code == 1, output
    for endpoint in ("rag/search", "rag/ask ", "rag/ask/stream", "qa/ask "):
        assert any(endpoint in failure + " " for failure in failures), (
            endpoint,
            output,
        )
    assert any("qa/ask/stream" in failure for failure in failures), output


def test_fails_when_answering_crashes_on_a_match(base_url, monkeypatch) -> None:
    """The original /rag bug: a crash only once something matched."""

    def crash(chunks):
        raise AttributeError("simulated")

    monkeypatch.setattr("app.api.routes.rag._build_context_from_chunks", crash)

    code, failures, output = _smoke(base_url)

    assert code == 1, output
    assert any("rag/ask " in failure + " " for failure in failures), output
    assert any("rag/ask/stream" in failure for failure in failures), output


def test_fails_when_the_expected_ai_provider_is_not_in_use(base_url) -> None:
    code, failures, output = _smoke(base_url, SMOKE_EXPECT_PROVIDER="openai")

    assert code == 1, output
    assert any("provider" in failure for failure in failures), output


def test_public_mode_requires_metrics_to_be_hidden(base_url) -> None:
    """Through the public address, /metrics must not be served."""
    code, failures, output = _smoke(base_url, SMOKE_PUBLIC="1")

    assert code == 1, output
    assert any("must not be public" in failure for failure in failures), output
