# ADR-132: Local Artifact Import And Agent Attachment Boundary

Date: 2026-08-21

## Status

Accepted

Accepted on 2026-08-21 after the owner required file and image input in the
product Shell for real-world Agentic work.

Amends: ADR-040, ADR-065

Builds on ADR-116, ADR-122, ADR-123, ADR-126, and ADR-127.

Amended by ADR-136 on 2026-08-23 to admit one distinct contextual single-Move
Agent Run and model-inference contract over exact imported artifact versions.
The import operation and both pre-existing text-only Agent Run profiles remain
unchanged.

Amended by ADR-144 on 2026-08-26 to admit a separate Agent-authored artifact
output operation. Local import remains unchanged and does not acquire Agent
authorship, output provenance, or implicit contextual-use meaning.

Amended by ADR-145 on 2026-08-26. A locally imported file remains an explicit
composition action, but artifact-authoring conversations no longer require a
second recipient checkbox after the new exact context grant is active.

Amended by ADR-174 on 2026-10-11 for its designated service's separately
authenticated private import and retrieval. Personal local import is unchanged.

## Context

Human-directed Agent Runs commonly begin with documents, images, source trees,
or other local material. A browser-only `File` object is not durable
Branespace truth, while placing a host path in a goal does not give an agent
access to that file. Sending bytes directly from the Shell to a cloud model
would also bypass artifact identity, exact-version provenance, profile
compatibility, computer-resource binding, and model-egress authority.

ADR-065 already defines the durable shape of one material version:

```text
artifact --core.artifact.has_version----------> version
version  --core.artifact.has_content_object---> exact object
```

It deliberately deferred upload and import. ADR-116 and ADR-123 currently
accept only `agent.run.request.v1`, whose input is text. ADR-122 additionally
states that a host path or generated file is not an artifact and that computer
execution authority does not imply artifact persistence or materialization.

The architecture admission gate is met. The product Shell and CLI are concrete
consumers; import establishes durable artifact and exact-byte ownership and an
authority-bearing HTTP mutation; browser-only blobs, prompt path strings,
implicit model upload, and deferral have materially different trust and
recovery consequences; ADR-065 explicitly deferred the choice; the decision is
independent of one provider or endpoint; and artifact, object-store,
application-service, CLI, HTTP, and Shell ownership are known.

## Decision

Branespace admits one bounded, trusted-local **artifact import** application
operation. It turns one exact local byte sequence into the existing canonical
ADR-065 graph. It does not attach the artifact to an Agent Run or grant any
provider or computer resource access to it.

### Canonical Import Result

One successful import performs this order:

```text
validate bounded local input
-> publish exact bytes to the content-addressed local object store
-> append generic brane and relation facts in one database transaction
-> return the new stable artifact and version identities
```

The transaction creates exactly one `core.artifact`, one
`core.artifact.version`, one `core.artifact.has_version` relation, and one
`core.artifact.has_content_object` relation to the lowercase SHA-256 object
identity. It uses the generic brane/relation events already accepted by
ADR-065. This decision introduces no artifact-specific mutable table, current
version pointer, or event type.

An object write may precede a database failure. In that case the content object
is unreferenced substrate and must not be reported as an imported artifact.
The graph transaction is the artifact truth.

### Bounded Input And Metadata

The first operation accepts one regular local file or one browser-selected
blob per command with these closed bounds:

- at most 16 MiB of exact content;
- a display name of 1-255 UTF-8 bytes, in NFC form, with no path separators,
  control characters, padding, or `.` / `..` pseudo-names; and
- one syntactically valid, parameter-free media type of at most 127 ASCII
  characters, defaulting to `application/octet-stream`.

The display name and media type are bounded operation metadata returned to the
initiating local surface. They are not durable artifact type, exact-content
truth, extension trust, format validation, executable trust, or a contextual
attachment role. No filename or host path is placed in a URL, event, relation,
ordinary setting, or object identity by this operation.

