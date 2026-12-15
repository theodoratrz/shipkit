"""ship: command line entry point."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

from . import ship_command
from .config import Config, ConfigError, ReviewConfig, load_config, review_api_key
from .pipeline import BudgetExceeded, GateRejected, Pipeline, PipelineError, SliceFailed
from .runner import ClaudeRunner
from .scaffold import scaffold, slugify


def _add_run_options(p: argparse.ArgumentParser) -> None:
    p.add_argument("--auto", action="store_true", help="no human gates: run start to finish unattended")
    p.add_argument("--gates", help="comma list of gates to pause at: spec,plan,red (default: all three)")
    p.add_argument("--max-budget", type=float, help="stop when the agents have cost this many USD (default 20)")
    p.add_argument("--max-slices", type=int, help="most slices the plan may contain (default 8)")
    p.add_argument("--retries", type=int, help="attempts per phase before giving up (default 3)")
    p.add_argument("--model", help="model for building phases")
    p.add_argument("--review-model", help="model for the reviewer; a different one avoids self-grading")
    p.add_argument(
        "--review-provider",
        choices=["claude", "gemini"],
        help="who reviews each slice (default from [ship.review] in ship.toml, else claude)",
    )


def _apply_overrides(cfg: Config, args: argparse.Namespace) -> Config:
    if args.gates is not None:
        cfg.gates = [g.strip() for g in args.gates.split(",") if g.strip()]
    if args.max_budget is not None:
        cfg.max_budget_usd = args.max_budget
    if args.max_slices is not None:
        cfg.max_slices = args.max_slices
    if args.retries is not None:
        cfg.max_retries = args.retries
    if args.model:
        cfg.model = args.model
    if args.review_provider:
        cfg.review.provider = args.review_provider
    if args.review_model:
        if cfg.review.provider == "claude":
            cfg.review_model = args.review_model
        else:
            cfg.review.model = args.review_model
    return cfg


def _review_client(r: ReviewConfig, env: dict[str, str]):
    """The outside reviewer, or None for the Claude reviewer. Raises ConfigError before anything runs."""
    key = review_api_key(r, env)  # validates the settings too
    if r.provider == "claude":
        return None
    try:
        from .gemini import GeminiReviewClient

        return GeminiReviewClient(r.model or "", key or "", r.price_in_per_mtok or 0, r.price_out_per_mtok or 0)
    except ImportError as e:
        raise ConfigError('The gemini reviewer needs its library: pip install "shipkit[gemini]"') from e


def _confirm(name: str, message: str) -> bool:
    print(f"\n--- gate: {name} ---\n{message}")
    if not sys.stdin.isatty():
        print(f"(no terminal to ask; pausing. Edit what you need, then run `{ship_command()} run --resume`.)")
        return False
    return input("Continue? [y/N] ").strip().lower() in ("y", "yes")


def _read_brief(raw: str | None) -> str | None:
    if raw and raw.startswith("@"):
        return Path(raw[1:]).read_text().strip()
    return raw


def _run(project: Path, args: argparse.Namespace, brief: str | None, resume: bool) -> int:
    try:
        cfg = _apply_overrides(load_config(project), args)
        review_client = _review_client(cfg.review, dict(os.environ))
    except ConfigError as e:
        print(f"ship.toml / environment: {e}")
        return 1
    runner = ClaudeRunner(progress=print)
    pipeline = Pipeline(project, cfg, runner, confirm=None if args.auto else _confirm, review_client=review_client)
    try:
        state = asyncio.run(pipeline.run(brief, resume))
    except GateRejected as e:
        print(f"\nPaused at the {e} gate. Edit what you need, then: {ship_command()} run --resume")
        return 2
    except BudgetExceeded as e:
        print(f"\n{e}")
        return 3
    except SliceFailed as e:
        print(f"\nStopped. {e}\nSee .ship/report.md. Fix by hand if you like, then: {ship_command()} run --resume")
        return 1
    except PipelineError as e:
        print(f"\n{e}")
        return 1
    done = sum(1 for s in state.slices if s["status"] == "done")
    print(f"\nDone: {done}/{len(state.slices)} slices on branch {state.branch}. Cost ${state.cost_usd:.2f}. Report: .ship/report.md")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ship", description="Idea in, tested project out.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    new = sub.add_parser("new", help="scaffold a React+TS frontend with a Python or Java backend")
    new.add_argument("name")
    new.add_argument("--backend", choices=["python", "java"], default="python")
    new.add_argument("--dir", help="parent directory (default: current)")
    new.add_argument("--brief", help="what to build; runs the pipeline right after scaffolding (or @file)")
    new.add_argument(
        "--github",
        choices=["private", "public"],
        help="also create the GitHub repo with branch protection, secret scanning and Dependabot (needs gh)",
    )
    _add_run_options(new)

    run = sub.add_parser("run", help="run the pipeline in the current project")
    run.add_argument("brief", nargs="?", help="what to build (or @file)")
    run.add_argument("--resume", action="store_true", help="continue the previous run")
    _add_run_options(run)

    sub.add_parser("status", help="show the state of the current run")

    args = parser.parse_args(argv)

    if args.cmd == "new":
        dest = Path(args.dir or ".").resolve() / slugify(args.name)
        scaffold(args.name, args.backend, dest)
        print(f"Created {dest}")
        if args.github:
            code = subprocess.call(["bash", "scripts/github-setup.sh", f"--{args.github}"], cwd=dest)
            if code != 0:
                print("GitHub setup failed; fix the problem above and run `make github` in the project.")
        brief = _read_brief(args.brief)
        if brief:
            return _run(dest, args, brief, resume=False)
        print(f'Next: cd {dest.name} && {ship_command()} run "what you want built"')
        return 0

    if args.cmd == "run":
        return _run(Path.cwd(), args, _read_brief(args.brief), args.resume)

    state_file = Path.cwd() / ".ship" / "state.json"
    if not state_file.exists():
        print("No run here.")
        return 1
    st = json.loads(state_file.read_text())
    print(f"branch {st['branch']}  cost ${st['cost_usd']:.2f}")
    for s in st["slices"]:
        print(f"  {s['status']:8} {s['step']:9} {s['id']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
