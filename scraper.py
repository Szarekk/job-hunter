from __future__ import annotations

import argparse
import asyncio
from collections import Counter
from dataclasses import asdict
from datetime import date
import json
import os
import re
from typing import Any, Optional

from urllib.parse import urlparse

import aiohttp

from job_hunter.ai_filter import GeminiFilter, REASON_LABELS
from job_hunter.attachments import fetch_attachments, is_binary_document, parse_document_bytes
from job_hunter.discord_notifier import DiscordNotifier
from job_hunter.history import HistoryStore
from job_hunter.http_client import HttpClient
from job_hunter.models import (
    DecisionResult,
    OfferContent,
    OfferStub,
    ProcessedOffer,
    SourceConfig,
    SourceRunResult,
)
from job_hunter.parsers import (
    extract_detail_text_and_attachments,
    extract_zus_filter_form,
    parse_list_page,
)

URLS_CONFIG_PATH = "config/urls.json"
PROFILE_CONFIG_PATH = "config/candidate_profile.json"
HISTORY_PATH = "history.json"


def load_sources(path: str) -> list[SourceConfig]:
    with open(path, "r", encoding="utf-8") as f:
        raw = json.load(f)
    return [
        SourceConfig(
            name=entry.get("name") or entry["url"],
            url=entry["url"],
            system=entry["system"],
            optional=bool(entry.get("optional", False)),
            max_items=int(entry.get("max_items", 25)),
            filter_value=entry.get("filter_value"),
        )
        for entry in raw
    ]


def load_profile(path: str) -> dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


async def fetch_source_offers(
    http: HttpClient,
    source: SourceConfig,
) -> tuple[SourceRunResult, list[OfferStub]]:
    res = await http.fetch_text(source.url)
    if not res.ok:
        return (
            SourceRunResult(source=source, status="error", error=res.error),
            [],
        )

    html_to_parse = res.text
    final_url = res.final_url or source.url

    # ZUS requires submitting the branch filter form to list only the Białystok branch
    if source.system == "zus" and source.filter_value:
        form_info = extract_zus_filter_form(res.text, final_url, source.filter_value)
        if not form_info:
            return (
                SourceRunResult(
                    source=source,
                    status="error",
                    error="ZUS branch filter form not found (refusing to scrape nationwide list)",
                ),
                [],
            )
        action_url, form_data = form_info
        post_res = await http.post_form(action_url, form_data)
        if not post_res.ok:
            return (
                SourceRunResult(source=source, status="error", error=post_res.error),
                [],
            )
        html_to_parse = post_res.text
        final_url = post_res.final_url or final_url

    stubs = parse_list_page(html_to_parse, source, final_url)

    # Auto-descend into current-year subpages on Wrota BIPs (e.g. "Nabory w 2026 roku")
    # In January also include previous year so late-December postings are not missed.
    if source.system == "wrota" and stubs:
        today = date.today()
        target_years = {str(today.year)}
        if today.month == 1:
            target_years.add(str(today.year - 1))
        years_alt = "|".join(sorted(target_years))
        year_folder_pat = re.compile(rf"^(nabory\s+w\s+|rok\s+)?({years_alt})(\s+r\.?|\s+roku?)?$", re.I)
        expanded: list[OfferStub] = []
        seen: set[str] = set()
        for stub in stubs:
            if year_folder_pat.match(stub.title.strip()):
                sub_res = await http.fetch_text(stub.link)
                if sub_res.ok:
                    sub_stubs = parse_list_page(sub_res.text, source, sub_res.final_url or stub.link)
                    for ss in sub_stubs:
                        if ss.id not in seen:
                            seen.add(ss.id)
                            expanded.append(ss)
                continue
            if stub.id not in seen:
                seen.add(stub.id)
                expanded.append(stub)
        stubs = expanded[: source.max_items]

    status = "ok" if stubs else "empty"
    return (
        SourceRunResult(source=source, status=status, total_found=len(stubs)),
        stubs,
    )


