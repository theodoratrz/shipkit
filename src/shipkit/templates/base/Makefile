.PHONY: setup check test audit up down logs github

setup:
	$(MAKE) -C frontend setup
	$(MAKE) -C backend setup

# Definition of done. CI runs exactly this, per side.
check:
	$(MAKE) -C frontend check
	$(MAKE) -C backend check

test:
	$(MAKE) -C frontend test
	$(MAKE) -C backend test

# Known-vulnerable dependencies. Kept out of `check` on purpose: its result changes when a new
# CVE is published, not when you change code. CI runs it on every PR and weekly.
audit:
	$(MAKE) -C frontend audit
	$(MAKE) -C backend audit

# Production-like stack on http://localhost:8080
up:
	docker compose up --build -d --wait

down:
	docker compose down

logs:
	docker compose logs -f

# Create the GitHub repo and switch on branch protection, secret scanning and Dependabot.
# Usage: make github            (private)
#        make github VIS=public (public: code scanning and secret scanning are free)
github:
	bash scripts/github-setup.sh $(if $(VIS),--$(VIS),)
