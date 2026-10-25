# ADR-001: SQLite Migrations Are Internal and Forward-Only

Date: 2026-06-05

## Status

Accepted

Amended by ADR-175 on 2026-10-05 for separately admitted Core storage adapters with their own forward migration/recovery semantics; the SQLite migration rules below remain exact.

Amended with ADR-175 on 2026-10-25 at the owner's request: replace the private,
pre-release migration history with a compact fresh-install baseline before the
first public release. Existing development databases are not upgraded or reset
implicitly; the owner will request their reset separately. Applied-history
validation and forward-only rules remain unchanged for the new baseline.

## Context

The local node uses SQLite for canonical kernel metadata. Schema evolution must
be deterministic and auditable without committing the kernel to an ORM or a
general migration framework.

## Decision

Kernel-database migrations use the small internal runner owned by
`branespace.data_layer.sqlite`.

The runner is deliberately narrow:

- migrations are SQLite-only, forward-only, plain `.sql` package resources;
- filenames carry unique zero-padded numeric versions;
- `kernel_migrations` records each version, name, checksum, and applied time;
- duplicate versions are rejected before any migration is applied;
- an already-applied version whose name or checksum changed is rejected;
- each migration and its ledger write run in one explicit `BEGIN IMMEDIATE`
  transaction and roll back together on failure; and
- migration SQL may not manage transactions itself.

These rules govern the branespace kernel database. Plugin-owned migration
execution is a separate, more restrictive storage boundary.

The one-time pre-release baseline contains the final schema and required seed
rows, without replaying retired intermediate schemas or data backfills. Its
installation must preserve the old history's completed schema and invariants.
Old development migration receipts remain incompatible: neither initialization
nor maintenance may rewrite their names/checksums to admit the new baseline.
The old source remains available in version control and retained development
checkouts. This is not a recurring squash mechanism or a legacy-data importer.
After this cutover, baseline resources are immutable and schema changes append
new checksummed forward migrations under the existing runner.

## Consequences

Migration behavior remains small, inspectable, and independent of SQLAlchemy or
another permanent framework. The tradeoff is intentional: there are no down
migrations, schema autogeneration, or framework-level migration features.
Those capabilities require a deliberate replacement or extension behind the
same data-layer boundary.
