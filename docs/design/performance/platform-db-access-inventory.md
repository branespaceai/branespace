# Platform database access inventory and migration scope

Date: 2026-10-31. Status: **Owner-approved implementation scope; source-based inventory.**
This inventory records the planning evidence. Subsequent implementation and new
measurements are tracked in the [execution ledger](platform-db-execution.md).
Mode: R&D, not release qualification.
This supports the [operation-owned access plan](oauth-operation-db-plan.md), not
an independent architecture decision or a claim of platform completion.

**2026-11-04 status:** this remains the broad closure inventory, not a list of
completed optimizations. The [consolidated standing](storage-performance-results-2026-10-31.md)
separates fresh Memory/OAuth measurements and verified regression repairs from
historical results and unmeasured workflows. Shared adapter conformance does not
automatically establish each consumer's operation, statement or latency budget.

## Architectural conclusion

Implement the shared storage correction once across SQLite, PostgreSQL, MySQL,
Oracle and SQL Server. Integrate it at existing operation owners, rather than
redesigning every route, command or plugin. Several user scenarios share an owner.

One selected runtime and pooled connections are already widespread. The remaining
work has three distinct shapes:

1. **Repeated phases:** helpers reacquire overlapping facts in separate snapshots.
   An operation owner supplies complete facts within each real authority boundary.
2. **Repeated item reads:** one correct snapshot still loops through individual
   record, graph, grant or schedule getters. Acquire bounded sets, then validate
   locally. Pooling and phase consolidation alone cannot fix this.
3. **Repeated writes:** a durable command persists intermediate projection states
   and graph/event rows individually. Coalesce final projection deltas and use
   native set writes while preserving canonical order and meaningful commits.

Shared admission, currentness and session-setting work helps all participating
owners. It does not automatically convert their getters into sets, eliminate
their phases or authorize removal of an effect boundary. No blanket query cache,
universal authority flag, new kernel service or cross-plugin transaction is proposed.

## Classification and evidence rules

The inventory uses these assessments; a family can contain more than one:

- **Shared benefit:** its existing selected-owner path receives infrastructure
  improvements without redesigning feature behavior. Savings still need measurement.
- **Integration:** a concrete owner must pass facts, consolidate an acquisition,
  batch a collection or implement a fixed command.
- **Preserve:** a bounded component or lifetime mechanism already exists. Keep its
  regression evidence; this does not certify the whole workflow's call count.
- **Measure:** the source establishes ownership, but does not justify a specific
  additional rewrite or numerical budget yet.
- **Separate owner:** external authority, operator maintenance or provider-owned
  work has its own custody. Only its actual selected-store access receives the
  shared benefit. Independent ownership does not necessarily mean a separate DB.
- **Deferred/inert:** no live database operation exists to optimize.

Source call sites are not executed SQL counts. Tests cited below were inspected,
not run for this inventory. Historical results retain their original source and
meter limits. None of the families is classified as wholly efficient merely
because it uses one owner, one repository call or one snapshot.

## Shared infrastructure: implement once

| Mechanism | Existing seam | Required correction and limit |
| --- | --- | --- |
| Selected runtime and transports | [server composition](../../../branespace/app/server/application/main.py), [CLI lifetime](../../../branespace/app/cli/storage/lifetime.py), [connection owner](../../../branespace/data_layer/common/transactions/connections/__init__.py) | Preserve one selected owner, bounded leases and host-owned closure. Centralize admitted session settings. Nested services borrow their supplied owner; only a genuine top-level entry may select/create its own. Independent confirmation capacity remains. |
| Structural admission | [schema current](../../../branespace/data_layer/common/transactions/schema_current/__init__.py), [maintenance](../../../branespace/data_layer/common/transactions/schema_current/maintenance.py) | Audit at admission/change, validate a protected current generation at ordinary boundaries. Prove every supported structural mutation participates; preserve scoped online vector preparation and special maintenance custody. |
| Detached facts and invalidation | [selected fact retention](../../../branespace/data_layer/common/transactions/fact_retention/__init__.py), [transaction observations](../../../branespace/data_layer/common/transactions/observations/__init__.py), [fact readers](../../../branespace/data_layer/common/transactions/fact_readers/__init__.py) | Extend existing typed mechanisms only for concrete consumers. Complete committed-change evidence is separate from rollback-sensitive native witnesses. Raw facts can be reused; authority cannot. Bound memory and reject incomplete evidence. |
| Fixed acquisitions | [phase owner](../../../branespace/data_layer/common/transactions/phase/__init__.py), [projection current acquisition](../../../branespace/data_layer/common/relevance/current/phase.py) | Provide owner-specific complete facts through neutral ports. Closed callback-free acquisition can avoid redundant generic bracketing only with its visibility/custody proof. Generic callback-bearing phases remain distinct. |
| Atomic set commands | [event commands](../../../branespace/data_layer/common/transactions/canonical_commands/event_commands.py), [brane/relation service](../../../branespace/kernel/services/branes/service.py) | Preserve existing logical commands and canonical rows; native adapters own set SQL, sequence/CAS and final projection persistence. Do not introduce one generic command that bundles unrelated owners or effects. |

