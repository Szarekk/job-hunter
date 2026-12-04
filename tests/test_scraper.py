import asyncio

from job_hunter.history import HistoryStore
from job_hunter.models import DecisionResult, OfferContent, OfferStub, OfferSummary
import scraper


def test_stage2_summary_veto_rejects_offer_and_saves_note(monkeypatch, tmp_path):
    stub = OfferStub(
        id="https://example.pl/koncertmistrz",
        title="II koncertmistrz",
        link="https://example.pl/koncertmistrz",
        place="Opera",
        system="wrota",
        source_name="Opera",
    )

    async def fake_build_offer_content(http, s):
        return OfferContent(stub=s, page_text="Przesłuchanie na skrzypce"), None

    class FakeAI:
        async def evaluate_decision(self, content):
            return DecisionResult(
                passed=True,
                warnings=["Sprawdź wykształcenie (p=0.67)"],
                scores={"disqualified_education_or_certs": 0.67},
            )

        async def summarize_offer(self, content, decision):
            return OfferSummary(
                stanowisko="II koncertmistrz",
                instytucja="Opera",
                termin="2027-05-31",
                wynagrodzenie="Nie podano",
                wymiar_etatu="Pełny etat",
                kluczowe_wymagania=["Gra na skrzypcach"],
                dopasowanie_i_uwagi="Praca artystyczna — odrzucić.",
                pewnosc_dopasowania="odrzuc",
            )

    monkeypatch.setattr(scraper, "build_offer_content", fake_build_offer_content)
    res = asyncio.run(scraper.evaluate_single_offer(None, FakeAI(), stub, seed_mode=False))
    assert res.status == "rejected"
    assert res.decision.passed is False
    assert res.decision.reject_reason == "summary_veto"

    store = HistoryStore(str(tmp_path / "history.json"))
    store.record_offer(
        offer_id=stub.id,
        status=res.status,
        title=stub.title,
        source=stub.source_name,
        reject_reason=res.decision.reject_reason,
        scores=res.decision.scores,
        summary_note=res.summary.dopasowanie_i_uwagi,
    )
    assert store.offers[stub.id]["summary_note"] == "Praca artystyczna — odrzucić."
