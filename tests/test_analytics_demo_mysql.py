import os
from contextlib import contextmanager
from datetime import timedelta

import pytest
from sqlalchemy import delete, func, select

from gameops.scenarios.analytics_demo import (
    DATASET,
    demo_records,
    ingest_synthetic,
    report_synthetic,
)
from gameops.storage.database import create_agent_engine
from gameops.storage.schema import analytics_demo_events


@pytest.mark.skipif(
    os.getenv("GAMEOPS_MYSQL_INTEGRATION") != "1", reason="dedicated MySQL test"
)
def test_synthetic_etl_dedup_cohort_and_final_states():
    engine = create_agent_engine()
    conn = engine.connect()
    transaction = conn.begin()

    class TransactionEngine:
        @contextmanager
        def begin(self):
            with conn.begin_nested():
                yield conn

        @contextmanager
        def connect(self):
            yield conn

    try:
        conn.execute(
            delete(analytics_demo_events).where(
                analytics_demo_events.c.dataset == DATASET
            )
        )
        local = TransactionEngine()
        first = ingest_synthetic(local)
        assert (first["input_rows"], first["inserted"], first["duplicate_rows"]) == (
            13,
            11,
            2,
        )
        again = ingest_synthetic(local)
        assert (again["inserted"], again["duplicate_rows"]) == (0, 13)
        report = report_synthetic(local)
        assert report["quest_data_available"] is True
        assert report["quest"]["accepted_mature"] == 3
        assert report["quest"]["rewarded_within_24h"] == 1
        assert report["quest"]["not_rewarded_within_24h"] == 2
        assert report["potion"]["final_total"] == 3
        assert report["potion"]["applied"] == 1 and report["potion"]["pending"] == 1
        accepted = demo_records()[0]["occurred_utc"]
        edge = [
            {
                "event_id": "qa_edge",
                "kind": "quest_accepted",
                "unit_id": "quest-edge",
                "definition_id": 101,
                "occurred_utc": accepted,
            },
            {
                "event_id": "qr_edge",
                "kind": "quest_rewarded",
                "unit_id": "quest-edge",
                "definition_id": 101,
                "occurred_utc": accepted + timedelta(hours=24),
            },
        ]
        ingest_synthetic(local, edge)
        edge_report = report_synthetic(local)
        assert edge_report["quest"]["accepted_mature"] == 4
        assert edge_report["quest"]["rewarded_within_24h"] == 1
        bad = dict(demo_records()[0], definition_id=999)
        new = dict(demo_records()[0], event_id="would_be_rolled_back")
        with pytest.raises(ValueError, match="conflicts"):
            ingest_synthetic(local, [new, bad])
        assert (
            conn.scalar(
                select(func.count())
                .select_from(analytics_demo_events)
                .where(analytics_demo_events.c.dataset == DATASET)
            )
            == 13
        )
    finally:
        transaction.rollback()
        conn.close()
        engine.dispose()
