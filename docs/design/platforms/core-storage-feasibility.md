# Selectable Core storage for new instances

Date: 2026-10-05

Status: R&D feasibility and implementation proposal. Non-authoritative; this
document does not amend an Accepted ADR or claim that another engine works.

Owner scope update, 2026-10-05: several teammates must be able to run local
Core instances against a common enterprise database, with distinct identities
and protected ownership. Read the [braneID and shared Core review plan](identity-shared-core-plan.md)
before using this proposal. It adds identity, access topology and multi-runtime
custody decisions and replaces the earlier single-runtime assumption as product
scope. The technical storage analysis below remains useful, not sufficient for
the complete enterprise feature. The owner subsequently authorized implementation;
current evidence is tracked in the [implementation ledger](core-storage-execution.md).
The owner has since selected the trusted workspace service direction, with
private-only initial user data and optional braneID. PostgreSQL remains an initial
proof backend, not an architectural requirement. See the linked plan for the
proposed designated Core service, administrator-owned maintenance, client protocol
compatibility and engine-specific migration recovery.

## Outcome and scope

A new installation chooses where its Core ledger and relational state live
before Core initialization. SQLite remains bundled, local and zero-configuration.
Additional engines are supplied by replaceable storage-provider packages.
PostgreSQL is the recommended second implementation to prove the boundary.
MySQL, SQL Server and Oracle become eligible only after their adapters pass the
same behavioral contract and engine-specific recovery checks.

The owner explicitly excluded migration of existing installations and backward
compatibility with the current disposable development environment. This work
therefore needs no SQLite-to-server copy, cutover, legacy-home interpretation or
dual-write period. It does not require deleting the current development home.

The original one-active-Core-per-namespace profile remains a possible bounded
storage conformance case. It is not the enterprise completion criterion.
Multiple local Core runtimes are now required. The selected direction uses one
designated Core service for the enterprise namespace plus multiple local clients
and executors. Independent local Cores retain their personal stores. Direct
shared-table access and isolated namespaces remain considered alternatives, not
the chosen enterprise topology. Concrete authority contracts still require ADRs.

## What exists today

The kernel has useful persistence ports, but the complete application is not
backend-neutral. A source inventory of the current working tree found 313 app
Python files importing SQLite adapters, 174 Python files in the SQLite package,
and 92 SQL migrations. Those counts describe coupling, not a defect by themselves.
Within the `branespace` production package, no direct native SQLite import was
found outside the data layer.

The `sqlite3.Connection` type inside `data_layer/sqlite/database/manager.py`
is appropriate for that concrete adapter. It is not a misplaced dependency or
a defect. Portability work belongs at the selection and composition boundaries
where consumers currently choose SQLite directly; a neutral consumer must not
mistake that SQLite-specific factory for the cross-engine contract.

Concrete seams and dependencies:

| Concern | Current evidence | Consequence |
| --- | --- | --- |
| Startup | [CLI node initialization](../../../branespace/app/cli/main/node.py) initializes SQLite before onboarding | Database choice must precede current onboarding |
| Sessions | [Database manager](../../../branespace/data_layer/sqlite/database/manager.py) correctly uses `sqlite3.Connection` within the SQLite adapter | Keep concrete internals; introduce neutral selection/composition where consumers need it |
| Atomic commands | [Session creation](../../../branespace/app/services/agents/sessions/lifecycle/session_mutations.py) shares one connection among events, branes, session state and idempotency | These stores must participate in one transaction |
| Plugin loading | [Runtime loading](../../../branespace/app/services/extensions/runtime/loading/runtime_loading.py) reads lifecycle and activation records before importing plugins | Ordinary plugins cannot bootstrap their own Core database |
| Credentials | [Vault construction](../../../branespace/bootstrap/adapters/secrets/registry.py) is independent; [connection onboarding](../../../branespace/app/services/governance/connections/lifecycle/onboarding.py) is database-backed | Bootstrap needs narrow credential-reference resolution |
| Browser access | [Trusted Shell bootstrap](../../../shell/web/src/bootstrap/trustedShellBootstrap.ts) requires durable browser binding | Existing browser recovery is insufficient when Core storage is unavailable |
| Backups | [Snapshot inventory](../../../branespace/app/services/backups/queries.py) requires a local Core SQLite file | A home-directory copy would omit a remote Core database |

