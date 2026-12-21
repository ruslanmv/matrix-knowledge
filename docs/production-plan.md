# Matrix Knowledge | Production plan

21 December 2026 · Engineering proposal · Baseline v0.2.0 · ruslanmv/matrix-knowledge

**Decision.** Launch one read-only search service for ruslanmv.com first. Reuse its code for Agent Matrix with separate data and credentials. Use Qdrant as the first supported vector backend. Keep the application independent of the database so Milvus can replace it per collection after passing the same tests.

## 01 / Release strategy

The first production release should answer questions using current, public evidence, cite the source, and say when evidence is missing. A broken crawl, unavailable model or database migration must leave visitors with usable search or a clear unavailable response.

### What exists today

| Area | Verified starting point | Work before public use |
| --- | --- | --- |
| Search | SQLite FTS5, BM25, optional Qdrant and rank fusion | Test real services, add filtering and calibrated no-answer rules. |
| Ingestion | GitHub, sitemap, single page, local files, image captions | Bound crawling, cache expensive work and publish consistent snapshots. |
| History | Revisions and deletion markers in SQLite | Apply retention, access checks and removal across every copy. |
| Agents | One team per coordinator, bearer sessions, messages and task leases | Keep private. Add workspace controls before sharing across teams. |
| Tests | 11 local tests passed. Vision and Qdrant use simulated responses. | Exercise real Qdrant, embeddings, restore and load in staging. |

### Product boundaries

**Matrix Knowledge** indexes, versions, retrieves and evaluates evidence. **Matrix Chat** owns the widget, live theme settings, citations and optional answers. **OllaBridge Cloud** supplies approved model endpoints. **Langfuse** receives approved telemetry. The sandbox runtime owns process isolation, provisioning and termination.

### Launch sequence

1. Publish search on ruslanmv.com using approved articles. Add generated answers only after citation review.
2. Launch public Agent Matrix documentation with repository and revision filters. Never include private code, inboxes or agent reports.
3. Qualify Milvus as an alternative. Add private agent workspaces independently of public chat.

**Definition of done.** Each site has an owner, a tested rollback, a reproducible installation, a reviewed question set, a cost ceiling and a dated release report. This document proposes targets. It does not certify production readiness.

---

## 02 / Deployment and data ownership

Use one codebase with two entry points, a short-lived indexing job and a read-only API. Run a small pilot with one active reader per collection. Keep the coordinator on a private network and outside the public service.

### Recommended starting topology

| Component | Placement | Responsibility |
| --- | --- | --- |
| Widget | Jekyll footer or Agent Matrix site | Send question and session ID to a fixed public route. Render escaped text and validated links. |
| Matrix Chat | Hugging Face Docker Space | Thin gateway, quotas, streaming, evidence selection and response formatting. No durable state here. |
| Matrix Knowledge | Persistent host near vector storage | Query an immutable SQLite snapshot and its matching vector collection. Expose read-only search to the gateway. |
| Index job | Scheduled process on that host | Fetch, normalize, embed, validate and promote. Serialize writes per collection. |
| Storage | Persistent disk plus encrypted backup storage | Store manifests, source history, local indexes and recovery copies. Qdrant stores derived vectors. |
| Optional services | Separate restricted endpoints | OllaBridge for inference, Langfuse for traces, private coordinator for approved workers. |

### One request, end to end

1. The gateway maps a configured route to one collection. It validates request size and quotas. Reject arbitrary backend names, URLs and privileged filters.
2. The reader pins a manifest version. It searches keyword and semantic indexes from that version and combines results using reciprocal rank fusion.
3. Apply source rules before ranking. Deduplicate by document and retain the strongest relevant passage. Reject insufficient evidence before calling the language model.
4. Send only selected excerpts and the question to OllaBridge. Check every returned citation against the supplied IDs. Show links even when generation fails.
5. Record a trace ID, snapshot ID, timings, fallback reason and feedback. Keep text recording off by default.

### Keep the first installation small

Use SQLite on one persistent host with a local filesystem. Do not mount a writable SQLite file across replicas. For additional readers distribute immutable snapshots with checksums. Move mutable metadata and coordination to PostgreSQL when multiple writers, high availability or operational requirements justify it. pgvector remains an independent choice.