async def build_offer_content(http: HttpClient, stub: OfferStub) -> tuple[Optional[OfferContent], Optional[str]]:
    """Fetch offer page or direct PDF/DOCX document once and extract text + attachments."""
    link_path = urlparse(stub.link).path.lower()
    if link_path.endswith((".pdf", ".docx")):
        doc_res = await http.fetch_bytes(stub.link, max_bytes=6 * 1024 * 1024)
        if not doc_res.ok or not doc_res.content:
            return None, doc_res.error or "Failed to download direct document"
        doc_url = doc_res.final_url or stub.link
        att = parse_document_bytes(doc_res.content, doc_url, label=stub.title, content_type=doc_res.content_type)
        if not att:
            return None, "Direct document had no readable text (or scanned PDF >4 MB)"
        return OfferContent(stub=stub, page_text="", attachments=[att], pdf_urls=[doc_url]), None

    detail_res = await http.fetch_text(stub.link)
    if not detail_res.ok:
        return None, detail_res.error

    final_url = detail_res.final_url or stub.link
    if is_binary_document(detail_res.content, final_url, detail_res.content_type):
        att = parse_document_bytes(
            detail_res.content, final_url, label=stub.title, content_type=detail_res.content_type
        )
        if not att:
            return None, "Direct binary document had no readable text (or scanned PDF >4 MB)"
        return OfferContent(stub=stub, page_text="", attachments=[att], pdf_urls=[final_url]), None

    page_text, att_links = extract_detail_text_and_attachments(detail_res.text, final_url)
    attachments = await fetch_attachments(http, att_links, max_files=2)
    pdf_urls = [u for u, _ in att_links[:5]]
    return OfferContent(stub=stub, page_text=page_text, attachments=attachments, pdf_urls=pdf_urls), None


async def evaluate_single_offer(
    http: HttpClient,
    ai: GeminiFilter,
    stub: OfferStub,
    seed_mode: bool,
) -> ProcessedOffer:
    content, err = await build_offer_content(http, stub)
    if err or content is None:
        return ProcessedOffer(
            content=OfferContent(stub=stub, page_text=""),
            decision=DecisionResult(passed=False, reject_reason="fetch_error"),
            status="error",
            error=err or "Failed to load offer content",
        )

    try:
        decision = await ai.evaluate_decision(content)
    except Exception as exc:
        return ProcessedOffer(
            content=content,
            decision=DecisionResult(passed=False, reject_reason="ai_error"),
            status="error",
            error=str(exc),
        )

    if not decision.passed:
        return ProcessedOffer(
            content=content,
            decision=decision,
            status="rejected",
        )

    summary = await ai.summarize_offer(content, decision)
    if summary.pewnosc_dopasowania == "odrzuc":
        decision.passed = False
        decision.reject_reason = "summary_veto"
        return ProcessedOffer(
            content=content,
            decision=decision,
            summary=summary,
            status="rejected",
        )
    return ProcessedOffer(
        content=content,
        decision=decision,
        summary=summary,
        status="seeded" if seed_mode else "notified",
    )


