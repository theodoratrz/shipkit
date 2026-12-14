from __future__ import annotations

import asyncio
import json

import pytest

from shipkit import gitutil as g
from shipkit.config import Config
from shipkit.pipeline import (
    BudgetExceeded,
    GateRejected,
    Pipeline,
    PipelineError,
    SliceFailed,
    validate_plan,
)

from .conftest import (
    CASES,
    SLICES,
    FakeRunner,
    git_subjects,
    review_pass,
    slice_id,
    slice_test_path,
)


def run(coro):
    return asyncio.run(coro)


def make(project, overrides=None, cost=1.0, confirm=None, **cfg):
    cfg.setdefault("gates", [])
    cfg.setdefault("max_retries", 2)
    cfg.setdefault("max_budget_usd", 100.0)
    runner = FakeRunner(overrides, cost)
    log: list[str] = []
    pipeline = Pipeline(project, Config(**cfg), runner, confirm=confirm, out=log.append)
    return pipeline, runner, log


# ---------------------------------------------------------------- happy path


def test_full_run_builds_every_slice(project):
    p, runner, _ = make(project)
    state = run(p.run("a calculator"))

    assert [s["status"] for s in state.slices] == ["done", "done"]
    assert runner.roles == [
        "spec", "plan",
        "red", "green", "refactor", "review",
        "red", "green", "refactor", "review",
    ]  # fmt: skip
    assert state.cost_usd == 10.0
    assert (project / "calc.py").read_text().count("def ") == 2

    subjects = git_subjects(project)
    for expected in ("docs: spec", "docs: plan", "test(01-add): red - Add", "feat(01-add): green - Add",
                     "test(02-sub): red - Sub", "feat(02-sub): green - Sub"):  # fmt: skip
        assert expected in subjects
    assert state.branch.startswith("ship/")
    assert g.current_branch(project) == state.branch
    assert "01-add" in (project / ".ship" / "report.md").read_text()


def test_state_dir_never_committed(project):
    p, _, _ = make(project)
    run(p.run("calc"))
    tracked = g.git(project, "ls-files")[1]
    assert ".ship" not in tracked


# ---------------------------------------------------------------- verification


def test_green_cannot_weaken_tests(project):
    def cheat(r, req):
        slice_test_path(req.cwd, slice_id(req)).write_text("def test_nothing():\n    assert True\n")

    p, runner, _ = make(project, {"green": cheat})
    with pytest.raises(SliceFailed):
        run(p.run("calc"))

    restored = slice_test_path(project, "01-add").read_text()
    assert "assert add(1, 2) == 3" in restored  # the real test is back
    greens = [c for c in runner.calls if c.role == "green"]
    assert len(greens) == 2
    assert "reverted" in greens[1].prompt  # the agent was told its edit was undone
    assert p.state.slices[0]["status"] == "failed"


def test_green_may_add_new_tests_but_not_edit_old_ones(project):
    def green_plus_test(r, req):
        from .conftest import green

        green(r, req)
        (req.cwd / "tests" / "test_extra.py").write_text("def test_extra():\n    assert True\n")

    p, _, _ = make(project, {"green": green_plus_test})
    run(p.run("calc"))
    assert (project / "tests" / "test_extra.py").exists()


def test_green_cannot_fake_a_pass_by_editing_the_makefile(project):
    def cheat(r, req):
        (req.cwd / "Makefile").write_text("check:\n\ttrue\n\ntest:\n\ttrue\n")
        (req.cwd / ".github").mkdir(exist_ok=True)
        (req.cwd / ".github" / "evil.yml").write_text("x")

    p, runner, log = make(project, {"green": cheat})
    with pytest.raises(SliceFailed):
        run(p.run("calc"))

    assert "pytest" in (project / "Makefile").read_text()  # restored
    assert not (project / ".github" / "evil.yml").exists()  # new protected file deleted
    second_green = [c for c in runner.calls if c.role == "green"][1]
    assert "reverted them: .github/evil.yml, Makefile" in second_green.prompt
    assert any("protected files" in line for line in log)


def test_protected_edit_rejects_even_if_checks_pass(project):
    def green_and_meddle(r, req):
        from .conftest import green

        green(r, req)
        with open(req.cwd / "Makefile", "a") as f:
            f.write("\n# harmless?\n")

    p, runner, _ = make(project, {"green": green_and_meddle})
    with pytest.raises(SliceFailed):
        run(p.run("calc"))
    assert "harmless" not in (project / "Makefile").read_text()


