# Local Shell Browser Binding V2 Contract

Status: Accepted normative companion to ADR-162

This companion fixes only the mechanical v2 contract incorporated by ADR-162.
It introduces no independent architecture choice. V1 handoff and reattachment
bytes remain governed by ADR-042 and are not reinterpreted here.

Amended by ADR-164 on 2026-09-05 and 2026-09-06 to fix the authority-generation
UUID as the issuing Core host-generation identity and to add the non-secret
supervisor-lifetime UUID required to distinguish child rollover from a full
installed Branespace restart. The second amendment adds one required v2 result
field but changes no credential or signing algorithm.

Owner-directed in-place amendment, 2026-09-21, under ADR-162: remove the initial
concurrent-presenter admission cap. Retention is bounded by credential expiry
and rate-limited issuance. This changes no proof, revocation, or durable binding
boundary and is not release-qualification evidence.

## 1. Fixed Identities And Limits

```text
credential schema
  shell.browser_binding_credential.ecdsa_p256.v2

browser authority generation
  shell.browser_authority_generation.v2

presenter session
  agent.run.web_shell_presenter_session.v2

binding brane type
  kernel.local_shell_browser_binding.v1

event source
  kernel.local_shell_browser_bindings

registration event
  kernel.local_shell_browser_binding.registered.v1

revocation event
  kernel.local_shell_browser_binding.revoked.v1
```

The implementation constants are tunable host policy, not persisted contract
values:

```text
challenge lifetime                         30 seconds
renewal response-loss readback lifetime   300 seconds
renewal response-loss readback records  1,024 per process
active bindings per installation           16
absolute presenter credential lifetime 28,800 seconds
live challenges per binding and operation   8
live challenges globally                  256
live registration grant per trusted launch  1
registration allocations per grant          4 per 60 seconds
challenge allocations per binding          32 per 60 seconds
outstanding pair launches per source         4
pair launch lifetime                       300 seconds
expired pair-result tombstone              300 seconds
pair launches per source                    16 per hour
request body maximum                    16,384 bytes
browser custody operation deadline        2,000 milliseconds
```

Quota rejection allocates no challenge and returns `quota_exceeded`. Expired
challenge records and their orphaned request indexes are removed eagerly under
the coordinator lock before admission. Quotas are enforced under the same
coordinator or SQLite transaction that owns the protected count; a prior
unlocked count is never admission.

There is no active-presenter count admission quota. Presenters are disposable
page authority, not conversations or a lifetime usage allowance. Closed pages,
reloads, browser restarts, and new bookmark opens cannot accumulate a count
that blocks a paired browser's later renewal. Every new presenter requires a
valid binding proof and rate-limited challenge allocation. Together with the
absolute credential lifetime, this bounds retained presenter material; expired
records are removed eagerly on issuance under the registry lock. Same-document
renewal replaces only its superseded presenter and never evicts another live
page's presenter. The active-binding quota applies separately to explicitly
paired browser profiles; ordinary opening and renewal create no new binding.

All host-generated identifiers are canonical lowercase RFC 4122 UUID strings.
Browser-generated `page_instance_id` and request identifiers use
`crypto.randomUUID()` and are validated the same way. All timestamps are UTC
RFC 3339 with exactly six fractional digits and terminal `Z`.

`shell.browser_authority_generation.v2.generation_id` is the issuing Core's
canonical host-generation UUID. It is stable for every renewal issued by that
Core generation and changes on whole-Core generation replacement. The fresh
per-renewal identities remain the presenter-session and renewal-request
identities. `generation_id` is non-secret currentness evidence and grants no
authority without the separately returned process-local bearer and presenter
material.

`shell.browser_authority_generation.v2.supervisor_lifetime_id` is a canonical
UUID4 generated once by the outer installed Web Shell supervisor. It remains
stable across every controlled Core/Shell child-pair replacement owned by that
supervisor and changes on a new outer supervisor launch. It is non-secret
recovery evidence, is never browser-selected or persisted by Core as durable
authority, and grants no authority without the separately returned bearer and
presenter material.
For a validated current authority result, `supervisor_lifetime_id`, not Core
`generation_id`, is the exact discriminator between a same-supervisor child-pair
rollover and a full Branespace restart.

## 2. Canonical Binary Signing Frame

Core alone constructs the signing input and retains an immutable copy with the
challenge. The browser treats the returned bytes as opaque.

The frame is:

```text
magic       28 literal ASCII bytes: BRANESPACE-SHELL-BINDING-V2\0
version      2-byte unsigned big-endian integer: 2
field_count  2-byte unsigned big-endian integer
fields       exactly field_count field records in the operation order below

field record
  name_length   2-byte unsigned big-endian integer
  name          name_length ASCII bytes
  value_length  4-byte unsigned big-endian integer
  value         value_length uninterpreted bytes
```