async def run_pipeline(args: argparse.Namespace) -> int:
    sources = load_sources(args.urls_config)
    profile = load_profile(args.profile_config)

    history = HistoryStore(args.history)
    history.load(reset=args.reset_history)

    if args.recheck_source:
        needle = args.recheck_source.lower()
        to_remove = [k for k in history.offers if needle in k.lower()]
        for k in to_remove:
            del history.offers[k]
        print(f"Usunięto {len(to_remove)} wpisów z historii dla '--recheck-source {args.recheck_source}'.", flush=True)

    send_discord = not (args.dry_run or args.seed)
    save_history = not args.dry_run
    webhook_url = os.getenv("DISCORD_WEBHOOK") if send_discord else None

    if send_discord and not webhook_url:
        raise RuntimeError(
            "Brak zmiennej środowiskowej DISCORD_WEBHOOK! "
            "Ustaw sekret DISCORD_WEBHOOK albo uruchom z flagą --dry-run lub --seed."
        )

    connector = aiohttp.TCPConnector(limit=20)
    async with aiohttp.ClientSession(connector=connector) as session:
        http = HttpClient(session, max_concurrency=10, timeout_seconds=20, max_retries=2)
        notifier = DiscordNotifier(session, webhook_url)

        try:
            ai = GeminiFilter(session, profile, max_concurrency=2)

            # 1. Fetch all source listing pages concurrently
            source_tasks = [fetch_source_offers(http, src) for src in sources]
            fetched = await asyncio.gather(*source_tasks)

            source_results: list[SourceRunResult] = []
            new_stubs: list[OfferStub] = []
            archived_stubs: list[OfferStub] = []
            seen_in_run: set[str] = set()

            for sr, stubs in fetched:
                source_results.append(sr)
                seed_cap = 15 if sr.source.system == "bialystok" else 6
                source_ai_count = 0
                for stub in stubs:
                    if stub.id in seen_in_run or history.should_skip(stub.id):
                        continue
                    seen_in_run.add(stub.id)
                    if args.seed and source_ai_count >= seed_cap:
                        archived_stubs.append(stub)
                        continue
                    new_stubs.append(stub)
                    source_ai_count += 1
                    sr.new_checked += 1

            for stub in archived_stubs:
                history.record_offer(
                    offer_id=stub.id,
                    status="seeded_archive",
                    title=stub.title,
                    source=stub.source_name,
                    reject_reason="seed_archive_tail",
                )

            if args.limit and args.limit > 0:
                new_stubs = new_stubs[: args.limit]

            ok_sources = sum(1 for r in source_results if r.status != "error")
            print(
                f"Źródła: {ok_sources}/{len(source_results)} dostępne. "
                f"Nowych linków do analizy AI: {len(new_stubs)} "
                f"(zarchiwizowanych bez AI w trybie seed: {len(archived_stubs)}).",
                flush=True,
            )

            # 2. Fetch details + attachments + evaluate AI for all new offers
            completed = 0
            total_to_check = len(new_stubs)
            offer_sem = asyncio.Semaphore(4)

            async def _run_one(stub: OfferStub) -> ProcessedOffer:
                nonlocal completed
                async with offer_sem:
                    try:
                        res = await asyncio.wait_for(
                            evaluate_single_offer(
                                http=http,
                                ai=ai,
                                stub=stub,
                                seed_mode=args.seed,
                            ),
                            timeout=360,
                        )
                    except asyncio.TimeoutError:
                        res = ProcessedOffer(
                            content=OfferContent(stub=stub, page_text=""),
                            decision=DecisionResult(passed=False, reject_reason="timeout"),
                            status="error",
                            error="Offer evaluation timed out (>360s)",
                        )
                    except Exception as exc:
                        res = ProcessedOffer(
                            content=OfferContent(stub=stub, page_text=""),
                            decision=DecisionResult(passed=False, reject_reason="unexpected_error"),
                            status="error",
                            error=f"{type(exc).__name__}: {exc}",
                        )

                # Send Discord notification outside wait_for so a timeout never causes duplicates
                if send_discord and res.status == "notified":
                    sent = await notifier.send_offer(res)
                    if not sent:
                        res.status = "error"
                        res.error = "Discord webhook delivery failed"

                completed += 1
                if completed % 10 == 0 or completed == total_to_check:
                    print(
                        f"Postęp: {completed}/{total_to_check} "
                        f"(ostatnia: {res.status} / {res.decision.reject_reason or 'PASS'} — {stub.title[:50]})",
                        flush=True,
                    )
                return res

            offer_tasks = [_run_one(stub) for stub in new_stubs]
            processed_offers: list[ProcessedOffer] = list(await asyncio.gather(*offer_tasks))

            # 3. Record results in history
            rejected_counts: Counter[str] = Counter()
            passed_offers: list[ProcessedOffer] = []
            error_offers: list[ProcessedOffer] = []

            for po in processed_offers:
                stub = po.content.stub
                veto_note = (
                    po.summary.dopasowanie_i_uwagi
                    if po.decision.reject_reason == "summary_veto" and po.summary
                    else None
                )
                history.record_offer(
                    offer_id=stub.id,
                    status=po.status,
                    title=stub.title,
                    source=stub.source_name,
                    reject_reason=po.decision.reject_reason,
                    scores=po.decision.scores,
                    summary_note=veto_note,
                )
                if po.status in ("notified", "seeded"):
                    passed_offers.append(po)
                elif po.status == "rejected":
                    rejected_counts[po.decision.reject_reason or "unknown"] += 1
                else:
                    error_offers.append(po)

            # 4. Track source health & check maintenance alert threshold
            broken_alert_lines: list[str] = []
            required_sources = [r for r in source_results if not r.source.optional]
            failed_required_now = [r for r in required_sources if r.status == "error"]

            for sr in source_results:
                err_streak, empty_streak = history.record_source_outcome(
                    sr.source.url,
                    ok=(sr.status != "error"),
                    item_count=sr.total_found,
                )
                if not sr.source.optional:
                    if sr.status == "error" and (
                        err_streak >= 2
                        or len(failed_required_now) > max(1, int(0.25 * len(required_sources)))
                    ):
                        broken_alert_lines.append(
                            f"{sr.source.name} ({sr.source.url}) — {sr.error} [awarii z rzędu: {err_streak}]"
                        )
                    elif empty_streak >= 14:
                        broken_alert_lines.append(
                            f"{sr.source.name} ({sr.source.url}) — 0 wyników od {empty_streak} dni z rzędu (możliwa zmiana HTML)"
                        )

            if save_history:
                history.save()

            if send_discord:
                if broken_alert_lines:
                    await notifier.send_maintenance_alert(broken_alert_lines)
                await notifier.send_weekly_health_check(
                    source_results=source_results,
                    notified_count=len(passed_offers),
                    rejected_breakdown=dict(rejected_counts),
                )

            # 5. Console summary & optional JSON report
            print(
                f"Zakończono: {len(passed_offers)} dopasowanych, "
                f"{sum(rejected_counts.values())} odrzuconych, "
                f"{len(error_offers)} błędów."
            )
            if rejected_counts:
                print("Powody odrzuceń:")
                for reason, cnt in rejected_counts.most_common():
                    print(f"  - {reason}: {cnt} ({REASON_LABELS.get(reason, reason)})")

            vetoed_offers = [
                po for po in processed_offers
                if po.status == "rejected" and po.decision.reject_reason == "summary_veto"
            ]
            if vetoed_offers:
                print("\n=== ZAWETOWANE W STAGE 2 (summary_veto) ===")
                for idx, po in enumerate(vetoed_offers, start=1):
                    note = po.summary.dopasowanie_i_uwagi if po.summary else ""
                    print(
                        f"{idx}. {po.content.stub.title} | {po.content.stub.source_name}\n"
                        f"   Powód AI: {note}\n"
                        f"   Link: {po.content.stub.link}"
                    )

            if passed_offers:
                print("\n=== DOPASOWANE OFERTY ===")
                for idx, po in enumerate(passed_offers, start=1):
                    s = po.summary
                    print(
                        f"{idx}. [{s.pewnosc_dopasowania if s else '?'}] "
                        f"{s.stanowisko if s else po.content.stub.title} | "
                        f"{s.instytucja if s else po.content.stub.place} | "
                        f"Termin: {s.termin if s else 'Nie podano'} | "
                        f"Wynagrodzenie: {s.wynagrodzenie if s else 'Nie podano'}\n"
                        f"   Link: {po.content.stub.link}"
                    )

            if args.report_json:
                report = {
                    "sources": [
                        {
                            "name": r.source.name,
                            "url": r.source.url,
                            "system": r.source.system,
                            "optional": r.source.optional,
                            "status": r.status,
                            "total_found": r.total_found,
                            "new_checked": r.new_checked,
                            "error": r.error,
                        }
                        for r in source_results
                    ],
                    "stats": {
                        "total_checked": len(processed_offers),
                        "passed": len(passed_offers),
                        "rejected": sum(rejected_counts.values()),
                        "errors": len(error_offers),
                        "rejected_breakdown": dict(rejected_counts),
                    },
                    "passed_offers": [
                        {
                            "title": po.content.stub.title,
                            "link": po.content.stub.link,
                            "source": po.content.stub.source_name,
                            "pdf_urls": po.content.pdf_urls,
                            "scanned_pdfs": sum(1 for a in po.content.attachments if a.is_scanned),
                            "warnings": po.decision.warnings,
                            "scores": po.decision.scores,
                            "summary": asdict(po.summary) if po.summary else None,
                        }
                        for po in passed_offers
                    ],
                    "rejected_offers": [
                        {
                            "title": po.content.stub.title,
                            "link": po.content.stub.link,
                            "source": po.content.stub.source_name,
                            "reject_reason": po.decision.reject_reason,
                            "scores": po.decision.scores,
                            **(
                                {"summary_note": po.summary.dopasowanie_i_uwagi}
                                if po.decision.reject_reason == "summary_veto" and po.summary
                                else {}
                            ),
                        }
                        for po in processed_offers
                        if po.status == "rejected"
                    ],
                    "error_offers": [
                        {
                            "title": po.content.stub.title,
                            "link": po.content.stub.link,
                            "source": po.content.stub.source_name,
                            "error": po.error,
                        }
                        for po in error_offers
                    ],
                }
                with open(args.report_json, "w", encoding="utf-8") as f:
                    json.dump(report, f, indent=2, ensure_ascii=False)
                print(f"Zapisano raport JSON: {args.report_json}")

            return 0

        except Exception as exc:
            print(f"CRITICAL ERROR: {exc}")
            if send_discord:
                await notifier.send_maintenance_alert([], fatal_error=str(exc))
            raise


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Job Hunter BIP Scraper + Gemini AI Filter")
    parser.add_argument("--urls-config", default=URLS_CONFIG_PATH, help="Ścieżka do pliku źródeł JSON")
    parser.add_argument("--profile-config", default=PROFILE_CONFIG_PATH, help="Ścieżka do profilu kandydata JSON")
    parser.add_argument("--history", default=HISTORY_PATH, help="Ścieżka do pliku history.json")
    parser.add_argument("--dry-run", action="store_true", help="Bez wysyłki na Discorda i bez zapisu history.json")
    parser.add_argument("--seed", action="store_true", help="Zapisz aktualne oferty do history.json bez wysyłki na Discorda")
    parser.add_argument("--reset-history", action="store_true", help="Zignoruj stare wpisy z history.json i zacznij od zera")
    parser.add_argument("--recheck-source", default="", help="Usuń z history.json wpisy zawierające ten fragment URL i oceń je ponownie")
    parser.add_argument("--limit", type=int, default=0, help="Maksymalna liczba nowych ofert do przeanalizowania (0 = bez limitu)")
    parser.add_argument("--report-json", default="", help="Opcjonalna ścieżka zapisu szczegółowego raportu JSON")
    return parser.parse_args(argv)


def main(argv: Optional[list[str]] = None) -> int:
    args = parse_args(argv)
    return asyncio.run(run_pipeline(args))


if __name__ == "__main__":
    raise SystemExit(main())
