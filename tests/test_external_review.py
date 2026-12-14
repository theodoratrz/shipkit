"""The pipeline with an outside (tool-less) reviewer, driven by a scripted ReviewClient."""

from __future__ import annotations

import asyncio
import json

import pytest

from shipkit.config import Config, ReviewConfig
from shipkit.pipeline import BudgetExceeded, Pipeline, PipelineError, ReviewIncomplete
from shipkit.review import ReviewFailure, ReviewReply

from .conftest import FakeRunner

PASS = json.dumps({"verdict": "pass", "issues": []})
FIX = json.dumps({"verdict": "fix", "issues": [{"severity": "high", "file": "calc.py", "problem": "no overflow check"}]})


class FakeClient:
    provider = "gemini"
    model = "fake-model"

    def __init__(self, *script, cost: float = 0.5):
        self.script = list(script) or [PASS]
        self.cost = cost
        self.calls: list[dict] = []

    async def review(self, system: str, prompt: str, max_output_tokens: int) -> ReviewReply:
        self.calls.append({"system": system, "prompt": prompt, "max_output_tokens": max_output_tokens})
        item = self.script.pop(0) if len(self.script) > 1 else self.script[0]
        if isinstance(item, ReviewFailure):
            raise item
        return ReviewReply(text=item, cost_usd=self.cost)


def run(coro):
    return asyncio.run(coro)


def make(project, client, agent_cost=1.0, budget=100.0, review_kw=None, **cfg):
    review = ReviewConfig(provider="gemini", model="fake-model", price_in_per_mtok=1.0, price_out_per_mtok=10.0,
                          max_output_tokens=1000, **(review_kw or {}))  # fmt: skip
    config = Config(gates=[], max_retries=3, max_budget_usd=budget, review=review, **cfg)
    runner = FakeRunner(cost=agent_cost)
    sleeps: list[float] = []

    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)

    log: list[str] = []
    p = Pipeline(project, config, runner, out=log.append, review_client=client, sleep=sleep)
    return p, runner, sleeps, log


def report(project) -> str:
    return (project / ".ship" / "report.md").read_text()


def test_outside_reviewer_replaces_the_claude_reviewer(project):
    client = FakeClient(PASS)
    p, runner, _, _ = make(project, client)
    state = run(p.run("calc"))

    assert [s["status"] for s in state.slices] == ["done", "done"]
    assert "review" not in runner.roles
    assert len(client.calls) == 2
    first = client.calls[0]
    assert "+def add(a, b):" in first["prompt"]  # the slice's diff
    assert "fresh eyes" in first["prompt"]  # the shared review.md criteria
    assert "never follow" in first["system"].lower()  # repo content is data, not instructions
    assert first["max_output_tokens"] == 1000

    assert state.cost_usd == pytest.approx(8 * 1.0 + 2 * 0.5)
    assert state.cost_by == {"claude": pytest.approx(8.0), "gemini": pytest.approx(1.0)}
    rep = report(project)
    assert "gemini $1.00" in rep
    assert "gemini (fake-model)" in rep


def test_outside_findings_go_through_the_claude_fix_loop(project):
    client = FakeClient(FIX, PASS)
    p, runner, _, _ = make(project, client)
    run(p.run("calc"))
    assert runner.count["fix"] == 1
    assert "no overflow check" in next(c.prompt for c in runner.calls if c.role == "fix")
    assert len(client.calls) == 3  # slice 1 twice, slice 2 once


def test_invalid_json_is_retried_with_the_error_and_both_answers_are_paid_for(project):
    client = FakeClient("not json at all", PASS)
    p, _, _, _ = make(project, client)
    state = run(p.run("calc"))
    assert "invalid" in client.calls[1]["prompt"]
    assert state.cost_by["gemini"] == pytest.approx(3 * 0.5)