Names are the exact lowercase ASCII names below. A frame has no duplicate or
unknown field and no trailing byte. UUIDs, schemas, operation names, timestamps,
origin, target-browser values, reason codes, and authority scope are their exact
UTF-8 bytes. `nonce` is exactly 32 random bytes. `public_spki` is the exact DER
byte string; it is not base64 text inside the frame.

Registration field order:

```text
schema
operation
challenge_id
binding_id
installation_id
shell_origin
authority_scope
expires_at
registration_request_id
registration_grant_id
launch_presenter_session_id
credential_schema
public_spki
nonce
```

Renewal field order:

```text
schema
operation
challenge_id
binding_id
installation_id
shell_origin
authority_scope
expires_at
renewal_request_id
page_instance_id
nonce
```

Pairing field order:

```text
schema
operation
challenge_id
binding_id
installation_id
shell_origin
authority_scope
expires_at
pairing_request_id
page_instance_id
target_browser
nonce
```

Management field order:

```text
schema
operation
challenge_id
binding_id
installation_id
shell_origin
authority_scope
expires_at
management_request_id
page_instance_id
target_binding_id
reason_code
nonce
```

The `schema` value is `shell.browser_binding.signing_input.v2`. The `operation`
value is exactly `registration`, `renewal`, `pairing`, `inventory`, or
`revocation`. For inventory, `target_binding_id` and `reason_code` are empty
byte strings. For revocation both are non-empty and bound before challenge
allocation.

`signing_input_base64url` is the canonical unpadded RFC 4648 URL-safe encoding
of this exact frame. Decoding and re-encoding must reproduce the submitted
string exactly; `=`, whitespace, standard-base64 `+` or `/`, ignored bytes, and
noncanonical encodings reject.

## 3. ECDSA And Launch HMAC Proof

The durable browser credential is an ECDSA P-256 key generated with WebCrypto:

```javascript
crypto.subtle.generateKey(
  { name: "ECDSA", namedCurve: "P-256" },
  false,
  ["sign", "verify"],
)
```

The private `CryptoKey` is stored directly in IndexedDB and remains
non-extractable. The public key is exported as SPKI. Core accepts only a 91-byte
DER SubjectPublicKeyInfo whose algorithm OIDs are `id-ecPublicKey` and
`prime256v1`, whose point is an uncompressed on-curve P-256 point, and whose
parse-and-reserialize bytes are identical. Core stores its canonical unpadded
base64url encoding.

`ecdsa_signature_base64url` decodes canonically to exactly 64 bytes:

```text
r = signature[0:32] interpreted as unsigned big-endian
s = signature[32:64] interpreted as unsigned big-endian
```

Both scalars must satisfy `1 <= scalar < n`, where:

```text
n = FFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
```

Core converts `(r, s)` with `encode_dss_signature` and verifies ECDSA/SHA-256
over the retained signing bytes using `cryptography`. Parse, curve, canonical
SPKI, length, scalar, or signature failure returns only `proof_invalid`.

Registration additionally supplies:

```text
launch_presenter_mac = hmac-sha256:<64 lowercase hexadecimal digits>
```

The digest is HMAC-SHA-256 over the same retained signing bytes using the exact
one-time launch presenter key. Comparison is constant-time. ECDSA and HMAC are
both required and are verified only after atomic challenge consumption. The
HMAC is registration bootstrap proof, not a durable credential or fallback.

## 4. Common HTTP Boundary

All endpoints are relative to the stable Shell origin. The Shell proxy removes
any inbound `Branespace-Shell-Host` header, validates the browser request's
external `Host`, and injects exactly one trusted `Branespace-Shell-Host` value
for Core. Core requires that protected value and the configured exact `Origin`.
The header is never accepted on a direct Core listener from a browser.

Every endpoint below:

- accepts only its declared method;
- requires exactly `Content-Type: application/json` for a non-empty request;
- rejects a body over 16,384 bytes before JSON parsing;
- rejects duplicate JSON keys, non-objects, unknown fields, missing fields,
  wrong types, noncanonical identifiers, and noncanonical encodings;
- checks exact Origin and proxy-validated Host before challenge allocation,
  binding lookup that reveals state, mutation, or durable access;
- returns `Cache-Control: no-store` on every success and error;
- returns no CORS authorization header; and
- may require same-origin `Sec-Fetch-Site` as defense in depth but never treats
  it as authentication.

An endpoint marked **bearer required** accepts only ADR-040's exact single
`Authorization: Bearer <token>` form. An endpoint marked **bearer forbidden**
rejects an Authorization header so stale bearer behavior cannot accidentally
become part of renewal.

