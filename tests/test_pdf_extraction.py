"""Real PDF text extraction through the upload API (guards pypdf upgrades)."""

from fastapi.testclient import TestClient


def _pdf(pages: list[str], compress: bool = False) -> bytes:
    """Build a small, well-formed PDF with one line of text per page."""
    import zlib

    font_id = 3 + 2 * len(pages)
    kids = " ".join(f"{3 + 2 * i} 0 R" for i in range(len(pages)))
    objects = [
        b"<</Type/Catalog/Pages 2 0 R>>",
        f"<</Type/Pages/Kids[{kids}]/Count {len(pages)}>>".encode(),
    ]
    for index, line in enumerate(pages):
        objects.append(
            (
                "<</Type/Page/Parent 2 0 R/MediaBox[0 0 300 200]"
                f"/Contents {4 + 2 * index} 0 R"
                f"/Resources<</Font<</F1 {font_id} 0 R>>>>>>"
            ).encode()
        )
        stream = f"BT /F1 14 Tf 20 100 Td ({line}) Tj ET".encode()
        extra = b""
        if compress:
            stream, extra = zlib.compress(stream), b"/Filter/FlateDecode"
        objects.append(
            b"<</Length %d%s>>\nstream\n%s\nendstream" % (len(stream), extra, stream)
        )
    objects.append(b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>")
    objects.append(b"<</Title (Office guide)/Author (Test Author)>>")

    output, offsets = b"%PDF-1.4\n", []
    for number, body in enumerate(objects, 1):
        offsets.append(len(output))
        output += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    xref = len(output)
    count = len(objects) + 1
    output += b"xref\n0 %d\n0000000000 65535 f \n" % count
    output += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    output += b"trailer\n<</Root 1 0 R/Info %d 0 R/Size %d>>\n" % (len(objects), count)
    return output + b"startxref\n%d\n%%%%EOF\n" % xref


def _upload_and_search(client: TestClient, data: bytes, query: str):
    creds = {"email": "pdf@example.com", "password": "TestPassword123!"}
    client.post("/api/v1/auth/register", json=creds)
    token = client.post("/api/v1/auth/login", json=creds).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    uploaded = client.post(
        "/api/v1/documents/upload",
        headers=headers,
        files={"file": ("guide.pdf", data, "application/pdf")},
    )
    assert uploaded.status_code == 201, uploaded.text
    found = client.post("/api/v1/rag/search", headers=headers, json={"query": query})
    return uploaded.json(), found.json()["results"]


def test_text_and_metadata_are_extracted_from_every_page(client) -> None:
    data = _pdf(["Madrid is the capital of Spain", "The wifi is called BlueHeron"])

    document, results = _upload_and_search(client, data, "called BlueHeron")

    assert "Madrid is the capital of Spain" in results[0]["content"]
    assert "The wifi is called BlueHeron" in results[0]["content"]
    metadata = document["document_metadata"]["pdf_metadata"]
    assert metadata["page_count"] == 2
    assert metadata["title"] == "Office guide"
    assert metadata["author"] == "Test Author"


def test_compressed_page_content_is_extracted(client) -> None:
    data = _pdf(["Compressed text stays readable"], compress=True)

    _, results = _upload_and_search(client, data, "stays readable")

    assert results[0]["content"] == "Compressed text stays readable"
