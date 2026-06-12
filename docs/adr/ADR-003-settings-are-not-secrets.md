# ADR-003: Settings Are Not Secrets

Date: 2026-06-05

## Status

Accepted

## Context

branespace needs a scoped settings registry for kernel and plugin configuration.
Some future settings will need to point at credentials, model provider keys, or
tokens, but raw secret values must not be stored as ordinary settings.

## Decision

The settings registry stores canonical JSON values scoped by `scope_type`,
`scope_id`, and `key`. The tuple is unique and repeated writes update the same
row. Each successful setting write appends a `kernel.setting.set` event.

Secret-like setting keys such as `api_key`, `password`, `token`, `secret`, or
`credential` are rejected unless the value is a secret reference object:

```json
{"secret_ref": "local:example"}
```

This reserves the secret boundary before a real vault exists.

The same rule is applied recursively through JSON-like objects and arrays so
nested raw secrets are not accidentally persisted into settings, the event
ledger, or durable runtime payloads.

## Consequences

Settings can be introduced before plugin and model-provider configuration
without normalizing raw credential storage. The current blank-kernel
implementation validates `secret_ref` values and provides an empty vault stub;
a later vault implementation can make those references resolvable without
migrating raw secrets out of the settings table.