**Deployment check.** Restart the Space and the reader separately. Both must recover the same active snapshot without crawling or re-embedding. Confirm outbound connectivity, storage, sleep policy and quotas in the selected hosting tier before launch.

---

## 03 / Source quality and evolving knowledge

Treat each collection as a published edition. An interrupted crawl must never silently erase working content. A source that becomes private must stop appearing even if the next build fails.

### Collection policies

| Collection | Include | Exclude or restrict |
| --- | --- | --- |
| ruslanmv.com | Canonical published articles, selected pages, headings, code and approved images | Drafts, templates, repeated navigation, tag archives, trackers and unpublished Markdown |
| Agent Matrix | Public repositories on an approved owner list. Start with README, docs, examples and API references. | Private repositories, generated bundles, credentials, binaries and unreviewed code paths |
| Private agents | Session-scoped messages, task results and provenance | Public indexing. Reports require human review and a separate publication step. |

### Build and publish

1. **Discover.** Keep an inventory of expected sources. For the blog reconcile sitemap URLs with rendered Jekyll links. Use Markdown only when linked to a confirmed published page. For GitHub record exact commit SHAs and fetch those revisions.
2. **Normalize.** Extract the article body, preserve headings and code blocks, resolve canonical URLs and deduplicate. Save source ID, collection, revision, URL, heading, line or anchor range, visibility, content hash and parser version.
3. **Chunk.** Begin with heading-aware sections around 400 tokens, capped by the embedding model. Keep code intact when possible. Compare with the existing 40-line windows on real questions before switching.
4. **Enrich.** Use alt text first. Caption approved diagrams only when enabled. Cache by image hash, prompt version and model revision. Mark generated descriptions and link the original image. Queue failures for review.
5. **Reuse.** Cache vectors using normalized chunk hash, preprocessing version, model revision and dimension. A no-change run must issue zero new embedding or caption requests. Reuse only within an authorized data boundary.
6. **Validate.** Stage outside the active database. Compare expected documents, missing sources, duplicates, failed downloads and point counts. Block incomplete runs and unexplained drops above 5%. Explicitly approve intentional large changes.
7. **Promote.** Publish one manifest pointing to the matching text and vector versions. Switch atomically, keep the previous complete pair and record the actor and time. Retire old copies only after rollback and retention checks.

**Freshness.** Queue refreshes after verified publication or signed push events. Coalesce bursts and reconcile nightly. On takedowns, immediately deny the source in retrieval and caches, then purge text, images, vectors and history under the retention policy. Reapply the deny list after restore.

---

## 04 / Qdrant and Milvus without lock-in

Select one backend per collection. Keep ingestion, embedding, filtering, scoring policy and evidence formatting common. Never require customers to operate both databases for normal service.

### Backend decisions

| Choice | Use it when | Qualification |
| --- | --- | --- |
| SQLite only | Local development, CI, offline operation or degraded search | Stable keyword results without a provider, model or network |
| Qdrant | First production pilot for both sites | Verify live writes, queries, metadata filters, failure recovery and capacity. |
| Milvus | A team already operates it or measurements justify a different deployment | Test the intended server mode. A Lite test alone does not qualify a distributed cluster. |
| pgvector | Existing PostgreSQL operations make consolidation valuable | Defer until a real deployment needs it. Keep the same backend tests. |

### Implementation contract

Extract the current Vectors class into an embedding client and a vector store. Require create_version, upsert, query, delete, describe, health and retire_version operations. Use stable chunk keys instead of SQLite row IDs. Keep vector IDs mapped to source revisions. Reject unsupported mandatory filters and mismatched dimensions, distance metrics or model fingerprints.

The active manifest must include collection, backend type, endpoint alias, index version, text snapshot checksum, embedding fingerprint, schema version and counts. Keep credentials in a secret store. A request must never combine an old text snapshot with new vector IDs.

### Migration rehearsal

