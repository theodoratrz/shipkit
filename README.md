# shipkit

Idea in, tested project out. `ship` scaffolds a **React + TypeScript** frontend with an independent **Python (FastAPI)** or **Java (Spring Boot)** backend, then drives Claude through a TDD pipeline to build what you describe.

```bash
~/path/to/shipkit/run.sh new todo-app --backend python   # scaffold only, no LLM calls
cd todo-app
export ANTHROPIC_API_KEY=...                             # or be logged in to Claude Code
~/path/to/shipkit/run.sh run "a todo app: add, complete and delete tasks, persisted in the backend"
```

`run.sh` needs only Python 3.11+ on your PATH. On first use it creates `.venv` in the shipkit folder and installs shipkit there, then passes every argument to `ship`. Projects are created in the directory you run it from. Add `SHIPKIT_EXTRAS=gemini` for the Gemini reviewer. If you'd rather manage the venv yourself: `pip install -e .`, then use `ship` in place of `run.sh`.

One-shot, fully unattended, including the GitHub repo:

```bash
ship new todo-app --backend java --github public --auto --brief "a todo app with ..."
```

## What every generated project gets

**Docker.** Multi-stage images for both sides: nginx-unprivileged serving the built frontend and proxying `/api`, and a non-root Python or Java backend with a health check. `docker-compose.yml` runs them read-only with all capabilities dropped and `no-new-privileges`. `make up` gives you the production-like stack on :8080.

**CI** (`.github/workflows/ci.yml`), on every push and PR:
`frontend` (types, lint, tests, build) and `backend / check` in parallel → `docker` (build both images, start the stack, curl it through the proxy, Trivy-scan the images) → `publish` to GHCR on `main` and `v*` tags, with SBOM and provenance.

**Security** (`security.yml`, `codeql.yml`, `dependabot.yml`), on every push, PR and weekly:
gitleaks over the full git history, Trivy for vulnerable dependencies and Dockerfile misconfigurations, `npm audit` / `pip-audit`, dependency review on PRs (blocks new high-severity CVEs and GPL/AGPL), CodeQL with the `security-extended` queries, Dependabot for npm, pip/Maven, Docker base images and Actions.

Hardening in the workflows themselves: every Action pinned to a commit SHA, read-only `GITHUB_TOKEN` by default, no persisted git credentials, gitleaks verified by checksum.

**Repo settings** (`make github`, or `ship new --github`): creates the repo with `gh`, then turns on branch protection (PR required, these checks must pass, no force-push), secret scanning with push protection, Dependabot alerts and fix PRs, private vulnerability reporting, a read-only Actions token, squash-only merges. Steps your plan doesn't support are reported and skipped.

On a free plan a **private** repo gets no branch protection, CodeQL or secret scanning (GitHub limits these to public repos or paid plans). The workflows still run everywhere; `codeql.yml` will fail on private-free, so delete it there.

## How it works

Plain code runs the pipeline. The model only does the work inside each step, and every step is verified by code, not by the model's word.

```
brief
  -> spec     writes docs/spec.md                      [gate: you approve]
  -> plan     writes docs/plan.json (vertical slices)  [gate: you approve]
  -> for each slice:
       red       tests only; they must FAIL                [gate: you skim the tests]
       green     implement; committed tests are restored to their red version, then `make check` must pass
       refactor  must stay green, otherwise it is reverted
       review    a fresh-context agent reads the diff; blocking findings go through a fix loop
```

What the code enforces:

| Phase | Check |
|---|---|
| spec / plan | skeleton replaced; plan is valid JSON (ids, names, tests, max slices) |
| red | only test files changed; `make test` exits non-zero |
| green | edited tests are put back before verifying; `make check` exits 0 |
| refactor | same, else `git reset` to the green commit |
| review | reviewer may not modify files (reverted if it does); its JSON is validated and retried if invalid; a slice that still cannot be reviewed pauses the run, and `--resume` reviews it again; findings need severity high or medium to trigger a fix |
| every phase | edits to `Makefile`s, `.github/`, `CLAUDE.md`, `ship.toml`, `.claude/`, `scripts/` are reverted and the attempt rejected, so an agent cannot redefine "passing" |