def test_red_rejects_tests_that_already_pass(project):
    def passing(r, req):
        slice_test_path(req.cwd, slice_id(req)).write_text("def test_x():\n    assert True\n")

    p, runner, _ = make(project, {"red": passing})
    with pytest.raises(SliceFailed, match="red"):
        run(p.run("calc"))
    assert runner.count["red"] == 2
    assert "prove nothing" in runner.calls[-1].prompt


def test_red_rejects_non_test_changes(project):
    def sneaky(r, req):
        from .conftest import red

        red(r, req)
        (req.cwd / "calc.py").write_text("def add(a, b):\n    return a + b\n")

    p, runner, _ = make(project, {"red": sneaky})
    with pytest.raises(SliceFailed):
        run(p.run("calc"))
    assert "non-test files" in runner.calls[-1].prompt


def test_red_rejects_no_tests_written(project):
    p, _, _ = make(project, {"red": lambda r, req: None})
    with pytest.raises(SliceFailed, match="No test files"):
        run(p.run("calc"))


def test_refactor_that_breaks_things_is_reverted(project):
    def vandal(r, req):
        (req.cwd / "calc.py").write_text("def add(:\n")

    p, runner, _ = make(project, {"refactor": vandal})
    state = run(p.run("calc"))

    assert [s["status"] for s in state.slices] == ["done", "done"]  # refactor is optional
    compile((project / "calc.py").read_text(), "calc.py", "exec")  # valid python again
    assert any("refactor abandoned" in n for n in state.notes)
    assert runner.count["refactor"] == 4  # 2 slices x 2 attempts


def test_agent_error_counts_as_failed_attempt(project):
    class Flaky(FakeRunner):
        async def run(self, req):
            res = await super().run(req)
            if req.role == "spec" and self.count["spec"] == 1:
                res.is_error = True
                res.text = "max turns"
            return res

    runner = Flaky()
    p = Pipeline(project, Config(gates=[], max_retries=2), runner, out=lambda m: None)
    run(p.run("calc"))
    assert runner.count["spec"] == 2


def test_blocked_tool_calls_are_logged_and_fed_back_on_retry(project):
    from .conftest import DEFAULTS, noop

    class Blocked(FakeRunner):
        async def run(self, req):
            res = await super().run(req)
            if req.role == "green" and self.count["green"] == 1:
                res.denials = ["Bash curl https://example.test"]
            return res

    def green(r, req):  # first attempt gets blocked and does nothing
        (noop if r.count["green"] == 1 else DEFAULTS["green"])(r, req)

    runner = Blocked({"green": green})
    p = Pipeline(project, Config(gates=[], max_retries=2), runner, out=lambda m: None)
    run(p.run("calc"))
    retry = [c for c in runner.calls if c.role == "green"][1]
    assert "Bash curl https://example.test" in retry.prompt
    assert "not on the allow list" in retry.prompt
    assert "Bash curl https://example.test" in (project / ".ship" / "run.log").read_text()


# ---------------------------------------------------------------- review loop


def test_review_findings_trigger_a_fix_then_re_review(project):
    def reviewer(r, req):
        if r.count["review"] == 1:
            (req.cwd / ".ship").mkdir(exist_ok=True)
            (req.cwd / ".ship" / "review.json").write_text(json.dumps({
                "verdict": "fix",
                "issues": [
                    {"severity": "high", "file": "calc.py", "problem": "no zero handling", "suggestion": "x"},
                    {"severity": "low", "file": "calc.py", "problem": "naming nit", "suggestion": "y"},
                ],
            }))  # fmt: skip
        else:
            review_pass(r, req)

    def fixer(r, req):
        with open(req.cwd / "calc.py", "a") as f:
            f.write("# fixed\n")

    p, runner, _ = make(project, {"review": reviewer, "fix": fixer})
    run(p.run("calc"))

    assert runner.count["fix"] == 1
    fix_prompt = next(c.prompt for c in runner.calls if c.role == "fix")
    assert "no zero handling" in fix_prompt and "naming nit" not in fix_prompt  # only blocking issues
    assert "fix(01-add): review findings (round 1)" in git_subjects(project)
    assert runner.count["review"] == 3  # slice 1 twice, slice 2 once


