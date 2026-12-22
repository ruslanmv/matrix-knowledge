# Changelog

Notable changes per release. Versions follow semantic versioning. Before 1.0 a minor release may change behaviour, and every such change is listed under Changed.

## 0.3.0 (unreleased)

### Upgrading from 0.2

- Existing collections and coordinator queues are upgraded in place the first time they are opened. Back up important files first. A collection opened by 0.3 can no longer be written by 0.2.
- The coordinator now needs the server extra: `pip install "matrix-knowledge[server]"`.
- Website documents are now titled by their page title, not their URL path. A check file that names a path such as `/install` as the expected source must name the page title or the URL.
- Folder titles on Windows now use forward slashes, and folder files are read as UTF-8. The first sync on Windows reindexes affected files.
- Forks are no longer indexed from a GitHub owner listing. Add a fork as `owner/name`.
- build and sync return a fourth count, skipped.

### Fixed

- Build time grew much faster than the collection, because replacing one document scanned the whole index. A 4,000 document build went from 106 seconds to 1 second.
- Folder files on Windows were read in the system encoding, so non-ASCII text could not be found.
- The CLI crashed on Windows when non-ASCII results were piped. Output is now always UTF-8.
- A document that grew past 256 KiB vanished from the index without a message. It is still not indexed, but it is now counted as skipped and named with the reason.
- Long lines were cut every 2,400 characters, mid-word. A word across the cut could not be found.
- One failing page aborted a whole website sync.
- An unclosed nav or footer element hid the rest of the page.
- A missing image or a vision provider error aborted the sync.
- Image descriptions were requested again on every sync. Varying wording then stored a new revision of an unchanged page each time.
- A task that took longer than five minutes could never be finished and was handed out forever.
- Revoking an unknown session returned success.
- QDRANT_URL without EMBED_URL or EMBED_MODEL failed with a bare KeyError.

### Added

- Commands: list, status, remove and delete. Options: search --limit, sync --strict, --version and --debug.
- One-line error messages and exit code 2 for errors.
- GitHub source for a single repository, written as `owner/name`.
- Gzipped sitemaps.
- Skip rows in the Python API, for documents that cannot be indexed or should keep their indexed version.
- Coordinator endpoints: GET /health, GET /tasks, POST /tasks/{id}/renew, POST /tasks/{id}/fail and POST /tasks/{id}/cancel. Tasks report status, attempts and error.
- serve --lease and --max-attempts.
- Tests for the CLI, each source and the task life cycle. CI on Linux, macOS and Windows.

### Changed

- FastAPI, uvicorn and pydantic moved to the optional server extra. Keyword search needs only httpx.
- Package metadata uses an SPDX license expression, which setuptools requires from February 2027.

## 0.2.0 (2026-12-21)

- Versioned indexing with revision history.
- Agent coordination server.
- Optional image descriptions and Qdrant hybrid search.