Retries per phase (default 3), a cost cap (default $20), and a branch per run (`ship/<slug>`). The pipeline makes every commit; agents are forbidden from committing. State is in `.ship/state.json`, so `ship run --resume` continues after a gate, a failure or a crash.

## Gates

Default gates are `spec,plan,red`: you approve the spec, the plan, and read each slice's tests before any code is written. The tests are the contract, so that is the review worth doing. Skip them all with `--auto`, or pick: `--gates spec,red`.

At a gate you can edit files in another terminal (spec, plan, tests). Say yes and your edits are committed and used.

## Review with Gemini

By default a fresh Claude agent reviews each slice. To have another company's model check Claude's work instead:

```bash
pip install -e ".[gemini]"
export GEMINI_API_KEY=...     # read from here only; GOOGLE_API_KEY is ignored
```

```toml
# ship.toml
[ship.review]
provider = "gemini"
model = "<gemini model id>"
price_in_per_mtok = ...       # USD per million tokens, from Google's price list; required, > 0
price_out_per_mtok = ...      # output price; thinking tokens are billed at this rate
max_output_tokens = 16000     # thinking counts against this too
```

Or per run: `ship run --review-provider gemini --review-model <id>` (the prices still come from `ship.toml`).

How it differs from the Claude reviewer:

- **No tools.** shipkit sends one request: the review criteria from `review.md`, the spec, the slice, its diff, the full text of the changed files and the project's file list. The model cannot touch the repo.
- **What is never sent:** secret-looking files (`.env*`, `*.pem`, `*.key`, `id_rsa*`, `credentials*`, `*secret*`, `.npmrc` and similar) and binaries, not even their diff, whatever the slice committed. Lockfiles are listed but not sent.
- **Size limits** per file (`max_file_bytes`), for the diff (`max_diff_bytes`) and for the whole request (`max_request_bytes`). If anything was left out, the report marks the slice **partially reviewed** and lists what.
- **Budget:** prices are required because they are what keep the cap working. Before every call, retries included, shipkit estimates the worst case (all of `max_output_tokens` used) and stops if it would go over. Calls that fail but are still billed (a cut-off answer) are counted. The report splits cost by provider.
- **Failures pause the run**, whatever the cause: invalid JSON after retries, network errors or rate limits after backoff, and at once for a bad key, an unknown model, a refused answer, or an answer cut off at `max_output_tokens` (raise it; retrying the same request would fail the same way). The slice stays at its review step, so `ship run --resume` reviews it again.
- **The request can't be redirected:** the key, the endpoint, the API version and the library's debug modes are fixed in code, so `GOOGLE_API_KEY`, `GOOGLE_GEMINI_BASE_URL` and `GOOGLE_GENAI_*` variables have no effect.

Findings still go to the Claude fix agent, and passing still means `make check` exits 0.

Live check (costs a few cents; plants an unenforced length limit and checks Gemini reports it):

```bash
read -rs GEMINI_API_KEY && export GEMINI_API_KEY   # paste the key; keeps it out of shell history
SHIP_REVIEW_MODEL=<model id> SHIP_REVIEW_PRICE_IN=<usd/M in> SHIP_REVIEW_PRICE_OUT=<usd/M out> \
  pytest -m live -s tests/live
```

Last run: passed with `gemini-3.8-flash` (December 2026). Plain `pytest` never runs it; it needs `-m live`, and it skips itself if any of the variables above is missing.

## The prompts

`.claude/commands/*.md` in every generated project: `spec`, `plan`, `red`, `green`, `refactor`, `review`, `fix`. They double as slash commands in interactive Claude Code (`/red <slice>`) and as the prompts the pipeline sends, so there is one source of truth. Edit them in your template to change how every project is built.

## Layout

```
my-app/
  CLAUDE.md          conventions + TDD rules (read by every agent session)
  ship.toml          commands, gates, budget
  Makefile           setup / check / test  (check = the definition of done, CI runs it)
  frontend/          Vite, React, TS, Vitest, Testing Library, ESLint
  backend/           FastAPI (ruff, mypy strict, pytest)  or  Spring Boot 3 (Maven, JUnit)
  docs/              spec.md, plan.json, decisions/
  .claude/commands/  the prompts
  .github/workflows/ci.yml
```

