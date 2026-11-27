# ADR-136: Contextual Artifact Agent Run And Model Inference Boundary

Date: 2026-08-23

## Status

Accepted

Clarified with ADR-159 on 2026-11-27. A file acquired for local preview remains
outside model input. The model can receive the acquisition receipt through the
existing tool exchange. Inspecting the bytes requires separate disclosure approval.

Amended by ADR-159 on 2026-10-02 only for additive unified-callable v4 model
presentation and correlation. Existing role ownership, approvals, grants, limits,
byte custody and historical packages retain their meanings.

Amended by ADR-159's owner-approved 2026-09-30 instruction-separation amendment:
additive contextual-tools v3 separates explicit Engine instructions from context
while retaining zero to eight optional artifacts and unchanged private custody,
encoding and egress checks. Old packages stay exact; no placeholder, omission,
new artifact authority or promotion of artifact content to instructions is added.

Amended by ADR-159's owner-approved 2026-09-26 exact-material acquisition
amendment for optional contextual-tools v2 Runs. A distinct registered acquisition
capability and separate exact read/disclosure reviews admit canonical acquired
inputs without widening existing execute packages, initial-input consent, model
encoding or uncertain-outcome semantics.

Accepted on 2026-08-23 after the owner required imported files and images to
be usable by durable Agentic session turns rather than remaining display-only
local artifacts.

Amends: ADR-004, ADR-071, ADR-079, ADR-081, ADR-116, ADR-132, ADR-134

Builds on ADR-042, ADR-065, ADR-088, ADR-103, ADR-105, ADR-126, and ADR-127.

Amended by ADR-138 on 2026-08-24 to admit the distinct
`agent.run.single_move.conversation_history.contextual.v1` profile. It combines
agent-owned earlier completed text turns with only the current turn's unchanged
attachment selection and egress rules, while requiring ADR-138's separate
history-egress grant. The existing contextual profile remains unchanged, and
no prior attachment is admitted.

Amended by ADR-145 on 2026-08-26. Artifact-authoring conversations now use a
persistent exact context-egress grant and bounded default completed-artifact
selection; the Web Shell's former second per-turn recipient checkbox is no
longer required for that family. ADR-145's 2026-08-27 amendment also permits
the trusted Shell to resubmit exact versions accepted by earlier completed
turns under the same bounded contract; Core does not discover ambient prior
attachments.

Facade alignment recorded on 2026-08-25: external providers use only the exact
closed `branespace.plugin_api.contracts.models.infer_contextual_v1` aliases
admitted by ADR-004. That import surface grants no artifact access,
materialization, egress authority, routing, compatibility, or native encoding
correctness.

Amended in place on 2026-09-05 after a durable local Ollama/Qwen turn inherited
exact UTF-8 source artifacts and the accepted image-only Ollama rule forced a
deterministic rejection despite the selected model's text-inference support. A
local Ollama-compatible provider may now offer one bounded native-prompt lane
that deterministically serializes exact strict-UTF-8 `text/*` artifacts when
the complete framed prompt is at most 262,144 UTF-8 bytes. Supported images
retain their existing native image encoding; an oversized prompt, binary,
malformed UTF-8, or other unsupported media rejects before provider access.
This changes no contract identity, artifact custody, authority, egress,
persistence, retry, or uncertain-outcome rule.

Amended by ADR-159 on 2026-09-06: only additive contextual_tools inference admits the closed tool exchange beside existing private artifact custody; old contextual packages, artifact bounds, request and egress scopes remain byte-exact.

## Context

ADR-132 admits bounded local artifact import but deliberately keeps the two
existing Agent Run profiles text-only. ADR-134 then admits durable background
session turns only for `agent.run.single_move.model_only.v1`. The product Shell
can therefore import and preview a selected file but must reject the turn,
because no accepted contract defines which exact artifact version may leave
local storage, how Core verifies and materializes it, or how a provider receives
it.

Changing `agent.run.request.v1` or `model.infer.request.v1` in place would make
existing provider, authority, and conformance claims false. Passing a browser
blob, host path, or unverified object id directly to a provider would bypass
artifact truth and model-egress policy.

The architecture admission gate is met. Durable Web Shell and CLI sessions are
concrete consumers; exact-version selection, materialization custody, provider
compatibility, egress confirmation, and recovery are long-lived cross-boundary
choices; widening v1, a new exact profile, provider-specific uploads, and
continued deferral are materially different alternatives; and the governing
artifact, model, Agent Run, session, provider, and authority owners are known.

## Decision

Branespace admits one additive attachment-aware Agent Run profile:

