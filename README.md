# Matrix Knowledge

Build searchable knowledge bases from GitHub and websites. Test whether a real question still finds the right source after your documentation changes.

Python 3.11+ · SQLite FTS5 · Apache 2.0 · Linux, macOS and Windows

## Start locally

Run from the checkout in a virtual environment. The example uses two short local documents and needs no model or API keys.

```bash
python -m pip install .
matrix-knowledge create demo
matrix-knowledge add demo folder examples
matrix-knowledge build demo
matrix-knowledge search demo "How do I install Matrix CLI?"
matrix-knowledge check demo examples/questions.json
```

Search returns JSON excerpts with source links. Checks expect the exact document title, document URL or result URL within the requested rank. A failed expectation returns exit code 1. This measures source retrieval. Verify generated answers separately. See the included GitHub Actions workflow for a CI example.

## Commands

| Command | Action |
| --- | --- |
| create NAME | Create an empty collection and print its path. |
| list | List collections. |
| add NAME KIND VALUE | Register a source. KIND is folder, website, page or github. |
| remove NAME KIND VALUE | Unregister a source. Its documents leave the index on the next sync. |
| status NAME | Show sources, document count and index size. |
| sync NAME | Read every source and update the index. build is the same command. |
| search NAME QUESTION | Print matching excerpts. --limit sets the number of documents, default 5. |
| check NAME FILE | Test a JSON list of questions against their expected sources. |
| history NAME URL | Print stored revisions of one document. |
| delete NAME --yes | Delete a collection with its history and coordinator data. |
| serve NAME | Run the agent coordinator described below. |

Exit code 0 means success, 1 a failed check and 2 an error. Errors are one line on stderr. Add --debug before the command for a traceback. Output is UTF-8 JSON on every platform.

Sync prints four counts: changed, unchanged, removed and skipped. A skipped document exists at the source but was not indexed. Each one is named on stderr with the reason. Use sync --strict to exit with 1 when anything was skipped.

## Build real collections

```bash
matrix-knowledge create blog
matrix-knowledge add blog website https://ruslanmv.com
matrix-knowledge build blog
matrix-knowledge search blog "WatsonX LangChain"

matrix-knowledge create projects
matrix-knowledge add projects github agent-matrix
matrix-knowledge add projects github ruslanmv/GitPilot
matrix-knowledge build projects
matrix-knowledge sync projects
```

Use a user or organization login as the GitHub argument, or owner/name for one repository. Repeat add to combine sources. Keep public and internal data in separate collections. Only index authorized content from trusted sources. Each collection is a separate SQLite file under ~/.matrix-knowledge or MATRIX_KNOWLEDGE_HOME. The database includes text and local paths. Keep it private. The optional server shares one collection with all registered workers.

## Python API

```python
from matrix_knowledge import Knowledge

kb = Knowledge("tutorials.db")
kb.build([("Install", "https://example.org/install", "Install the example tool with pip.")])
print(kb.search("install"))
```

build(rows) accepts a complete snapshot of (title, unique URL, text) triples. sync() uses registered sources. Both download or scan the full input, skip reindexing unchanged documents by hash and remove absent URLs on success. A raised exception or an input without one indexable document rolls back the transaction. A successful but incomplete source list can still remove documents. Back up important indexes.

In place of text a row may carry Skip(reason) for a document that cannot be indexed. Skip(reason, keep=True) keeps the previously indexed version, for failures that may pass. The built-in sources use both.

## Local indexing

- Keyword ranking with SQLite BM25 and GitPilot line windows. One excerpt per URL. Optional hybrid retrieval is documented below.
- Text and code files up to 256 KiB. Larger, empty and binary documents are skipped and reported.
- Public GitHub default branches via anonymous REST listings and tarballs. Subject to quotas and a compressed archive limit of 256 MiB per repo (ARCHIVE_MB). Forks are left out of an owner listing. Add one as owner/name. A repository whose archive cannot be read is reported and keeps its indexed files. Branch links may move.
- Static same-host HTTPS sitemap.xml, sitemap indexes and gzipped sitemaps. HTML text only. No JavaScript rendering. The document title is the page title. Long pages are split into synthetic part URLs.
- A page that fails with a server or network error is reported and keeps its indexed version. A page that returns 404 or 410, redirects to another host or exceeds 8 MB is reported and removed. An unreadable sitemap aborts the sync.
- Local folders include Markdown, MDX, text, reStructuredText and Python, including unpublished material. Files are read as UTF-8. Titles are paths with forward slashes. Review before sharing. No Jekyll publication filtering.
- Run sync manually or from your scheduler. The CI workflow tests sample retrieval, not live sources.

## Shared knowledge for agents

Run one coordinator per trusted team. Agents in different processes or sandboxes communicate over HTTP. The coordinator persists sessions, direct messages, tasks and results in a separate SQLite file beside the index. It does not launch containers, execute instructions or isolate code. Use an external runtime for those operations. The example uses two logical sessions in one process.

