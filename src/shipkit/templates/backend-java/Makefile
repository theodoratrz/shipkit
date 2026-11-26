.PHONY: setup check test dev audit

setup:
	mvn -q -B dependency:resolve

check:
	mvn -q -B verify

test:
	mvn -q -B test

# Java dependency CVEs are scanned by Trivy in CI (security workflow), which reads pom.xml.
# Locally: install trivy and run `trivy fs --scanners vuln .`
audit:
	@if command -v trivy >/dev/null; then trivy fs --scanners vuln --severity HIGH,CRITICAL --exit-code 1 .; \
	else echo "trivy not installed; CI covers this (security workflow)"; fi

dev:
	mvn -q spring-boot:run