Proof completion atomically changes a live challenge to consumed before
cryptographic verification. Invalid proof, malformed signature, mismatched
binding, or wrong operation therefore cannot retry that challenge. A duplicate
proof for a consumed challenge returns HTTP 409 `challenge_consumed`. A Core
restart loses the in-memory challenge and returns HTTP 404 `challenge_unknown`.

## 5. Registration

### Create registration challenge

```text
POST /api/v2/shell/browser-bindings/registration-challenges
bearer required
binding proof not yet available
```

Request:

```json
{
  "schema": "shell.browser_binding.registration_challenge_request.v2",
  "version": 2,
  "binding_id": "UUID",
  "registration_request_id": "UUID",
  "launch_presenter_session_id": "UUID",
  "credential_schema": "shell.browser_binding_credential.ecdsa_p256.v2",
  "public_spki_base64url": "CANONICAL_UNPADDED_BASE64URL"
}
```

Success, HTTP 201:

```json
{
  "schema": "shell.browser_binding.registration_challenge_result.v2",
  "version": 2,
  "challenge_id": "UUID",
  "binding_id": "UUID",
  "registration_request_id": "UUID",
  "signing_input_base64url": "CANONICAL_UNPADDED_BASE64URL",
  "issued_at": "RFC3339_MICROSECONDS_Z",
  "expires_at": "RFC3339_MICROSECONDS_Z"
}
```

The server resolves a live unconsumed registration grant descended from the
exact trusted launch presenter. The first allocation binds that grant to the
complete request tuple. Later exact allocation retries may return the same live
challenge with HTTP 200. A changed tuple returns `idempotency_conflict`. If the
same durable registration is already committed, Core returns HTTP 409
`registration_committed`; the browser proceeds to renewal with that binding.

Every challenge is one-use. Replaying any proof, including an exact byte-for-byte
proof, returns HTTP 409 `challenge_consumed`. Where an operation below permits an
HTTP 200 idempotent result, the caller must first obtain and authenticate a fresh
challenge while reusing the same operation request identity; HTTP 200 never means
that a consumed proof is replayable.

### Commit registration

```text
POST /api/v2/shell/browser-bindings/registrations
bearer required
new-key ECDSA proof and launch-presenter HMAC proof required
```

Request:

```json
{
  "schema": "shell.browser_binding.registration_proof.v2",
  "version": 2,
  "challenge_id": "UUID",
  "binding_id": "UUID",
  "launch_presenter_session_id": "UUID",
  "ecdsa_signature_base64url": "CANONICAL_UNPADDED_BASE64URL",
  "launch_presenter_mac": "hmac-sha256:LOWERCASE_HEX"
}
```

Success, HTTP 201 for the first commit:

```json
{
  "schema": "shell.browser_binding.registration_result.v2",
  "version": 2,
  "state": "active",
  "binding_id": "UUID",
  "registration_request_id": "UUID",
  "installation_id": "UUID",
  "shell_origin": "http://127.0.0.1:PORT",
  "credential_schema": "shell.browser_binding_credential.ecdsa_p256.v2",
  "registered_at": "RFC3339_MICROSECONDS_Z"
}
```

Registration does not issue a fresh challenge after the durable commit. A lost
success response is recovered when the next exact challenge request returns
`registration_committed` and the browser proves ordinary renewal with its retained
pending key.

After both proofs pass, one `BEGIN IMMEDIATE` transaction rechecks the launch
grant, exact request tuple, installation identity, origin, active-binding quota,
and absence of a conflicting binding; appends the brane and registered event;
updates the projection; and consumes the registration grant. The durable unique
`registration_request_id` and `registration_grant_id` arbitrate races. One grant
can commit at most one binding. Exact duplicate readback performs no second
event or mutation. Conflicting reuse returns HTTP 409 `registration_conflict` or
`registration_grant_consumed`.

## 6. Bearer-Free Renewal

### Create renewal challenge

```text
POST /api/v2/shell/browser-bindings/{binding_id}/renewal-challenges
bearer forbidden
active binding required; proof follows
```

Request:

```json
{
  "schema": "shell.browser_binding.renewal_challenge_request.v2",
  "version": 2,
  "binding_id": "UUID",
  "page_instance_id": "UUID",
  "renewal_request_id": "UUID"
}
```

Success, HTTP 201, uses
`shell.browser_binding.renewal_challenge_result.v2` and contains exactly
`schema`, `version`, `challenge_id`, `binding_id`, `renewal_request_id`,
`signing_input_base64url`, `issued_at`, and `expires_at`.

### Complete renewal

```text
POST /api/v2/shell/browser-bindings/{binding_id}/renewals
bearer forbidden
active-binding ECDSA proof required
```

