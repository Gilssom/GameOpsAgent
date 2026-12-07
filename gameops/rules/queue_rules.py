"""Queue delay detection based on consecutive cumulative-bucket intervals."""

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import insert, select
from sqlalchemy.dialects.mysql import insert as mysql_insert

from gameops.storage.schema import (
    alerts,
    live_streams,
    queue_evidence,
    queue_live_state,
    runs,
    samples,
    sources,
)


@dataclass(frozen=True)
class QueuePolicy:
    min_samples: int = 100
    slow_percent: int = 10
    max_gap_ms: int = 15000

    def __post_init__(self):
        if not 1 <= self.min_samples <= 1_000_000:
            raise ValueError("min_samples out of range")
        if not 1 <= self.slow_percent <= 100:
            raise ValueError("slow_percent out of range")
        if not 1 <= self.max_gap_ms <= 3_600_000:
            raise ValueError("max_gap_ms out of range")

    @property
    def rule(self):
        policy = f"queue-v1:two-windows:100ms:{self.min_samples}:{self.slow_percent}:{self.max_gap_ms}"
        return "queue_v1_" + hashlib.sha256(policy.encode()).hexdigest()[:20]


def interval(previous, current, policy):
    if current["line_number"] != previous["line_number"] + 1:
        return None
    gap = current["utc_ms"] - previous["utc_ms"]
    if gap <= 0 or gap > policy.max_gap_ms:
        return None
    first = previous["metrics"].get("job_wait_us_buckets")
    last = current["metrics"].get("job_wait_us_buckets")
    if (
        not isinstance(first, list)
        or not isinstance(last, list)
        or len(first) != 8
        or len(last) != 8
    ):
        return None
    if any(
        isinstance(v, bool) or not isinstance(v, int) or v < 0 for v in first + last
    ):
        return None
    delta = [b - a for a, b in zip(first, last)]
    if any(value < 0 for value in delta):
        return None
    total, slow = sum(delta), delta[-1]
    if total < policy.min_samples:
        return None
    return {
        "total": total,
        "slow": slow,
        "breached": slow * 100 >= total * policy.slow_percent,
    }


def candidates(rows, policy, stats=None):
    if stats is None:
        stats = {}
    stats.update(
        records=0, assessable_intervals=0, unknown_intervals=0, consecutive_pairs=0
    )
    states = {}
    for row in rows:
        stats["records"] += 1
        state = states.get(row["run_id"])
        previous = state["previous"] if state else None
        current_interval = interval(previous, row, policy) if previous else None
        if previous:
            stats[
                "assessable_intervals"
                if current_interval is not None
                else "unknown_intervals"
            ] += 1
        if state and state["previous_assessable"] and current_interval is not None:
            stats["consecutive_pairs"] += 1
        first_interval = state["first_interval"] if state else None
        active = state["active"] if state else False
        if current_interval is None or not current_interval["breached"]:
            first_interval, active = None, False
        elif first_interval is not None and not active:
            yield {
                "run_id": row["run_id"],
                "first_sample_id": first_interval["first_sample_id"],
                "previous_sample_id": previous["id"],
                "current_sample_id": row["id"],
                "first": first_interval["interval"],
                "second": current_interval,
            }
            active = True
        if current_interval is not None and current_interval["breached"]:
            first_interval = {
                "first_sample_id": previous["id"],
                "interval": current_interval,
            }
        states[row["run_id"]] = {
            "previous": row,
            "first_interval": first_interval,
            "active": active,
            "previous_assessable": current_interval is not None,
        }


def advance_live_queue(conn, current, policy):
    """Advance one stream in the caller's transaction, including persisted dedup state."""
    state = (
        conn.execute(
            select(queue_live_state).where(
                queue_live_state.c.run_id == current["run_id"],
                queue_live_state.c.rule == policy.rule,
            )
        )
        .mappings()
        .one_or_none()
    )
    previous = None
    if state:
        previous = (
            conn.execute(
                select(
                    samples.c.id,
                    samples.c.run_id,
                    samples.c.line_number,
                    samples.c.utc_ms,
                    samples.c.metrics,
                ).where(samples.c.id == state["last_sample_id"])
            )
            .mappings()
            .one_or_none()
        )
    observation = interval(previous, current, policy) if previous else None
    active = bool(state["active"]) if state else False
    first_id = state["first_sample_id"] if state else None
    first_slow = state["first_slow"] if state else None
    first_total = state["first_total"] if state else None
    created = 0
    if observation is None or not observation["breached"]:
        active, first_id, first_slow, first_total = False, None, None, None
    else:
        if first_id is not None and not active:
            row = conn.execute(
                mysql_insert(alerts)
                .values(
                    run_id=current["run_id"],
                    previous_sample_id=previous["id"],
                    current_sample_id=current["id"],
                    rule=policy.rule,
                    observed_delta=observation["slow"],
                )
                .prefix_with("IGNORE")
            )
            if row.rowcount:
                conn.execute(
                    insert(queue_evidence).values(
                        alert_id=row.inserted_primary_key[0],
                        first_sample_id=first_id,
                        first_slow=first_slow,
                        first_total=first_total,
                        second_slow=observation["slow"],
                        second_total=observation["total"],
                        min_samples=policy.min_samples,
                        slow_percent=policy.slow_percent,
                        max_gap_ms=policy.max_gap_ms,
                    )
                )
                created = 1
            active = True
        first_id, first_slow, first_total = (
            previous["id"],
            observation["slow"],
            observation["total"],
        )
    values = {
        "last_sample_id": current["id"],
        "first_sample_id": first_id,
        "first_slow": first_slow,
        "first_total": first_total,
        "active": int(active),
    }
    statement = mysql_insert(queue_live_state).values(
        run_id=current["run_id"], rule=policy.rule, **values
    )
    conn.execute(statement.on_duplicate_key_update(**values))
    return created


