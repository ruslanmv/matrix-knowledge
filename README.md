# Matrix Knowledge

**Production track** · [Implementation handoff](docs/handoff.md) · [Roadmap and release gates](docs/production-plan.md) · [Contributor checks](AGENTS.md)
Build searchable knowledge bases from GitHub and websites. Test whether a real question still finds the right source after your documentation changes.

Python 3.11+ · SQLite FTS5 · Apache 2.0

## Hosted vector databases

[Setup and switching guide](docs/cloud-providers.md) for Qdrant Cloud, Zilliz Cloud (Milvus), Neon and Supabase (pgvector). Set `MK_VECTOR_PROVIDER` to `qdrant`, `zilliz`, `neon` or `supabase`. Install PostgreSQL support with `python -m pip install '.[pgvector]'`. SQLite remains the local default and stores the original documents in every mode.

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

## Build real collections

```bash
matrix-knowledge create blog
matrix-knowledge add blog website https://ruslanmv.com
matrix-knowledge build blog
matrix-knowledge search blog "WatsonX LangChain"

matrix-knowledge create projects
matrix-knowledge add projects github agent-matrix
matrix-knowledge build projects
matrix-knowledge sync projects
```

Use a user or organization login as the GitHub argument. Repeat add to combine sources. Keep public and internal data in separate collections. Only index authorized content from trusted sources. Each collection is a separate SQLite file under ~/.matrix-knowledge or MATRIX_KNOWLEDGE_HOME. The database includes text and local paths. Keep it private. The optional server shares one collection with all registered workers.

## Python API

```python
from matrix_knowledge import Knowledge

kb = Knowledge("tutorials.db")
kb.build([("Install", "https://example.org/install", "Install the example tool with pip.")])
print(kb.search("install"))
```

build(rows) accepts a complete snapshot of (title, unique URL, text) triples. sync() uses registered sources. Both download or scan the full input, skip reindexing unchanged documents by hash and remove absent URLs on success. A raised exception or entirely empty input rolls back the transaction. A successful but incomplete source list can still remove documents. Back up important indexes.

## Local indexing

- Keyword ranking with SQLite BM25 and GitPilot line windows. One excerpt per URL. Optional hybrid retrieval is documented below.
- Public GitHub default branches via anonymous REST listings and tarballs. Subject to quotas and a compressed archive limit of 256 MiB per repo (ARCHIVE_MB). Selected text and code files up to 256 KiB. Branch links may move.
- Static same-host HTTPS sitemap.xml and sitemap indexes. HTML text only. No JavaScript rendering. Failed pages can abort the refresh. Long pages are split into synthetic part URLs.
- Local folders include Markdown, MDX, text, reStructuredText and Python, including unpublished material. Review before sharing. No Jekyll publication filtering.
- Run sync manually or from your scheduler. The CI workflow tests sample retrieval, not live sources.

## Contributing

Run python -m unittest discover -s tests -v and the demo above. Include a regression test with source changes. See NOTICE for upstream credit.

## 0.2.0 • shared knowledge for agents

Run one coordinator per trusted team. Agents in different processes or sandboxes communicate over HTTP. The coordinator persists sessions, direct messages, tasks and results in a separate SQLite file beside the index. It does not launch containers, execute instructions or isolate code. Use an external runtime for those operations. The example uses two logical sessions in one process.

After building demo above, set a private random secret and run the local demo in the same shell.

```bash
export MK_ADMIN_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
matrix-knowledge serve demo &
server_pid=$!
# Once the server is ready
python examples/two_agents.py
kill "$server_pid"
```

Open http://127.0.0.1:8765/docs for request formats. Each request uses Authorization Bearer followed by the appropriate token. Only the supervisor should receive MK_ADMIN_TOKEN. Give each sandbox its own session token and the coordinator address. For separate hosts use a private network with TLS, a reverse proxy with request limits and a reachable bind address set with --host. Never expose the development server directly to the internet.

| Endpoint | Action |
| --- | --- |
| POST /sessions | Admin registers a sandbox label and optional ttl in seconds, up to 86400. Returns token once. |
| DELETE /sessions/{id} | Admin revokes access and releases pending work. |
| GET /sessions | Discover active agents. Labels are supplied by the supervisor. |
| POST /tasks and POST /claim | Submit a text task or claim the oldest pending task for up to five minutes. An empty queue returns null. |
| POST /tasks/{id}/finish | Current worker submits a text result. Expired claims are rejected. |
| GET /tasks/{id} | Inspect shared task status, creator, worker and result. |
| POST /messages/{id} and GET /inbox?after=0 | Send text to one active session and poll by message ID. |
| POST /search | Submit text to search sources and separately retrieve prior agent reports by substring. |

Text requests use {"text":"your message"}. Use idempotent jobs because a timed-out worker may still be running. Jobs are shared across the team. Inbox reads are session-specific. Reports never become trusted documents automatically. No deletion schedule is included. Protect both databases, including historical data and local file paths. Treat all retrieved content as untrusted input.

## Index a page and its images

```bash
matrix-knowledge create tutorial
matrix-knowledge add tutorial page https://ruslanmv.com/blog/WatsonX-with-LangChain
matrix-knowledge build tutorial
matrix-knowledge history tutorial https://ruslanmv.com/blog/WatsonX-with-LangChain
```

History returns newest-first text revisions with timestamps, hashes and deletion markers. It begins on the first new or changed document indexed by this release. Deletion from current search does not erase historical text.

By default HTML img alt text is indexed locally. Set VISION_URL to a trusted OpenAI-compatible chat completions URL and VISION_MODEL to an image-capable model before building to also send same-host PNG, JPEG and WebP images to that provider. Set OLLABRIDGE_API_KEY when needed. The provider must accept image_url data URLs. Generated descriptions include the model and image URL and may be incorrect. The crawler uses static img src only, ignores external images for vision and limits each download to 8 MB. Missing images or provider errors can abort sync. Images are cached by URL for one crawl. Ensure permission and budget before enabling vision.

## Optional Qdrant hybrid search

Start with a dedicated Qdrant deployment supporting points/query. For disposable local testing with Docker use a pinned version of your choice. Example environment for a local Qdrant and a compatible OllaBridge instance:

```bash
export QDRANT_URL=http://127.0.0.1:6333
export EMBED_URL=http://127.0.0.1:8000/ollama/api/embeddings
export EMBED_MODEL=nomic-embed-text
matrix-knowledge build demo
matrix-knowledge search demo "package setup"
```

Use QDRANT_API_KEY for secured Qdrant and OLLABRIDGE_API_KEY for the embedding and vision providers. Both model endpoints share that credential, so only configure trusted endpoints with the same authentication boundary. An OpenAI-compatible embeddings endpoint also works. Set the same environment for build, search and serve. Set MK_VECTOR_PROVIDER=sqlite for local keyword mode.

All indexed chunks and queries go to the embedding endpoint. Vectors and row IDs go to Qdrant. SQLite retains the authoritative text, revision history and active collection pointer. Search fuses keyword and semantic ranks. Each changed or forced vector build re-embeds the full snapshot and creates a fresh mk_ collection. The pointer changes only on local commit. Failed or previous collections can remain on the server. Review and remove obsolete collections manually after checking active pointers in vector_state and backups. Budget for extra storage and embedding costs. No distributed transaction or automatic garbage collection is provided.
