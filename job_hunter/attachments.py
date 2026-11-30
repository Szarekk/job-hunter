from __future__ import annotations

import base64
import io
from typing import Optional
from urllib.parse import urlparse

from docx import Document
from pypdf import PdfReader

from .http_client import HttpClient
from .models import AttachmentData

SCANNED_PDF_MIN_CHARS = 150
MAX_PDF_INLINE_BYTES = 4 * 1024 * 1024
MAX_EXTRACTED_CHARS = 10000


def extract_text_from_pdf_bytes(data: bytes, max_pages: int = 6) -> str:
    try:
        reader = PdfReader(io.BytesIO(data))
        chunks: list[str] = []
        for page in reader.pages[:max_pages]:
            txt = page.extract_text() or ""
            if txt.strip():
                chunks.append(txt.strip())
        return "\n\n".join(chunks)
    except Exception:
        return ""


def extract_text_from_docx_bytes(data: bytes) -> str:
    try:
        doc = Document(io.BytesIO(data))
        parts: list[str] = []
        for p in doc.paragraphs:
            if p.text.strip():
                parts.append(p.text.strip())
        for table in doc.tables:
            for row in table.rows:
                row_vals = [c.text.strip() for c in row.cells if c.text.strip()]
                if row_vals:
                    parts.append(" | ".join(row_vals))
        return "\n".join(parts)
    except Exception:
        return ""


def is_binary_document(data: bytes, url: str, content_type: str = "") -> bool:
    path_lower = urlparse(url).path.lower()
    ct_lower = (content_type or "").lower()
    if (
        path_lower.endswith(".pdf")
        or "application/pdf" in ct_lower
        or data[:4] == b"%PDF"
    ):
        return True
    if (
        path_lower.endswith(".docx")
        or "wordprocessingml" in ct_lower
        or (data[:4] == b"PK\x03\x04" and ("docx" in path_lower or "octet-stream" in ct_lower))
    ):
        return True
    return False


def parse_document_bytes(
    data: bytes,
    url: str,
    label: str = "",
    content_type: str = "",
) -> Optional[AttachmentData]:
    """Parse raw PDF or DOCX bytes into AttachmentData without any extra network calls."""
    if not data:
        return None

    path_lower = urlparse(url).path.lower()
    ct_lower = (content_type or "").lower()
    filename = label or path_lower.rsplit("/", 1)[-1] or "attachment"

    is_pdf = (
        path_lower.endswith(".pdf")
        or "application/pdf" in ct_lower
        or data[:4] == b"%PDF"
    )
    is_docx = (
        path_lower.endswith(".docx")
        or "wordprocessingml" in ct_lower
        or (data[:4] == b"PK\x03\x04" and not is_pdf)
    )

    if is_pdf:
        text = extract_text_from_pdf_bytes(data)
        non_ws_len = len("".join(text.split()))
        if non_ws_len < SCANNED_PDF_MIN_CHARS:
            if len(data) <= MAX_PDF_INLINE_BYTES:
                return AttachmentData(
                    url=url,
                    filename=filename,
                    mime_type="application/pdf",
                    extracted_text=text[:MAX_EXTRACTED_CHARS],
                    raw_pdf_base64=base64.b64encode(data).decode("ascii"),
                    is_scanned=True,
                )
            # Scanned PDF too large to inline and no extractable text
            return None
        return AttachmentData(
            url=url,
            filename=filename,
            mime_type="application/pdf",
            extracted_text=text[:MAX_EXTRACTED_CHARS],
            is_scanned=False,
        )

    if is_docx:
        text = extract_text_from_docx_bytes(data)
        if not text.strip():
            return None
        return AttachmentData(
            url=url,
            filename=filename,
            mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            extracted_text=text[:MAX_EXTRACTED_CHARS],
            is_scanned=False,
        )

    return None


async def fetch_attachments(
    http: HttpClient,
    attachment_links: list[tuple[str, str]],
    max_files: int = 3,
) -> list[AttachmentData]:
    results: list[AttachmentData] = []
    for url, label in attachment_links[:max_files]:
        res = await http.fetch_bytes(url, max_bytes=6 * 1024 * 1024)
        if not res.ok or not res.content:
            continue
        parsed = parse_document_bytes(
            res.content,
            res.final_url or url,
            label=label,
            content_type=res.content_type,
        )
        if parsed is not None:
            results.append(parsed)
    return results
