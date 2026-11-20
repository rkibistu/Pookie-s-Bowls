"""The one client of the AI service, against a fake server (no network).

The request and error shapes come from the service's contract and
docs/openapi.json in the ai-processing-service repo.
"""

import json

import httpx
import pytest

from ai_service import AIError, AIService

CONTRACT = {"type": "json_schema", "schema": {"type": "object"}}


def service(handler):
    return AIService("http://ai:8100", "client-key", "claude-token", transport=httpx.MockTransport(handler))


def error_body(category, reason, retry_after=None):
    return {
        "run_id": "r_42",
        "error": {
            "reason": reason,
            "category": category,
            "message": "for humans only",
            "retry_after": retry_after,
            "details": [],
        },
    }


def test_a_run_sends_the_prompt_data_and_contract_with_both_keys_and_returns_the_output():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"run_id": "r_1", "output": {"kind": "recipe"}, "model_used": "new"})

    output = service(handler).run("Read it.", {"page": "x"}, CONTRACT)

    assert output == {"kind": "recipe"}
    [request] = seen
    assert (request.method, str(request.url)) == ("POST", "http://ai:8100/v1/runs")
    assert request.headers["Authorization"] == "Bearer client-key"
    assert request.headers["X-Claude-Token"] == "claude-token"
    assert request.headers["Content-Type"] == "application/json"
    assert json.loads(request.content) == {
        "prompt": "Read it.",
        "data": {"page": "x"},
        "model": "sonnet",
        "output_contract": CONTRACT,
    }
    assert request.extensions["timeout"]["read"] >= 250


@pytest.mark.parametrize(
    "status, category, reason, retry_after",
    [
        (429, "claude_account", "usage_limit_reached", "2026-11-14T15:45:00Z"),
        (503, "transient", "service_busy", "2026-11-14T15:45:05Z"),
        (422, "request", "output_contract_not_met", None),
        (401, "client", "invalid_client_key", None),
        (500, "service", "internal_error", None),
    ],
)
def test_a_failed_run_raises_its_category_reason_retry_after_and_run_id(status, category, reason, retry_after):
    def handler(request):
        return httpx.Response(status, json=error_body(category, reason, retry_after))

    with pytest.raises(AIError) as failed:
        service(handler).run("Read it.", "", CONTRACT)

    assert (failed.value.category, failed.value.reason) == (category, reason)
    assert failed.value.retry_after == retry_after
    assert failed.value.run_id == "r_42"


@pytest.mark.parametrize("problem", [httpx.ConnectError("refused"), httpx.ReadTimeout("slow")])
def test_a_refused_or_timed_out_connection_is_transient(problem):
    def handler(request):
        raise problem

    with pytest.raises(AIError) as failed:
        service(handler).run("Read it.", "", CONTRACT)

    assert failed.value.category == "transient"
    assert failed.value.run_id is None
