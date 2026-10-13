# Plugin Registry Source Authority And Bounded Metadata Specification

Date: 2026-08-20

Status: Accepted normative companion to ADR-129

Authority: This document inherits only ADR-129's Accepted status and scope.

Governing ADR: ADR-129. No other ADR incorporates this file.

ADR-176 separately admits authenticated package acquisition. This companion
continues to govern only the v1 browse-source protocol; it confers no acquisition
trust. Source revisions may additionally advance with canonical acquisition facts.

## 1. Scope

This specification fixes the first durable registry-source identity and the
bounded anonymous discovery and catalog protocol. It admits source management
and inert metadata browsing only. It does not admit package download,
signature-based acquisition, archive extraction, source materialization,
lifecycle installation, publisher authentication, registry credentials,
background refresh, or cached remote truth.

## 2. Durable Source Shape

`source_id` is exactly:

```text
registry_source_<32 lowercase hexadecimal characters>
```

Revisions are exactly `rev_<32 lowercase hexadecimal characters>`. Display
names are non-empty scalar Unicode bounded to 128 UTF-8 bytes. Registry ids are
non-empty ASCII tokens bounded to 255 bytes. Each normalized URL is bounded to
2048 ASCII bytes. Priority is an integer in `0..1000`.

The first source version contains the fields fixed by ADR-129. The authority
coordinates are immutable. A replacement supplies the complete mutable
document:

```text
display_name
enabled
priority
```

and the exact current revision. It may not patch one field, change an
authority coordinate, or revive a tombstone. Creation appends
`kernel.plugin_registry_source.created`; a successful mutable compare-and-swap
appends `kernel.plugin_registry_source.replaced`; deletion appends
`kernel.plugin_registry_source.deleted`. All three append under the exact event
source `kernel.plugin_registry_sources`. Every event payload is one complete
bounded non-secret snapshot with `family = plugin.registry_source.v1`, the
record and document fields, the ordered trusted-key array,
`previous_revision` (`null` only on create), and `command_origin` equal to
`local.cli` or `local.http`. Projection change and event append are one
transaction.

Creation is idempotent only for the same `source_id` and byte-equivalent
normalized document. Replacement is idempotent only when its expected
revision and complete requested document prove the already-current state.
Deletion is idempotent for the same tombstone. A stale revision fails without
mutation.

A base URL may identify at most one non-deleted source, and a registry id may
identify at most one non-deleted source. Create checks both constraints;
disabling does not release either coordinate, while the irreversible tombstone
does. Priority is used only for ascending presentation order; ties break by
`source_id`.

The persistence list port reads in ascending `source_id` order with an
exclusive `after_source_id`, explicit tombstone inclusion, and a limit in
`1..101`. The first application, CLI, HTTP, and Shell list is intentionally
unpaginated and exposes only non-deleted sources. At most 100 non-deleted source
records may exist; creation rejects before event append when that cap is
reached. Tombstones do not count toward the cap. The store may read a 101st
non-deleted row only to detect invariant drift; no continuation cursor or
unreachable 101st active authority is exposed by these surfaces.

## 3. Configured Base URL Normalization

The configured `base_url` input is at most 2048 ASCII bytes. The host trims
only outer ASCII whitespace and then rejects any remaining whitespace, control
character, NUL, or non-ASCII character.

The URL must:

- use lowercase-normalized `https` or `http`;
- contain a non-empty DNS host, IPv4 literal, or IPv6 literal;
- contain no user information, query, or fragment;
- have an empty path or exactly `/`;
- contain no trailing dot on a DNS host; and
- use an optional numeric port in `1..65535`.

DNS names are ASCII-lowercased. Unicode host names and IDNA conversion are not
admitted in v1. IP literals use their canonical textual representation, with
IPv6 enclosed in brackets. Port 443 for HTTPS and port 80 for HTTP are removed.
The normalized output is exactly:

```text
scheme://host[:port]
```

HTTP is accepted only for a custom source whose local command explicitly sets
`allow_insecure_http = true`. HTTPS always records
`allow_insecure_http = false`. No discovery response may change either value.

The normalized tuple `(scheme, host, effective_port)` is the source origin.
All registry protocol URLs below must retain that exact origin.

### Destination-address preflight

Immediately before each GET, the application runtime preflights the approved
destination host and effective port. A numeric host is parsed directly. A DNS
host is resolved through the host-owned injected resolver, and every returned
address must be a valid IPv4 or IPv6 address. Resolution failure, an empty
result, one invalid result, or one prohibited result rejects the request in
full. The resolver is an application-runtime dependency for testability; it is
not selected by a registry, plugin, Shell, HTTP request, or discovery document.