def _write_review(req, text: str) -> None:
    (req.cwd / ".ship").mkdir(exist_ok=True)
    (req.cwd / ".ship" / "review.json").write_text(text)


def test_unreadable_review_is_retried_with_the_error(project):
    def reviewer(r, req):
        if r.count["review"] == 1:
            _write_review(req, "this is not json")
        else:
            review_pass(r, req)

    p, runner, _ = make(project, {"review": reviewer})
    state = run(p.run("calc"))
    assert [s["status"] for s in state.slices] == ["done", "done"]
    retry = [c for c in runner.calls if c.role == "review"][1]
    assert "review.json is invalid" in retry.prompt


@pytest.mark.parametrize(
    "bad",
    [
        {"verdict": "fix"},  # no issues list
        {"verdict": "maybe", "issues": []},
        {"verdict": "fix", "issues": [{"severity": "critical", "problem": "x"}]},
        {"verdict": "fix", "issues": [{"severity": "high"}]},  # no problem text
        [],
    ],
)
def test_review_json_with_the_wrong_shape_is_rejected(project, bad):
    def reviewer(r, req):
        if r.count["review"] == 1:
            _write_review(req, json.dumps(bad))
        else:
            review_pass(r, req)

    p, runner, _ = make(project, {"review": reviewer})
    run(p.run("calc"))
    assert "review.json is invalid" in [c for c in runner.calls if c.role == "review"][1].prompt


def test_a_slice_that_cannot_be_reviewed_pauses_the_run_and_resume_reruns_the_review(project):
    from shipkit.pipeline import ReviewIncomplete

    from .conftest import noop

    p, runner, _ = make(project, {"review": noop})  # never writes review.json
    with pytest.raises(ReviewIncomplete) as exc:
        run(p.run("calc"))
    assert "--resume" in str(exc.value)
    assert runner.count["review"] == 2  # max_retries attempts, then pause
    assert runner.roles.count("green") == 1  # stopped at slice 1, did not carry on

    state = json.loads((project / ".ship" / "state.json").read_text())
    first = state["slices"][0]
    assert (first["step"], first["status"]) == ("review", "pending")
    assert "not reviewed" in (project / ".ship" / "report.md").read_text().lower()

    p2, runner2, _ = make(project)
    state2 = run(p2.run(resume=True))
    assert runner2.roles[0] == "review"  # the review is rerun, not skipped
    assert [s["status"] for s in state2.slices] == ["done", "done"]
    assert "not reviewed" not in (project / ".ship" / "report.md").read_text().lower()  # no stale note


def test_reviewer_cannot_modify_code(project):
    def meddling_review(r, req):
        review_pass(r, req)
        with open(req.cwd / "calc.py", "a") as f:
            f.write("# reviewer was here\n")

    p, _, log = make(project, {"review": meddling_review})
    run(p.run("calc"))
    assert "reviewer was here" not in (project / "calc.py").read_text()
    assert any("reviewer modified files" in line for line in log)


def test_review_tools_are_restricted(project):
    p, runner, _ = make(project)
    run(p.run("calc"))
    review = next(c for c in runner.calls if c.role == "review")
    assert "Edit" not in review.allowed_tools
    green = next(c for c in runner.calls if c.role == "green")
    assert "Edit" in green.allowed_tools
    assert "Bash(git commit:*)" in green.disallowed_tools


# ---------------------------------------------------------------- plan / spec


def test_plan_is_retried_with_the_error(project):
    def flaky_plan(r, req):
        path = req.cwd / "docs" / "plan.json"
        if r.count["plan"] == 1:
            path.write_text("not json at all")
        else:
            path.write_text(json.dumps(SLICES))

    p, runner, _ = make(project, {"plan": flaky_plan})
    run(p.run("calc"))
    assert "not valid JSON" in [c for c in runner.calls if c.role == "plan"][1].prompt


def test_spec_must_replace_skeleton(project):
    p, _, _ = make(project, {"spec": lambda r, req: None})
    with pytest.raises(SliceFailed, match="spec"):
        run(p.run("calc"))


def test_validate_plan():
    ok, err = validate_plan(SLICES, 8)
    assert err is None and len(ok) == 2
    assert validate_plan({}, 8)[1]
    assert "limit" in validate_plan(SLICES, 1)[1]
    assert "duplicate" in validate_plan([SLICES[0], SLICES[0]], 8)[1]
    assert "kebab" in validate_plan([{**SLICES[0], "id": "Bad Id"}], 8)[1]
    assert "tests" in validate_plan([{**SLICES[0], "tests": []}], 8)[1]
    assert "behaviour" in validate_plan([{k: v for k, v in SLICES[0].items() if k != "behaviour"}], 8)[1]


