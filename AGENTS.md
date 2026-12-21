# Matrix Knowledge contributor guide

Work from `ultimate` for the production track. Open focused pull requests into that branch. Keep `main` unchanged until a separate release decision. Read [the handoff](docs/handoff.md) and [the approved planning baseline](docs/production-plan.md) before choosing work.

## Reproduce the checks

Use Python 3.11 or newer in a clean virtual environment. Leave QDRANT_URL and all model credentials unset for offline checks.

```bash
python -m pip install .
python -m unittest discover -s tests -v
export MATRIX_KNOWLEDGE_HOME="$(mktemp -d)"
matrix-knowledge create demo
matrix-knowledge add demo folder examples
matrix-knowledge build demo
matrix-knowledge check demo examples/questions.json
```

The optional integration case skips unless MK_TEST_QDRANT_URL points at a disposable Qdrant. See .github/workflows/test.yml. Never point integration tests at a shared production cluster. Keep credentials and site data out of PRs. Publish only synthetic fixtures.

Preserve SQLite-only operation, rollback on failure and separation of public evidence from private reports. Update the handoff with tests, remaining gaps and next task for each change. Keep future APIs clearly marked as proposals.