For IPv4, IPv6, and the mapped IPv4 address of an IPv4-mapped IPv6 value, the
preflight permits global, private, and loopback destinations. It rejects an
address classified by the host IP-address library as any of:

```text
unspecified
link-local
multicast
reserved
```

Loopback is an explicit permitted case even when the host library also marks
that same loopback value as reserved. For every other value, any prohibited
classification rejects the destination.

Private and loopback addresses remain admitted because LAN, workstation, and
enterprise-private registries are an explicit requirement. This classification
is therefore not a blanket public-Internet allowlist and does not isolate an
operator-approved registry from the private network.

The first transport uses `urllib`, which performs its own DNS resolution when
opening the connection. The screened DNS results are not bound to that socket.
This preflight is not DNS pinning and makes no DNS-rebinding-resistance or
complete SSRF-prevention claim. No response, error, or status may describe it
as such. A later transport that provides address binding may strengthen this
property without weakening the explicit source-authority and same-origin
rules.

## 4. Exact Anonymous Discovery Contract

The host performs one GET to:

```text
<base_url>/.well-known/branespace-registry.json
```

The response must have status 200, media type `application/json`, identity
content encoding, unchanged final URL, and at most 65536 representation bytes.
The host follows no redirect, consults no ambient HTTP proxy, and performs no
automatic retry. One monotonic five-second budget starts immediately before
destination preflight and is shared by destination preflight, connection/open,
and the bounded response-body read. The host supplies the remaining positive
budget before opening the connection and before each body read, then checks the
deadline again after every blocking phase and rejects a result that returns
late. The current blocking resolver and `urllib` operations cannot be forcibly
interrupted, however, so an overrun is detected only after such an operation
returns. This budget is not an absolute five-second upper bound on method wall
time.

The first protocol identity is:

```text
protocol          ai.branespace.registry
protocolVersion   1.0
```

The required discovery fields are:

```text
protocol
protocolVersion
id
name
origin
apiBaseUrl
catalogSnapshotUrl
publicKeys
capabilities
anonymousAccess
generatedAt
```

`origin` must normalize to the configured base URL. `apiBaseUrl` must be the
same origin with exact path `/api/registry/v1`; one final slash is accepted and
removed. `catalogSnapshotUrl` must be the same origin with exact path
`/api/registry/v1/catalog/snapshot`. These URLs admit no user information,
query, or fragment.

`name` is non-empty safe scalar Unicode bounded to 128 UTF-8 bytes.
`capabilities` contains at most 64 unique ASCII tokens, each matching
`[a-z][a-z0-9-]{0,63}`. These producer and consumer bounds are identical so a
document accepted by the published v1 registry contract is not predictably
rejected by Core or the Shell.

The discovery registry `id` must equal the immutable local `registry_id` when
probing an already-created source. Its `anonymousAccess` must be `true` for a
source to be created or browsed in this version. The bounded name,
capabilities, terms link, privacy link, and generation time are display or
compatibility metadata only. They do not mutate the durable source or enter its
identity digest. Unknown discovery fields are rejected by the exact v1 schema;
they are not silently trusted or retained as future authority.

A pre-creation source probe returns one closed authority candidate containing
only the normalized endpoints, protocol, anonymous-access mode, claimed
registry identity, and normalized key ids, statuses, and fingerprints. Bounded
display metadata named above may accompany the probe output, but is not part of
that candidate and is not confirmed or persisted as authority. Creation may use
the authority candidate only after the trusted local operator explicitly
confirms the exact candidate. This visible ceremony is the sole v1
operator-mediated trust-on-first-use path. It is admitted for a custom source
and for the exact host-curated official endpoint and registry id when the
application release does not carry a valid official pin. In the latter case it
pins only the operator-confirmed browsing identity: it is not an
application-release pin, publisher authentication, release authentication, or
package authority, and a prototype placeholder keeps both structural and
milestone acquisition gates closed. Probe success alone, a checkbox default,
page render, or later response never persists or changes trust. An
application-release official recommendation may instead provide its exact
coordinate and valid pin out-of-band without contacting the service.

## 5. Trusted-Key Normalization

One discovery/source document contains at most 16 keys. Each key has exactly:

```text
key_id
algorithm: ed25519
public_key
status: active | retired | prototype-placeholder
```

`key_id` is a non-empty ASCII token bounded to 128 bytes. Key ids are unique
within one document and sort by id. `public_key` must be canonical unpadded
base64url bounded to 683 ASCII bytes and whose decoded value is bounded as
below. The host rejects padding, noncanonical encoding, or a value that cannot
be decoded. The fingerprint is:

