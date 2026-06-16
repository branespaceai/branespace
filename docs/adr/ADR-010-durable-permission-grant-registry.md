# ADR-010: Durable Permission Grant Registry

Date: 2026-06-16

## Status

Accepted

## Context

The permission broker can evaluate capability requests against registered
capability descriptors and explicit grants, but grants were previously only
in-memory values. Before plugin activation, runtime loading, or mutating HTTP
commands exist, branespace needs a durable local-node place to store explicit
permission grants.

This registry must not weaken the separation established by ADR-009:
manifests declare capability request intent, while grants are local policy
state.

## Decision

Store explicit permission grants in SQLite as local-node policy state.

Each grant is keyed by:

- caller plugin id;
- capability name;
- provider-declared risk class.

The risk class is part of the grant key so a grant for a lower-risk capability
does not automatically authorize a future provider descriptor with a higher
risk class.

Grant creation appends a durable `kernel.permission.granted` event. Repeating
the same grant is idempotent and does not append another event.

The grant registry does not activate plugins, load plugin runtime code,
register active capability providers, expose mutating HTTP endpoints, or bypass
the permission broker. The broker still denies requests when the capability has
no active provider, has ambiguous providers, or the caller plugin did not
declare the required capability.

## Consequences

Permission grants become inspectable local state and can later feed activation
and runtime policy checks explicitly.

Revocation, scopes, expiration, grant review prompts, and HTTP/CLI grant
commands are future slices. They must extend this registry deliberately instead
of treating manifest declarations, plugin enablement, or source discovery as
authority.
