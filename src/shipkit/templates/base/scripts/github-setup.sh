#!/usr/bin/env bash
# Create the GitHub repo for this project and switch on the security basics.
# Needs the GitHub CLI, logged in: `gh auth login`.
#
#   ./scripts/github-setup.sh             private repo
#   ./scripts/github-setup.sh --public    public repo (CodeQL and secret scanning are free)
#
# Safe to re-run: every step is idempotent, and a step that your plan does not support is
# reported and skipped instead of stopping the script.
set -euo pipefail

visibility="private"
case "${1:-}" in
  --public) visibility="public" ;;
  --private | "") ;;
  *) echo "usage: $0 [--public|--private]" >&2; exit 2 ;;
esac

command -v gh >/dev/null || { echo "Install the GitHub CLI first: https://cli.github.com" >&2; exit 1; }
gh auth status >/dev/null 2>&1 || { echo "Run 'gh auth login' first." >&2; exit 1; }
cd "$(git rev-parse --show-toplevel)"

name="$(basename "$PWD")"
branch="$(git symbolic-ref --short HEAD)"

ok()   { printf '  \033[32m✓\033[0m %s\n' "$1"; }
skip() { printf '  \033[33m-\033[0m %s (%s)\n' "$1" "$2"; }
try()  { local label="$1"; shift; if "$@" >/dev/null 2>&1; then ok "$label"; else skip "$label" "not available on this plan or repo"; fi; }

echo "Repository"
if git remote get-url origin >/dev/null 2>&1; then
  ok "remote 'origin' already set: $(git remote get-url origin)"
else
  gh repo create "$name" "--$visibility" --source . --remote origin --push >/dev/null
  ok "created $visibility repo and pushed $branch"
fi
git push -u origin "$branch" >/dev/null 2>&1 || true

repo="$(gh repo view --json nameWithOwner -q .nameWithOwner)"
api() { gh api -H "Accept: application/vnd.github+json" "$@"; }

echo "Repo settings ($repo)"
try "squash merges only, delete branches after merge" \
  api -X PATCH "repos/$repo" -F allow_squash_merge=true -F allow_merge_commit=false \
      -F allow_rebase_merge=false -F delete_branch_on_merge=true
try "Actions token read-only by default; Actions cannot approve PRs" \
  api -X PUT "repos/$repo/actions/permissions/workflow" \
      -f default_workflow_permissions=read -F can_approve_pull_request_reviews=false

echo "Supply chain"
try "Dependabot alerts"            api -X PUT "repos/$repo/vulnerability-alerts"
try "Dependabot security fix PRs"  api -X PUT "repos/$repo/automated-security-fixes"
try "private vulnerability reporting" api -X PUT "repos/$repo/private-vulnerability-reporting"

echo "Secret scanning"
try "secret scanning + push protection" api -X PATCH "repos/$repo" --input - <<'JSON'
{"security_and_analysis": {
  "secret_scanning": {"status": "enabled"},
  "secret_scanning_push_protection": {"status": "enabled"}}}
JSON

echo "Branch protection ($branch)"
# Check names come from the job names in .github/workflows.
try "require PR + passing checks, no force-push or deletion" \
  api -X PUT "repos/$repo/branches/$branch/protection" --input - <<JSON
{
  "required_status_checks": {
    "strict": true,
    "contexts": ["frontend", "backend / check", "docker", "secrets", "dependencies", "audit"]
  },
  "enforce_admins": false,
  "required_pull_request_reviews": {"required_approving_review_count": 0, "dismiss_stale_reviews": true},
  "required_linear_history": true,
  "allow_force_pushes": false,
  "allow_deletions": false,
  "required_conversation_resolution": true,
  "restrictions": null
}
JSON

echo
echo "Done: https://github.com/$repo"
if [ "$visibility" = "private" ]; then
  echo "Note: on a free plan, private repos get no branch protection, CodeQL or secret scanning."
  echo "      The CI and security workflows still run; consider --public, or delete codeql.yml."
fi
echo "Approvals are set to 0 so you can merge your own PRs; raise required_approving_review_count for a team."