```text
agent.run.single_move.contextual.v1
```

It retains the one Job, one Run, one Move, and at most one bound leaf-model
attempt of ADR-116. It changes only the accepted input and bound model contract.
The existing `agent.run.single_move.model_only.v1`, its request bytes, bindings,
authority digests, provider requirements, and behavior remain unchanged.

The new profile accepts `agent.run.contextual.request.v1`, containing non-empty
text goal blocks and an ordered, bounded tuple of artifact-version selectors.
Selectors contain identities and bounded display metadata, never material
bytes, a host path, a secret, or a provider upload handle.

The profile binds one provider that explicitly declares the contextual Agent
Run requirement and one terminal model provider that explicitly claims the
new contract:

```text
model.infer.contextual.v1
```

That contract uses `model.infer.request.contextual.v1` and the unchanged public
`model.infer.response.v1`. Its request contains text plus host-materialized
artifact blocks. Reusing the response schema does not make either request
contract interchangeable.

### Durable Turn Attachment Selection

One accepted contextual turn creates one relation per selected artifact:

```text
core.conversation.turn.input_artifact_version
  turn     -> core.conversation.turn brane
  artifact -> core.artifact brane
  version  -> core.artifact.version brane
  content  -> exact content object
```

The positions are the submitted order. Core proves the existing
`core.artifact.has_version` and `core.artifact.has_content_object` graph before
turn acceptance. The accepted event and rebuildable turn projection retain the
exact four identities, position, content size, normalized display name, and
declared media type. They retain no bytes or path.

The first contract accepts at most eight attachments and at most 16 MiB of
exact material in aggregate. Every selected content object must still match
its SHA-256 identity and claimed size. Duplicate positions or repeated exact
version identities are rejected.

Direct and compatibility submissions continue to select the existing text-only
or contextual profile explicitly. Ordinary ADR-134 session turns select
ADR-138's history model-only profile without attachments and its history
contextual profile with one or more exact attachment selectors submitted for
the current turn. Under ADR-145, such selectors may name newly imported files
or exact versions from earlier completed turns. The latter reuses this
decision's exact selection, confirmation, materialization, compatibility, and
egress contract. Core does not discover ambient prior attachments, silently
discard attachments, or fall back to another execution profile.

### Explicit Recipient And Egress Confirmation

The local presenter shows the selected profile, exact model provider, model,
newly selected unsent attachment chips, and transcript-card controls for
completed contextual versions. A contextual turn command must carry a positive
attachment-egress confirmation bound into its idempotency digest and accepted
event. The confirmation means only that this turn may disclose the selected
exact material to the selected exact model provider under its current
authority and connection. It is not a reusable grant and does not authorize a
different provider, model, version, turn, tool, computer resource, or retry.

Local providers use the same explicit submission semantics even when their
registered data-egress class is local. A cloud provider still requires the
existing exact model authority; the turn confirmation never replaces it.

For ADR-138's combined history contextual profile, exact-turn attachment
confirmation also never replaces
`agent.run.conversation_context_egress_authority_scope.v2`. Core requires the
unchanged leaf-model grant, the distinct history grant, and the exact
exact-turn attachment confirmation before materializing their respective
inputs. Revocation or mismatch fails closed; Core does not omit one input class
or switch to either older profile.

### Core-Owned Verification And Materialization

The Shell sends selectors, never content bytes, with the turn submission. Core
revalidates the artifact/version/content graph, object digest, size, current
provider binding, contextual contract claim, exact model authority, and turn
confirmation after dispatch claim and immediately before provider custody.

Only then may Core read the bounded object and construct the transient
`model.infer.request.contextual.v1`. Each material block contains the sealed
identities, normalized media type and display name, and base64 of the exact
bytes. Material blocks exist only in operation-scoped memory. They are excluded
from event payloads, traces, logs, settings, errors, and durable projections.
The provider receives no object-store path or ambient read capability.

An implementation may avoid base64 copying behind the same exact contract only
after proving identical custody and bounds; it may not replace the selector
with a provider-owned upload id as canonical truth.

### Provider Encoding And Compatibility

Provider plugins translate the closed contextual request into their native
multimodal API. Compatibility is explicit and content-type-specific:

- an OpenAI-compatible implementation may encode supported images as image
  input and supported documents as file input;
- a local Ollama-compatible implementation may encode image media types that
  its selected model and API accept through the existing native image path;
