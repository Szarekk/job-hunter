from __future__ import annotations

import base64
import io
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

        path_lower = urlparse(res.final_url or url).path.lower()
        ct_lower = (res.content_type or "").lower()
        filename = label or path_lower.rsplit("/", 1)[-1] or "attachment"

        is_pdf = (
            path_lower.endswith(".pdf")
            or "application/pdf" in ct_lower
            or res.content[:4] == b"%PDF"
        )
        is_docx = (
            path_lower.endswith(".docx")
            or "wordprocessingml" in ct_lower
        )

        if is_pdf:
            text = extract_text_from_pdf_bytes(res.content)
            non_ws_len = len("".join(text.split()))
            if non_ws_len < SCANNED_PDF_MIN_CHARS and len(res.content) <= MAX_PDF_INLINE_BYTES:
                results.append(
                    AttachmentData(
                        url=url,
                        filename=filename,
                        mime_type="application/pdf",
                        extracted_text=text[:MAX_EXTRACTED_CHARS],
                        raw_pdf_base64=base64.b64encode(res.content).decode("ascii"),
                        is_scanned=True,
                    )
                )
            else:
                results.append(
                    AttachmentData(
                        url=url,
                        filename=filename,
                        mime_type="application/pdf",
                        extracted_text=text[:MAX_EXTRACTED_CHARS],
                        is_scanned=False,
                    )
                )
        elif is_docx:
            text = extract_text_from_docx_bytes(res.content)
            results.append(
                AttachmentData(
                    url=url,
                    filename=filename,
                    mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    extracted_text=text[:MAX_EXTRACTED_CHARS],
                    is_scanned=False,
                )
            )

    return results