1. Pin a source snapshot and build the target in a separate namespace. Reuse cached vectors only for a matching embedding fingerprint and permitted scope.
2. Check counts, IDs, deletions, filters and a sample of exact source mappings. Run identical questions and load against each backend with the same model, corpus and hardware budget.
3. Mirror a redacted sample of queries without affecting users. Compare recall, citation coverage, p95 latency, build duration, memory and monthly cost. Require the targets on page 6.
4. Apply changes since the snapshot and verify them. Switch the manifest for one collection. Retain the old pair for seven days unless a removal requires earlier deletion. Roll back by restoring the prior approved pair.

**Decision rule.** Retain Qdrant while it meets service and cost targets. Adopt Milvus when it passes the same isolation and recovery tests and resolves a documented constraint. Avoid an automatic cross-database failover that could return stale data.

---

## 05 / Interfaces, agents and trust

Separate public reading, indexing and private collaboration. A public chatbot has no task execution rights. All interfaces in this section are proposed production contracts unless described as existing.

### Public and internal API

| Route | Contract |
| --- | --- |
| POST /v1/search | Internal authenticated request with collection scope, query and bounded limit. Return source IDs, title, safe URL, excerpt, rank, snapshot and fallback flag. |
| POST /v1/chat | Public gateway chooses collection from a registered widget. Return answer, citations, request ID and status such as answered, insufficient or search_only. |
| GET /ready and /live | Readiness checks an approved local snapshot. Liveness checks the process. Report optional provider failures separately. |
| POST /v1/builds | Private operator route or CLI only. Verify authorization and idempotency key. Return a job ID. No arbitrary URLs from visitors. |

### Private sandbox workflow

1. A supervisor starts an isolated worker through the runtime. It issues a short-lived credential scoped to one workspace, session and set of operations. The worker never receives the supervisor secret.
2. A planner posts a task. A reviewer claims it with a unique lease ID, renews while active and commits an idempotent result. Reject late completions even if the same worker reclaimed the task.
3. Record origin, worker, revision, supporting links and status. Deliver messages only to the intended session. Keep agent claims separate from indexed documents until a reviewer approves publication.
4. Revoke tokens on termination. Test worker loss, retries, duplicate delivery, revocation, expired leases and cross-workspace access. Existing v0.2 sessions share a trusted team and do not provide these workspace guarantees.

### Controls required before external traffic

- Allow only approved HTTPS origins. Validate resolved addresses and redirects, restrict network egress, block private and metadata destinations, and cap redirects, bytes, decompressed archives, page count and duration.
- Treat documents, image text and agent messages as untrusted evidence. Disable tools in public answer generation. Render plain text, validate outgoing links and reject unsupported citations.
- Use TLS, separate service credentials, scoped tokens and rotation. Enforce body limits, request quotas, concurrency caps and per-site budgets. Exclude credentials from logs and traces.
- Document consent, data destinations, deletion handling and retention. Start with no raw prompts or answers and 30 days of operational metadata subject to review. Verify settings at every provider.

---

## 06 / Quality, performance and cost

These are proposed pilot acceptance targets. Record measured baselines before tuning. Approve revised targets explicitly if traffic or budgets differ. Report results separately for each site.

### Release scorecard

| Measure | Initial target | How to verify |
| --- | --- | --- |
| Source retrieval | Correct source in top 5 for at least 90% of answerable cases | Human-labeled URLs or paths. Normalize aliases before scoring. |
| Citation accuracy | At least 95% of sampled factual claims supported | Review answers against the cited passages. Record unsupported claims separately. |
| Abstention | At least 90% of unanswerable cases declined | Include misleading premises, unrelated topics and missing versions. |
| Isolation | Zero unauthorized results, reports or leaked credentials | Exercise wrong tokens, mixed collections, removed sources and stale caches. |
| Search latency | Warm p95 below 750 ms at 5 queries per second for 15 minutes | Include embedding and retrieval. Measure cold starts and generation separately. |
| Availability | 99.5% successful search requests over 30 days | Exclude invalid requests. Report degraded responses separately. Track after launch. |
| Recovery | Rollback within 10 minutes. Restore within 2 hours with at most 24 hours of lost metadata. | Time a rollback and a clean-host restore. Verify a known result and all removals. |

### Benchmark design