Request:

```json
{
  "schema": "shell.browser_binding.renewal_proof.v2",
  "version": 2,
  "challenge_id": "UUID",
  "binding_id": "UUID",
  "ecdsa_signature_base64url": "CANONICAL_UNPADDED_BASE64URL"
}
```

Success, HTTP 201 for first issuance and HTTP 200 for a same-process idempotent
readback authenticated by a fresh challenge carrying the same
`renewal_request_id`:

```json
{
  "schema": "shell.browser_binding.renewal_result.v2",
  "version": 2,
  "binding_id": "UUID",
  "installation_id": "UUID",
  "shell_origin": "http://127.0.0.1:PORT",
  "authority_generation": {
    "schema": "shell.browser_authority_generation.v2",
    "generation_id": "UUID",
    "supervisor_lifetime_id": "UUID4",
    "authorization_scheme": "Bearer",
    "authority_token": "CURRENT_PROCESS_SECRET",
    "presenter_session": {
      "schema": "agent.run.web_shell_presenter_session.v2",
      "presenter_session_id": "UUID",
      "presenter_session_key": "hmac-sha256:SECRET_HEX",
      "binding_id": "UUID",
      "page_instance_id": "UUID",
      "shell_origin": "http://127.0.0.1:PORT",
      "actor_id": "local.node.operator",
      "authority_scope": "CURRENT_CORE_DERIVED_SCOPE",
      "issued_at": "RFC3339_MICROSECONDS_Z",
      "expires_at": "RFC3339_MICROSECONDS_Z"
    }
  }
}
```

The result is retained only for a five-minute, 1,024-record-bounded
same-process response-loss readback and is purged by revocation. Expiry or a
newer renewal for the same binding and page tombstones the old request without
retaining its authority generation; a fresh proof for that tombstone receives
`expired`, never retired presenter material. Core rechecks coordinator health,
active binding, origin, challenge, and current authority scope after
proof verification and before atomically issuing both bearer and presenter.
The bearer and presenter key are page memory only. A newer renewal for the same
binding and page retires only that page's superseded presenter.

The `generation_id` in a successful renewal is the current Core host-generation
UUID defined above. The `supervisor_lifetime_id` is the current outer installed
supervisor lifetime defined above. Both values are retained exactly for a
same-process idempotent response-loss readback; neither is allocated anew for
first issuance or readback.

The browser bounds each complete recovery-renewal attempt. Transport-unknown
failure retains the exact `renewal_request_id` for the next attempt so the
same-process response-loss readback remains usable. A received protocol result,
including expiry, releases that request identity before a later attempt; an
expired readback tombstone is never retried indefinitely under the same id.

## 7. Binding-Proved Pairing

### Create pairing challenge

```text
POST /api/v2/shell/browser-bindings/{binding_id}/pairing-challenges
bearer required
active source binding required; proof follows
```

Request:

```json
{
  "schema": "shell.browser_binding.pairing_challenge_request.v2",
  "version": 2,
  "binding_id": "UUID",
  "page_instance_id": "UUID",
  "pairing_request_id": "UUID",
  "target_browser": "default|safari|chrome|firefox|edge"
}
```

The HTTP 201 result uses
`shell.browser_binding.pairing_challenge_result.v2` and contains exactly
`schema`, `version`, `challenge_id`, `binding_id`, `pairing_request_id`,
`signing_input_base64url`, `issued_at`, and `expires_at`.

### Create additional trusted launch

```text
POST /api/v2/shell/browser-bindings/{binding_id}/pairings
bearer required
active-binding ECDSA proof required
```

Request uses `shell.browser_binding.pairing_proof.v2` and contains exactly
`schema`, `version`, `challenge_id`, `binding_id`, and
`ecdsa_signature_base64url`.

Success, HTTP 201 first result or HTTP 200 idempotent readback authenticated by a
fresh challenge carrying the same `pairing_request_id`:

```json
{
  "schema": "shell.browser_binding.pairing_result.v2",
  "version": 2,
  "pairing_request_id": "UUID",
  "pairing_launch_id": "UUID",
  "trusted_launch_url": "SAME_ORIGIN_URL_WITH_FRAGMENT",
  "expires_at": "RFC3339_MICROSECONDS_Z"
}
```

The launch URL is never logged, persisted, returned by inventory, or available
to plugins. It creates one launch registration grant and expires with its
one-time handoffs. A proved readback after that deadline receives `expired`
instead of the dead URL. Pairing checks the source binding again after proof and
before issuance; bearer-only, revoked-binding, or cross-origin requests fail.
The trusted System > Browsers surface transfers this one-time URL only through
an explicit clipboard action. It never renders the URL or retains it in DOM or
component state; the user pastes it directly into the selected local profile.

