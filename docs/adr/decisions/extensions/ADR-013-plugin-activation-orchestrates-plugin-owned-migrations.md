# ADR-013: Plugin Activation Orchestrates Plugin-Owned Migrations

Date: 2026-06-18

## Status

Accepted

Amended by ADR-175 on 2026-10-25 with owner approval, coordinated with ADR-164:
supervised Web activation may admit pending native record preparation before
activation success; shared readiness rules retain consumer-specific orchestration.
Original HTTP authority, exclusive maintenance and no ambiguous replay remain binding.
Amended with ADR-175 and ADR-164 on 2026-11-27 to support observable progress,
cooperative interruption and explicit resume of the same approved preparation.
A completed activation is verified before any further action.

Amended by ADR-175 on 2026-10-17 with owner approval, coordinated with ADR-150:
activation orchestrates or verifies exact adapter-owned relational record-schema
preparation under exclusive maintenance before success. No runtime DDL, arbitrary
plugin SQL, external schema provisioning or private fallback is admitted.

Amended by ADR-175 on 2026-10-16: instance-owned plugin relational state and its
migration ledger belong to the selected instance database. This supersedes the
separate SQLite-file requirement below, not logical isolation or activation
ordering. Legacy SQL facets are not authority to execute against shared tables.

Amended by ADR-175 on 2026-10-05 for startup infrastructure storage is a separate privileged Core owner; ordinary plugin migrations remain confined to private stores.

Amended by ADR-121 on 2026-07-17 and 2026-07-18 to admit a bounded
Memory-private corpus exception, an operation-scoped same-plugin database
facet, one active-generation read per admitted Observe/Recall operation, one
during revectorization start admission, and one per newly acquired exact
revectorization context without creating shared plugin storage or a generic
private-SQL service.

Amended by ADR-154 on 2026-08-31 to distinguish an exact, already-provisioned
remote-authoritative domain-record provider from plugin-private local SQLite.
Remote schema provisioning is not admitted as a plugin-owned migration, and
the local migration context gains no network, remote SQL, or shared-record
authority.

Amended by ADR-158 on 2026-09-04 to admit one second bounded private-database
exception. An exact same-plugin domain-record provider may make its append-only
brane lifecycle ledger canonical only through the closed plugin-local contract
and operation-scoped migration-current database facet; no common DDL, raw
connection, ambient SQL, or cross-plugin storage authority is admitted.

Amended by ADR-161 on 2026-09-04 to admit exact operation-scoped relevance
maintenance transactions for a selected provider's derived private projection,
without granting a generic worker, database, SQL, or cross-plugin boundary.

## Context

Activation should be the single user operation that makes an admitted plugin
release ready for runtime loading, including any private schema prerequisites.
Plugin SQL is nevertheless untrusted relative to the kernel database and must
not gain shared-storage authority.

## Decision

The user-facing activation command may orchestrate a plugin-owned migration phase.
Activation orchestrates a distinct plugin-owned migration phase before it
records activation success:

```text
validate lifecycle, source identity, manifest, artifact, and preflight
-> create private storage only when the plugin requires it
-> apply or reconcile declared plugin-owned migrations
-> record migration phase outcome
-> record activation success for the exact manifest identity
```

Migration failure is a migration-phase failure, and activation success is not
recorded until all declared migrations are current. Activation remains contract
admission: it does not import runtime code, register providers, choose routes,
grant permissions, or start operational work.

### Current selected-storage preparation

For ADR-150 business records, validate the exact candidate and declarations, then
prepare or verify their native schema through the selected trusted adapter under
ADR-175 maintenance, reconcile its retained catalog intent, and only then record
activation success. Active work postpones preparation. Ordinary runtime code gains
no DDL or writer; discovery creates no objects. Historical prepared shapes remain
available after disablement or uninstall. This replaces the private SQL phase for
these Branespace-managed records; it does not repoint legacy SQL at shared tables.
Separately owned external databases remain optional under their declared contracts,
and their provisioning is not this instance-maintenance operation.

CLI and Web consumers share candidate validation, adapter preparation and activation
rules. CLI may hold exclusive maintenance directly. A supervised Web consumer may
instead admit ADR-164's one-shot native preparation handoff; a pending response is
not activation success. Native execution revalidates the exact instance/history,
plugin source/artifact/declarations and preserved HTTP actor/Origin authority under
exclusive maintenance after the old runtime has settled. It cannot substitute CLI
authority. A supported native supervisor must prove the custody transition;
unsupported or unsupervised Web refuses with an actionable maintenance path before
effects. No plugin can request restart, generic DDL or an automatic retry.

## Storage Boundary

Plugin-owned SQLite storage is optional. It is created only when a plugin
declares migrations or another accepted contract explicitly requires private
storage. Its path is data-layer-owned, under the local branespace home, and
scoped to one canonical plugin ID.

