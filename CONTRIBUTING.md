# Contributing

Bug reports and pull requests are welcome. For a security problem follow SECURITY.md and do not open a public issue.

## Set up

Python 3.11 or newer. From a checkout, in a virtual environment:

```bash
python -m pip install -e ".[dev]"
python -m unittest discover -s tests -v
ruff check .
```

The tests need no network, model or API key. Every source and provider is replaced by a mock transport.

## Before a pull request

- Add a regression test with every source change. A bug fix needs a test that fails without the fix.
- Run the tests, `ruff check .` and the quick start from the README.
- Add a line to CHANGELOG.md under the unreleased version. Put anything that changes existing behaviour under Changed and under Upgrading.
- Update README.md when a command, endpoint, limit or environment variable changes.

CI runs the same steps on Linux, macOS and Windows.

## Conventions

- Ruff checks for undefined names and unused imports only. Formatting is not enforced. Match the file you edit.
- `matrix_knowledge/chunker.py` is copied from GitPilot. Keep it unchanged, or record the change in NOTICE.
- A source yields `(title, url, text)` rows. For a document it cannot read it yields `Skip(reason)`, or `Skip(reason, keep=True)` when the failure may pass. A source never drops a document silently.
- Collection files are upgraded in place. A schema change needs a step in `Knowledge.migrate` and a test that opens a file in the old layout.
- Tests must not read the real network or write outside a temporary directory.

## Release

1. Set `__version__` in `matrix_knowledge/__init__.py`.
2. Replace "unreleased" in CHANGELOG.md with the date.
3. Merge to main and wait for CI.
4. Publish a GitHub release with the tag `v` plus the version, for example `v0.3.0`.

The Publish workflow then tests, builds and uploads to PyPI. It fails when the tag does not match `__version__`.

One-time setup by a maintainer: on PyPI add a trusted publisher for this repository with the workflow `publish.yml` and the environment `pypi`, and create the `pypi` environment in the repository settings. No API token is stored.