## Core storage and Data Authority are different choices

| Choice | What it determines | What it does not determine |
| --- | --- | --- |
| Core storage provider | Physical persistence of Core events, branes, relations, registries and projections | Which plugin owns a CRM or other application dataset |
| Plugin Data Authority | The canonical system for that plugin's declared record dataset | Core's database engine |
| Object storage | Custody of content-addressed content and attachment bytes | Relational metadata persistence |
| Plugin-private storage | A plugin's separately owned persistence under its admitted contract | A transaction shared with Core |

[ADR-154](../../adr/decisions/domain_records/ADR-154-provider-neutral-remote-authoritative-domain-record-boundary.md)
explicitly excludes a generic database provider.
[ADR-158](../../adr/decisions/domain_records/ADR-158-plugin-local-canonical-domain-record-authority-boundary.md)
distinguishes logical ownership from physical custody. Neither currently
authorizes replacing Core SQLite.

A PostgreSQL-backed Core would still own its ledger and metadata. Existing
Data Authority choices would keep their meaning. Object files, private plugin
databases and the credential vault would remain local or separately configured;
choosing a remote Core database would not move the complete Branespace home.

## Recommended architecture

Use plugin packaging for storage implementations, with an explicitly governed
startup lifecycle. A storage provider is trusted host infrastructure: it can
access the selected Core store and cannot be treated as a sandboxed
feature plugin. Installation integrity checks identify admitted bytes; they do
not prove that those bytes are benign.

Three alternatives were considered:

| Alternative | Benefit | Material cost |
| --- | --- | --- |
| Backend adapters fixed in the Core distribution | Simplest loading and deployment | Third-party engines require changing/repackaging Core |
| Ordinary runtime plugins backed by a permanent local SQLite registry | Reuses current activation flow | Splits Core authority and creates cross-store recovery obligations |
| Plugin-packaged startup providers | Replaceable engines; one selected Core store | Requires explicit pre-Core trust, selection and recovery semantics |

The third option best matches the requested product. Reuse inert manifests,
verified artifacts and version compatibility machinery where possible. Do not
reuse DB-backed activation as proof that the provider needed to open that DB
may execute. No separate marketplace or general pre-Core plugin runtime is
needed for the first two bundled providers.

The host keeps a small, private bootstrap binding outside the selected database:

- exact admitted provider artifact identity and compatible contract version;
- non-secret destination and namespace settings, plus credential references;
- expected installation/database identity and bounded initialization or upgrade
  intent sufficient to recover interrupted publication.

This binding is real boot authority, not a second conversation/event database.
It must not accumulate permission grants, feature settings, jobs or projections.
An existing database cannot attest its own provider's admission. The local
trusted setup operation authorizes the initial destination and initialization;
ordinary feature policy resumes once Core is available.

An active provider cannot be disabled or uninstalled through the ordinary
module lifecycle. Its replacement is a controlled maintenance/restart operation.
Provider bytes, schema compatibility and staged/current selection need a
recoverable protocol: migrating a server database and publishing a local file
cannot be one atomic transaction. A retained older package does not make schema
rollback safe. Future upgrades remain a requirement even though old development
homes need no compatibility support.

## Persistence contract

Preserve existing domain/store ports. Add missing neutral read, session and
initialization contracts only where the SQLite and PostgreSQL implementations
demonstrate the need. The replaceable unit is a coherent persistence session
with participating repositories, transactions and read snapshots, not merely a
DBAPI connection or an event writer.

Core owns logical facts and invariants. Providers own driver integration,
physical schema realization, queries, locking and engine-specific migrations.
Stable relational facts remain normalized to at least 3NF; derived projections
remain explicit. Do not replace typed state with a generic JSON/EAV store to
avoid porting queries. Share persistence code only where equivalence is proven;
the design does not require duplicating every repository for every engine.

The contract must preserve:

1. Atomic event append and participating projection/registry/idempotency changes.
2. Database-enforced append-only ledger behavior within the supported trust model.
3. A committed event prefix: after a reader observes head H, no event may later
   become visible with sequence less than or equal to H.
4. Coherent multi-query snapshots, current-authority checks, revision/CAS rules,
   timestamp semantics and precise affected-row interpretation.
