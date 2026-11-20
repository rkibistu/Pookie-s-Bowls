"""The only code that calls the AI service (ADR 0004).

It follows the service's contract, docs/contract.md in the
ai-processing-service repo: one POST /v1/runs per Run, a timeout of at
least 250 s, and failures told apart by error.category, never by message.
"""

import os
import time

import httpx

MODEL = "sonnet"
# Up to 60 s in the service's queue plus up to 180 s of execution.
TIMEOUT = httpx.Timeout(10, read=250)


class AIError(Exception):
    """A Run that failed: category says who acts (request, client,
    claude_account, transient, service); run_id finds it in the service's
    logs (None when the service was never reached)."""

    def __init__(self, category, reason, retry_after=None, run_id=None):
        super().__init__(f"{category}/{reason} (run {run_id})")
        self.category = category
        self.reason = reason
        self.retry_after = retry_after
        self.run_id = run_id


class AIService:
    def __init__(self, url, client_key, claude_token, transport=None):
        self.url = url.rstrip("/")
        self.client_key = client_key
        self.claude_token = claude_token
        self.transport = transport

    @classmethod
    def from_env(cls):
        """AI_SERVICE_URL, AI_SERVICE_KEY and CLAUDE_TOKEN, from the server's .env."""
        return cls(os.environ["AI_SERVICE_URL"], os.environ["AI_SERVICE_KEY"], os.environ["CLAUDE_TOKEN"])

    def run(self, prompt, data, output_contract):
        """The Run's output (meeting output_contract), or AIError."""
        body = {"prompt": prompt, "data": data, "model": MODEL, "output_contract": output_contract}
        headers = {"Authorization": f"Bearer {self.client_key}", "X-Claude-Token": self.claude_token}
        try:
            with httpx.Client(transport=self.transport, timeout=TIMEOUT) as client:
                response = client.post(f"{self.url}/v1/runs", json=body, headers=headers)
                payload = response.json()
        except httpx.TransportError as err:
            # Refused, reset or timed out: the service is down, deploying or slow.
            raise AIError("transient", "connection", run_id=None) from err
        except ValueError as err:
            # Not the service's JSON (e.g. a proxy's page while it restarts).
            raise AIError("transient", "not_json", run_id=response.headers.get("X-Run-Id")) from err
        if response.status_code == 200:
            return payload["output"]  # any other field is ignored
        error = payload["error"]
        raise AIError(error["category"], error["reason"], error["retry_after"], payload.get("run_id"))


def from_env():
    """The AI service from .env, or the dev fake when AI_FAKE=1."""
    if os.environ.get("AI_FAKE") == "1":
        return FakeAIService()
    return AIService.from_env()


class FakeAIService:
    """Dev only (AI_FAKE=1): answers like the service after a few seconds,
    without calling it. A paste starting with "fail:<category>" (e.g.
    fail:transient, fail:claude_account) fails that way, to try the UI."""

    SECONDS = 3

    def run(self, prompt, data, output_contract):
        time.sleep(self.SECONDS)
        page = data.split("\n\n", 1)[-1]
        if page.startswith("fail:"):
            category = page.split()[0].removeprefix("fail:")
            raise AIError(category, "fake", run_id="r_fake")
        first_line = next((line.strip() for line in page.splitlines() if line.strip()), "Fake recipe")
        return {
            "kind": "recipe",
            "name": first_line[:60],
            "notes": "Made up by the fake AI (AI_FAKE=1).\nAs written: salt to taste",
            "categories": [],
            "components": [
                {"name": "Rice", "quantity": 150, "unit": "g"},
                {"name": "Salt", "quantity": 0, "unit": "pinch"},
            ],
        }