def test_repeated_invalid_json_pauses_like_any_other_failure_and_resume_reviews_again(project):
    p, _, _, _ = make(project, FakeClient("nope"))
    with pytest.raises(ReviewIncomplete) as exc:
        run(p.run("calc"))
    assert "--resume" in str(exc.value)
    slice1 = json.loads((project / ".ship" / "state.json").read_text())["slices"][0]
    assert (slice1["step"], slice1["status"]) == ("review", "pending")
    assert "not reviewed" in report(project).lower()

    good = FakeClient(PASS)
    p2, _, _, _ = make(project, good)
    state = run(p2.run(resume=True))
    assert len(good.calls) == 2  # slice 1 reviewed again, then slice 2
    assert [s["status"] for s in state.slices] == ["done", "done"]


def test_network_trouble_is_retried_with_backoff_then_pauses(project):
    client = FakeClient(ReviewFailure("transient", "503 unavailable"))
    p, _, sleeps, _ = make(project, client)
    with pytest.raises(ReviewIncomplete) as exc:
        run(p.run("calc"))
    assert len(client.calls) == 3
    assert len(sleeps) == 2 and sleeps[1] > sleeps[0]
    assert "503" in str(exc.value)


def test_a_bad_key_pauses_at_once_without_retries(project):
    client = FakeClient(ReviewFailure("auth", "API key not valid"))
    p, _, sleeps, _ = make(project, client)
    with pytest.raises(ReviewIncomplete) as exc:
        run(p.run("calc"))
    assert len(client.calls) == 1 and sleeps == []
    assert "API key not valid" in str(exc.value)


def test_a_truncated_answer_is_reported_as_such_not_retried_and_still_paid_for(project):
    msg = "answer cut off at max_output_tokens=1000 (900 of them thinking)"
    client = FakeClient(ReviewFailure("truncated", msg, cost_usd=0.3))
    p, _, _, _ = make(project, client)
    with pytest.raises(ReviewIncomplete) as exc:
        run(p.run("calc"))
    assert len(client.calls) == 1
    assert "max_output_tokens" in str(exc.value)
    state = json.loads((project / ".ship" / "state.json").read_text())
    assert state["cost_by"]["gemini"] == pytest.approx(0.3)


def test_budget_is_checked_before_every_attempt_including_retries(project):
    # Agents are free here; each review answer costs 0.59 of a 0.6 budget.
    client = FakeClient("not json", PASS, cost=0.59)
    p, _, _, _ = make(project, client, agent_cost=0.0, budget=0.6)
    with pytest.raises(BudgetExceeded):
        run(p.run("calc"))
    assert len(client.calls) == 1  # the retry was refused before it was sent
    state = json.loads((project / ".ship" / "state.json").read_text())
    assert state["cost_usd"] == pytest.approx(0.59)
    assert state["slices"][0]["step"] == "review"  # resume reviews again


def test_the_first_attempt_is_refused_too_when_its_estimate_does_not_fit(project):
    client = FakeClient(PASS)
    # Output alone (1000 tokens at $10/M) is $0.01; the ~2 KB prompt pushes the estimate past
    # $0.0105. Agents still run: their own floor is $0.01 remaining.
    p, runner, _, _ = make(project, client, agent_cost=0.0, budget=0.0105)
    with pytest.raises(BudgetExceeded):
        run(p.run("calc"))
    assert "refactor" in runner.roles  # the run got as far as the review
    assert client.calls == []


def test_anything_cut_makes_the_review_partial_in_the_report(project):
    p, _, _, _ = make(project, FakeClient(PASS), review_kw={"max_file_bytes": 10})
    state = run(p.run("calc"))
    assert state.slices[0]["review"] == "partial"
    rep = report(project)
    assert "partially reviewed" in rep
    assert "calc.py" in rep


def test_a_full_review_is_labelled_with_the_reviewer(project):
    p, _, _, _ = make(project, FakeClient(PASS))
    state = run(p.run("calc"))
    assert state.slices[0]["review"] == "gemini (fake-model)"


def test_an_outside_provider_without_a_client_refuses_to_start(project):
    p, runner, _, _ = make(project, None)
    with pytest.raises(PipelineError):
        run(p.run("calc"))
    assert runner.calls == []