## 8. Inventory And Revocation

Management challenge request schema is
`shell.browser_binding.management_challenge_request.v2` with exactly
`schema`, `version`, `binding_id`, `page_instance_id`,
`management_request_id`, `operation`, `target_binding_id`, and `reason_code`.
`operation` is `inventory` or `revocation`. Inventory requires both target and
reason to be empty strings. Revocation requires a canonical target UUID and one
reason from `user_requested`, `key_lost`, `origin_rebound`,
`installation_replaced`, or `credential_migrated`.

```text
POST /api/v2/shell/browser-bindings/{binding_id}/management-challenges
bearer required
active source binding required; proof follows
```

The result schema is `shell.browser_binding.management_challenge_result.v2`
with exactly `schema`, `version`, `challenge_id`, `binding_id`,
`management_request_id`, `operation`, `signing_input_base64url`, `issued_at`,
and `expires_at`.

Inventory proof:

```text
POST /api/v2/shell/browser-bindings/{binding_id}/inventory
bearer required
active-source-binding ECDSA proof required
```

Request schema `shell.browser_binding.inventory_proof.v2` contains exactly
`schema`, `version`, `challenge_id`, `binding_id`, and
`ecdsa_signature_base64url`. The bounded result schema
`shell.browser_binding.inventory_result.v2` contains `schema`, `version`, and
at most sixteen `bindings`. Each item contains only `binding_id`,
`credential_schema`, `shell_origin`, `lifecycle_state`, `registered_at`,
optional `revoked_at`, and optional observational `last_used_at`. It exposes no
SPKI, request/grant/event identity, presenter, challenge, secret, or scope.
The bounded inventory orders every active binding before the newest retained
revoked history, so historical rows can never hide an active binding from
management or origin-rebind revocation.

Revocation proof:

```text
POST /api/v2/shell/browser-bindings/{binding_id}/revocations
bearer required
active-source-binding ECDSA proof required
```

Request schema `shell.browser_binding.revocation_proof.v2` contains exactly
`schema`, `version`, `challenge_id`, `binding_id`, and
`ecdsa_signature_base64url`. The result schema
`shell.browser_binding.revocation_result.v2` contains exactly `schema`,
`version`, `revocation_request_id`, `binding_id` for the target,
`lifecycle_state: revoked`, `reason_code`, and `revoked_at`.

The first successful revocation returns HTTP 201; a readback authenticated by a
fresh challenge with the same request identity returns HTTP 200 without another
event. Self-revocation cannot request that readback because the source binding is
already inactive. A request-id conflict returns HTTP 409.
The coordinator serializes the final active checks and issuance cleanup with
the durable transaction. If post-commit cleanup cannot be proved complete, the
coordinator disables every binding-derived verification path until restart.

## 9. Error Contract

Every error body is exactly:

```json
{
  "schema": "shell.browser_binding.error.v2",
  "version": 2,
  "code": "CLOSED_CODE",
  "message": "BOUNDED_GENERIC_MESSAGE",
  "retryable": false
}
```

The closed codes and default statuses are:

```text
invalid_request                 400
schema_unsupported              400
authority_required              401
proof_invalid                   401
origin_mismatch                 403
binding_revoked                 403
pairing_not_authorized          403
not_found                       404
route_not_found                 404
method_unsupported              405
challenge_unknown               404
challenge_consumed              409
idempotency_conflict            409
registration_conflict           409
registration_committed          409
registration_grant_consumed     409
expired                         410
media_type_unsupported          415
host_misdirected                421
quota_exceeded                  429
coordinator_unavailable         503
```

Only `coordinator_unavailable` is retryable, and only after a fresh process
restart; the server still emits `retryable: false` while the current
coordinator is disabled so clients do not loop. `expired`, `challenge_unknown`,
and `challenge_consumed` require a fresh challenge, not replay. Errors contain
no key, signature, signing input, challenge internals, bearer, presenter,
grant, path, stack, SQL, or binding-enumeration detail.

## 10. Durable Projection And Events

Migration `0041` creates `local_shell_browser_bindings` with this logical
column contract:

