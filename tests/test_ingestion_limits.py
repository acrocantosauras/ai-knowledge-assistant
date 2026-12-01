"""Safe ingestion: size caps, batching, all-or-nothing saves, odd input."""

import asyncio
import io
import zipfile

import pytest
from docx import Document as DocxDocument
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from sqlalchemy import func, select

from app.config import get_settings
from app.db.models.chunk_embedding import ChunkEmbedding
from app.db.models.document import Document
from app.db.models.document_chunk import DocumentChunk
from app.db.session import async_session_factory
from app.services import documents as documents_service
from app.services.provider_errors import ProviderError
from app.services.rag import EmbeddingService


@pytest.fixture
def headers(client: TestClient) -> dict[str, str]:
    creds = {"email": "ingest@example.com", "password": "TestPassword123!"}
    client.post("/api/v1/auth/register", json=creds)
    token = client.post("/api/v1/auth/login", json=creds).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _upload(client, headers, name: str, data: bytes):
    return client.post(
        "/api/v1/documents/upload",
        headers=headers,
        files={"file": (name, data, "application/octet-stream")},
    )


def _row_counts() -> tuple[int, int, int]:
    async def count():
        async with async_session_factory() as session:
            return tuple(
                [
                    await session.scalar(select(func.count()).select_from(model))
                    for model in (Document, DocumentChunk, ChunkEmbedding)
                ]
            )

    return asyncio.run(count())


# --- Size caps ---------------------------------------------------------------


def test_too_much_extracted_text_is_rejected(client, headers) -> None:
    response = _upload(client, headers, "long.txt", b"a" * 400_001)

    assert response.status_code == 413, response.text[:200]
    assert _row_counts() == (0, 0, 0)


def test_too_many_chunks_is_rejected(client, headers, monkeypatch) -> None:
    monkeypatch.setattr(get_settings(), "chunk_size", 100)
    monkeypatch.setattr(get_settings(), "chunk_overlap", 0)

    # 150,000 characters is under the text cap but makes 1,500 chunks
    response = _upload(client, headers, "many.txt", b"a" * 150_000)

    assert response.status_code == 413, response.text[:200]
    assert _row_counts() == (0, 0, 0)


def test_docx_that_expands_too_much_is_rejected(client, headers) -> None:
    document = DocxDocument()
    document.add_paragraph("small visible text")
    buffer = io.BytesIO()
    document.save(buffer)
    with zipfile.ZipFile(buffer, "a", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/padding.bin", b"\0" * (51 * 1024 * 1024))
    assert len(buffer.getvalue()) < 1024 * 1024

    response = _upload(client, headers, "bomb.docx", buffer.getvalue())

    assert response.status_code == 413, response.text[:200]


def test_docx_with_too_much_xml_is_rejected(client, headers) -> None:
    """XML is far costlier to parse than images, so it has a tighter cap."""
    document = DocxDocument()
    document.add_paragraph("small visible text")
    buffer = io.BytesIO()
    document.save(buffer)
    with zipfile.ZipFile(buffer, "a", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/extra.xml", b" " * (11 * 1024 * 1024))

    response = _upload(client, headers, "xml.docx", buffer.getvalue())

    assert response.status_code == 413, response.text[:200]


def test_pdf_with_too_many_pages_is_rejected(client, headers) -> None:
    writer = PdfWriter()
    for _ in range(501):
        writer.add_blank_page(width=72, height=72)
    buffer = io.BytesIO()
    writer.write(buffer)

    response = _upload(client, headers, "pages.pdf", buffer.getvalue())

    assert response.status_code == 413, response.text[:200]


# --- Batching and all-or-nothing saves ----------------------------------------


def test_embeddings_are_requested_in_batches(client, headers, monkeypatch) -> None:
    sizes: list[int] = []
    dimension = get_settings().embedding_dimension

    async def fake(self, texts):
        sizes.append(len(texts))
        return [[1.0] * dimension for _ in texts]

    monkeypatch.setattr(EmbeddingService, "generate_embeddings", fake)

    response = _upload(client, headers, "batch.txt", b"a" * 100_000)  # 250 chunks

    assert response.status_code == 201, response.text[:200]
    assert sizes == [100, 100, 50]
    assert _row_counts() == (1, 250, 250)


@pytest.mark.parametrize("failing_call", [1, 3])
def test_failed_embedding_leaves_nothing_saved(
    client, headers, monkeypatch, failing_call
) -> None:
    calls = 0
    dimension = get_settings().embedding_dimension

    async def flaky(self, texts):
        nonlocal calls
        calls += 1
        if calls == failing_call:
            raise ProviderError(429, "simulated provider rate limit")
        return [[1.0] * dimension for _ in texts]

    monkeypatch.setattr(EmbeddingService, "generate_embeddings", flaky)

    response = _upload(client, headers, "flaky.txt", b"a" * 100_000)

    assert response.status_code == 429, response.text[:200]
    assert _row_counts() == (0, 0, 0)


# --- Input that used to return 500 -------------------------------------------


def test_nul_characters_are_removed(client, headers) -> None:
    response = _upload(client, headers, "nul.txt", b"hello\x00 world")

    assert response.status_code == 201, response.text[:200]
    search = client.post(
        "/api/v1/rag/search", headers=headers, json={"query": "hello world"}
    )
    assert search.json()["results"][0]["content"] == "hello world"


def test_file_containing_only_nul_characters_is_rejected(client, headers) -> None:
    response = _upload(client, headers, "empty.txt", b"\x00\x00\x00")

    assert response.status_code == 422, response.text[:200]


def test_long_filename_is_shortened_and_keeps_extension(client, headers) -> None:
    response = _upload(client, headers, "n" * 300 + ".txt", b"hello")

    assert response.status_code == 201, response.text[:200]
    title = response.json()["title"]
    assert len(title) <= 255
    assert title.endswith(".txt")


# --- Responsiveness -------------------------------------------------------------


def test_text_extraction_runs_off_the_event_loop(client, headers, monkeypatch) -> None:
    ran_on_event_loop: list[bool] = []
    original = documents_service._read_text_from_upload

    def spy(file_bytes, filename):
        try:
            asyncio.get_running_loop()
            ran_on_event_loop.append(True)
        except RuntimeError:
            ran_on_event_loop.append(False)
        return original(file_bytes, filename)

    monkeypatch.setattr(documents_service, "_read_text_from_upload", spy)

    assert _upload(client, headers, "a.txt", b"hello").status_code == 201
    assert ran_on_event_loop == [False]
