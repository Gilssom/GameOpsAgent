"""Explicit opt-in provider wrapper with conservative request accounting."""

from gameops.investigations.agent_runtime import AgentFailure
from gameops.investigations.openai_contract import build_request, parse_response
from gameops.investigations.provider_budget import mark_uncertain, reserve, settle


class OpenAIResponsesModel:
    def __init__(self, engine, client, job_id=None):
        self.engine = engine
        self.client = client
        self.job_id = job_id
        self.analysis = None

    def next_action(self, history):
        payload = build_request(history)
        response = self._send(payload)
        action = parse_response(response, history)
        if action.analysis is not None:
            self.analysis = action.analysis
        return action

    def analyze_queue(self, evidence):
        from gameops.investigations.queue_investigation import (
            parse_queue_response,
            queue_request,
        )

        return parse_queue_response(self._send(queue_request(evidence)))

    def _send(self, payload):
        call_id = reserve(self.engine, self.job_id)
        try:
            response = self.client.responses.create(**payload)
        except Exception as exc:  # noqa: BLE001 - do not leak SDK error or repeat uncertain request
            from openai import APITimeoutError

            mark_uncertain(self.engine, call_id)
            code = (
                "provider_timeout_uncertain"
                if isinstance(exc, APITimeoutError)
                else "provider_request_uncertain"
            )
            raise AgentFailure(code) from None
        usage = getattr(response, "usage", None)
        try:
            settle(
                self.engine,
                call_id,
                getattr(usage, "input_tokens", None),
                getattr(usage, "output_tokens", None),
            )
        except Exception:  # noqa: BLE001 - retain reservation if accounting cannot be confirmed
            mark_uncertain(self.engine, call_id)
            raise AgentFailure("provider_usage_unknown") from None
        return response


def build_openai_client(*, timeout_seconds=8.0):
    """Read the key locally; callers must not log the client or key."""
    from openai import OpenAI

    from gameops.storage.secrets import openai_api_key

    return OpenAI(
        api_key=openai_api_key(),
        base_url="https://api.openai.com/v1",
        max_retries=0,
        timeout=timeout_seconds,
    )
