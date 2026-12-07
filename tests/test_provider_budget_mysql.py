import json
import os
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select, update

from gameops.investigations.agent_runtime import AgentFailure
from gameops.investigations.openai_gateway import OpenAIResponsesModel
from gameops.investigations.provider_budget import BUDGET_NAME, RESERVE_MICROUSD
from gameops.storage.database import create_agent_engine
from gameops.storage.schema import provider_budget, provider_calls


@pytest.mark.skipif(
    os.getenv("GAMEOPS_MYSQL_INTEGRATION") != "1", reason="explicit opt-in required"
)
def test_provider_reservation_success_and_uncertain_without_network():
    engine = create_agent_engine()
    conn = engine.connect()
    transaction = conn.begin()

    class TransactionEngine:
        @contextmanager
        def begin(self):
            yield conn

        @contextmanager
        def connect(self):
            yield conn

    class FakeResponses:
        def __init__(self, mode):
            self.mode = mode
            self.payloads = []

        def create(self, **payload):
            self.payloads.append(payload)
            if self.mode == "error":
                raise TimeoutError("sensitive raw provider error")
            usage = (
                None
                if self.mode == "missing"
                else SimpleNamespace(input_tokens=100, output_tokens=10)
            )
            call = SimpleNamespace(
                type="function_call", name="get_alert", arguments=json.dumps({})
            )
            return SimpleNamespace(status="completed", output=[call], usage=usage)

    try:
        local = TransactionEngine()
        good = FakeResponses("good")
        assert (
            OpenAIResponsesModel(local, SimpleNamespace(responses=good))
            .next_action([])
            .name
            == "get_alert"
        )
        assert good.payloads[0]["store"] is False
        budget = (
            conn.execute(
                select(provider_budget).where(provider_budget.c.name == BUDGET_NAME)
            )
            .mappings()
            .one()
        )
        assert budget["spent_microusd"] >= 300
        before = budget["reserved_microusd"]
        for mode, code in [
            ("error", "provider_request_uncertain"),
            ("missing", "provider_usage_unknown"),
        ]:
            with pytest.raises(AgentFailure, match=code):
                OpenAIResponsesModel(
                    local, SimpleNamespace(responses=FakeResponses(mode))
                ).next_action([])
        budget = (
            conn.execute(
                select(provider_budget).where(provider_budget.c.name == BUDGET_NAME)
            )
            .mappings()
            .one()
        )
        assert budget["reserved_microusd"] == before + 2 * RESERVE_MICROUSD
        assert (
            conn.scalar(
                select(func.count())
                .select_from(provider_calls)
                .where(
                    provider_calls.c.budget_name == BUDGET_NAME,
                    provider_calls.c.status == "uncertain",
                )
            )
            >= 2
        )
        conn.execute(
            update(provider_budget)
            .where(provider_budget.c.name == BUDGET_NAME)
            .values(
                limit_microusd=budget["spent_microusd"]
                + budget["reserved_microusd"]
                + RESERVE_MICROUSD
                - 1
            )
        )
        blocked = FakeResponses("good")
        with pytest.raises(AgentFailure, match="budget_exhausted"):
            OpenAIResponsesModel(local, SimpleNamespace(responses=blocked)).next_action(
                []
            )
        assert blocked.payloads == []
    finally:
        transaction.rollback()
        conn.close()
        engine.dispose()
