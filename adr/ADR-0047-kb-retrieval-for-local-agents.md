# ADR-0047: Retrieval over the machine knowledge base for local agents

- **Status:** Proposed
- **Date:** 2026-12-20
- **Deciders:** Rui Silva (`9dot5`)
- **Review by:** 2027-03-20
- **Related:** ADR-0008, ADR-0025, ADR-0029, ADR-0042, ADR-0043, ADR-0045, [roadmap/PHASE_05_RAG.md](../roadmap/PHASE_05_RAG.md)

## Context

- On 2026-12-20 a Markdown knowledge base (KB) was built on PC Alentejo (`host-ops-01`) from about 400 of the owner's
  `.md` files: an index (`INDEX.md`), 32 atomic notes with frontmatter (`id`, `tags`, `updated`, `related`, `summary`),
  a generated catalogue of the source files and a generated inventory of the git repositories. It lives in the user
  profile and is **not in git**.
- The owner asked for the agents on this host to use it, possibly with RAG. The local agents are the OpenCode runners of
  the agent queue (ADR-0043), which reach models only through aigw (ADR-0045). Claude Code reads files directly; Devin
  is not in use under ADR-0011.
- aigw already serves an embedding alias, `embed` (`nomic-embed-text`, 768 dimensions), on the local GPU, and the chat
  aliases `chat` and `reason` (`qwen3:8b`, 16k context).
- ADR-0008 makes Markdown in git the canonical store and defers retrieval to phase 05. Phase 05 allows ingestion from git
  only, excludes restricted documents and requires citations and an evaluation set.
- Some files on the host hold personal data or credentials. They must never reach an index.

## Decision

We will:

1. **Put the KB in git first**: a private repository `9dot5/knowledge-base`. Before the initial commit and every
   subsequent KB commit, apply decision 7's deny-list to full source files and require a passing full-file secret scan.
   Excluded files and files with findings must not be committed; scan failure blocks the commit. Retrieval indexes that
   repository and an allow-list of other repositories' `docs/` and `README.md` files, never the whole disk
   (phase 05: git only).
2. **Chunk by section**: one chunk per `##` section of a note, carrying the note `id`, path, heading and the git
   revision, so every answer can cite `id`, path and revision.
3. **Store chunks in PostgreSQL with pgvector** in a Podman container on this host: one table with the text, a
   `tsvector` and a `vector(768)`; search combines keyword and vector scores. No separate vector database.
4. **Embed only through aigw**, with a consumer key of its own and local aliases only (`embed`; no cloud alias, because
   cloud providers may keep the content). After commits to every indexed repository, reconcile the index against the
   eligible source at that revision: remove deleted or newly excluded documents and chunks, and update source metadata
   and revisions even when text is unchanged. Generate embeddings only for new or changed chunk text. Apply the same
   reconciliation when eligibility rules or the repository allow-list change. Before serving results, verify the indexed
   revision and eligibility rules are current; until reconciliation succeeds or if currency cannot be verified, do not
   serve results from the affected repository.
5. **Serve retrieval as a read-only MCP server** with three tools, `kb_search`, `kb_read_note` and `kb_related`, for
   approved Claude Code and OpenCode clients. Devin requires a separate recorded decision before it can be enabled.
   The server has no write tools and is separate from the operational MCP of ADR-0029. Each client authenticates with
   its own expiring token scoped to its identity, permitted tools, repositories and data classifications; deny calls
   outside that scope and test denied access for each boundary. Log each call with the caller identity and arguments,
   redacting secrets and retrieved content. Deny unauthenticated calls. Host clients connect locally; OpenCode pods
   reach the host-loopback server through an authenticated, encrypted tunnel scoped to that service, not pod localhost.
   The tunnel must authenticate both ends and restrict access to authorised runner identities.
6. **Improve the agents without training models**: their instructions say to read `INDEX.md` or call `kb_search`
   before acting; at most five chunks enter a prompt; a fixed set of about 30 real questions with expected notes is
   scored before and after every change. Before enabling any client, ensure its inference and data handling keep Internal
   KB content local, including direct reads, prompts, tool results and logs. Aigw consumers handling Internal data or above
   receive only local aliases, with no cloud fallback (ADR-0045 decision 4). Do not enable a client using hosted
   processing for this content; any hosted processing needs a recorded data-handling decision under ADR-0007 and
   `docs/standards.md`, consistent with ADR-0045. Direct file reads, including `INDEX.md`, must use an authorised,
   current view filtered by decision 7, not unrestricted repository access; deny access if eligibility or currency
   cannot be verified. `bge-m3` is tried only if Portuguese questions score badly.
7. **Exclude by rule**: files matching a deny-list (credential and personal-document patterns, `.env`, notes tagged
   `personal`) are never chunked. Before chunking, validate each document's owner, status, review date and access
   classification; missing or invalid metadata excludes it until corrected. Restricted documents are not indexed for
   general agents, and superseded or deprecated documents are excluded by default (ADR-0008). A secret scanner runs
   over the chunks before they are stored; findings or scan failure prevent storage.

## Options considered

ROI scores are estimates.

| Option | Benefits | Costs and risks | ROI score |
|---|---|---|---|
| A (chosen): KB in git, pgvector, aigw `embed`, read-only MCP | Meets ADR-0008 and phase 05; one database the homelab already knows; every agent gets the same answers with citations | One more container and index job; MCP server to maintain | 4 (estimate) |
| B: Index-only navigation (agents read `INDEX.md`, no embeddings) | Nothing to run; works today | Depends on each agent reading the index; no search across 400 files; no evaluation | 3 (estimate) |
| C: Dedicated vector database (Qdrant or Chroma) | Purpose-built search | Second data store to secure and back up; no keyword search without extra work | 2 (estimate) |
| D: Fine-tune a local model on the notes | No retrieval step | Goes stale on every edit; no citations; GPU time; leaks content into weights | 1 (estimate) |

## Consequences

- Positive:
  - The KB gains history and review, as ADR-0008 requires.
  - Local agents answer with the owner's own context and cite where it came from.
- Negative, and how each is mitigated:
  - **Prompt injection through retrieved text** (OWASP LLM01): chunks are passed as quoted data, the MCP server has no
    write tools, and the phase 05 injection tests run before the server is offered to the runners.
  - **The GPU is shared** with chat models and other jobs: embedding runs only on changed chunks and one job at a time.
  - **A stale index gives wrong answers**: each chunk carries its revision; the index job reports the revision it
    reached.
- Follow-up tasks (no Jira keys yet):
  - Create `9dot5/knowledge-base` (private) and push the KB.
  - Write the deny-list and the evaluation questions with the owner.
  - Prototype decisions 2 to 4, then decision 5.

## Security and compliance notes

- Data classes: internal engineering notes. Personal and credential material is excluded by decision 7.
- Trust boundaries: the index and the MCP server listen on host loopback only; the authenticated tunnel provides
  scoped pod access. MCP caller tokens are separate from aigw's per-app keys (ADR-0045).
- The public repository holds this ADR only; the KB repository is private (ADR-0025 rule 5).
