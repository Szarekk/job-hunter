from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass
class SourceConfig:
    name: str
    url: str
    system: str
    optional: bool = False
    max_items: int = 25
    filter_value: Optional[str] = None


@dataclass
class OfferStub:
    id: str
    title: str
    link: str
    place: str
    system: str
    source_name: str
    deadline_hint: Optional[str] = None


@dataclass
class AttachmentData:
    url: str
    filename: str
    mime_type: str
    extracted_text: str = ""
    raw_pdf_base64: Optional[str] = None
    is_scanned: bool = False


@dataclass
class OfferContent:
    stub: OfferStub
    page_text: str
    attachments: list[AttachmentData] = field(default_factory=list)
    pdf_urls: list[str] = field(default_factory=list)


@dataclass
class DecisionResult:
    passed: bool
    reject_reason: Optional[str] = None
    warnings: list[str] = field(default_factory=list)
    scores: dict[str, float] = field(default_factory=dict)
    usage: dict[str, Any] = field(default_factory=dict)


@dataclass
class OfferSummary:
    stanowisko: str
    instytucja: str
    termin: str
    wynagrodzenie: str
    wymiar_etatu: str
    kluczowe_wymagania: list[str]
    dopasowanie_i_uwagi: str
    pewnosc_dopasowania: str = "wysoka"  # "wysoka" | "do_weryfikacji" | "odrzuc"


@dataclass
class ProcessedOffer:
    content: OfferContent
    decision: DecisionResult
    summary: Optional[OfferSummary] = None
    status: str = "rejected"  # "notified" | "seeded" | "rejected" | "error"
    error: Optional[str] = None


@dataclass
class SourceRunResult:
    source: SourceConfig
    status: str  # "ok" | "empty" | "error"
    total_found: int = 0
    new_checked: int = 0
    error: Optional[str] = None
