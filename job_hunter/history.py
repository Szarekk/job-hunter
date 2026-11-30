from __future__ import annotations

import json
import os
import time
from typing import Any, Optional


class HistoryStore:
    """Persistent store for seen offers and consecutive source failure counters (v2 schema, v1-compatible)."""

    def __init__(self, path: str) -> None:
        self.path = path
        self.version = 2
        self.source_failures: dict[str, int] = {}
        self.offers: dict[str, dict[str, Any]] = {}

    def load(self, reset: bool = False) -> None:
        if reset or not os.path.exists(self.path):
            self.source_failures = {}
            self.offers = {}
            return

        with open(self.path, "r", encoding="utf-8") as f:
            raw = json.load(f)

        if isinstance(raw, dict) and raw.get("version") == 2 and isinstance(raw.get("offers"), dict):
            self.source_failures = {
                str(k): int(v) for k, v in raw.get("source_failures", {}).items()
            }
            self.offers = raw["offers"]
        elif isinstance(raw, dict):
            # Migrate v1 format: {url: unix_timestamp}
            self.source_failures = {}
            self.offers = {
                str(url): {
                    "first_seen": int(ts) if isinstance(ts, (int, float)) else int(time.time()),
                    "status": "legacy",
                    "title": "",
                    "source": "",
                    "reject_reason": None,
                    "scores": {},
                }
                for url, ts in raw.items()
            }

    def should_skip(self, offer_id: str) -> bool:
        entry = self.offers.get(offer_id)
        if not entry:
            return False
        # Retry offers that previously failed transiently
        return entry.get("status") != "error"

    def record_offer(
        self,
        offer_id: str,
        status: str,
        title: str,
        source: str,
        reject_reason: Optional[str] = None,
        scores: Optional[dict[str, float]] = None,
    ) -> None:
        existing = self.offers.get(offer_id, {})
        self.offers[offer_id] = {
            "first_seen": existing.get("first_seen", int(time.time())),
            "updated_at": int(time.time()),
            "status": status,
            "title": title,
            "source": source,
            "reject_reason": reject_reason,
            "scores": {k: round(float(v), 4) for k, v in (scores or {}).items()},
        }

    def record_source_outcome(self, source_url: str, ok: bool) -> int:
        if ok:
            self.source_failures[source_url] = 0
            return 0
        count = self.source_failures.get(source_url, 0) + 1
        self.source_failures[source_url] = count
        return count

    def save(self) -> None:
        payload = {
            "version": self.version,
            "source_failures": self.source_failures,
            "offers": self.offers,
        }
        tmp_path = f"{self.path}.tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)
        os.replace(tmp_path, self.path)
