from __future__ import annotations

import asyncio
import json
import os
from datetime import date
from typing import Any, Optional

import aiohttp

from .models import DecisionResult, OfferContent, OfferSummary

DECISIONS_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/decisions"
GENERATE_ENDPOINT_TMPL = (
    "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
)

RETRYABLE_STATUSES = {429, 500, 502, 503, 504}

REASON_LABELS = {
    "not_a_job_offer": "Nie jest ogłoszeniem o pracę (np. wynik naboru / lista kandydatów / komunikat)",
    "expired": "Termin składania dokumentów już minął",
    "not_fulltime_permanent_uop": "Niepełny etat, umowa cywilnoprawna lub umowa na zastępstwo",
    "education_or_certs": "Niespełnione twarde wymagania dot. wykształcenia lub uprawnień",
    "public_sector_exp": "Wymagany staż pracy w administracji publicznej / samorządowej",
    "management_role": "Stanowisko kierownicze",
    "accounting_role": "Stanowisko księgowe / rachunkowe",
    "physical_or_academic_role": "Praca fizyczna / obsługowa / laboratoryjna / artystyczna / medyczna lub stanowisko naukowe",
    "salary_too_low": "Wynagrodzenie poniżej wymaganego progu z profilu kandydata",
    "low_tier_without_salary": "Stanowisko szeregowe za płacę minimalną / bez realnej szansy na wymagane wynagrodzenie",
    "summary_veto": "Odrzucone przez AI w weryfikacji końcowej (niezgodne z profilem kandydata)",
}

WARNING_LABELS = {
    "is_expired": "Możliwe, że termin składania już minął",
    "not_fulltime_permanent_uop": "Sprawdź wymiar etatu i czy to nie zastępstwo / zlecenie",
    "disqualified_education_or_certs": "Sprawdź dokładnie wymagane wykształcenie / uprawnienia",
    "disqualified_public_sector_exp": "Sprawdź, czy staż musi być w administracji publicznej",
    "is_management_role": "Sprawdź, czy rola nie jest kierownicza",
    "is_accounting_role": "Sprawdź, czy rola nie wymaga twardej księgowości",
    "is_physical_or_academic_role": "Sprawdź, czy to faktycznie praca biurowa / samochodowa (a nie fizyczna lub naukowa)",
    "is_salary_too_low": "Sprawdź podane wynagrodzenie i dodatki",
    "is_low_tier_without_salary": "Stanowisko może mieć niskie widełki (brak podanej kwoty)",
}


