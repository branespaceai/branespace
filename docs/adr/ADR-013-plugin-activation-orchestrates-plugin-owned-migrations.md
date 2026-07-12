# ADR-013: Plugin Activation Orchestrates Plugin-Owned Migrations

Date: 2026-06-18

## Status

Accepted

Amends: ADR-012

Changed rule: activation runs validated plugin-owned migrations before
recording active state, while activation remains separate from runtime loading.

## Context

ADR-012 separated plugin activation from runtime loading and kept the first
activation slice deliberately inert: activation recorded contract admission but
did not read or execute plugin migration SQL.

That boundary protected the kernel database, but it left an important user
experience problem unresolved. Users should not need to understand when to run a
separate migration command before activating a plugin. Once plugins exist,
`plugins activate <plugin_id>` should be the obvious and sufficient operation.

At the same time, migration execution must not weaken the kernel boundary.
Plugin SQL is untrusted relative to the branespace kernel database. A defective
or malicious plugin migration must not be able to drop kernel tables, mutate
kernel ledgers, grant permissions, register providers, write settings, or create
shared application tables.

Plugin-owned storage is also not universal. Many plugins will be contract-only,
provider-only, UI-only, or reactive over branespace events and objects. Creating
empty databases for every plugin would add entropy and imply authority that many
plugins do not need.

## Decision

The user-facing activation command may orchestrate a plugin-owned migration
phase before recording activation success. Migration remains a distinct internal
phase with its own safety rules, idempotency, ledger, and phase events.

The activation command should behave as:

```text
validate lifecycle, source identity, manifest digest, and activation preflight
-> if plugin-owned storage is required, ensure plugin-owned storage exists
-> apply pending plugin-owned migrations safely and idempotently
-> record or repair migration phase outcome events
-> record activation success for the current manifest identity
```

Activation still does not import plugin runtime code, create active providers,
grant permissions, route capabilities, enforce settings schemas, run projection
workers, open streams, or mark `runtime_loaded`.

Plugin-owned SQLite storage is optional. A plugin database is created only when
a plugin declares migrations or a later explicit storage requirement. A plugin
with no migrations and no declared storage requirement must not receive an empty
plugin database during activation.

Plugin migration SQL must never execute against the branespace kernel database.
It may execute only against the plugin's own SQLite database, located under the
local branespace home using a data-layer-owned path convention. The exact path
is an implementation detail, but it must be under the local node home, scoped to
one canonical plugin id, and not importable as a Python package.

The plugin-owned database has a branespace-managed migration ledger table,
reserved for the local node. The ledger is canonical for the plugin database's
schema state. It records at least:

- migration path or id;
- migration name when available;
- checksum of the executed SQL;
- applied timestamp;
- manifest plugin id and plugin version or manifest digest when needed for
  diagnostics.

The kernel event ledger mirrors migration phase outcomes for observability and
activation coordination. Events should include names such as:

- `kernel.plugin.migration.succeeded`
- `kernel.plugin.migration.failed`

These events are not the plugin database schema ledger. They are durable local
node facts about the migration phase outcome.

Migration execution is idempotent:

- If a declared migration is already present in the plugin DB ledger with the
  same checksum, it is skipped.
- If an applied migration has the same path or id but a different checksum, the
  migration phase fails.
- If a migration fails, its database transaction rolls back and activation
  failure is recorded for the activation attempt when the kernel event ledger is
  reachable.
- If plugin DB migration succeeds but recording the kernel migration event or
  activation success event fails, a later activation retry must reconcile the
  plugin DB ledger and record the missing kernel phase outcome before recording
  activation success.

No distributed transaction is required across the kernel database and the
plugin-owned database. The plugin DB ledger and idempotent retry behavior are
the recovery mechanism.

Plugin migration execution must be sandboxed at the SQLite boundary:

- use a dedicated connection to the plugin-owned database;
- run each migration under an explicit transaction;
- reject migration SQL that manages transactions directly;
- reject `ATTACH` and `DETACH`;
- reject extension loading;
- reject dangerous or environment-changing pragmas;
- protect the branespace-managed migration ledger table from plugin DDL/DML;
- prevent access to the branespace kernel database;
- normalize and validate migration paths before reading contents.

SQLite authorizer-based enforcement is the preferred first safety mechanism
before executing plugin SQL. If implementation discovers a needed SQLite
operation cannot be made safe, the implementation must narrow supported plugin
migration SQL rather than broaden database authority.

Source discovery and activation preflight remain inert. They may validate
manifest shape and migration file presence, but they must not read migration
contents, create plugin databases, parse SQL, apply SQL, or record migration
state.

Shared application data must not be modeled through common plugin DDL. Chat
history, uploaded files, model runs, memories, artifacts, and other shared facts
belong in kernel-mediated events, branes, relations, objects, and projections.
Plugins may keep plugin-owned private tables or caches, but they must not share
truth by mutating another plugin's database or by creating common shared tables
in the kernel database.

Do not introduce a second shared dynamic database meta-model for inter-plugin
data. branespace already has the shared semantic model: durable events, branes,
relations, objects, and projections. Plugin-owned tables are private
implementation storage, not a parallel substrate for shared truth.

## Consequences

Users get one operational command for plugin readiness: activation. They do not
need to know whether a plugin requires migrations.

Activation remains a contract admission boundary, not runtime loading. The
implementation may orchestrate migration as a prerequisite, but migration
failure remains a migration phase failure and activation success is recorded
only after migration prerequisites are current.

The kernel database remains protected from plugin SQL. A malicious migration
can at most affect the plugin-owned database it is authorized to manage, and it
must not alter the branespace-managed migration ledger table.

Plugin-owned storage does not become default infrastructure for every plugin.
This keeps simple plugins cheap to activate and avoids accumulating empty local
databases.

Cross-database atomicity is intentionally avoided. Idempotent plugin DB ledgers,
kernel phase events, and retry reconciliation provide the recovery model.

Future runtime loading and provider registration must depend on activated
contracts and any required migration phase being current. They must not bypass
the plugin-owned storage boundary or execute plugin SQL against the kernel
database.

## Out Of Scope

This ADR does not implement:

- plugin runtime imports;
- runtime-loaded state;
- active provider registration;
- capability routing;
- permission prompts or grants;
- settings schema enforcement;
- projection runners or stream handlers;
- shared chat or file schemas;
- a generic entity-attribute-value or meta-table system for shared plugin data;
- a physical plugin phase-status projection table;
- a generic event middleware system;
- frontend or shell work.
