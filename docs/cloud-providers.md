# Cloud vector stores • 0.3.0

Run from the ultimate checkout. Choose **one provider per process**. For a blog on Qdrant and a project catalog on Zilliz, run separate processes with their own environment and collection. Give the worker private secrets through the hosting platform. Never include a database token in a widget or commit it to source control.

## Configure

| MK_VECTOR_PROVIDER | Install from the checkout | Database configuration |
| --- | --- | --- |
| sqlite | `python -m pip install .` | None. Keyword search only. |
| qdrant | `python -m pip install .` | [Qdrant Cloud](https://cloud.qdrant.io/) cluster HTTPS URL in QDRANT_URL and QDRANT_API_KEY |
| zilliz | `python -m pip install .` | [Zilliz Cloud](https://cloud.zilliz.com/) public cluster HTTPS endpoint in MILVUS_URL and API key in MILVUS_TOKEN |
| milvus | `python -m pip install .` | Self-hosted REST v2 in MILVUS_URL. Token optional for local, unauthenticated development. |
| neon | `python -m pip install '.[pgvector]'` | [Neon](https://console.neon.tech/) PostgreSQL connection URI in MK_POSTGRES_URL |
| supabase | `python -m pip install '.[pgvector]'` | [Supabase](https://supabase.com/dashboard/) direct or session pooler PostgreSQL URI in MK_POSTGRES_URL |
| pgvector | `python -m pip install '.[pgvector]'` | Self-hosted PostgreSQL URI in MK_POSTGRES_URL |

Explicit MK_VECTOR_PROVIDER wins. With it unset, QDRANT_URL retains the v0.2 behavior. Otherwise the default is SQLite. The program does not provision accounts or select billing plans.

**All vector providers** require EMBED_URL (full OpenAI-compatible embeddings endpoint or Ollama endpoint ending in /api/embeddings) and EMBED_MODEL. Set EMBED_REVISION to the deployed model version, especially when using a moving model tag. OLLABRIDGE_API_KEY goes only to configured model endpoints. All indexed text and search queries leave the process for embedding. The vector provider receives vectors and numeric IDs. Retain the SQLite database on persistent storage, including a consistent backup. The database contains source text, revisions and the active remote index mapping.

**Qdrant** uses the cluster endpoint without /collections. For **Zilliz** use the cluster endpoint without /v2/vectordb. MILVUS_DATABASE defaults to default. Use a project with permission to create collections, upsert, search and drop obsolete test collections. Use distinct credentials for unrelated deployments. Never use a management console URL.

**Neon and Supabase** require the vector extension. Run this once as an authorized database owner in the SQL editor.

```sql
CREATE EXTENSION IF NOT EXISTS vector;
```

Use a dedicated database role with access to the extension schema and permission to create the matrix_knowledge schema and its tables. Keep this schema outside public data APIs. The adapter detects the vector schema, uses parameterized exact cosine search and stores one table per version. It avoids HNSW overhead on small plans. Benchmark before large deployments. Hosted connections enforce at least sslmode=require. Prefer sslmode=verify-full with the provider's trusted root certificate. Retain the same host, port, user and database for build and search. Password rotation does not change the stored identity. Use a host that allows outbound PostgreSQL TCP. If a widget host only supports HTTPS, run Matrix Knowledge on a separate backend that can reach Postgres.

## Smoke test and switching

After injecting secrets, select one provider. Replace neon with qdrant, zilliz or supabase as appropriate.

```bash
export MK_VECTOR_PROVIDER=neon
matrix-knowledge create pilot
matrix-knowledge add pilot folder examples
matrix-knowledge build pilot
matrix-knowledge versions pilot
matrix-knowledge search pilot 'How do I install Matrix CLI?'
matrix-knowledge sync pilot
```

Verify the second run leaves the same active version. A no-change run still fetches sources and can call vision. It skips vector creation and embedding when the provider identity, model fingerprint and local documents match. If the hosted collection was lost or corrupted, run `matrix-knowledge build pilot --force` to recreate it. No-op sync does not probe remote availability.

For a switch, configure the new provider, install any extra, rebuild from registered sources and run reviewed questions before sending traffic. A mismatched provider is rejected during search. Keep an independent backup of the prior SQLite snapshot and its remote version for rollback. Provider switching is a rebuild and can incur model charges.

## Stay within small quotas

- Leave room for the active and next version. A changed snapshot re-embeds the full collection. Check the provider console for quotas, storage, inactivity rules and costs.
- `matrix-knowledge versions pilot` lists locally tracked versions. Stop readers and check other deployments and backups before retiring any inactive version. Run `matrix-knowledge retire pilot mk_EXACT_VERSION_ID` only for an obsolete ID. This permanently deletes its remote table or collection. Active, unknown and foreign-store IDs are refused.
- Cleanup after failed publication is best effort. Crashes, interrupted deletes, untracked v0.2 collections and remote timeouts may need manual reconciliation. Keep a record of prior active IDs before upgrading. No distributed transaction or automatic deletion of older successful versions is provided.
- Free tiers are suitable for evaluation. The integration workflow uses disposable servers with deterministic embeddings. Validate TLS, cloud permissions, quotas, live models, restores and access boundaries before production.