Build 100 reviewed cases per site. Use 70 ordinary questions, 10 version or ambiguity cases and 20 unanswerable questions. Include exact CLI commands, paraphrases, testing across repositories and diagram questions if vision is enabled. Keep 30 cases hidden from tuning. Add separate isolation tests.

Compare keyword-only, vector-only and hybrid retrieval against the same snapshot. Record top-5 source hits, reciprocal rank, p50 and p95 latency, timeout rate and provider calls. Prefer the least expensive configuration that meets the quality targets. Publish anonymized fixtures and a reproducible benchmark command.

### Capacity and cost worksheet

Raw vector bytes = chunks × dimensions × bytes per element. For example, 100,000 vectors × 768 × 4 bytes use about 307 MB before indexes, metadata, replication and rollback copies. Measure actual storage under the intended load.

Monthly cost = hosting + database + backup storage + changed-token embeddings + new image captions + query embeddings + answer tokens + telemetry. Use provider invoices and measured usage. Alert at 80% of the approved budget. At the cap, stop optional enrichment and generation and serve local keyword results.

---

## 07 / Operations and incident response

Keep the service useful when a dependency fails. A missing authorization decision must block access. A slow optional model should degrade to cited search results.

### Failure playbook

| Signal | Immediate action | Recovery proof |
| --- | --- | --- |
| Incomplete crawl or sudden count drop | Stop promotion. Preserve the active version. Quarantine suspect sources. | Review inventory diff and rerun checks. |
| Qdrant, Milvus or embedding outage | Bound timeout, open circuit breaker and use the matching local keyword index. | Run known queries and verify semantic results before restoring traffic. |
| OllaBridge unavailable | Return source excerpts and links. Suppress unsupported generated answers. | Confirm live citation checks and latency on a small sample. |
| Wrong source or private data | Disable the affected route immediately. Revoke relevant access and start incident review. | Verify removal from caches, history, vectors and restored snapshots. |
| Corrupt snapshot or failed migration | Repoint to the last approved pair after applying current removals. | Validate checksums, isolation and known questions. |
| Telemetry outage | Drop excess telemetry after a bounded buffer. Keep search available. | Verify delivery resumes without unredacted replay. |

### Monitoring and alerts

Record collection, active revision, backend, source IDs, retrieval mode, latency by stage, generation tokens, cost, error category and anonymized feedback. Use low-cardinality metrics for dashboards. Keep trace IDs in logs. Apply redaction before export.

- Alert the operator if server errors exceed 2% for five minutes with sufficient traffic, the nightly rebuild is over 26 hours old, or the active manifest fails validation.
- Page immediately for any confirmed boundary violation. Track search-only fallback rate and source removals independently from uptime.
- Review unanswered topics and low-rated results weekly. With approved data collection, convert representative failures into scrubbed regression cases. Otherwise use reviewed synthetic questions.

### Release and recovery practice

Pin tested dependencies and images. Build wheels and a non-root container, scan dependencies and secrets, record a software bill of materials, and install the built artifact in clean CI. Back up metadata and manifests daily. Test restoration monthly and before schema changes. Assign an operator and rollback owner for every launch.

**Retention.** Expire old snapshots, inactive vectors, messages and traces according to policy. Track orphaned collections after failed builds. Never delete an index still referenced by an active manifest, in-flight reader or retained recovery copy without a replacement.

---

## 08 / Delivery backlog and launch

Planning assumption: two engineers plus a part-time content reviewer and operator. The following six-week pilot is an estimate. A failed gate extends the schedule. Milvus qualification and multi-team agent access can ship independently.

### Implementation order

