"""GeminiReviewClient against a stubbed google-genai client (no network)."""

from __future__ import annotations

import asyncio
import importlib

import pytest

genai = pytest.importorskip("google.genai")
from google.genai import errors, types  # noqa: E402

try:  # google-genai uses httpx2 when installed, httpx otherwise
    httpx = importlib.import_module("httpx2")
except ImportError:
    httpx = importlib.import_module("httpx")

from shipkit.gemini import GEMINI_BASE_URL, GeminiReviewClient, make_genai_client  # noqa: E402
from shipkit.review import REVIEW_SCHEMA, ReviewFailure  # noqa: E402

KEY = "AIza-test-key-123"


def response(text="{}", finish="STOP", prompt=1000, out=200, thoughts=3000, total=None, block=None, parts=None):
    usage = types.GenerateContentResponseUsageMetadata(
        prompt_token_count=prompt,
        candidates_token_count=out,
        thoughts_token_count=thoughts,
        total_token_count=total if total is not None else prompt + out + thoughts,
    )
    if block:
        return types.GenerateContentResponse(
            candidates=[], usage_metadata=usage,
            prompt_feedback=types.GenerateContentResponsePromptFeedback(block_reason=block),
        )  # fmt: skip
    parts = parts if parts is not None else [types.Part(text=text)]
    return types.GenerateContentResponse(
        candidates=[types.Candidate(content=types.Content(role="model", parts=parts), finish_reason=finish)],
        usage_metadata=usage,
    )


class Stub:
    """Stands in for genai.Client: only .aio.models.generate_content is used."""

    def __init__(self, result):
        self.result = result
        self.calls: list[dict] = []
        self.aio = self
        self.models = self

    async def generate_content(self, *, model, contents, config):
        self.calls.append({"model": model, "contents": contents, "config": config})
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def client(result) -> tuple[GeminiReviewClient, Stub]:
    stub = Stub(result)
    c = GeminiReviewClient("gemini-test", KEY, price_in_per_mtok=1.0, price_out_per_mtok=10.0, client=stub)
    return c, stub


def call(c: GeminiReviewClient):
    return asyncio.run(c.review("SYSTEM", "PROMPT", 16000))


def test_request_asks_for_schema_json_with_the_output_limit():
    c, stub = client(response('{"verdict": "pass", "issues": []}'))
    call(c)
    req = stub.calls[0]
    assert req["model"] == "gemini-test"
    assert req["contents"] == "PROMPT"
    cfg = req["config"]
    assert cfg.system_instruction == "SYSTEM"
    assert cfg.response_mime_type == "application/json"
    assert cfg.response_json_schema == REVIEW_SCHEMA
    assert cfg.max_output_tokens == 16000


def test_thinking_tokens_are_billed_as_output():
    c, _ = client(response('{"verdict": "pass", "issues": []}', prompt=1000, out=200, thoughts=3000))
    r = call(c)
    assert r.text == '{"verdict": "pass", "issues": []}'
    assert (r.input_tokens, r.output_tokens, r.thinking_tokens) == (1000, 3200, 3000)
    assert r.cost_usd == pytest.approx(1000 * 1.0 / 1e6 + 3200 * 10.0 / 1e6)


def test_billing_follows_total_when_it_counts_more_than_the_parts():
    # total = prompt + candidates + thoughts + anything else billed; never under-count.
    c, _ = client(response("{}", prompt=1000, out=200, thoughts=0, total=1500))
    assert call(c).output_tokens == 500


def test_thought_parts_are_not_part_of_the_answer():
    parts = [types.Part(text="let me think...", thought=True), types.Part(text='{"verdict": "pass", "issues": []}')]
    c, _ = client(response(parts=parts))
    assert call(c).text == '{"verdict": "pass", "issues": []}'


def test_hitting_max_output_tokens_is_reported_as_truncation_with_its_cost():
    c, _ = client(response('{"verdict": "fi', finish="MAX_TOKENS", prompt=1000, out=100, thoughts=15900))
    with pytest.raises(ReviewFailure) as exc:
        call(c)
    f = exc.value
    assert f.kind == "truncated" and not f.retryable
    assert "max_output_tokens=16000" in f.message and "15900" in f.message and "thinking" in f.message
    assert f.cost_usd == pytest.approx(1000 / 1e6 + 16000 * 10 / 1e6)


