from __future__ import annotations

import json
import os
import time
from typing import Any, Optional

MAX_ERROR_RETRIES = 3


class HistoryStore:
    """Persistent store for seen offers and source health counters (v2 schema, v1-compatible)."""

    def __init__(self, path: str, max_error_retries: int = MAX_ERROR_RETRIES) -> None:
        self.path = path
        self.version = 2
        self.max_error_retries = max_error_retries
        self.source_failures: dict[str, int] = {}
        self.source_empty_streaks: dict[str, int] = {}
        self.source_seen_items: dict[str, bool] = {}
        self.offers: dict[str, dict[str, Any]] = {}

    def load(self, reset: bool = False) -> None:
        if reset or not os.path.exists(self.path):
            self.source_failures = {}
            self.source_empty_streaks = {}
            self.source_seen_items = {}
            self.offers = {}
            return

        with open(self.path, "r", encoding="utf-8") as f:
            raw = json.load(f)

        if isinstance(raw, dict) and raw.get("version") == 2 and isinstance(raw.get("offers"), dict):
            self.source_failures = {
                str(k): int(v) for k, v in raw.get("source_failures", {}).items()
            }
            self.source_empty_streaks = {
                str(k): int(v) for k, v in raw.get("source_empty_streaks", {}).items()
            }
            self.source_seen_items = {
                str(k): bool(v) for k, v in raw.get("source_seen_items", {}).items()
            }
            self.offers = raw["offers"]
        elif isinstance(raw, dict):
            # Migrate v1 format: {url: unix_timestamp}
            self.source_failures = {}
            self.source_empty_streaks = {}
            self.source_seen_items = {}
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

    def merge_legacy_urls(self, legacy_map: dict[str, Any]) -> int:
        """Merge v1 {url: timestamp} entries without overwriting existing v2 records."""
        added = 0
        for url, ts in legacy_map.items():
            url_str = str(url)
            if url_str in self.offers:
                continue
            self.offers[url_str] = {
                "first_seen": int(ts) if isinstance(ts, (int, float)) else int(time.time()),
                "status": "legacy",
                "title": "",
                "source": "",
                "reject_reason": None,
                "scores": {},
            }
            added += 1
        return added

    def should_skip(self, offer_id: str) -> bool:
        entry = self.offers.get(offer_id)
        if not entry:
            return False
        if entry.get("status") == "error":
            # Retry transient errors up to max_error_retries times, then stop burning tokens
            return int(entry.get("error_count", 1)) >= self.max_error_retries
        return True

    def record_offer(
        self,
        offer_id: str,
        status: str,
        title: str,
        source: str,
        reject_reason: Optional[str] = None,
        scores: Optional[dict[str, float]] = None,
        summary_note: Optional[str] = None,
    ) -> None:
        existing = self.offers.get(offer_id, {})
        prev_errors = int(existing.get("error_count", 0))
        error_count = (prev_errors + 1) if status == "error" else 0
        record: dict[str, Any] = {
            "first_seen": existing.get("first_seen", int(time.time())),
            "updated_at": int(time.time()),
            "status": status,
            "title": title,
            "source": source,
            "reject_reason": reject_reason,
            "scores": {k: round(float(v), 4) for k, v in (scores or {}).items()},
        }
        if summary_note:
            record["summary_note"] = summary_note
        if error_count:
            record["error_count"] = error_count
        self.offers[offer_id] = record

    def record_source_outcome(self, source_url: str, ok: bool, item_count: int = 0) -> tuple[int, int]:
        """Returns (consecutive_error_streak, consecutive_empty_streak_if_previously_nonempty)."""
        if not ok:
            err_streak = self.source_failures.get(source_url, 0) + 1
            self.source_failures[source_url] = err_streak
            return err_streak, self.source_empty_streaks.get(source_url, 0)

        self.source_failures[source_url] = 0
        if item_count > 0:
            self.source_seen_items[source_url] = True
            self.source_empty_streaks[source_url] = 0
            return 0, 0

        # Source returned 200 OK with 0 items
        if self.source_seen_items.get(source_url, False):
            empty_streak = self.source_empty_streaks.get(source_url, 0) + 1
            self.source_empty_streaks[source_url] = empty_streak
            return 0, empty_streak
        return 0, 0

    def save(self) -> None:
        payload = {
            "version": self.version,
            "source_failures": self.source_failures,
            "source_empty_streaks": self.source_empty_streaks,
            "source_seen_items": self.source_seen_items,
            "offers": self.offers,
        }
        tmp_path = f"{self.path}.tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)
        os.replace(tmp_path, self.path)
