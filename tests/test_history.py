import json
from job_hunter.history import HistoryStore


def test_migrates_v1_history(tmp_path):
    p = tmp_path / "history.json"
    p.write_text(json.dumps({"https://example.pl/1": 1700000000}), encoding="utf-8")

    store = HistoryStore(str(p))
    store.load()
    assert store.should_skip("https://example.pl/1") is True
    assert store.should_skip("https://example.pl/2") is False


def test_error_status_is_retried_on_next_run(tmp_path):
    p = tmp_path / "history.json"
    store = HistoryStore(str(p))
    store.load()
    store.record_offer("https://example.pl/err", "error", "Tytuł", "Źródło")
    store.record_offer("https://example.pl/rej", "rejected", "Tytuł 2", "Źródło", reject_reason="expired")
    store.save()

    reloaded = HistoryStore(str(p))
    reloaded.load()
    assert reloaded.should_skip("https://example.pl/err") is False
    assert reloaded.should_skip("https://example.pl/rej") is True


def test_source_failure_streak_tracking(tmp_path):
    p = tmp_path / "history.json"
    store = HistoryStore(str(p))
    store.load()
    assert store.record_source_outcome("https://a.pl", ok=False) == 1
    assert store.record_source_outcome("https://a.pl", ok=False) == 2
    assert store.record_source_outcome("https://a.pl", ok=True) == 0
