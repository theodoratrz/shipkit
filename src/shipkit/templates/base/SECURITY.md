# Security policy

## Reporting a vulnerability

Please do not open a public issue. Use GitHub's private reporting instead:
**Security tab → Report a vulnerability**. You should get a reply within a week.

## What runs automatically

| When | Check | Where |
|---|---|---|
| every push and PR | secrets in the full git history (gitleaks) | `security.yml` |
| every push and PR | vulnerable dependencies and Dockerfile misconfiguration (Trivy) | `security.yml` |
| every push and PR | `npm audit`, `pip-audit` | `security.yml` → `make audit` |
| every PR | new dependencies with high-severity CVEs or GPL/AGPL licences | `security.yml` (dependency review) |
| every push and PR | static analysis for security bugs (CodeQL) | `codeql.yml` |
| every push and PR | built images scanned before anything is published (Trivy) | `ci.yml` |
| weekly | all of the above again, plus Dependabot update PRs | schedules + `dependabot.yml` |
| on push to GitHub | secret push protection blocks commits containing known token formats | repo setting (`make github`) |

## Defaults in the code

- Containers run as non-root, read-only, with all Linux capabilities dropped (`docker-compose.yml`).
- Workflows get a read-only `GITHUB_TOKEN` unless a job needs more, and do not keep git credentials after checkout.
- Every third-party Action is pinned to a commit SHA.
- Secrets come from environment variables. `.env` is git-ignored; `.env.example` lists what is needed.
