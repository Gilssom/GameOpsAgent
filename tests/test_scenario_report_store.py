import pytest
from sqlalchemy import create_engine

from gameops.scenarios.report_store import list_reports, save_report
from gameops.storage.schema import scenario_reports


def test_reports_persist_without_identifiers_and_filter_by_scenario():
    engine = create_engine("sqlite:///:memory:")
    scenario_reports.create(engine)
    report = {
        "hypotheses": ["가설"],
        "limitations": ["합성"],
        "recommended_checks": ["확인"],
    }
    saved = save_report(engine, "pickup_frequency", report)
    rows = list_reports(engine, "pickup_frequency")
    assert len(rows) == 1 and rows[0]["id"] == saved
    assert rows[0]["source"] == "synthetic" and rows[0]["report"] == report
    assert "actor" not in rows[0]["context"] and "event_ids" not in rows[0]["context"]
    assert list_reports(engine, "duplicate_reward") == []
    recovered = save_report(engine, "duplicate_reward", report, recovered=True)
    assert save_report(engine, "duplicate_reward", report, recovered=True) == recovered
    assert len(list_reports(engine, "duplicate_reward")) == 1
    assert (
        list_reports(engine, "duplicate_reward")[0]["context"]["storage_origin"]
        == "session_recovered_unverified"
    )
    with pytest.raises(ValueError):
        list_reports(engine, "wrong")
