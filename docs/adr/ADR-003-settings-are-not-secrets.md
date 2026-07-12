# ADR-003: Settings Are Not Secrets

Date: 2026-06-05

## Status

Accepted

## Context

Kernel and plugin configuration needs scoped, durable JSON values. Credentials
and tokens require a different authority and storage boundary because ordinary
settings, events, and diagnostics are not secret stores.

## Decision

Settings are canonical JSON values keyed uniquely by `scope_type`, `scope_id`,
and `key`. Repeated writes update that tuple, and every successful write appends
`kernel.setting.set`.

Raw secrets are forbidden in settings. A secret-like field may contain only a
validated reference contract such as:

```json
{"secret_ref": "local:example"}
```

Secret classification is recursive, normalized, and suffix-aware. Case,
punctuation, separators, nesting, arrays, or provider/product prefixes must not
turn fields such as API keys, passwords, authorization values, private keys,
tokens, credentials, cookies, or secrets into ordinary data. `secret_ref`
identifies a reference; it never authorizes embedding the referenced value.

Secret material is stored and resolved only through a dedicated vault or
connection-secret boundary. Settings, setting events, and durable runtime
payloads may retain bounded reference identifiers, not secret values.

## Consequences

Configuration can refer to credentials without normalizing credential storage
inside the settings registry. Conservative classification can reject some
otherwise ordinary field names, but that cost is preferable to silently
persisting credentials in broadly inspectable local state.