5. Explicit committed, confirmed-aborted and unknown transaction outcomes.
6. Bounded session/lock timeouts and cleanup; no automatic mutation retry after
   an uncertain commit or external effect.
7. Exact database/namespace identity and invalidation after recognized history
   replacement, restore or clone.
8. Checksummed schema evolution and inspectable recovery from partial migration.

The event-prefix requirement is already relied on by
[profile preparation invalidation](../../../branespace/data_layer/sqlite/substrate/events/profile_preparation_changes.py).
Counterexample for a naive port: transaction A allocates sequence 41, B allocates
and commits 42, a reader checkpoints 42, then A commits 41. The reader misses 41.
This failure is inferred from the existing cursor algorithm and documented
[PostgreSQL sequence semantics](https://www.postgresql.org/docs/current/functions-sequence.html).

For the first PostgreSQL implementation, preserve database-enforced serialized
Core write transactions, acquired before authoritative reads and held through
commit. Generate event order within that boundary rather than using a cached
standalone sequence as proof of commit order. Coherent read snapshots also need
deliberate isolation: PostgreSQL's default Read Committed permits different
snapshots across statements. See [transaction isolation](https://www.postgresql.org/docs/current/transaction-iso.html).
This deliberately preserves current semantics; it makes no scalable multiwriter
claim. Never hold this transaction across a model call or external tool effect.

MySQL's atomic DDL is not a multi-statement transactional migration, and Oracle
ordinary DDL implicitly commits. Each engine therefore needs an explicit schema
recovery strategy rather than a universal rollback promise.
Sources: [MySQL atomic DDL](https://dev.mysql.com/doc/refman/8.4/en/atomic-ddl.html),
[Oracle COMMIT](https://docs.oracle.com/en/database/oracle/oracle-database/19/sqlrf/COMMIT.html).
Driver availability, Python 3.14 support, installation footprint and each
engine's supported version range still require implementation-time verification.

## Onboarding and recovery experience

The following storage-selection flow applies to an independent personal Core or
administrator provisioning a managed Core service. A teammate joining an existing
service chooses its trusted address and authenticates; that flow does not collect
enterprise database credentials or run schema initialization. Personal local
SQLite needs no ID login. The [causal review](identity-shared-core-causal-review.md)
records the required independent maintenance authority and transaction handoff.

The storage-selection screen asks where Core data should be stored. SQLite is preselected;
only installed, supported alternatives are selectable. External engines offer
structured connection fields and, if needed, an advanced connection-string
input. Credentials are extracted into the vault, never retained as ordinary
settings or echoed in diagnostics. TLS and namespace requirements are validated
by the selected provider. No automatic server discovery or database creation
outside the explicitly selected, dedicated namespace is implied.

The intended order is:

```text
Trusted local launch
  -> storage selection and destination validation
  -> initialize the selected empty namespace
  -> verify schema and database identity
  -> publish ready bootstrap selection
  -> establish normal durable Shell authority
  -> current plugin/model onboarding
```

Validation and initialization are separate actions. The latter can create Core
tables and receives explicit setup authorization. A crash between database
initialization and local publication resumes by matching the saved setup intent
to inspected database evidence. Normal startup only opens its established store;
it never interprets a missing, foreign or restored database as a blank instance.

Use a narrowly scoped, native-authenticated setup/recovery session for the first
implementation. The current native launch path is a candidate trust root, but
the storage-only session itself is new work. It must function without durable
browser bindings and must not grant general Shell operations while authoritative
revocation state is unavailable.

Remote database selection explicitly authorizes transmission of Core data to
that destination. The UI explains what remains local and that Core requires the
selected server to be available. An outage enters storage recovery; it never
falls back to an empty SQLite database. Settings can expose Core storage status
and diagnostics separately from plugin Data Authority.

## Failure cases that constrain the design

- **Lost commit acknowledgement:** reconnecting or observing a missing receipt
  does not prove rollback. Reconciliation uses stable operation identity and a
  barrier excluding a late original commit; uncertainty remains visible.
- **Second Core runtime:** the selected topology must let legitimate teammates
  coexist without another node's startup declaring live work abandoned. Execution
  ownership and recovery are node/generation-scoped. Losing an ownership fence
  blocks new dispatch; an expired lease does not prove an external action stopped.
- **Database restore or clone:** a UUID copied in a backup is insufficient to
  distinguish history. Explicit recovery lineage and invalidation are required;
  strong rollback detection also requires evidence outside the rolled-back
  database. Do not claim protection from an undetectable coordinated rollback.
- **Plugin-private operations:** their persistence and Core remain separate
  consistency domains, with owner-specific receipts and reconciliation. A Core
  rollback cannot undo a separately committed plugin operation.
- **Backup:** current whole-home snapshots cannot claim complete recovery for a
  remote Core. A usable remote release needs coordinated backend-aware backup
  and restore of Core, local objects and private stores, plus a recovery manifest.
  During the R&D slice, reject incompatible legacy snapshot commands explicitly.
- **Driver or provider unavailable:** recovery uses trusted local installation
  evidence and retained provider artifacts, without needing the inaccessible
  ordinary plugin registry. No arbitrary module path may be loaded from a DSN.

## Architecture work before implementation

Apply the [ADR admission gate](../../adr/README.md) to the coherent decision of
startup-selected Core storage. Prefer a bounded amendment where sufficient;
otherwise record the new boot authority boundary with reciprocal amendments.
Do not allocate separate decisions for individual engines, UI steps or tests.

Affected accepted rules include SQLite-only migrations and ledger realization
(ADR-001/002); ordinary plugin installation, activation and loading
(ADR-008/012/016); private plugin database scope (ADR-013); credential/connection
bootstrap (ADR-003/074); onboarding (ADR-133); and installed bootstrap/browser
authority (ADR-162). Check snapshot/recovery authority before changing those
paths as well. ADR-154/158 retain their separate dataset-authority meaning.

The repository's SQL-only-under-data-layer rule needs an explicit resolution.
Recommended amendment: admit SQL and migrations inside the implementations of
this specific trusted storage-provider contract. Kernel, app and surfaces still
contain no SQL; ordinary feature plugins still receive no Core SQL access.
Existing ADR-013 private-storage migrations and scoped database facets remain
intact. Shared persistence infrastructure remains in the data layer; the
composition root chooses the admitted implementation.

Update the decision spine, reciprocal precedence metadata, security model,
applicable package instructions and executable boundary checks together. This
feasibility document cannot authorize those changes by itself.

## Implementation sequence and evidence

The combined identity/shared-runtime plan now governs the proposed delivery
order: resolve the trust topology, prove ID and a tiny shared-runtime scenario,
then complete storage consumers and onboarding. The steps below describe the
storage substream only, not permission to bypass those decisions.

1. Settle the chosen ownership topology and boot-provider authority, then update the
   governing architecture and package rules. Specify observable transaction,
   identity, initialization and recovery guarantees.
2. Extract one real SQLite path through neutral composition: initialize, create
   a conversation with its canonical event and receipt, read it, restart, and
   recover an interrupted command. Keep current behavior under focused tests.
3. Implement the same slice with PostgreSQL, including concurrent connections,
   committed-prefix order, snapshots, ownership fencing and unknown commits.
   Do not expose an incomplete backend as a generally usable onboarding option.
4. Complete all Core persistence consumers and query paths. Exercise plugin
   installation, settings, profiles, conversations, tokens, queues, approvals,
   scheduling and authority invalidation against both engines. Find remaining
   SQLite assumptions with import checks and real-interface tests.
5. Deliver the initial storage screen, secret handling and database-independent
   recovery flow. Rehearse interrupted initialization, wrong destination, expired
   credentials, provider/schema incompatibility and restoration. Complete the
   coordinated backup/recovery story before claiming a usable remote release.
6. Add further engine adapters one at a time, using the common behavior suite
   plus their engine-specific migration, encoding, type and driver checks.

Adversarial acceptance scenarios include reversed transaction completion,
snapshot changes between queries, duplicated claims, lost commit acknowledgement,
death after initialization before bootstrap publication, second-node attachment,
foreign namespaces, restore/clone, interrupted provider upgrades and secret-free
diagnostics. A successful connection test is not storage conformance.

Investigation evidence: direct source and Accepted-ADR inspection; separate
persistence, onboarding and authority traces; independent adversarial review;
primary database documentation. No product code was changed, no live database
or vault was accessed, and no adapter behavior or release qualification has been
tested in this investigation. Only this non-authoritative proposal was added.