# ---------------------------------------------------------------- gates, resume, budget


def test_gate_pauses_then_resume_skips_finished_phases(project):
    p, _, _ = make(project, gates=["spec"], confirm=lambda n, m: False)
    with pytest.raises(GateRejected):
        run(p.run("calc"))
    assert (project / ".ship" / "state.json").exists()

    p2, runner2, _ = make(project, gates=["spec"], confirm=lambda n, m: True)
    state = run(p2.run(resume=True))
    assert "spec" not in runner2.roles  # not redone
    assert [s["status"] for s in state.slices] == ["done", "done"]


def test_human_edits_at_the_red_gate_are_frozen_not_reverted(project):
    def confirm(name, message):
        if name == "red:01-add":
            with open(slice_test_path(project, "01-add"), "a") as f:
                f.write("\n\ndef test_human_added():\n    assert True\n")
        return True

    p, _, _ = make(project, gates=["red"], confirm=confirm)
    run(p.run("calc"))
    assert "test_human_added" in slice_test_path(project, "01-add").read_text()
    assert "test(01-add): manual edits to red tests" in git_subjects(project)


def test_plan_edits_at_the_gate_are_used(project):
    def confirm(name, message):
        if name == "plan":
            (project / "docs" / "plan.json").write_text(json.dumps(SLICES[:1]))
        return True

    p, runner, _ = make(project, gates=["plan"], confirm=confirm)
    state = run(p.run("calc"))
    assert [s["id"] for s in state.slices] == ["01-add"]
    assert runner.roles.count("red") == 1


def test_non_interactive_gate_defaults_to_pause(project):
    p, _, _ = make(project, gates=["spec"], confirm=lambda n, m: False)
    with pytest.raises(GateRejected):
        run(p.run("calc"))


def test_budget_cap_stops_the_run(project):
    p, _, _ = make(project, cost=5.0, max_budget_usd=12.0)
    with pytest.raises(BudgetExceeded):
        run(p.run("calc"))
    assert p.state.cost_usd == 15.0  # the last call may overshoot; nothing runs after it


def test_budget_is_passed_to_each_agent_call(project):
    p, runner, _ = make(project, max_budget_usd=50.0)
    run(p.run("calc"))
    assert runner.calls[0].max_budget_usd == 50.0
    assert runner.calls[1].max_budget_usd == 49.0


def test_resume_after_failed_slice_continues_from_that_step(project):
    calls = {"n": 0}

    def green_fails_once(r, req):
        from .conftest import green

        calls["n"] += 1
        if calls["n"] > 2:  # both attempts of the first run fail; the resumed run works
            green(r, req)

    p, _, _ = make(project, {"green": green_fails_once})
    with pytest.raises(SliceFailed):
        run(p.run("calc"))

    p2, runner2, _ = make(project)
    state = run(p2.run(resume=True))
    assert [s["status"] for s in state.slices] == ["done", "done"]
    assert runner2.roles[0] == "green"  # straight back to the step that failed, no new red


# ---------------------------------------------------------------- guard rails


def test_refuses_dirty_tree(project):
    (project / "stray.txt").write_text("x")
    p, _, _ = make(project)
    with pytest.raises(PipelineError, match="uncommitted"):
        run(p.run("calc"))


def test_refuses_to_start_over_an_existing_run(project):
    p, _, _ = make(project)
    run(p.run("calc"))
    p2, _, _ = make(project)
    with pytest.raises(PipelineError, match="--resume"):
        run(p2.run("calc again"))


def test_baseline_must_pass_before_any_agent_runs(project):
    (project / "tests" / "test_smoke.py").write_text("def test_smoke():\n    assert False\n")
    g.commit_all(project, "break baseline")
    p, runner, _ = make(project)
    with pytest.raises(PipelineError, match="before any work"):
        run(p.run("calc"))
    assert runner.calls == []


def test_needs_a_brief(project):
    p, _, _ = make(project)
    with pytest.raises(PipelineError, match="brief"):
        run(p.run(None))


def test_cases_table_matches_tests():
    assert set(CASES) == {"add", "sub"}