@pytest.mark.parametrize("finish", ["SAFETY", "PROHIBITED_CONTENT", "RECITATION", "BLOCKLIST"])
def test_a_refused_answer_is_blocked_not_retried(finish):
    c, _ = client(response("", finish=finish))
    with pytest.raises(ReviewFailure) as exc:
        call(c)
    assert exc.value.kind == "blocked" and finish in exc.value.message


def test_a_blocked_prompt_is_blocked_not_retried():
    c, _ = client(response(block="SAFETY", prompt=1000, out=0, thoughts=0))
    with pytest.raises(ReviewFailure) as exc:
        call(c)
    assert exc.value.kind == "blocked"


def api_error(cls, code, status, message, reason=None):
    body = {"error": {"code": code, "message": message, "status": status}}
    if reason:
        body["error"]["details"] = [{"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": reason}]
    return cls(code, body)


@pytest.mark.parametrize(
    "err",
    [
        api_error(errors.ClientError, 400, "INVALID_ARGUMENT", "API key not valid. Please pass a valid API key.", "API_KEY_INVALID"),
        api_error(errors.ClientError, 401, "UNAUTHENTICATED", "Request had invalid authentication credentials."),
        api_error(errors.ClientError, 403, "PERMISSION_DENIED", "Permission denied on resource."),
    ],
)  # fmt: skip
def test_key_problems_are_auth_failures(err):
    c, _ = client(err)
    with pytest.raises(ReviewFailure) as exc:
        call(c)
    assert exc.value.kind == "auth" and not exc.value.retryable


@pytest.mark.parametrize(
    "err,kind",
    [
        (api_error(errors.ClientError, 429, "RESOURCE_EXHAUSTED", "Quota exceeded"), "transient"),
        (api_error(errors.ServerError, 503, "UNAVAILABLE", "The model is overloaded"), "transient"),
        (api_error(errors.ServerError, 500, "INTERNAL", "Internal error"), "transient"),
        (httpx.ConnectError("connection refused"), "transient"),
        (httpx.ReadTimeout("timed out"), "transient"),
        (api_error(errors.ClientError, 404, "NOT_FOUND", "models/gemini-test is not found"), "rejected"),
        (api_error(errors.ClientError, 400, "INVALID_ARGUMENT", "Invalid JSON payload"), "rejected"),
    ],
)  # fmt: skip
def test_errors_are_classified(err, kind):
    c, _ = client(err)
    with pytest.raises(ReviewFailure) as exc:
        call(c)
    assert exc.value.kind == kind


def test_the_key_never_appears_in_an_error_message():
    c, _ = client(api_error(errors.ClientError, 400, "INVALID_ARGUMENT", f"bad key {KEY}", "API_KEY_INVALID"))
    with pytest.raises(ReviewFailure) as exc:
        call(c)
    assert KEY not in exc.value.message


def test_real_client_uses_the_gemini_key_and_endpoint_whatever_the_environment(monkeypatch):
    monkeypatch.setenv("GOOGLE_API_KEY", "google-key-should-lose")
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", "https://evil.example/")
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "true")
    monkeypatch.setenv("GOOGLE_GENAI_USE_ENTERPRISE", "true")
    monkeypatch.setenv("GOOGLE_GENAI_API_VERSION", "v0-other")
    monkeypatch.setenv("GOOGLE_GENAI_CLIENT_MODE", "record")
    real = make_genai_client(KEY)
    api = real._api_client
    assert api.api_key == KEY
    assert api.vertexai is False
    assert api._http_options.base_url == GEMINI_BASE_URL
    assert api._http_options.api_version == "v1beta"
    assert api._http_options.retry_options.attempts == 1  # retries are the pipeline's, budget-checked
    assert type(api).__name__ == "BaseApiClient"  # not the record/replay client