The CLI reads only an explicitly selected regular file. It rejects symbolic
links, non-regular files, oversized files, and identity or size changes during
the read. Import performs no archive expansion, content sniffing, rendering,
parsing, malware claim, or executable admission.

### Trusted HTTP Command And Idempotency

Authenticated local HTTP admits the same application operation as the CLI.
Bearer verification and exact idempotency-key validation happen before the
body is read or local state is touched.

The HTTP request uses one bounded binary envelope: a four-byte big-endian
metadata length, one duplicate-key-rejecting UTF-8 JSON metadata object, and
the exact remaining content bytes. The envelope is not multipart, base64, or a
generic upload endpoint. Core rejects unsupported content types, encodings,
metadata, and oversize before import.

The bounded ADR-040 registry scopes idempotency to the artifact-import command,
`local.http`, and the process authority scope. Its request digest covers the
validated display name, media type, content size, and exact content-object
digest, never the raw bytes. A completed record may retain only the created
artifact identity as bounded operation metadata. Matching duplicates never
create another artifact; conflicts never write an object or graph fact.

If Core cannot prove whether graph commit or idempotency finalization
completed, the record remains `in_progress` and the Shell does not retry
automatically. The operator inspects durable graph state before any deliberate
new import.

### Attachment Is A Separate Profile Contract

Import does not widen `agent.run.request.v1`. The current
`agent.run.single_move.model_only.v1` and
`agent.run.sequential.trusted_host.v1` profiles remain text-only. Their
requests, model egress, computer-resource authority, and durable lifecycle are
unchanged.

The product Shell may expose a file/image picker and display imported local
artifacts. When the selected profile cannot consume artifacts, it must say so
and prevent a submission that would imply otherwise. It must not append host
paths to the goal, inline bytes into text, silently send content to a provider,
or claim that an agent can see the file.

A usable Agent attachment requires a later accepted, versioned profile that
defines at least:

- the contextual Run-input relation or sealed artifact-version selector;
- exact materialization into one bound computer resource, or exact
  multimodal-model encoding;
- recipient, content, and provider-specific egress approval;
- lifecycle, cleanup, cancellation, recovery, and restart semantics; and
- behavior for unavailable, changed, corrupt, unsupported, or untrusted
  content.

Computer execution authority alone never supplies those semantics.

### Managed Private Material

ADR-174's designated service may admit the same bounded import under an explicit
managed command descriptor and versioned contract. The human deliberately sends
the selected bytes to that service; joining a context never uploads local material.
ADR-173's current principal and private space own the resulting artifact graph.
Bytes have protected service-volume custody, not implicit custody on every node.
Graph creation, ownership and the principal/history-scoped import receipt commit
together. An uncertain acknowledgement requires inspection of the same receipt;
it is not permission to import again automatically.

Exact-version retrieval proves current service, history, membership, ownership
and canonical artifact/version/content relations before bounded byte access.
Neither a content digest nor an earlier response grants access. Conditional
requests cannot bypass those checks. This operation admits no rendering, search,
Agent attachment, model egress or computer access. Existing profile-specific
attachment and effect contracts still govern those separate uses.

## Alternatives Rejected

### Keep Files Only In Browser Memory

This loses artifact identity and exact-version provenance on reload and makes
the Shell a competing truth owner.

### Put Host Paths In The Goal

A path is neither content nor authority. It is ambiguous across resources and
encourages unsafe ambient filesystem access.

### Upload Directly To The Selected Model Provider

This bypasses local-first artifact truth and collapses provider egress with
Run admission. It also cannot serve local models, enterprise plugins, or
computer-bound agents consistently.

### Pretend The Existing Text-Only Profiles Accept Attachments

Changing an exact request schema in place would make existing profile
authority and conformance claims false.

## Consequences

Users can create durable local artifacts from CLI and the product Shell without
cloud transmission. HTTP and CLI consume one application operation, exact
bytes remain content addressed, and the UI can honestly distinguish imported
material from material available to a Run. The first milestone intentionally
does not make the existing Agentic workspace attachment-capable; a new exact
profile is required before imported files can influence an Agent Run.
