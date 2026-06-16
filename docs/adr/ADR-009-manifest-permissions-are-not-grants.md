# ADR-009: Plugin Manifests Do Not Declare Permission Grants

Date: 2026-06-16

## Status

Accepted

## Context

branespace plugin manifests declare capability contracts:

- `capabilities.provides` describes effects a plugin can provide, including the
  kernel-trusted risk class for each provided capability.
- `capabilities.requires` describes capability names a plugin may request at
  runtime.

The manifest schema also had a top-level `permissions` list. That name is
ambiguous because it can be mistaken for authority granted to the plugin. A
future activation or runtime slice could accidentally treat manifest text as
local-node policy state.

That would violate the capability security model. Plugins must not
self-authorize access to model calls, files, browser control, devices,
external channels, financial actions, or physical-world actuation.

## Decision

Remove the top-level `permissions` field from plugin manifests.

Manifest-declared capability requirements are not grants. They only define the
maximum capability requests a plugin can make through the kernel. The
permission broker must continue to evaluate requests against active capability
providers, registered risk class, caller declarations, and durable local-node
policy state.

Durable permission grants are local-node/user policy state. They are not read
from plugin manifests and are not implied by source discovery, installation,
enablement, activation, or runtime loading.

Future user-facing permission prompts may use a new structured manifest field
for inert review copy or requested scopes. That future field must not be named
`permissions`, must not grant authority, and must be mediated through explicit
durable policy records.

## Consequences

Plugin manifests remain contracts, not trust decisions.

`capabilities.requires` is the correct place to declare capability request
intent. A plugin that omits a required capability cannot request it, even if a
durable grant exists.

High-risk and physical-world capabilities cannot be downgraded or authorized by
plugin-supplied manifest metadata. The kernel derives effective risk from the
active provider capability descriptor.

Future durable permission registry work must introduce explicit grant storage,
events, status/read models, and policy checks without reusing manifest fields as
authority.