def build_decision_questions(profile: dict[str, Any], today_str: str) -> dict[str, dict[str, Any]]:
    min_base = int(profile.get("min_base_salary_pln", 6000))
    min_total = int(profile.get("min_total_monthly_gross_pln", 7200))
    bonus_pct = int(profile.get("seniority_bonus_percent", 20))
    edu_ctx = profile.get(
        "education_and_certs_context",
        profile.get("candidate_summary", ""),
    )
    pub_exp_ctx = profile.get(
        "public_sector_exp_context",
        profile.get("candidate_summary", ""),
    )

    return {
        "is_job_posting": {
            "type": "noul",
            "instructions": (
                "Czy ten dokument jest ogłoszeniem o pracę / ogłoszeniem o naborze na wolne stanowisko? "
                "Odpowiedz NIE, jeśli to wyłącznie informacja o wynikach naboru, lista kandydatów spełniających "
                "wymagania formalne, unieważnienie naboru, regulamin, zarządzenie niezwiązane z ofertą pracy, "
                "przetarg albo zwykła aktualność."
            ),
        },
        "is_expired": {
            "type": "noul",
            "instructions": (
                f"Dzisiejsza data to {today_str}. Czy z dokumentu wynika, że termin składania dokumentów "
                f"lub ofert już minął (jest wcześniejszy niż {today_str})? "
                f"UWAGA: jeśli nie ma wyraźnego przyszłego terminu, a data publikacji ogłoszenia (np. w tytule lub treści) "
                f"jest starsza niż 30 dni względem {today_str}, odpowiedz TAK (oferta archiwalna/nieaktualna). "
                "Jeśli termin przypada dzisiaj lub w przyszłości (albo to świeże ogłoszenie bez podanej daty), odpowiedz NIE."
            ),
        },
        "not_fulltime_permanent_uop": {
            "type": "noul",
            "instructions": (
                "Czy oferta dotyczy zatrudnienia innego niż pełny etat (1.0) na stałą/standardową umowę o pracę? "
                "Odpowiedz TAK, jeśli ogłoszenie wyraźnie wskazuje: niepełny etat (np. 1/2, 0,5, 0,75, 1/4 etatu), "
                "umowę zlecenie / o dzieło / B2B / kontrakt cywilnoprawny, LUB umowę na zastępstwo "
                "(zatrudnienie na czas usprawiedliwionej nieobecności pracownika). "
                "Jeśli to pełny etat na umowę o pracę (albo nie wspomniano o niepełnym etacie/zastępstwie/zleceniu), odpowiedz NIE."
            ),
        },
        "disqualified_education_or_certs": {
            "type": "noul",
            "instructions": (
                f"{edu_ctx} "
                "Odpowiedz TAK, jeśli spełniony jest KTÓRYKOLWIEK z poniższych warunków: "
                "(1) W WYMAGANIACH NIEZBĘDNYCH (koniecznych) wyraźnie wymagane są wykształcenie, tytuł magistra (II stopnia), "
                "uprawnienia, certyfikaty (np. certyfikat audytora wewnętrznego / CIA / CGAP / egzamin MF, prawo wykonywania zawodu, "
                "uprawnienia budowlane/geodezyjne/SEP/BHP) albo specjalistyczne umiejętności/praktyka zawodowa spoza profilu kandydata "
                "(np. gra na instrumencie / przesłuchanie muzyczne / doświadczenie w orkiestrze / balet / aktorstwo), "
                "których kandydat jednoznacznie NIE posiada; LUB "
                "(2) W WYMAGANIACH DODATKOWYCH / PREFEROWANYCH wskazano konkretne preferowane kierunki studiów "
                "(np. 'preferowane budownictwo', 'preferowane kierunki techniczne/drogowe/inżynieria środowiska/geodezja/informatyka/prawo/pedagogika/finanse'), "
                "a na tej liście NIE ma administracji (ani szerszej dziedziny obejmującej administrację, jak nauki społeczne, ani logistyki). "
                "WYJĄTKI (odpowiedz NIE): "
                "- jeśli w wymaganiach dodatkowych/preferowanych jest samo 'wykształcenie wyższe magisterskie' (bez wykluczania administracji), NIE dyskwalifikuj; "
                "- jeśli nie podano konkretnych preferowanych kierunków studiów albo administracja/nauki społeczne jest na liście, NIE dyskwalifikuj; "
                "- sama 'znajomość ustaw/przepisów' (którą można opanować przed rozmową) NIE jest dyskwalifikacją."
            ),
        },
        "disqualified_public_sector_exp": {
            "type": "noul",
            "instructions": (
                f"{pub_exp_ctx} "
                "Czy oferta w WYMAGANIACH NIEZBĘDNYCH (koniecznych) wyraźnie wymaga stażu pracy lub doświadczenia "
                "konkretnie w administracji publicznej, samorządowej, urzędach lub jednostkach sektora finansów publicznych? "
                "Jeśli wymagany jest wyłącznie ogólny staż pracy (np. 'minimum 3 lata stażu pracy' bez wymogu budżetówki) "
                "albo doświadczenie w administracji jest tylko 'mile widziane/dodatkowe', odpowiedz NIE."
            ),
        },
        "is_management_role": {
            "type": "noul",
            "instructions": (
                "Czy to jest stanowisko kierownicze (np. dyrektor, zastępca dyrektora, kierownik działu/referatu/jednostki, "
                "zastępca kierownika, naczelnik, skarbnik, sekretarz, główny księgowy)?"
            ),
        },
        "is_accounting_role": {
            "type": "noul",
            "instructions": (
                "Czy to jest stanowisko typowo księgowe lub rachunkowe (np. główny księgowy, księgowy, specjalista ds. księgowości "
                "budżetowej, płac i rachunkowości, wymagające prowadzenia ksiąg rachunkowych, dekretacji, bilansów lub sprawozdań finansowych)? "
                "UWAGA: zwykła administracyjna obsługa zamówień, opisywanie faktur lub realizacja przelewów w roli logistycznej/administracyjnej "
                "NIE czyni stanowiska księgowym (odpowiedz NIE)."
            ),
        },
        "is_physical_or_academic_role": {
            "type": "noul",
            "instructions": (
                "Kandydat szuka WYŁĄCZNIE pracy biurowej/administracyjnej/logistycznej lub mobilnej/terenowej w samochodzie (kat. B). "
                "Czy ta oferta dotyczy pracy spoza tego obszaru — w szczególności: "
                "(1) pracy fizycznej, gospodarczej, obsługowej, techniczno-warsztatowej lub laboratoryjnej "
                "(np. sprzątaczka, woźny, portier, szatniarz, garderobiany, konserwator, robotnik gospodarczy, magazynier fizyczny, "
                "pracownik pokoi gościnnych / domu studenta / stołówki / kuchni, technik laboratoryjny/medyczny, "
                "pacjent symulowany, kierowca-dostawca ciężkiego sprzętu); LUB "
                "(2) pracy artystycznej / scenicznej / muzycznej (np. muzyk orkiestrowy, koncertmistrz, skrzypek, wiolonczelista, "
                "artysta chóru/baletu, aktor, dyrygent, inspicjent, akustyk/oświetleniowiec sceniczny); LUB "
                "(3) pracy medycznej / opiekuńczej / psychologiczno-pedagogicznej (np. lekarz, pielęgniarka, ratownik, psycholog, "
                "pedagog, logopeda, terapeuta, opiekun w żłobku/DPS, pracownik socjalny pracujący bezpośrednio z podopiecznymi — "
                "NIE dotyczy zwykłych stanowisk biurowych/administracyjnych w MOPR); LUB "
                "(4) stanowiska naukowego / akademickiego / stypendialnego / dydaktycznego "
                "(doktorant, stypendysta NCN/grantowy, post-doc, adiunkt, profesor, asystent badawczy/dydaktyczny, wykładowca, lektor, nauczyciel)?"
            ),
        },
        "is_salary_too_low": {
            "type": "noul",
            "instructions": (
                f"Czy w ogłoszeniu JAWNIE podano kwotę wynagrodzenia i jest ono zbyt niskie względem wymagań kandydata? "
                f"Kandydat wymaga co najmniej {min_base} zł brutto wynagrodzenia zasadniczego (przy założeniu, że ma >20 lat stażu, "
                f"co daje {bonus_pct}% dodatku stażowego, czyli łącznie {min_total} zł brutto miesięcznie; 13-stki nie wliczamy do kwoty miesięcznej). "
                f"Jeśli w ofercie podano inne stałe miesięczne dodatki (np. funkcyjny, specjalny, premia regulaminowa) poza stażowym i 13-stką, "
                f"można je doliczyć — oferta spełnia warunek, jeśli górna granica łącznego miesięcznego wynagrodzenia brutto "
                f"(zasadnicze + {bonus_pct}% stażowego + inne stałe dodatki) wynosi co najmniej {min_total} zł brutto. "
                f"Odpowiedz TAK tylko wtedy, gdy wynagrodzenie JEST podane w tekście i wyraźnie nie osiąga tego poziomu. "
                f"Jeśli wynagrodzenie NIE jest podane w ogłoszeniu, odpowiedz NIE."
            ),
        },
        "is_low_tier_without_salary": {
            "type": "noul",
            "instructions": (
                f"Czy spełnione są JEDNOCZEŚNIE oba warunki: "
                f"(1) w ogłoszeniu NIE podano wynagrodzenia (lub nie wynika z niego pensja >= {min_base} zł zasadniczego / >= {min_total} zł brutto z dodatkami) "
                f"ORAZ (2) nazwa i charakter stanowiska wyraźnie wskazują, że w polskim sektorze publicznym/uczelniach jest to "
                f"stanowisko szeregowe za płacę minimalną lub bliską minimalnej bez realnej szansy na >= {min_base} zł podstawy "
                f"(np. młodszy referent, referent, starszy referent, podinspektor, pomoc administracyjna/biurowa, "
                f"szeregowy pracownik administracyjny dziekanatu/sekretariatu/archiwum, intendent, pracownik domu studenta / pokoi gościnnych, "
                f"sprzątaczka, woźny, portier, pracownik gospodarczy, szeregowy pracownik techniczny/obsługowy, młodszy bibliotekarz, młodszy dokumentalista)? "
                f"UWAGA: dla samodzielnych stanowisk biurowych/specjalistycznych mających realną szansę na >= {min_base} zł "
                f"(np. inspektor, starszy inspektor, specjalista, starszy specjalista, główny specjalista ds. zamówień publicznych, "
                f"inwestycji, projektów, logistyki, administracji) odpowiedz NIE."
            ),
        },
    }


