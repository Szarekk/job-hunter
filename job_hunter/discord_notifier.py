from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Optional

import aiohttp

from .models import ProcessedOffer, SourceRunResult

COLOR_GREEN = 0x2ECC71
COLOR_AMBER = 0xF39C12
COLOR_RED = 0xE74C3C
COLOR_BLUE = 0x3498DB


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


class DiscordNotifier:
    """Rate-limit-safe Discord webhook client for job alerts, maintenance alerts, and weekly reports."""

    def __init__(self, session: aiohttp.ClientSession, webhook_url: Optional[str]) -> None:
        self.session = session
        self.webhook_url = webhook_url
        self._lock = asyncio.Lock()

    async def _post(self, payload: dict) -> bool:
        if not self.webhook_url:
            return False

        async with self._lock:
            for attempt in range(3):
                try:
                    async with self.session.post(
                        self.webhook_url,
                        json=payload,
                        timeout=aiohttp.ClientTimeout(total=15),
                    ) as resp:
                        if resp.status == 429:
                            retry_after = float(resp.headers.get("Retry-After", "5"))
                            await asyncio.sleep(retry_after + 0.5)
                            continue
                        if resp.status in (200, 204):
                            await asyncio.sleep(0.8)
                            return True
                        body = await resp.text()
                        print(f"[Discord] HTTP {resp.status}: {body[:200]}")
                        return False
                except Exception as exc:
                    print(f"[Discord] Błąd wysyłki (próba {attempt + 1}): {exc}")
                    await asyncio.sleep(1.5)
            return False

    async def send_offer(self, processed: ProcessedOffer) -> bool:
        stub = processed.content.stub
        summary = processed.summary
        decision = processed.decision

        needs_check = bool(decision.warnings) or (
            summary is not None and summary.pewnosc_dopasowania == "do_weryfikacji"
        )
        badge = "⚠️ DO SPRAWDZENIA" if needs_check else "✅ NOWA OFERTA"
        color = COLOR_AMBER if needs_check else COLOR_GREEN

        title_text = summary.stanowisko if summary else stub.title
        inst_text = summary.instytucja if summary else stub.place
        deadline_text = summary.termin if summary else (stub.deadline_hint or "Nie podano")
        pay_text = summary.wynagrodzenie if summary else "Nie podano"
        contract_text = summary.wymiar_etatu if summary else "Nie podano"

        fields = [
            {"name": "Instytucja", "value": _truncate(inst_text, 1024), "inline": False},
            {"name": "Termin", "value": _truncate(deadline_text, 256), "inline": True},
            {"name": "Wynagrodzenie", "value": _truncate(pay_text, 256), "inline": True},
            {"name": "Etat / Umowa", "value": _truncate(contract_text, 256), "inline": True},
        ]

        if summary and summary.kluczowe_wymagania:
            req_bullets = "\n".join(f"• {r}" for r in summary.kluczowe_wymagania)
            fields.append(
                {"name": "Kluczowe wymagania", "value": _truncate(req_bullets, 1024), "inline": False}
            )

        if summary and summary.dopasowanie_i_uwagi:
            fields.append(
                {
                    "name": "Podsumowanie AI",
                    "value": _truncate(summary.dopasowanie_i_uwagi, 1024),
                    "inline": False,
                }
            )

        if decision.warnings:
            warn_text = "\n".join(f"• {w}" for w in decision.warnings)
            fields.append(
                {"name": "⚠️ Uwagi filtra", "value": _truncate(warn_text, 1024), "inline": False}
            )

        desc_lines: list[str] = []
        for idx, pdf_url in enumerate(processed.content.pdf_urls[:3], start=1):
            desc_lines.append(f"📎 [Załącznik {idx}]({pdf_url})")
        description = " | ".join(desc_lines) if desc_lines else None

        embed: dict = {
            "title": _truncate(f"{badge}: {title_text}", 256),
            "url": stub.link,
            "color": color,
            "fields": fields,
            "footer": {"text": f"Źródło: {stub.source_name} ({stub.system})"},
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        if description:
            embed["description"] = description

        return await self._post({"embeds": [embed], "username": "Job Hunter AI"})

    async def send_maintenance_alert(self, broken_lines: list[str], fatal_error: Optional[str] = None) -> bool:
        desc_parts: list[str] = []
        if fatal_error:
            desc_parts.append(f"**Błąd krytyczny:**\n`{_truncate(fatal_error, 800)}`")
        if broken_lines:
            desc_parts.append("**Uszkodzone źródła BIP:**\n" + "\n".join(f"• {line}" for line in broken_lines[:15]))

        embed = {
            "title": "⚠️ Job Hunter wymaga konserwacji",
            "description": _truncate("\n\n".join(desc_parts), 4000),
            "color": COLOR_RED,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        return await self._post({"embeds": [embed], "username": "Job Hunter Monitor"})

    async def send_weekly_health_check(
        self,
        source_results: list[SourceRunResult],
        notified_count: int,
        rejected_breakdown: dict[str, int],
        force: bool = False,
    ) -> bool:
        if not force and datetime.now(timezone.utc).weekday() != 6:
            return False

        total_required = sum(1 for r in source_results if not r.source.optional)
        ok_required = sum(1 for r in source_results if not r.source.optional and r.status != "error")
        total_rejected = sum(rejected_breakdown.values())

        breakdown_str = (
            "\n".join(f"• `{k}`: {v}" for k, v in sorted(rejected_breakdown.items(), key=lambda x: -x[1]))
            if rejected_breakdown
            else "Brak odrzuconych w tym przebiegu"
        )

        embed = {
            "title": "✅ Niedzielny raport Job Hunter AI (ostatni przebieg)",
            "color": COLOR_BLUE if ok_required == total_required else COLOR_AMBER,
            "fields": [
                {"name": "Źródła sprawne", "value": f"{ok_required}/{total_required}", "inline": True},
                {"name": "Wysłane oferty", "value": str(notified_count), "inline": True},
                {"name": "Odrzucone przez AI", "value": str(total_rejected), "inline": True},
                {"name": "Powody odrzuceń", "value": _truncate(breakdown_str, 1024), "inline": False},
            ],
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        return await self._post({"embeds": [embed], "username": "Job Hunter Monitor"})
