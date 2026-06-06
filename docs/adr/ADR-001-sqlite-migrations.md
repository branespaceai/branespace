# ADR-001: SQLite Migrations Are Internal and Forward-Only

Date: 2026-06-05

## Status

Accepted

## Context

branespace is local-first and uses SQLite as the canonical local database for
kernel metadata. The early kernel needs a migration mechanism before event,
brane, plugin, capability, settings, and runtime tables are introduced.

We considered using a third-party migration library, including Alembic and
yoyo-migrations. Alembic is mature, but it is designed around SQLAlchemy and
would pull the kernel toward an ORM decision before the data model is ready.
yoyo-migrations is closer to a SQL-first workflow, but it is another permanent
kernel dependency for a small SQLite-only requirement.

## Decision

The kernel will use a small internal SQLite migration runner for now.

The runner is intentionally narrow:

- SQLite-only.
- Forward-only migrations.
- Plain `.sql` files bundled with the `branespace.data_layer.sqlite.migrations` package.
- Zero-padded numeric migration versions such as `0001`.
- One ledger table, `kernel_migrations`, recording version, name, checksum, and
  applied timestamp.
- Refuse duplicate migration versions before applying anything.
- Refuse applied migration name or checksum drift.
- Apply each migration under an explicit `BEGIN IMMEDIATE` transaction.
- Roll back schema changes and ledger writes when a migration fails.
- Reject migration SQL that attempts to manage transactions directly.

## Consequences

This avoids an ORM or migration-framework commitment during the blank-kernel
phase while keeping the migration behavior inspectable and testable.

The runner is not a general-purpose migration framework. It does not currently
support down migrations, schema autogeneration, trigger-heavy SQL scripts, or a
developer CLI for migration status. If branespace later needs those features,
the team should either extend this runner deliberately or adopt a third-party
tool behind the same kernel boundary.
