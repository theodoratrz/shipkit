.PHONY: setup check test dev audit

# npm ci when a lockfile exists: exact, reproducible installs (and what CI uses).
setup:
	@if [ -f package-lock.json ]; then npm ci --no-audit --no-fund; else npm install --no-audit --no-fund; fi

check:
	npm run check

test:
	npm test

audit:
	npm audit --omit=dev --audit-level=high

dev:
	npm run dev
