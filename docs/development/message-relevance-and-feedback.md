# Message relevance and contextual feedback

R&D implementation, 2026-09-10. Architecture authority is [ADR-012](../adr/decisions/relevance/ADR-012-federated-relevance-spatial-projections-and-indexing.md).
This guide describes the current implementation and testing workflow;
it is not release qualification.

## What the Shell shows

Related-message particles consider every retained, eligible text message in the
open conversation, including a newly submitted prompt. Candidates come from
other active conversations. Archived and deleted conversations are excluded.
There is no English stop-word list, message-length importance factor, recent
conversation cutoff, or lexical fallback in the active message route.

The Core Conversations plugin declares the immutable `message.text` facet.
The selected relevance provider owns embeddings, retrieval and ranking. The
default local vector provider stores one compatible vector per message in its
private, rebuildable database and reuses those vectors for focus queries.
Memory's recall index remains a separate projection.

For a small corpus the provider performs an exact scan. Larger corpora use HNSW
to nominate candidates for each focus message, union those nominations, and
calculate each candidate's maximum exact float32 cosine against the whole
focus. The winning focus message supplies the particle's anchor. HNSW is
approximate: the complete operation is not an exact all-pairs O(log N) search.
Its cost includes every focus query and exact reranking of the nomination pool.

The provider currently uses exact scan through 4,096 source items and HNSW above
that, up to 1,000,000 items. It nominates up to 512 eligible candidates per focus
vector. All focus messages participate; the final presentation holds up to 256
results with pages of up to 24. Those presentation limits do not cap the corpus
before ranking. Each text item must fit the current 32,768-character transport
bound and the selected embedding model's input limit. Oversized or unavailable
material makes indexing unavailable; it is not silently truncated or scored as
unimportant. Image-only semantic retrieval is outside this text facet.

## Feedback

Message and record particles offer thumbs up/down in the reader and inspector.
Choose **Slight**, **Normal**, or **Strong**, or **Clear** an assessment. Clicking
again replaces that actor's assessment for this context, target and kind;
clicks do not accumulate votes. Changes remain local and survive refreshes.

For message relevance the provider calculates:

```text
base_score = maximum cosine over the current conversation's focus vectors
sigma = population standard deviation of the neutral candidate scores
priority = base_score + direction * strength * sigma / 2

direction = -1 or +1
strength = 1 (Slight), 2 (Normal), or 3 (Strong)
```

Sigma is calculated before feedback and presentation pagination, from the
complete neutral nomination pool. Eligible positively assessed targets can be
added back to that pool for ranking; those added targets do not change sigma.
With zero variance, assessments resolve tied priorities. Similarity and
adjusted priority remain separate. An assessment never restores an archived,
deleted, unauthorized or outdated target.

Core stores generic assessment branes and append-only events with a rebuildable
current view. Identity includes actor, context authority/brane, target
authority/brane and kind. Facts retain observed versions, direction, ordinal
strength, timestamp and revision. Writes use command identities and revision
checks; stale updates fail without another event. The SDK leaf is
`branespace.plugin_api.contracts.feedback.assessments_v1`. Relevance providers
read a scoped snapshot through their invocation context and choose their own
interpretation. No kernel scoring formula or shared plugin table is involved.

## Setup and a short test

Fresh onboarding activates the inert Core Conversations source and the Local
Vector Relevance provider, initializing its settings from the selected embedding
target. Changing a provider's existing settings remains an explicit user choice.
In System's relevance permissions, authorize the exact message query route and
**Host-managed semantic indexing** scope. The vector provider also needs the
corresponding model embedding authority. A saved credential alone grants none
of these permissions. Cloud embedding sends the selected message text to that
configured provider under those grants; a local model keeps that work local.

1. Keep two active conversations with related material. Open one and inspect its
   related messages, including matches to its oldest topic.
2. Submit a new prompt. Indexing and the neighborhood refresh run in the
   background; pending indexing is retried without blocking the prompt.
3. Assess a particle, change its strength, refresh, and clear the assessment.
4. Archive its source conversation. Its particles disappear. Restoring that
   conversation lets current indexing make them eligible again.

Focus, source, feedback, provider generation and authority changes invalidate
old cursor pages. Stale responses cannot replace the current neighborhood.
Compatible HNSW generations copy and update the cached index. Periodic bounded
provider storage consolidation preserves vector bytes and tombstone watermarks
without model calls. Interrupted model-free seed copying may be abandoned;
uncertain dispatched embedding effects retain the existing recovery quarantine.

## R&D verification on 2026-09-10

The development Shell indexed all 88 eligible messages. A real card's thumbs-down
changed its order, Strong persisted across reload, thumbs-up promoted it, and Clear
restored neutral feedback. The temporary assessment was cleared. Saved assessments
now load when cards appear, without requiring hover. The development database was
backed up before migration and activation.

Focused commands used from the Core repository:

```sh
.venv/bin/python -m unittest tests.unit.app.services.relevance.test_source_coordinates tests.unit.app.services.relevance.test_preparation tests.integration.relevance.test_message_relevance_workflow tests.integration.relevance.test_message_relevance_source tests.integration.relevance.test_contextual_feedback
.venv/bin/python -m unittest tests.unit.app.services.relevance.test_preparation
.venv/bin/python -m unittest tests.architecture.repository.test_project_metadata tests.architecture.repository.test_accepted_contextual_feedback_adr tests.architecture.repository.test_accepted_semantic_snapshot_adr
.venv/bin/python tools/architecture_guard.py --check
```

The first Core run exposed a stale test mock after canonical validation moved to
its source adapter. Its patch target was corrected and preparation was rerun.
The 43 ADR checks and architecture policy passed; existing reviewed architecture
warnings remain. Ruff lint/format checks and `git diff --check` passed.

From `shell/web`, these passed (32 focused interaction tests plus TypeScript):

```sh
npm exec -- vitest run --environment jsdom src/modules/spatial/feedbackControls.interaction.test.ts src/modules/spatial/domainRecordSpatial.integration.test.ts src/bridge/relevanceSemanticRecordClient.test.ts
npm run typecheck
```

From the Local Vector plugin repository, 20 ranking, query, cache-generation,
70-generation storage/recovery and registration tests passed:

```sh
PYTHONPATH=tests /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest tests.test_conversation_ranking tests.test_conversation_query tests.test_accelerator_generations tests.test_generation_compaction tests.test_contract_and_registration
```

Fresh CLI and HTTP onboarding also passed. The docs application's
`../../node_modules/.bin/tsc --noEmit -p tsconfig.app.json` passed. These checks
establish focused R&D behavior, not release qualification or million-item performance.
