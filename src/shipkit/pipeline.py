"""The pipeline.

Plain code decides the order of phases and verifies every result. Agents only do the work
inside a phase. Nothing is trusted because an agent said so:

  red      tests must fail, and only test files may change
  green    committed tests are restored to their red version before `make check` runs
  refactor must stay green, otherwise it is reverted (refactoring is optional)
  review   a fresh agent reads the diff; blocking findings go through a fix loop
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Awaitable, Callable

from . import gitutil as g
from . import ship_command
from .bundle import build_bundle
from .commands import load_command
from .config import REVIEW_TOOLS, Config
from .review import (
    EXTERNAL_SYSTEM,
    ReviewClient,
    ReviewFailure,
    blocking,
    estimate_cost,
    parse_review,
)
from .runner import AgentRequest, AgentResult, AgentRunner

SKELETON_MARKER = "<!-- SKELETON"
ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


class PipelineError(Exception):
    """Something the user has to fix before the run can continue."""


class SliceFailed(PipelineError):
    pass


class BudgetExceeded(PipelineError):
    pass


class GateRejected(PipelineError):
    pass


class ReviewIncomplete(PipelineError):
    """A slice could not be reviewed. The run pauses; --resume runs the review again."""


@dataclass
class State:
    brief: str = ""
    branch: str = ""
    base_sha: str = ""
    setup_done: bool = False
    baseline_done: bool = False
    spec_done: bool = False
    plan_done: bool = False
    gates_passed: list[str] = field(default_factory=list)
    slices: list[dict] = field(default_factory=list)
    cost_usd: float = 0.0
    cost_by: dict[str, float] = field(default_factory=dict)  # per provider
    notes: list[str] = field(default_factory=list)


def validate_plan(data: object, max_slices: int) -> tuple[list[dict] | None, str | None]:
    """Return (slices, None) or (None, error message written for the agent)."""
    if not isinstance(data, list) or not data:
        return None, "docs/plan.json must be a non-empty JSON array of slices."
    if len(data) > max_slices:
        return None, f"The plan has {len(data)} slices; the limit is {max_slices}. Merge or cut scope."
    seen: set[str] = set()
    out = []
    for i, s in enumerate(data):
        where = f"slice #{i + 1}"
        if not isinstance(s, dict):
            return None, f"{where} is not an object."
        for key in ("id", "name", "behaviour"):
            if not isinstance(s.get(key), str) or not s[key].strip():
                return None, f"{where}: '{key}' must be a non-empty string."
        if not ID_RE.match(s["id"]):
            return None, f"{where}: id {s['id']!r} must be lowercase kebab-case (letters, digits, - or _)."
        if s["id"] in seen:
            return None, f"{where}: duplicate id {s['id']!r}."
        seen.add(s["id"])
        tests = s.get("tests")
        if not isinstance(tests, list) or not tests or not all(isinstance(t, str) and t.strip() for t in tests):
            return None, f"{where} ({s['id']}): 'tests' must be a non-empty list of strings."
        out.append({k: s[k] for k in ("id", "name", "behaviour", "tests")})
    return out, None


def _tail(text: str, lines: int = 60, chars: int = 4000) -> str:
    t = "\n".join(text.strip().splitlines()[-lines:])
    return t[-chars:]


def _fit_bytes(text: str, limit: int) -> str:
    return text.encode()[:limit].decode("utf-8", errors="ignore")


def _review_label(review: str) -> str:
    return {"": "", "partial": "partially reviewed"}.get(review, review)


def _new_slice(s: dict) -> dict:
    return {**s, "status": "pending", "step": "red", "start_sha": "", "red_sha": "", "error": "", "review": ""}


class Pipeline:
    def __init__(
        self,
        project_dir: Path | str,
        cfg: Config,
        runner: AgentRunner,
        confirm: Callable[[str, str], bool] | None = None,
        out: Callable[[str], None] = print,
        review_client: ReviewClient | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ):
        self.dir = Path(project_dir).resolve()
        self.cfg = cfg
        self.runner = runner
        self.confirm = confirm  # None means unattended: gates are skipped
        self.out = out
        self.review_client = review_client
        self.sleep = sleep
        self.state = State()
        self.ship_dir = self.dir / ".ship"

    # ------------------------------------------------------------------ plumbing

    def log(self, msg: str) -> None:
        line = f"[{time.strftime('%H:%M:%S')}] {msg}"
        self.out(line)
        self.ship_dir.mkdir(exist_ok=True)
        with open(self.ship_dir / "run.log", "a") as f:
            f.write(line + "\n")

    def save(self) -> None:
        self.ship_dir.mkdir(exist_ok=True)
        (self.ship_dir / "state.json").write_text(json.dumps(asdict(self.state), indent=2))

    def _load(self) -> bool:
        path = self.ship_dir / "state.json"
        if not path.exists():
            return False
        data = json.loads(path.read_text())
        self.state = State(**data)
        return True

    def _sh(self, cmd: str) -> tuple[int, str]:
        return g.sh(cmd, self.dir)

    async def _agent(
        self,
        role: str,
        command: str,
        args: str,
        feedback: str = "",
        *,
        tools: list[str] | None = None,
        model: str | None = None,
    ) -> AgentResult:
        remaining = self.cfg.max_budget_usd - self.state.cost_usd
        if remaining <= 0.01:
            raise BudgetExceeded(
                f"Budget of ${self.cfg.max_budget_usd:.2f} used up (spent ${self.state.cost_usd:.2f}). "
                "Raise it with --max-budget and run with --resume."
            )
        prompt = load_command(self.dir, command, args)
        if feedback:
            prompt += (
                "\n\n## Previous attempt rejected\n"
                "The pipeline verified your last attempt and rejected it:\n\n"
                f"{feedback}\n\nFix this. Work from the current state of the files."
            )
        req = AgentRequest(
            role=role,
            prompt=prompt,
            cwd=self.dir,
            max_turns=self.cfg.max_turns,
            max_budget_usd=remaining,
            allowed_tools=tools if tools is not None else self.cfg.allowed_tools,
            disallowed_tools=self.cfg.denied_tools,
            model=model or self.cfg.model,
        )
        res = await self.runner.run(req)
        self._spend("claude", res.cost_usd)
        return res

    def _spend(self, provider: str, usd: float) -> None:
        self.state.cost_usd += usd
        self.state.cost_by[provider] = self.state.cost_by.get(provider, 0.0) + usd
        self.save()

    async def _attempts(
        self,
        label: str,
        run: Callable[[str], Awaitable[AgentResult]],
        verify: Callable[[], str | None],
    ) -> None:
        """Run an agent, verify with code, feed rejections back, give up after max_retries."""
        feedback = ""
        base = g.head(self.dir)
        for attempt in range(1, self.cfg.max_retries + 1):
            self.log(f"{label}: attempt {attempt}/{self.cfg.max_retries}")
            res = await run(feedback)
            blocked = ""
            if res.denials:
                self.log(f"{label}: blocked tool calls: {'; '.join(res.denials)}")
                blocked = (
                    "\n\nThese tool calls were blocked because they are not on the allow list:\n"
                    + "\n".join(f"- {d}" for d in res.denials)
                    + "\nUse the tools you are allowed instead (Read/Write/Edit for files, make for checks)."
                )
            touched = [f for f in g.changed_since(self.dir, base) if self.cfg.is_protected(f)]
            if touched:
                g.revert_paths(self.dir, base, touched)
                self.log(f"{label}: reverted edits to protected files: {', '.join(touched)}")
            if res.is_error:
                feedback = f"Your last run ended with an error: {res.text[:500]}{blocked}"
                self.log(f"{label}: agent error: {res.text[:120]}")
                continue
            problem = verify()
            if touched:
                problem = (
                    "You edited files that define how work is verified, and the pipeline reverted them: "
                    + ", ".join(touched)
                    + ". Do not change Makefiles, CI, CLAUDE.md, ship.toml or .claude/. "
                    "If one of them genuinely needs a change, say so in your final message instead."
                    + (f"\n\n{problem}" if problem else "")
                )
            if problem is None:
                self.log(f"{label}: verified")
                return
            self.log(f"{label}: rejected: {problem.splitlines()[0][:140]}")
            feedback = problem + blocked
        raise SliceFailed(f"{label} failed after {self.cfg.max_retries} attempts. Last problem:\n{feedback[:1500]}")

    def _gate(self, name: str, message: str, commit_msg: str | None = None) -> None:
        if name.split(":")[0] not in self.cfg.gates or name in self.state.gates_passed:
            return
        if self.confirm is None:
            return
        if not self.confirm(name, message):
            self.save()
            raise GateRejected(name)
        self.state.gates_passed.append(name)
        # Whatever the human edited while the gate was open becomes part of the work.
        g.commit_all(self.dir, commit_msg or f"chore: manual edits at {name} gate")
        self.save()

    # ------------------------------------------------------------------ run

    async def run(self, brief: str | None = None, resume: bool = False) -> State:
        if self.cfg.review.provider != "claude" and self.review_client is None:
            raise PipelineError(f"[ship.review] provider is {self.cfg.review.provider!r} but no review client was set up.")
        self.ship_dir.mkdir(exist_ok=True)
        had_state = self._load()
        if had_state and not resume:
            raise PipelineError("A previous run exists in .ship/. Use --resume to continue it, or delete .ship/ to start over.")
        if resume and not had_state:
            raise PipelineError("Nothing to resume: no .ship/state.json here.")
        if not had_state:
            if not brief:
                raise PipelineError("No brief given. Say what you want built.")
            self.state = State(brief=brief)

        self._prepare(resuming=had_state)
        try:
            await self._phase_spec()
            self._gate("spec", "Review docs/spec.md (edit it if needed).")
            await self._phase_plan()
            self._gate("plan", "Review docs/plan.json: the slices will be built in this order.")
            self._sync_plan()
            for s in self.state.slices:
                if s["status"] != "done":
                    await self._run_slice(s)
        finally:
            self.save()
            self._write_report()
        return self.state

    def _prepare(self, resuming: bool) -> None:
        if not g.is_repo(self.dir):
            raise PipelineError(f"{self.dir} is not a git repository.")
        g.exclude_locally(self.dir, ".ship/")
        dirty = g.is_dirty(self.dir)

        if resuming:
            if self.state.branch and g.current_branch(self.dir) != self.state.branch:
                if dirty:
                    raise PipelineError(f"Uncommitted changes while on the wrong branch; switch to {self.state.branch} first.")
                g.checkout(self.dir, self.state.branch)
            if dirty:
                self.log("committing your uncommitted changes as manual edits")
                g.commit_all(self.dir, "chore: manual edits before resume")
        else:
            if dirty:
                raise PipelineError("The working tree has uncommitted changes. Commit or stash them first.")
            slug = re.sub(r"[^a-z0-9]+", "-", self.state.brief.lower())[:30].strip("-") or "work"
            name, n = f"ship/{slug}", 2
            while g.branch_exists(self.dir, name):
                name, n = f"ship/{slug}-{n}", n + 1
            g.create_branch(self.dir, name)
            self.state.branch = name
            self.state.base_sha = g.head(self.dir)
            self.log(f"working on branch {name}")
        self.save()

        if self.cfg.setup_command and not self.state.setup_done:
            self.log(f"setup: {self.cfg.setup_command}")
            code, out = self._sh(self.cfg.setup_command)
            if code != 0:
                raise PipelineError(f"Setup failed (exit {code}):\n{_tail(out)}")
            self.state.setup_done = True
        if not self.state.baseline_done:
            self.log(f"baseline: {self.cfg.check_command}")
            code, out = self._sh(self.cfg.check_command)
            if code != 0:
                raise PipelineError(
                    f"The project fails `{self.cfg.check_command}` before any work starts:\n{_tail(out)}"
                )
            g.commit_all(self.dir, "chore: baseline (lockfiles etc.)")
            self.state.baseline_done = True
        self.save()

    # ------------------------------------------------------------------ spec and plan

    async def _phase_spec(self) -> None:
        if self.state.spec_done:
            return
        self.log("== spec")
        spec = self.dir / "docs" / "spec.md"

        async def run(fb: str) -> AgentResult:
            return await self._agent("spec", "spec", self.state.brief, fb)

        def verify() -> str | None:
            text = spec.read_text() if spec.exists() else ""
            if SKELETON_MARKER in text or len(text.strip()) < 400:
                return "docs/spec.md was not written (it is still the skeleton or far too short). Write the full spec there."
            return None

        await self._attempts("spec", run, verify)
        g.commit_all(self.dir, "docs: spec")
        self.state.spec_done = True
        self.save()

    async def _phase_plan(self) -> None:
        if self.state.plan_done:
            return
        self.log("== plan")
        plan = self.dir / "docs" / "plan.json"
        plan.unlink(missing_ok=True)
        found: dict[str, list[dict]] = {}

        async def run(fb: str) -> AgentResult:
            return await self._agent("plan", "plan", "", fb)

        def verify() -> str | None:
            try:
                data = json.loads(plan.read_text())
            except FileNotFoundError:
                return "docs/plan.json does not exist. Write it."
            except json.JSONDecodeError as e:
                return f"docs/plan.json is not valid JSON: {e}"
            slices, err = validate_plan(data, self.cfg.max_slices)
            if err:
                return err
            found["slices"] = slices or []
            return None

        await self._attempts("plan", run, verify)
        g.commit_all(self.dir, "docs: plan")
        self.state.slices = [_new_slice(s) for s in found["slices"]]
        self.state.plan_done = True
        self.save()

    def _sync_plan(self) -> None:
        """If the human edited docs/plan.json at the gate, pick the edits up (before any slice starts)."""
        if any(s["step"] != "red" or s["start_sha"] for s in self.state.slices):
            return
        plan = self.dir / "docs" / "plan.json"
        try:
            slices, err = validate_plan(json.loads(plan.read_text()), self.cfg.max_slices)
        except (OSError, json.JSONDecodeError) as e:
            raise PipelineError(f"docs/plan.json is unreadable: {e}") from e
        if err:
            raise PipelineError(f"docs/plan.json is invalid: {err}")
        self.state.slices = [_new_slice(s) for s in slices or []]
        self.save()

    # ------------------------------------------------------------------ slices

    @staticmethod
    def _payload(s: dict) -> str:
        return json.dumps({k: s[k] for k in ("id", "name", "behaviour", "tests")}, indent=2)

    async def _run_slice(self, s: dict) -> None:
        self.log(f"== slice {s['id']}: {s['name']}")
        try:
            if s["step"] == "red":
                s["start_sha"] = g.head(self.dir)
                await self._red(s)
                s["step"] = "red_gate"
                self.save()
            if s["step"] == "red_gate":
                # Anything the human changed while the gate was open becomes part of the frozen tests.
                if g.is_dirty(self.dir):
                    g.commit_all(self.dir, f"test({s['id']}): manual edits to red tests")
                s["red_sha"] = g.head(self.dir)
                files = [f for f in g.changed_since(self.dir, s["start_sha"]) if self.cfg.is_test_file(f)]
                self._gate(
                    f"red:{s['id']}",
                    "Read the tests, they are the contract:\n  " + "\n  ".join(files),
                    commit_msg=f"test({s['id']}): manual edits to red tests",
                )
                # Freeze point is recorded after the gate, so edits made while it was open are frozen too.
                s["red_sha"] = g.head(self.dir)
                s["step"] = "green"
                self.save()
            if s["step"] == "green":
                await self._green(s)
                s["step"] = "refactor"
                self.save()
            if s["step"] == "refactor":
                await self._refactor(s)
                s["step"] = "review"
                self.save()
            if s["step"] == "review":
                await self._review(s)
                s["step"] = "done"
            s["status"] = "done"
            self.save()
        except SliceFailed as e:
            s["status"] = "failed"
            s["error"] = str(e)
            self.save()
            raise

    async def _red(self, s: dict) -> None:
        base = g.head(self.dir)

        async def run(fb: str) -> AgentResult:
            return await self._agent("red", "red", self._payload(s), fb)

        def verify() -> str | None:
            changed = g.changed_since(self.dir, base)
            illegal = [f for f in changed if not self.cfg.red_may_touch(f)]
            if illegal:
                return "RED may only touch test files. You changed non-test files: " + ", ".join(illegal) + ". Revert those."
            if not any(self.cfg.is_test_file(f) for f in changed):
                return "No test files were written. Write the failing tests for this slice."
            code, out = self._sh(self.cfg.test_command)
            if code == 0:
                return (
                    f"`{self.cfg.test_command}` passes, so these tests prove nothing. A red test must fail before the "
                    "implementation exists. Make the tests assert the slice's new behaviour."
                )
            return None

        await self._attempts(f"{s['id']}/red", run, verify)
        g.commit_all(self.dir, f"test({s['id']}): red - {s['name']}")

    def _freeze_tests(self, red_sha: str) -> list[str]:
        """Restore every test file that existed at red to its committed version. New test files are kept."""
        changed = g.changed_since(self.dir, red_sha)
        restore = [f for f in changed if self.cfg.is_test_file(f) and g.exists_in(self.dir, red_sha, f)]
        if restore:
            g.restore_files(self.dir, red_sha, restore)
            self.log(f"restored {len(restore)} edited test file(s) to their red version")
        return restore

    def _verify_green(self, red_sha: str) -> str | None:
        restored = self._freeze_tests(red_sha)
        code, out = self._sh(self.cfg.check_command)
        note = ""
        if restored:
            note = (
                "Note: you edited these committed tests and the pipeline reverted them: "
                + ", ".join(restored)
                + ". The tests are the spec; change the code, not the tests.\n\n"
            )
        if code != 0:
            return f"{note}`{self.cfg.check_command}` failed (exit {code}). Output tail:\n{_tail(out)}"
        return None

    async def _green(self, s: dict) -> None:
        red_sha = s["red_sha"]

        async def run(fb: str) -> AgentResult:
            return await self._agent("green", "green", self._payload(s), fb)

        await self._attempts(f"{s['id']}/green", run, lambda: self._verify_green(red_sha))
        g.commit_all(self.dir, f"feat({s['id']}): green - {s['name']}")

    async def _refactor(self, s: dict) -> None:
        good = g.head(self.dir)
        red_sha = s["red_sha"]

        async def run(fb: str) -> AgentResult:
            return await self._agent("refactor", "refactor", self._payload(s), fb)

        try:
            await self._attempts(f"{s['id']}/refactor", run, lambda: self._verify_green(red_sha))
        except SliceFailed:
            g.hard_reset(self.dir, good)
            self.log(f"{s['id']}/refactor: abandoned, reverted to the green commit")
            self.state.notes.append(f"{s['id']}: refactor abandoned (could not stay green)")
            return
        g.commit_all(self.dir, f"refactor({s['id']}): {s['name']}")

    async def _review(self, s: dict) -> None:
        red_sha = s["red_sha"]
        for rnd in range(1, self.cfg.review_rounds + 1):
            before = g.head(self.dir)
            self.log(f"{s['id']}/review: round {rnd}")
            issues = await self._review_once(s)
            # Reviewed now: a pause note from an earlier attempt no longer holds.
            self.state.notes = [n for n in self.state.notes if not n.startswith(f"{s['id']}: NOT REVIEWED")]
            found = blocking(issues)
            if not found:
                self.log(f"{s['id']}/review: no blocking findings")
                return

            self.log(f"{s['id']}/review: {len(found)} blocking finding(s), fixing")
            fix_args = json.dumps({"slice": json.loads(self._payload(s)), "issues": found}, indent=2)

            async def run(fb: str, fix_args: str = fix_args) -> AgentResult:
                return await self._agent("fix", "fix", fix_args, fb)

            try:
                await self._attempts(f"{s['id']}/fix", run, lambda: self._verify_green(red_sha))
            except SliceFailed:
                g.hard_reset(self.dir, before)
                self.state.notes.append(f"{s['id']}: review findings could not be fixed: " + "; ".join(i.get("problem", "?")[:100] for i in found))
                return
            g.commit_all(self.dir, f"fix({s['id']}): review findings (round {rnd})")
        self.state.notes.append(f"{s['id']}: last review fix was not re-reviewed")

    async def _review_once(self, s: dict) -> list[dict]:
        """One review of the slice as it stands. Returns its issues, or pauses the run."""
        if self.review_client is not None and self.cfg.review.provider != "claude":
            return await self._external_review(s, self.review_client)
        review_file = self.ship_dir / "review.json"
        args = json.dumps({"slice": json.loads(self._payload(s)), "base_sha": s["start_sha"]}, indent=2)
        found: dict[str, list[dict]] = {}

        async def run(fb: str) -> AgentResult:
            review_file.unlink(missing_ok=True)
            before = g.head(self.dir)
            res = await self._agent("review", "review", args, fb, tools=REVIEW_TOOLS, model=self.cfg.review_model)
            stray = g.changed_since(self.dir, before)
            if stray:
                g.hard_reset(self.dir, before)
                self.log(f"{s['id']}/review: reviewer modified files, reverted: {', '.join(stray)}")
            return res

        def verify() -> str | None:
            try:
                text = review_file.read_text()
            except FileNotFoundError:
                return "You did not write .ship/review.json. Write it, in the format the prompt describes."
            issues, err = parse_review(text)
            if err:
                return f".ship/review.json is invalid: {err}. Rewrite it in the format the prompt describes."
            found["issues"] = issues or []
            return None

        try:
            await self._attempts(f"{s['id']}/review", run, verify)
        except SliceFailed as e:
            self._not_reviewed(s, str(e))
        s["review"] = "claude"
        return found["issues"]

    async def _external_review(self, s: dict, client: ReviewClient) -> list[dict]:
        """A tool-less reviewer: shipkit sends everything in one request, then checks the JSON."""
        rc = self.cfg.review
        who = f"{client.provider} ({client.model})"
        label = f"{s['id']}/review"
        args = json.dumps({"slice": json.loads(self._payload(s)), "base_sha": s["start_sha"]}, indent=2)
        prompt = load_command(self.dir, "review", args)
        feedback_room = 1000
        reserved = len((EXTERNAL_SYSTEM + prompt).encode()) + feedback_room + 100
        bundle = build_bundle(self.dir, s["start_sha"], self._payload(s), rc, reserved=reserved)
        feedback = ""
        problem = ""
        for attempt in range(1, self.cfg.max_retries + 1):
            request = f"{prompt}\n\n# Material under review\n\n{bundle.text}{feedback}"
            est = estimate_cost(len(request.encode()), rc.max_output_tokens, rc.price_in_per_mtok or 0, rc.price_out_per_mtok or 0)
            if self.state.cost_usd + est > self.cfg.max_budget_usd:
                raise BudgetExceeded(
                    f"Budget of ${self.cfg.max_budget_usd:.2f} too low for the next review call of {s['id']} "
                    f"(spent ${self.state.cost_usd:.2f}, this call could cost up to ${est:.2f}). "
                    "Raise it with --max-budget and run with --resume."
                )
            self.log(f"{label}: {who}, attempt {attempt}/{self.cfg.max_retries}")
            try:
                reply = await client.review(EXTERNAL_SYSTEM, request, rc.max_output_tokens)
            except ReviewFailure as f:
                self._spend(client.provider, f.cost_usd)
                problem = f"{who}: {f.message}"
                if not f.retryable:
                    self._not_reviewed(s, problem)
                self.log(f"{label}: {problem[:160]}")
                if attempt < self.cfg.max_retries:
                    await self.sleep(2.0**attempt)
                continue
            self._spend(client.provider, reply.cost_usd)
            issues, err = parse_review(reply.text)
            if err:
                problem = f"{who} answered with invalid review JSON: {err}"
                self.log(f"{label}: {problem[:160]}")
                feedback = _fit_bytes(
                    f"\n\n# Previous answer rejected\nYour last answer was invalid: {err}. "
                    "Reply with only the JSON object.",
                    feedback_room,
                )
                continue
            if bundle.cut:
                s["review"] = "partial"
                self.state.notes.append(f"{s['id']}: partially reviewed by {who}; not sent: " + "; ".join(bundle.cut))
            else:
                s["review"] = who
            return issues or []
        self._not_reviewed(s, f"{problem} (after {self.cfg.max_retries} attempts)")
        return []  # not reached: _not_reviewed raises

    def _not_reviewed(self, s: dict, reason: str) -> None:
        """Every way a review can fail ends here: the run pauses, and resume reviews again."""
        self.state.notes.append(f"{s['id']}: NOT REVIEWED: {reason.splitlines()[0][:300]}")
        self.save()
        raise ReviewIncomplete(
            f"Paused: slice {s['id']} was not reviewed.\n{reason[:1500]}\n\n"
            f"Fix the cause, then run `{ship_command()} run --resume`. The review runs again."
        )

    # ------------------------------------------------------------------ report

    def _write_report(self) -> None:
        st = self.state
        cost = f"Cost: ${st.cost_usd:.2f}"
        if len(st.cost_by) > 1:
            cost += " (" + ", ".join(f"{k} ${v:.2f}" for k, v in sorted(st.cost_by.items())) + ")"
        lines = [f"# ship report", "", f"Brief: {st.brief}", f"Branch: {st.branch}", cost, ""]
        if st.slices:
            lines += ["| slice | status | step | review |", "|---|---|---|---|"]
            lines += [
                f"| {s['id']} | {s['status']} | {s['step']} | {_review_label(s.get('review', ''))} |"
                for s in st.slices
            ]
        for s in st.slices:
            if s.get("error"):
                lines += ["", f"## {s['id']} failed", "```", s["error"], "```"]
        if st.notes:
            lines += ["", "## Notes"] + [f"- {n}" for n in st.notes]
        self.ship_dir.mkdir(exist_ok=True)
        (self.ship_dir / "report.md").write_text("\n".join(lines) + "\n")