def apply_decision_rules(
    scores: dict[str, float],
    thresholds: dict[str, float],
) -> DecisionResult:
    """Apply high-recall rejection rules and borderline warning flags to Decision API scores."""
    if not scores:
        raise ValueError("Empty decision scores — cannot safely evaluate offer")

    warnings: list[str] = []
    min_job = thresholds.get("min_is_job_posting", 0.35)
    if "is_job_posting" not in scores:
        warnings.append("Brak oceny AI dla kryterium is_job_posting — zweryfikuj ręcznie")
    elif scores["is_job_posting"] < min_job:
        return DecisionResult(passed=False, reject_reason="not_a_job_offer", scores=scores)

    checks = [
        ("is_expired", "max_is_expired", 0.75, "expired"),
        ("not_fulltime_permanent_uop", "max_not_fulltime_permanent_uop", 0.72, "not_fulltime_permanent_uop"),
        ("disqualified_education_or_certs", "max_disqualified_education_or_certs", 0.70, "education_or_certs"),
        ("disqualified_public_sector_exp", "max_disqualified_public_sector_exp", 0.72, "public_sector_exp"),
        ("is_management_role", "max_is_management_role", 0.72, "management_role"),
        ("is_accounting_role", "max_is_accounting_role", 0.72, "accounting_role"),
        ("is_physical_or_academic_role", "max_is_physical_or_academic_role", 0.70, "physical_or_academic_role"),
        ("is_salary_too_low", "max_is_salary_too_low", 0.75, "salary_too_low"),
        ("is_low_tier_without_salary", "max_is_low_tier_without_salary", 0.70, "low_tier_without_salary"),
    ]

    for score_key, thresh_key, default_thresh, reason in checks:
        if score_key not in scores:
            continue
        limit = thresholds.get(thresh_key, default_thresh)
        if scores[score_key] >= limit:
            return DecisionResult(passed=False, reject_reason=reason, scores=scores)

    # Passed! Collect borderline warnings & missing-score warnings for human review
    warn_floor = thresholds.get("borderline_warning_threshold", 0.45)
    for score_key, _, _, _ in checks:
        if score_key not in scores:
            warnings.append(f"Brak oceny AI dla kryterium {score_key} — zweryfikuj ręcznie")
            continue
        val = scores[score_key]
        if val >= warn_floor:
            label = WARNING_LABELS.get(score_key, score_key)
            warnings.append(f"{label} (p={val:.2f})")

    if "is_job_posting" in scores and scores["is_job_posting"] < 0.65:
        warnings.append(f"Niska pewność, że to aktywny nabór (p={scores['is_job_posting']:.2f})")

    return DecisionResult(passed=True, warnings=warnings, scores=scores)