```text
sha256:<64 lowercase hexadecimal SHA-256 of decoded public-key bytes>
```

An `active` or `retired` Ed25519 key is exactly 43 encoded characters and
decodes to exactly 32 bytes. A `prototype-placeholder` may decode to 1 through
512 bytes solely to keep the
audited public prototype discoverable. Any placeholder forces
`acquisition_ready = false` and can never authorize package, manifest,
descriptor, snapshot, or provenance bytes. This milestone performs no
acquisition even when every key is structurally active.

The locally pinned key document is authority. A remote key with an unknown id,
different decoded bytes, different fingerprint, or changed status is an
inspectable mismatch and never updates the local document.

## 6. Source Identity Digest

The host derives the source identity digest from strict compact sorted-key JSON
encoded as UTF-8. The envelope contains exactly:

```json
{
  "anonymous_access": true,
  "api_base_url": "https://registry.example/api/registry/v1",
  "base_url": "https://registry.example",
  "protocol": "ai.branespace.registry",
  "protocol_version": "1.0",
  "registry_id": "example.registry",
  "trusted_keys": [
    {
      "algorithm": "ed25519",
      "fingerprint": "sha256:<64 lowercase hex>",
      "key_id": "example-2026-01",
      "status": "active"
    }
  ]
}
```

Object keys are lexicographically sorted, separators are exactly `,` and `:`,
and no insignificant whitespace or ASCII escaping is added. Trusted keys sort
by `(key_id, fingerprint)` before encoding. The digest is:

```text
sha256:<64 lowercase hexadecimal SHA-256 of the exact UTF-8 envelope bytes>
```

`source_id`, kind, display name, priority, enabled state, revision, timestamps,
remote generation time, remote capabilities, and `allow_insecure_http` are not
in the envelope. Transport security remains committed by the scheme in both
normalized URLs; `allow_insecure_http` is the explicit admission flag for an
HTTP coordinate, not a second description of that coordinate.

The host derives the digest. Requests and remote documents may echo it for
stale-state checking but cannot choose it.

## 7. Catalog Query Contract

An explicit query against an enabled, successfully matched anonymous source
performs one GET to:

```text
<api_base_url>/plugins?q=<query>&page=<page>&pageSize=<page_size>
```

`q` is optional one-line scalar Unicode, normalized by the host and bounded to
128 UTF-8 bytes. `page` is an integer from 1 through 10000 with default 1.
`page_size` is an integer from 1 through 50 with default 12. The outbound names
are exactly `q`, `page`, and `pageSize`; values use canonical percent encoding.

The same status, media type, content encoding, final-URL, redirect, proxy,
retry, origin, and monotonic five-second budget rules and limitations as
discovery apply. The response is at most 1048576 representation bytes and
projects at most 50 plugin items.
One response outside either bound is rejected in full rather than truncated.

The first bounded HTTP and Shell item projection exposes:

```text
plugin_id
display_name
summary
current_version
release_channel
publisher_id
publisher_name
publisher_verification
trust_mode
verification
categories
```

Publisher, verification, and trust values are explicit remote claims even
though the projection keeps the protocol's established field names. An item
is not a Core `plugin.json`, source record, install candidate, or release
authority.

## 8. Failure And Availability Semantics

Missing, disabled, tombstoned, stale, insecure-without-opt-in,
authentication-requiring, duplicate-identity, mismatched-origin,
mismatched-registry-id, mismatched-key, malformed, oversized, timed-out, or
unavailable sources fail with one bounded source-scoped result. Response
bodies, public keys, full URLs beyond the normalized configured coordinates,
and remote strings are not copied into unbounded logs or errors.

No failure mutates the source, contacts another registry, queries the official
recommendation, retries automatically, or changes local plugin lifecycle or
runtime state. Browser cancellation is not rollback and does not prove whether
the one network request reached the configured service.

## 9. Acquisition Gate

`acquisition_ready` in this milestone is structural key readiness only: the
key document has at least one structurally valid active key and no prototype
placeholder. Retired keys neither make a source ready nor prevent readiness.
Disabling or tombstoning a source does not rewrite that structural inspection
fact. `acquisition_available` is `false` for every source, probe, and catalog
result in this milestone, regardless of record status, enablement, or structural
readiness. It may become true only after a later Accepted acquisition amendment
admits the required package and provenance contract. Neither value is permission
to acquire in this milestone. No URL or content returned by discovery or
catalog is followed for package bytes.

Remote acquisition remains denied until a later Accepted amendment supplies
all contracts enumerated by ADR-129. That amendment may strengthen or version
this metadata protocol, but it must not reinterpret a v1 placeholder, priority,
registry claim, or successful browse as package authority.
