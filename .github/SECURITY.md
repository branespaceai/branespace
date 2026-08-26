# Branespace Security Policy

## Supported versions

Branespace has not yet published a generally supported release. Security
reports are accepted for the current default-branch source and the latest
private release candidate under active maintenance, but there is no public
security-response SLA.

Older commits, mixed or unpinned Core/plugin coordinates, modified release
bundles, and environments outside an explicitly documented release envelope
are not supported. This section will identify supported public versions once
they exist.

## Reporting a vulnerability

Please report suspected vulnerabilities privately. Use GitHub's **Report a
vulnerability** feature when it is enabled for this repository. Private
vulnerability reporting must be enabled before the repository is made public;
until then, contact the repository owner through the established private
project channel. Do not disclose a suspected vulnerability in a public issue
or discussion.

Include a minimal reproduction, the exact Core and plugin revisions involved,
the likely impact, and whether a model request, computer command, or other
external effect may already have occurred. Never include credentials, Bearer
tokens, launch handoffs, presenter-session keys, private Memory content, raw
computer output, or other sensitive user data.

## Current trust boundaries

Branespace is currently a local-first, same-user, trusted-host system:

- Core, the Web Shell, and installed plugins are trusted by the same local
  operator. Plugin workers run as the current operating-system user with
  `containment=none`; capability and approval checks are not an OS sandbox.
- The supported HTTP node binds to loopback. Remote exposure, Core-managed TLS,
  and a hostile network boundary are not supported.
- Computer-resource providers can perform approved actions with the current
  user's authority. Cancellation cannot guarantee that an already dispatched
  external effect has stopped, and uncertain effects must not be retried
  automatically.
- Provider selection is a data-egress decision. Cloud model providers receive
  the request data sent to them, while a genuinely local provider can keep that
  path local.
- A trusted-Shell Agentic profile still needs its exact, persistent, revocable
  leaf-model authorization. The loopback bearer admits the bounded command but
  is not model-egress permission. Profile selection and onboarding do not grant
  authority, and authorization never submits or automatically retries a Run.
- An ordinary durable-session history profile additionally needs its own exact,
  persistent, revocable completed-conversation-text disclosure grant for the
  selected agent, model destination, execution profile, binding, and closed
  history-selection contract. The leaf-model and history grants are
  conjunctive: neither substitutes for the other. Historical attachments are
  never selected, and revoking history disclosure leaves the independently
  reusable leaf-model grant unchanged.
- Registry probing and catalog browsing are explicit network-egress decisions.
  Core validates and performs those reads, including to operator-approved
  private or loopback destinations; it does not claim DNS pinning or complete
  SSRF containment. This milestone accepts anonymous registry metadata only
  and does not grant remote registries plugin-acquisition authority.
- Secrets are references, not ordinary settings. They must remain in a
  supported external secret source and out of logs, prompts, URLs, telemetry,
  fixtures, snapshots, and release evidence.
- Browser and CLI artifact import stores exact selected bytes in the local
  Branespace home. Import alone grants no Agent, computer resource, plugin, or
  model provider access and performs no content safety scan. The current
  text-only Agent profile must not inline, materialize, or transmit an imported
  artifact.
- Local homes and snapshots remain sensitive. Branespace does not currently
  claim application-level encryption at rest, forensic erasure, protection
  from host compromise, or isolation from malicious same-user software.

Do not install hostile or unreviewed plugins. Use a dedicated operating-system
account or machine when stronger separation from other local data is required.
Operational and recovery details belong in the versioned
[release runbooks](../docs/release/README.md).