def _build_offer_text_context(content: OfferContent, today_str: str) -> str:
    stub = content.stub
    parts = [
        f"DZISIEJSZA DATA: {today_str}",
        f"INSTYTUCJA / ŹRÓDŁO: {stub.place}",
        f"TYTUŁ OGŁOSZENIA: {stub.title}",
        f"LINK: {stub.link}",
    ]
    if stub.deadline_hint:
        parts.append(f"TERMIN Z LISTY: {stub.deadline_hint}")
    parts.append("\n--- TREŚĆ STRONY OGŁOSZENIA ---\n" + (content.page_text or "(brak tekstu na stronie)"))

    for att in content.attachments:
        if att.extracted_text:
            parts.append(f"\n--- ZAŁĄCZNIK ({att.filename}) ---\n{att.extracted_text}")
        elif att.is_scanned:
            parts.append(f"\n--- ZAŁĄCZNIK ({att.filename}): zeskanowany PDF dołączony multimodalnie ---")

    return "\n".join(parts)


class GeminiFilter:
    """Two-stage Gemini pipeline: gemini-decision-1 screening + gemini-3.5-flash-lite structured summary."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        profile: dict[str, Any],
        api_key: Optional[str] = None,
        max_concurrency: int = 2,
    ) -> None:
        self.session = session
        self.profile = profile
        self.api_key = api_key or os.getenv("AISTUDIO_API_KEY") or os.getenv("GEMINI_API_KEY")
        if not self.api_key:
            raise RuntimeError(
                "Brak klucza API Gemini! Ustaw zmienną środowiskową AISTUDIO_API_KEY lub GEMINI_API_KEY."
            )
        self._sem = asyncio.Semaphore(max_concurrency)
        self._rate_lock = asyncio.Lock()
        self._cooldown_until = 0.0
        models_cfg = profile.get("models", {})
        self.decision_model = models_cfg.get("decision_model", "gemini-decision-1")
        self.summary_model = models_cfg.get("summary_model", "gemini-3.5-flash-lite")
        self.summary_fallback_model = models_cfg.get("summary_fallback_model", "gemini-3.1-flash-lite")

    async def _post_json(self, url: str, payload: dict[str, Any], timeout: int = 45) -> dict[str, Any]:
        headers = {
            "x-goog-api-key": self.api_key,
            "Content-Type": "application/json",
        }
        last_err: Optional[str] = None
        loop = asyncio.get_running_loop()

        for attempt in range(5):
            # Respect global cooldown if another coroutine just hit 429
            now = loop.time()
            if self._cooldown_until > now:
                await asyncio.sleep(self._cooldown_until - now)

            try:
                async with self._sem:
                    await asyncio.sleep(0.4)
                    async with self.session.post(
                        url,
                        headers=headers,
                        json=payload,
                        timeout=aiohttp.ClientTimeout(total=timeout),
                    ) as resp:
                        body_text = await resp.text()
                        if resp.status == 429 and attempt < 4:
                            wait_s = min(65.0, 15.0 * (attempt + 1))
                            async with self._rate_lock:
                                self._cooldown_until = max(
                                    self._cooldown_until, loop.time() + wait_s
                                )
                            await asyncio.sleep(wait_s)
                            continue
                        if resp.status in RETRYABLE_STATUSES and attempt < 4:
                            await asyncio.sleep(2.5 * (attempt + 1))
                            continue
                        if resp.status >= 400:
                            raise RuntimeError(f"Gemini API HTTP {resp.status}: {body_text[:300]}")
                        return json.loads(body_text)
            except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
                last_err = f"{type(exc).__name__}: {exc}"
                if attempt < 4:
                    await asyncio.sleep(2.5 * (attempt + 1))
                    continue
                raise RuntimeError(last_err) from exc
        raise RuntimeError(last_err or "Gemini API request failed")

    async def evaluate_decision(
        self,
        content: OfferContent,
        today: Optional[date] = None,
    ) -> DecisionResult:
        today_str = (today or date.today()).isoformat()
        context_text = _build_offer_text_context(content, today_str)

        input_parts: list[dict[str, Any]] = [{"type": "text", "text": context_text}]
        scanned_added = 0
        for att in content.attachments:
            if att.is_scanned and att.raw_pdf_base64 and scanned_added < 2:
                input_parts.append(
                    {
                        "type": "document",
                        "mime_type": "application/pdf",
                        "data": att.raw_pdf_base64,
                    }
                )
                scanned_added += 1

        payload = {
            "model": self.decision_model,
            "input": input_parts,
            "questions": build_decision_questions(self.profile, today_str),
        }

        data = await self._post_json(DECISIONS_ENDPOINT, payload, timeout=45)
        answers = data.get("answers", {})
        scores: dict[str, float] = {}
        for q_id, ans in answers.items():
            if isinstance(ans, dict):
                val = ans.get("noul")
                if val is None:
                    val = ans.get("score")
                if val is not None:
                    scores[q_id] = float(val)

        if not scores:
            raise RuntimeError("Gemini Decisions API zwróciło pustą mapę odpowiedzi 'answers'")

        result = apply_decision_rules(scores, self.profile.get("thresholds", {}))
        result.usage = data.get("usage", {})
        return result

    async def summarize_offer(
        self,
        content: OfferContent,
        decision: DecisionResult,
        today: Optional[date] = None,
    ) -> OfferSummary:
        today_str = (today or date.today()).isoformat()
        context_text = _build_offer_text_context(content, today_str)
        candidate_summary = self.profile.get("candidate_summary", "")
        warnings_text = "; ".join(decision.warnings) if decision.warnings else "brak"

        prompt = (
            "Jesteś asystentem analizującym ogłoszenia o pracę z polskiego BIP dla konkretnego kandydata.\n"
            f"PROFIL KANDYDATA: {candidate_summary}\n"
            f"WYMAGANIA FINANSOWE/ETAT: wyłącznie pełny etat, umowa o pracę (bez zastępstw), "
            f"minimum {self.profile.get('min_base_salary_pln', 6000)} zł zasadniczego "
            f"(>= {self.profile.get('min_total_monthly_gross_pln', 7200)} zł brutto miesięcznie z 20% dodatkiem stażowym i innymi stałymi dodatkami).\n"
            f"OSTRZEŻENIA Z FILTRA WSTĘPNEGO: {warnings_text}\n\n"
            "Na podstawie poniższego ogłoszenia (oraz ewentualnych załączonych skanów PDF) wypełnij zwięzły, konkretny JSON po polsku. "
            "Nie zmyślaj danych, których nie ma w ogłoszeniu — wpisz 'Nie podano'. "
            "W polu 'pewnosc_dopasowania' wybierz jedną z 3 wartości:\n"
            "- 'odrzuc': jeśli ogłoszenie JEDNOZNACZNIE nie pasuje do profilu kandydata lub łamie jego twarde wymogi "
            "(np. zupełnie inna profesja jak muzyk/artysta/lekarz/nauczyciel/opiekun/audytor wymagający certyfikatów MF lub CIA, "
            "brak wymaganego wykształcenia lub uprawnień, wymagany staż w administracji publicznej, stanowisko kierownicze/księgowe/fizyczne/naukowe, "
            "niepełny etat/zastępstwo/zlecenie, miniony termin, zbyt niskie wynagrodzenie albo dokument nie jest ofertą pracy);\n"
            "- 'do_weryfikacji': jeśli oferta może pasować, ale wymaga sprawdzenia niejasnych lub granicznych wymogów;\n"
            "- 'wysoka': jeśli oferta wyraźnie pasuje do profilu kandydata.\n"
            "W polu 'dopasowanie_i_uwagi' napisz 1-2 konkretne zdania: dlaczego warto się przyjrzeć (lub dlaczego odrzucić) i na co zwrócić uwagę."
        )

        parts: list[dict[str, Any]] = [
            {"text": prompt},
            {"text": context_text},
        ]
        scanned_added = 0
        for att in content.attachments:
            if att.is_scanned and att.raw_pdf_base64 and scanned_added < 2:
                parts.append(
                    {
                        "inlineData": {
                            "mimeType": "application/pdf",
                            "data": att.raw_pdf_base64,
                        }
                    }
                )
                scanned_added += 1

        response_schema = {
            "type": "OBJECT",
            "properties": {
                "stanowisko": {"type": "STRING"},
                "instytucja": {"type": "STRING"},
                "termin": {"type": "STRING"},
                "wynagrodzenie": {"type": "STRING"},
                "wymiar_etatu": {"type": "STRING"},
                "kluczowe_wymagania": {
                    "type": "ARRAY",
                    "items": {"type": "STRING"},
                },
                "dopasowanie_i_uwagi": {"type": "STRING"},
                "pewnosc_dopasowania": {
                    "type": "STRING",
                    "enum": ["wysoka", "do_weryfikacji", "odrzuc"],
                },
            },
            "required": [
                "stanowisko",
                "instytucja",
                "termin",
                "wynagrodzenie",
                "wymiar_etatu",
                "kluczowe_wymagania",
                "dopasowanie_i_uwagi",
                "pewnosc_dopasowania",
            ],
        }

        payload = {
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {
                "temperature": 0.1,
                "responseMimeType": "application/json",
                "responseSchema": response_schema,
            },
        }

        for model_name in (self.summary_model, self.summary_fallback_model):
            try:
                url = GENERATE_ENDPOINT_TMPL.format(model=model_name)
                data = await self._post_json(url, payload, timeout=45)
                text = data["candidates"][0]["content"]["parts"][0]["text"]
                parsed = json.loads(text)
                raw_conf = parsed.get("pewnosc_dopasowania", "wysoka")
                if raw_conf == "odrzuc":
                    final_conf = "odrzuc"
                elif decision.warnings:
                    final_conf = "do_weryfikacji"
                else:
                    final_conf = raw_conf

                return OfferSummary(
                    stanowisko=parsed.get("stanowisko") or content.stub.title,
                    instytucja=parsed.get("instytucja") or content.stub.place,
                    termin=parsed.get("termin") or content.stub.deadline_hint or "Nie podano",
                    wynagrodzenie=parsed.get("wynagrodzenie") or "Nie podano",
                    wymiar_etatu=parsed.get("wymiar_etatu") or "Nie podano",
                    kluczowe_wymagania=(parsed.get("kluczowe_wymagania") or [])[:5],
                    dopasowanie_i_uwagi=parsed.get("dopasowanie_i_uwagi") or "",
                    pewnosc_dopasowania=final_conf,
                )
            except Exception as exc:
                print(f"[AI Summary] Model {model_name} nie zadziałał: {exc}", flush=True)
                continue

        # Deterministic fallback so a valid passing offer is never lost
        return OfferSummary(
            stanowisko=content.stub.title,
            instytucja=content.stub.place,
            termin=content.stub.deadline_hint or "Nie podano",
            wynagrodzenie="Nie podano",
            wymiar_etatu="Nie podano",
            kluczowe_wymagania=[],
            dopasowanie_i_uwagi=(
                "Podsumowanie AI niedostępne (fallback). "
                + ("; ".join(decision.warnings) if decision.warnings else "Sprawdź treść ogłoszenia.")
            ),
            pewnosc_dopasowania="do_weryfikacji",
        )
