# {{name}}

React + TypeScript frontend, independent HTTP backend.

```bash
make setup     # install everything
make check     # format, lint, types, tests (what CI runs)

make -C backend dev    # API on http://localhost:8000
make -C frontend dev   # UI on http://localhost:5173

make up                # both in Docker, on http://localhost:8080
make github            # create the GitHub repo with protection + scanning (needs gh)
```

CI (`.github/workflows/`) tests both sides, builds and smoke-tests the Docker images, scans them, and publishes them to GitHub Container Registry from `main` and `v*` tags. See `SECURITY.md` for every security check that runs.

Built test-first. See `CLAUDE.md` for the rules and `docs/spec.md` for what it does.

To build a feature automatically: `ship run "what you want"`.
