from __future__ import annotations

import asyncio
import hashlib
import io
import zipfile
from pathlib import Path
from uuid import UUID

from fastapi import HTTPException, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import get_settings
from app.db.models.document import Document
from app.db.models.document_chunk import DocumentChunk
from app.db.models.user import User
from app.services.rag import (
    ChunkingConfig,
    chunk_text,
    create_document_chunks,
    create_embeddings_for_chunks,
    get_embedding_service,
)

SUPPORTED_MIME_TYPES = {
    "application/pdf",
    "text/plain",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}
SUPPORTED_EXTENSIONS = {
    ".pdf",
    ".txt",
    ".docx",
}
MAX_FILE_SIZE_BYTES = 10 * 1024 * 1024
# A DOCX is a zip archive; cap what it may expand to before parsing it.
MAX_DOCX_UNCOMPRESSED_BYTES = 50 * 1024 * 1024
# XML is far costlier to parse than embedded images, so it has its own cap.
MAX_DOCX_XML_BYTES = 10 * 1024 * 1024
MAX_PDF_PAGES = 500
MAX_FILENAME_LENGTH = 255  # width of documents.title


def _too_large(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail=detail
    )


def _clean_text(value: str) -> str:
    """Remove what PostgreSQL cannot store: NUL and unpaired surrogates."""
    return value.replace("\x00", "").encode("utf-8", "ignore").decode("utf-8")


def _clean_metadata(metadata: dict) -> dict:
    return {
        key: _clean_text(value) if isinstance(value, str) else value
        for key, value in metadata.items()
    }


def _normalize_filename(filename: str) -> str:
    name = _clean_text(Path(filename).name) or "upload"
    if len(name) <= MAX_FILENAME_LENGTH:
        return name
    suffix = Path(name).suffix[:20]
    return name[: MAX_FILENAME_LENGTH - len(suffix)] + suffix


def _check_extracted_size(char_count: int) -> None:
    limit = get_settings().max_extracted_chars
    if char_count > limit:
        raise _too_large(
            f"Document has too much text. Maximum is {limit:,} characters."
        )


def _detect_content_type(filename: str, declared_type: str | None) -> str:
    lower_name = filename.lower()
    if lower_name.endswith(".pdf"):
        return "application/pdf"
    if lower_name.endswith(".txt"):
        return "text/plain"
    if lower_name.endswith(".docx"):
        return "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    return declared_type or "application/octet-stream"


def _validate_file(file: UploadFile) -> None:
    filename = _normalize_filename(file.filename or "")
    extension = Path(filename).suffix.lower()
    content_type = _detect_content_type(filename, file.content_type)

    is_supported_ext = extension in SUPPORTED_EXTENSIONS
    is_supported_mime = content_type in SUPPORTED_MIME_TYPES
    if not is_supported_ext and not is_supported_mime:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="Unsupported file type. Supported: PDF, TXT, and DOCX.",
        )

    if file.size is not None and file.size > MAX_FILE_SIZE_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="File too large. Maximum size is 10 MB.",
        )


def _read_text_from_upload(file_bytes: bytes, filename: str) -> str:
    suffix = Path(filename).suffix.lower()
    if suffix == ".txt":
        return file_bytes.decode("utf-8")
    if suffix == ".pdf":
        try:
            from pypdf import PdfReader
        except ImportError as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="PDF support is unavailable in this environment.",
            ) from exc

        reader = PdfReader(io.BytesIO(file_bytes))
        if len(reader.pages) > MAX_PDF_PAGES:
            raise _too_large(f"PDF has too many pages. Maximum is {MAX_PDF_PAGES}.")
        pages = []
        total_chars = 0
        for page in reader.pages:
            pages.append(page.extract_text() or "")
            total_chars += len(pages[-1])
            _check_extracted_size(total_chars)  # stop early on huge documents
        return "\n".join(pages)
    if suffix == ".docx":
        try:
            from docx import Document as DocxDocument
        except ImportError as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="DOCX support is unavailable in this environment.",
            ) from exc

        with zipfile.ZipFile(io.BytesIO(file_bytes)) as archive:
            entries = archive.infolist()
        expanded = sum(entry.file_size for entry in entries)
        xml_bytes = sum(
            entry.file_size
            for entry in entries
            if entry.filename.lower().endswith((".xml", ".rels"))
        )
        if expanded > MAX_DOCX_UNCOMPRESSED_BYTES or xml_bytes > MAX_DOCX_XML_BYTES:
            raise _too_large("DOCX file expands to too much data.")

        doc = DocxDocument(io.BytesIO(file_bytes))
        return "\n".join(paragraph.text for paragraph in doc.paragraphs)

    raise HTTPException(
        status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
        detail="Unsupported file type. Supported: PDF, TXT, and DOCX.",
    )


def extract_pdf_metadata(file_bytes: bytes) -> dict:
    """Extract metadata from PDF file."""
    try:
        from pypdf import PdfReader
    except ImportError:
        return {}

    try:
        reader = PdfReader(io.BytesIO(file_bytes))
        meta = reader.metadata
        if not meta:
            return {}

        return {
            "author": meta.get("/Author", ""),
            "creator": meta.get("/Creator", ""),
            "producer": meta.get("/Producer", ""),
            "subject": meta.get("/Subject", ""),
            "title": meta.get("/Title", ""),
            "creation_date": meta.get("/CreationDate", ""),
            "modification_date": meta.get("/ModDate", ""),
            "page_count": len(reader.pages),
        }
    except Exception:
        return {}


