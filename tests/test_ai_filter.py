import json
import pytest
from job_hunter.ai_filter import apply_decision_rules, build_decision_questions


def _default_thresholds():
    with open("config/candidate_profile.json", "r", encoding="utf-8") as f:
        return json.load(f)["thresholds"]


def test_clean_passing_offer():
    scores = {
        "is_job_posting": 0.96,
        "is_expired": 0.05,
        "not_fulltime_permanent_uop": 0.04,
        "disqualified_education_or_certs": 0.12,
        "disqualified_public_sector_exp": 0.10,
        "is_management_role": 0.03,
        "is_accounting_role": 0.05,
        "is_physical_or_academic_role": 0.04,
        "is_salary_too_low": 0.08,
        "is_low_tier_without_salary": 0.06,
    }
    res = apply_decision_rules(scores, _default_thresholds())
    assert res.passed is True
    assert res.reject_reason is None
    assert res.warnings == []


def test_borderline_score_passes_with_warning():
    scores = {
        "is_job_posting": 0.94,
        "is_expired": 0.05,
        "not_fulltime_permanent_uop": 0.10,
        "disqualified_education_or_certs": 0.20,
        "disqualified_public_sector_exp": 0.62,  # borderline!
        "is_management_role": 0.04,
        "is_accounting_role": 0.05,
        "is_physical_or_academic_role": 0.04,
        "is_salary_too_low": 0.10,
        "is_low_tier_without_salary": 0.08,
    }
    res = apply_decision_rules(scores, _default_thresholds())
    assert res.passed is True
    assert len(res.warnings) == 1
    assert "0.62" in res.warnings[0]


def test_rejects_physical_or_academic_role():
    scores = {
        "is_job_posting": 0.95,
        "is_expired": 0.05,
        "not_fulltime_permanent_uop": 0.05,
        "disqualified_education_or_certs": 0.10,
        "disqualified_public_sector_exp": 0.05,
        "is_management_role": 0.02,
        "is_accounting_role": 0.02,
        "is_physical_or_academic_role": 0.89,
        "is_salary_too_low": 0.05,
        "is_low_tier_without_salary": 0.05,
    }
    res = apply_decision_rules(scores, _default_thresholds())
    assert res.passed is False
    assert res.reject_reason == "physical_or_academic_role"


def test_rejects_zastepstwo_or_part_time():
    scores = {
        "is_job_posting": 0.95,
        "is_expired": 0.05,
        "not_fulltime_permanent_uop": 0.91,
    }
    res = apply_decision_rules(scores, _default_thresholds())
    assert res.passed is False
    assert res.reject_reason == "not_fulltime_permanent_uop"


def test_rejects_low_tier_without_salary():
    scores = {
        "is_job_posting": 0.95,
        "is_expired": 0.05,
        "not_fulltime_permanent_uop": 0.05,
        "disqualified_education_or_certs": 0.05,
        "disqualified_public_sector_exp": 0.05,
        "is_management_role": 0.02,
        "is_accounting_role": 0.05,
        "is_salary_too_low": 0.05,
        "is_low_tier_without_salary": 0.93,
    }
    res = apply_decision_rules(scores, _default_thresholds())
    assert res.passed is False
    assert res.reject_reason == "low_tier_without_salary"


def test_rejects_non_job_posting():
    scores = {"is_job_posting": 0.12}
    res = apply_decision_rules(scores, _default_thresholds())
    assert res.passed is False
    assert res.reject_reason == "not_a_job_offer"


def test_empty_scores_raises_error():
    with pytest.raises(ValueError):
        apply_decision_rules({}, _default_thresholds())


def test_missing_score_adds_warning():
    scores = {
        "is_job_posting": 0.96,
        "is_expired": 0.05,
        # intentionally omit other keys
    }
    res = apply_decision_rules(scores, _default_thresholds())
    assert res.passed is True
    assert any("Brak oceny AI" in w for w in res.warnings)


def test_build_questions_contains_all_10_keys():
    with open("config/candidate_profile.json", "r", encoding="utf-8") as f:
        profile = json.load(f)
    qs = build_decision_questions(profile, "2026-11-30")
    assert len(qs) == 10
    assert "not_fulltime_permanent_uop" in qs
    assert "is_physical_or_academic_role" in qs
    assert "is_low_tier_without_salary" in qs
    assert "6000" in qs["is_salary_too_low"]["instructions"]
    assert "7200" in qs["is_salary_too_low"]["instructions"]
    assert "koncertmistrz" in qs["is_physical_or_academic_role"]["instructions"]


def test_summarize_offer_preserves_odrzuc_despite_warnings():
    import asyncio
    from job_hunter.ai_filter import GeminiFilter
    from job_hunter.models import DecisionResult, OfferContent, OfferStub

    ai = GeminiFilter(session=None, profile={}, api_key="dummy-key")

    async def fake_post_json(url, payload, timeout=45):
        return {
            "candidates": [
                {
                    "content": {
                        "parts": [
                            {
                                "text": json.dumps(
                                    {
                                        "stanowisko": "II koncertmistrz",
                                        "instytucja": "Opera",
                                        "termin": "2027-05-31",
                                        "wynagrodzenie": "Nie podano",
                                        "wymiar_etatu": "Pełny etat",
                                        "kluczowe_wymagania": ["Gra na skrzypcach"],
                                        "dopasowanie_i_uwagi": "Praca artystyczna — odrzucić.",
                                        "pewnosc_dopasowania": "odrzuc",
                                    }
                                )
                            }
                        ]
                    }
                }
            ]
        }

    ai._post_json = fake_post_json
    stub = OfferStub(
        id="https://example.pl/koncertmistrz",
        title="II koncertmistrz",
        link="https://example.pl/koncertmistrz",
        place="Opera",
        system="wrota",
        source_name="Opera",
    )
    content = OfferContent(stub=stub, page_text="Przesłuchanie na skrzypce")
    decision = DecisionResult(passed=True, warnings=["Sprawdź wykształcenie (p=0.67)"])
    summary = asyncio.run(ai.summarize_offer(content, decision))
    assert summary.pewnosc_dopasowania == "odrzuc"