- that local Ollama-compatible implementation may also offer one optional,
  bounded provider-native prompt lane for an artifact whose normalized media
  type begins with `text/` and whose exact bytes decode as strict UTF-8. The
  exact final native prompt after framing every text artifact, including every
  ordinary text block and separator, must be at most 262,144 UTF-8 bytes. This
  bound applies only to a contextual request containing at least one text
  artifact and is checked before requesting a connection or accessing provider
  or model metadata. An oversized prompt returns the known sanitized
  `request_rejected` failure. The provider never truncates to meet the bound;
- within that bound, native prompt framing is deterministic, retains artifact
  order, normalized display name and media type, and every decoded Unicode
  scalar value, and performs no normalization, newline rewriting, lossy
  replacement, truncation, or omission;
- a text-artifact-only Ollama request requires the selected model's existing
  text-completion support but not vision support. Any supported image in the
  request retains the existing vision requirement. A binary or other non-text,
  non-image artifact remains unsupported even if its bytes happen to decode as
  UTF-8; and
- a larger text artifact or an attachment requiring arbitrary inspection is
  deterministically unsupported by this provider-native lane. Workspace-first
  inspection requires a separate additive Agent profile and authority boundary;
  this amendment creates no fallback or route to one; and
- an enterprise provider may implement its own encoding while claiming the
  same exact contract and preserving the sealed identities.

Amended 2026-11-23 for image input. A model provider uses exact model capability
evidence when available. If the selected model lacks vision, or the endpoint explicitly
rejects image input for that model before generation, the provider may continue once
using the original text and other supported inputs. It identifies the missing images
in model context. Input-specific validation errors, authorization failures, partial
results and uncertain outcomes do not qualify. The selected model, instructions,
tools and output constraints stay bound throughout. Prepared calls use ADR-071's
independently measured, digest-bound alternative. The conversation retains the
original artifact. A remote rejection follows the initial disclosure to that provider.

Other unsupported media, model incompatibility, malformed provider output, or a
changed contract claim fails the turn before claiming success. No provider may
silently replace an attachment with its filename, omit it, or describe it as
consumed when it was not transmitted.

The provider completes media classification, strict UTF-8 decoding, native
prompt construction, and required model-capability checks before initiating
its inference request. A deterministic rejection in that phase is a known,
sanitized provider failure and must not become `outcome_unknown`, even though
the host has already recorded metadata-only invocation intent. Once the native
request may have been dispatched into provider custody, an interrupted or
otherwise unprovable outcome remains uncertain; it must not be converted into a
known failure or retried automatically.

External provider artifacts import contextual contract objects only through
`branespace.plugin_api.contracts.models.infer_contextual_v1`. The leaf exposes
exact aliases and closed material bounds, not an artifact reader, object-store
handle, materializer, connection, secret, authority, route, or generic
invocation surface. Import success alone proves no compatibility, disclosure
admission, native encoding correctness, or successful materialization.

### Lifecycle And Recovery

Queued contextual turns are reload-safe because their selectors and local
objects are durable. A restarted worker revalidates and rematerializes them
before a first dispatch. Once provider custody may have begun, ADR-134's
`running -> outcome_unknown` crash rule remains unchanged; Core does not replay
the external call automatically.

Cancellation fences output publication but does not retract bytes already
sent. Operation-scoped material buffers and provider request bodies are
released when the attempt settles. The original contextual profile creates no
history context. ADR-138's separate combined profile adds bounded earlier text;
ADR-145 lets the trusted Shell also submit exact completed input/output versions
under this attachment contract. Core discovers no ambient prior artifact.
Neither profile creates a provider file-retention claim, remote deletion
guarantee, resumable upload, automatic retry, or computer-resource materialization.

## Alternatives Rejected

### Widen The Existing Text-Only Schemas

Existing exact contracts and authority scopes would acquire new egress meaning
without a new identity.

### Send Browser Blobs Or Paths Directly

That bypasses durable artifact selection, Core verification, reload recovery,
and provider authority.

### Treat Clicking Send As Ambient Future Consent

Consent must be bound to the exact turn, recipient, model selection, and
artifact versions, not retained as a browser-global flag.

### Let Every Provider Guess How To Handle Every File

Provider and model compatibility is real. Silent omission would produce a
successful-looking answer to a different request.

## Consequences

Durable Agentic session turns can consume exact imported images and files while
preserving local artifact truth, provider compatibility, explicit egress, and
the existing crash semantics. Text-only providers and profiles remain valid
and unchanged. ADR-138's combined history contextual profile reuses these
exact-turn rules; ADR-145 governs bounded completed-version reselection.
Provider implementations must explicitly claim and correctly encode the
contextual contract before the Shell enables attachment submission.