Migration SQL runs only on a dedicated connection to that plugin database. It
must never execute against the branespace kernel database and cannot access
another plugin's database.

Each plugin database contains a branespace-managed migration ledger. The
ledger is canonical for that private database's schema and records the declared
migration identity/path, name where present, SQL checksum, application time,
and enough release/manifest identity for diagnosis. Plugin SQL may not alter
the ledger.

## Migration Semantics

Declared migration paths are normalized and confined before content is read.
For each migration:

- an unapplied migration executes with its ledger write in one explicit
  transaction;
- an applied migration with the same identity and checksum is skipped;
- an applied identity whose checksum changed fails closed; and
- SQL or ledger failure rolls back that migration.

The SQLite boundary rejects migration-managed transactions, `ATTACH` and
`DETACH`, extension loading, access outside the private database, dangerous or
environment-changing pragmas, and DDL/DML against the managed ledger. SQLite
authorizer enforcement is the default mechanism. If an operation cannot be
made safe, supported migration SQL is narrowed rather than database authority
being broadened.

Migration outcomes append metadata-only local-node facts:

- `kernel.plugin.migration.succeeded`; and
- `kernel.plugin.migration.failed`.

Those events coordinate and explain activation; they are not the plugin
database schema ledger.

## Recovery

The kernel database and plugin database do not use a distributed transaction.
The private migration ledger plus idempotent activation retry form the recovery
model.

If private migration commits but the kernel migration or activation event does
not, retry reads the private ledger, records the missing kernel phase outcome,
and only then records activation success. A failed migration rolls back its
private transaction and records bounded failure diagnostics when the kernel
event ledger is reachable.

Source discovery and activation preflight remain inert. They may validate
manifest shape and declared-file presence, but do not read migration SQL,
create plugin databases, apply SQL, or record migration state.

### ADR-121 Memory-Private Corpus Amendment

The old rule treated every plugin-owned table as implementation storage or a
cache and required every Memory fact to become Core-mediated shared truth.

ADR-121 admits one bounded exception. Retained propositions, source metadata,
embeddings, generations, dedupe evidence, and private checkpoints may be
authoritative only inside the exact selected plugin's typed `memory.observe`,
`memory.recall`, and `memory.revectorize` service. They are not shared,
portable, or directly editable branespace truth. Another plugin may reach them
only through an independently admitted typed Memory operation; publication
into shared branespace truth is a separate future decision.

For those operations only, application composition may supply
`memory.provider_database.transaction.v1` for the exact same active
plugin/artifact and migration-current private database. The host derives read,
write, or maintenance mode from the bound operation. The facet ends with that
operation and exposes no path, raw or retained connection, managed ledger,
`ATTACH`, extension loading, unsafe pragma, or cross-plugin access. No facet
transaction may span a model or network call.

ADR-121 additionally admits one narrower pre-final-binding exception under
`memory.active_generation_pin.v1`. Before any original-input disclosure or
child-model call, the exact selected Memory provider may perform one known,
read-only transaction against its own migration-current database solely to
return `empty` or a volatile active-generation target pin. Observe/Recall admit
one such read per operation. Revectorization admits one during start admission.
After Job creation, it admits one before each newly acquired or
restart-reacquired provider context only after an exact nonterminal Job and Job
authorization match. Every read has a fresh nonce and exact purpose seal. The
resolver receives no raw path/connection or generic SQL service, may not write
or retain the transaction, and the exception ends before the bound operation
context begins. It is never a placeholder or fabricated final Memory operation
binding, Job authorization, or worker lease.

ADR-158 separately admits canonical domain records only inside the selected
same-plugin provider's typed contract and host-custodied transaction facet.
They remain shared brane truth through that mediated contract, never common
plugin DDL or an ambient database surface.

ADR-161 separately admits only derived relevance indexes, idempotency receipts,
and durable work state through exact host-local or plugin-local maintenance
facets. Host-local Core Job authority and authority-local provider-owned work
remain distinct; neither facet exposes an ambient database or scheduler.

All other plugin-owned tables remain implementation storage or caches. Shared
chat, artifacts, files, runs, explicitly published Memory, and other
cross-plugin semantic truth use kernel-mediated events, branes, relations,
objects, and projections. Plugins must not share truth through common DDL,
another plugin's database, or a second generic entity-attribute-value
substrate. The reason for this exception is that replaceable Memory needs to
own its corpus while Core retains database custody and isolation.

Shared application data must not be modeled through common plugin DDL.

## Consequences

Users activate a plugin with one operation while migration authority remains
confined to optional private storage. The design avoids empty databases for
contract-only plugins and protects the kernel database from plugin SQL.

The tradeoff is reconciliation across two local ledgers instead of atomic
cross-database commit. Checksums, private transactions, and idempotent retry
make that failure mode explicit and inspectable.
