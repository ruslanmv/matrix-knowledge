# Production track handoff

The integration branch is **ultimate**. The baseline is v0.2.0 at 51771cd. The roadmap is [production-plan.md](production-plan.md). The release criteria there remain open until measured.

## Implemented foundation

- matrix_knowledge/backends.py defines VectorStore and the Qdrant REST adapter. providers.py separates embedding calls from publication and querying. SQLite retains authoritative text and the active version pointer.
- tests/test_backend_contract.py covers model mismatch, inconsistent dimensions and timeout rollback. With MK_TEST_QDRANT_URL, it also exercises a real disposable server with deterministic vectors, changed documents and removal.
- Run the commands in [AGENTS.md](../AGENTS.md). To reproduce the live job locally start a dedicated Qdrant container and run the test below. No embedding account is used.

```bash
docker run --rm -d --name mk-test -p 127.0.0.1:6333:6333 qdrant/qdrant:v1.14.1
MK_TEST_QDRANT_URL=http://127.0.0.1:6333 python -m unittest discover -s tests -p test_backend_contract.py -v
docker stop mk-test
```

## Cloud adapters in 0.3.0

See [cloud setup](cloud-providers.md). Milvus REST supports Zilliz. Neon and Supabase share the optional psycopg adapter. SQLite and the legacy QDRANT_URL setting remain available. No-change sync reuses matching versions. Changed snapshots still re-embed every chunk. A fingerprint and dimensions supplement the existing SQLite pointer. Manual retirement is limited to known inactive versions.

[Service CI](https://github.com/ruslanmv/matrix-knowledge/actions/runs/50784830237) exercised disposable Qdrant, Milvus and pgvector with deterministic embeddings. No managed account was used. Repeat in staging with actual provider URLs, TLS, restricted credentials, a bounded corpus and approved embeddings. The cloud-stores job documents the disposable test setup. Do not expose service-role keys to clients.

## Next PR for Claude Code or Codex

Start from ultimate. Implement stable chunk identities and a version manifest in matrix_knowledge/__init__.py and providers.py. Preserve existing CLI behavior and read compatibility for v0.2 databases. Add schema migration tests on a temporary database. Keep integer point IDs mapped to stable keys or update the adapter contract and tests together.

- [ ] Derive stable keys from collection, source identity, section, normalized content and duplicate ordinal. Reordering source input must not change unchanged keys.
- [ ] Save embedding endpoint alias, model revision, preprocessing version, dimension and distance alongside each text and vector version. Reject conflicting fingerprints before search.
- [ ] Simulate a failure after the first vector batch and prove the prior text and vector pair remains readable. Verify changed and removed URLs and prevent mixed-version reads.
- [ ] Run offline and live checks. Update this document with measured outcomes.

## Following work in order

1. Reuse unchanged embeddings and captions, stage outside the active write transaction and introduce safe retirement for orphaned indexes. Changed builds still send every chunk and can leave old collections.
2. Build reviewed retrieval cases for each site, enforce canonical URLs and implement the removal deny list. Run the security checklist before exposing a read-only API.
3. Validate an approved real embedding endpoint in restricted staging with synthetic input only. Set QDRANT_URL, EMBED_URL and EMBED_MODEL there, use a fresh demo collection, repeat build/search and inspect scores. Record model revision, latency and any errors without tokens. Never inject secrets into pull request workflows.
4. Implement Matrix Chat integration, scoped gateway routes, monitoring and recovery drills. Keep the existing single-team coordinator private. Qualify Milvus separately with the same tests and rollback plan.

No public deployment, private code ingestion, hosted account creation or production migration is part of this branch setup.