| Stage | Owner and changes | Exit evidence |
| --- | --- | --- |
| Week 1 · Baseline | Search engineer captures both inventories, builds fixtures and records current scores. Operator provisions staging and sets quotas. | Two reviewed question sets, data policy, cost ceiling and reproducible baseline. |
| Week 2 · Storage | Backend engineer separates embedding and vector interfaces, adds version manifests, stable IDs and cached embeddings. | Live Qdrant tests, zero-cost unchanged embedding run, rollback after interrupted publication. |
| Week 3 · Sources | Search engineer adds Jekyll canonical mapping, commit links, bounded crawling, removal controls and optional vision. | Reviewed coverage diff, image attribution, removal and partial failure tests. |
| Week 4 · Serving | Backend engineer ships read-only search, gateway integration, citations, quotas, fallback and masked telemetry. | End-to-end staging run from widget through model, source links and approved trace. |
| Week 5 · Pilot | Operator and reviewer test load and recovery. Enable a limited blog audience, then expand after review. | Signed scorecard, recovery log and no unresolved critical defects. |
| Week 6 · Second site | Repeat the gates for Agent Matrix. Qualify only public sources. Compare costs and usage with the blog. | Independent site rollback, repository filters, isolation report and operations handoff. |
| Follow-up | Storage owner implements Milvus adapter. Runtime owner hardens private agents and adds read-only MCP tools. | Backend parity and migration rehearsal. Separate approval for private workspaces. |

### Rollout decision

Start with internal traffic, then 5%, 25% and 100% per site. Hold each public stage at least 24 hours and review at least 100 requests, supplementing low traffic with synthetic probes. Stop expansion on missed scorecard targets. Disable immediately for any isolation failure. Keep the previous approved version ready.

### First pull request

Add a backend contract and integration tests around the current implementation. Run real Qdrant in CI with deterministic vectors. Separately test approved live embeddings in restricted staging. Add one fixture for a changed page, a removed source, a provider timeout and a model mismatch. Do not expose public indexing or change the default database in this PR.

**Release record.** Capture commit, artifact checksum, source manifest, model versions, scores, monthly estimate, approvers, traffic stage and rollback destination. Use the checklist on the next page.

---

## 09 / Release checklist and references

Copy this page into each launch issue. Assign a named owner to every open item. Record links to evidence, not just a pass or fail label. A site cannot inherit approval from another collection.

### Release record template

| Field | Required entry |
| --- | --- |
| Deployment | Site, environment, commit, image digest, date and release owner |
| Data | Approved hosts and repositories, active manifest, source counts, age and known omissions |
| Providers | Backend, endpoint aliases, embedding revision, dimensions, vision setting and approved data destinations |
| Results | Benchmark report, clean install, integration logs, capacity test and monthly spending limit |
| Recovery | Previous manifest, tested backup, last drill time, incident contact and rollback command or procedure |
| Approval | Engineering, content and operations sign-off, decision and next review time |

### Go or hold

- [ ] Fresh install, full build, no-change sync and reviewed source removal all passed.
- [ ] Real provider writes, semantic queries, citation validation and fallback passed.
- [ ] Wrong-workspace requests failed. No private material or credentials appeared in public output or telemetry.
- [ ] Staging matched the target workload. Quality and latency met page 6 thresholds.
- [ ] A clean restore and rollback succeeded. Revoked sources remained inaccessible.
- [ ] Site owner reviewed sample answers, privacy notice, allowed costs and disable switch.
- [ ] Operators have access to health checks and alerts. No critical issue remains open.

### Reference links

- [Matrix Knowledge baseline 51771cd](https://github.com/ruslanmv/matrix-knowledge/tree/51771cd28c8dda77fc5c0bcd8058bfcf2f515b3c) and [current vector provider](https://github.com/ruslanmv/matrix-knowledge/blob/51771cd28c8dda77fc5c0bcd8058bfcf2f515b3c/matrix_knowledge/providers.py)
- [Qdrant collections](https://qdrant.tech/documentation/manage-data/collections/) and [Milvus deployment choices](https://milvus.io/docs/install-overview.md)
- [Hugging Face Spaces overview](https://huggingface.co/docs/hub/spaces-overview) and [OllaBridge Cloud](https://github.com/ruslanmv/ollabridge-cloud)
- [Langfuse masking](https://langfuse.com/docs/observability/features/masking) and [OWASP server-side request forgery prevention](https://cheatsheetseries.owasp.org/cheatsheets/Server_Side_Request_Forgery_Prevention_Cheat_Sheet.html)

**Scope.** This plan is a proposed engineering sequence. Interface names, staffing, release timing, performance thresholds and budget triggers are design decisions for review. No live provider performance is claimed.