The coordinator needs the server extra. After building demo above, set a private random secret and run the local demo in the same shell.

```bash
python -m pip install ".[server]"
export MK_ADMIN_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
matrix-knowledge serve demo &
server_pid=$!
python examples/two_agents.py
kill "$server_pid"
```

The example waits for GET /health, which needs no token. Open http://127.0.0.1:8765/docs for request formats. Every other request uses Authorization Bearer followed by the appropriate token. Only the supervisor should receive MK_ADMIN_TOKEN. Give each sandbox its own session token and the coordinator address. For separate hosts use a private network with TLS, a reverse proxy with request limits and a reachable bind address set with --host. Never expose the development server directly to the internet.

| Endpoint | Action |
| --- | --- |
| GET /health | Readiness and version. No token. |
| POST /sessions | Admin registers a sandbox label and optional ttl in seconds, up to 86400. Returns token once. |
| DELETE /sessions/{id} | Admin revokes access and releases pending work. |
| GET /sessions | Discover active agents. Labels are supplied by the supervisor. |
| POST /tasks and POST /claim | Submit a text task or claim the oldest pending task for five minutes. An empty queue returns null. |
| POST /tasks/{id}/renew | Current worker extends its claim by another five minutes. |
| POST /tasks/{id}/finish | Current worker submits a text result. Expired claims are rejected. |
| POST /tasks/{id}/fail | Current worker gives the task back with a text reason. |
| POST /tasks/{id}/cancel | Creator closes a task that has no result. |
| GET /tasks and GET /tasks/{id} | List or inspect shared tasks with status, creator, worker, attempts, error and result. Filter with status, after and limit. |
| POST /messages/{id} and GET /inbox?after=0 | Send text to one active session and poll by message ID. |
| POST /search | Submit text to search sources and separately retrieve prior agent reports by substring. |

Text requests use {"text":"your message"}. A task is pending, claimed, done, failed or cancelled. Workers on long tasks must renew before the claim expires. A task that was claimed five times without a result becomes failed and is no longer handed out. Change both limits with serve --lease and --max-attempts. Use idempotent jobs because a timed-out worker may still be running. Jobs are shared across the team. Inbox reads are session-specific. Reports never become trusted documents automatically. No deletion schedule is included. Protect both databases, including historical data and local file paths. Treat all retrieved content as untrusted input.

## Index a page and its images

```bash
matrix-knowledge create tutorial
matrix-knowledge add tutorial page https://ruslanmv.com/blog/WatsonX-with-LangChain
matrix-knowledge build tutorial
matrix-knowledge history tutorial https://ruslanmv.com/blog/WatsonX-with-LangChain
```

History returns newest-first text revisions with timestamps, hashes and deletion markers. It begins on the first new or changed document indexed since release 0.2. Deletion from current search does not erase historical text.

By default HTML img alt text is indexed locally. Set VISION_URL to a trusted OpenAI-compatible chat completions URL and VISION_MODEL to an image-capable model before building to also send same-host PNG, JPEG and WebP images to that provider. Set OLLABRIDGE_API_KEY when needed. The provider must accept image_url data URLs. Generated descriptions include the model and image URL and may be incorrect. The crawler uses static img src only, ignores external images for vision and limits each download to 8 MB.

Each description is stored in the collection by model and image content. An unchanged image is downloaded again on every sync but described only once. An image that cannot be downloaded is reported and left without a description. When the provider fails, the page is reported and keeps its indexed version. Ensure permission and budget before enabling vision.

## Optional Qdrant hybrid search

Start with a dedicated Qdrant deployment supporting points/query. For disposable local testing with Docker use a pinned version of your choice. Example environment for a local Qdrant and a compatible OllaBridge instance:

```bash
export QDRANT_URL=http://127.0.0.1:6333
export EMBED_URL=http://127.0.0.1:8000/ollama/api/embeddings
export EMBED_MODEL=nomic-embed-text
matrix-knowledge build demo
matrix-knowledge search demo "package setup"
```

Use QDRANT_API_KEY for secured Qdrant and OLLABRIDGE_API_KEY for the embedding and vision providers. Both model endpoints share that credential, so only configure trusted endpoints with the same authentication boundary. An OpenAI-compatible embeddings endpoint also works. Set the same environment for build, search and serve. Unset QDRANT_URL for local keyword mode.

All indexed chunks and queries go to the embedding endpoint. Vectors and row IDs go to Qdrant. SQLite retains the authoritative text, revision history and active collection pointer. Search fuses keyword and semantic ranks. Each vector build re-embeds the full snapshot and creates a fresh mk_ collection. The pointer changes only on local commit. Failed or previous collections can remain on the server. Review and remove obsolete collections manually after checking active pointers in vector_state and backups. Budget for extra storage and embedding costs. No distributed transaction or automatic garbage collection is provided.

## Contributing

See CONTRIBUTING.md for setup, tests and the release steps, CHANGELOG.md for what changed and SECURITY.md to report a vulnerability. See NOTICE for upstream credit.