Both backends serve `/api/*` on :8000; the Vite dev server proxies `/api` there. Adding a stack means a new `templates/backend-*` folder with a `Makefile` exposing `setup`, `check`, `test`.

## Testing shipkit

Free, no model calls:

```bash
.venv/bin/python -m pytest -q          # shipkit itself; the pipeline runs against a scripted agent
./run.sh new demo --backend python     # then, inside demo/:
make setup && make check               # lint, types and tests on both sides
make up                                # Docker stack on http://localhost:8080; `make down` to stop
```

Paid (needs keys): `pytest -m live -s tests/live` checks the Gemini reviewer (see above), and `run.sh run "..."` inside a scaffolded project runs the whole pipeline against Claude. Cap it with `--max-slices` and `--max-budget`.

## Troubleshooting

**`ModuleNotFoundError: No module named 'shipkit'` after `pip install -e .` (macOS, Python 3.13+).** The editable install works through a `.pth` file in the venv. macOS can set the file-system `hidden` flag on it (seen with the project in an iCloud-synced Documents folder), and Python 3.13 skips hidden `.pth` files. Check with `.venv/bin/python -v -c pass 2>&1 | grep -i hidden`. Fix with `chflags -R nohidden .venv`; the flag can come back on its own (iCloud sets it again), so either repeat it or keep the venv outside Documents (`python3 -m venv ~/.venvs/shipkit`). `run.sh` clears the flag on every run.

**`make up`: `container ...-frontend-1 is unhealthy`, and its log says `/etc/nginx/conf.d is not writable` or `Permission denied` on `default.conf.template`.** The project was scaffolded by an older shipkit: owner-only template permissions were copied into the image, and nginx (uid 101) could not write its config tmpfs. Scaffold it again, or inside the project: `make down`, `chmod -R a+rX .`, change the frontend's `tmpfs` line in `docker-compose.yml` to `[/tmp, "/etc/nginx/conf.d:uid=101,gid=101,mode=0755"]`, then `make up`.

## Limits worth knowing

- The agent runs commands on your machine (`npm`, `python`, `mvn` are allowed tools). Agents run in `dontAsk` mode: any tool call not on `allowed_tools` is refused, and the refusal is logged and fed back on retry. Claude Code still auto-allows a few read-only commands (`whoami`, `date`). The allowed tools themselves (`npm`, `python`) can do anything, so run unattended (`--auto`) builds in a VM, container or throwaway user if that matters to you.
- The React + Python stack has been built and run locally with `make up` (December 2026): both containers healthy under the read-only, no-capabilities hardening, the page and `/api` served through nginx. The Java backend image has not been built yet. The workflows were linted (hadolint, actionlint, shellcheck, `docker compose config`); the first CI run is their real test. Base images use tags, not digests; Dependabot keeps them updated.
- Tests are only as good as the spec. Read the spec at the first gate; that is where unattended runs go wrong.
- Test freezing covers files matching `test_globs`. A determined agent could still weaken test *config* (a `conftest.py` outside `tests/`, a vitest config). The reviewer is told to look for it, but it is not enforced.
- The red check only proves the tests fail, not that they fail for the right reason (a missing import also counts).
- Java template has no formatter or linter yet (Maven `verify` only). Both the React + Python and React + Java scaffolds pass `make setup && make check` locally (Java 21, Maven); `ship run` has only been run on React + Python: end to end with a scripted agent, and live against the Claude API (see below).
- The agent step needs network and an API key or Claude Code login; the pipeline logic itself is tested with a fake agent (`pytest`). Live against the Claude API (December 2026, `--max-slices 2 --max-budget 2`): spec, plan and one full slice (red, green, refactor, review) passed, and the run stopped cleanly at the $2 cap during the second slice. Budget for more than that per small feature.
- The Gemini reviewer has been checked live on its own (the test above), not yet inside a full `ship run`.
