import json
from job_hunter.history import HistoryStore


def test_migrates_v1_history(tmp_path):
    p = tmp_path / "history.json"
    p.write_text(json.dumps({"https://example.pl/1": 1700000000}), encoding="utf-8")

    store = HistoryStore(str(p))
    store.load()
    assert store.should_skip("https://example.pl/1") is True
    assert store.should_skip("https://example.pl/2") is False


def test_merge_legacy_urls_preserves_existing_v2(tmp_path):
    p = tmp_path / "history.json"
    store = HistoryStore(str(p))
    store.load()
    store.record_offer("https://example.pl/1", "seeded", "Nowy", "Źródło")
    added = store.merge_legacy_urls(
        {"https://example.pl/1": 1700000000, "https://umb.edu.pl/old": 1700000001}
    )
    assert added == 1
    assert store.offers["https://example.pl/1"]["status"] == "seeded"
    assert store.offers["https://umb.edu.pl/old"]["status"] == "legacy"


def test_error_status_retries_up_to_limit(tmp_path):
    p = tmp_path / "history.json"
    store = HistoryStore(str(p), max_error_retries=3)
    store.load()
    store.record_offer("https://example.pl/err", "error", "Tytuł", "Źródło")
    assert store.should_skip("https://example.pl/err") is False  # error_count=1
    store.record_offer("https://example.pl/err", "error", "Tytuł", "Źródło")
    assert store.should_skip("https://example.pl/err") is False  # error_count=2
    store.record_offer("https://example.pl/err", "error", "Tytuł", "Źródło")
    assert store.should_skip("https://example.pl/err") is True   # error_count=3 -> stop

    store.record_offer("https://example.pl/rej", "rejected", "Tytuł 2", "Źródło", reject_reason="expired")
    store.save()

    reloaded = HistoryStore(str(p), max_error_retries=3)
    reloaded.load()
    assert reloaded.should_skip("https://example.pl/err") is True
    assert reloaded.should_skip("https://example.pl/rej") is True


def test_source_failure_and_empty_streak_tracking(tmp_path):
    p = tmp_path / "history.json"
    store = HistoryStore(str(p))
    store.load()
    assert store.record_source_outcome("https://a.pl", ok=False) == (1, 0)
    assert store.record_source_outcome("https://a.pl", ok=False) == (2, 0)
    assert store.record_source_outcome("https://a.pl", ok=True, item_count=5) == (0, 0)
    assert store.record_source_outcome("https://a.pl", ok=True, item_count=0) == (0, 1)
    assert store.record_source_outcome("https://a.pl", ok=True, item_count=0) == (0, 2)
    assert store.record_source_outcome("https://never-had.pl", ok=True, item_count=0) == (0, 0)
