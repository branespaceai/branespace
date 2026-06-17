# ADR-007: Plugin Source Catalog Is Inert

Date: 2026-06-12

## Status

Accepted

## Context

Milestone 1 needs first-party plugin contracts before feature behavior. A
checked-out repository can contain plugin source manifests, but source presence
must not imply installation, enablement, activation, runtime loading, or active
capability provider registration.

The in-kernel `ActiveCapabilityRegistry` represents active providers. Feeding
source-discovered manifests into that registry would make declared capabilities
look invokable before lifecycle and policy checks exist.

## Decision

Top-level `plugins/` is a repo-local source catalog. It is not a Python package,
and it must not contain `plugins/__init__.py`.

Source catalog discovery reads `plugin.json` files as data from explicitly
supplied source roots. For now it discovers only `root/*/plugin.json`, sorts
roots and manifests deterministically, collects invalid manifests as clean
errors, and collects duplicate canonical IDs as conflicts.

Source discovery is not installation, enablement, activation, runtime loading,
or active capability provider registration.

`entrypoints: {}` is valid for source manifest validation. Runtime activation
validation is a separate future phase and may require backend or frontend
entrypoints depending on declared behavior.

The current manifest `type` field is non-authoritative metadata only. It must
not grant permissions, activate a plugin, make capabilities invokable, determine
trust, or replace explicit contracts. A later manifest revision may add plural
metadata such as `facets` or `categories` as catalog/search/UI hints.

## Consequences

`plugins/core.settings/plugin.json` can exist safely before runtime code.

Declared capabilities, brane types, relation types, event types, projections,
streams, and settings schemas may be visible in catalogs, but they do not become
active providers, active schemas, active projections, active streams, active
setting validators, active settings writes, or runtime dispatch contracts.

Filesystem scanning stays out of the kernel. The kernel may validate manifest
data and define catalog objects; application composition code supplies roots,
scans paths, reads JSON files, and calls kernel validation.

Status surfaces may report source catalog counts only for explicitly supplied
roots. They must not infer repository source roots, activate plugins, load
runtime modules, register declared capabilities as active providers, write
settings, or make other declared plugin contracts operational.