def live_queue_status(engine, policy=None, *, stream="game_server_local"):
    from gameops.collection.live import live_status

    policy = policy or QueuePolicy()
    freshness = live_status(engine, name=stream)
    if freshness["status"] != "polling":
        return {
            "status": "collector_unavailable",
            "collector_status": freshness["status"],
        }
    with engine.connect() as conn:
        source = conn.scalar(
            select(live_streams.c.source_id).where(live_streams.c.name == stream)
        )
        rows = (
            conn.execute(
                select(
                    samples.c.id,
                    samples.c.run_id,
                    samples.c.line_number,
                    samples.c.utc_ms,
                    samples.c.metrics,
                )
                .where(samples.c.source_id == source)
                .order_by(samples.c.id.desc())
                .limit(3)
            )
            .mappings()
            .all()
        )
        if not rows:
            return {"status": "insufficient_data"}
        latest = rows[0]
        state = (
            conn.execute(
                select(queue_live_state).where(
                    queue_live_state.c.run_id == latest["run_id"],
                    queue_live_state.c.rule == policy.rule,
                )
            )
            .mappings()
            .one_or_none()
        )
        if state is None or state["last_sample_id"] != latest["id"]:
            return {"status": "not_evaluated"}
        rows = list(reversed(rows))
        if len(rows) < 3 or any(row["run_id"] != latest["run_id"] for row in rows):
            return {"status": "insufficient_data"}
        first, second = (
            interval(rows[0], rows[1], policy),
            interval(rows[1], rows[2], policy),
        )
        if first is None or second is None:
            return {"status": "insufficient_data"}
        status = (
            "alert_active"
            if state["active"]
            else ("breach_pending" if second["breached"] else "clear")
        )
        return {
            "status": status,
            "first": first,
            "second": second,
            "rule": policy.rule,
            "note": "queue_metric_only_not_server_health",
        }


def evaluate_queue(engine, policy, source_id=None):
    added = 0
    stats = {}
    with engine.begin() as conn:
        statement = (
            select(
                samples.c.id,
                samples.c.run_id,
                samples.c.line_number,
                samples.c.utc_ms,
                samples.c.metrics,
            )
            .join(runs, runs.c.id == samples.c.run_id)
            .join(sources, sources.c.source_id == runs.c.source_id)
            .where(sources.c.source_kind == "replay")
        )
        if source_id:
            statement = statement.where(runs.c.source_id == source_id)
        rows = conn.execute(
            statement.order_by(samples.c.source_id, samples.c.line_number)
        ).mappings()
        for item in candidates(rows, policy, stats):
            result = conn.execute(
                mysql_insert(alerts)
                .values(
                    run_id=item["run_id"],
                    previous_sample_id=item["previous_sample_id"],
                    current_sample_id=item["current_sample_id"],
                    rule=policy.rule,
                    observed_delta=item["second"]["slow"],
                )
                .prefix_with("IGNORE")
            )
            if result.rowcount:
                conn.execute(
                    insert(queue_evidence).values(
                        alert_id=result.inserted_primary_key[0],
                        first_sample_id=item["first_sample_id"],
                        first_slow=item["first"]["slow"],
                        first_total=item["first"]["total"],
                        second_slow=item["second"]["slow"],
                        second_total=item["second"]["total"],
                        min_samples=policy.min_samples,
                        slow_percent=policy.slow_percent,
                        max_gap_ms=policy.max_gap_ms,
                    )
                )
                added += 1
    return {
        "status": "completed" if stats["consecutive_pairs"] else "insufficient_data",
        "rule": policy.rule,
        "new_alerts": added,
        "coverage": stats,
        "policy": {
            "min_samples": policy.min_samples,
            "slow_percent": policy.slow_percent,
            "max_gap_ms": policy.max_gap_ms,
            "windows": 2,
            "slow_over_ms": 100,
        },
    }


def list_queue_alerts(engine):
    first = samples.alias("first_sample")
    middle = samples.alias("middle_sample")
    last = samples.alias("last_sample")
    statement = (
        select(
            alerts.c.id,
            alerts.c.rule,
            runs.c.source_id,
            first.c.utc_ms.label("start_ms"),
            middle.c.utc_ms.label("middle_ms"),
            last.c.utc_ms.label("end_ms"),
            queue_evidence,
        )
        .select_from(
            queue_evidence.join(alerts, queue_evidence.c.alert_id == alerts.c.id)
            .join(runs, runs.c.id == alerts.c.run_id)
            .join(first, first.c.id == queue_evidence.c.first_sample_id)
            .join(middle, middle.c.id == alerts.c.previous_sample_id)
            .join(last, last.c.id == alerts.c.current_sample_id)
        )
        .order_by(alerts.c.id.desc())
        .limit(100)
    )

    def utc(ms):
        return datetime.fromtimestamp(ms / 1000, UTC).isoformat()

    with engine.connect() as conn:
        output = []
        for row in conn.execute(statement).mappings():
            output.append(
                {
                    "id": row["id"],
                    "source_id": row["source_id"],
                    "rule": row["rule"],
                    "start_utc": utc(row["start_ms"]),
                    "middle_utc": utc(row["middle_ms"]),
                    "end_utc": utc(row["end_ms"]),
                    "first_window": {
                        "slow": row["first_slow"],
                        "total": row["first_total"],
                    },
                    "second_window": {
                        "slow": row["second_slow"],
                        "total": row["second_total"],
                    },
                    "policy": {
                        "min_samples": row["min_samples"],
                        "slow_percent": row["slow_percent"],
                        "max_gap_ms": row["max_gap_ms"],
                    },
                }
            )
        return output