def extract_docx_metadata(file_bytes: bytes) -> dict:
    """Extract metadata from DOCX file."""
    try:
        from docx import Document as DocxDocument
        from docx.opc.coreprops import CoreProperties
    except ImportError:
        return {}

    try:
        doc = DocxDocument(io.BytesIO(file_bytes))
        props: CoreProperties = doc.core_properties

        return {
            "author": props.author or "",
            "category": props.category or "",
            "comments": props.comments or "",
            "content_status": props.content_status or "",
            "created": props.created.isoformat() if props.created else "",
            "identifier": props.identifier or "",
            "keywords": props.keywords or "",
            "language": props.language or "",
            "last_modified_by": props.last_modified_by or "",
            "modified": props.modified.isoformat() if props.modified else "",
            "revision": props.revision or "",
            "subject": props.subject or "",
            "title": props.title or "",
            "version": props.version or "",
            "paragraph_count": len(doc.paragraphs),
        }
    except Exception:
        return {}


def extract_text_metadata(text: str) -> dict:
    """Extract basic metadata from text content."""
    lines = text.splitlines()
    words = text.split()
    return {
        "line_count": len(lines),
        "word_count": len(words),
        "char_count": len(text),
    }


def _extract(file_bytes: bytes, filename: str) -> tuple[str, dict]:
    """Parse the file. CPU-bound: call it in a worker thread."""
    try:
        text = _clean_text(_read_text_from_upload(file_bytes, filename))
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Uploaded file could not be parsed.",
        ) from exc
    if not text.strip():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Uploaded file does not contain readable text.",
        )
    _check_extracted_size(len(text))

    suffix = Path(filename).suffix.lower()
    if suffix == ".pdf":
        return text, {"pdf_metadata": _clean_metadata(extract_pdf_metadata(file_bytes))}
    if suffix == ".docx":
        return text, {
            "docx_metadata": _clean_metadata(extract_docx_metadata(file_bytes))
        }
    return text, {"text_metadata": extract_text_metadata(text)}


async def upload_document(
    session: AsyncSession,
    user: User,
    file: UploadFile,
) -> Document:
    if file.filename is None or not file.filename.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A file is required.",
        )

    _validate_file(file)

    file_bytes = await file.read(MAX_FILE_SIZE_BYTES + 1)
    if len(file_bytes) > MAX_FILE_SIZE_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="File too large. Maximum size is 10 MB.",
        )
    if not file_bytes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file is empty.",
        )

    filename = _normalize_filename(file.filename)
    # Pass the shortened name: it keeps the extension that selects the parser.
    text, type_metadata = await asyncio.to_thread(_extract, file_bytes, filename)

    settings = get_settings()
    chunk_config = ChunkingConfig(
        chunk_size=settings.chunk_size,
        overlap=settings.chunk_overlap,
    )
    chunk_count = len(chunk_text(text, chunk_config.chunk_size, chunk_config.overlap))
    if chunk_count > settings.max_chunks_per_document:
        raise _too_large(
            "Document is too long. Maximum is "
            f"{settings.max_chunks_per_document:,} sections."
        )

    checksum = hashlib.sha256(file_bytes).hexdigest()
    excerpt = text[:200].strip().replace("\n", " ")

    content_type = _detect_content_type(filename, file.content_type)

    file_metadata = {
        "filename": filename,
        "content_length": len(file_bytes),
        "mime_type": content_type,
        "extracted_chars": len(text),
        "excerpt": excerpt,
        **type_metadata,
    }

    doc = Document(
        user_id=user.id,
        title=filename,
        source_type="upload",
        source_uri=None,
        content_type=content_type,
        status="processed",
        checksum=checksum,
        content=text,
        document_metadata=file_metadata,
    )
    session.add(doc)
    await session.flush()

    # Document, chunks and embeddings are saved in one transaction: if any
    # step fails, the request's session rolls back and nothing is kept.
    chunks = await create_document_chunks(session, doc, text, chunk_config)

    # Generate embeddings for chunks
    embedding_service = get_embedding_service()
    await create_embeddings_for_chunks(session, chunks, embedding_service)

    await session.commit()
    await session.refresh(doc)
    return doc


async def get_document_by_id(
    session: AsyncSession,
    document_id: UUID,
    user_id: UUID,
) -> Document | None:
    result = await session.execute(
        select(Document).where(Document.id == document_id, Document.user_id == user_id)
    )
    return result.scalar_one_or_none()


async def list_user_documents(
    session: AsyncSession, user_id: UUID, limit: int = 50, offset: int = 0
) -> tuple[list[Document], int]:
    """List documents belonging to the specified user."""
    query = (
        select(Document)
        .where(Document.user_id == user_id)
        .order_by(Document.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    documents = list((await session.execute(query)).scalars())

    # Count all user documents
    count_query = select(func.count(Document.id)).where(Document.user_id == user_id)
    total = (await session.execute(count_query)).scalar()

    return documents, total


async def get_document(
    session: AsyncSession, user_id: UUID, document_id: UUID
) -> Document | None:
    """Fetch the document object if it exists."""
    query = (
        select(Document)
        .where(Document.id == document_id, Document.user_id == user_id)
        .options(selectinload(Document.chunks))
    )
    return (await session.execute(query)).scalar()


async def delete_document(
    session: AsyncSession, user_id: UUID, document_id: UUID
) -> bool:
    """Delete a document and its associated chunks."""
    doc = await get_document(session, user_id, document_id)

    if not doc:
        return False  # No document to delete

    chunks_query = select(DocumentChunk).where(DocumentChunk.document_id == document_id)
    chunks = list((await session.execute(chunks_query)).scalars())
    for chunk in chunks:
        await session.delete(chunk)

    await session.delete(doc)
    await session.commit()
    return True