```text
binding_id                TEXT PRIMARY KEY, canonical UUID
binding_brane_id          TEXT NOT NULL UNIQUE, FK branes(id), canonical UUID
installation_id           TEXT NOT NULL, canonical UUID
actor_id                  TEXT NOT NULL, exactly local.node.operator
shell_origin              TEXT NOT NULL, exact http://127.0.0.1:<port>
credential_schema         TEXT NOT NULL, exact ECDSA v2 identity
public_spki_base64url     TEXT NOT NULL, canonical 91-byte SPKI encoding
registration_request_id   TEXT NOT NULL UNIQUE, canonical UUID
registration_grant_id     TEXT NOT NULL UNIQUE, canonical UUID
registered_event_id       TEXT NOT NULL UNIQUE, FK events(id)
registered_at             TEXT NOT NULL, canonical event timestamp
lifecycle_state           TEXT NOT NULL, active|revoked
latest_lifecycle_event_id TEXT NOT NULL UNIQUE, FK events(id)
revocation_request_id     TEXT UNIQUE NULL, canonical UUID when present
revoked_event_id          TEXT UNIQUE NULL, FK events(id)
revocation_reason_code    TEXT NULL, closed reason when present
revoked_at                TEXT NULL, canonical event timestamp when present
last_used_at              TEXT NULL, observational timestamp when present
```

The lifecycle check requires all revocation fields null in `active` and all
non-null in `revoked`. Identity, installation, origin, credential, SPKI,
registration, and registered-event columns are immutable. Revocation is
terminal. Non-unique indexes support `(installation_id, lifecycle_state)` and
`(installation_id, shell_origin, lifecycle_state)`. There is deliberately no
origin or installation/origin uniqueness constraint and no unconditional
delete trigger.

The registered event payload is exactly:

```json
{
  "schema_version": 1,
  "binding_id": "UUID",
  "binding_brane_id": "UUID",
  "installation_id": "UUID",
  "actor_id": "local.node.operator",
  "shell_origin": "http://127.0.0.1:PORT",
  "credential_schema": "shell.browser_binding_credential.ecdsa_p256.v2",
  "public_spki_base64url": "CANONICAL_UNPADDED_BASE64URL",
  "registration_request_id": "UUID",
  "registration_grant_id": "UUID"
}
```

The revoked event payload is exactly:

```json
{
  "schema_version": 1,
  "binding_id": "UUID",
  "binding_brane_id": "UUID",
  "prior_lifecycle_event_id": "UUID",
  "revocation_request_id": "UUID",
  "reason_code": "CLOSED_REASON"
}
```

Event envelope identity and timestamp own `registered_event_id` /
`registered_at` and `revoked_event_id` / `revoked_at`. The projection is written
in the same transaction. Active quota is counted and enforced after
`BEGIN IMMEDIATE` and before registered-event append.

Rebuild obtains maintenance custody and fences the in-memory coordinator,
begins one immediate transaction, reads registered and revoked events in
canonical sequence, validates every transition and reference, deletes only the
derived projection rows, replays them, leaves `last_used_at` null, performs
foreign-key and projection readback checks, and commits. Failure rolls back the
old projection and keeps the coordinator unavailable. Ordinary application
paths never delete a binding row.

## 11. Installation Bootstrap And Control IPC

The bootstrap metadata file is a mode-0600 regular file beneath the home's
configuration custody and has exactly:

```json
{
  "schema": "branespace.installed_runtime.v1",
  "installation_id": "UUID",
  "shell_host": "127.0.0.1",
  "shell_port": 1,
  "initial_pairing_issued": false
}
```

`shell_port` is an integer from 1 through 65535. Creation uses a same-directory
temporary regular file, flush, file sync, atomic replace, and directory sync.
Symlinks, unknown fields, wrong ownership where available, permissive mode,
invalid identities, non-loopback host, and malformed bytes fail closed. The file
contains no binding, key, handoff, bearer, presenter, signature, scope, socket
path from an untrusted source, or Core target.

Under ADR-162's 2026-09-13 development amendment, explicit `serve --shell-url`
uses this same metadata schema and custody at the exact selected fixed
`127.0.0.1` port. It accepts only that same origin on later starts. Its v2
`supervisor_lifetime_id` is a fresh UUID4 per complete `serve` invocation;
ADR-164's 2026-09-25 amendment retains that lifetime and the Core listener across
controlled Core-child replacement. Vite remains externally owned and its
availability is not supervised. Plain `serve` has no such replacement guarantee. The Vite
proxy must enforce section 4 before forwarding. No v1 record or onboarding
state substitutes for initial v2 dual proof.

Vite composition remains explicitly development even with v2 recovery; an
installed Shell remains installed. Supervised development uses the same hold,
renewal and exact replacement verification. Under ADR-164, only a definite
unsupervised development manual-restart result may release its exact hold
without claiming runtime readiness. Ambiguous results and failed hold cleanup remain locked in both modes.

The per-home control endpoint is derived by trusted host code, permissioned for
the current OS user, and never taken from bootstrap input. Its framed protocol
has only `open`, `pair`, `origin_rebind`, `status`, and `shutdown` operations.
Every request and response is length-prefixed, versioned, bounded, closed, and
served serially by the runtime-lock owner. `open` returns only the origin.
`pair` returns or opens one short-lived trusted launch and requires an explicit
local user invocation. `origin_rebind` requires explicit confirmation, revokes
old-origin bindings before publishing the new bootstrap origin, and never
changes Core-owned user data.

