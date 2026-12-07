"""Conservative local reservations; never claims to be authoritative billing."""

from uuid import uuid4

from sqlalchemy import func, insert, select, update
from sqlalchemy.dialects.mysql import insert as mysql_insert

from gameops.investigations.agent_runtime import AgentFailure
from gameops.storage.schema import provider_budget, provider_call_jobs, provider_calls

BUDGET_NAME = "openai_test"
LIMIT_MICROUSD = 10_000_000
RESERVE_MICROUSD = 200_000
MAX_INPUT_TOKENS = 65_536
MAX_OUTPUT_TOKENS = 1536


def reserve(engine, job_id=None):
    call_id = str(uuid4())
    with engine.begin() as conn:
        conn.execute(
            mysql_insert(provider_budget)
            .values(
                name=BUDGET_NAME,
                limit_microusd=LIMIT_MICROUSD,
                spent_microusd=0,
                reserved_microusd=0,
            )
            .prefix_with("IGNORE")
        )
        budget = (
            conn.execute(
                select(provider_budget)
                .where(provider_budget.c.name == BUDGET_NAME)
                .with_for_update()
            )
            .mappings()
            .one()
        )
        # Never raise or automatically lower a previously configured cap.
        if budget["limit_microusd"] > LIMIT_MICROUSD:
            raise AgentFailure("budget_configuration_invalid")
        if (
            budget["spent_microusd"] + budget["reserved_microusd"] + RESERVE_MICROUSD
            > budget["limit_microusd"]
        ):
            raise AgentFailure("budget_exhausted")
        conn.execute(
            update(provider_budget)
            .where(provider_budget.c.name == BUDGET_NAME)
            .values(
                reserved_microusd=provider_budget.c.reserved_microusd + RESERVE_MICROUSD
            )
        )
        conn.execute(
            insert(provider_calls).values(
                id=call_id,
                budget_name=BUDGET_NAME,
                model="gpt-6-luna",
                status="reserved",
                reserved_microusd=RESERVE_MICROUSD,
            )
        )
        if job_id is not None:
            conn.execute(
                insert(provider_call_jobs).values(call_id=call_id, job_id=job_id)
            )
    return call_id


def mark_uncertain(engine, call_id):
    # Keep the full reservation: a timeout can still be billable.
    with engine.begin() as conn:
        conn.execute(
            update(provider_calls)
            .where(
                provider_calls.c.id == call_id, provider_calls.c.status == "reserved"
            )
            .values(status="uncertain")
        )


def settle(engine, call_id, input_tokens, output_tokens):
    if (
        type(input_tokens) is not int
        or type(output_tokens) is not int
        or input_tokens < 0
        or output_tokens < 0
        or input_tokens > MAX_INPUT_TOKENS
        or output_tokens > MAX_OUTPUT_TOKENS
    ):
        mark_uncertain(engine, call_id)
        raise AgentFailure("provider_usage_unknown")
    # Reserve and charge more than current standard prices: $2/$10 per million tokens,
    # without cache discounts. This estimate is not an invoice or account-wide cap.
    estimated_microusd = 2 * input_tokens + 10 * output_tokens
    with engine.begin() as conn:
        call = (
            conn.execute(
                select(provider_calls)
                .where(provider_calls.c.id == call_id)
                .with_for_update()
            )
            .mappings()
            .one()
        )
        if call["status"] != "reserved":
            raise AgentFailure("provider_usage_unknown")
        budget = (
            conn.execute(
                select(provider_budget)
                .where(provider_budget.c.name == BUDGET_NAME)
                .with_for_update()
            )
            .mappings()
            .one()
        )
        if (
            estimated_microusd > call["reserved_microusd"]
            or budget["reserved_microusd"] < call["reserved_microusd"]
        ):
            raise AgentFailure("provider_usage_unknown")
        conn.execute(
            update(provider_calls)
            .where(provider_calls.c.id == call_id)
            .values(
                status="settled",
                charged_microusd=estimated_microusd,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
            )
        )
        conn.execute(
            update(provider_budget)
            .where(provider_budget.c.name == BUDGET_NAME)
            .values(
                reserved_microusd=provider_budget.c.reserved_microusd
                - call["reserved_microusd"],
                spent_microusd=provider_budget.c.spent_microusd + estimated_microusd,
            )
        )


def status(engine):
    with engine.connect() as conn:
        row = (
            conn.execute(
                select(provider_budget).where(provider_budget.c.name == BUDGET_NAME)
            )
            .mappings()
            .one_or_none()
        )
        return dict(row) if row else {"name": BUDGET_NAME, "status": "not_initialized"}


def job_usage(conn, job_id):
    rows = (
        conn.execute(
            select(
                provider_calls.c.status,
                func.count().label("count"),
                func.sum(provider_calls.c.input_tokens).label("input_tokens"),
                func.sum(provider_calls.c.output_tokens).label("output_tokens"),
                func.sum(provider_calls.c.charged_microusd).label("estimated_microusd"),
            )
            .join(
                provider_call_jobs, provider_call_jobs.c.call_id == provider_calls.c.id
            )
            .where(provider_call_jobs.c.job_id == job_id)
            .group_by(provider_calls.c.status)
        )
        .mappings()
        .all()
    )
    return [dict(row) for row in rows]
