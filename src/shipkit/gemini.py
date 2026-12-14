"""Gemini as an outside reviewer (pip install shipkit[gemini]).

One request per review: system instruction, the prompt with the bundle, JSON output against
REVIEW_SCHEMA. Everything that decides where the request goes is pinned here, so nothing in
the environment can redirect it or swap the key: GOOGLE_API_KEY, GOOGLE_GEMINI_BASE_URL,
GOOGLE_GENAI_USE_VERTEXAI / _ENTERPRISE, GOOGLE_GENAI_API_VERSION and the record/replay
debug modes are all overridden.
"""

from __future__ import annotations

from typing import Any

from .review import REVIEW_SCHEMA, ReviewFailure, ReviewReply

GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/"
API_VERSION = "v1beta"
TIMEOUT_MS = 300_000
BLOCKED = {"SAFETY", "RECITATION", "LANGUAGE", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII", "OTHER"}


def make_genai_client(api_key: str) -> Any:
    from google import genai
    from google.genai import types
    from google.genai.client import DebugConfig

    return genai.Client(
        api_key=api_key,
        vertexai=False,
        http_options=types.HttpOptions(
            base_url=GEMINI_BASE_URL,
            api_version=API_VERSION,
            timeout=TIMEOUT_MS,
            retry_options=types.HttpRetryOptions(attempts=1),
        ),
        debug_config=DebugConfig(client_mode=None, replays_directory=None, replay_id=None),
    )


class GeminiReviewClient:
    provider = "gemini"

    def __init__(self, model: str, api_key: str, price_in_per_mtok: float, price_out_per_mtok: float, client: Any = None):
        self.model = model
        self._key = api_key
        self.price_in = price_in_per_mtok
        self.price_out = price_out_per_mtok
        self._client = client if client is not None else make_genai_client(api_key)

    async def review(self, system: str, prompt: str, max_output_tokens: int) -> ReviewReply:
        from google.genai import types

        config = types.GenerateContentConfig(
            system_instruction=system,
            response_mime_type="application/json",
            response_json_schema=REVIEW_SCHEMA,
            max_output_tokens=max_output_tokens,
        )
        try:
            resp = await self._client.aio.models.generate_content(model=self.model, contents=prompt, config=config)
        except Exception as e:  # noqa: BLE001 - classified below, never swallowed
            raise self._classify(e) from e

        prompt_t, out_t, thinking_t = _tokens(resp)
        cost = prompt_t * self.price_in / 1e6 + out_t * self.price_out / 1e6

        feedback = getattr(resp, "prompt_feedback", None)
        if feedback is not None and getattr(feedback, "block_reason", None):
            raise ReviewFailure("blocked", f"the request was blocked ({_name(feedback.block_reason)})", cost)
        candidates = resp.candidates or []
        if not candidates:
            raise ReviewFailure("blocked", "no answer was returned", cost)
        cand = candidates[0]
        finish = _name(cand.finish_reason)
        if finish == "MAX_TOKENS":
            raise ReviewFailure(
                "truncated",
                f"the answer was cut off at max_output_tokens={max_output_tokens} "
                f"({thinking_t} of the {out_t} output tokens were thinking). "
                "Raise [ship.review] max_output_tokens in ship.toml, then run --resume.",
                cost,
            )
        if finish in BLOCKED:
            raise ReviewFailure("blocked", f"the answer was refused (finish reason {finish})", cost)

        parts = (cand.content.parts if cand.content and cand.content.parts else []) or []
        text = "".join(p.text for p in parts if p.text and not getattr(p, "thought", False))
        return ReviewReply(text=text, cost_usd=cost, input_tokens=prompt_t, output_tokens=out_t, thinking_tokens=thinking_t)

    def _classify(self, e: Exception) -> ReviewFailure:
        from google.genai import errors

        msg = self._scrub(str(getattr(e, "message", None) or e))[:400]
        if isinstance(e, errors.APIError):
            code = int(getattr(e, "code", 0) or 0)
            text = f"{msg} {self._scrub(str(getattr(e, 'details', '')))}"
            if code in (401, 403) or "API_KEY_INVALID" in text or "API key not valid" in text:
                return ReviewFailure("auth", f"Gemini rejected the key in GEMINI_API_KEY ({code}): {msg}")
            if code == 429 or code >= 500:
                return ReviewFailure("transient", f"Gemini error {code}: {msg}")
            return ReviewFailure("rejected", f"Gemini rejected the request ({code}): {msg}")
        if _is_network_error(e):
            return ReviewFailure("transient", f"network error talking to Gemini: {type(e).__name__}: {msg}")
        return ReviewFailure("rejected", f"unexpected error from the Gemini client: {type(e).__name__}: {msg}")

    def _scrub(self, text: str) -> str:
        return text.replace(self._key, "***") if self._key else text


def _tokens(resp: Any) -> tuple[int, int, int]:
    """(input, output incl. thinking, thinking). Output follows total_token_count when that is
    larger, so anything billed that the parts miss is still counted."""
    u = getattr(resp, "usage_metadata", None)
    if u is None:
        return 0, 0, 0
    prompt_t = u.prompt_token_count or 0
    thinking_t = u.thoughts_token_count or 0
    parts = (u.candidates_token_count or 0) + thinking_t
    total = u.total_token_count or 0
    return prompt_t, max(parts, total - prompt_t), thinking_t


def _name(value: Any) -> str:
    return str(getattr(value, "name", value) or "")


def _is_network_error(e: Exception) -> bool:
    if isinstance(e, (TimeoutError, ConnectionError)):
        return True
    for mod in ("httpx", "httpx2"):
        try:
            lib = __import__(mod)
        except ImportError:
            continue
        if isinstance(e, lib.TransportError):
            return True
    return False