The current implemented control transport is a mode-restricted Unix-domain
socket on POSIX hosts. A current-user-protected Windows named pipe remains a
later platform slice; the implementation fails closed there instead of claiming
equivalent custody. A running origin rebind revokes the exact old origin first,
then resets the initial-pairing marker before acknowledging success and exiting.
If that reset fails, the runtime stays available and explicit `shell.pair`
remains the recovery path. An offline rebind resets the marker before durable
revocation and port replacement. Both successful paths force fresh pairing.

The supervisor retains the already activated Shell and private Core listeners
when either child exits. It makes at most three whole-pair replacement attempts
in a rolling sixty-second window, never mints an initial launch during restart,
and terminates fail closed after the bound is exhausted.

## 12. Browser Custody And State

The v2 IndexedDB database and store names are fixed:

```text
database  branespace-shell-browser-bindings-v2
version   2

store     active-binding
key       installation_id

store     pending-binding
key       registration_request_id

store     managed-runtime-hold
key       scope, fixed value active-installed-binding
```

One record contains only `schema`, `version`, `installation_id`, `binding_id`,
`shell_origin`, `credential_schema`, the non-extractable private `CryptoKey`,
the public SPKI string, and bounded timestamps. Pending registration uses a
separate `pending-binding` store keyed by `registration_request_id` and never
silently replaces an active binding.

Database upgrade from version 1 to version 2 adds only
`managed-runtime-hold`; it preserves the existing active and pending binding
records. The hold store contains at most one exact state record. Its armed form
is:

```text
schema                    shell.managed_runtime_reconciliation_hold.v1
version                   1
scope                     active-installed-binding
binding_id                UUID
installation_id           UUID
shell_origin              exact installed loopback Origin
hold_id                   browser-generated UUID
supervisor_lifetime_id    UUID4 from the current authority generation
runtime_generation_id     UUID from the current authority generation
operation                 install | enable | disable | activate
plugin_id                 exact manifest-valid plugin identity
source_discovered         true, or false only for installed enable/disable
source_version            exact source version, or null with that exact absence
source_manifest_digest    sha256:<64 lowercase hex>, or null with that exact absence
installed                 boolean
lifecycle_version         exact version or null when uninstalled
lifecycle_state           installed | enabled | disabled | null when uninstalled
enabled                   boolean
activated                 boolean
```

The absent-source tuple is exactly `false`, `null`, `null` and is admitted only
for `enable` or `disable` of an installed lifecycle record. `install` and
`activate` always require the complete discovered-source identity. Verification
requires the fresh projection to preserve the exact submitted source identity;
for absent-source enable/disable it additionally requires
`runtime_loaded = false`, runtime state `null` or `skipped_not_activated`, and omission-complete
absence of an activated runtime identity.

Its full-product-restart recovery-notice form is:

```text
schema                           shell.managed_runtime_full_restart_recovery_notice.v1
version                          1
scope                            active-installed-binding
binding_id                       historical hold-owner UUID
installation_id                  historical hold-owner UUID
shell_origin                     exact installed loopback Origin
hold_id                          exact prior hold UUID
held_supervisor_lifetime_id      exact prior supervisor UUID4
held_runtime_generation_id       exact prior runtime-generation UUID
notice_id                        browser-generated UUID
recovery_supervisor_lifetime_id  exact recovering supervisor UUID4
```

Arming uses one read-write transaction over `active-binding` and
`managed-runtime-hold`. It first revalidates the complete active binding
custody, requires the state slot to be absent, mints a random `hold_id`, and
writes the exact pre-dispatch operation subject. A hold or pending notice blocks
another arm, so a sibling page never overwrites an existing record and does not
dispatch its mutation. The stable public command facade rejects direct
`installPlugin`, `enablePlugin`, `disablePlugin`, and `activatePlugin` calls;
the reconciliation controller alone dispatches one exact operation through the
captured raw session after the durable arm. Clearing uses the same two stores
and succeeds only for the exact active custody, `hold_id`, supervisor lifetime,
and held runtime generation. A late clear conflicts with a pending notice.
Unknown fields, malformed identities, incoherent lifecycle fields, ambiguous
records, failed transactions, and deadline expiry fail closed. Page suspension
or disposal does not delete either state.