The selected-fact owner currently admits specific identity, settings and grant
types; it is not an arbitrary universal cache. The proposed wider operation facts
belong to their consuming owner and exact contract. A second consumer can share a
mechanism without sharing another owner's authority or mutable state.

## Operation-family inventory

### Surfaces, inspection and configuration

| Family | Assessment and migration unit | Source evidence / retained boundary |
| --- | --- | --- |
| Server and CLI composition | **Shared benefit + preserve.** Keep selected ownership; measure startup separately. No second server-wide cache. | Server selects at [main.py:268](../../../branespace/app/server/application/main.py#L268) and closes after consumers at line 622. [CLI lifetime:11](../../../branespace/app/cli/storage/lifetime.py#L11) distinguishes owned and borrowed selection. |
| Shell bootstrap, reload, browser binding | **Shared benefit + measure.** Browser-binding operation is separate from OAuth resource authorization. Consolidate only after tracing its actual signature/currentness stages. | [Shell renewal:274](../../../shell/web/src/bootstrap/trustedShellBootstrap.ts#L274), [binding coordinator:383](../../../branespace/app/services/governance/local_access/browser_bindings/coordinator.py#L383). Retain proof of possession, current binding and presenter identity. |
| Shell polling, streams and background work | **Measure.** Attribute route and worker contributions; shared DB changes do not reduce request frequency. Do not merge independent authority because one UI displays it. | [visible operational polling:208](../../../shell/web/src/host/operational/OperationalStatus.tsx#L208), [lifespan workers:215](../../../branespace/app/server/application/lifespan.py#L215). OAuth setup, Memory rebuilding and managed queue have conditional polls. Frontend timers are not SQL counts. |
| Substrate lists, statistics, notifications, status | **Shared benefit + preserve + measure.** Existing bounded read/projection owners are the migration seam, not individual endpoints. Recovery remains a separate command. | [brane page:22](../../../branespace/app/services/substrate_inspection/branes/queries.py#L22), [background-work snapshot:30](../../../branespace/app/services/substrate_inspection/work/queries.py#L30), [notification storage](../../../branespace/app/services/governance/notifications/storage.py), [status storage](../../../branespace/app/services/operational_failures/storage.py). Preserve pagination, current history, owner evidence and provider-independent recovery. |
| Onboarding status and readiness | **Integration.** Compose plugin, connection, preset and currentness facts in one operation observation, then compute readiness locally. Apply still revalidates. | [queries.py:92–166](../../../branespace/app/services/onboarding/queries.py#L92) shares a provider but calls multiple independently opening query services. This is a concrete non-OAuth proof of operation-owned reads. |
| Activated catalogs, runtime loading and view/schema catalogs | **Shared benefit + preserve + integration.** Supply one catalog/configuration observation to nested consumers; batch exact schema-preparation checks where measured. | [loading/storage.py:16](../../../branespace/app/services/extensions/runtime/loading/storage.py#L16) and [activated contracts:112](../../../branespace/app/services/extensions/management/activated_contracts/queries.py#L112) accept current-session facts. [activation facts:173](../../../branespace/data_layer/sqlite/extensions/plugins/store.py#L173) already use a set query. Preserve artifact/generation and native preparation evidence. |
| Settings save, plugin lifecycle and registry acquisition | **Shared benefit + integration where measured; primitive settings measured/preserved.** Local-schema HTTP save uses 41 first / 38 warm Python executions (16 SELECTs), with one commit; warm inspect uses 9 / 4. Separate configuration observation, metadata/network boundary and fresh fixed writer; lifecycle schema preparation remains maintenance-owned. Model-selector and authority-transition settings remain distinct measurement scopes. | [settings command:314](../../../branespace/app/services/extensions/management/settings/commands.py#L314), [selected activation:60](../../../branespace/app/services/extensions/management/lifecycle/selected_activation.py#L60), [registry storage](../../../branespace/app/services/extensions/registry_sources/storage.py). Keep stale-CAS rejection, schema/activation recheck after metadata, exact receipts and unknown outcomes. |
| Permissions, connections, secret bindings and non-refresh OAuth lifecycle | **Shared benefit + integration/measure by owner.** Reuse exact identity, connection and grant facts; retain grant/revoke and sign-in/disconnect state machines. Refresh optimization alone does not cover these operations. | [permission storage](../../../branespace/app/services/governance/permissions/storage.py), [connection storage](../../../branespace/app/services/governance/connections/lifecycle/storage.py), [OAuth ceremony phase](../../../branespace/app/services/governance/authorizations/ceremony/phase.py), [disconnect](../../../branespace/app/services/governance/authorizations/lifecycle/disconnect.py). Secrets remain in independent vault custody; no lease crosses vault/network work. |
| Managed-server identity/resource admission | **Shared benefit + integration/measure.** The server's current membership, canonical identity evidence, history and private ownership belong to its existing admission owner, separately from the remote client's custody. | [human admission:13](../../../branespace/app/services/governance/managed_access/admission.py#L13), [managed Run command:379](../../../branespace/app/services/agents/runs/managed/application.py#L379). External authentication finishes before the writer; current namespace, expiry/cutover, membership and resource checks remain inside it. A cached login, token or profile is not later authority. Measure metadata/pending-input and Run admissions separately from the issuer and client. |
| Remote-channel receive, control/approval and send | **Integration/measure at the channel owner.** Consolidate same-boundary route/runtime/connection facts while keeping durable intent, provider dispatch and settlement separate. | [selected channel scope:75](../../../branespace/app/services/governance/remote_channels/queries.py#L75), [route recheck:637](../../../branespace/app/services/governance/remote_channels/commands.py#L637), [send:715](../../../branespace/app/services/governance/remote_channels/commands.py#L715). Preserve route/generation, inbound deduplication, presenter/approval authority and uncertain-send no-replay. One inbound plus duplicate, control/approval, outbound and idle readiness are distinct measurements. |

### Agent, model and tool operations

| Family | Assessment and migration unit | Source evidence / retained boundary |
| --- | --- | --- |
| Conversations, intake, queue and session presentation | **Shared benefit + preserve + integrate remaining composites.** Existing session owner and batched list are the seam. | [personal storage:205](../../../branespace/app/services/agents/sessions/personal/storage.py#L205), [pending snapshot:100](../../../branespace/app/services/agents/sessions/inputs/service.py#L100), [batched summaries:85](../../../branespace/app/services/agents/sessions/projections/queries.py#L85). Preserve private scope, queue reconciliation, bounded history and independently current disclosure. |
| Agent Run, sequential round, function-tool round, cancellation | **Integration.** Extend existing Run storage and currentness coordinator; supply complete facts to nested phase consumers. Terminal readback candidate retains writer exclusion and forbids all mutations through its original native witness: complete owner 108→76 execute, actual model turn 1,676→1,644; SQL Server gate pending after the other four adapters passed. A separate fixed six-write terminal command candidate reduces commit 120→85 and the same turn 1,644→1,609, preserving writes, commits, callbacks and independent readback; its native gates remain pending. | [RunStorage:78](../../../branespace/app/services/agents/runs/function_tools/execution/persistence.py#L78), [currentness:249](../../../branespace/app/services/agents/runs/function_tools/execution/currentness.py#L249), [phase-or-new-snapshot helper:51](../../../branespace/app/services/agents/runs/sequential/execution/currentness/durable.py#L51). Preserve parent/child/delegation authority, cancellation and durable terminal outcomes. |
| Direct/bound inference | **Integration + measure.** One inference owner acquires exact selected model, context/parent and grant facts at each real boundary. | [bound invocation:377](../../../branespace/app/services/models/inference/bound_invocations.py#L377) reacquires around preparation, durable start and dispatch; grant composition also occurs at line 776. No model/compaction/metadata callback under a retained host transaction. Model egress and result release remain independently gated. |
| Context assembly, summary reuse and compaction | **Integration + preserve exact reuse semantics.** The existing context owner/cache/journal is a separate migration unit. Combine selection/settings/grants within a boundary; measure candidate-history traversal and batch source/graph integrity in bounded chunks. | [cache candidates:21](../../../branespace/app/services/models/context/cache.py#L21), [generation readback:165](../../../branespace/app/services/models/context/readback.py#L165), [compactor facts:193](../../../branespace/app/services/models/context/provider.py#L193). Reused summaries still validate original coverage/deletion and private ownership; avoid materializing all original bodies together. Measure cold assembly, exact reuse/miss and actual compaction with increasing sources/prior candidates. Keep durable summary publication, exact Profile/compactor grants and model dispatch separate. |
| Profile preparation, saved MCP catalog, typed/MCP invocation | **Preserve + integration.** Keep the existing preparation index; integrate tool journal with Run facts. OAuth improvements compose underneath, without replacing Agent/tool authority. | [preparation index:87](../../../branespace/app/services/agents/tools/preparation/index.py#L87), [journal operations:174](../../../branespace/app/services/agents/tools/execution/operations.py#L174). Separate saved-catalog hydration from external discovery, dispatch, committed readback and disclosure. |
| Native Web/image and computer execution | **Integration; metadata measured/preserved.** Reuse existing native-tool and computer owners. Actual SQLite metadata HTTP uses 9/17/19 Python executions for absent/unresolved/terminal state, including 4/12/14 SELECTs; this bounded read needs no broad rewrite. Execution/confirmation costs remain separate. | [native grant facts:513](../../../branespace/app/services/agents/tools/native/bound_invocations.py#L513), [computer T1 confirmation:703](../../../branespace/app/services/computer_executions/persistence/operations.py#L703) reads six receipt components inside an independent writer. Preserve confirmation; changing it to a read requires proof. Physical reservations, T1/T2, quarantine and uncertain effects remain. See the execution ledger's computer metadata evidence and fixture limits. |
| Routing and scheduling | **Integration with separate owners.** Routing uses its attempt facts; scheduler presentation needs bounded definition/ownership sets. Idle tick, reservation and actual dispatch are separate scenarios. | [routing checks:39](../../../branespace/app/services/agents/routing/context.py#L39), [scheduler snapshot:31](../../../branespace/app/services/agents/scheduling/service.py#L31), [definition lookup:28](../../../branespace/app/services/agents/scheduling/storage.py#L28). Preserve destination admission, occurrence deduplication, consent and finite presentation custody. |

### Semantic data, Memory and plugin records

| Family | Assessment and migration unit | Source evidence / retained boundary |
| --- | --- | --- |
| Relevance reconciliation, planning and indexing batches | **Integration + preserve.** Consolidate host input and per-route facts at the existing maintenance/batch owner; retain the existing combined current-operation acquisition. | [reconciliation:551](../../../branespace/app/services/relevance/maintenance/runtime.py#L551), [batch storage:172](../../../branespace/app/services/relevance/persistence/projections.py#L172), [current phase](../../../branespace/data_layer/common/relevance/current/phase.py). Preserve source/model/maintenance grants, batch receipts, checkpoint, generation and promotion. |
| Relevance query, federation and semantic neighborhoods | **Integration/measure.** Consolidate each query owner's exact facts; preserve bounded pages and current disclosure across provider boundaries. | [query grant acquisition:82](../../../branespace/app/services/relevance/persistence/query_reads.py#L82), [provider query:129](../../../branespace/app/services/relevance/persistence/provider_query.py#L129), [record neighborhood:252](../../../branespace/app/services/relevance/record_neighborhoods/queries_v2.py#L252), [message neighborhood:227](../../../branespace/app/services/relevance/spatial_neighborhoods/queries_v2.py#L227). Keep cursor/revision/deadline, route and source authority; queries cannot start indexing. |
| Vector inheritance, incremental updates and serving slots | **Preserve + shared benefit.** Existing immutable base/delta and bounded serving-slot work remains. Improve surrounding observation cost, without redesigning vector storage again. | [artifact operations:43](../../../branespace/data_layer/common/relevance/vectors/artifact_operations.py#L43), [PostgreSQL slot tests](../../../tests/integration/relevance/native_vectors/test_postgresql_slots.py), [Oracle slot tests](../../../tests/integration/relevance/native_vectors/test_oracle_slots.py). Preserve exact space/generation, deletion, callback custody and online old-generation availability. Trust native ANN internals; measure Branespace's own calls/copying. |
| Memory observe/recall and private corpus callbacks | **Integration.** Use existing-session authority hooks and bulk grants; reuse corpus generation/high-water facts within the admitted callback. | [authority checks:517](../../../branespace/app/services/memory/operation_authority/authority_checks.py#L517), [corpus view:47](../../../branespace/app/services/memory/provider_databases/corpus_view.py#L47), [corpus store:57](../../../branespace/data_layer/common/memory_corpus/store.py#L57). Preserve parent/child grants, private ownership, generation pins, tombstones and disclosure. Memory uses selected storage, not an independent private SQLite file. |
| Bound embedding and Memory revectorization | **Preserve shared observation + integrate Job/batch transitions.** Improve parent-owned embedding acquisition underneath both Memory and relevance. | [embedding facts:27](../../../branespace/app/services/models/embedding/bound_storage.py#L27), [revectorization acquisition:186](../../../branespace/app/services/memory/revectorizations/execution/acquisition.py#L186), [runner:142](../../../branespace/app/services/memory/revectorizations/execution/runner.py#L142). Keep separate embedding effects, preparation authority, durable progress, restart, cancellation and cutover. |
| Core-local plugin record pages and mutations | **Set-read integration + ordinary writer reduction verified.** Page acquisition loads bounded native fields, canonical graph/events and references. Actual HTTP create/update/tombstone moves from 138/114/82 to 129/105/73 execute by removing a discarded prewrite read while preserving canonical rows/CAS. All-five command conformance passed and ordinary HTTP routing reproduces the counts; repeated writer authority getters remain open. A separate admitted-read cleanup guard has its own later proof scope. | [page loop:253](../../../branespace/app/services/extensions/domain_records/queries.py#L253), [graph validation:467](../../../branespace/app/services/extensions/domain_records/queries.py#L467), [commands:157](../../../branespace/app/services/extensions/domain_records/commands.py#L157). Preserve the extra pagination witness, historical references, full declarations and corruption detection. |
| Generic record-app facade | **Preserve + integrate through record owner.** Reuse retained source/declaration material; pass same-boundary facts into the nested record operation. No special app identity branches. | [facade:233](../../../branespace/app/services/extensions/domain_records/tool_service.py#L233), [invocation bracketing:387](../../../branespace/app/services/extensions/domain_records/tool_service.py#L387). Existing warm retention is useful but does not eliminate page-level graph retrieval. |
| External record authority, authority-local relevance and managed remote conversations | **Separate owner + host integration.** Optimize Core-side selection, current connection/grants and result admission. Attribute remote/internal DB work separately. | [external record gates:320](../../../branespace/app/services/extensions/domain_records/external_authority.py#L320), [managed remote conversation:86](../../../branespace/app/server/features/governance/local_access/conversations.py#L86), [ADR-161 ownership](../../adr/decisions/relevance/ADR-161-durable-relevance-projection-maintenance-authority-boundary.md#L68). Authority-local ownership is logical; only explicitly external storage is outside Core's DB. No Core revision attests an external source, and no hidden mirror/fallback follows. |

### Other owners and deliberate exceptions

| Family | Assessment and migration unit | Source evidence / retained boundary |
| --- | --- | --- |
| Artifact import/publication, feedback and construction | **Shared benefit + measure existing owners.** Candidate set writes belong to artifact/feedback commands; construction orchestration should not become a database service. | [artifact transaction:115](../../../branespace/app/services/artifacts/commands.py#L115), [graph publication](../../../branespace/app/services/artifacts/publication.py), [feedback command:60](../../../branespace/app/services/feedback/commands.py#L60), [construction owner:95](../../../branespace/app/services/construction_flows/coordinator.py#L95). Preserve file/DB reconciliation, private ownership, canonical graph and one-use construction custody. Artifact import deliberately writes its local object under the same writer exclusion as deletion/reference checks; moving it needs a separate lifetime proof. |
| Maintenance, bootstrap, backup/restore and native updates | **Separate operator/startup owners.** Integrate complete profile-generation invalidation and clean closure; do not delete necessary audits or bulk transfer work to improve warm metrics. | [maintenance](../../../branespace/app/runtime/storage/maintenance.py), [managed restore](../../../branespace/app/runtime/storage/managed_restore.py), [personal backup](../../../branespace/app/runtime/custody/personal_backup.py). Preserve maintenance exclusion, history anchors, unknown native outcomes and independent confirmation. Bootstrap bindings/vault/files remain infrastructure custody. |
| Inert plugin discovery and deferred plugin-local record dispatch | **Deferred/inert; no DB refactor.** Do not manufacture a storage consumer. Future implemented instance-owned records must join selected-store contracts and invalidation. | [inert source discovery](../../../branespace/app/runtime/plugins/sources.py), [record declaration:425](../../../plugins/core.domain_records/plugin.json#L425). `domain.records.plugin_local_authority.v1` declares executable dispatch/value contexts unavailable; it is not an implemented independent external database path. |

## Plugin and callback invariants

Plugin-private means logical isolation. Under Accepted
[ADR-175](../../adr/decisions/substrate/ADR-175-startup-selected-core-storage-adapters.md#L334),
instance-owned records, Memory, vectors, Jobs and receipts use the selected DB.
Their scoped contracts receive shared storage improvements without exposing SQL,
other plugins' facts, credentials, arbitrary transaction control or pool closure.
Explicit external databases retain their own contracts and currentness evidence.

Two callback cases must remain distinct:

- Arbitrary plugin/provider computation and network, model, vault or native
  preparation effects run outside the host database lease.
- Explicitly admitted synchronous **database-only** callbacks operate inside
  their scoped snapshot/transaction. Relevance's
  [query controller](../../../branespace/app/services/relevance/persistence/provider_query.py#L167)
  and Memory's [corpus controller](../../../branespace/app/services/memory/provider_databases/corpus_controller.py#L125)
  intentionally do this. Retain their native witnesses, authority bracketing,
  serving-slot custody and cleanup. They cannot automatically use OAuth's
  callback-free shortcut or keep the lease between callbacks.

File-store custody is also contract-specific: the artifact import exclusion noted
above must not be removed by applying an overbroad “no I/O in a transaction” rule.
This plan grants no new callback or filesystem privileges.

## Existing evidence to preserve, not overclaim

The [earlier results](storage-performance-results-2026-10-31.md) report:

| Component/scenario | Recorded evidence | What remains unproved |
| --- | --- | --- |
| Warm one-message indexing | Zero additional opens; three live handles; whole workflow 570 reads and 20 commits | Actual current Python executions by phase and reduced whole-workflow budget |
| Memory observe / recall | 583 / 273 reads in those recorded SQLite scenarios | Product-only driver counts; native whole-action parity |
| Intake after 1/32/512 retired owners | 5/5/5 reads | Whole turn, model/tool and disclosure costs |
| Conversation title page at 1/8/32 conversations | 12/12/12 reads | Total Shell reload, detail/history and actual driver controls |
| Idle scheduler | 10 reads, zero commits | Populated list, due occurrence dispatch and recovery |
| Saved MCP hydration variants | 12/13/12 reads; recorded portable hydration verification | Whole MCP invocation, discovery and Agent settlement |
| Projection current operation | [Test source](../../../tests/integration/relevance/performance/test_operation_current.py#L97) asserts two read trace statements including confirmation | Entire indexing pipeline cost; test was not rerun here |
| Notification page | [Test source](../../../tests/integration/substrate/status/test_notifications.py#L82) asserts three SQLite SELECTs for 50 items and bounded dismissed-history growth | End-to-end admission, polling and driver control cost |
| Warm generic record app | [Test source](../../../tests/integration/domain_records/test_domain_record_tool_service.py#L607) asserts no new connection/catalog rebuild/settings payload under unrelated app growth | Total execution count and page integrity fan-out |
| Server/CLI owner lifetime | Existing [server](../../../tests/unit/app/server/test_storage_lifecycle.py) and [CLI](../../../tests/unit/app/cli/test_storage_lifetime.py) tests assert shared ownership and closure | Whole startup/reload/command budget |

These historical “reads” and source assertions are not new Python execute
measurements. The [OAuth audit and correction](oauth-call-reduction-2026-10-31.md)
remain the exact product/fixture-separated driver reference. The earlier mixed
rehearsal covered scheduler reservation, not scheduled Run dispatch, and used
controlled model/socket/vault fixtures. No production/release conclusion follows.

## Measurement and migration sequence

1. **Confirm coverage and capture baselines before shared changes.** Use the
   existing driver-meter approach on a minimal representative from each owner
   family. Start with Shell reload/idle and CLI inspection, indexing, Memory,
   record pages, one Agent/tool turn, scheduling and OAuth. Include current
   results for simple paths so later regressions are visible. Baseline remaining
   families before modifying their owner; do not infer savings from static counts.
2. **Prove the shared primitives across all five adapters.** Retain the OAuth
   closed acquisition and multi-event reservation prototype. Add one non-OAuth
   composite observation (onboarding) and one page-wide integrity acquisition
   (records). Exercise an existing scoped Memory/relevance database callback to
   prove the shared change preserves its distinct contract. These are different
   access shapes, not four copies of an OAuth implementation.
3. **Integrate the high-cost semantic owners.** Relevance reconciliation/batches,
   query, Memory and embedding share existing mechanisms but keep their own
   authority/effect schedules. Preserve vector no-copy/serving-slot work. These
   are explicit work items, not deferred until after an OAuth-only closeout.
4. **Integrate Agent/model/tool and record/configuration owners.** Reuse Run,
   journal, record, settings and lifecycle coordinators. Batch collection reads
   where the inventory identifies fan-out. Review scheduler list/dispatch and
   computer confirmations independently. Include context assembly/compaction,
   managed-server admission and remote-channel delivery as explicit owners.
   Measure smaller inspection, feedback, artifact and recovery paths; rewrite
   only where actual cost warrants it.
5. **Verify composed user workflows.** Rerun cold startup, warm reload, idle,
   representative CLI, one Agent action and overlapping indexing/Memory work.
   Attribute each SQL submission to its operation/phase and background owner;
   unexpected activity becomes a named inventory row before closure.

No numerical budget is invented for unmeasured families. Before converting each
owner, publish its boundary schedule and proposed per-engine budget from the
baseline, canonical write groups and native controls. Separate fixed overhead
from selected page/batch size. Extra checks need a specific authority reason;
extra payload queries need a bounded set/plan reason. Exceeding a budget requires
review of the discrepancy, not silently raising the threshold.

Measurements must distinguish:

- cold process/runtime admission from warm operation with an initially empty
  operation-fact bundle; a fresh CLI process includes its actual startup;
- fixture setup/inspection from product work; startup setup counts when startup
  is the subject;
- execute/executemany/executescript, batch sizes and SQL inside routines, fetches,
  commits/controls, lease count, physical opens/peak and bytes/rows;
- actual selected result/page/batch size from unrelated historical volume;
- idle work from active indexing, due schedules, open panels and streams;
- local Core SQL from remote service/provider requests and separately owned DBs.

For collection paths, use multiple page sizes and unrelated-history sizes; bound
query growth by batch chunks and legitimate data size, not one acquisition per
record. Test mutation/revocation, malformed canonical/projection evidence and
uncertain outcomes at the actual preserved boundaries. No optimization is accepted
solely because it reduces Python submissions while retaining hidden full scans,
copying or a growing database routine.

Run the smallest changed-owner checks first. All five adapters must prove every
changed shared primitive and every new owner-specific query/command shape. Then
run a representative affected workflow on each supported adapter, with explicit
coverage for callback, native DDL and uncertain-outcome differences. Reuse shared
contract tests and existing fixtures; do not multiply every unchanged UI route
by every engine or run release qualification as a debugging loop.

## Coverage and completion

This inventory covers the populated application-service families: agents,
artifacts, backups, computer execution, construction, extensions, feedback,
governance, Memory, models, onboarding, operational failures, relevance and
substrate inspection. It also traces their server/CLI/runtime entry owners,
selected storage seams, kernel ports, plugin-facing controllers, source catalogs
and relevant existing tests. HTTP surfaces project these application operations;
frontend requests are workload composition, not new persistence ownership.

The repository-local `plugins/` catalog contains declarations rather than the
complete runtime implementation of independently installed providers. This is
not an audit of every external plugin repository, every runtime branch, every
native query plan or managed deployment. Provider behavior must be checked through
its exact installed contract when the relevant family is measured. Deferred
contracts cannot be marked as live passing workflows. No external DB cost is
silently included in, or excluded from, a Core SQL claim.

Platform closure requires every active inventory family to have one of:

- measured conformance after the shared change, with no integration necessary;
- a completed owner integration and measured conformance;
- preserved bounded behavior and a measured end-to-end budget; or
- explicit separate/deferred scope with Core-side behavior still verified.

No active unmeasured family can be relabelled “automatic” or “already efficient”
to close the work. This planning step establishes the migration map, not those
future conformance results. The OAuth number is one acceptance row, not the
platform completion criterion.

Accepted ADR-175 governs shared physical custody. ADR-160 governs the detailed
OAuth schedule. Other owners retain their current Accepted decisions, including
ADR-121/161 (Memory/relevance), ADR-159 (Agent/tools), ADR-150/154/158 (records),
ADR-171/172 (routing/scheduling), ADR-071 (model authority), ADR-095/138 (context),
ADR-170 (channels), ADR-174 (managed access) and ADR-167 (status).
Preserving semantics needs no new decision. A changed boundary schedule or
durability/authority rule requires its own bounded amendment review before that
owner's implementation; approving shared infrastructure is not blanket authority
to weaken those contracts.

## Review and validation of this proposal

Separate source reviews covered semantic/Memory, Agent/tool, plugin/governance
and surface/composition families. The assembled proposal received an adversarial
review, which identified the missing explicit context, managed-server and channel
owners. Those rows and their measurement obligations were added and rechecked.
The plugin and Memory reviews also confirmed logical storage ownership and the
scoped database-callback distinction. No remaining material correction was found
within that reviewed scope; this is not proof of runtime performance.

Documentation checks used `.venv/bin/python` with an inline validator: all 105
relative links and source-line targets across both documents resolve, Markdown
tables and trailing whitespace pass, the directory has 13 file entries, and the
OAuth budget arithmetic is unchanged. A SHA-256 comparison confirmed all 4,766
captured product/source/catalog/ADR files unchanged. The two
`git diff --no-index --check /dev/null <document-path>` checks emitted no whitespace
diagnostics (exit 1 for comparison of the untracked documents with an empty file).
No product tests, native database runs, deployment or release qualification were
performed. Only this inventory and its parent proposal were written.


## Direct-connection writer inventory (14 November 2026)

This is a source inventory, not native-engine qualification. Paths below are
relative to `branespace/data_layer`; `{native}` means PostgreSQL, MySQL, Oracle
and SQL Server. Ordinary selected sessions use the shared connection owner and
`transactions/connections.py::publishes_storage_changes`. An opener alone is
not a writer: confirmations, privilege inspection and archive capture also open
independent read connections. The relevant direct writer classes are:

| Writer outside the shared physical owner | Custody and observation treatment |
| --- | --- |
| `sqlite/extensions/domain_records/preparation.py`; `{native}/extensions/record_preparation.py` | Record preparation owns operator access. The selected identity's local mutation fence encloses DDL and settlement; DDL failure cannot publish a preparation observation. Runtime verification connections are read only. |
| `sqlite/runtime/provider_selection.py::maintain_personal_selection`; `{native}/runtime/personal.py` maintenance | Explicit personal maintenance and native exclusion. The local mutation fence starts before mutation and survives commit or rollback cleanup. Blank-home initialization has no earlier selected observations. |
| `sqlite/runtime/personal_backup.py`; `{native}/runtime/personal.py` backup owners | Backup custody and the local mutation fence enclose durable receipt writes and native cleanup. Capturing archive bytes is not a new application permission. |
| `{native}/runtime/namespace.py`, `maintenance.py`, `restoration.py` | Managed drain/control/barrier custody and recovery state machines exclude ordinary sessions. Maintenance is not an online preparation shortcut; resumed sessions must acquire the new namespace/history. Personal recovery also requires its independently admitted, exclusive recovery owner. |
| `oracle/models/native_vector_provisioning.py`; `postgresql/models/native_vector_provisioning.py` | Explicit vector preparation/repair uses the selected identity's mutation fence. Native provider construction does not exempt its DDL from the fence. |
| `oracle/agents/memory/initial_provisioning.py`, `native_provisioning.py`; `postgresql/agents/memory/native_provisioning.py` | Initial/repair provisioning carries the selected identity fence across native DDL and settlement. Memory effects still use their normal current authority. |
| `sqlite/runtime/initialization.py`; `postgresql/runtime/initialization.py`; native bootstrap branches in `runtime/personal.py` | Blank-node startup precedes selection; there is no host preparation observation to retain. Existing-home migration uses the maintenance paths above. |
| `{native}/runtime/privileges.py`; `mysql/extensions/record_recovery.py` | Grants/recovery belong to the invoking bootstrap or exclusive maintenance owner; these helpers do not acquire online permission on their own. Read-only privilege verification is separate. |
| `oracle/substrate/statistics.py` | Canonical invocation statistics and their rebuildable projections use an independently admitted transaction. Its UOW receives the selected identity’s local-change owner, so begin/settlement fence host observations even when the physical connection is independent. |

Direct openers in native governance composition, Oracle browser-binding and
preparation-change readers, native runtime providers, Oracle Agent composition,
and runtime archives are also in the search inventory. Their ordinary commands
use the selected transaction owner; standalone confirmation/inspection/capture
branches do not mutate application facts. Native fixture setup is outside the
product: it must target the separately owned disposable database and is never
covered by authorization to activate a build on a user's home.

The inventory can be reproduced with `rg -l 'open_connection\(|connect_existing_database\(|connect_database\(' branespace/data_layer`,
then inspecting each opener's enclosing command and transaction. A new direct
writer must declare one of the above custody paths and its invalidation fence;
an unclassified online writer is not eligible for retained preparation facts.