After reload, the same supervisor lifetime and same runtime generation remain
locked. Page reload is not acknowledgment and cannot discharge the held
operation. The same supervisor lifetime plus a different runtime
generation may clear only after bounded runtime inspection proves the stored operation and
source/lifecycle subject using complete, non-truncated identity evidence. A
changed binding under the same supervisor lifetime remains locked. Every
post-invalidation renewal inspects the state slot before returning a usable
session. A sibling that does not own a same-supervisor hold receives
`managed_runtime_held`. After invalidation, custody-aware renewal keeps a
sibling in `RECONNECTING` with commands locked for one finite recovery-attempt
budget. Exhaustion preserves `RECONNECTING` and the command lock and publishes a persistent explicit
`Reload page` action without unlocking. Success after the owner clears the
record removes the guidance and refreshes current projections; reload bootstrap
may read-only verify a different generation or retain the existing full-restart
guidance. The sibling never adopts or verifies the owner's request.

A different supervisor lifetime atomically replaces the exact hold with the
notice record in the same read-write transaction. The transition revalidates
current active binding custody and requires the same exact Origin, hold UUID,
held supervisor UUID4, and held generation UUID. Historical binding and
installation identity deliberately need not equal the re-paired current
binding; they remain immutable evidence so revoked custody cannot permanently
brick the stable Origin. Authority may restore after the transition, but the
notice remains durable across reload, navigation, and a crash between commit
and paint. It is never consumed automatically. Explicit UI dismissal deletes
only the exact notice under current active custody, exact Origin, hold UUID,
notice UUID, and recovery supervisor UUID4. A stale tab cannot clear a newer
hold or notice. Ordinary absence of state surfaces no recovery notice, and the
recovery notice never claims that the earlier command outcome was verified.

The initiating page's reconciliation controller locks every protected stable
command facade while its hold exists; sibling lifecycle mutations are excluded
by the atomic state-slot arm, and a sibling renewal stays locked after
invalidation. A sibling non-lifecycle request admitted before Core begins
shutdown stays bound to the immutable old mounted generation and settles under
its existing contract. The browser store does not claim an Origin-global
admission cutoff; a stronger earlier cutoff would require a host-side admission
fence, not a time-of-check/time-of-use IndexedDB read before every command.

Activated readiness requires exactly one target entry in `activated_plugins`
whose manifest digest and nullable runtime-artifact revision match the exact
activation result or bounded response-loss readback. The inventory owner must
explicitly report `runtime_reconciliation_required = false`, proving canonical
activation matches the mounted release. Null or omitted correspondence remains
unknown; a mounted artifact cannot serve as its own canonical activation proof.
`loaded` additionally
requires a non-null exact artifact revision and `runtime_loaded = true`.
`skipped_no_runtime_entrypoint` requires `runtime_loaded = false` and permits
the exact activated runtime-artifact revision to be null or non-null; a non-null
revision may bind activated non-Python assets such as a view bundle and does not
claim a loaded Python runtime. Enable verification branches on the fresh
projection's `activated` value, never the pre-command value: activated requires
that exact readiness proof. A non-activated discovered-source projection
requires omission-complete `skipped_not_activated` absence proof; absent-source
enable/disable follows the exact null-or-skipped rule above.

Before Core commit, response loss leaves the key pending. The browser asks Core
whether the request committed and, when it has not, keeps the exact key,
`binding_id`, and `registration_request_id` pending until another explicit
pairing supplies a fresh launch presenter. Core may replace only the launch
grant of that unchanged pending intent and only after the prior challenge is
consumed or expired; a live prior challenge or any changed key or identity fails
closed. After commit, `registration_committed` or a successful renewal promotes
the exact pending key to active. Binding not found for an active credential or
key mismatch is definitive key loss and requires explicit pairing; the page
never generates a replacement credential as automatic recovery.

One browser controller owns the exhaustive authority states `UNPAIRED`,
`PAIRING`, `ACTIVE`, `RENEWING`, `RECONNECTING`, `SECURITY_FAILURE`, and
`DISPOSED`. Each document uses one fresh random `page_instance_id` and at most
one renewal promise; reloads and other tabs do not adopt an earlier document's
identity. Command-operation objects keep stable identity and read current
authority at invocation time. Transient loss switches composition to `LOCKED`,
suspends command and plugin bridges, retains views, and resumes them only after
renewal. Definitive loss switches composition to `SUSPENDED`, destroys
ephemeral authority, and tears down privileged ADR-153 contexts without
claiming durable browser layout.

The same transient renewal classification applies when a bookmark first opens
with a retained active binding: transport loss, consumed or unknown challenges,
expiry, and temporary allocation throttling wait and retry renewal with bounded
deadlines for each attempt and delay between attempts. Definitive key loss,
revocation, origin mismatch, and protocol or coordinator integrity failure remain
definitive. Initial recovery never replays a launch, registration, or application
effect, never manufactures a new binding, and does not claim to start Core at
machine login.
