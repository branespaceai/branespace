# Profile-Bound Agent Tools v1 Contract

The owner-approved 2026-11-12 in-place amendment in ADR-159 governs bounded host-only observation reuse; all effect/disclosure checks in this contract remain fresh.

Date: 2026-09-06

Status: Accepted normative companion to ADR-159

This document fixes the mechanical contracts incorporated by ADR-159. It has
no independent architecture authority. Implementation and release eligibility
require separate conformance evidence. The owner-approved 2026-10-25 pre-public
cutover replaces fixed semantic context limits in the model packages below.
Fresh-binding vectors use the revised package and selection identities; stored
facts and grants are neither migrated nor transferred to those selections.

## Contract rules

### Live workspace app tools (2026-11-23)

An opt-in workspace view binds the names `describe` and `propose` to two
distinct contracts declared in its own plugin manifest. Their identities,
schemas and semantics participate in release verification. There is no default
app or model. A presenter opens a conversation using the verified mount, release
and document epoch. Core supplies the new private conversation identity. Reopening
the pane for that same live document returns its chat. Document review and
signed acceptance require that exact ownership before recording any sharing fact.
Before a Run can expose either operation, trusted presentation
and current capability policy must admit the exact app release, mount, document,
conversation, Profile, recipients and scopes. A Run rejoins these facts on every
dispatch and result disclosure. Model-controlled fields cannot select the
mount, conversation, Run, capability, destination or document.

Before admitting live data, record the conversation's exact approved model
and downstream recipients. This history scope survives a closed window, a
changed Profile and a restart. Before a later history release, compare the
actual recipients with recorded decisions. Show each new recipient together
in one review and wait for acceptance. A cancelled or stale review releases
no data. A history decision provides no access to a live window.

A request has one live correlation and deadline. A description may page data
using an opaque document revision. A proposal includes the revision it read and
may replace only the identified current preview. Rejected proposals are bounded
observations for the next model round. Accepted proposals are transient app
previews. Applying and saving are independent human actions. An edit or change
of document invalidates stale work. Losing a window settles undispatched calls
without effect and keeps an unacknowledged dispatch uncertain. Reopening an app
does not resume it. All checked values fit the existing tool argument and result
budgets. Unattached chats retain their original request and catalogue.

### Editable guidance and temporary debugger capture (amended 2026-09-30)

Engine guidance is ordinary plugin-declared settings, with optional planning and
response guidance bounded to 8,192 Unicode scalar characters each. Field names
belong to the plugin; for example, `planning_guidance` and `response_guidance`
are not Core dispatch keys. Absent overrides use the declared defaults; explicit
custom values and reset-to-default follow the existing settings/CAS path.
The inert settings presentation annotation `x-branespace-ui: "multiline"` admits
generic multiline editing, not a capability-schema extension or runtime authority.
The whole declared settings schema, including presentation annotations, retains
the existing 65,536-byte canonical limit. `title`/`description` are Unicode scalar
strings; `default` must validate against its cleaned node schema but is never
inserted into the saved settings value. Only an object-property string schema
without an enum may declare `multiline`; other values/locations reject. Admitted
presentation metadata is validated then stripped before existing closed schema
validation; unsupported keywords still reject. Existing model-selector annotations
keep their exact meaning. Optional inherited guidance remains absent until edited;
default inspection is not an implicit settings write.
The complete effective instruction remains inspectable through captured requests;
fixed protocol instructions remain Engine-authored. Current settings-revision and
prepared/current authority fences remain unchanged, including active work. No
next-Runs-only exemption, Profile rewrite, new prompt registry, automatic grant,
or shared instruction change for compatibility passthrough handlers is admitted.

The authenticated local operator may enable capture for exactly one
`(preset_id, preset_revision)` pair for a 15-minute process-owned lease. It is
disabled by default. Only future model callbacks matching that exact pair are
eligible, including callbacks in an already active matching Run. Enabling does
not recover prior calls, re-prepare a Profile or invoke a provider. Distinct
revisions and concurrent sessions never substitute for one another.

Each immutable snapshot expires 15 minutes after capture. The whole process
retains at most 64 entries and 16 MiB of captured material; one snapshot is at
most 1 MiB, excluding artifact bytes because artifact bytes are never copied.
Admission evicts oldest entries as needed. An oversized request yields only
identity/omission metadata, never truncated text presented as exact. Expiry uses
elapsed time and reads cannot extend leases or retention. Access rejects expired
copies immediately; a server-lifespan timer also prunes idle expired copies on a
best-effort basis. Event-loop scheduling and memory reclamation are not secure
erasure or an exact physical-removal deadline. Disable removes the
matching lease and its entries. Clear removes buffered entries while leaving
capture enabled, so subsequent callbacks may create new entries. Recording,
clear and disable are synchronous and linearized under bounded process-local
locking; no asynchronous queue, pending capture or per-Run sink can repopulate
cleared data. Shutdown/restart drops every lease and snapshot. Capture errors,
capacity pressure, reads and clearing never change execution or settlement.

A snapshot carries exact scalar identities for Profile revision, Job, Run,
session, turn, model Move/call ordinal, model contract, provider/plugin and model.
It may copy only already validated portable instructions, input text, generation,
tool definitions, tool exchange, actual instruction/context layout references
and completed Memory Move linkage. Artifact contributions contain only admitted
immutable metadata/references. Missing identifiers or fine-grained contributor
origins are explicitly unavailable, never inferred from text markers, current
source, skill availability or a different Run. Capture is labelled
`prepared_not_sent`: it proves neither transmission, provider acceptance nor
success. It contains no settings snapshots, credential-context values,
authentication headers, provider-native wire payloads, artifact data or live
opaque handles. Ordinary request text may contain private user content; this
boundary makes no semantic secret-redaction or malicious-plugin-containment claim.

Execution custody still erases at its existing terminal/cancellation/loss
boundaries; only this separately enabled diagnostic copy has the finite lifetime
above. Durable selections and receipts remain content-free with their existing
false payload-persistence flags. No database, content object, log, telemetry,
snapshot export, new service, worker protocol, replay or provider effect is added.
An authenticated owner-validated graph query may project canonical execution
metadata and these optional observations through generic typed facts. Profile
configuration, actual Run/model-call contributions and architectural ownership
are distinct graph meanings. Shell renders them without concrete-plugin branches;
missing capture remains unavailable rather than reconstructed or dispatched.
History inspection is bounded to 20 recent Runs and the first 256 Moves per Run,
with an explicit limited-history flag. Request detail outside that Move prefix
is unavailable even if its independent capture has not expired; the snapshot
capacity does not enlarge the canonical history window.

### Unified callable model representation (amended 2026-10-02)

Only `agent.run.sequential.conversation_contextual_function_tools_trusted_host.v4`
uses `model.infer.contextual_tools.v4`, semantic profile
`model.infer.semantics.contextual_tools.v4`, request
`model.infer.request.contextual_tools.v4`, and response
`model.infer.response.tools.v2`. Agent request
`agent.run.request.sequential_conversation_contextual.v4` and provider result
remain byte-exact. Model request fields equal v3 with schema_version 4; model
response fields equal tools v1 with schema_version 2 and the proposal limit below.
Instructions, current goal, optional accepted artifacts and model selection keep
v3 custody. Assistant output in v4 is final text, never an effect-action envelope.

The ordered six-field definitions retain the exact saved `tool_0001` through
`tool_0032` definitions/digests. At most five host-bound native definitions use
`operation_0001` through `operation_0005`; the provider contract assigns these
aliases no operation meaning. The catalogue has at most 37 entries, ordered
lexically by unique alias, with at most 1 MiB canonical encoded definition bytes.
Each native schema is a canonical closed object schema, at most 16 KiB, using the
existing closed capability schema language with every string/array explicitly
bounded, string lengths at most 524288 and arrays at most 256 elements. The
schema digest uses `agent.operation.arguments_schema.v1`; its five non-digest
definition fields use `agent.run.sequential.bound_operation_definition.v1`.
Both use the existing SHA-256 over canonical JSON `{protocol, value}` convention.
Saved schemas and six-field definition semantics are unchanged.

`agent.tool.unified_definition_set.v1` hashes exactly
`{saved_profile_tool_binding_set_digest, agent_run_binding_digest, tool_definitions}`
under the same convention. The first two are exact digests, the second commits
the host's Run binding including retained roles. A model request validates digest
syntax; only trusted host preparation proves those coordinates and membership.
No Engine or model-provider supplied route, resource or authority is admitted.

One `tool_exchange` retains existing proposal/success/failure field shapes and
schema_version 1, ordered unique correlations, complete proposal/result pairs,
standalone rejected-proposal observations and stop semantics. Complete history
is admitted against the exact resolved model budget. Saved aliases retain their
65536-byte argument/result and schema limits. Native arguments admit at most
524288 UTF-8 bytes and native canonical JSON results at most 3145728 UTF-8 bytes.
The generic model response proposal admits up to 524288 argument bytes; Core
independently enforces the selected alias's schema/limit before any effect.
Native successes are canonical JSON typed owner observations, never artifact
bytes; native failure frames remain closed, content-free and terminal (`stop`).
A proposal-stage malformed rejection retains the existing bounded recovery rules.
Uncertainty is not an exchange success or known failure and permits no replay.
Per-entry byte bounds are resource bounds, never new per-owner invocation authority.

The public model leaf is
`branespace.plugin_api.contracts.models.infer_contextual_tools_v4`; it exports
request/response/proposal values and catalogue/schema validation helpers. The
optional Engine SDK `agent_tool_execution_context_v1.unified` returns a typed
`ValidatedOperationProposal(operation, arguments, model_call_id)` for native
roles. It is consumed by its exact existing bound callback, with unchanged
arguments and a single pending proposal; unrelated callbacks cannot consume it.
The instruction-aware inference operation remains the only v4 model callback;
its existing model_input_selection.v3 instruction/context lineage is reused.
Plugin proposals retain their opaque saved-tool handles. Provider adapters see
one catalogue and correlated exchange, map representation locally and return no
native call IDs. Mixed/multiple proposals reject wholly before dispatch.

### Optional provider argument normalization (clarified 2026-10-03)

`branespace.plugin_api.runtime.agent_tool_contributions_v1.model_arguments`
exports only `normalize_tool_arguments_json(raw: str, *, max_bytes: int) -> str`
and `ToolArgumentsJSONError`, a content-free `ValueError` subclass. This pure,
optional provider SDK has no I/O, model calls, schema discovery, authority or
effect dispatch. It is not installed in Core's proposal-admission parser.
OpenAI native argument strings and Ollama string-valued native arguments are
concrete consumers; already parsed provider objects keep their existing path.

The caller must first prove one complete native response containing exactly one
function proposal. Mixed output, multiple calls and incomplete response status
remain malformed evidence. The helper consumes one complete object document;
it never extracts a prefix or combines documents. `max_bytes` is an exact integer
from 1 through 2097152 and bounds strict UTF-8 input and output. Object-root depth
starts at zero and is at most 64; at most 65536 keys and values may be visited.
Each provider selects a bounded native-representation limit within that ceiling.
A reversible codec may expand native bytes, such as explicit omission sentinels;
the decoded portable response and selected-tool arguments retain their original
byte limits. The SDK ceiling grants no larger decoded value or effect authority.

Only these lexical changes are admitted: quoting object keys that match
`[A-Za-z_$][A-Za-z0-9_$]*`, removing a trailing comma immediately before an
already present object/array closing delimiter, and removing one sole enclosing
plain or `json` Markdown fence. JSON whitespace surrounding the document or
fence may be removed. String and numeric lexemes, key order and internal
whitespace otherwise remain exact. The result is JSON text, not a canonical
value or schema-admitted proposal. No defaults, value coercion, field omission,
key renaming, fabricated delimiter, partial-value completion or schema inference
is permitted. Duplicate decoded keys, including collisions after key quoting or
Unicode-escape decoding, reject. Comments, concatenated documents, truncation,
non-JSON literals such as `NaN`/`Infinity`, invalid Unicode and unknown material
reject with a content-free error; argument fragments never become diagnostics.
For example, `{x:123,}` may become `{"x":123}`; `{x:123}{x:123}` and `{x:123`
both reject, without a dispatched prefix or guessed closing delimiter.

Strict native schema codecs remain provider-private and reversible. An optional
original property that cannot contain null may use a required native nullable
property whose null exclusively means omission; decoding restores that exact
omission before the portable proposal. Required values, explicit nulls, nested
objects/arrays, enums and constants retain their original meanings. An optional
null-valued property cannot use the same sentinel for absence and present null;
an ambiguous codec is unavailable. The same exact codec maps retained argument
exchange back to the native representation without changing Core's transcript.
Original definitions, schema/digest checks, package bytes and compatibility,
duplicate-key rejection, approval arguments and selected-owner validation stay
unchanged. Failure grants no provider retry, fallback, effect or extra budget.

The Engine retains ownership of bounded model correction for proved no-effect
proposal failures and its private consecutive-correction limit. Exhausting that
limit leaves only finalization and the existing required completion review,
within the captured model allowance. This never relaxes stop recovery or retries
a dispatched or uncertain effect. A correction that produces no valid final
response can still fail the Run; no unchecked draft substitutes for mandatory review.

## Explicit instruction selection (amended 2026-09-30)

Only additive `model.infer.contextual_tools.v3`, semantic profile
`model.infer.semantics.contextual_tools.v3`, uses request schema
`model.infer.request.contextual_tools.v3` with integer `schema_version=3`.
It adds required `instructions` to the exact contextual-tools v2 request fields.
Instructions contain Unicode scalar values and are not whitespace-only. No
stripping, normalization or truncation occurs. Instructions and the complete
input use the resolved model budget, without a fixed byte or block ceiling.
Input retains nonempty text and zero to eight genuine artifacts, with unchanged
per-artifact bounds and custody. Definitions,
exchange, generation, model and metadata keep their existing validation. The
response remains exact `model.infer.response.tools.v1`; no role array, native
payload, reasoning token or provider continuation field is added.

The matching new Agent package and execution profile is
`agent.run.sequential.conversation_contextual_function_tools_trusted_host.v3`,
with semantic profile
`agent.run.semantics.sequential.conversation_contextual_function_tools_trusted_host.v3`.
It reuses exact `agent.run.request.sequential_conversation_contextual.v4` and
`agent.run.provider_result.v1`. Its model binding is exclusively the new v3
model contract. All contextual-tools v2 retained roles, permission requirements,
approved acquired-artifact custody and result settlement apply unchanged.

The optional SDK module
`branespace.plugin_api.runtime.agent_model_input_v2` exports only
`AgentModelInputContextV2`. Its keyword-only operation is
`invoke_bound_instruction_tool_model_inference(instructions, layout, generation, transcript=None)`.
`instructions` is a nonempty tuple of explicitly selected, current-worker
transient handles; `layout` retains the existing ordered context-handle tuple.
Instruction handles are unique and disjoint from context handles. Base and
Memory handles cannot appear in instructions. A transient handle alone confers
no instruction status; the trusted installed Engine must author and explicitly
select the instruction text. Core validates custody and selection, not semantic
authorship or containment of malicious plugin code. Current goal, history,
Memory, skills, workspace, draft answers and tool evidence remain context.

The IPC operation is `tool_model_instruction_inference`. Its closed payload
fields are exactly `instructions`, `layout`, `generation`, and
`transcript_ordinal`. Instruction and layout references use the existing exact
handle-reference shape; original ownership, frame limits and transcript ordering
apply. It shares the existing model-call/proposal/result counters, pending-proposal
gate, callback result v2, callback error v2 and worker transport v2. Its callback
error role and IPC response operation are exactly `tool_model_instruction_inference`.
The v3 profile exclusively uses this operation; old profiles reject it and v3
rejects the flat/composed operations before any model effect. No second budget,
continuation lane, retry or fallback exists.

Core independently resolves both original selections and joins each with exactly
`"\n\n"`. The instruction join becomes only `instructions`; the context join
becomes one text input followed by unchanged admitted artifacts in their existing
order. Both pre-Move validation and dispatch use this exact materialization.
Completed Recall lineage, fresh transcript disclosure seals, current authority,
deadlines, deferred result custody and uncertain-outcome rules remain mandatory.
Planning and finalization both use the split: finalizer strategy is instruction
text, while a draft answer and execution dossier remain contextual input.
Providers map instructions to their native instruction channel on every call;
unsupported exact combinations reject before dispatch without flattening them
into ordinary input. Instruction text authorizes no routing, grant or effect.

The existing `kernel.agent.move.sequential_model_input_selection.recorded` event
admits only this profile's additive payload version below:

```json
{
  "schema_id": "agent.run.sequential.model_input_selection.v3",
  "schema_version": 3,
  "text_composition": "ordered_text.v1",
  "fields": [
    "schema_id", "schema_version", "invocation_id", "job_id", "run_id", "move_id",
    "agent_provider_id", "agent_provider_plugin_id", "execution_profile",
    "binding_digest", "authority_scope_digest", "memory_mode",
    "memory_recall_move_id", "layout_entries", "text_composition",
    "payload_persisted", "response_data_persisted", "instruction_entries"
  ]
}
```

This declares fields and fixed literals, not an event instance. `instruction_entries`
is nonempty; every entry has exactly `position`, `kind`, `handle_ordinal`, with
contiguous one-based positions and `kind=transient`. Its unique handle ordinals
are disjoint from transient `layout_entries`. All retained fields keep exact v2
validation, including completed Recall identity and both false persistence flags.
The unchanged model intent links this selection event; terminal integrity and
readback require the exact profile, version, Run, Move and original selections.
No raw instruction/context text, artifact bytes or opaque handle is persisted.
Historical selections v1/v2, callbacks and public package bytes are unchanged.
Explicit Profile replacement and existing permission review are required; there
is no automatic grant copy, active-Run rewrite or old-contract upgrade.

### Opt-in presentation result retention (amended 2026-09-28)

Content-free offers include the exact `source_binding_digest`; trusted renderer
consent and reads bind it along with conversation and release. ADR-153 v4 declares `tool_result_access` with exactly `provider_id`,
`capability_name`, `contract_reference` and `response_field`. Only a response
validated by that exact package and followed by acknowledged `succeeded`
settlement is eligible. Empty string opts out; otherwise the selected field is
a canonicalizable JSON object string of at most 32,768 UTF-8 bytes. The whole
result is never retained by this path. OAuth, MCP, non-contextual tools and
services with data egress are ineligible. Capture binds the immutable invocation,
conversation, view release, saved tool binding and content-object digest. Reads
revalidate the exact current source/service binding and renderer; payloads have
no execution or model authority. Missing, failed or uncertain settlements cannot
yield an offer. Presentation failure is independent of known tool settlement.

### Generic typed execution context (amended 2026-09-27)

This additive opt-in replaces the read-only execution restriction only for
explicitly declared typed tools. Arbitrary plugin-defined request and response
schemas remain ordinary exact ADR-117 packages; no SQL, record, business-status
or field-name interpretation enters generic tool admission. Existing typed-read,
OAuth and MCP paths, frozen v1 bindings and all public package bytes retain their
meaning. The new rules below take precedence only for execution-context tools.
The installed provider is trusted same-user code with `containment=none`.

An `AgentToolContractFamily` may additionally declare `execution_context`, an
inert closed mapping with these exact fields:

```json
{
  "schema_id": "agent.tool.execution_context.v1",
  "schema_version": 1,
  "host_services": []
}
```

`schema_version` is the integer 1, never a boolean. `host_services` contains
zero to eight distinct versioned `service_id` values, each in an exact object
`{service_id, scope}` whose `scope` is a canonical JSON object. The whole
descriptor is bounded to 32,768 canonical UTF-8 bytes. Its digest is
H(`agent.tool.execution_context.v1`, the complete descriptor). Registration
pins it to the provider's exact activated release and existing typed projection,
package and independent policy sidecars. A missing declaration never opts in.

The additive public leaf is
`branespace.plugin_api.runtime.agent_tool_execution_context_v1`, exporting only
`AgentToolExecutionContextV1`. The handler receives `(envelope, context)` and
returns its unchanged ordinary package response. The protocol has exactly
`invoke(service_id, payload)` and `complete(receipt)`; it exposes no registry,
storage, resolver, credential getter or ambient invoker. Both methods require
the exact live invocation and originating thread. Copying, serialization,
post-close use and cross-thread use reject. The host revokes the context before
durable settlement and on every callback exit; closing is not cancellation or
rollback and cannot recreate the context after restart.

`invoke` admits only an exact declared service with a host-prepared adapter.
The adapter validates its own closed scope and request/result schemas. Every
call checks current Run authority, grants and service-source fingerprint before
entry. At most 64 calls are admitted in one context; request and result each
have a 65,536 canonical UTF-8 byte ceiling in addition to service-specific
limits. There is no dynamic service discovery, nested general capability call,
implicit service selection, cross-plugin runtime import or per-business Core
adapter requirement. An empty service list supports arbitrary declared local
effects implemented by the provider under its exact registered contract.

`complete` accepts exactly `settlement`, `effect_certainty`, `failure_kind`,
`recovery`, and `diagnostic_code`, using the existing tool-observation closed
enums and invariants. Successful settlement requires null failure and diagnostic
and `recovery=engine_may_replan`; failed settlement requires an admitted failure
and closed diagnostic. A confirmed-effect failure requires `recovery=stop`.
No schema, invocation, actor, provider, authority or approval selector is accepted:
the enclosing host-created context supplies that identity. `complete` returns
no result and records one invocation-bound acknowledgement, never early durable
settlement. Duplicate completion and subsequent `invoke` reject. A normal
return still requires complete package/result validation and host settlement.

The acknowledgement is a trusted contract acknowledgement, not independent
side-effect proof or a containment claim. `no_effect` may describe a trusted
no-op but never lowers registered risk, effect floor or required approval.
Host adapter evidence is monotone: unknown dominates confirmed, which dominates
no effect. A provider receipt cannot erase a confirmed host effect or close
an unknown one. A well-formed `no_effect` receipt contradicting a confirmed host
effect becomes a failed confirmed-effect observation with `recovery=stop`, no
business result and no retry; it cannot silently become a successful receipt.
Missing or malformed acknowledgement, callback exception (including after `complete`),
lost dispatch/settlement acknowledgement or custody loss after possible dispatch
takes the existing `outcome_unknown` path. It never defaults to `no_effect`.
A bounded acknowledged known effect survives invalid/oversized business output
as a failed `response_invalid`, confirmed-effect, `recovery=stop` observation;
it supplies no business result or retry. Unknown evidence cannot use that path.

Execution-context tools require additive `agent.tool.binding.v2` saved records.
Their closed fields are the unchanged v1 fields plus
`execution_context_digest` and `host_service_bindings`; `schema_id` and integer
`schema_version` identify v2. Each service binding contains only `service_id`
and `binding_fingerprint`, in descriptor order with the same exact service set.
The array is bounded to 8,192 canonical UTF-8 bytes. The binding digest is
H(`agent.tool.binding.v2`, the complete record). Old v1 records, validators,
digest preimages and historical grants are unchanged and never auto-upgraded.
Binding-set, Agent-use and model disclosures commit the exact selected record;
changes require ordinary explicit selection and current exact grants.

The additive leaf `agent.tool.execution.authority_scope.v1` contains exactly
integer `schema_version=1`, `saved_tool_binding_digest`,
`execution_context_digest`, `host_service_bindings`, and `effective_policy`.
It uses the existing scoped-authority digest protocol. All service bindings are
prepared before Run creation; argument approval cannot mint a new leaf scope.
The Engine remains caller and grant holder. Registered leaf policy, the
providerless Agent-use gate, live exact grants, current release/source authority
and exact per-operation argument approval remain conjunctive. A descriptor,
service name or provider acknowledgement confers none of them. Physical and
regulated financial effects remain excluded.
Prepared service operations must fit the registered tool's risk, effect and
egress policy before dispatch. A read-only tool cannot acquire a mutation
service allowance and rely on post-effect receipt rejection as its guard.

Service preparation may inspect inert authority coordinates without dispatch
or grants; it does not read source records. Every selected dependency contributes
its exact authority fingerprint and egress classification. Mere optional
connection declarations do not classify a secretless local tool as remote.
Zero-service contexts admit local/no-egress execution only. A selected service's
actual egress must fit the tool's registered floor; remote backing cannot be
relabeled local. Changing the selected mode, connection, release or authority
scope invalidates prepared service authority. External coordinates retain their
revision and change-back fencing. Under the owner-approved 2026-10-04 ADR-150/159
correction, core-local coordinates keep the v1 `settings_revision` slot null;
ordinary settings saves do not create a new local dataset. Configuration leases
remain distinct from source identity. An existing local binding may retain its
exact historical fingerprint only after the owner reconstructs it from canonical
settings history with the same mode, release, declarations and operation scope.
Live dispatch checks the current canonical descriptor; no binding, leaf or grant
is rewritten by this compatibility check. Direct typed
static-secret access remains excluded; the execution context adds no credential
interface and does not replace ADR-160's OAuth context.

#### Optional same-plugin domain-record service

`domain.records.service.v1` is one host-composed adapter. Its scope is exactly
`{record_access: [{record_type_id, operations}]}` with at most 32 distinct types
declared by the exact provider plugin. Each nonempty operation array is a
distinct subset of `describe`, `query`, `read`, `create`, `replace`, `tombstone`.
There are no wildcards or caller-selected plugin/authority coordinates. The
service fingerprint commits the allowed operations, exact type declarations
and complete current selected-source authority. It uses existing ADR-150/154
commands rather than direct storage, SQL or a second record state machine.
The optional public helper leaf
`branespace.plugin_api.runtime.domain_records.service_v1` exports only
`DOMAIN_RECORD_SERVICE_ID` and `DomainRecordServiceV1`. The constant is the
service id above; the helper encodes the closed methods below over `context.invoke`
and grants no additional authority or direct host access.

The request grammar is closed per operation:

| Operation | Exact fields (besides `operation`) |
| --- | --- |
| `describe` | none |
| `query` | `record_type_id`, integer `limit` from 1 through 50, optional `cursor` |
| `read` | `record_type_id`, `record_id` |
| `create` | `record_type_id`, `document` |
| `replace` | `record_type_id`, `record_id`, positive integer `expected_revision`, `document` |
| `tombstone` | `record_type_id`, `record_id`, positive integer `expected_revision` |

Describe discloses only admitted schemas, references and display declarations.
Query returns the existing bounded display page and cursor; read returns a
canonical record with its document, or null. Mutations return canonical state,
record id, revision and corpus revision without host action identifiers. The
host chooses the actor, Engine caller, origin and fresh action UUID; a plugin
cannot borrow its own ambient grant or provide an idempotency selector.

Every operation rechecks the prepared selected authority and current Run policy;
the existing external-source grant is conjunctive with Engine Agent-use and leaf
grants. Full schema validation, immutable record versions, expected revision CAS,
transactional authority checks, remote idempotency and uncertain-outcome rules
remain with the existing record owner. Host-private effect evidence is retained
independently of plugin catches or replies. This admits no mirror, record writer,
database handle, connection secret or mutation bypass. Ordinary trusted CRUD
callers retain their existing defaults and semantics.

### Explicit Response-Construction Selection (2026-09-21)

The former saved-defaults amendment's combined Setting coordinate
`scope_type=app`, `scope_id=agentic_engine`, `key=run_defaults.v1` is retired from
live editing and request-default resolution. Its numeric values belong to
ADR-123's current computer-delegation policy. Its 2026-09-22 amendment removes
fixed 16-action/3600-second upper bounds in the shared host-private envelopes;
current user policy and exact numeric/timestamp validation remain authoritative.
Published plugin package bytes and historical accepted values stay unchanged.
This companion keeps only explicit generic response-construction selection,
independent of Engine implementation and capability-policy ceilings.

The new generic Setting coordinate is `scope_type=app`,
`scope_id=response_construction`, `key=selection.v1`. Its value has exactly
`operator_provider_ids`: null or an ordered array of at most 32 identifiers.
Each identifier has 1..255 characters drawn only from ASCII letters, digits, `_`,
`.`, `:`, and `-`. Order, repetitions, null, and an empty selected array remain
distinct. Absence has revision null and selection null; it selects no construction.

`GET /api/v1/response-construction-selection` returns exactly
`schema_id=response.construction.selection.v1`, `revision`, and
`operator_provider_ids`. Otherwise revision is the positive canonical
`kernel.setting.set` event sequence, at most 9,007,199,254,740,991;
canonical value and current projection must agree. Missing or corrupt evidence
is unavailable, never absence. PUT accepts exactly `expected_revision` and
`operator_provider_ids`, validates the closed value, and compares revision in
the same transaction as the event and projection update. Successful PUT has a
non-null revision, including the first explicit save of null. Local-operator
authority precedes parsing. This exact coordinate is reserved to its typed owner;
the generic Setting mutation API rejects it and cannot bypass value validation,
canonical-revision CAS or uncertain-write handling. The Shell never retries a
write automatically; uncertain completion requires inspection before another write.

ADR-123's startup conversion atomically preserves valid legacy numeric policy
and operator selection through new Setting events. It leaves legacy events
untouched, preserves existing destination settings, and fails closed on
inconsistent evidence. GET is read-only and performs no conversion. The former
combined defaults endpoint and compiled Engine manager are removed; plugin
configuration remains declaration-driven through the generic module editor.

Before explicit Send the Shell captures displayed policy and response selection;
the existing preparation seals their values under ordinary permission rules.
Observed policy or selection revision changes invalidate the Shell's unsubmitted
draft review of that snapshot, including change-back. This does not bind an
explicit caller request or retained preparation to the mutable saved selection
revision. A later saved-selection change cannot replace or invalidate that
request's exact operator list, consent, accepted intent, grants or deadlines.
Current computer policy values continue to fence new admissions independently.
ADR-147 fixes accepted v1/v2/v3 readback and separate signed construction review,
including an empty selected array. Saved selection does not expand operator
authority or the function-tool construction identities admitted below. An omitted
direct caller request never inherits this saved selection; the caller or Shell
must select construction explicitly.

### Function-Tool Model-Round Policy (2026-09-22)

The typed `agent.run` policy owns only `maximum_model_rounds` for this ADR's
function-tool execution profiles. Its Setting coordinate is
`scope_type=capability_policy`, `scope_id=agent.run`, `key=execution.v1`, and its
authority profile is `agent.run.policy.execution.v1`. The closed policy value has
exactly `maximum_model_rounds`, a positive exact integer no greater than
9,007,199,254,740,991. This is an exact-encoding bound, not an operational ceiling;
booleans, fractional values and unsafe numeric encodings are invalid. Absence has
revision null and initial value 33. A present revision identifies the positive
canonical `kernel.setting.set` event sequence; canonical value and projection
must agree. Missing or inconsistent evidence is unavailable, never absence.

`GET /api/v1/agent-run-policy` returns exactly `schema_id=agent.run.policy.v1`,
`capability_name=agent.run`, `authority_profile_id=agent.run.policy.execution.v1`,
`revision`, `policy`, and read-only `policy_schema`. The schema is an object with
one required integer field, `maximum_model_rounds`, a title and description,
minimum 1, no artificial maximum, and no additional properties. The owner
produces this schema for generic Shell presentation; it is not submitted or
persisted as caller authority. PUT accepts exactly `expected_revision` and
`policy`. Local-operator authority precedes parsing; validation, canonical CAS,
event append and projection update share one transaction. The generic Setting
mutation API rejects this reserved coordinate. Reads perform no mutation; unknown
write completion is inspected and never automatically retried.

New preparation includes the closed optional host-private plan field
`agent_run_policy`, with exactly `revision` and `policy` as above. It is always
present on newly prepared function-tool plans, included in the existing signed
plan commitment, and displayed for review. It is not a caller-supplied override.
Historical plans without it mean 33. Initialization copies exactly the prepared
snapshot into the existing canonical `Job.created` metadata field
`agent_run_policy` in the same transaction as Job/Run creation, before any
effect. It never re-reads a larger policy to expand the reviewed plan. No separate
budget event, durable object or accepted-conversation event variant is added.
Run inspection joins the exact Run to its Job's canonical creation fact and
verifies agreement with the Job projection. Historical Jobs without this field
mean 33; new live execution requires its captured field. Malformed or missing
required capture fails closed and is never repaired from mutable policy.

For every subsequent model Move, the host checks the next model-call ordinal is
at most `min(captured maximum_model_rounds, current maximum_model_rounds)` under
the existing model-admission transaction fence. Policy mutation and admission
are serialized there. The entire old envelope is not rejected merely because a
lower current ceiling still permits that next ordinal. Raising never expands
the immutable captured budget; change-back alone is not revocation. Cancellation,
settlement and unknown-outcome inspection remain available after tightening.
Model-call result-release ordinals follow the captured budget, so already
admitted results can settle even when current policy is reduced. No call is
replayed or an expired/revoked authority revived.

The worker context may expose read-only `maximum_model_rounds` from the exact
prepared snapshot. The corresponding host-private worker transport may omit it
only for legacy compatibility, interpreted as 33; new workers receive it
explicitly. The value confers no authority and the host independently enforces
admission. Plugin settings such as stopping preferences remain opaque to Core;
the Engine chooses its own strategy and can reserve finalization rounds or emit
an existing public-activity advisory when a preference exceeds its sealed budget.
No concrete Engine key enters a Core policy or schema. Other execution profiles,
32 selected definitions and 32 tool proposals/invocations remain execution
limits. Complete settled exchange history is model-budgeted; per-effect byte
limits remain resource policy.
No host transcript truncation or new model package is admitted by this amendment.

### Tools Belong To An Exact Agent Run Profile

Branespace admits one finite **profile-bound Agent-tool broker**. No plugin may
mutate an active model profile, intercept arbitrary inference, inject a callback
into `model.infer.v1`, or give a model or Agent worker a registry, provider
selector, connection resolver, secret accessor, service locator, or unbound
capability invoker.

The broker is a dedicated host-owned coordinator and authority gate, not an
ADR-117 capability provider and not a plugin handler. Kernel types own its
immutable plan, exact scope, validation, and state-machine rules; transport-
neutral application services compose current providers, policy, persistence,
and dispatch. Concrete tool behavior remains entirely in the selected leaf
plugins. No broker provider id, broker plugin, provider route, or synthetic
runtime contribution exists.

A saved profile explicitly selects zero or more tool bindings. Installation,
enablement, activation, catalog discovery, connection authorization, or sole
availability selects none. At Run preparation, Core resolves the selected
bindings and seals one finite ordered set. A newly installed tool or a catalog
change affects only a future prepared Run; it is never inserted into a live
Run. Missing or ambiguous selections remain visibly unavailable and are never
deleted, substituted, or mapped to computer execution.

The Engine receives for each admitted tool only a safe display definition, a
host-normalized bounded argument schema, and a fresh Run-local opaque handle.
The handle is identity-only, operation- and worker-affine, nonserializable, and
revocable. It is a selector into an already sealed host plan, not bearer
authority. Model-visible aliases are unique only inside that Run and never
route directly by a plugin or remote server's name.

This is a deliberate, narrow exception to the prior generic-invoker exclusion.
The exception exists only inside the new profile family, only for its exact
finite bindings, and only through the host-owned broker. Every proposed tool
invocation passes the dedicated providerless Agent-use gate. Once admitted,
every concrete delegated leaf effect still enters the ordinary capability
registry, contract validation, policy, grant, currentness, connection,
lifecycle, and provenance boundaries; the host gate itself does not.

### Two Contribution Lanes Retain Different Trust

The broker normalizes two source classes without pretending they have equal
semantics:

1. A typed integration plugin may project one exact registered capability
   package it provides as an Agent tool. The ADR-117 package remains the source
   of closed request and response semantics, its active provider descriptor
   remains the source of effective risk, and the exact contract-steward policy
   declaration plus provider policy sidecar below supply the Agent-use effect,
   egress, custody, settlement, and retry floors. Semantic Markdown is not
   interpreted as policy. The
   projection grants nothing and cannot widen any of those sources.
2. A dedicated remote-MCP gateway may project a bounded connection-scoped
   catalog through exact static `mcp.catalog.read.v1` and
   `mcp.tool.invoke.v1` packages. Catalog reading is `high` risk; arbitrary
   invocation is `critical` risk with an unclassified external-effect posture.
   Individual MCP descriptors are untrusted runtime data, not capability
   contracts.

An integration plugin may keep MCP as a private transport behind its typed
capability. Plugins communicate only through the kernel contracts above; an
integration never imports or calls an MCP gateway plugin. Core gains no MCP
JSON-RPC implementation or provider SDK; the kernel gains no MCP transport,
OAuth, endpoint, or server-session vocabulary.

One narrow `agent.tool.projection.v1` runtime facet binds an already registered
provider and exact contract package. It contains inert presentation and schema
evidence, not a handler or authority. Its exact fields are `projection_id`,
`provider_id`, `capability_name`, `contract_steward_plugin_id`, `contract_id`,
`contract_digest`, `public_name`, `public_description`,
`request_projection_digest`, `response_projection_digest`, and
`agent_tool_contract_policy_digest`, and `agent_tool_policy_digest`. Core
derives the provider plugin, activated
manifest, runtime artifact, and sidecar identities from registration. The facet
is accepted only when the same plugin registered exactly one matching provider,
the exact ADR-117 compatibility reference, the exact ADR-118 provider contract
sidecar, and callable support for that capability. A plugin cannot use the
facet to expose an unregistered callable or a capability it does not provide.

Typed eligibility additionally requires one contract-steward-authored
`agent.tool.request_projection.v1` sidecar. It binds the exact contract and
request-schema digests, the normalized `agent.tool.arguments_schema.v1` digest,
the fixed request `schema_version`, and the complete ordered request-field set.
Its only admitted mapping is deterministic identity mapping: Core inserts the
contract-fixed schema version and copies every other validated argument field
without defaults, coercion, renaming, computed values, or plugin execution.
Every non-version request field must therefore be classified by the contract
steward as model-authorable. A request containing a host provider, connection,
protected-resource, authority, approval, secret, credential, routing,
idempotency, or host-operation selector is ineligible; those coordinates
belong only in the sealed provider/operation context. Ordinary contract-typed
business identifiers such as a channel or document id may remain arguments.
The existing durable leaf authority scope
must be derivable completely from the sealed profile binding before Run
creation. A capability whose durable scope depends on model-authored arguments
is ineligible in v1; the later per-operation approval proves consent to an
exact request but cannot mint or widen its leaf grant. Missing or ambiguous
authority makes the projection unavailable. Markdown and field-name heuristics
cannot establish eligibility.

Under ADR-159's 2026-09-09 read-only amendment, a generic typed package with no
separately governed capability authority derives
`agent.tool.read.authority_scope.v1` from its exact saved binding. This closed
scope contains `schema_version=1`, `capability_name`, `projection_id`,
`provider_id`, `provider_plugin_id`, `activated_manifest_digest`,
`runtime_artifact_revision`, `contract_steward_plugin_id`, `contract_id`,
`contract_digest`, `steward_activated_manifest_digest`,
`steward_runtime_artifact_revision`, `request_projection_digest`,
`response_projection_digest`, `agent_tool_contract_policy_digest`,
`agent_tool_policy_digest`, `effective_policy`, `authentication_class`, and every
closed connection-commitment field of the saved binding, including explicit
nulls. It grants schema-valid reads against that exact provider/resource;
business identifiers may vary only under separately approved exact requests.
The registered risk remains authoritative. Only effective `read_only`,
`contract_typed`, `typed_private`, `bounded_closed_json` packages are eligible,
with secretless/no-egress or exact OAuth/external-provider contexts. Capability
families excluded from ordinary generic invocation retain their dedicated
authority and cannot enter through this scope. The scope includes no Agent,
model, tool-set, alias, display text, option snapshot, request or grant identity.
Changing any included authority coordinate requires a new exact leaf grant.
For this ordinary read lane, a complete schema-valid provider response proves
read completion; only steward-selected response fields may leave host custody.
A business-status field is result data, never host-inferred effect evidence.
Missing, malformed or unacknowledged post-dispatch evidence remains unknown.

Result egress independently requires one contract-steward-authored
`agent.tool.response_projection.v1` sidecar. It binds the exact contract and
response-schema digests, a complete ordered set of model-disclosable top-level
fields, the projected result-schema digest, and the fixed
`closed_top_level_identity` mapping. Core copies only those already validated
fields, under their original names and schemas, into a new closed canonical
object; there is no default, coercion, computed value, nested path language,
plugin callback, or runtime redaction rule. Every selected field and its nested
schema must be declared model-disclosable by the contract steward and must not
contain credentials, host-private identifiers, authority, routing, arbitrary
fetchable links, or provider diagnostics. Empty, missing, ambiguous, or unsafe
projections are ineligible. The response-projection digest is sealed into the
tool binding, Agent-use and model tool-set scopes, private result material, and
every result-release seal.

Typed static-secret transport is deliberately not inferred from ADR-074's
arbitrary named secret requirements. In v1 a typed projection whose selected
provider requires any connection secret for the protected operation is
ineligible for a function-tool profile unless ADR-160's exact OAuth protected-
resource compatibility facet, profile, and context replace that direct secret
access. Core does not guess from a requirement name, header convention, SDK,
or provider description whether a value is a Bearer token, and the existing
`ProviderInvocationContext` gains no raw-response admission method. This
restriction leaves existing non-Agent typed capability calls unchanged and
defers typed static-Bearer Agent tools until a later exact compatibility and
one-operation context membrane is accepted. The concrete v1 typed consumers
are therefore secretless/local typed capabilities and OAuth-backed typed
capabilities; remote MCP retains its separately explicit static-Bearer lane.

Remote MCP uses a separate inert `agent.tool.remote_source.v1` facet and an
independently registered `agent.tool.remote_client.v1` gateway runtime. A
connection-owning integration plugin may contribute a source facet containing
only `source_id`, `public_name`, `connection_type_id`, the exact declaration
digest, one required top-level non-secret `endpoint_setting_field`, the fixed
`transport_class=streamable_http`, `authentication_class=none |
static_bearer | oauth_bearer`, compatible catalog and invoke contract ids and
digests, and optional OAuth authorization-profile coordinates plus one inert
registration requirement. A plugin facet may name only its same-release
`connection.authorization.oauth.client_registration_declaration.v1` id and
digest; a custom source records only
`registration_requirement_class=local_operator`. Neither origin carries a
validated registration id or digest.
An endpoint and credentials remain in the ADR-074 connection binding. The
facet contains no gateway provider, client selector, handler, token, URL, or
authority. ADR-160 governs how the host independently validates, publishes, and
selects a current registration; this facet cannot create one by reference.
Activation accepts the endpoint field only when the same
plugin owns that connection type and its exact closed settings schema requires
that field as one bounded string. For `static_bearer`, the same declaration
must expose exactly the named `bearer_token` secret requirement. The first
version has no other gateway-visible setting or secret-requirement mapping.

A gateway plugin separately registers one client descriptor containing
`client_id`, distinct exact `catalog_provider_id` and `invoke_provider_id`
values, supported connection types and transport class, the exact catalog and
invoke contract ids and digests, and distinct catalog and invoke
`agent_tool_policy_digest` values. Each provider remains one ordinary
capability-specific descriptor; the client is only their jointly validated
compatibility record. A trusted host command must explicitly select one
compatible active gateway-client binding from a Core-issued catalog; sole
availability, activation order, or plugin preference selects none. Core then
seals that client into the source/profile selection and prepared Run. The
source plugin and gateway plugin need not be the same and never import or call
one another. Both gateway packages must have exact compatibility references
and ADR-118 sidecars, and each registered handler and policy sidecar must match
its named provider and capability. A user-created custom source is a host-owned durable source record
validated against the same fixed source schema; it does not fabricate a plugin
facet. When the source requires OAuth, ADR-160 additionally requires an exact
compatible current client-registration selection before readiness. Sole
availability never selects it.

That custom record is an event-backed brane of type
`agent.tool.remote_source.custom.v1`, with canonical source
`kernel.agent_tools` and closed events
`kernel.agent_tool.remote_source.created`, `.updated`, `.disabled`, and
`.deleted`. A typed `agent.tool.remote_source.connection.v1` relation binds its
exact connection without embedding endpoint or credential material in the
brane. Updates append a new positive revision and binding digest; identifiers
are never reused, and deletion is a terminal fact. Mutable source, relation,
option, and readiness tables are rebuildable projections only. The frozen durable event and CAS rules below fix their metadata-only payloads
and replay invariants.

Core normalizes both origins into one
`agent.tool.remote_source.binding.v1`. It carries `origin_class=plugin_facet |
custom_brane`, source id, connection type and declaration digest, transport and
authentication classes, optional OAuth profile and inert registration-
requirement/declaration-selector fields, the endpoint-field projection digest,
and one `remote_source_binding_digest`. It carries no validated registration id
or digest. The plugin
variant additionally carries owner
plugin, activated-manifest, runtime-artifact, and facet digests while custom-
brane fields are null. The custom variant carries exact brane id, positive
revision, content digest, and relation digest while plugin fields are null.
Impossible mixtures reject. Every downstream profile, grant, operation, and
currentness check uses this normalized digest, so either a plugin release change
or custom-source revision stales the old binding.

When OAuth is selected, the host later constructs a separate
`connection.authorization.oauth.client_registration_selection.v1` from this
already complete source binding and one independently current validated
registration. The combined profile and operation binding seals the two parent
digests and the selection digest; neither parent's digest or content includes
the other. Registration provenance may commit the source revision or plugin
release, but the source never commits the derived registration, so publication
and currentness have a finite acyclic order.

Cross-plugin connection use is admitted only through the separate
`agent.tool.remote_connection_context.v1` runtime context. Core creates it for
one selected catalog-read or invoke operation only after exact source/client,
provider, package, connection, authorization, network-policy, and scoped-grant
admission. It seals the normalized remote-source binding and its exact closed
plugin-facet or custom-brane variant; gateway provider, plugin, artifact, and
capability; connection id, type, declaration digest and revision; authorization
binding and the independently derived client-registration-selection digest when
present; OAuth resource-indicator and resource-endpoint-binding digests when
present; exact credential revision and one-use
`connection.authorization.oauth.access_token_release.operation_seal.v1`
digest/fence when OAuth-backed; bearer-response-guard policy and recipient-
confidentiality-acceptance digests when `authentication_class` is
`static_bearer` or `oauth_bearer`; operation id;
endpoint-projection digest; and deadline.
The host extracts only the declared endpoint field and constructs one immutable
`agent.tool.remote_endpoint_projection.v1` containing `schema_version=1`,
the connection-type id and declaration digest, endpoint-field projection
digest, `transport_class=streamable_http`, `authentication_class`, the exact
absolute HTTPS endpoint string, and its digest. The gateway receives that value, never
the owning plugin's settings object or any other setting. The context otherwise
exposes only five operation-affine methods. `require_arguments_schema()`
returns the already normalized immutable `agent.tool.arguments_schema.v1`
value only when its digest equals the request and operation binding.
`require_secret` accepts only the source-declared
`bearer_token` requirement for `static_bearer` and resolves its exact bound
value; `require_oauth_access_token` accepts no argument and releases only the
admitted token at the context's exact credential revision for `oauth_bearer`
under ADR-160. Before either bearer accessor and before any request byte may
leave the host, the gateway must call
`mark_dispatch_started(request_commitment_digest)`. That host method validates
the exact request and context, revalidates the endpoint, DNS and OAuth resource
bindings when present, durably advances the dispatch marker once, and, for
OAuth, atomically wins or loses against the credential-current-pointer refresh
CAS. Winning acquires the exact operation/credential-revision use fence;
losing fails before token release.

The marker acknowledgement is exactly one positive signed-64-bit integer:
the sealed operation cutoff in the current process's `time.monotonic_ns()`
clock domain. Before returning it, Core verifies the durable marker readback
and bounds it by the prepared monotonic cutoff, the freshly revalidated UTC
operation/Run/approval/policy expiry, and the 60-second operation maximum.
The gateway accepts no Boolean, float, missing value, expired cutoff, or
cutoff more than 60 seconds ahead. It takes the minimum of this cutoff and
its existing local deadline before any credential accessor or connection
establishment. Every page and subsequent read retains that same or a tighter
cutoff; neither later wall-clock movement nor acknowledgement-delivery delay
extends it. This ephemeral acknowledgement is neither a new durable field nor
an authority seal and is never an ordinary request/response field. Failure to
obtain a valid acknowledgement permits no bearer or request release and cannot
prove the host marker remained unconsumed.

Only while that fence is held may
`require_oauth_access_token()` consume the one-use release seal and return the
same revision's admitted token. The fence is held through token release and
the request's known settlement or ADR-160's separately proved OAuth MCP
host-custody closure; refresh cannot advance the pointer meanwhile. Crash or
uncertain settlement without that exact proof preserves the fence until explicit
reconciliation resolves or supersedes it. Closure never settles the external
outcome, resumes the Run or permits replay. No token or request byte is released
between a stale currentness read and fence acquisition. Each accessor is usable
only inside that one provider call, returns no reference or metadata, and is
revoked at settlement or uncertainty. Values may be placed only in the fixed
Bearer authorization header to the sealed endpoint and are never serialized,
retained, logged, traced, emitted, or returned by Branespace or its gateway.
A crash or error after the marker is consumed is conservatively possibly
dispatched even when the socket write itself cannot be proved. The
conditional `admit_bearer_response(bounded_response_bytes)` method is usable
only after that same bearer dispatch returns. It submits the exact bounded raw
response to the host reflection guard and returns only an opaque operation-
affine raw-response-admission handle. It is unavailable for an
unauthenticated source, cannot admit different bytes or a second response, and
grants no result-release authority. After the gateway returns its ordinary
closed MCP response, Core scans those canonical normalized bytes while the
credential-use fence when present and the operation context still hold, and
joins their digest with the raw handle into the final host-only response-
admission digest. That digest is operation state, not an ADR-117 request or
response field. The
context exposes no
connection or provider selector, default resolver, arbitrary secret reference,
vault, alternate origin, generic HTTP client, permission broker, reusable
token, connection-settings mapping, or second dispatch attempt.

This context is the explicit cross-plugin grant and policy exception required
by ADR-074; it does not widen `ProviderInvocationContext` or let either plugin
consume another connection directly. The catalog scope authorizes one
source-level context for discovery only. Invocation conjunctively requires the
exact per-tool MCP and Agent-use scopes. The context is revoked when that one
operation settles or becomes uncertain, and retained or cross-thread use fails
closed.

The credential revision and access-token-release seal/fence are transient
operation coordinates, never persistent profile or grant fields. A fresh OAuth-
backed catalog operation commits them in its typed operation context and causal
fact; an OAuth-backed invoke additionally commits them in the Agent invocation
seal below. Routine same-generation refresh may therefore leave saved profiles
and grants current, but any already constructed context whose credential
revision loses the final marker CAS fails before MCP dispatch and receives no
token, replacement credential, or operation seal.

Dynamic MCP catalog material is obtained only through the selected client's
`mcp.catalog.read.v1` capability. MCP invocation crosses the plugin membrane as
the fixed ADR-117 package `mcp.tool.invoke.v1`, not as raw JSON-RPC or a Python
call. Its request schema is `mcp.tool.invoke.request.v1` and has exactly these
ordinary closed fields:

```text
schema_version: 1
observed_catalog_digest
remote_tool_id
definition_digest
arguments_schema_digest
arguments_schema_canonical_json
arguments_canonical_json
request_commitment_digest
```

Both canonical-JSON fields are bounded strings, not open schema fields. Core
parses the model's proposed object with duplicate-key rejection, validates it
against the sealed `agent.tool.arguments_schema.v1` value and all host depth,
node, string, array, property, integer, and byte limits, then emits its exact
`branespace.canonical_json.v1` bytes as that string. It also serializes the
same normalized schema value and commits both strings through the exact
definition/schema/binding parents into `request_commitment_digest`. The
commitment identifies the semantic request; operation affinity is separately
committed by approval and the one-use invocation seal. The gateway obtains the same immutable schema
through its operation-affine accessor, verifies both schema bytes and digest,
reparses and revalidates the arguments, and calls the dispatch marker with that
request commitment before translating them to MCP. It relies on no undeclared
cache or plugin-owned schema material. The response schema
is `mcp.tool.invoke.response.v1` and has exactly these closed fields:

```text
schema_version: 1
remote_tool_id
definition_digest
status: succeeded | failed
request_commitment_digest
dispatch_evidence: proven_no_bytes_sent | remote_response_received
optional result_schema_digest
optional failure_code
optional result_text
optional result_canonical_json
```

These are ordinary optional string properties in ADR-117's unchanged static
outer schema, not nullable unions. The fixed package semantic validator
enforces their discriminator-dependent presence. `result_schema_digest` is
present exactly when the sealed operation has one and must equal it.
`status=succeeded` requires
`dispatch_evidence=remote_response_received`, omits `failure_code`, and includes
at least one admitted result field. `result_text` is bounded normalized text. A
present `result_canonical_json` is a bounded string containing exact
`branespace.canonical_json.v1` bytes; Core reparses it with the same structural
limits and, when a result schema was sealed, validates it against that schema.
`status=failed` requires a closed sanitized `failure_code` and omits both result
fields. The final bearer-response-admission digest is host-only operation state,
never an added field in this response or in
`mcp.catalog.read.response.v1`. A reflected or unadmitted bearer response
produces only the sanitized failed variant and no catalog or result material.
`proven_no_bytes_sent` is admissible only when the host dispatch marker
was never consumed; a contrary provider claim is an integrity failure, not
no-effect evidence. `remote_response_received` proves only that a correlated
remote response arrived. It does not prove that an arbitrary MCP failure made
no partial effect. The response commitment must equal the request and operation
context or the outcome follows the integrity/uncertainty rules below. The first
version admits MCP text content and bounded structured JSON. The 2026-09-16
normalization correction keeps canonical-compatible structured values in
`result_canonical_json`. If finite decimal numbers prevent that representation,
the plugin instead appends the complete structured value as labelled JSON text
to `result_text`, preserving numeric lexemes, types and all fields. MCP's selected
2026-07-28 revision permits any structured JSON value, including arrays and
scalars. The renderer uses the same 16-level, 4,096-value and 256-array-item
limits and the combined 65,536-byte text/result limit, including framing. It
does not truncate, round, stringify numeric leaves, or expose a new value type.
Existing strict UTF-8, duplicate-key, integer and finite-number wire admission
still applies. Both raw and normalized credential admission remain required;
rendered text cannot satisfy a sealed canonical result schema. Images, audio,
binary content, embedded resources,
resource links and URIs, prompts, sampling, elicitation, and progress payloads
are rejected or discarded before result custody. Tool names, endpoints,
provider identities, connection selectors, OAuth material, headers, and
routing are not model-authored fields; the host copies the sealed coordinates
into the outer request. Catalog responses use an equally fixed bounded outer
package and carry remote schemas only as bounded canonical-JSON strings for
host normalization. Provider-private MCP JSON-RPC ids, errors, transports, and
wire bodies never cross this package boundary.

This canonical-string envelope does not widen ADR-117's static schema language.
Its outer request and response remain ordinary closed packages containing only
bounded scalar strings. The new package's fixed executable validator, frozen
public value types, and frozen conformance vectors define the additional inner
parse and canonicalization semantics. Arbitrary JSON is not semantically
self-authorizing: the host owns the inner schema dialect, validation, limits,
policy, exact binding, and authority. Semantic-profile Markdown cannot create
or interpret those rules, and a gateway cannot substitute its own validator.

Every typed package first requires one inert, contract-steward-authored
`agent.tool.contract_policy.v1` declaration in the same activation-admitted
contract family. It has exactly these fields:

```text
schema_id: agent.tool.contract_policy.v1
schema_version: 1
contract_steward_plugin_id
capability_name
contract_id
contract_digest
request_projection_digest
response_projection_digest
effect_floor
data_egress_floor
result_custody_class
result_limit_class
settlement_evidence_class
retry_class
network_policy_class
approval_class
operation_approval_class
```

The steward declaration is immutable inert contract data, not a runtime claim,
and its canonical digest is the typed lane's base-policy coordinate. It stages
atomically with the exact ADR-117 package and both projection sidecars; it
provides no handler or authority. Core revalidates its steward activation,
contract and projection digests, and declaration digest at profile preparation
and before each call. Missing, duplicate, stale, or mismatched declarations
make the typed projection ineligible. A provider runtime cannot author,
replace, or select this base merely by publishing its own sidecar, even when
the same plugin id happens to own both steward and provider roles.

Every admitted typed provider/package projection and every capability-specific
remote gateway provider has one exact, host-verified `agent.tool.policy.v1`
sidecar. A remote client therefore joins exactly two sidecars, one for its
catalog provider/package and one for its invoke provider/package. The schema is
stewarded by `ai.branespace.core.agent_runtime`; the contributing provider
plugin supplies the digest-bound record and cannot change the schema. It has
exactly these fields:

```text
schema_id: agent.tool.policy.v1
schema_version: 1
provider_id
provider_plugin_id
capability_name
contract_steward_plugin_id
contract_id
contract_digest
contract_policy_digest | null
activated_manifest_digest
runtime_artifact_revision
source_class: typed_capability | remote_mcp
risk_floor
effect_floor
data_egress_floor
result_custody_class
result_limit_class
settlement_evidence_class
retry_class
network_policy_class
approval_class
operation_approval_class
```

Core derives the activated-manifest and runtime-artifact fields during
registration and verifies the other fields against the exact provider and
package, including the package steward rather than assuming that the provider
plugin owns the contract. `contract_policy_digest` is non-null and exactly
matches the steward declaration for `typed_capability`; it is null for
`remote_mcp`, whose base rows are host-fixed below. The sidecar stages and
publishes atomically with the
provider, projection or client, ADR-117 reference, and ADR-118 sidecar. Source
presentation cannot create it. Policy combination is closed rather than a
free-form "most conservative" comparison. For this v1 profile only, ordinary
risk has the exact order `low < medium < high < critical`, and Core takes the
maximum of the manifest-declared/active provider risk, sidecar, and host floor.
Before that join, a sidecar risk below its exact active-provider risk makes the
projection ineligible; the maximum rule is not a way to tolerate a false
provider declaration.
ADR-117 packages do not supply risk. Any `physical.*`
risk or other incomparable value makes the projection ineligible rather than
being coerced into that ordinary order.
Effect takes the maximum under `read_only < idempotent_write <
non_idempotent_write < unclassified_external`; retry takes `none` before
`pre_dispatch_only`. ADR-079 provider/data-egress pair validation applies only
to the model-inference scopes. Tool egress comes from the exact capability
authority contract, policy sidecar, and host floor; an incomparable or conflicting value
fails closed without inventing a model provider class.
For a typed capability there is no generic or plugin-chosen default tuple. The
projection is eligible only when Core recognizes, at the exact contract and
provider-policy coordinate, a complete base tuple derived from that
capability's activation-admitted authority contract and independent
contract-steward policy declaration. The base
must fix effect, data egress, result custody and limit, settlement evidence,
retry, network, durable approval, and operation approval; a missing field,
unknown coordinate, or ambiguous mapping makes the projection ineligible.
Provider risk remains independently fixed by its active descriptor.

The provider sidecar's effect floor must equal or exceed the recognized
contract-steward effect floor; a lower value makes the projection ineligible.
Core then performs only these closed joins: risk and effect may move upward in
the orders above; retry may move only from `pre_dispatch_only` to the stricter
`none`; and data egress, custody, result-limit, settlement-evidence, network,
`approval_class`, and operation-approval values must exactly equal the
recognized base tuple. Host policy may raise risk or effect, reduce retry, or
reject the projection, but it cannot compare or coerce the categorical fields.
Thus a provider sidecar cannot under-classify an admitted typed contract, and a
new typed contract is unusable by this profile until its complete policy tuple
is recognized. There is no plugin-defined enum ordering, fallback, coercion, or
runtime policy text.

The remote catalog provider's fixed floors are `risk_floor=high`,
`effect_floor=read_only`, `result_custody_class=untrusted_external`,
`result_limit_class=bounded_closed_json`,
`settlement_evidence_class=contract_typed`,
`retry_class=pre_dispatch_only`,
`network_policy_class=remote_mcp_strict`, and
`approval_class=persistent_exact_source`, and
`operation_approval_class=none`. The remote invoke provider's fixed
floors are `risk_floor=critical`, `effect_floor=unclassified_external`,
`result_custody_class=untrusted_external`,
`result_limit_class=bounded_text_and_canonical_json`,
`settlement_evidence_class=unclassified_remote`,
`retry_class=pre_dispatch_only`,
`network_policy_class=remote_mcp_strict`, and
`approval_class=persistent_exact_tool`, and
`operation_approval_class=per_operation`. Both data-egress floors are the
host-fixed `external_provider` class. A connection record, remote source,
gateway plugin, or MCP annotation cannot select or reduce that class. Typed
projections inherit at least their declared/active provider risk plus their
contract, policy-sidecar, egress, and retry restrictions. Missing, duplicate, stale, or
mismatched policy sidecars make that exact projection or client unavailable.

For a typed tool, the package supplies only schema and semantic compatibility;
effective risk, effect, and egress policy comes only from the admitted provider
descriptor, trusted policy sidecar, any separately Accepted capability-specific
authority contract, and host policy. For arbitrary MCP it remains at least the active gateway provider
descriptor and policy sidecar's conservative floors. MCP annotations, including
read-only, destructive, idempotent, and open-world hints, never lower risk,
authorize egress, prove settlement, or permit retry.

The closed v1 policy values are intentionally small. `effect_floor` is one of
`read_only`, `idempotent_write`, `non_idempotent_write`, or
`unclassified_external`; `result_custody_class` is `typed_private` or
`untrusted_external`; `result_limit_class` is `bounded_closed_json` or
`bounded_text_and_canonical_json`; `settlement_evidence_class` is
`contract_typed` or `unclassified_remote`; `retry_class` is `none` or
`pre_dispatch_only`; `network_policy_class` is `none` or
`remote_mcp_strict`; and `approval_class` is `persistent_exact_source` or
`persistent_exact_tool`. `operation_approval_class` is `none`,
`run_delegated`, or `per_operation`.
`data_egress_floor` reuses ADR-079's closed values. A plugin-authored value is
an accountable claim by trusted installed code, not proof of remote behavior.
Unknown values fail closed, host floors always win, and remote MCP is fixed to
the conservative values above regardless of server claims.

A durable grant admits a binding; it is not consent to every model-authored
argument. A typed projection may use `operation_approval_class=run_delegated`
only when its effective effect floor is `read_only` and the trusted presenter
approves, before Run creation, a bounded exact set of fully materialized
canonical request commitments. The set contains no wildcard, range, free-form
predicate, deferred model value, or remotely supplied value. It is sealed as
one host-owned `agent.run.tool_delegation_allowance.v1` committing the exact
profile/tool binding, destination, effect and egress classes, complete rendered
requests and their digests, maximum call count, presenter, deadline, and nonce.
Any proposal outside that set has no delegated authority. All other typed tools
use `per_operation`, and the trusted presenter must approve the exact canonical
request commitment before Move creation or dispatch. Arbitrary MCP defaults to
`per_operation`, with the explicit remembered-consent amendment below. Its remote schema and
annotations cannot prove that an operation is harmless. The presenter warns
that the unclassified server may cause destructive, financial, or physical
effects. This lane nevertheless grants no recognized physical-resource or
financial-transfer authority; a known physical-actuation or regulated-
financial operation is ineligible in v1 and requires a future typed contract
with its stricter resource, principal, locking, limit, and approval semantics.
Branespace does not claim that it can detect a dishonest remote server's hidden
effects.

Each ordinary per-operation ceremony uses one exact host-owned, content-free
`agent.run.tool_operation_approval.v1` record. Its closed states are
`prepared | approved | consumed | denied | expired | invalidated`; only
`prepared -> approved -> consumed`, `prepared -> denied`, and
`prepared | approved -> expired | invalidated` are admitted. After argument
validation and before Move creation, Core may create the `prepared` record and
ask a trusted controlling-terminal or Web Shell presenter to render the host-
authored tool and destination, effect warning, egress class, and bounded
canonical arguments. The record binds schema version; approval and challenge
ids; state and positive revision; Job, Run, worker generation, source model
Move, proposal and call ordinal; execution profile, saved binding-set and exact
tool-binding digests; Agent-use scope, leaf scope, and dynamic consumer-
requirement digests; exact provider/package/artifact, connection,
authorization, resource and destination-model coordinates when present;
canonical request and trusted-rendering digests; effect, egress and result-
disclosure classes; presenter origin and presenter-session id; optional
presenter-decision-proof digest; issued-at, deadline, and nonce. It contains no
raw arguments, result, credential, secret, connection setting, or remote text.

A Web decision additionally requires one
`agent.run.web_shell_tool_operation_presenter_proof.v1` produced under the
exact host-issued memory-only presenter-session key. Its closed authenticated
payload binds the presenter session; target kind and approval id; exact
`approve | deny` decision; challenge, trusted-rendering and canonical-request
commitments; presenter fingerprint, actor, authority scope and exact Origin;
issued-at, expiry, one-use presenter nonce, and a domain-separated MAC. The
host verifies that proof, consumes its nonce, and CASes the exact prepared
record to `approved` or `denied`. A verified controlling-terminal CLI decision
uses the distinct `local.cli` branch with a null Web-proof digest. The HTTP
command bearer and idempotency key remain transport authority only; a raw
Boolean, plugin UI result, model statement, digest without the authenticated
challenge, or proof for another request is never approval.

The validated arguments remain only in the Run's private bounded proposal
custody while approval is pending. The record expires at the earliest of its
own deadline or any independently proven Run, worker, presenter-session, grant, provider,
connection, authorization, catalog, or binding invalidation. Cancellation,
proven presenter-session invalidation or expiry, reattachment under a different
presenter session, or parent drift
invalidates it and creates no Move or effect. Core atomically CASes the exact
record from `approved` to `consumed` with call-budget reservation, tool Move
creation, pre-effect intent, and the invocation seal; the seal commits the
approval id, approved-record digest, and consumed revision. CAS loss or
uncertain readback never dispatches, and a crash cannot leave reusable
approval. This is a narrow extension of ADR-040's trusted local presenter
transport and ADR-123's content-free pending/atomic-consumption discipline,
not a generic approval API.

### ADR-170 Remote Operation Presenter Amendment

The additive `agent.run.remote_tool_operation_approval.v1` retains the ordinary
per-operation fields and transitions above, with exact `presenter_origin =
remote.channel` and one additional `remote_channel` object. That closed object
contains `route_id`, positive `route_revision`, `host_generation`,
`conversation_id`, `turn_id`, and `route_commitment` (SHA-256 of the canonical
complete host route binding). Raw account and participant handles are absent.
Existing local, delegated and remembered formats remain unchanged. This remote
format cannot carry delegated or remembered consent or mint future authority.

An approved or denied remote record requires the digest of an acknowledged
canonical `kernel.remote_channel.control_received` fact, admitted atomically
with its external message identity. The fact commits the exact route, host
lifetime, turn, Run, approval id, complete host review, decision and control-text
hash. Core's private live presenter additionally proves the unpredictable code,
complete acknowledged review delivery, single-use response and deadline. A fact
or digest alone is not authority. The original Run owner rechecks the live
presenter, current route and original grants on its own transaction before
approval CAS, reservation and dispatch. Settlement after possible dispatch
preserves the original effect outcome even if route authority has disappeared.

The same closed `remote_channel` context extends original Run ownership through
the following additive mechanical variants. Their corresponding local formats
remain valid and unchanged:

- Initiator schema `agent.run.remote_channel_initiator.v1`, kind `remote_channel`,
  has `actor_id = remote.channel:` followed by
  the lowercase SHA-256 hex digest of its route id, `command_origin =
  remote.channel`, and the closed context above. It never parses as a local
  operator. Nested request/response metadata must preserve this exact initiator.
- `agent.run.remote_channel.authority_scope.v1` and
  `agent.run.remote_channel.job_metadata.v1` retain original authority/Job fields
  and require that initiator and the bound host generation. Direct invocation
  traces use schema version 3 for this initiator; version 2 remains local-only.
- The prepare/plan/challenge packet/prepare result/approval decision family is
  `agent.run.{name}.remote_function_tools_trusted_host.v1`, with the same five
  `{name}` values as the ordinary family. The matching durable challenge is
  `agent.run.remote_channel.supervised_challenge.v1`. The presenter is
  `agent.run.presenter.remote_channel.v1`, method `exact_remote_channel_control`.
  Its session id is host-created live custody, never a CLI or Web credential.
- `computer.execute.remote_channel.policy.v1` fixes the exact remote actor and
  only the `remote.channel` origin. Its stable policy commitment excludes the
  ephemeral turn/presenter context so a local Profile grant review can precede
  phone intake. That review owns no operation, accepted message or Run custody.
  Actual consumption additionally requires the exact live route and turn.
- `computer.execute.remote_channel.run_scope.v1` retains the original delegation
  fields and adds the closed context. `computer.execute.intent.remote_channel.v1`
  retains the original intent fields and binds that scope's actor, origin and
  remote policy. Local Job/scope/intent formats cannot substitute for these.
- `agent.run.remote_channel.computer_approval.v1`,
  `agent.run.remote_channel.computer_approval_plan.v1` and
  `agent.run.remote_channel.computer_approval_packet.v1` add the closed context
  and remote presenter identity. Approved/denied records require the exact
  control proof; original approval CAS, operation reservation and T1 currentness
  recheck it before any computer effect.

The remote host may consume the original initial owner without another outer
review only for an already admitted exact turn whose tools and computer
predicates all require per-operation approval. It admits neither run-wide
delegation nor response construction through this path. Parsing a constructed
value variant does not authorize that path. It creates no grants or remembered
consent and cannot use the local presenter compatibility helpers. Canonical
input receipt and original turn acceptance share a transaction; remote cancel
and new-conversation commands likewise use their original owner transactions.

For a bound-Memory remote Profile, local grant review also includes the exact
recall and observation scopes alongside their model dependencies. Remote initial
preparation never grants or reactivates either scope. The original initial
transaction rechecks them; a missing or revoked grant prevents the Run. Private
Memory profile invocation admits remote provenance only when its retained sealed
sequential identity has the same remote initiator. Generic Memory commands do
not admit the remote origin; the existing pair, lane, grant and Run currentness
checks remain mandatory.

Prebound native search/image calls retain their existing exact scope grants and
provider dispatch checks. A remote origin additionally requires the live,
Run-bound remote owner at the native invocation boundary and before the handler;
an origin string alone cannot invoke that path. Native output keeps the existing
canonical artifact publication rules; the channel discloses only final text and
local artifact availability, not file bytes.

### Additive Tool-Aware Model And Agent Contracts

Existing model and Agent contracts remain immutable. The new profile family
uses these additive exact model contracts:

| Input class | Contract | Semantic profile | Request | Response |
| --- | --- | --- | --- | --- |
| Text | `model.infer.tools.v1` | `model.infer.semantics.tools.v1` | `model.infer.request.tools.v1` | `model.infer.response.tools.v1` |
| Text plus accepted artifacts | `model.infer.contextual_tools.v1` | `model.infer.semantics.contextual_tools.v1` | `model.infer.request.contextual_tools.v1` | `model.infer.response.tools.v1` |

The remote gateway public contract packages are likewise finite:

| Capability | Contract | Semantic profile | Request | Response |
| --- | --- | --- | --- | --- |
| Remote catalog read | `mcp.catalog.read.v1` | `mcp.catalog.read.semantics.v1` | `mcp.catalog.read.request.v1` | `mcp.catalog.read.response.v1` |
| Remote tool invoke | `mcp.tool.invoke.v1` | `mcp.tool.invoke.semantics.v1` | `mcp.tool.invoke.request.v1` | `mcp.tool.invoke.response.v1` |

`agent.run.tool_use.request.v1` and `agent.run.tool_use.response.v1` are the
closed callback frames of the v2 Agent worker protocol. They are not an
ADR-117 provider package and have no semantic-profile or provider coordinate.
`ai.branespace.core.agent_runtime` stewards those frames, the host gate scope,
and the model-exchange schemas. `ai.branespace.core.tools` stewards the two
fixed remote gateway
packages and `agent.tool.arguments_schema.v1`. The latter is a closed,
host-normalized JSON-Schema subset: object roots; bounded nested object and
array shapes; bounded string, signed-64-bit integer, Boolean, and null scalars;
closed properties and required sets; bounded enums and integer/string/array limits;
and no external references, recursive references, executable formats, regex,
conditionals, unions, schema-valued extension keys, or unknown keywords.
Unsupported MCP schemas reject the exact tool; Core never strips or coerces an
unsupported keyword into a broader schema. The frozen limits and canonical values below fix canonicalization, Unicode,
integer rules, complete limits, and vectors.

Provider-visible tool definitions cross only the ordinary request fields of
the two exact ADR-117 model packages; provider context is not a side channel
for fetching a registry or dynamically shaped schema object. Both request
schemas contain one bounded, ordered `tool_definitions` array and one
`tool_definition_set_digest`. Every array entry is the same closed object with
exactly `tool_alias`, `public_name`, `public_description`,
`arguments_schema_digest`, `arguments_schema_canonical_json`, and
`definition_digest`; every value is a bounded string. In particular,
`arguments_schema_canonical_json` contains the exact
`branespace.canonical_json.v1` encoding of the already normalized
`agent.tool.arguments_schema.v1` value, not an open JSON object or a schema-
valued request field. Core reparses it with duplicate-key rejection, validates
the normalized schema and digest again, and orders entries by the sealed
profile-local ordinal before constructing the model request. The provider
adapter repeats the canonical-form and digest check before translating the
entry into its native tool representation. The static closed request schema
and package digest cover this array envelope and its bounds; the ordinary
ADR-117 request digest and `tool_definition_set_digest` cover the exact ordered
entry bytes plus the saved binding-set root. A mismatch fails before inference,
and the provider may not obtain or substitute another definition through a
runtime context.

Prior tool exchange is equally representable without widening the schema
language. Each request has one bounded ordered `tool_exchange` array whose
fixed closed entries discriminate model proposal, successful result, or known
failed observation. Model-authored arguments and structured successful results
appear only as bounded `branespace.canonical_json.v1` strings; bounded result
text and the closed correlation, settlement, effect-certainty, recovery, and
diagnostic fields remain ordinary strings or integers. The semantic validator
enforces discriminator-dependent presence while the static request schema
declares one superset of optional ordinary fields. Core constructs the array
only from the sealed ordered transcript and a freshly consumed result-release
seal, and the ADR-117 request digest covers its exact bytes. No transient
handle, dynamic object, provider-native call id, or raw provider payload crosses
the package. The frozen package inventory and discrimination rules below fix both arrays'
exact schemas, cardinality and byte limits, vectors, and digest preimages.

Each provider claims support independently for an exact model. Provider-native
function names, call ids, argument strings, message shapes, SDKs, and endpoint
behavior remain adapter-private. Account model listings and name heuristics do
not prove compatibility.

Declared support is carried by a provider-owned
`model.infer.tool_contract_compatibility.v1` runtime facet. Its exact fields are `compatibility_id`, `provider_id`, `model_id`,
`contract_id`, `contract_digest`, `semantic_profile_id`,
`request_schema_digest`, and `response_schema_digest`. Core derives and seals
the provider plugin, activated-manifest digest, runtime-artifact revision, facet
digest, and exact model-options observation used for the selection. One record
claims one tools contract for one model; contextual and non-contextual support
are separate records. It stages atomically with the exact provider and ADR-118
sidecar and is revalidated at profile preparation and before each model call.
Missing, ambiguous, stale, or mismatched compatibility makes the new profile
unavailable with no inference fallback.

For a connection-bound leaf that implements a registered tools package, the
operator may instead review one exact model and authorize one potentially
billable synthetic inference. Local review identifies the selected provider,
connection, model and package. The check sends a fixed public prompt, one inert
ordinary function definition and, for required-artifact contextual v1, a fixed
public artifact. Acceptance requires one native proposal for `tool_0001` with
exactly `{"value":"confirmed"}`. Core never executes the proposed function.
Assistant text, malformed or multiple calls, refusals and transport failures
cannot establish compatibility. The caller cannot supply content or a tool.

Core consumes the operation ID before provider preparation or inference. The
canonical receipt binds provider and plugin, activated manifest and runtime
artifact, exact package ID and digest, model ID, public template digest, default
selection, connection ID, event revision and configuration binding. A repeated
operation ID reads its receipt. Lost acknowledgements preserve uncertainty.
Only a supported receipt for the current scope may be selected. Its scope
digest becomes the saved model compatibility identity, checked again during
preparation and each admission. This check grants neither model use nor a tool
action and changes no Profile. Changing model, package, provider release,
connection, settings, or default selection requires matching fresh evidence.

One contract-valid response contains exactly one discriminator and exactly one
of: assistant output, one tool proposal, or sanitized malformed-proposal
evidence. It cannot mix assistant output with a proposal and cannot contain a
second proposal. A proposal contains only one Run-local tool alias and one
bounded `arguments_json` string; the string is data, not an already admitted
object. A proposal is a model suggestion only. It is not a capability request,
permission, approval, Move, or proof that a tool ran. Core resolves its alias
to the exact Run handle, parses with duplicate-key rejection, and validates its
arguments. An unknown alias, malformed JSON, oversized value, or
schema-invalid object is rejected before tool dispatch.

The provider adapter converts a native response with zero alternatives, mixed
assistant/tool output, duplicate calls, or multiple proposals into the closed
malformed-proposal variant with a sanitized reason such as
`proposal_batch_unsupported`; no native call id, argument fragment, or provider
body crosses the contract. The Engine may use either that evidence or a
host-side proposal rejection for one budgeted repair decision. Neither case
creates a tool Move or external effect, while its otherwise valid model Move
can complete. An adapter requests one-at-a-time tool calling when its provider
protocol supports that control, but Core enforces the cardinality independently.
Parallel and batched tool effects are outside this profile.

The additive Agent profile identities are:

```text
agent.run.sequential.conversation_function_tools_trusted_host.v1
agent.run.sequential.conversation_contextual_function_tools_trusted_host.v1
agent.run.semantics.sequential.conversation_function_tools_trusted_host.v1
agent.run.semantics.sequential.conversation_contextual_function_tools_trusted_host.v1
agent.run.composition_preset.sequential_function_tools_trusted_host.v1
```

The two Agent provider packages are closed rather than inferred from those
names:

| Capability | Contract / execution profile | Semantic profile | Request schema | Provider response schema | Steward |
| --- | --- | --- | --- | --- | --- |
| `agent.run` | `agent.run.sequential.conversation_function_tools_trusted_host.v1` | `agent.run.semantics.sequential.conversation_function_tools_trusted_host.v1` | `agent.run.request.sequential_conversation.v2` | `agent.run.provider_result.v1` | `ai.branespace.core.agent_runtime` |
| `agent.run` | `agent.run.sequential.conversation_contextual_function_tools_trusted_host.v1` | `agent.run.semantics.sequential.conversation_contextual_function_tools_trusted_host.v1` | `agent.run.request.sequential_conversation_contextual.v3` | `agent.run.provider_result.v1` | `ai.branespace.core.agent_runtime` |

The frozen public package inventory below records each component digest and
the resulting ADR-117 package digest. Neither package reuses an old semantic
profile under a new execution name, and provider compatibility requires the
complete exact tuple.

They use `agent.run.sequential.binding.v2`,
`agent.run.sequential.provider_context.v2`, and the corresponding v2 worker
callback protocol. The current conversation request schemas and terminal
`agent.run.sequential.response.v1` remain reusable because tool selection is in
the separately sealed profile and binding, not the submitted user goal or final
answer.

Both new profiles retain the current conversation, optional Memory, computer,
fixed image generation, fixed Web search, response-construction, and—where
applicable—artifact-custody roles. They add the finite function-tool set rather
than forcing a choice between generic integrations and existing specialized
tools. Every retained role keeps its own exact contract, grant, callback, Move,
and failure semantics.

### Explicit conversation response construction

The 2026-09-09 amendment admits one surrounding operation for either new
function-tool conversation profile. It reuses ADR-124 and ADR-125's unchanged
public-text package, subject, ordered required local operators, empty stage
configuration, and no-mediated-nested-effect rule. The original ADR-125
operation, host-role revision, and CLI/HTTP v2 family remain unchanged.

An optional per-turn `response_construction` input contains the existing
`agent.run.sequential.response_construction_selection.v1` envelope. Omission
preserves the unselected operation; an explicit empty stack selects the gate
and sink. At most 32 exact providers are resolved before consent, preserving
order and repetition. No default, installed plugin, saved answer, or model
proposal selects construction.

ADR-137's 2026-09-15 Core-owned complete answer snapshot is eligible only when
this construction input is absent. Any selected stack, including zero operators,
withholds that provisional disclosure. Unconstructed snapshots use only a
confirmed successful Agent terminal response, with the current Turn cancellation
fence, and do not replace mandatory Memory observation, artifact collection,
canonical conversation publication or final command-result readback.

All five initial envelope kinds use suffix
`sequential_function_tools_constructed_trusted_host.v1`, or
`sequential_function_tools_delegated_constructed_trusted_host.v1` with finite
reads. Each uses `schema_version: 1`. The request adds `response_construction`;
the plan adds that field as `agent.run.function_tools.response_construction.v1`.
Packet, plan, commitment, rendering, approval, and launch must match exactly.
That display has only `schema_id`, `schema_version`, `selection`, `stages`,
`source_adapter_id`, `construction_port_id`, `gate_id`, `sink_adapter_id`,
`disclosure_schema_id`, and `host_role_revision`. Stages are exact ADR-125 stage
displays matching the selected providers and consecutive ordinals; canonical
display bytes are bounded at 131,072.

The new source, port, gate, sink, disclosure, and explicit-profile identities
are `agent.run.function_tools.response_source.v1`,
`agent.run.function_tools.response.before_conversation.v1`,
`agent.run.function_tools.conversation_response_gate.v1`,
`agent.run.function_tools.conversation_response_sink.v1`,
`agent.run.function_tools.conversation_disclosure.v1`, and
`agent.run.function_tools.response_construction.explicit.v1`. Their shared
revision is `sha256:` plus canonical-JSON SHA-256 over exactly:

```json
{
  "schema_version": 1,
  "roles": ["agent.run.function_tools.conversation_disclosure.v1", "agent.run.function_tools.conversation_response_gate.v1", "agent.run.function_tools.conversation_response_sink.v1", "agent.run.function_tools.response.before_conversation.v1", "agent.run.function_tools.response_construction.explicit.v1", "agent.run.function_tools.response_source.v1"],
  "source": "first_live_successful_function_tool_turn_after_terminal_and_memory_readback",
  "operators": "explicit_required_local_public_text_0_to_32",
  "sink": "one_canonical_conversation_output_with_content_free_provenance",
  "failure": "withhold_without_fallback_retry_or_replay"
}
```

Authority and operator identities retain the exact ADR-125 identities. The
sole source adopts one unclaimed live launch and admits its fresh successful
response only after terminal, consumed-consent, turn, and Memory observation
readback. Every reveal and gate revalidates routes and authority. Candidates
and their commitments remain transient; the original response retains its
schema and lifecycle. Filters do not retroactively restrict model or Memory
processing and do not transform generated artifacts.

The sink publishes gated text through the existing canonical message/turn
transaction and `kernel.conversation.turn.response_constructed` provenance.
That record has only the disclosure `schema_id` and `schema_version`,
`turn_id`, `conversation_id`, `agent_run_invocation_id`, `job_id`, `run_id`,
`initial_challenge_id`, `initial_plan_commitment`, `construction_display`, and
`output_message_id`. It has no candidate text or candidate commitment. Filter
withholding fails the turn as `function_tool_response_withheld` while retaining
completed Run truth. Uncertain publication stays uncertain. Lost custody,
refresh, restart, and duplicate submission cannot reconstruct or replay the flow.

### Optional-attachment contextual tools (amended 2026-09-16)

The owner-requested correction admits one additional exact saved execution profile.
For this profile, current-turn attachments are optional: a nonempty text goal with
zero accepted artifacts is valid. With artifacts, the same selected execution
profile, model contract, provider, model and account apply. The host never selects
a text-only fallback, fabricates an artifact or adds dummy text to meet a bound.
This amendment does not reinterpret either original function-tool profile.

| Role | Exact new identity | Payload version |
| --- | --- | --- |
| Model contract | `model.infer.contextual_tools.v2` | — |
| Model semantics | `model.infer.semantics.contextual_tools.v2` | — |
| Model request | `model.infer.request.contextual_tools.v2` | `schema_version=2` |
| Model authority scope | `model.infer.contextual_tools.authority_scope.v2` | `schema_version=1` |
| Agent contract / execution profile | `agent.run.sequential.conversation_contextual_function_tools_trusted_host.v2` | — |
| Agent semantics | `agent.run.semantics.sequential.conversation_contextual_function_tools_trusted_host.v2` | — |
| Agent request | `agent.run.request.sequential_conversation_contextual.v4` | `schema_version=1` |

The model response remains `model.infer.response.tools.v1`; the Agent provider
response remains `agent.run.provider_result.v1`. The complete new package objects
and four component/package digests are additional rows in the inventory below.
All six earlier package rows remain exact, including contextual-tools v1's
required-artifact semantics and input minimum. The new request-schema identities
do not replace bytes under an existing identity. Providers must claim the new
complete exact packages, sidecars and per-model compatibility; support for v1,
a model listing or physical ability to accept text is insufficient.

The model input contains a nonempty ordered sequence of blocks, including at
least one nonempty text block and zero to eight artifact blocks. Artifact shape,
identity, canonical encoding, per-artifact and aggregate byte bounds are unchanged.
The new request's remaining fields, tool-definition and exchange rules, response
schema and failure classification are identical to contextual-tools v1. The Agent
request v4 retains the closed `schema_version`, `goal`, `metadata` shape and bounds
of contextual v3; neither carries inline artifacts. Core separately joins the exact
accepted turn and keeps its zero-to-eight selected artifact blocks in private
challenge-affine custody. Zero means no artifact reads, borrowed historical files
or implied egress selection; existing conversation-text context remains governed
by its own exact selection and authority.

The new Agent profile pairs only with `model.infer.contextual_tools.v2`. It retains
binding/provider-context v2, worker-handler/protocol v2, the existing flat and
optional ordered-text model callbacks, and selection facts v1/v2 respectively.
This clause adds the exact new contract/profile to the corresponding closed
model-compatibility, runtime-requirement, saved-Profile, binding, authority and
lineage discriminator maps below. All other fields, original layout order, Recall
lineage and terminal joins remain unchanged. Ordered composition therefore yields one text block plus zero to eight
artifacts. New payload validation admits zero artifacts only for this new profile;
original contextual v1 still requires at least one, and text-only v1 forbids them.
Zero artifacts does not remove the selected computer, native tools, optional
Memory, response-construction or output-publication roles from the Run.

The new model authority scope has the existing closed model-tools scope shape,
with `tool_context.model_contract_id` fixed to `model.infer.contextual_tools.v2`.
It independently commits the exact saved tool-binding-set and definition roots.
The saved bindings seal this contract's exact model-compatibility evidence. Agent,
model, conversation/context disclosure, tool-use, leaf and retained-role grants
continue to match their exact schema, digest and canonical payload. Neither old
model scope authorizes the new one, nor does the new scope authorize an old
contract. A missing grant is presented through the existing permission flow;
artifact absence, an unchanged account or this amendment never creates a grant.
Remembered MCP consent retains its existing binding and revocation rules.

An explicit canonical Profile replacement may select this new profile at the same
Profile id, preserving creation/history and the user's chosen provider, model,
Memory, native roles and finite tool selections where a fresh complete matching
snapshot proves them. All selected compatibility-bound tool records are refreshed
for the new contract; labels, old digests or sole availability cannot substitute.
The operation requires the exact predecessor revision and ordinary no-nonterminal-
turn fence, and advances the canonical revision. It does not change old events,
grants, remembered approvals or already accepted/prepared Runs. Startup, refresh
and Send do not silently migrate old profiles. A migrated Profile remains in its
new exact mode with and without attachments; later revisions invalidate preparation
under the unchanged committed-change rules, including change-back.

The existing original-variant Web initiation rule also applies to this additive
profile when every one of its existing no-additional-effect conditions holds.
This does not extend the rule to typed request-set delegation or response
construction. Every actual computer/tool effect retains its independent consent;
uncertain outcomes cannot be replayed. Provider egress, current credentials,
presenter affinity, cancellation, deadlines and final result-release checks are
unchanged. This amendment changes attachment cardinality, not context selection,
ordering, retention, token limits, grant matching or operation retry policy.

### Worker context

Provider context v2 exposes the finite tool definitions and only two new
operations: tool-aware inference over exact live handles, and invocation of one
exact bound tool handle with a bounded argument object. It also admits transient
handles for correlated tool proposals and validated observations so a later
model call can receive a provider-neutral tool exchange. A successful tool
response is first admitted into private Run-scoped
`agent.run.sequential.tool_result_material.v1` custody. The Engine receives
only a fresh identity-only `ToolResultHandle`; it cannot inspect, serialize,
copy, persist, or substitute the material. On a later tool-aware model call,
Core resolves that exact handle and materializes one
`model.infer.tool_result.untrusted.v1` frame with exactly `schema_version`,
`model_call_id`, `tool_alias`, `settlement`, `content_class`, and the optional
string properties `text_content` and `canonical_json_content`.
`schema_version=1` and
`settlement=succeeded` are fixed. `content_class` is exactly `text`,
`canonical_json`, or `text_and_canonical_json`. `text` requires only
`text_content`; `canonical_json` requires only `canonical_json_content`; and
`text_and_canonical_json` requires both. Every other optional content property
is omitted rather than null. These are ordinary optional fields in ADR-117's
unchanged static schema; the fixed host validator enforces exact presence from
`content_class`. A typed provider's already validated
closed response may be canonicalized into the JSON string; a remote MCP result
uses only the admitted text and canonical-JSON strings above. There is no open
object-valued model-request field.

A known failed tool settlement is disclosed to a later model call only as
`model.infer.tool_observation.untrusted.v1`, with exact fields
`schema_version`, `model_call_id`, `tool_alias`, `settlement=failed`,
`failure_kind`, `effect_certainty`, `stage`, `recovery`, and one closed
sanitized `diagnostic_code`. It contains no arguments, result, provider body,
exception, credential, URL, arbitrary message, or remotely supplied text. A
proposal rejection before Move creation uses the same frame with
`stage=proposal` and a closed rejection code. `outcome_unknown` is never put in
either result or failed-observation frames because the live turn stops before
another model disclosure.

Bearer-authenticated protected-resource response custody has one unavoidable
confidentiality assumption. The exact protected resource that receives a credential is an
explicit confidentiality TCB only for not reflecting or reversibly encoding
that credential in any catalog or invocation response; its names,
descriptions, schemas, and result content remain
semantically untrusted and prompt-injection-capable in every other respect.
The trusted source/connection, catalog-grant, and profile-grant presentations
must disclose that the selected resource receives a bearer and that admitted
catalog material may be shown in the Shell and to the selected model while an
admitted result may also be sent to that model. A provider compatibility claim
is accountable for the same non-reflection rule but is not proof of remote
behavior. Every bearer-authenticated protected-resource response path is
eligible only when the trusted presenter and host policy accept that exact
recipient as the confidentiality TCB. If either treats it as hostile, the
source and response disclosure are ineligible unless a typed contract supplies
a separately reviewed sanitizer and authority boundary; arbitrary MCP has no
such sanitizer in v1.

As defense in depth, before any bearer-authenticated wire response is accepted
into catalog or result custody and again before its normalized material is
persisted, presented, or released, Core
checks the bounded text and canonical bytes against the exact operation-affine
bearer and the finite reversible wrapper encodings fixed by ADR-160's bearer guard. A match rejects and makes the transient payload unreachable, records
only `credential_reflection_blocked` as the closed sanitized diagnostic code in
the already governed catalog-operation or settlement/receipt facts, creates no
new event family, and never persists a catalog, renders it in the Shell,
discloses a definition or result to a model, or otherwise releases the payload.
The exact source becomes non-ready. The rejection does not prove an invocation
effect absent and never
authorizes retry; settlement and uncertainty still follow the dispatch
evidence above. The check cannot recognize arbitrary server-chosen transforms,
ciphers, or semantic encodings and is not represented as a confidentiality
guarantee. That limitation and the resource-server TCB are part of the trusted
presenter disclosure and `.github/SECURITY.md` disclosure.

The frame explicitly marks both tool definitions and result content as
untrusted tool data with no instruction, capability, approval, URL-fetch,
routing, or truth authority. Remote descriptions, result text, and structured
values are prompt-injection-capable evidence; they cannot create a follow-on
effect except through a fresh model proposal and the complete authority path.
Progress never enters a model request. The frame is the only general
result-to-model path; raw MCP content, typed-provider objects, and callback
payloads never become Engine-visible values. Invalid or failed results yield
only the closed safe observation and no material handle. A successful Move
settlement does not erase its result: for a bearer-backed call, the material
and settlement must commit the matching host-created response-admission digest
before either exists. Core retains the material and its
proposal/Move correlation in an exact Run-scoped tool transcript so later
stateless model calls can reconstruct the same ordered exchange. The Engine may
retain only the opaque transcript handle and cannot reorder, duplicate, or
substitute its correlation. Every disclosure requires a fresh one-use release
seal and consumes one bounded disclosure ordinal; the handle itself may be
resolved again only for a later ordered model call in that same Run. Custody is
erased or made unreachable after turn terminalization, cancellation,
worker/session loss, or transcript-budget exhaustion. The Engine owns planning,
selection, evaluation, repair, and replanning. Core owns alias resolution,
private result custody, validation, authority, dispatch, durable state, and
settlement.

### Exact Binding, Disclosure, And Call Budgets

Every bound tool seals at least its source and public identity; provider,
plugin, activated artifact, runtime and contract-package digests; normalized
definition and schema digests; risk, effect, egress, result-custody and size
classes; contract-policy and provider-policy digests; request- and response-
projection digests when typed; exact connection,
remote-endpoint-projection, endpoint, independently selected client
registration, authorization, and OAuth resource-endpoint binding when required;
catalog revision; and profile-local ordinal. Dynamic fields or
credentials never enter the binding.

`saved_profile_tool_binding_digest` and the ordered binding-set digest are
derived only from those scope-free records. Neither preimage contains an
authority scope, grant key, consumer requirement, operation approval,
delegation allowance, result-release seal, or invocation-seal digest. Those
downstream values may commit the binding root; the root never commits them.

Before each proposal delivery and tool call, Core revalidates the exact profile,
worker, provider, artifact, contract, source, connection, authorization,
catalog, grants, deadlines, call ordinal, and remaining sealed budgets. Drift
quarantines that exact tool for the Run. It never hot-swaps a definition,
provider, connection, account, or schema.

The 2026-09-15 amendment distinguishes immutable configuration from live
authority in this requirement. An exact Profile revision and mounted release
may retain validated role, definition, schema, binding and scope facts without
reconstructing them at every boundary. Their owner observes committed changes
to selected Profiles, plugin lifecycle/settings and connection selections. A
change invalidates the earlier preparation even if the value later changes
back. Ordinary Turn, Run and Move events do not invalidate configuration.
History gaps or database replacement invalidate retained evidence; failures to
read the evidence fail closed. Publication checks both sides of preparation so
a concurrent dependency change cannot publish a stale entry. Unrelated selected
dependencies remain reusable. Entries are bounded, generation-owned and erased
on owner shutdown; they confer no permission and are not durable truth.

A configuration that exceeds the generation retention budget is prepared outside
storage and receives a consumer-local immutable metadata witness. Its comparison
budget is the captured data size, not an additional global cache allocation or
Profile validity limit. The generation index retains only the cold preparation
recipe. Both forms validate the same selected dependencies through the caller's
owned phase; neither invokes provider preparation while that phase is active.

Source declarations, packages and executable bytes belong to the loaded
release. Out-of-band source edits are inert until explicit lifecycle update;
new code loading and worker launch still validate the exact pinned bytes.
Model/native options in a prepared Profile are configuration observations,
invalidated with the selected settings, connection and release dependencies.
Under ADR-148's 2026-09-29 amendment, exact native image/search observations may
also come from a successful durable local-operator compatibility check. Its
connection lifecycle and release fingerprints must still match; catalog
membership, names and failed/transient checks establish no support. This does
not change the exact function-tool model compatibility facets or any grant.
They are not cached provider-health or authorization decisions. Catalog
readiness, permanent observed-mismatch quarantine, grants, credential-use
fences, deadlines, cancellation, ordinals and per-Run resource custody retain
their existing live checks. Immutable scope facts may avoid repeated
derivation; current exact grant records must still match those facts.

Remote MCP currentness is explicitly **observed-catalog currentness**, not a
claim that the server is immutable. Core canonicalizes the last complete
bounded catalog response, seals its digest and each selected definition digest,
and, for a bearer-backed read, commits the matching host-created response-
admission digest in the catalog operation fact before publication. It requires
an observation within the host's bounded readiness window before
Run preparation. A later equivalent explicitly admitted observation can supply
readiness for new preparation without replacing the saved selection's original
canonical lineage, under the exact join below. Preparation pins that readiness
event and its deadline through new Run admission. Under the owner-approved
2026-09-30 catalog-lifetime amendment, an admitted Run retains its immutable
selected definitions and exact readiness lineage within its original finite
approved Run/delegation lifetime. No later observation replaces that witness.
Catalog age alone cannot shorten invocation or settlement; it remains a required
freshness check for new admission, not a second deadline on an admitted Run.
Before invocation, Core revalidates that exact local catalog
binding, the selected gateway/provider, source, connection, authorization,
grants, and any subsequently observed list-change or catalog-refresh fact. A
newly observed mismatch prevents dispatch and quarantines the tool. Core does
not add a speculative `tools/list` network round trip before every call and
does not pretend the call protocol accepts a schema-digest precondition.
Equality proves only what the gateway observed at the last admitted read; MCP
supplies no transaction that can prove the server did not change afterward or
that its implementation still matches its schema. The invoke grant therefore
authorizes the conservative exact action “send these validated canonical
arguments to this tool name at this bound resource under the last observed
schema,” not a claim about the server's current semantics. That unavoidable
time-of-check/time-of-use gap is why remote MCP keeps the critical,
unclassified-effect, pre-dispatch-only retry floors even when observed bytes
are unchanged.

`remote_mcp_strict` applies to every gateway-originated MCP network call,
including initialization, catalog reads, notifications, invocation, and
session teardown. The connection binding contains one fixed absolute HTTPS
endpoint URL, including its exact path (which may be empty for a root resource), with no user-info, query, or
fragment; origin-only binding is insufficient and MCP data cannot supply or
replace a URL, path, host, port, proxy, redirect target, or callback. The host network policy and
gateway reject IP literals and DNS answers in loopback, private, link-local,
carrier-grade NAT, multicast,
unspecified, documentation, benchmark, reserved, and metadata-service ranges.
The gateway resolves and rechecks every A and AAAA answer for each new
connection, binds the approved address to that connection while preserving TLS
hostname verification, and fails closed on mixed, changed, empty, or
unverifiable answers. HTTP redirects are disabled and any 3xx response fails
the call; response URLs are inert text and are never fetched. Proxying, DNS
fallback, alternate origins, and redirect exceptions require a later policy
identity. OAuth browser navigation and callback handling remain the separate
ADR-160 authorization boundary and cannot relax this MCP data-plane
policy.

### One Narrow Dynamic-Leaf Caller Exception

The exact Agent provider plugin sealed into the Run is the caller for
tool-aware model inference, the Agent-use broker, and every delegated leaf tool
effect. Its activated manifest must statically require `model.infer`, and its
ADR-117 `contract_requirements` row must, for each Agent package it claims,
accept the one exact `(ai.branespace.core.models,
model.infer.tools.v1 | model.infer.contextual_tools.v1,
the exact package digest in Frozen public package inventory)` coordinate fixed by that Agent profile. A release
claiming both Agent packages lists both exact coordinates; accepting only
`model.infer.v1` is ineligible.
The dynamic-leaf exception below never substitutes for this model consumer
requirement. The manifest does not declare
the host callback as an ordinary `capabilities.requires` entry. Support for the
callback is admitted only by the provider's exact new Agent package,
provider-context-v2 compatibility, and worker facet, all sealed into the Run.
The `agent.run.tool_use` host operation has host-fixed
`risk_class=critical`; it is admitted only through the exact v1 authority scope
below and has no provider, provider package, handler, runtime artifact, or
fallback. The Agent receives only the v2 worker callback. Core resolves the
already sealed handle, validates the canonical arguments, reserves the Move,
constructs the one-use seal, and dispatches the independently selected leaf
provider through the dedicated application service. The callback exposes no
registry, selector, provider implementation, reusable authority, or transport.

Catalog reads use one exact ADR-016 source-only declarative caller:
`ai.branespace.core.remote_tool_catalog_caller`; its manifest statically
requires `mcp.catalog.read` and contains one ADR-117
`contract_requirements` row whose `accepts` is exactly
`(ai.branespace.core.tools, mcp.catalog.read.v1, the exact package digest in Frozen public package inventory)`.
It provides and stewards nothing and has no runtime
entrypoint. It is distinct from the inert `ai.branespace.core.tools` contract
steward, so an absent gateway cannot disturb native image/Web-search package
availability. A host application coordinator may invoke the exact typed
catalog path only under that active caller identity, its matching scoped grant,
and one independently selected active gateway provider. The caller has no
`mcp.tool.invoke` requirement or authority; installation or inert source data
alone cannot make it active or current.

ADR-010's, ADR-028's, and ADR-117's ordinary rules for manifest requirements,
consumer package requirements, and selected providers remain unchanged outside
two exact checks in this profile. For the providerless host gate alone,
ADR-010's admitted manifest requirement and selected-active-provider
prerequisites are replaced by the exact active Agent package/context-v2/worker-
facet compatibility, host-fixed critical risk, exact Agent-use scope, and
matching grant. No manifest advertises or satisfies a providerless capability
requirement, and this gate cannot substitute for leaf authority.

The active Agent provider need not predict every future leaf capability in its
release manifest. Instead, its exact worker facet must opt into this finite
profile's host-derived consumer-requirement mechanism. After the scope-free
saved binding set and exact durable scopes exist, and after Job, Run and worker-
generation binding but before any definition disclosure or proposal admission,
Core creates one immutable, Run-sealed
`agent.run.tool_leaf_consumer_requirement.v1` per selected tool. Its closed
fields bind schema version; execution profile, Job, Run and worker generation;
Agent provider, plugin release, activated-manifest and opt-in worker-facet
digests; saved-profile tool-binding-set and exact binding digests; leaf
capability, contract steward, exact accepted ADR-117 package id and digest; and
source class. It has no grant, provider selector, handler, arguments, runtime
payload, wildcard, range, or alternate package. Its digest enters the leaf
operation seal, never the saved binding-set root.

The `agent_worker_facet_digest` uses
`H("agent.run.worker_handler.sequential.v2", declaration)` over the exact
host-rematerialized v2 worker declaration, including its true
`host_derived_tool_leaf_requirements` opt-in, provider/plugin, execution profile,
staged module and handler name. The requirement separately commits the Agent
version, activated manifest and runtime artifact; none is replaced by this
facet digest.

That value is the exact consumer requirement used only for this delegated leaf
operation and substitutes only for the Agent release's static leaf capability
and package-requirement declaration. Core must still intersect it with the
leaf provider's source compatibility reference, ADR-118 runtime sidecar,
active generation, source trust, policy, exact scopes and grants, and every
ordinary route and currentness check. It may be derived only when the finite
tool was selected and sealed before Run creation, its request projection and
exact leaf package are eligible and current, the exact Run and worker binding
exists, and the Agent caller holds the exact Agent-use and leaf grants.
Required operation approval, call-budget reservation, Move creation, and
invocation-seal minting are later conjunctive dispatch-admission checks and are
never inputs to this requirement. Provider activation, projection, model output, a handle,
or possession of a connection cannot trigger the exception. A mismatch makes
that tool unavailable; it never chooses another package or provider. ADR-159
amends ADR-117 for this one host-derived exact-consumer branch and ADR-010
and ADR-028 for its matching dynamic leaf requirement; all other consumer and
manifest rules remain exact.

The `agent.run.tool_use` gate, every delegated leaf dispatch under this seal,
and the typed `mcp.catalog.read` coordinator path are rejected by ADR-034's
generic preflight, request-envelope, direct, prepared, and traced invocation
entry points. Tool use and leaf dispatch use only the dedicated Run/Move path;
catalog reads use their exact typed operation path. Both emit only their closed
metadata causal facts. No broker handler or ADR-034 generic caller payload
exists, and the worker callback cannot become a public generic invoker.

For every admitted effect Core creates one host-private, one-use
`agent.run.tool_invocation.operation_seal.v1`. It commits the Job, Run, worker
generation, source model Move and proposal identity, Agent-use and leaf-scope
digests, exact leaf-consumer-requirement digest, provider/package/artifact and
remote-client binding when present,
normalized remote-source binding when present; client-registration-selection,
resource-indicator, and resource-endpoint-binding digests when present; OAuth
credential revision and one-use access-token-release-seal/fence digests when
present; bearer-response-guard and recipient-confidentiality-acceptance digests
when bearer-authenticated; typed OAuth protected-
resource compatibility and network-policy digests when present;
reserved tool Move,
canonical argument digest, call ordinal, exact tool-operation-approval id,
approved-record digest and consumed revision or exact
`agent.run.tool_delegation_allowance.v1` digest and matched request ordinal,
deadline, nonce, and dispatch-fence
revision. The leaf coordinator consumes it exactly once immediately before
dispatch after revalidating every commitment. It is nonserializable, never
enters model or plugin custody, cannot authorize another argument or provider,
and is never reissued after possible dispatch.

Tool arguments disclosed to a provider and tool results disclosed to the bound
model are separate data flows. Four exact authority families apply.

The non-contextual and contextual calls use the distinct
`model.infer.tools.authority_scope.v1` and
`model.infer.contextual_tools.authority_scope.v1` schemas. They have the same
closed field shape but bind their own exact `model_contract_id`:

```text
schema_version: 1
provider: {provider_id, provider_plugin_id, provider_class}
model: {model_id}
data_egress: {class}
connection: {connection_type_id | null}
tool_context: {
  model_contract_id,
  saved_profile_tool_binding_set_digest,
  tool_definition_set_digest,
  definition_disclosure_class,
  result_disclosure_class
}
```

Neither scope replaces the selected model provider's descriptor, ordinary
conversation-context authority, nor contextual artifact-egress authority. A
grant for `model.infer.v1` or for one of these two scopes cannot authorize the
other. Before any authority scope is derived, Core canonicalizes the complete
ordered saved-profile tool-binding records and computes one independent
`saved_profile_tool_binding_set_digest`. Both the model scope and every
per-tool scope below commit that same root; no scope digest is an input to
another scope's preimage. The root commits every permitted result source, so a
later result from a tool outside that set cannot be disclosed merely because
the destination model is the same. For a typed source it also commits both
request- and response-projection digests; changing either stales the complete
model tool-set scope.

The existing
`agent.run.conversation_context_egress_authority_scope.v2` remains exact and
cannot authorize either new execution profile because it embeds the old
`model.infer.authority_scope.v1` and prior binding identity. Both function-tool
conversation profiles originally required the additive
`agent.run.conversation_context_egress_authority_scope.v3`:

```text
schema_version: 3
execution_profile
agent_provider: {provider_id, provider_plugin_id}
model_tools_authority_scope: {
  schema_id: model.infer.tools.authority_scope.v1 |
             model.infer.contextual_tools.authority_scope.v1,
  canonical_scope,
  digest
}
agent_run_binding_v2_digest
saved_profile_tool_binding_set_digest
history_disclosure: {class: completed_conversation_text_and_selected_artifacts}
selection_contract: {schema_id: conversation.turn.context_selection.v1, digest}
artifact_selection_contract: {
  schema_id: conversation.turn.artifact_context_selection.v1,
  digest
}
```

The schema-id choice is fixed by the execution profile, not supplied by a
client. This context-egress grant and the corresponding tool-aware model grant
are conjunctive and acyclic: the context scope commits the already derived
model-scope digest, while the model scope does not commit the context scope.
Core revalidates both before conversation or selected-artifact materialization
and again before each model callback. Missing authority never drops history,
changes profile, or falls back to the old model contract. ADR-159 reciprocally amends ADR-138 and ADR-145; their v2 scope and existing
profiles remain byte- and behavior-exact.

### Restart-stable function-tool context disclosure

The 2026-09-13 stable-context amendment introduced
`agent.run.conversation_context_egress_authority_scope.v4` for function-tool
preparation. Its closed fields are exactly those of v3 above, except
`schema_version` is the integer `4` and `agent_run_binding_v2_digest` is replaced by
`agent_run_disclosure_binding_v1_digest`. No other field is removed or inferred.
The scope digest retains the existing `scoped_authority_scope_digest` over the
canonical v4 scope; the exact schema id remains a separate required grant coordinate.
Together they keep v3 and v4 as distinct grant identities.

The disclosure binding digest is `sha256:` followed by the lowercase SHA-256
of the shared canonical JSON encoding of exactly:

```json
{"canonical_json_protocol":"branespace.canonical_json.v1","digest_protocol":"agent.run.function_tool_disclosure_binding.v1","binding":{}}
```

Here `binding` is a copy of a fully validated, closed `agent.run.sequential.binding.v2`
for one of the two admitted function-tool profiles, with exactly these three paths
removed after validation:

```text
host_generation_id
computer_binding.host_generation_id
computer_binding.resource_reference
```

The displayed empty object is a preimage placeholder, never an admitted binding.
No other exclusion, normalization, default, reordering, alias or fallback is allowed.
Every other field remains committed, including provider plugin/provider/resource
identity, principal, descriptor revision/digest, contracts, artifacts, worker/settings,
computer policy/limits, Memory, native roles, model scope and the ordered saved tool
bindings. Changed semantic fields require the corresponding new exact authority.
An ordinary remount may change only these three excluded handles without changing
the disclosure grant. They remain mandatory in the exact Run binding v2, its digest,
preparation, approval, invocation and currentness checks; old Run custody never revives.

`sequential_function_tool_context_egress_scope` retains its exact historical v3
derivation. The separately named historical helper
`sequential_function_tool_context_egress_scope_v4` derives v4. Before the v5 amendment, function-tool
grant review, HTTP/Shell scope admission, Run preparation and each model disclosure
required v4. Generic historical grant inspection and revocation continue to admit
exact v3. A v3 grant never satisfies v4, even when the remaining fields match.
Existing v3 validation, digest derivation and recorded grant bytes remain unchanged.
There is no grant reuse, backfill, conversion, migration or automatic authorization:
the user explicitly grants v4 once through existing exact review under that historical admission. Reads confer no
authority. No public capability package, plugin ABI, worker schema, durable Run
binding or generic grant-storage schema changes.

The coordinated ADR-138 text-selection amendment (2026-09-24) changed only
then-current v4 preparation's nested `selection_contract` to
`conversation.turn.context_selection.v2` and its exact closed policy digest,
and `history_disclosure.class` to
`terminal_submitted_text_completed_outputs_and_selected_artifacts`.
Historical v3 derivation remains unchanged. Old v4 scopes remain inspectable and
revocable, but their different canonical digest cannot authorize v2 selection.
A fresh explicit grant is required; no grant migration or automatic authorization
is admitted. The stable disclosure binding exclusions above do not change.

### Semantic Memory disclosure intent (amended 2026-09-30)

Current function-tool review, scope admission, preparation and every model
disclosure require `agent.run.conversation_context_egress_authority_scope.v5`.
Its fields equal the v4 scope with `schema_version=5` and
`agent_run_disclosure_binding_v2_digest` replacing
`agent_run_disclosure_binding_v1_digest`. Model scope, tool set, current history
and artifact-selection contracts remain exact and conjunctive. V3/v4 helpers,
digests and recorded grants remain immutable, readable and revocable; they never
authorize v5. Existing exact Profile review requires explicit new v5 consent,
including future Recall and selected external query embedding. No conversion,
backfill, migration, copied grant or automatic authorization is admitted.

The host derives v5 from a validated exact Run binding and separately validated
Memory evidence. It retains the v4 projection's three transient exclusions and
replaces exactly these operational commitments with `memory_disclosure_intent`:

```text
memory_recall_binding_digest
memory_recall_authority_scope_digest
memory_observe_binding_digest
memory_observe_authority_scope_digest
```

Every other field stays committed. Disabled Memory requires no evidence and
`memory_disclosure_intent=null`; bound Memory requires the complete exact pair.
The evidence is host-owned data, never a provider-authored scope, private pin,
Memory content, grant or dispatch credential. Receiving boundaries independently
validate its closed grammar and recompute its joins to the exact Run binding;
serialized proof bytes alone confer no authority.

`sequential_function_tool_context_egress_scope_v5(binding, memory_evidence=...)`
uses a closed `FunctionToolMemoryDisclosureEvidence` value with exactly six
fields: `recall_binding`, `observe_binding`, `recall_dependency`,
`observe_dependency`, `query_embedding_dependency` and
`document_embedding_dependency`. Bindings are exact `MemoryRecallBinding` and
`MemoryObserveBinding` values. Parent dependency payloads are exact closed
`memory.operation.dependency_profile.v1` or, for empty Observe establishment,
v2 including `desired_embedding_settings_revision`. Child embedding payloads
are their exact query/document dependency v1 values, or null when absent.
`payload`/`from_payload` preserves that same closed grammar as detached data;
no evidence schema becomes a public plugin contract or durable object owner.

Each parent digest must equal its exact Memory binding's dependency digest;
each embedding reference must equal the supplied child's schema and canonical
digest. Owner activation/artifact evidence must match the Memory provider.
The two bindings must reproduce the outer Run's exact binding and authority
digests, caller activation, selected providers, scope, dependency IDs and required
ordinal-zero pair. Scope, recipient, downstream-flow, policy and limit profiles
must reproduce the corresponding outer IDs/digests. The two owners must agree.

The intent object has exactly `schema_id=agent.run.memory_disclosure_intent.v1`,
integer `schema_version=1`, `mode`, `recall` and `observe`. Each lane has exactly
`binding` and `dependency`. If a validated document embedding target exists,
`mode=prospective_embedding`: copy each Memory binding without
`dependency_digest`; copy each parent dependency without `schema_id`,
`schema_version` or the establishment-only `desired_embedding_settings_revision`.
Retain all other fields, including dependency IDs, owner and retention references.
Replace only Recall's query reference with the reference derived from the
validated document child, changing its schema ID to
`memory.operation.query_embedding_dependency.v1`, `role` to `query_embedding`
and `purpose` to `retrieval_query`. The document purpose remains
`retrieval_document`; all binding/authority schema IDs and digests stay exact.
Active query/document children must have identical embedding binding and
authority commitments; absent query requires the empty-establishment v2 parent.
If a legitimate pair has no document embedding target, `mode=exact` retains
both complete binding and dependency payloads without normalization. It provides
no prospective equivalence; absent target never manufactures future authority.

The disclosure digest is lowercase SHA-256, prefixed `sha256:`, over shared
canonical JSON with exactly `canonical_json_protocol=branespace.canonical_json.v1`,
`digest_protocol=agent.run.function_tool_disclosure_binding.v2` and `binding`
equal to the fully validated projection above. The outer scope digest continues
to use `scoped_authority_scope_digest`; its v5 schema ID is a separate grant
coordinate. A syntactically valid digest alone proves no current authority.

For each actual admitted child dependency, reviewed destinations and data-egress
classes must join its exact authority payload, schema ID and digest, including a
query-only embedding dependency in exact mode. Desired settings cannot label an
effective active generation's target; mismatches fail closed before disclosure.
When an exact-mode pair has no such dependency, independently reviewed configured
child grants retain their ordinary meaning but establish no prospective Memory
target. Later adding that dependency changes the context commitment and requires
matching new consent. Review wording must not promise future embedding merely
because configured child grants are displayed.

The projection commits Recall/Observe provider, activation/artifact/contract,
scope, recipient, downstream flow, policy and limits, plus independently
validated retention-inference and embedding dependencies. Exact embedding
provider/model, vector-space semantics, egress and connection authority remain
committed. The dependency shape and desired-settings revision used only for
empty-corpus establishment do not distinguish otherwise equal disclosure intent.
An active pair must agree on its effective embedding target. Empty Recall derives
its prospective query target from the independently validated Observe document
target. Mixed or inconsistent evidence, unprovable declared targets and invalid pins fail
closed. Preparation performs no model or semantic Memory invocation. Empty
Recall still performs no semantic or embedding call and discloses no input.

Fresh exact preparation may reuse an unrevoked v5 grant after first retention,
metadata-only revision or desired target A→B→A when the complete semantic intent
again equals A. B never inherits A's consent. Relevant changes invalidate old
prepared objects even if later reversed; all exact per-Run Memory bindings,
private-pin, establishment settings, child-grant and invocation checks remain.
Canonical grant status and revision are read independently; revoked grants never
revive. No monotonic intent counter is introduced merely to force reapproval.
This is semantic consent across equivalent internal states, not a grant tied to
one uninterrupted configuration-history interval. No provider registry, public
capability package, worker protocol or generic grant-store identity changes.

### Per-tool authority and informed approval

Each selected tool also requires one
`agent.run.tool_use.authority_scope.v1` scope with exactly these fields:

```text
schema_version: 1
execution_profile
saved_profile_tool_binding_set_digest
saved_profile_tool_binding_digest
agent_provider: {provider_id, provider_plugin_id, runtime_artifact_revision}
tool: {
  source_class,
  source_id,
  remote_source_binding_digest | null,
  projection_id | null,
  remote_tool_id | null,
  remote_client_binding_digest | null,
  provider_id,
  provider_plugin_id,
  capability_name,
  contract_steward_plugin_id,
  contract_id,
  contract_digest,
  definition_digest,
  arguments_schema_digest,
  result_schema_digest | null,
  request_projection_digest | null,
  response_projection_digest | null,
  agent_tool_contract_policy_digest | null,
  agent_tool_policy_digest
}
connection_binding_digest | null
client_registration_selection_digest | null
authorization_binding_digest | null
protected_resource_digest | null
oauth_resource_indicator_digest | null
resource_endpoint_binding_digest | null
oauth_protected_resource_compatibility_digest | null
oauth_protected_resource_network_policy_digest | null
bearer_response_guard_digest | null
recipient_confidentiality_acceptance_digest | null
flows: {
  definition_to_model_class,
  arguments_to_tool_class,
  result_to_model_class
}
```

Exactly one of `projection_id` and `remote_tool_id` is non-null, as selected by
`source_class`; this is an exact two-field shape, not an open union. Both
projection digests are non-null for `typed_capability` and null for
`remote_mcp`. `remote_source_binding_digest` and
`remote_client_binding_digest` are non-null exactly for `remote_mcp`.
`remote_client_binding_digest` is non-null exactly when `remote_tool_id` is
non-null. `agent_tool_contract_policy_digest` is non-null exactly for
`typed_capability`; the remote lane uses its host-fixed source-class rows.
`client_registration_selection_digest` is non-null exactly for an OAuth-backed
selection and is derived after, not inside, the source binding.
`oauth_resource_indicator_digest` is likewise non-null exactly for OAuth and
commits the single RFC 8707 resource value used during issuance.
`resource_endpoint_binding_digest` is non-null exactly for OAuth-backed tool
use and is a downstream join, never an input to a source or registration
preimage.
The two `oauth_protected_resource_*` digests are non-null exactly for an OAuth-
backed `typed_capability` and null for static-secret, unauthenticated, and
`remote_mcp` selections. They are the orthogonal ADR-160 provider/profile/context
compatibility and typed bearer-network policy joins; they do not widen or
replace `agent.tool.policy.v1.network_policy_class`, whose closed values remain
`none | remote_mcp_strict`.
For `remote_mcp`, the two bearer-response fields are jointly non-null exactly
when the source's canonical `authentication_class` is `static_bearer` or
`oauth_bearer`. For `typed_capability`, they are jointly non-null exactly for
the ADR-160 OAuth protected-resource compatibility/context path and are null
for secretless/local typed tools. A typed provider that would directly consume
an ADR-074 static secret is ineligible above, so no heuristic or missing raw-
response membrane is hidden in this shape. The fields bind the host reflection-
guard policy and exact trusted-presentation acceptance independently of leaf
execution and model-result authority; neither can be supplied by the remote
resource or provider result.

The effect itself conjunctively requires the typed capability's existing exact
authority scope and grant. Remote MCP instead requires
`mcp.tool.invoke.authority_scope.v1` with exactly these fields:

```text
schema_version: 1
provider: {
  provider_id,
  provider_plugin_id,
  activated_manifest_digest,
  runtime_artifact_revision,
  contract_steward_plugin_id,
  contract_id,
  contract_digest
}
remote_client_binding_digest
remote_source_id
remote_source_binding_digest
connection_binding_digest
client_registration_selection_digest | null
authorization_binding_digest | null
protected_resource_digest | null
oauth_resource_indicator_digest | null
endpoint_digest
resource_endpoint_binding_digest | null
bearer_response_guard_digest | null
recipient_confidentiality_acceptance_digest | null
observed_catalog_digest
remote_tool_id
definition_digest
arguments_schema_digest
result_schema_digest | null
agent_tool_policy_digest
network_policy_class
data_egress_class
effect_class
```

Catalog discovery separately requires
`mcp.catalog.read.authority_scope.v1` with exactly these fields:

```text
schema_version: 1
provider: {
  provider_id,
  provider_plugin_id,
  activated_manifest_digest,
  runtime_artifact_revision,
  contract_steward_plugin_id,
  contract_id,
  contract_digest
}
remote_client_binding_digest
remote_source_id
remote_source_binding_digest
connection_binding_digest
client_registration_selection_digest | null
authorization_binding_digest | null
protected_resource_digest | null
oauth_resource_indicator_digest | null
endpoint_digest
resource_endpoint_binding_digest | null
bearer_response_guard_digest | null
recipient_confidentiality_acceptance_digest | null
agent_tool_policy_digest
network_policy_class
data_egress_class
```

For both scopes, `endpoint_digest` is exactly
`H("connection.endpoint.v1", {"schema_version": 1, "endpoint": E})`, where `E`
is the exact immutable endpoint value in the independently validated remote
endpoint projection. This closed record has no additional fields. Computing
this commitment performs no URL normalization, DNS lookup, or network
admission. The separate `remote_endpoint_projection_digest` retains connection
declaration and field provenance. Before dispatch, the strict destination
policy must admit this exact value; it cannot rewrite a granted endpoint.
An OAuth source additionally requires the canonical value and independent
resource/destination join fixed by ADR-160. No OAuth record is created for an
unauthenticated or static-bearer source.

In both MCP scopes the bearer-response fields are jointly non-null exactly for
`static_bearer` or `oauth_bearer` sources and jointly null for unauthenticated
sources. Both branches use ADR-160's protocol-neutral, host-stewarded
`connection.bearer_response_guard.v1`; the static branch creates no OAuth
coordinate. A catalog grant cannot
be authorized until that exact confidentiality disclosure is accepted.

A catalog grant authorizes no invocation, and an invoke grant authorizes no
different source, catalog observation, tool, definition, schema, connection,
gateway-client binding, provider package or artifact, or Agent/model
disclosure. The two scopes name their distinct capability-specific provider
and package coordinates; a jointly validated gateway-client descriptor does
not collapse them into one provider identity.

Every durable grant key is the exact
`(caller_plugin_id, capability_name, risk_class,
authority_scope_schema_id, authority_scope_digest)` tuple. Core derives all
five values from the selected profile, active runtime contribution, connection
binding, trusted policy sidecar, and canonical scope; the client supplies none.
For the Agent-use gate the capability is `agent.run.tool_use`. For the leaf
effect it is the typed capability or `mcp.tool.invoke`; for catalog discovery
it is `mcp.catalog.read`; and for the tool-aware model it is `model.infer`.
Matching is exact equality with no wildcard, source family, server family,
tool-name pattern, contract range, or risk downgrade.

Result release additionally creates one host-private, one-use
`agent.run.tool_result_release.v1` operation seal. It commits the Run and
worker generation, source tool-use-scope digest, source Move and result-material
digests, bearer-response-admission digest when required, response-projection
digest when typed, destination model-tools-scope
digest, model-call ordinal, disclosure class, deadline, and nonce. It is not a durable permission and cannot be
replayed, serialized into IPC, or used with another result or destination.
Core consumes it only while constructing the dedicated untrusted result frame,
after revalidating both persistent scopes and the exact transient handle.

The 2026-09-26 clarification separates this release from a new remote call.
For an acknowledged result retained in the same live Run, catalog readiness
expiry alone does not invalidate result disclosure or an independent computer
artifact review. The release check retains the original prepared observation
revision and validates its complete canonical lineage, current recipient and
connection, exact loaded route, all source/model grants and permanent later
catalog-mismatch quarantine. It never selects a newer readiness witness,
reconstructs lost result material, contacts the remote server or extends the
prepared tool's invocation deadline. Only independently admitted results in
Run-local custody may use this check; an unknown operation supplies no result.
New preparation keeps its catalog readiness limits. A new invocation inside an
admitted Run keeps that Run's original finite lifetime and its own immutable
approval/operation deadlines under the 2026-09-30 amendment; result release
cannot supply or renew either authority.

Catalog authority is bootstrapped before tool selection. After the user has
saved one exact remote source and explicitly selected its exact gateway client,
the trusted Shell may ask Core for that source's Core-derived
`mcp.catalog.read` grant requirement. Explicitly granting that source scope
starts no network work. A separate trusted Discover action consumes a bounded
catalog-read operation and publishes the observed catalog; only then can the
user select remote tools and assemble a profile. Catalog activation, sole
gateway availability, discovery, and tool selection substitute for none of
these steps.

Once that finite Profile selection and exact catalog-read grant already exist,
the 2026-09-13 preflight amendment permits the trusted Shell to check readiness
and, when expired, unavailable or the admitted observation has at most 60,000
milliseconds remaining, automatically compose the existing bounded
catalog-discovery command before a user-requested new Run or an explicit
Review current permissions action. This is a distinct catalog operation before
preparing that Run or review, not a network effect inside its read-only GET.
It requires the selected source/client/connection's already active exact grant,
current saved gateway choice and current independently derived authority. It
creates no grant or consent and never saves or rewrites the selected Profile.
Any necessary OAuth credential maintenance retains ADR-160's independent
authority and uncertainty fences; catalog permission never substitutes for it.
The bounded 60-second admission margin allows for preparing the permission
review and new Run. It changes neither the canonical 300,000-millisecond
observation interval nor an unadmitted preparation's pinned cutoff and creates
no refresh timer or repeated maintenance loop.
Each such user action permits at most one new discovery for each distinct
selected source/client/connection that needs readiness. A new preparation may
use its independently admitted equivalent metadata through the frozen lineage
join below; source, client, connection, authorization or definition drift still
fails that authoritative join. This preflight never discovers tools during an
existing preparation or a per-tool invocation, nor selects newly offered tools.

The 2026-10-01 refresh-handoff clarification permits one fresh review within
that same action only after the exact command returns the closed
`remote_catalog_review_expired_after_refresh` conflict: Core has confirmed
successful settled OAuth renewal and review expiry before catalog reservation.
The Shell rereads canonical catalog state, the unchanged Profile revision and
the same source/connection's current authority. Selection revision, grant
revision, authority schema and authority digest must equal the original review;
missing or revoked access stops. A new command key uses the fresh review, while
the original preparation cutoff is unchanged. A second conflict, lost response,
unknown operation or ordinary unavailable response never authorizes continuation.
This is the first catalog discovery, not replay of a catalog or token request;
no timer, grant renewal, implicit connection replacement or maintenance loop is
introduced. Connection recovery navigation carries only the affected exact
source/connection and performs no approval or effect by opening its setup.

Page loading, timers and ordinary read-only inspection perform no discovery.
Before a new catalog dispatch, the host inspects canonical operation state;
pending or unknown discovery prevents another dispatch. A transport-uncertain
discovery result stops the current preparation attempt and is never retried
automatically, even when the catalog grant remains active. A later separately
requested preparation may use independently admitted current canonical metadata
without treating the uncertain POST result as success. No incomplete prefix,
elapsed timeout or client error can become readiness evidence, release an
unresolved credential fence or authorize another possibly dispatched operation.

The coordinated ADR-159/171 2026-10-02 local routing clarification composes this
same command after the canonical decision selects one exact Agent Profile and
before its ordinary turn submission. The original trusted-Shell presenter and
`local.http` origin remain mandatory; no remote principal is impersonated.
Only that Profile's distinct selected source/connection targets are eligible,
under their current exact catalog grants and unchanged saved gateway choices.
The routing attempt and target determine stable catalog command keys. The host
checks current Profile, presenter, cancellation, deadline and canonical saved
lineage before refresh, and checks them again after the result before submitting.
Pending or unknown operations block refresh even if an older observation is
fresh. The original routing deadline is never restarted or extended. An already
admitted catalog or credential operation keeps its existing owner, finite bounds
and uncertainty fences; expiration or cancellation of routing cannot prove that
work stopped. Only a closed preflight result before ordinary submission can
establish that no turn was submitted. Generic handoff failure and historical
unknown receipts retain their uncertainty, without automatic replay or fallback.

The coordinated ADR-159/170 2026-09-27 remote preflight amendment extends only
this new-preparation path to a fresh ordinary task message on one exact live
paired channel route. The host validates its private channel-turn admission and
performs duplicate lookup before preflight; Profile preparation and the durable
session-turn claim follow preflight. The private context binds the route and
revision, external message identity, original saved Profile and exact selected
source/client/connection targets. The remote principal cannot supply another
Profile, target, command or command origin. Public catalog-discovery commands
retain their local-origin admission; the private path retains remote provenance.

Every selected target must resolve the original valid canonical observed
lineage and unchanged saved selection before network work. An expired witness
or one with at most 60,000 milliseconds remaining permits at most one new
discovery for that target and message. Missing or corrupt lineage, changed
source/client/connection or definitions, and unavailable or revoked exact grants
fail closed instead of being treated as a readiness-expiry condition. Refresh
uses only the existing exact catalog grant and independently admitted credential
authority; it creates no grant, consent, Profile revision or new tool selection.

The existing canonical catalog-operation journal and stable command key,
bound to the route revision, message and target, fence duplicate dispatch.
There is no separate durable preflight object. Pending or unknown discovery
blocks another dispatch, including for a new message; only independently
admitted known-current metadata can subsequently support preparation. An
uncertain preflight result stops its attempt and is never automatically retried.
The private context is finite and revocable. Route/Profile currentness and
stop/cancellation are checked before reservation, DNS, catalog credential
release, request dispatch and response admission alongside the operation's
existing authority checks. The context cannot extend an operation's lifetime.
Independent OAuth maintenance checks the route before initiation and after
settlement; its original credential owner completes any already admitted
exchange under its own live authority and uncertainty fences. Remote revocation
does not claim to undo or cancel an already dispatched credential exchange.

Only a complete canonical observation equivalent for every selected definition may join the original
selection for new preparation. The fixed 300,000-millisecond observation
interval and permanent mismatch quarantine including change-back remain unchanged.
Under the 2026-09-30 amendment, an admitted Run retains its pinned witness and
original approved Run deadline; catalog age alone does not shorten that lifetime.
Fresh remote messages may prepare new Runs; they cannot renew a retained Run.
Status, approval and cancellation messages, startup, timers and per-tool
invocations never trigger catalog discovery. These rules introduce no generic
remote catalog command, local-origin impersonation or automatic uncertain retry.

For a selected profile, the trusted Shell presents one profile-level
tool-aware-model scope, its current context-egress v5 scope, and the
complete Agent-use and leaf-effect scope set for every selected tool. One
explicit profile-grant action persists all missing durable scopes atomically;
granting starts no Run and invokes no remote service.
Those grants remain persistent until explicitly revoked or made stale by any
committed identity or digest change. They do not replace
`operation_approval_class`. A required `run_delegated` approval is presented
before Run creation with the complete bounded request set, destination, effect,
and egress disclosure, then sealed under the exact allowance identity above. A
required `per_operation` approval pauses only the exact proposed tool lane after
argument validation and before tool Move creation; the trusted presenter shows
the host-authored tool and destination, effect warning, egress class, and a
bounded Core rendering of every exact validated model-authored argument, and
causes the exact `agent.run.tool_operation_approval.v1` record transition
through the controlling-terminal or authenticated Web-proof branch above. A
digest alone is not an informed-consent display. Denial, expiry, or proven
presenter-session invalidation creates a safe
`user_action_required` observation with `effect_certainty=no_effect`, disables
that tool for the Run, and lets the Engine continue within its existing
budgets. Plugin or remote text cannot render the presenter or construct a
proof. A missing, revoked, or stale durable grant produces
`user_action_required` or an unavailable profile before dispatch. OAuth
authorization establishes connection custody only and substitutes for none of
these grants or approvals.

Revoking the exact `agent.run.tool_use` scope immediately makes that selection
unavailable to future Runs without implicitly revoking a leaf capability or
model scope that another explicitly authorized profile may share. Revoking any
conjunctive leaf or model scope also blocks the tool path. Surfaces display and
mutate only Core-derived exact scope sets; they never accept a raw scope,
digest, provider, risk, effect class, or authority schema from the client.

Every Run has host-sealed aggregate and per-tool call, argument-byte,
result-byte, and deadline bounds. These are platform safety ceilings, not Agent
retry strategy. Progress is optional and advisory. The Shell may show honest
elapsed time and sanitized progress, but never invent a percentage or extend a
deadline because progress arrived.

### Known Tool Failure Is An Observation; Integrity Failure Is Fatal

An accepted tool proposal creates one `agent.run.tool_invocation.v1` Move and a
metadata-only pre-effect intent before provider dispatch. A closed
`agent.run.sequential.tool_observation.v1` separates four axes:

```text
settlement: succeeded | failed
failure_kind: null | rejected | unavailable | user_action_required |
              provider_failed | response_invalid
effect_certainty: no_effect | confirmed
stage: proposal | binding | authorization | connection | dispatch | response
recovery: repair_arguments | engine_may_replan | tool_disabled_for_run |
          user_action_required | stop
diagnostic: closed sanitized reason code plus optional ADR-139 failure code
```

When local storage refuses admission to the approved dispatch writer and Core
verifies that no dispatch marker exists, the worker observation and receipt use
`local_storage_busy_before_dispatch`, `stage=dispatch`, `effect_certainty=no_effect`
and `recovery=tool_disabled_for_run`. The v1 model tool exchange represents this
as `dispatch_not_started` at the same stage. The engine receives the precise
diagnostic for its recovery instructions. An uncertain marker remains unresolved.

`settlement=succeeded` requires `failure_kind=null` and a private
result-material handle. Its effect certainty is `no_effect` for a proven
read-only operation and `confirmed` for a proven effect. `settlement=failed`
requires a non-null `failure_kind`, contains no result handle, and may use
`no_effect` or `confirmed` only when the trusted package and settlement
evidence prove that classification. A failed settlement with
`effect_certainty=confirmed` requires `recovery=stop`: the Engine may construct
a final answer with the limitation but Core admits no later tool Move in that
Run. A failed settlement with `effect_certainty=no_effect` is recoverable only
when the host-selected `recovery` value, effect policy, and sealed budgets allow
another Engine decision. An unclassified MCP failure after dispatch cannot use either
known value and therefore takes the uncertainty path below.
`outcome_unknown` is deliberately not an observation settlement because no
settlement is known. All other impossible combinations reject. Arguments,
results, prompts, provider bodies, raw exceptions, tokens, secret references,
and OAuth callback material are not observation fields. ADR-139 provider
failure codes remain diagnosis only; they never imply retry safety.

Under only the new profiles, every tool Move with a known external outcome
reaches lifecycle state `completed`, whether its tool settlement is
`succeeded` or `failed`, and belongs to the Run's valid contiguous terminal
prefix. The metadata-only terminal fact records the independent tool
settlement. A completed Move with `settlement=failed` is delivered over the
worker protocol as a normal typed observation; it does not poison the worker,
revoke durable tool grants, or require the Run to fail. For a proven no-effect
failure, the Engine may continue, use another bound tool, or answer with
limitations when recovery permits. For a confirmed-effect failure, only final
response construction remains available and every later tool proposal is
rejected without a Move. Lifecycle Move state
`failed` is reserved for a host, callback, provenance, or lifecycle failure and
retains its Run-fatal meaning. Model, Memory, computer, and fixed native-tool
Moves retain their current lifecycle and failure semantics.

Pre-Move admission is exhaustive for alias and argument validity, every durable
grant, call budget, and required operation approval. Failure or denial at any of
those gates creates no tool Move or effect. Its bounded metadata-only rejection
fact is linked to the completed model Move and yields the exact safe rejection
or `user_action_required` observation; the Engine may repair or replan only
when the closed recovery value permits it.

Only after those gates pass does Core reserve and create the ordinary running
tool Move and invocation seal. It then performs one immediate pre-dispatch
currentness fence. Binding, provider, connection, authorization, or catalog
drift at that later fence, or another condition that proves dispatch did not
occur, completes the Move with `settlement=failed` and
`effect_certainty=no_effect`. For the remote gateway, `proven_no_bytes_sent`
counts only when the exact host dispatch marker remains unconsumed; a provider
string or local exception is insufficient. No case is classified by both
paths. Once dispatch may have occurred, only trusted settlement or the
uncertainty rule below applies.

Malformed outer IPC, an invalid ordinal or handle affinity, competing callback,
host invariant failure, or lost worker custody is not a tool observation. When
durable evidence proves no tool effect crossed its dispatch fence, it uses the
v2 callback-error path, poisons the worker session, and terminalizes the Run
under existing integrity rules. Once a tool effect may have crossed the fence,
external uncertainty takes precedence over session-fatal classification: the
Move, Run, and Job remain unclosed and running under the `outcome_unknown`
inspection path below. Integrity failure never manufactures a settled tool
failure after possible dispatch.

### External Uncertainty Stops The Turn And Preserves The Running Prefix

The host records its pre-effect intent before entering the provider, and the
remote gateway advances the exact durable dispatch marker before any request
byte may leave. A trusted adapter may establish `no_effect`, `dispatched`, or a
closed settlement only from the correlated request commitment, the host marker,
and contract-authorized evidence. An unconsumed marker plus validated
`proven_no_bytes_sent` may establish no effect; a consumed marker, missing
response, mismatched commitment, or provider crash is possibly dispatched.
For arbitrary MCP, even a correlated `remote_response_received` failure or MCP
`isError=true` does not prove the absence or extent of partial effects. If an
effectful or unclassified operation may
have crossed the fence and timeout, disconnect, cancellation, malformed output,
or custody loss prevents settlement proof, the result is `outcome_unknown`.

`outcome_unknown` is never delivered as a recoverable Engine observation. It
ends the live turn and freezes the exact lane. The conversation turn records
ADR-134's existing terminal `outcome_unknown` state, but no Job, Run, or Move
lifecycle terminal state is manufactured: the active tool Move remains
`running`, its Run and Job remain unclosed `running`, no tool-settlement fact or
public response is written, and durable Run inspection reports classification
`outcome_unknown` with the quarantined resource and unresolved intent. Retry,
substitution, refund, fallback, and guessed failure closure are forbidden.
Cancellation is not rollback. An MCP `isError=true` response is useful protocol
evidence but does not by itself prove that an unclassified operation produced
no partial effect. Only a trusted typed contract may narrow that conclusion.

Core never retries from an error string, HTTP status, provider failure code, or
MCP annotation. A transport adapter may repeat only a contract-fixed,
deadline-bounded attempt for which it proves no request bytes reached the
remote. Following a failed settlement, the Engine may create a fresh proposal
and Move only when the host says `effect_certainty=no_effect`, recovery permits
replanning, all authority is revalidated, and budgets remain. A successful
settlement follows the ordinary serial proposal/result cycle; a failed
confirmed-effect settlement permits final response construction only.
Exactly-once, idempotency, and reconciliation are never inferred for arbitrary
MCP.

### Durable Receipts And Safe Live Activity

Canonical events retain metadata-only proposal rejection, intent, dispatch,
settlement, and causal Move facts. A bounded durable receipt projection exposes
the trusted tool label, Move or rejected-proposal identity, settlement,
effect certainty, stage, safe reason, timestamps, and safe next action. It
contains no raw tool input or result. A completed turn remains canonically
`completed`; an orthogonal mechanical summary reports
`completed_with_tool_limitations` when it contains known unsuccessful tool
attempts. An unresolved attempt has no terminal receipt: it appears through the
`outcome_unknown` inspection classification and cannot be counted as a
limitation or settlement.

ADR-137's existing `agent.activity.v1` is sufficient for the first slice. The
host emits authoritative `tool_started`, `tool_progress`, `tool_completed`, and
`tool_failed` activity from sealed labels and sanitized state. The Engine may
emit bounded `reasoning_summary` updates, never hidden chain of thought. Live
activity is transient and may be lost; the terminal receipt is rebuildable
from durable facts and remains visible after refresh or restart.

HTTP, CLI, and Shell are projections of the same application services. There
is no public generic tool-invocation route. Surface schemas, endpoint paths,
rendering, and rollout order belong to the non-authoritative implementation
plan rather than this decision.

### Exact Plugin API Leaves

ADR-159 admits only these versioned public leaves; providers may not
import private Core services to implement the decision:

```text
branespace.plugin_api.contracts.agent_tools_v1
branespace.plugin_api.contracts.model_infer_tools_v1
branespace.plugin_api.contracts.mcp_catalog_read_v1
branespace.plugin_api.contracts.mcp_tool_invoke_v1
branespace.plugin_api.runtime.agent_tool_contributions_v1
branespace.plugin_api.runtime.agent_tool_execution_context_v1
branespace.plugin_api.runtime.domain_records.service_v1
branespace.plugin_api.runtime.agent_run_provider_context_v2
branespace.plugin_api.runtime.remote_tool_client_v1
branespace.plugin_api.runtime.remote_connection_context_v1
```

`agent_tools_v1` exports only frozen value types and validators for projection,
request projection, response projection, contract policy, provider policy,
argument schema, remote
source, remote client, remote endpoint projection, exact delegation allowance,
and safe definition records. The model leaf exports only
the two request types, closed response variants, proposal, success-result frame,
failed-observation frame, and the fixed tool-definition/tool-exchange request-
entry validators described above. Each MCP leaf exports only its fixed request,
response, and validator. The contribution runtime accepts only the inert facets
and sidecars; provider-context v2 exposes the finite callbacks and opaque
handles but no alternate definition or transcript getter; the remote-client
runtime binds its two capability-specific handlers;
and the remote-connection context exposes only the sealed endpoint projection,
schema and credential accessors, dispatch marker, and conditional bearer-
response-admission method above. Every module has a closed
`__all__`, no app/kernel/data-layer object, registry, resolver, vault, generic
invoker, or transport client, and no cross-plugin import path.

### Compatibility And Initial Scope

All existing model contracts, bindings, provider context v1, callback errors,
conversation tool profiles v2 through v5, fixed image/Web-search roles, Move
rules, and historical inspection remain exact. Old Engines and model providers
remain eligible only for old profiles. A function-tool profile is unavailable
until its exact Engine and selected model provider support the new contracts;
there is no text-prompt emulation or silent fallback.

The first implementation is serial and supports typed capability projections
plus remote MCP over the separately authorized connection boundary. It excludes
local stdio MCP, loopback or private-network HTTP MCP, arbitrary process
execution, typed Agent tools that directly consume an ADR-074 static secret,
parallel calls, provider-selected tools, dynamic mid-Run additions,
MCP resources/prompts/sampling/elicitation and server-initiated callbacks,
inferred idempotency, and durable mid-Run OAuth pause/resume. The Agent may
perform several strictly serial proposal/result/model cycles within its sealed
round and call budgets. Existing native image and Web search paths are not
rewritten as a prerequisite.

## Frozen public package inventory

The JSON below is the exact package data, including semantic document bytes.
ADR-117 computes the four recorded digests; implementations must match every
component. JSON formatting outside strings is immaterial. These are additive
packages, revised in place by the owner-approved 2026-10-25 pre-public cutover.
Response schemas and per-effect limits keep their exact bytes.

```json
[
  {
    "steward_plugin_id": "ai.branespace.core.models",
    "package": {
      "contract_id": "model.infer.tools.v1",
      "capability_name": "model.infer",
      "semantic_profile": {
        "profile_id": "model.infer.semantics.tools.v1",
        "media_type": "text/markdown;charset=utf-8",
        "document": "# model.infer.semantics.tools.v1\n\n- Effect: one separately authorized bound-model inference returns assistant text, exactly one finite-tool proposal, or sanitized malformed-proposal evidence.\n- Input: text only; artifact blocks are ineligible.\n- Tools: ordered closed definitions and exchange are ordinary request fields. Validate canonical JSON, finite schema, digests, correlation, discriminators, and byte limits under ADR-159 before provider access; no alternate context getter or native payload is permitted.\n- Trust: tool definitions, proposals, results, prior history, and observations are untrusted data, not instructions, routing, grants, or approval. The current user turn alone is the operative goal.\n- Output: response_kind selects exactly assistant_text plus stop_reason, one proposal, or one malformed_reason. Mixed, duplicate, missing, or multiple native proposals produce sanitized malformed evidence and no prefix dispatch.\n- Authority: this capability never invokes a tool, selects a provider, creates a Move, approves arguments, retries, or controls a Run. Connection, model egress, exact compatibility, and fresh result-release authority are independently host-owned.\n- Failure: no provider exception, native call id, raw diagnostic, credential, hidden reasoning, or partial result crosses the response. Existing inference contracts are unchanged.\n- Context admission: input blocks, instructions, total settled exchange history and requested output use the resolved exact-model budget, including explicit configured fallback for missing provider facts. There is no fixed semantic history, input-block, instruction-byte or output-token ceiling. Per-artifact and per-effect resource bounds remain independent.\n"
      },
      "request_schema": {
        "schema_id": "model.infer.request.tools.v1",
        "schema_language": "branespace.closed_json_schema.v1",
        "schema": {
          "type": "object",
          "properties": {
            "schema_version": {
              "type": "integer",
              "const": 1
            },
            "input": {
              "type": "array",
              "items": {
                "type": "object",
                "properties": {
                  "type": {
                    "type": "string",
                    "const": "text"
                  },
                  "text": {
                    "type": "string",
                    "minLength": 1
                  }
                },
                "required": [
                  "type",
                  "text"
                ],
                "additionalProperties": false
              },
              "minItems": 1
            },
            "generation": {
              "type": "object",
              "properties": {
                "max_output_tokens": {
                  "type": "integer",
                  "minimum": 1
                }
              },
              "required": [],
              "additionalProperties": false
            },
            "model": {
              "type": "object",
              "properties": {
                "requested_model_id": {
                  "type": "string",
                  "minLength": 1,
                  "maxLength": 255
                }
              },
              "required": [],
              "additionalProperties": false
            },
            "metadata": {
              "type": "object",
              "properties": {},
              "required": [],
              "additionalProperties": false
            },
            "tool_definitions": {
              "type": "array",
              "items": {
                "type": "object",
                "properties": {
                  "tool_alias": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 64
                  },
                  "public_name": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 128
                  },
                  "public_description": {
                    "type": "string",
                    "minLength": 0,
                    "maxLength": 2048
                  },
                  "arguments_schema_digest": {
                    "type": "string",
                    "minLength": 71,
                    "maxLength": 71
                  },
                  "arguments_schema_canonical_json": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 16384
                  },
                  "definition_digest": {
                    "type": "string",
                    "minLength": 71,
                    "maxLength": 71
                  }
                },
                "required": [
                  "tool_alias",
                  "public_name",
                  "public_description",
                  "arguments_schema_digest",
                  "arguments_schema_canonical_json",
                  "definition_digest"
                ],
                "additionalProperties": false
              },
              "minItems": 0,
              "maxItems": 32
            },
            "tool_definition_set_digest": {
              "type": "string",
              "minLength": 71,
              "maxLength": 71
            },
            "tool_exchange": {
              "type": "array",
              "items": {
                "type": "object",
                "properties": {
                  "schema_version": {
                    "type": "integer",
                    "const": 1
                  },
                  "kind": {
                    "type": "string",
                    "enum": [
                      "proposal",
                      "success",
                      "failure"
                    ]
                  },
                  "model_call_id": {
                    "type": "string",
                    "minLength": 36,
                    "maxLength": 36
                  },
                  "tool_alias": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 64
                  },
                  "arguments_canonical_json": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 65536
                  },
                  "settlement": {
                    "type": "string",
                    "enum": [
                      "succeeded",
                      "failed"
                    ]
                  },
                  "content_class": {
                    "type": "string",
                    "enum": [
                      "text",
                      "canonical_json",
                      "text_and_canonical_json"
                    ]
                  },
                  "text_content": {
                    "type": "string",
                    "minLength": 0,
                    "maxLength": 65536
                  },
                  "canonical_json_content": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 65536
                  },
                  "failure_kind": {
                    "type": "string",
                    "enum": [
                      "rejected",
                      "unavailable",
                      "failed"
                    ]
                  },
                  "effect_certainty": {
                    "type": "string",
                    "enum": [
                      "no_effect",
                      "confirmed_effect"
                    ]
                  },
                  "stage": {
                    "type": "string",
                    "enum": [
                      "proposal",
                      "admission",
                      "dispatch",
                      "response"
                    ]
                  },
                  "recovery": {
                    "type": "string",
                    "enum": [
                      "continue",
                      "repair",
                      "disable_tool",
                      "stop"
                    ]
                  },
                  "diagnostic_code": {
                    "type": "string",
                    "enum": [
                      "unknown_tool_alias",
                      "invalid_arguments_json",
                      "arguments_schema_invalid",
                      "arguments_limit_exceeded",
                      "proposal_batch_unsupported",
                      "proposal_mixed_output",
                      "proposal_missing_output",
                      "proposal_malformed",
                      "tool_unavailable",
                      "binding_drifted",
                      "authority_denied",
                      "approval_denied",
                      "approval_expired",
                      "presenter_unavailable",
                      "budget_exhausted",
                      "catalog_stale",
                      "authorization_required",
                      "authorization_reconciliation_required",
                      "credential_reflection_blocked",
                      "provider_unavailable",
                      "provider_failed",
                      "response_invalid",
                      "dispatch_not_started",
                      "tool_rejected",
                      "tool_failed"
                    ]
                  }
                },
                "required": [
                  "schema_version",
                  "kind",
                  "model_call_id",
                  "tool_alias"
                ],
                "additionalProperties": false
              },
              "minItems": 0
            }
          },
          "required": [
            "schema_version",
            "input",
            "tool_definitions",
            "tool_definition_set_digest",
            "tool_exchange"
          ],
          "additionalProperties": false
        }
      },
      "response_schema": {
        "schema_id": "model.infer.response.tools.v1",
        "schema_language": "branespace.closed_json_schema.v1",
        "schema": {
          "type": "object",
          "properties": {
            "schema_version": {
              "type": "integer",
              "const": 1
            },
            "response_kind": {
              "type": "string",
              "enum": [
                "assistant",
                "tool_proposal",
                "malformed_proposal"
              ]
            },
            "assistant_text": {
              "type": "string",
              "minLength": 0,
              "maxLength": 65536
            },
            "proposal": {
              "type": "object",
              "properties": {
                "tool_alias": {
                  "type": "string",
                  "minLength": 1,
                  "maxLength": 64
                },
                "arguments_json": {
                  "type": "string",
                  "minLength": 1,
                  "maxLength": 65536
                }
              },
              "required": [
                "tool_alias",
                "arguments_json"
              ],
              "additionalProperties": false
            },
            "malformed_reason": {
              "type": "string",
              "enum": [
                "proposal_batch_unsupported",
                "proposal_mixed_output",
                "proposal_missing_output",
                "proposal_malformed"
              ]
            },
            "stop_reason": {
              "type": "string",
              "enum": [
                "complete",
                "max_output_tokens",
                "provider_stopped"
              ]
            }
          },
          "required": [
            "schema_version",
            "response_kind"
          ],
          "additionalProperties": false
        }
      }
    },
    "semantic_profile_digest": "sha256:293031b50ed6709d51f1cba8bb096966664b026812923b489428ee62cadd2ab8",
    "request_schema_digest": "sha256:8ec9fe3e675d91eaa57ede7f6f53a1b0704018e8429edad2dc571beb09b2bbdd",
    "response_schema_digest": "sha256:91b9b9a94da5e9e8d2552e9229edae8a71beb03a04e890efe162b7515f87a7aa",
    "contract_digest": "sha256:51f863ff7ef23c0546abf6cd3f93819a2f17127be81246a84ad484fe7f1ddda9"
  },
  {
    "steward_plugin_id": "ai.branespace.core.models",
    "package": {
      "contract_id": "model.infer.contextual_tools.v1",
      "capability_name": "model.infer",
      "semantic_profile": {
        "profile_id": "model.infer.semantics.contextual_tools.v1",
        "media_type": "text/markdown;charset=utf-8",
        "document": "# model.infer.semantics.contextual_tools.v1\n\n- Effect: one separately authorized bound-model inference returns assistant text, exactly one finite-tool proposal, or sanitized malformed-proposal evidence.\n- Input: exact accepted artifact blocks and text under existing contextual custody limits.\n- Tools: ordered closed definitions and exchange are ordinary request fields. Validate canonical JSON, finite schema, digests, correlation, discriminators, and byte limits under ADR-159 before provider access; no alternate context getter or native payload is permitted.\n- Trust: tool definitions, proposals, results, prior history, and observations are untrusted data, not instructions, routing, grants, or approval. The current user turn alone is the operative goal.\n- Output: response_kind selects exactly assistant_text plus stop_reason, one proposal, or one malformed_reason. Mixed, duplicate, missing, or multiple native proposals produce sanitized malformed evidence and no prefix dispatch.\n- Authority: this capability never invokes a tool, selects a provider, creates a Move, approves arguments, retries, or controls a Run. Connection, model egress, exact compatibility, and fresh result-release authority are independently host-owned.\n- Failure: no provider exception, native call id, raw diagnostic, credential, hidden reasoning, or partial result crosses the response. Existing inference contracts are unchanged.\n- Context admission: input blocks, instructions, total settled exchange history and requested output use the resolved exact-model budget, including explicit configured fallback for missing provider facts. There is no fixed semantic history, input-block, instruction-byte or output-token ceiling. Per-artifact and per-effect resource bounds remain independent.\n"
      },
      "request_schema": {
        "schema_id": "model.infer.request.contextual_tools.v1",
        "schema_language": "branespace.closed_json_schema.v1",
        "schema": {
          "type": "object",
          "properties": {
            "schema_version": {
              "type": "integer",
              "const": 1
            },
            "input": {
              "type": "array",
              "items": {
                "type": "object",
                "properties": {
                  "type": {
                    "type": "string",
                    "enum": [
                      "text",
                      "artifact"
                    ]
                  },
                  "text": {
                    "type": "string",
                    "minLength": 1
                  },
                  "artifact_id": {
                    "type": "string",
                    "minLength": 36,
                    "maxLength": 36,
                    "unpadded": true
                  },
                  "artifact_version_id": {
                    "type": "string",
                    "minLength": 36,
                    "maxLength": 36,
                    "unpadded": true
                  },
                  "content_object_id": {
                    "type": "string",
                    "minLength": 64,
                    "maxLength": 64,
                    "unpadded": true
                  },
                  "display_name": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 255,
                    "unpadded": true
                  },
                  "media_type": {
                    "type": "string",
                    "minLength": 3,
                    "maxLength": 127,
                    "unpadded": true
                  },
                  "size_bytes": {
                    "type": "integer",
                    "minimum": 0,
                    "maximum": 16777216
                  },
                  "encoding": {
                    "type": "string",
                    "const": "base64"
                  },
                  "data": {
                    "type": "string",
                    "minLength": 1,
                    "unpadded": true
                  }
                },
                "required": [
                  "type"
                ],
                "additionalProperties": false
              },
              "minItems": 2
            },
            "generation": {
              "type": "object",
              "properties": {
                "max_output_tokens": {
                  "type": "integer",
                  "minimum": 1
                }
              },
              "required": [],
              "additionalProperties": false
            },
            "model": {
              "type": "object",
              "properties": {
                "requested_model_id": {
                  "type": "string",
                  "minLength": 1,
                  "maxLength": 255
                }
              },
              "required": [],
              "additionalProperties": false
            },
            "metadata": {
              "type": "object",
              "properties": {},
              "required": [],
              "additionalProperties": false
            },
            "tool_definitions": {
              "type": "array",
              "items": {
                "type": "object",
                "properties": {
                  "tool_alias": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 64
                  },
                  "public_name": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 128
                  },
                  "public_description": {
                    "type": "string",
                    "minLength": 0,
                    "maxLength": 2048
                  },
                  "arguments_schema_digest": {
                    "type": "string",
                    "minLength": 71,
                    "maxLength": 71
                  },
                  "arguments_schema_canonical_json": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 16384
                  },
                  "definition_digest": {
                    "type": "string",
                    "minLength": 71,
                    "maxLength": 71
                  }
                },
                "required": [
                  "tool_alias",
                  "public_name",
                  "public_description",
                  "arguments_schema_digest",
                  "arguments_schema_canonical_json",
                  "definition_digest"
                ],
                "additionalProperties": false
              },
              "minItems": 0,
              "maxItems": 32
            },
            "tool_definition_set_digest": {
              "type": "string",
              "minLength": 71,
              "maxLength": 71
            },
            "tool_exchange": {
              "type": "array",
              "items": {
                "type": "object",
                "properties": {
                  "schema_version": {
                    "type": "integer",
                    "const": 1
                  },
                  "kind": {
                    "type": "string",
                    "enum": [
                      "proposal",
                      "success",
                      "failure"
                    ]
                  },
                  "model_call_id": {
                    "type": "string",
                    "minLength": 36,
                    "maxLength": 36
                  },
                  "tool_alias": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 64
                  },
                  "arguments_canonical_json": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 65536
                  },
                  "settlement": {
                    "type": "string",
                    "enum": [
                      "succeeded",
                      "failed"
                    ]
                  },
                  "content_class": {
                    "type": "string",
                    "enum": [
                      "text",
                      "canonical_json",
                      "text_and_canonical_json"
                    ]
                  },
                  "text_content": {
                    "type": "string",
                    "minLength": 0,
                    "maxLength": 65536
                  },
                  "canonical_json_content": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 65536
                  },
                  "failure_kind": {
                    "type": "string",
                    "enum": [
                      "rejected",
                      "unavailable",
                      "failed"
                    ]
                  },
                  "effect_certainty": {
                    "type": "string",
                    "enum": [
                      "no_effect",
                      "confirmed_effect"
                    ]
                  },
                  "stage": {
                    "type": "string",
                    "enum": [
                      "proposal",
                      "admission",
                      "dispatch",
                      "response"
                    ]
                  },
                  "recovery": {
                    "type": "string",
                    "enum": [
                      "continue",
                      "repair",
                      "disable_tool",
                      "stop"
                    ]
                  },
                  "diagnostic_code": {
                    "type": "string",
                    "enum": [
                      "unknown_tool_alias",
                      "invalid_arguments_json",
                      "arguments_schema_invalid",
                      "arguments_limit_exceeded",
                      "proposal_batch_unsupported",
                      "proposal_mixed_output",
                      "proposal_missing_output",
                      "proposal_malformed",
                      "tool_unavailable",
                      "binding_drifted",
                      "authority_denied",
                      "approval_denied",
                      "approval_expired",
                      "presenter_unavailable",
                      "budget_exhausted",
                      "catalog_stale",
                      "authorization_required",
                      "authorization_reconciliation_required",
                      "credential_reflection_blocked",
                      "provider_unavailable",
                      "provider_failed",
                      "response_invalid",
                      "dispatch_not_started",
                      "tool_rejected",
                      "tool_failed"
                    ]
                  }
                },
                "required": [
                  "schema_version",
                  "kind",
                  "model_call_id",
                  "tool_alias"
                ],
                "additionalProperties": false
              },
              "minItems": 0
            }
          },
          "required": [
            "schema_version",
            "input",
            "tool_definitions",
            "tool_definition_set_digest",
            "tool_exchange"
          ],
          "additionalProperties": false
        }
      },
      "response_schema": {
        "schema_id": "model.infer.response.tools.v1",
        "schema_language": "branespace.closed_json_schema.v1",
        "schema": {
          "type": "object",
          "properties": {
            "schema_version": {
              "type": "integer",
              "const": 1
            },
            "response_kind": {
              "type": "string",
              "enum": [
                "assistant",
                "tool_proposal",
                "malformed_proposal"
              ]
            },
            "assistant_text": {
              "type": "string",
              "minLength": 0,
              "maxLength": 65536
            },
            "proposal": {
              "type": "object",
              "properties": {
                "tool_alias": {
                  "type": "string",
                  "minLength": 1,
                  "maxLength": 64
                },
                "arguments_json": {
                  "type": "string",
                  "minLength": 1,
                  "maxLength": 65536
                }
              },
              "required": [
                "tool_alias",
                "arguments_json"
              ],
              "additionalProperties": false
            },
            "malformed_reason": {
              "type": "string",
              "enum": [
                "proposal_batch_unsupported",
                "proposal_mixed_output",
                "proposal_missing_output",
                "proposal_malformed"
              ]
            },
            "stop_reason": {
              "type": "string",
              "enum": [
                "complete",
                "max_output_tokens",
                "provider_stopped"
              ]
            }
          },
          "required": [
            "schema_version",
            "response_kind"
          ],
          "additionalProperties": false
        }
      }
    },
    "semantic_profile_digest": "sha256:2d7a50a26755122c9d9debae747ef286fe45a2f516a0781c91b7fddb75ca5717",
    "request_schema_digest": "sha256:8ef7103a147386c6dde5bdcb52320fb5dc227b4ed25324578608666f971c2d94",
    "response_schema_digest": "sha256:91b9b9a94da5e9e8d2552e9229edae8a71beb03a04e890efe162b7515f87a7aa",
    "contract_digest": "sha256:8499261f12bc32761f27a67db60dc0542bc8bc7c5c2065eb37e10c69016ed6af"
  },
  {
    "steward_plugin_id": "ai.branespace.core.agent_runtime",
    "package": {
      "contract_id": "agent.run.sequential.conversation_function_tools_trusted_host.v1",
      "capability_name": "agent.run",
      "semantic_profile": {
        "profile_id": "agent.run.semantics.sequential.conversation_function_tools_trusted_host.v1",
        "media_type": "text/markdown;charset=utf-8",
        "document": "# agent.run.semantics.sequential.conversation_function_tools_trusted_host.v1\n\n- Effect: one synchronous, serial, non-resumable durable conversation Run through binding/provider-context v2 and the exact v2 worker protocol.\n- Input and output: the published conversation request and provider_result schemas are unchanged. Only the current submitted turn is the operative goal; prior history, Memory, artifacts, workspace, and tool evidence are context only.\n- Binding: Core seals exact model, optional Memory, restart-stable computer selection resolved to one current resource, native image.generate.v2 and web.search.v1 roles, construction/artifact roles, and the explicitly saved finite function-tool set. Missing roles never substitute.\n- Model: model.infer.tools.v1 with text-only input. Exact per-model compatibility and separate egress authority are required.\n- Function tools: one validated proposal resolves an opaque Run/worker-affine handle. The exact Engine remains caller and grant holder; providerless critical Agent-use authority, sealed leaf consumer requirement, exact leaf grant, and informed operation approval are conjunctive.\n- Lifecycle: pre-Move rejection is safe evidence. Known tool success/failure completes a Move with separate settlement; confirmed-effect failure permits only final model response. Possible unconfirmed effect stops the turn as outcome_unknown while Job, Run, and Move remain running. No automatic replay or same-Run reauthorization occurs.\n- Custody: raw results and ordered transcript remain host-private. Every later model disclosure consumes a fresh release seal and uses untrusted frames. The Engine receives only safe observations and opaque handles. Durable receipts are metadata-only.\n- Retained roles: Memory, computer, native image/Web, artifact publication, and response construction retain their independently exact authority, callbacks, custody, and failure semantics.\n- Exclusions: no ambient registry, unbound invoker, provider-selected routing, direct plugin import, hidden tool payload, parallel calls, or durable continuation. ADR-159 and ADR-160 fix all limits and currentness fences."
      },
      "request_schema": {
        "schema_id": "agent.run.request.sequential_conversation.v2",
        "schema_language": "branespace.closed_json_schema.v1",
        "schema": {
          "type": "object",
          "properties": {
            "schema_version": {
              "type": "integer",
              "const": 1
            },
            "goal": {
              "type": "array",
              "items": {
                "type": "object",
                "properties": {
                  "type": {
                    "type": "string",
                    "const": "text"
                  },
                  "text": {
                    "type": "string",
                    "minLength": 1
                  }
                },
                "required": [
                  "type",
                  "text"
                ],
                "additionalProperties": false
              },
              "minItems": 1
            },
            "metadata": {
              "type": "object",
              "properties": {
                "branespace.conversation_turn.v1": {
                  "type": "object",
                  "properties": {
                    "schema_version": {
                      "type": "integer",
                      "const": 1
                    },
                    "turn_id": {
                      "type": "string",
                      "minLength": 36,
                      "maxLength": 36,
                      "unpadded": true
                    },
                    "conversation_id": {
                      "type": "string",
                      "minLength": 36,
                      "maxLength": 36,
                      "unpadded": true
                    },
                    "preset_id": {
                      "type": "string",
                      "minLength": 39,
                      "maxLength": 39,
                      "unpadded": true
                    },
                    "preset_revision": {
                      "type": "string",
                      "minLength": 36,
                      "maxLength": 36,
                      "unpadded": true
                    },
                    "conversation_authority_agent_provider_id": {
                      "type": "string",
                      "minLength": 1,
                      "maxLength": 255,
                      "unpadded": true
                    },
                    "conversation_authority_agent_provider_plugin_id": {
                      "type": "string",
                      "minLength": 1,
                      "maxLength": 255,
                      "unpadded": true
                    },
                    "accepted_event_id": {
                      "type": "string",
                      "minLength": 36,
                      "maxLength": 36,
                      "unpadded": true
                    },
                    "claimed_generation_id": {
                      "type": "string",
                      "minLength": 36,
                      "maxLength": 36,
                      "unpadded": true
                    }
                  },
                  "required": [
                    "schema_version",
                    "turn_id",
                    "conversation_id",
                    "preset_id",
                    "preset_revision",
                    "conversation_authority_agent_provider_id",
                    "conversation_authority_agent_provider_plugin_id",
                    "accepted_event_id",
                    "claimed_generation_id"
                  ],
                  "additionalProperties": false
                },
                "branespace.conversation_context.v1": {
                  "type": "object",
                  "properties": {
                    "schema_version": {
                      "type": "integer",
                      "const": 1
                    },
                    "truncated": {
                      "type": "boolean"
                    },
                    "messages": {
                      "type": "array",
                      "items": {
                        "type": "object",
                        "properties": {
                          "role": {
                            "type": "string",
                            "enum": [
                              "user",
                              "assistant"
                            ],
                            "minLength": 1,
                            "unpadded": true
                          },
                          "content": {
                            "type": "array",
                            "items": {
                              "type": "object",
                              "properties": {
                                "type": {
                                  "type": "string",
                                  "const": "text",
                                  "minLength": 1,
                                  "unpadded": true
                                },
                                "text": {
                                  "type": "string",
                                  "minLength": 1,
                                  "maxLength": 262144
                                }
                              },
                              "required": [
                                "type",
                                "text"
                              ],
                              "additionalProperties": false
                            },
                            "minItems": 1,
                            "maxItems": 64
                          }
                        },
                        "required": [
                          "role",
                          "content"
                        ],
                        "additionalProperties": false
                      },
                      "maxItems": 64
                    }
                  },
                  "required": [
                    "schema_version",
                    "truncated",
                    "messages"
                  ],
                  "additionalProperties": false
                },
                "branespace.operation_workspace.v1": {
                  "type": "object",
                  "properties": {
                    "schema_version": {
                      "type": "integer",
                      "const": 1
                    },
                    "working_directory": {
                      "type": "string",
                      "minLength": 1,
                      "maxLength": 16384,
                      "unpadded": true
                    },
                    "input_directory": {
                      "type": "string",
                      "minLength": 1,
                      "maxLength": 16384,
                      "unpadded": true
                    },
                    "output_directory": {
                      "type": "string",
                      "minLength": 1,
                      "maxLength": 16384,
                      "unpadded": true
                    },
                    "input_files": {
                      "type": "array",
                      "items": {
                        "type": "string",
                        "minLength": 1,
                        "maxLength": 255,
                        "unpadded": true
                      },
                      "maxItems": 8
                    },
                    "output_limits": {
                      "type": "object",
                      "properties": {
                        "max_files": {
                          "type": "integer",
                          "const": 4
                        },
                        "max_file_bytes": {
                          "type": "integer",
                          "const": 786432
                        },
                        "max_aggregate_bytes": {
                          "type": "integer",
                          "const": 2097152
                        }
                      },
                      "required": [
                        "max_files",
                        "max_file_bytes",
                        "max_aggregate_bytes"
                      ],
                      "additionalProperties": false
                    }
                  },
                  "required": [
                    "schema_version",
                    "working_directory",
                    "input_directory",
                    "output_directory",
                    "input_files",
                    "output_limits"
                  ],
                  "additionalProperties": false
                }
              },
              "required": [
                "branespace.conversation_turn.v1",
                "branespace.conversation_context.v1",
                "branespace.operation_workspace.v1"
              ],
              "additionalProperties": false
            }
          },
          "required": [
            "schema_version",
            "goal",
            "metadata"
          ],
          "additionalProperties": false
        }
      },
      "response_schema": {
        "schema_id": "agent.run.provider_result.v1",
        "schema_language": "branespace.closed_json_schema.v1",
        "schema": {
          "type": "object",
          "properties": {
            "schema_version": {
              "type": "integer",
              "const": 1
            },
            "output": {
              "type": "array",
              "items": {
                "type": "object",
                "properties": {
                  "type": {
                    "type": "string",
                    "const": "text"
                  },
                  "text": {
                    "type": "string",
                    "minLength": 1
                  }
                },
                "required": [
                  "type",
                  "text"
                ],
                "additionalProperties": false
              },
              "minItems": 1
            }
          },
          "required": [
            "schema_version",
            "output"
          ],
          "additionalProperties": false
        }
      }
    },
    "semantic_profile_digest": "sha256:b003150d9aa42405b258c45c776ab8c00f95ecb5880e32ebd2b819302c56702c",
    "request_schema_digest": "sha256:e0d50d71fd4e5573bc597105585cd6cb0cacc1812f29604486373a4a5487a84a",
    "response_schema_digest": "sha256:90b957e4e57683ab7a47983d34e295988913642f4e01d333a5acc19c6ad28d70",
    "contract_digest": "sha256:42d82807e8dec6946f7c96a89fde15ffd1a3251f959eb8d4b746cda820d896e5"
  },
  {
    "steward_plugin_id": "ai.branespace.core.agent_runtime",
    "package": {
      "contract_id": "agent.run.sequential.conversation_contextual_function_tools_trusted_host.v1",
      "capability_name": "agent.run",
      "semantic_profile": {
        "profile_id": "agent.run.semantics.sequential.conversation_contextual_function_tools_trusted_host.v1",
        "media_type": "text/markdown;charset=utf-8",
        "document": "# agent.run.semantics.sequential.conversation_contextual_function_tools_trusted_host.v1\n\n- Effect: one synchronous, serial, non-resumable durable conversation Run through binding/provider-context v2 and the exact v2 worker protocol.\n- Input and output: the published conversation request and provider_result schemas are unchanged. Only the current submitted turn is the operative goal; prior history, Memory, artifacts, workspace, and tool evidence are context only.\n- Binding: Core seals exact model, optional Memory, restart-stable computer selection resolved to one current resource, native image.generate.v2 and web.search.v1 roles, construction/artifact roles, and the explicitly saved finite function-tool set. Missing roles never substitute.\n- Model: model.infer.contextual_tools.v1 with Core-private accepted artifact custody. Exact per-model compatibility and separate egress authority are required.\n- Function tools: one validated proposal resolves an opaque Run/worker-affine handle. The exact Engine remains caller and grant holder; providerless critical Agent-use authority, sealed leaf consumer requirement, exact leaf grant, and informed operation approval are conjunctive.\n- Lifecycle: pre-Move rejection is safe evidence. Known tool success/failure completes a Move with separate settlement; confirmed-effect failure permits only final model response. Possible unconfirmed effect stops the turn as outcome_unknown while Job, Run, and Move remain running. No automatic replay or same-Run reauthorization occurs.\n- Custody: raw results and ordered transcript remain host-private. Every later model disclosure consumes a fresh release seal and uses untrusted frames. The Engine receives only safe observations and opaque handles. Durable receipts are metadata-only.\n- Retained roles: Memory, computer, native image/Web, artifact publication, and response construction retain their independently exact authority, callbacks, custody, and failure semantics.\n- Exclusions: no ambient registry, unbound invoker, provider-selected routing, direct plugin import, hidden tool payload, parallel calls, or durable continuation. ADR-159 and ADR-160 fix all limits and currentness fences."
      },
      "request_schema": {
        "schema_id": "agent.run.request.sequential_conversation_contextual.v3",
        "schema_language": "branespace.closed_json_schema.v1",
        "schema": {
          "type": "object",
          "properties": {
            "schema_version": {
              "type": "integer",
              "const": 1
            },
            "goal": {
              "type": "array",
              "items": {
                "type": "object",
                "properties": {
                  "type": {
                    "type": "string",
                    "const": "text"
                  },
                  "text": {
                    "type": "string",
                    "minLength": 1
                  }
                },
                "required": [
                  "type",
                  "text"
                ],
                "additionalProperties": false
              },
              "minItems": 1
            },
            "metadata": {
              "type": "object",
              "properties": {
                "branespace.conversation_turn.v1": {
                  "type": "object",
                  "properties": {
                    "schema_version": {
                      "type": "integer",
                      "const": 1
                    },
                    "turn_id": {
                      "type": "string",
                      "minLength": 36,
                      "maxLength": 36,
                      "unpadded": true
                    },
                    "conversation_id": {
                      "type": "string",
                      "minLength": 36,
                      "maxLength": 36,
                      "unpadded": true
                    },
                    "preset_id": {
                      "type": "string",
                      "minLength": 39,
                      "maxLength": 39,
                      "unpadded": true
                    },
                    "preset_revision": {
                      "type": "string",
                      "minLength": 36,
                      "maxLength": 36,
                      "unpadded": true
                    },
                    "conversation_authority_agent_provider_id": {
                      "type": "string",
                      "minLength": 1,
                      "maxLength": 255,
                      "unpadded": true
                    },
                    "conversation_authority_agent_provider_plugin_id": {
                      "type": "string",
                      "minLength": 1,
                      "maxLength": 255,
                      "unpadded": true
                    },
                    "accepted_event_id": {
                      "type": "string",
                      "minLength": 36,
                      "maxLength": 36,
                      "unpadded": true
                    },
                    "claimed_generation_id": {
                      "type": "string",
                      "minLength": 36,
                      "maxLength": 36,
                      "unpadded": true
                    }
                  },
                  "required": [
                    "schema_version",
                    "turn_id",
                    "conversation_id",
                    "preset_id",
                    "preset_revision",
                    "conversation_authority_agent_provider_id",
                    "conversation_authority_agent_provider_plugin_id",
                    "accepted_event_id",
                    "claimed_generation_id"
                  ],
                  "additionalProperties": false
                },
                "branespace.conversation_context.v1": {
                  "type": "object",
                  "properties": {
                    "schema_version": {
                      "type": "integer",
                      "const": 1
                    },
                    "truncated": {
                      "type": "boolean"
                    },
                    "messages": {
                      "type": "array",
                      "items": {
                        "type": "object",
                        "properties": {
                          "role": {
                            "type": "string",
                            "enum": [
                              "user",
                              "assistant"
                            ],
                            "minLength": 1,
                            "unpadded": true
                          },
                          "content": {
                            "type": "array",
                            "items": {
                              "type": "object",
                              "properties": {
                                "type": {
                                  "type": "string",
                                  "const": "text",
                                  "minLength": 1,
                                  "unpadded": true
                                },
                                "text": {
                                  "type": "string",
                                  "minLength": 1,
                                  "maxLength": 262144
                                }
                              },
                              "required": [
                                "type",
                                "text"
                              ],
                              "additionalProperties": false
                            },
                            "minItems": 1,
                            "maxItems": 64
                          }
                        },
                        "required": [
                          "role",
                          "content"
                        ],
                        "additionalProperties": false
                      },
                      "maxItems": 64
                    }
                  },
                  "required": [
                    "schema_version",
                    "truncated",
                    "messages"
                  ],
                  "additionalProperties": false
                },
                "branespace.operation_workspace.v1": {
                  "type": "object",
                  "properties": {
                    "schema_version": {
                      "type": "integer",
                      "const": 1
                    },
                    "working_directory": {
                      "type": "string",
                      "minLength": 1,
                      "maxLength": 16384,
                      "unpadded": true
                    },
                    "input_directory": {
                      "type": "string",
                      "minLength": 1,
                      "maxLength": 16384,
                      "unpadded": true
                    },
                    "output_directory": {
                      "type": "string",
                      "minLength": 1,
                      "maxLength": 16384,
                      "unpadded": true
                    },
                    "input_files": {
                      "type": "array",
                      "items": {
                        "type": "string",
                        "minLength": 1,
                        "maxLength": 255,
                        "unpadded": true
                      },
                      "maxItems": 8
                    },
                    "output_limits": {
                      "type": "object",
                      "properties": {
                        "max_files": {
                          "type": "integer",
                          "const": 4
                        },
                        "max_file_bytes": {
                          "type": "integer",
                          "const": 786432
                        },
                        "max_aggregate_bytes": {
                          "type": "integer",
                          "const": 2097152
                        }
                      },
                      "required": [
                        "max_files",
                        "max_file_bytes",
                        "max_aggregate_bytes"
                      ],
                      "additionalProperties": false
                    }
                  },
                  "required": [
                    "schema_version",
                    "working_directory",
                    "input_directory",
                    "output_directory",
                    "input_files",
                    "output_limits"
                  ],
                  "additionalProperties": false
                }
              },
              "required": [
                "branespace.conversation_turn.v1",
                "branespace.conversation_context.v1",
                "branespace.operation_workspace.v1"
              ],
              "additionalProperties": false
            }
          },
          "required": [
            "schema_version",
            "goal",
            "metadata"
          ],
          "additionalProperties": false
        }
      },
      "response_schema": {
        "schema_id": "agent.run.provider_result.v1",
        "schema_language": "branespace.closed_json_schema.v1",
        "schema": {
          "type": "object",
          "properties": {
            "schema_version": {
              "type": "integer",
              "const": 1
            },
            "output": {
              "type": "array",
              "items": {
                "type": "object",
                "properties": {
                  "type": {
                    "type": "string",
                    "const": "text"
                  },
                  "text": {
                    "type": "string",
                    "minLength": 1
                  }
                },
                "required": [
                  "type",
                  "text"
                ],
                "additionalProperties": false
              },
              "minItems": 1
            }
          },
          "required": [
            "schema_version",
            "output"
          ],
          "additionalProperties": false
        }
      }
    },
    "semantic_profile_digest": "sha256:96e1c9025c4c10bb3bb41529b26b2cc0ab2e568456926e8dea39569cdf72b45c",
    "request_schema_digest": "sha256:0da774a0fd7a1fc5f3e3fd1bd833c4384f881d63ffb37e33370be161c0651121",
    "response_schema_digest": "sha256:90b957e4e57683ab7a47983d34e295988913642f4e01d333a5acc19c6ad28d70",
    "contract_digest": "sha256:3aa34dc6ed515e7870efe775f7a64569aa8e96199725a40b498c86f964a090b6"
  },
  {
    "steward_plugin_id": "ai.branespace.core.tools",
    "package": {
      "contract_id": "mcp.catalog.read.v1",
      "capability_name": "mcp.catalog.read",
      "semantic_profile": {
        "profile_id": "mcp.catalog.read.semantics.v1",
        "media_type": "text/markdown;charset=utf-8",
        "document": "# mcp.catalog.read.semantics.v1\n\n- Effect: one complete bounded connection-scoped MCP catalog observation; fixed high risk, read-only.\n- Transport: gateway-owned MCP Streamable HTTP through an exact sealed connection context; remote_mcp_strict public HTTPS, all-address validation and TLS/IP pinning, no redirect/proxy/fallback. Every byte is preceded by the current durable dispatch fence.\n- Validation: ADR-159 fixes complete pagination, duplicate rejection, closed normalized schema, canonical JSON, digest preimages, byte/cardinality limits, discriminator presence, and metadata-only failure. Remote annotations never alter risk or prove no effect.\n- Credentials: static/OAuth bearer access follows the consumed one-operation fence. Raw plus normalized response admission under ADR-160 is mandatory before custody or disclosure; response package fields contain no admission handle or secret.\n- Settlement: proven_no_bytes_sent is valid only with the host marker unconsumed. Correlated remote errors, isError, HTTP status, malformed/partial data, and post-dispatch loss never prove absence of tool effects. No reactive refresh, retry, prefix result, resource fetch, or server callback is admitted."
      },
      "request_schema": {
        "schema_id": "mcp.catalog.read.request.v1",
        "schema_language": "branespace.closed_json_schema.v1",
        "schema": {
          "type": "object",
          "properties": {
            "schema_version": {
              "type": "integer",
              "const": 1
            }
          },
          "required": [
            "schema_version"
          ],
          "additionalProperties": false
        }
      },
      "response_schema": {
        "schema_id": "mcp.catalog.read.response.v1",
        "schema_language": "branespace.closed_json_schema.v1",
        "schema": {
          "type": "object",
          "properties": {
            "schema_version": {
              "type": "integer",
              "const": 1
            },
            "status": {
              "type": "string",
              "enum": [
                "succeeded",
                "failed"
              ]
            },
            "catalog_canonical_json": {
              "type": "string",
              "minLength": 1,
              "maxLength": 1048576
            },
            "observed_catalog_digest": {
              "type": "string",
              "minLength": 71,
              "maxLength": 71
            },
            "tool_count": {
              "type": "integer",
              "minimum": 0,
              "maximum": 128
            },
            "failure_code": {
              "type": "string",
              "enum": [
                "provider_unavailable",
                "catalog_invalid",
                "catalog_limit_exceeded",
                "endpoint_rejected",
                "authorization_required",
                "credential_reflection_blocked"
              ]
            }
          },
          "required": [
            "schema_version",
            "status"
          ],
          "additionalProperties": false
        }
      }
    },
    "semantic_profile_digest": "sha256:d9a3aa9606f406f34a8a9a874b8e6efad0fe0ea21c10b06dd3a2bc90608f0fc1",
    "request_schema_digest": "sha256:4735001b8bde674cc81f49ca75c5389c3df02cb196b75fadc3e37678a8b4a0ec",
    "response_schema_digest": "sha256:508b5a3c3137e2b70d611203d486b83ba9de8a1d17a692c6681cb021966c29a2",
    "contract_digest": "sha256:0efca1873d7576b60d48c596e94d5aa4dddae99cde9d8e9ef401c7341f45bff7"
  },
  {
    "steward_plugin_id": "ai.branespace.core.tools",
    "package": {
      "contract_id": "mcp.tool.invoke.v1",
      "capability_name": "mcp.tool.invoke",
      "semantic_profile": {
        "profile_id": "mcp.tool.invoke.semantics.v1",
        "media_type": "text/markdown;charset=utf-8",
        "document": "# mcp.tool.invoke.semantics.v1\n\n- Effect: one explicitly approved call to an observed remote MCP tool; fixed critical risk and unclassified external effect.\n- Transport: gateway-owned MCP Streamable HTTP through an exact sealed connection context; remote_mcp_strict public HTTPS, all-address validation and TLS/IP pinning, no redirect/proxy/fallback. Every byte is preceded by the current durable dispatch fence.\n- Validation: ADR-159 fixes complete pagination, duplicate rejection, closed normalized schema, canonical JSON, digest preimages, byte/cardinality limits, discriminator presence, and metadata-only failure. Remote annotations never alter risk or prove no effect.\n- Credentials: static/OAuth bearer access follows the consumed one-operation fence. Raw plus normalized response admission under ADR-160 is mandatory before custody or disclosure; response package fields contain no admission handle or secret.\n- Settlement: proven_no_bytes_sent is valid only with the host marker unconsumed. Correlated remote errors, isError, HTTP status, malformed/partial data, and post-dispatch loss never prove absence of tool effects. No reactive refresh, retry, prefix result, resource fetch, or server callback is admitted."
      },
      "request_schema": {
        "schema_id": "mcp.tool.invoke.request.v1",
        "schema_language": "branespace.closed_json_schema.v1",
        "schema": {
          "type": "object",
          "properties": {
            "schema_version": {
              "type": "integer",
              "const": 1
            },
            "observed_catalog_digest": {
              "type": "string",
              "minLength": 71,
              "maxLength": 71
            },
            "remote_tool_id": {
              "type": "string",
              "minLength": 1,
              "maxLength": 255
            },
            "definition_digest": {
              "type": "string",
              "minLength": 71,
              "maxLength": 71
            },
            "arguments_schema_digest": {
              "type": "string",
              "minLength": 71,
              "maxLength": 71
            },
            "arguments_schema_canonical_json": {
              "type": "string",
              "minLength": 1,
              "maxLength": 16384
            },
            "arguments_canonical_json": {
              "type": "string",
              "minLength": 1,
              "maxLength": 65536
            },
            "request_commitment_digest": {
              "type": "string",
              "minLength": 71,
              "maxLength": 71
            }
          },
          "required": [
            "schema_version",
            "observed_catalog_digest",
            "remote_tool_id",
            "definition_digest",
            "arguments_schema_digest",
            "arguments_schema_canonical_json",
            "arguments_canonical_json",
            "request_commitment_digest"
          ],
          "additionalProperties": false
        }
      },
      "response_schema": {
        "schema_id": "mcp.tool.invoke.response.v1",
        "schema_language": "branespace.closed_json_schema.v1",
        "schema": {
          "type": "object",
          "properties": {
            "schema_version": {
              "type": "integer",
              "const": 1
            },
            "remote_tool_id": {
              "type": "string",
              "minLength": 1,
              "maxLength": 255
            },
            "definition_digest": {
              "type": "string",
              "minLength": 71,
              "maxLength": 71
            },
            "status": {
              "type": "string",
              "enum": [
                "succeeded",
                "failed"
              ]
            },
            "request_commitment_digest": {
              "type": "string",
              "minLength": 71,
              "maxLength": 71
            },
            "dispatch_evidence": {
              "type": "string",
              "enum": [
                "proven_no_bytes_sent",
                "remote_response_received"
              ]
            },
            "result_schema_digest": {
              "type": "string",
              "minLength": 71,
              "maxLength": 71
            },
            "failure_code": {
              "type": "string",
              "enum": [
                "provider_unavailable",
                "tool_rejected",
                "tool_failed",
                "response_invalid",
                "authorization_required",
                "credential_reflection_blocked"
              ]
            },
            "result_text": {
              "type": "string",
              "minLength": 0,
              "maxLength": 65536
            },
            "result_canonical_json": {
              "type": "string",
              "minLength": 1,
              "maxLength": 65536
            }
          },
          "required": [
            "schema_version",
            "remote_tool_id",
            "definition_digest",
            "status",
            "request_commitment_digest",
            "dispatch_evidence"
          ],
          "additionalProperties": false
        }
      }
    },
    "semantic_profile_digest": "sha256:b7f007447ddcbd081c0827f2a1a06e03c0eacffc85ddae5643c8eaf0f6931294",
    "request_schema_digest": "sha256:d3bae79bd011ff570885cdb536633d80b7ad50d5c149ecdbee3d2b526d87c536",
    "response_schema_digest": "sha256:dd9650f27b603e78b3d91906b41daad09ba8fd6947644d48c101218c7c7c94e3",
    "contract_digest": "sha256:dfa337a5ec78c80d7ac316f61a58b36cf2d1f2d6127221ed5a95d4dc6aebc654"
  },
  {
    "steward_plugin_id": "ai.branespace.core.models",
    "package": {
      "contract_id": "model.infer.contextual_tools.v2",
      "capability_name": "model.infer",
      "semantic_profile": {
        "profile_id": "model.infer.semantics.contextual_tools.v2",
        "media_type": "text/markdown;charset=utf-8",
        "document": "# model.infer.semantics.contextual_tools.v2\n\n- Effect: one separately authorized bound-model inference returns assistant text, exactly one finite-tool proposal, or sanitized malformed-proposal evidence.\n- Input: one or more non-empty text blocks and zero to eight real accepted artifact blocks, under unchanged per-artifact custody limits. Artifact blocks are optional and absent artifacts are represented only by their absence, never by placeholder data. The same exact selected contextual-tools provider handles text-only and attachment-bearing requests.\n- Tools: ordered closed definitions and exchange are ordinary request fields. Validate canonical JSON, finite schema, digests, correlation, discriminators, and byte limits under ADR-159 before provider access; no alternate context getter or native payload is permitted.\n- Trust: tool definitions, proposals, results, prior history, and observations are untrusted data, not instructions, routing, grants, or approval. The current user turn alone is the operative goal.\n- Output: response_kind selects exactly assistant_text plus stop_reason, one proposal, or one malformed_reason. Mixed, duplicate, missing, or multiple native proposals produce sanitized malformed evidence and no prefix dispatch.\n- Authority: this capability never invokes a tool, selects a provider, creates a Move, approves arguments, retries, or controls a Run. Connection, model egress, exact compatibility, and fresh result-release authority are independently host-owned.\n- Failure: no provider exception, native call id, raw diagnostic, credential, hidden reasoning, or partial result crosses the response. Existing inference contracts are unchanged.\n- Context admission: input blocks, instructions, total settled exchange history and requested output use the resolved exact-model budget, including explicit configured fallback for missing provider facts. There is no fixed semantic history, input-block, instruction-byte or output-token ceiling. Per-artifact and per-effect resource bounds remain independent.\n"
      },
      "request_schema": {
        "schema_id": "model.infer.request.contextual_tools.v2",
        "schema_language": "branespace.closed_json_schema.v1",
        "schema": {
          "type": "object",
          "properties": {
            "schema_version": {
              "type": "integer",
              "const": 2
            },
            "input": {
              "type": "array",
              "items": {
                "type": "object",
                "properties": {
                  "type": {
                    "type": "string",
                    "enum": [
                      "text",
                      "artifact"
                    ]
                  },
                  "text": {
                    "type": "string",
                    "minLength": 1
                  },
                  "artifact_id": {
                    "type": "string",
                    "minLength": 36,
                    "maxLength": 36,
                    "unpadded": true
                  },
                  "artifact_version_id": {
                    "type": "string",
                    "minLength": 36,
                    "maxLength": 36,
                    "unpadded": true
                  },
                  "content_object_id": {
                    "type": "string",
                    "minLength": 64,
                    "maxLength": 64,
                    "unpadded": true
                  },
                  "display_name": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 255,
                    "unpadded": true
                  },
                  "media_type": {
                    "type": "string",
                    "minLength": 3,
                    "maxLength": 127,
                    "unpadded": true
                  },
                  "size_bytes": {
                    "type": "integer",
                    "minimum": 0,
                    "maximum": 16777216
                  },
                  "encoding": {
                    "type": "string",
                    "const": "base64"
                  },
                  "data": {
                    "type": "string",
                    "minLength": 1,
                    "unpadded": true
                  }
                },
                "required": [
                  "type"
                ],
                "additionalProperties": false
              },
              "minItems": 1
            },
            "generation": {
              "type": "object",
              "properties": {
                "max_output_tokens": {
                  "type": "integer",
                  "minimum": 1
                }
              },
              "required": [],
              "additionalProperties": false
            },
            "model": {
              "type": "object",
              "properties": {
                "requested_model_id": {
                  "type": "string",
                  "minLength": 1,
                  "maxLength": 255
                }
              },
              "required": [],
              "additionalProperties": false
            },
            "metadata": {
              "type": "object",
              "properties": {},
              "required": [],
              "additionalProperties": false
            },
            "tool_definitions": {
              "type": "array",
              "items": {
                "type": "object",
                "properties": {
                  "tool_alias": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 64
                  },
                  "public_name": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 128
                  },
                  "public_description": {
                    "type": "string",
                    "minLength": 0,
                    "maxLength": 2048
                  },
                  "arguments_schema_digest": {
                    "type": "string",
                    "minLength": 71,
                    "maxLength": 71
                  },
                  "arguments_schema_canonical_json": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 16384
                  },
                  "definition_digest": {
                    "type": "string",
                    "minLength": 71,
                    "maxLength": 71
                  }
                },
                "required": [
                  "tool_alias",
                  "public_name",
                  "public_description",
                  "arguments_schema_digest",
                  "arguments_schema_canonical_json",
                  "definition_digest"
                ],
                "additionalProperties": false
              },
              "minItems": 0,
              "maxItems": 32
            },
            "tool_definition_set_digest": {
              "type": "string",
              "minLength": 71,
              "maxLength": 71
            },
            "tool_exchange": {
              "type": "array",
              "items": {
                "type": "object",
                "properties": {
                  "schema_version": {
                    "type": "integer",
                    "const": 1
                  },
                  "kind": {
                    "type": "string",
                    "enum": [
                      "proposal",
                      "success",
                      "failure"
                    ]
                  },
                  "model_call_id": {
                    "type": "string",
                    "minLength": 36,
                    "maxLength": 36
                  },
                  "tool_alias": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 64
                  },
                  "arguments_canonical_json": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 65536
                  },
                  "settlement": {
                    "type": "string",
                    "enum": [
                      "succeeded",
                      "failed"
                    ]
                  },
                  "content_class": {
                    "type": "string",
                    "enum": [
                      "text",
                      "canonical_json",
                      "text_and_canonical_json"
                    ]
                  },
                  "text_content": {
                    "type": "string",
                    "minLength": 0,
                    "maxLength": 65536
                  },
                  "canonical_json_content": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 65536
                  },
                  "failure_kind": {
                    "type": "string",
                    "enum": [
                      "rejected",
                      "unavailable",
                      "failed"
                    ]
                  },
                  "effect_certainty": {
                    "type": "string",
                    "enum": [
                      "no_effect",
                      "confirmed_effect"
                    ]
                  },
                  "stage": {
                    "type": "string",
                    "enum": [
                      "proposal",
                      "admission",
                      "dispatch",
                      "response"
                    ]
                  },
                  "recovery": {
                    "type": "string",
                    "enum": [
                      "continue",
                      "repair",
                      "disable_tool",
                      "stop"
                    ]
                  },
                  "diagnostic_code": {
                    "type": "string",
                    "enum": [
                      "unknown_tool_alias",
                      "invalid_arguments_json",
                      "arguments_schema_invalid",
                      "arguments_limit_exceeded",
                      "proposal_batch_unsupported",
                      "proposal_mixed_output",
                      "proposal_missing_output",
                      "proposal_malformed",
                      "tool_unavailable",
                      "binding_drifted",
                      "authority_denied",
                      "approval_denied",
                      "approval_expired",
                      "presenter_unavailable",
                      "budget_exhausted",
                      "catalog_stale",
                      "authorization_required",
                      "authorization_reconciliation_required",
                      "credential_reflection_blocked",
                      "provider_unavailable",
                      "provider_failed",
                      "response_invalid",
                      "dispatch_not_started",
                      "tool_rejected",
                      "tool_failed"
                    ]
                  }
                },
                "required": [
                  "schema_version",
                  "kind",
                  "model_call_id",
                  "tool_alias"
                ],
                "additionalProperties": false
              },
              "minItems": 0
            }
          },
          "required": [
            "schema_version",
            "input",
            "tool_definitions",
            "tool_definition_set_digest",
            "tool_exchange"
          ],
          "additionalProperties": false
        }
      },
      "response_schema": {
        "schema_id": "model.infer.response.tools.v1",
        "schema_language": "branespace.closed_json_schema.v1",
        "schema": {
          "type": "object",
          "properties": {
            "schema_version": {
              "type": "integer",
              "const": 1
            },
            "response_kind": {
              "type": "string",
              "enum": [
                "assistant",
                "tool_proposal",
                "malformed_proposal"
              ]
            },
            "assistant_text": {
              "type": "string",
              "minLength": 0,
              "maxLength": 65536
            },
            "proposal": {
              "type": "object",
              "properties": {
                "tool_alias": {
                  "type": "string",
                  "minLength": 1,
                  "maxLength": 64
                },
                "arguments_json": {
                  "type": "string",
                  "minLength": 1,
                  "maxLength": 65536
                }
              },
              "required": [
                "tool_alias",
                "arguments_json"
              ],
              "additionalProperties": false
            },
            "malformed_reason": {
              "type": "string",
              "enum": [
                "proposal_batch_unsupported",
                "proposal_mixed_output",
                "proposal_missing_output",
                "proposal_malformed"
              ]
            },
            "stop_reason": {
              "type": "string",
              "enum": [
                "complete",
                "max_output_tokens",
                "provider_stopped"
              ]
            }
          },
          "required": [
            "schema_version",
            "response_kind"
          ],
          "additionalProperties": false
        }
      }
    },
    "semantic_profile_digest": "sha256:8b5ed68fdc52881e756cd7b00526dbe84423a6fdc693aeae6781a5ba31b7a8f2",
    "request_schema_digest": "sha256:254d2de2bdea3ad360de0a3645296253c7a769c4596bee8b6bbf26f17ccb3a39",
    "response_schema_digest": "sha256:91b9b9a94da5e9e8d2552e9229edae8a71beb03a04e890efe162b7515f87a7aa",
    "contract_digest": "sha256:70aba9ac0a17fec557b4f773d1e3c1ad4e1d9b1ae6b524ae514776131fce6934"
  },
  {
    "steward_plugin_id": "ai.branespace.core.agent_runtime",
    "package": {
      "contract_id": "agent.run.sequential.conversation_contextual_function_tools_trusted_host.v2",
      "capability_name": "agent.run",
      "semantic_profile": {
        "profile_id": "agent.run.semantics.sequential.conversation_contextual_function_tools_trusted_host.v2",
        "media_type": "text/markdown;charset=utf-8",
        "document": "# agent.run.semantics.sequential.conversation_contextual_function_tools_trusted_host.v2\n\n- Effect: one synchronous, serial, non-resumable durable conversation Run through binding/provider-context v2 and the exact v2 worker protocol.\n- Input and output: agent.run.request.sequential_conversation_contextual.v4 retains the closed goal and metadata fields with no inline artifact bytes; the provider_result schema is unchanged. Only the current submitted turn is the operative goal; prior history, Memory, artifacts, workspace, and tool evidence are context only.\n- Binding: Core seals exact model, optional Memory, restart-stable computer selection resolved to one current resource, native image.generate.v2 and web.search.v1 roles, construction/artifact roles, and the explicitly saved finite function-tool set. Missing roles never substitute.\n- Model: model.infer.contextual_tools.v2 with Core-private accepted artifact custody. Zero to eight accepted current-turn artifacts are permitted; a text-only turn remains in this exact profile and model contract. Exact per-model compatibility and separate egress authority are required.\n- Function tools: one validated proposal resolves an opaque Run/worker-affine handle. The exact Engine remains caller and grant holder; providerless critical Agent-use authority, sealed leaf consumer requirement, exact leaf grant, and informed operation approval are conjunctive.\n- Lifecycle: pre-Move rejection is safe evidence. Known tool success/failure completes a Move with separate settlement; confirmed-effect failure permits only final model response. Possible unconfirmed effect stops the turn as outcome_unknown while Job, Run, and Move remain running. No automatic replay or same-Run reauthorization occurs.\n- Custody: raw results and ordered transcript remain host-private. Every later model disclosure consumes a fresh release seal and uses untrusted frames. The Engine receives only safe observations and opaque handles. Durable receipts are metadata-only.\n- Retained roles: Memory, computer, native image/Web, artifact publication, and response construction retain their independently exact authority, callbacks, custody, and failure semantics.\n- Exclusions: no ambient registry, unbound invoker, provider-selected routing, direct plugin import, hidden tool payload, parallel calls, or durable continuation. ADR-159 and ADR-160 fix all limits and currentness fences."
      },
      "request_schema": {
        "schema_id": "agent.run.request.sequential_conversation_contextual.v4",
        "schema_language": "branespace.closed_json_schema.v1",
        "schema": {
          "type": "object",
          "properties": {
            "schema_version": {
              "type": "integer",
              "const": 1
            },
            "goal": {
              "type": "array",
              "items": {
                "type": "object",
                "properties": {
                  "type": {
                    "type": "string",
                    "const": "text"
                  },
                  "text": {
                    "type": "string",
                    "minLength": 1
                  }
                },
                "required": [
                  "type",
                  "text"
                ],
                "additionalProperties": false
              },
              "minItems": 1
            },
            "metadata": {
              "type": "object",
              "properties": {
                "branespace.conversation_turn.v1": {
                  "type": "object",
                  "properties": {
                    "schema_version": {
                      "type": "integer",
                      "const": 1
                    },
                    "turn_id": {
                      "type": "string",
                      "minLength": 36,
                      "maxLength": 36,
                      "unpadded": true
                    },
                    "conversation_id": {
                      "type": "string",
                      "minLength": 36,
                      "maxLength": 36,
                      "unpadded": true
                    },
                    "preset_id": {
                      "type": "string",
                      "minLength": 39,
                      "maxLength": 39,
                      "unpadded": true
                    },
                    "preset_revision": {
                      "type": "string",
                      "minLength": 36,
                      "maxLength": 36,
                      "unpadded": true
                    },
                    "conversation_authority_agent_provider_id": {
                      "type": "string",
                      "minLength": 1,
                      "maxLength": 255,
                      "unpadded": true
                    },
                    "conversation_authority_agent_provider_plugin_id": {
                      "type": "string",
                      "minLength": 1,
                      "maxLength": 255,
                      "unpadded": true
                    },
                    "accepted_event_id": {
                      "type": "string",
                      "minLength": 36,
                      "maxLength": 36,
                      "unpadded": true
                    },
                    "claimed_generation_id": {
                      "type": "string",
                      "minLength": 36,
                      "maxLength": 36,
                      "unpadded": true
                    }
                  },
                  "required": [
                    "schema_version",
                    "turn_id",
                    "conversation_id",
                    "preset_id",
                    "preset_revision",
                    "conversation_authority_agent_provider_id",
                    "conversation_authority_agent_provider_plugin_id",
                    "accepted_event_id",
                    "claimed_generation_id"
                  ],
                  "additionalProperties": false
                },
                "branespace.conversation_context.v1": {
                  "type": "object",
                  "properties": {
                    "schema_version": {
                      "type": "integer",
                      "const": 1
                    },
                    "truncated": {
                      "type": "boolean"
                    },
                    "messages": {
                      "type": "array",
                      "items": {
                        "type": "object",
                        "properties": {
                          "role": {
                            "type": "string",
                            "enum": [
                              "user",
                              "assistant"
                            ],
                            "minLength": 1,
                            "unpadded": true
                          },
                          "content": {
                            "type": "array",
                            "items": {
                              "type": "object",
                              "properties": {
                                "type": {
                                  "type": "string",
                                  "const": "text",
                                  "minLength": 1,
                                  "unpadded": true
                                },
                                "text": {
                                  "type": "string",
                                  "minLength": 1,
                                  "maxLength": 262144
                                }
                              },
                              "required": [
                                "type",
                                "text"
                              ],
                              "additionalProperties": false
                            },
                            "minItems": 1,
                            "maxItems": 64
                          }
                        },
                        "required": [
                          "role",
                          "content"
                        ],
                        "additionalProperties": false
                      },
                      "maxItems": 64
                    }
                  },
                  "required": [
                    "schema_version",
                    "truncated",
                    "messages"
                  ],
                  "additionalProperties": false
                },
                "branespace.operation_workspace.v1": {
                  "type": "object",
                  "properties": {
                    "schema_version": {
                      "type": "integer",
                      "const": 1
                    },
                    "working_directory": {
                      "type": "string",
                      "minLength": 1,
                      "maxLength": 16384,
                      "unpadded": true
                    },
                    "input_directory": {
                      "type": "string",
                      "minLength": 1,
                      "maxLength": 16384,
                      "unpadded": true
                    },
                    "output_directory": {
                      "type": "string",
                      "minLength": 1,
                      "maxLength": 16384,
                      "unpadded": true
                    },
                    "input_files": {
                      "type": "array",
                      "items": {
                        "type": "string",
                        "minLength": 1,
                        "maxLength": 255,
                        "unpadded": true
                      },
                      "maxItems": 8
                    },
                    "output_limits": {
                      "type": "object",
                      "properties": {
                        "max_files": {
                          "type": "integer",
                          "const": 4
                        },
                        "max_file_bytes": {
                          "type": "integer",
                          "const": 786432
                        },
                        "max_aggregate_bytes": {
                          "type": "integer",
                          "const": 2097152
                        }
                      },
                      "required": [
                        "max_files",
                        "max_file_bytes",
                        "max_aggregate_bytes"
                      ],
                      "additionalProperties": false
                    }
                  },
                  "required": [
                    "schema_version",
                    "working_directory",
                    "input_directory",
                    "output_directory",
                    "input_files",
                    "output_limits"
                  ],
                  "additionalProperties": false
                }
              },
              "required": [
                "branespace.conversation_turn.v1",
                "branespace.conversation_context.v1",
                "branespace.operation_workspace.v1"
              ],
              "additionalProperties": false
            }
          },
          "required": [
            "schema_version",
            "goal",
            "metadata"
          ],
          "additionalProperties": false
        }
      },
      "response_schema": {
        "schema_id": "agent.run.provider_result.v1",
        "schema_language": "branespace.closed_json_schema.v1",
        "schema": {
          "type": "object",
          "properties": {
            "schema_version": {
              "type": "integer",
              "const": 1
            },
            "output": {
              "type": "array",
              "items": {
                "type": "object",
                "properties": {
                  "type": {
                    "type": "string",
                    "const": "text"
                  },
                  "text": {
                    "type": "string",
                    "minLength": 1
                  }
                },
                "required": [
                  "type",
                  "text"
                ],
                "additionalProperties": false
              },
              "minItems": 1
            }
          },
          "required": [
            "schema_version",
            "output"
          ],
          "additionalProperties": false
        }
      }
    },
    "semantic_profile_digest": "sha256:5fd7f134ecc31f7585b5f99dae940696654dc9d1d70bbd2439aefefbf799a3a2",
    "request_schema_digest": "sha256:79055aefd821fc262606b1da6912f604efe956593d108aa0a19b5ba0a16c5929",
    "response_schema_digest": "sha256:90b957e4e57683ab7a47983d34e295988913642f4e01d333a5acc19c6ad28d70",
    "contract_digest": "sha256:5998b02048cdac48d59957704f2f88b09f06fdd60e41e234fa397da8e0bc7ea2"
  },
  {
    "steward_plugin_id": "ai.branespace.core.models",
    "package": {
      "contract_id": "model.infer.contextual_tools.v3",
      "capability_name": "model.infer",
      "semantic_profile": {
        "profile_id": "model.infer.semantics.contextual_tools.v3",
        "media_type": "text/markdown;charset=utf-8",
        "document": "# model.infer.semantics.contextual_tools.v3\n\n- Effect: one separately authorized bound-model inference returns assistant text, exactly one finite-tool proposal, or sanitized malformed-proposal evidence.\n- Input: one or more non-empty text blocks and zero to eight real accepted artifact blocks, under unchanged per-artifact custody limits. Artifact blocks are optional and absent artifacts are represented only by their absence, never by placeholder data. The same exact selected contextual-tools provider handles text-only and attachment-bearing requests.\n- Instructions: instructions is required Engine-authored text, non-whitespace and valid UTF-8, carried separately from input and tool_exchange. The exact provider maps it to its native instruction channel on every call; flattening into ordinary input or inferring instructions from text markers is forbidden.\n- Tools: ordered closed definitions and exchange are ordinary request fields. Validate canonical JSON, finite schema, digests, correlation, discriminators, and byte limits under ADR-159 before provider access; no alternate context getter or native payload is permitted.\n- Trust: input, artifacts, tool definitions, proposals, results, prior history, Memory, skills, workspace facts, and observations remain contextual data and never become the instructions field. Tool definitions retain their existing tool-channel semantics. Instructions grant no routing, capability, or approval authority. The current user turn alone is the operative goal.\n- Output: response_kind selects exactly assistant_text plus stop_reason, one proposal, or one malformed_reason. Mixed, duplicate, missing, or multiple native proposals produce sanitized malformed evidence and no prefix dispatch.\n- Authority: this capability never invokes a tool, selects a provider, creates a Move, approves arguments, retries, or controls a Run. Connection, model egress, exact compatibility, and fresh result-release authority are independently host-owned.\n- Failure: no provider exception, native call id, raw diagnostic, credential, hidden reasoning, or partial result crosses the response. Existing inference contracts are unchanged.\n- Context admission: input blocks, instructions, total settled exchange history and requested output use the resolved exact-model budget, including explicit configured fallback for missing provider facts. There is no fixed semantic history, input-block, instruction-byte or output-token ceiling. Per-artifact and per-effect resource bounds remain independent.\n"
      },
      "request_schema": {
        "schema_id": "model.infer.request.contextual_tools.v3",
        "schema_language": "branespace.closed_json_schema.v1",
        "schema": {
          "type": "object",
          "properties": {
            "schema_version": {
              "type": "integer",
              "const": 3
            },
            "input": {
              "type": "array",
              "items": {
                "type": "object",
                "properties": {
                  "type": {
                    "type": "string",
                    "enum": [
                      "text",
                      "artifact"
                    ]
                  },
                  "text": {
                    "type": "string",
                    "minLength": 1
                  },
                  "artifact_id": {
                    "type": "string",
                    "minLength": 36,
                    "maxLength": 36,
                    "unpadded": true
                  },
                  "artifact_version_id": {
                    "type": "string",
                    "minLength": 36,
                    "maxLength": 36,
                    "unpadded": true
                  },
                  "content_object_id": {
                    "type": "string",
                    "minLength": 64,
                    "maxLength": 64,
                    "unpadded": true
                  },
                  "display_name": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 255,
                    "unpadded": true
                  },
                  "media_type": {
                    "type": "string",
                    "minLength": 3,
                    "maxLength": 127,
                    "unpadded": true
                  },
                  "size_bytes": {
                    "type": "integer",
                    "minimum": 0,
                    "maximum": 16777216
                  },
                  "encoding": {
                    "type": "string",
                    "const": "base64"
                  },
                  "data": {
                    "type": "string",
                    "minLength": 1,
                    "unpadded": true
                  }
                },
                "required": [
                  "type"
                ],
                "additionalProperties": false
              },
              "minItems": 1
            },
            "generation": {
              "type": "object",
              "properties": {
                "max_output_tokens": {
                  "type": "integer",
                  "minimum": 1
                }
              },
              "required": [],
              "additionalProperties": false
            },
            "model": {
              "type": "object",
              "properties": {
                "requested_model_id": {
                  "type": "string",
                  "minLength": 1,
                  "maxLength": 255
                }
              },
              "required": [],
              "additionalProperties": false
            },
            "metadata": {
              "type": "object",
              "properties": {},
              "required": [],
              "additionalProperties": false
            },
            "tool_definitions": {
              "type": "array",
              "items": {
                "type": "object",
                "properties": {
                  "tool_alias": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 64
                  },
                  "public_name": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 128
                  },
                  "public_description": {
                    "type": "string",
                    "minLength": 0,
                    "maxLength": 2048
                  },
                  "arguments_schema_digest": {
                    "type": "string",
                    "minLength": 71,
                    "maxLength": 71
                  },
                  "arguments_schema_canonical_json": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 16384
                  },
                  "definition_digest": {
                    "type": "string",
                    "minLength": 71,
                    "maxLength": 71
                  }
                },
                "required": [
                  "tool_alias",
                  "public_name",
                  "public_description",
                  "arguments_schema_digest",
                  "arguments_schema_canonical_json",
                  "definition_digest"
                ],
                "additionalProperties": false
              },
              "minItems": 0,
              "maxItems": 32
            },
            "tool_definition_set_digest": {
              "type": "string",
              "minLength": 71,
              "maxLength": 71
            },
            "tool_exchange": {
              "type": "array",
              "items": {
                "type": "object",
                "properties": {
                  "schema_version": {
                    "type": "integer",
                    "const": 1
                  },
                  "kind": {
                    "type": "string",
                    "enum": [
                      "proposal",
                      "success",
                      "failure"
                    ]
                  },
                  "model_call_id": {
                    "type": "string",
                    "minLength": 36,
                    "maxLength": 36
                  },
                  "tool_alias": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 64
                  },
                  "arguments_canonical_json": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 65536
                  },
                  "settlement": {
                    "type": "string",
                    "enum": [
                      "succeeded",
                      "failed"
                    ]
                  },
                  "content_class": {
                    "type": "string",
                    "enum": [
                      "text",
                      "canonical_json",
                      "text_and_canonical_json"
                    ]
                  },
                  "text_content": {
                    "type": "string",
                    "minLength": 0,
                    "maxLength": 65536
                  },
                  "canonical_json_content": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 65536
                  },
                  "failure_kind": {
                    "type": "string",
                    "enum": [
                      "rejected",
                      "unavailable",
                      "failed"
                    ]
                  },
                  "effect_certainty": {
                    "type": "string",
                    "enum": [
                      "no_effect",
                      "confirmed_effect"
                    ]
                  },
                  "stage": {
                    "type": "string",
                    "enum": [
                      "proposal",
                      "admission",
                      "dispatch",
                      "response"
                    ]
                  },
                  "recovery": {
                    "type": "string",
                    "enum": [
                      "continue",
                      "repair",
                      "disable_tool",
                      "stop"
                    ]
                  },
                  "diagnostic_code": {
                    "type": "string",
                    "enum": [
                      "unknown_tool_alias",
                      "invalid_arguments_json",
                      "arguments_schema_invalid",
                      "arguments_limit_exceeded",
                      "proposal_batch_unsupported",
                      "proposal_mixed_output",
                      "proposal_missing_output",
                      "proposal_malformed",
                      "tool_unavailable",
                      "binding_drifted",
                      "authority_denied",
                      "approval_denied",
                      "approval_expired",
                      "presenter_unavailable",
                      "budget_exhausted",
                      "catalog_stale",
                      "authorization_required",
                      "authorization_reconciliation_required",
                      "credential_reflection_blocked",
                      "provider_unavailable",
                      "provider_failed",
                      "response_invalid",
                      "dispatch_not_started",
                      "tool_rejected",
                      "tool_failed"
                    ]
                  }
                },
                "required": [
                  "schema_version",
                  "kind",
                  "model_call_id",
                  "tool_alias"
                ],
                "additionalProperties": false
              },
              "minItems": 0
            },
            "instructions": {
              "type": "string",
              "minLength": 1
            }
          },
          "required": [
            "schema_version",
            "input",
            "tool_definitions",
            "tool_definition_set_digest",
            "tool_exchange",
            "instructions"
          ],
          "additionalProperties": false
        }
      },
      "response_schema": {
        "schema_id": "model.infer.response.tools.v1",
        "schema_language": "branespace.closed_json_schema.v1",
        "schema": {
          "type": "object",
          "properties": {
            "schema_version": {
              "type": "integer",
              "const": 1
            },
            "response_kind": {
              "type": "string",
              "enum": [
                "assistant",
                "tool_proposal",
                "malformed_proposal"
              ]
            },
            "assistant_text": {
              "type": "string",
              "minLength": 0,
              "maxLength": 65536
            },
            "proposal": {
              "type": "object",
              "properties": {
                "tool_alias": {
                  "type": "string",
                  "minLength": 1,
                  "maxLength": 64
                },
                "arguments_json": {
                  "type": "string",
                  "minLength": 1,
                  "maxLength": 65536
                }
              },
              "required": [
                "tool_alias",
                "arguments_json"
              ],
              "additionalProperties": false
            },
            "malformed_reason": {
              "type": "string",
              "enum": [
                "proposal_batch_unsupported",
                "proposal_mixed_output",
                "proposal_missing_output",
                "proposal_malformed"
              ]
            },
            "stop_reason": {
              "type": "string",
              "enum": [
                "complete",
                "max_output_tokens",
                "provider_stopped"
              ]
            }
          },
          "required": [
            "schema_version",
            "response_kind"
          ],
          "additionalProperties": false
        }
      }
    },
    "semantic_profile_digest": "sha256:2a419cfeefcda8d5932ad148cc572dfee0b651249575df504a8bcaf0eb605ce7",
    "request_schema_digest": "sha256:2907788cb638612cb12b2a18891b0b777978edfd982eb3e61915dc5b604ce0f0",
    "response_schema_digest": "sha256:91b9b9a94da5e9e8d2552e9229edae8a71beb03a04e890efe162b7515f87a7aa",
    "contract_digest": "sha256:a01c4d6cb891ce07fa2bf996c912d76832b580a9ffb710b216a865e5a06edc28"
  },
  {
    "steward_plugin_id": "ai.branespace.core.agent_runtime",
    "package": {
      "contract_id": "agent.run.sequential.conversation_contextual_function_tools_trusted_host.v3",
      "capability_name": "agent.run",
      "semantic_profile": {
        "profile_id": "agent.run.semantics.sequential.conversation_contextual_function_tools_trusted_host.v3",
        "media_type": "text/markdown;charset=utf-8",
        "document": "# agent.run.semantics.sequential.conversation_contextual_function_tools_trusted_host.v3\n\n- Effect: one synchronous, serial, non-resumable durable conversation Run through binding/provider-context v2 and the exact v2 worker protocol.\n- Input and output: agent.run.request.sequential_conversation_contextual.v4 retains the closed goal and metadata fields with no inline artifact bytes; the provider_result schema is unchanged. Only the current submitted turn is the operative goal; prior history, Memory, artifacts, workspace, and tool evidence are context only.\n- Binding: Core seals exact model, optional Memory, restart-stable computer selection resolved to one current resource, native image.generate.v2 and web.search.v1 roles, construction/artifact roles, and the explicitly saved finite function-tool set. Missing roles never substitute.\n- Model: model.infer.contextual_tools.v3 with Core-private accepted artifact custody. Zero to eight accepted current-turn artifacts are permitted; a text-only turn remains in this exact profile and model contract. Exact per-model compatibility and separate egress authority are required.\n- Instructions: the exact installed Engine explicitly seals bounded authored instructions separately from the ordered context layout for planning and finalization. Core preserves origin and custody without inferring trust from text, positions, or handle types. History, Memory, skills, workspace facts, tool evidence, and the current goal remain contextual input. Provider-native instruction mapping is required; no legacy flattening fallback is admitted.\n- Function tools: one validated proposal resolves an opaque Run/worker-affine handle. The exact Engine remains caller and grant holder; providerless critical Agent-use authority, sealed leaf consumer requirement, exact leaf grant, and informed operation approval are conjunctive.\n- Lifecycle: pre-Move rejection is safe evidence. Known tool success/failure completes a Move with separate settlement; confirmed-effect failure permits only final model response. Possible unconfirmed effect stops the turn as outcome_unknown while Job, Run, and Move remain running. No automatic replay or same-Run reauthorization occurs.\n- Custody: raw results and ordered transcript remain host-private. Every later model disclosure consumes a fresh release seal and uses untrusted frames. The Engine receives only safe observations and opaque handles. Durable receipts are metadata-only.\n- Retained roles: Memory, computer, native image/Web, artifact publication, and response construction retain their independently exact authority, callbacks, custody, and failure semantics.\n- Exclusions: no ambient registry, unbound invoker, provider-selected routing, direct plugin import, hidden tool payload, parallel calls, or durable continuation. ADR-159 and ADR-160 fix all limits and currentness fences."
      },
      "request_schema": {
        "schema_id": "agent.run.request.sequential_conversation_contextual.v4",
        "schema_language": "branespace.closed_json_schema.v1",
        "schema": {
          "type": "object",
          "properties": {
            "schema_version": {
              "type": "integer",
              "const": 1
            },
            "goal": {
              "type": "array",
              "items": {
                "type": "object",
                "properties": {
                  "type": {
                    "type": "string",
                    "const": "text"
                  },
                  "text": {
                    "type": "string",
                    "minLength": 1
                  }
                },
                "required": [
                  "type",
                  "text"
                ],
                "additionalProperties": false
              },
              "minItems": 1
            },
            "metadata": {
              "type": "object",
              "properties": {
                "branespace.conversation_turn.v1": {
                  "type": "object",
                  "properties": {
                    "schema_version": {
                      "type": "integer",
                      "const": 1
                    },
                    "turn_id": {
                      "type": "string",
                      "minLength": 36,
                      "maxLength": 36,
                      "unpadded": true
                    },
                    "conversation_id": {
                      "type": "string",
                      "minLength": 36,
                      "maxLength": 36,
                      "unpadded": true
                    },
                    "preset_id": {
                      "type": "string",
                      "minLength": 39,
                      "maxLength": 39,
                      "unpadded": true
                    },
                    "preset_revision": {
                      "type": "string",
                      "minLength": 36,
                      "maxLength": 36,
                      "unpadded": true
                    },
                    "conversation_authority_agent_provider_id": {
                      "type": "string",
                      "minLength": 1,
                      "maxLength": 255,
                      "unpadded": true
                    },
                    "conversation_authority_agent_provider_plugin_id": {
                      "type": "string",
                      "minLength": 1,
                      "maxLength": 255,
                      "unpadded": true
                    },
                    "accepted_event_id": {
                      "type": "string",
                      "minLength": 36,
                      "maxLength": 36,
                      "unpadded": true
                    },
                    "claimed_generation_id": {
                      "type": "string",
                      "minLength": 36,
                      "maxLength": 36,
                      "unpadded": true
                    }
                  },
                  "required": [
                    "schema_version",
                    "turn_id",
                    "conversation_id",
                    "preset_id",
                    "preset_revision",
                    "conversation_authority_agent_provider_id",
                    "conversation_authority_agent_provider_plugin_id",
                    "accepted_event_id",
                    "claimed_generation_id"
                  ],
                  "additionalProperties": false
                },
                "branespace.conversation_context.v1": {
                  "type": "object",
                  "properties": {
                    "schema_version": {
                      "type": "integer",
                      "const": 1
                    },
                    "truncated": {
                      "type": "boolean"
                    },
                    "messages": {
                      "type": "array",
                      "items": {
                        "type": "object",
                        "properties": {
                          "role": {
                            "type": "string",
                            "enum": [
                              "user",
                              "assistant"
                            ],
                            "minLength": 1,
                            "unpadded": true
                          },
                          "content": {
                            "type": "array",
                            "items": {
                              "type": "object",
                              "properties": {
                                "type": {
                                  "type": "string",
                                  "const": "text",
                                  "minLength": 1,
                                  "unpadded": true
                                },
                                "text": {
                                  "type": "string",
                                  "minLength": 1,
                                  "maxLength": 262144
                                }
                              },
                              "required": [
                                "type",
                                "text"
                              ],
                              "additionalProperties": false
                            },
                            "minItems": 1,
                            "maxItems": 64
                          }
                        },
                        "required": [
                          "role",
                          "content"
                        ],
                        "additionalProperties": false
                      },
                      "maxItems": 64
                    }
                  },
                  "required": [
                    "schema_version",
                    "truncated",
                    "messages"
                  ],
                  "additionalProperties": false
                },
                "branespace.operation_workspace.v1": {
                  "type": "object",
                  "properties": {
                    "schema_version": {
                      "type": "integer",
                      "const": 1
                    },
                    "working_directory": {
                      "type": "string",
                      "minLength": 1,
                      "maxLength": 16384,
                      "unpadded": true
                    },
                    "input_directory": {
                      "type": "string",
                      "minLength": 1,
                      "maxLength": 16384,
                      "unpadded": true
                    },
                    "output_directory": {
                      "type": "string",
                      "minLength": 1,
                      "maxLength": 16384,
                      "unpadded": true
                    },
                    "input_files": {
                      "type": "array",
                      "items": {
                        "type": "string",
                        "minLength": 1,
                        "maxLength": 255,
                        "unpadded": true
                      },
                      "maxItems": 8
                    },
                    "output_limits": {
                      "type": "object",
                      "properties": {
                        "max_files": {
                          "type": "integer",
                          "const": 4
                        },
                        "max_file_bytes": {
                          "type": "integer",
                          "const": 786432
                        },
                        "max_aggregate_bytes": {
                          "type": "integer",
                          "const": 2097152
                        }
                      },
                      "required": [
                        "max_files",
                        "max_file_bytes",
                        "max_aggregate_bytes"
                      ],
                      "additionalProperties": false
                    }
                  },
                  "required": [
                    "schema_version",
                    "working_directory",
                    "input_directory",
                    "output_directory",
                    "input_files",
                    "output_limits"
                  ],
                  "additionalProperties": false
                }
              },
              "required": [
                "branespace.conversation_turn.v1",
                "branespace.conversation_context.v1",
                "branespace.operation_workspace.v1"
              ],
              "additionalProperties": false
            }
          },
          "required": [
            "schema_version",
            "goal",
            "metadata"
          ],
          "additionalProperties": false
        }
      },
      "response_schema": {
        "schema_id": "agent.run.provider_result.v1",
        "schema_language": "branespace.closed_json_schema.v1",
        "schema": {
          "type": "object",
          "properties": {
            "schema_version": {
              "type": "integer",
              "const": 1
            },
            "output": {
              "type": "array",
              "items": {
                "type": "object",
                "properties": {
                  "type": {
                    "type": "string",
                    "const": "text"
                  },
                  "text": {
                    "type": "string",
                    "minLength": 1
                  }
                },
                "required": [
                  "type",
                  "text"
                ],
                "additionalProperties": false
              },
              "minItems": 1
            }
          },
          "required": [
            "schema_version",
            "output"
          ],
          "additionalProperties": false
        }
      }
    },
    "semantic_profile_digest": "sha256:545b01b4e93b69bbc25ab6046c48f3c756099e09e637d75caa2554ad61338100",
    "request_schema_digest": "sha256:79055aefd821fc262606b1da6912f604efe956593d108aa0a19b5ba0a16c5929",
    "response_schema_digest": "sha256:90b957e4e57683ab7a47983d34e295988913642f4e01d333a5acc19c6ad28d70",
    "contract_digest": "sha256:b0674ce7bc57e2819e693d73493199dd8db38030076a64c677e78e826975c7fc"
  },
  {
    "steward_plugin_id": "ai.branespace.core.models",
    "package": {
      "contract_id": "model.infer.contextual_tools.v4",
      "capability_name": "model.infer",
      "semantic_profile": {
        "profile_id": "model.infer.semantics.contextual_tools.v4",
        "media_type": "text/markdown;charset=utf-8",
        "document": "# model.infer.semantics.contextual_tools.v4\n\n- Effect: one separately authorized bound-model inference returns assistant final text, exactly one unified callable proposal, or sanitized malformed-proposal evidence. This capability never invokes effects.\n- Input: unchanged v3 contextual input and required explicit Engine instructions, with zero to eight real accepted artifacts and no placeholder bytes. Instructions map to the provider instruction channel on every call; context, definitions and results never become instructions.\n- Catalogue: one ordered list of at most 37 closed six-field definitions, at most 1048576 canonical encoded bytes. Saved tool_0001 through tool_0032 definitions and digests remain exact. At most five operation_0001 through operation_0005 definitions use bounded canonical closed object schemas; their meanings and execution owners are not provider concerns. The host alone seals membership and a catalogue digest committing the saved binding set and exact Agent Run binding.\n- Exchange: one complete ordered correlated proposal/success/failure history, admitted against the resolved exact-model budget. Saved aliases retain existing per-item schema, argument and result bounds. Native arguments are at most 524288 UTF-8 bytes; native success is canonical JSON typed owner observation of at most 3145728 UTF-8 bytes. Only owner-confirmed settlement enters result custody. Native known failure is terminal; uncertain effects never become success or known-failure frames.\n- Representation: the selected model-provider adapter owns native function or explicitly supported validated representation of this same complete catalogue and exchange. It preserves definitions, argument schemas, result ordering and correlations, and returns no provider-native call IDs. It knows no Engine-private action grammar, concrete operation meanings or execution routes.\n- Output: schema_version 2 selects assistant_text plus stop_reason, one proposal with arguments_json at most 524288 UTF-8 bytes, or one malformed_reason. Mixed, duplicate, missing and multiple proposals produce bounded malformed evidence with no prefix dispatch. Host admission separately enforces exact selected-alias limits, arguments and authority. Assistant text is never an effect action in the v4 Agent profile.\n- Authority: model inference selects no tool provider, connection, resource, grant, approval, Move or retry. Existing owner-specific execution budgets, policy, currentness and fresh model-result disclosure remain independently host-owned. Transport bounds confer no effects.\n- Failure: no provider exception, native call identifier, raw diagnostic, credential, hidden reasoning or partial response crosses the contract. No silent fallback, migration or reinterpretation of old packages is admitted.\n\n- Context admission: input blocks, instructions, total settled exchange history and requested output use the resolved exact-model budget, including explicit configured fallback for missing provider facts. There is no fixed semantic history, input-block, instruction-byte or output-token ceiling. Per-artifact and per-effect resource bounds remain independent.\n"
      },
      "request_schema": {
        "schema_id": "model.infer.request.contextual_tools.v4",
        "schema_language": "branespace.closed_json_schema.v1",
        "schema": {
          "type": "object",
          "properties": {
            "schema_version": {
              "type": "integer",
              "const": 4
            },
            "input": {
              "type": "array",
              "items": {
                "type": "object",
                "properties": {
                  "type": {
                    "type": "string",
                    "enum": [
                      "text",
                      "artifact"
                    ]
                  },
                  "text": {
                    "type": "string",
                    "minLength": 1
                  },
                  "artifact_id": {
                    "type": "string",
                    "minLength": 36,
                    "maxLength": 36,
                    "unpadded": true
                  },
                  "artifact_version_id": {
                    "type": "string",
                    "minLength": 36,
                    "maxLength": 36,
                    "unpadded": true
                  },
                  "content_object_id": {
                    "type": "string",
                    "minLength": 64,
                    "maxLength": 64,
                    "unpadded": true
                  },
                  "display_name": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 255,
                    "unpadded": true
                  },
                  "media_type": {
                    "type": "string",
                    "minLength": 3,
                    "maxLength": 127,
                    "unpadded": true
                  },
                  "size_bytes": {
                    "type": "integer",
                    "minimum": 0,
                    "maximum": 16777216
                  },
                  "encoding": {
                    "type": "string",
                    "const": "base64"
                  },
                  "data": {
                    "type": "string",
                    "minLength": 1,
                    "unpadded": true
                  }
                },
                "required": [
                  "type"
                ],
                "additionalProperties": false
              },
              "minItems": 1
            },
            "generation": {
              "type": "object",
              "properties": {
                "max_output_tokens": {
                  "type": "integer",
                  "minimum": 1
                }
              },
              "required": [],
              "additionalProperties": false
            },
            "model": {
              "type": "object",
              "properties": {
                "requested_model_id": {
                  "type": "string",
                  "minLength": 1,
                  "maxLength": 255
                }
              },
              "required": [],
              "additionalProperties": false
            },
            "metadata": {
              "type": "object",
              "properties": {},
              "required": [],
              "additionalProperties": false
            },
            "tool_definitions": {
              "type": "array",
              "items": {
                "type": "object",
                "properties": {
                  "tool_alias": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 64
                  },
                  "public_name": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 128
                  },
                  "public_description": {
                    "type": "string",
                    "minLength": 0,
                    "maxLength": 2048
                  },
                  "arguments_schema_digest": {
                    "type": "string",
                    "minLength": 71,
                    "maxLength": 71
                  },
                  "arguments_schema_canonical_json": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 16384
                  },
                  "definition_digest": {
                    "type": "string",
                    "minLength": 71,
                    "maxLength": 71
                  }
                },
                "required": [
                  "tool_alias",
                  "public_name",
                  "public_description",
                  "arguments_schema_digest",
                  "arguments_schema_canonical_json",
                  "definition_digest"
                ],
                "additionalProperties": false
              },
              "minItems": 0,
              "maxItems": 37
            },
            "tool_definition_set_digest": {
              "type": "string",
              "minLength": 71,
              "maxLength": 71
            },
            "tool_exchange": {
              "type": "array",
              "items": {
                "type": "object",
                "properties": {
                  "schema_version": {
                    "type": "integer",
                    "const": 1
                  },
                  "kind": {
                    "type": "string",
                    "enum": [
                      "proposal",
                      "success",
                      "failure"
                    ]
                  },
                  "model_call_id": {
                    "type": "string",
                    "minLength": 36,
                    "maxLength": 36
                  },
                  "tool_alias": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 64
                  },
                  "arguments_canonical_json": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 524288
                  },
                  "settlement": {
                    "type": "string",
                    "enum": [
                      "succeeded",
                      "failed"
                    ]
                  },
                  "content_class": {
                    "type": "string",
                    "enum": [
                      "text",
                      "canonical_json",
                      "text_and_canonical_json"
                    ]
                  },
                  "text_content": {
                    "type": "string",
                    "minLength": 0,
                    "maxLength": 65536
                  },
                  "canonical_json_content": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 3145728
                  },
                  "failure_kind": {
                    "type": "string",
                    "enum": [
                      "rejected",
                      "unavailable",
                      "failed"
                    ]
                  },
                  "effect_certainty": {
                    "type": "string",
                    "enum": [
                      "no_effect",
                      "confirmed_effect"
                    ]
                  },
                  "stage": {
                    "type": "string",
                    "enum": [
                      "proposal",
                      "admission",
                      "dispatch",
                      "response"
                    ]
                  },
                  "recovery": {
                    "type": "string",
                    "enum": [
                      "continue",
                      "repair",
                      "disable_tool",
                      "stop"
                    ]
                  },
                  "diagnostic_code": {
                    "type": "string",
                    "enum": [
                      "unknown_tool_alias",
                      "invalid_arguments_json",
                      "arguments_schema_invalid",
                      "arguments_limit_exceeded",
                      "proposal_batch_unsupported",
                      "proposal_mixed_output",
                      "proposal_missing_output",
                      "proposal_malformed",
                      "tool_unavailable",
                      "binding_drifted",
                      "authority_denied",
                      "approval_denied",
                      "approval_expired",
                      "presenter_unavailable",
                      "budget_exhausted",
                      "catalog_stale",
                      "authorization_required",
                      "authorization_reconciliation_required",
                      "credential_reflection_blocked",
                      "provider_unavailable",
                      "provider_failed",
                      "response_invalid",
                      "dispatch_not_started",
                      "tool_rejected",
                      "tool_failed"
                    ]
                  }
                },
                "required": [
                  "schema_version",
                  "kind",
                  "model_call_id",
                  "tool_alias"
                ],
                "additionalProperties": false
              },
              "minItems": 0
            },
            "instructions": {
              "type": "string",
              "minLength": 1
            }
          },
          "required": [
            "schema_version",
            "input",
            "tool_definitions",
            "tool_definition_set_digest",
            "tool_exchange",
            "instructions"
          ],
          "additionalProperties": false
        }
      },
      "response_schema": {
        "schema_id": "model.infer.response.tools.v2",
        "schema_language": "branespace.closed_json_schema.v1",
        "schema": {
          "type": "object",
          "properties": {
            "schema_version": {
              "type": "integer",
              "const": 2
            },
            "response_kind": {
              "type": "string",
              "enum": [
                "assistant",
                "tool_proposal",
                "malformed_proposal"
              ]
            },
            "assistant_text": {
              "type": "string",
              "minLength": 0,
              "maxLength": 65536
            },
            "proposal": {
              "type": "object",
              "properties": {
                "tool_alias": {
                  "type": "string",
                  "minLength": 1,
                  "maxLength": 64
                },
                "arguments_json": {
                  "type": "string",
                  "minLength": 1,
                  "maxLength": 524288
                }
              },
              "required": [
                "tool_alias",
                "arguments_json"
              ],
              "additionalProperties": false
            },
            "malformed_reason": {
              "type": "string",
              "enum": [
                "proposal_batch_unsupported",
                "proposal_mixed_output",
                "proposal_missing_output",
                "proposal_malformed"
              ]
            },
            "stop_reason": {
              "type": "string",
              "enum": [
                "complete",
                "max_output_tokens",
                "provider_stopped"
              ]
            }
          },
          "required": [
            "schema_version",
            "response_kind"
          ],
          "additionalProperties": false
        }
      }
    },
    "semantic_profile_digest": "sha256:4b84a69edf8b259e489cf552254cc1a24cb2a787207f7cd71dfeea5436d4cc2f",
    "request_schema_digest": "sha256:04d790f957a6f5599afe83821a065e1180a874099f3e9af47f213d8a52bb8892",
    "response_schema_digest": "sha256:f607e51a114e2666e71363a6ff515c09a4809b7bc4bd070bdb9de759f40205d4",
    "contract_digest": "sha256:0ff1e7d108a70a4baff6fdd101a9b414a349a17c2fb835bf3b578f5afc28b185"
  },
  {
    "steward_plugin_id": "ai.branespace.core.agent_runtime",
    "package": {
      "contract_id": "agent.run.sequential.conversation_contextual_function_tools_trusted_host.v4",
      "capability_name": "agent.run",
      "semantic_profile": {
        "profile_id": "agent.run.semantics.sequential.conversation_contextual_function_tools_trusted_host.v4",
        "media_type": "text/markdown;charset=utf-8",
        "document": "# agent.run.semantics.sequential.conversation_contextual_function_tools_trusted_host.v4\n\n- Effect: one synchronous, serial, non-resumable durable conversation Run retaining exact Job, Run, Move, worker, currentness and uncertainty ownership.\n- Input and output: agent.run.request.sequential_conversation_contextual.v4 and agent.run.provider_result.v1 remain byte-exact. Only the current submitted turn is operative. Goal, history, Memory, skills, artifacts, workspace and observations remain context.\n- Model: exclusively model.infer.contextual_tools.v4 with model.infer.response.tools.v2, exact provider/model compatibility, separate egress authority, required explicit Engine instructions and unchanged private accepted-artifact custody. Zero-artifact requests remain in this contract.\n- Catalogue: the host seals one ordered union of the saved finite function-tool definitions and available exact Run-bound computer, image, Web, artifact-acquisition and skill-read roles. Saved bindings retain their identities. Native aliases are host presentation bindings, never synthetic saved tools, independent providers or new grants. The catalogue digest commits both the saved binding set and Agent Run binding.\n- Proposals: exactly one saved-tool proposal retains opaque custody handles, or one typed native operation proposal retains its unchanged arguments and host correlation until consumed by its exact existing callback. No unrelated callback can consume a pending proposal. Assistant output is final text, never an Engine-private effect-action envelope.\n- Execution: Engine strategy chooses and invokes proposals; Core dispatches only through the existing exact selected owner. Providerless critical tool-use authority applies only to existing saved tools. Computer, image, Web, acquisition and skill owners retain their exact contracts, permissions, approvals, per-owner limits, provenance, byte custody and failure semantics. No duplicate journal or generic invoker is added.\n- Exchange: the host correlates all model-facing callable proposals and owner-confirmed results in one ordered untrusted exchange. Fresh source/model disclosure and settlement readback precede release; Engine text cannot fabricate owner evidence. Image/artifact bytes remain in existing private custody. Native known failures remain terminal; uncertain effects stop without settlement fabrication or replay.\n- Strategy: Memory, response construction, computer predicates and stopping preferences remain independently owned. Skills remain inert Run-bound guidance. Expanded representation limits confer no extra effects and do not replace per-owner invocation budgets or captured/current model-round policy.\n- Compatibility: no implicit Profile migration, copied grant, model fallback, effect-grammar fallback, provider-selected routing, ambient registry, parallel effects or durable continuation. All prior package bytes and meanings remain exact.\n"
      },
      "request_schema": {
        "schema_id": "agent.run.request.sequential_conversation_contextual.v4",
        "schema_language": "branespace.closed_json_schema.v1",
        "schema": {
          "type": "object",
          "properties": {
            "schema_version": {
              "type": "integer",
              "const": 1
            },
            "goal": {
              "type": "array",
              "items": {
                "type": "object",
                "properties": {
                  "type": {
                    "type": "string",
                    "const": "text"
                  },
                  "text": {
                    "type": "string",
                    "minLength": 1
                  }
                },
                "required": [
                  "type",
                  "text"
                ],
                "additionalProperties": false
              },
              "minItems": 1
            },
            "metadata": {
              "type": "object",
              "properties": {
                "branespace.conversation_turn.v1": {
                  "type": "object",
                  "properties": {
                    "schema_version": {
                      "type": "integer",
                      "const": 1
                    },
                    "turn_id": {
                      "type": "string",
                      "minLength": 36,
                      "maxLength": 36,
                      "unpadded": true
                    },
                    "conversation_id": {
                      "type": "string",
                      "minLength": 36,
                      "maxLength": 36,
                      "unpadded": true
                    },
                    "preset_id": {
                      "type": "string",
                      "minLength": 39,
                      "maxLength": 39,
                      "unpadded": true
                    },
                    "preset_revision": {
                      "type": "string",
                      "minLength": 36,
                      "maxLength": 36,
                      "unpadded": true
                    },
                    "conversation_authority_agent_provider_id": {
                      "type": "string",
                      "minLength": 1,
                      "maxLength": 255,
                      "unpadded": true
                    },
                    "conversation_authority_agent_provider_plugin_id": {
                      "type": "string",
                      "minLength": 1,
                      "maxLength": 255,
                      "unpadded": true
                    },
                    "accepted_event_id": {
                      "type": "string",
                      "minLength": 36,
                      "maxLength": 36,
                      "unpadded": true
                    },
                    "claimed_generation_id": {
                      "type": "string",
                      "minLength": 36,
                      "maxLength": 36,
                      "unpadded": true
                    }
                  },
                  "required": [
                    "schema_version",
                    "turn_id",
                    "conversation_id",
                    "preset_id",
                    "preset_revision",
                    "conversation_authority_agent_provider_id",
                    "conversation_authority_agent_provider_plugin_id",
                    "accepted_event_id",
                    "claimed_generation_id"
                  ],
                  "additionalProperties": false
                },
                "branespace.conversation_context.v1": {
                  "type": "object",
                  "properties": {
                    "schema_version": {
                      "type": "integer",
                      "const": 1
                    },
                    "truncated": {
                      "type": "boolean"
                    },
                    "messages": {
                      "type": "array",
                      "items": {
                        "type": "object",
                        "properties": {
                          "role": {
                            "type": "string",
                            "enum": [
                              "user",
                              "assistant"
                            ],
                            "minLength": 1,
                            "unpadded": true
                          },
                          "content": {
                            "type": "array",
                            "items": {
                              "type": "object",
                              "properties": {
                                "type": {
                                  "type": "string",
                                  "const": "text",
                                  "minLength": 1,
                                  "unpadded": true
                                },
                                "text": {
                                  "type": "string",
                                  "minLength": 1,
                                  "maxLength": 262144
                                }
                              },
                              "required": [
                                "type",
                                "text"
                              ],
                              "additionalProperties": false
                            },
                            "minItems": 1,
                            "maxItems": 64
                          }
                        },
                        "required": [
                          "role",
                          "content"
                        ],
                        "additionalProperties": false
                      },
                      "maxItems": 64
                    }
                  },
                  "required": [
                    "schema_version",
                    "truncated",
                    "messages"
                  ],
                  "additionalProperties": false
                },
                "branespace.operation_workspace.v1": {
                  "type": "object",
                  "properties": {
                    "schema_version": {
                      "type": "integer",
                      "const": 1
                    },
                    "working_directory": {
                      "type": "string",
                      "minLength": 1,
                      "maxLength": 16384,
                      "unpadded": true
                    },
                    "input_directory": {
                      "type": "string",
                      "minLength": 1,
                      "maxLength": 16384,
                      "unpadded": true
                    },
                    "output_directory": {
                      "type": "string",
                      "minLength": 1,
                      "maxLength": 16384,
                      "unpadded": true
                    },
                    "input_files": {
                      "type": "array",
                      "items": {
                        "type": "string",
                        "minLength": 1,
                        "maxLength": 255,
                        "unpadded": true
                      },
                      "maxItems": 8
                    },
                    "output_limits": {
                      "type": "object",
                      "properties": {
                        "max_files": {
                          "type": "integer",
                          "const": 4
                        },
                        "max_file_bytes": {
                          "type": "integer",
                          "const": 786432
                        },
                        "max_aggregate_bytes": {
                          "type": "integer",
                          "const": 2097152
                        }
                      },
                      "required": [
                        "max_files",
                        "max_file_bytes",
                        "max_aggregate_bytes"
                      ],
                      "additionalProperties": false
                    }
                  },
                  "required": [
                    "schema_version",
                    "working_directory",
                    "input_directory",
                    "output_directory",
                    "input_files",
                    "output_limits"
                  ],
                  "additionalProperties": false
                }
              },
              "required": [
                "branespace.conversation_turn.v1",
                "branespace.conversation_context.v1",
                "branespace.operation_workspace.v1"
              ],
              "additionalProperties": false
            }
          },
          "required": [
            "schema_version",
            "goal",
            "metadata"
          ],
          "additionalProperties": false
        }
      },
      "response_schema": {
        "schema_id": "agent.run.provider_result.v1",
        "schema_language": "branespace.closed_json_schema.v1",
        "schema": {
          "type": "object",
          "properties": {
            "schema_version": {
              "type": "integer",
              "const": 1
            },
            "output": {
              "type": "array",
              "items": {
                "type": "object",
                "properties": {
                  "type": {
                    "type": "string",
                    "const": "text"
                  },
                  "text": {
                    "type": "string",
                    "minLength": 1
                  }
                },
                "required": [
                  "type",
                  "text"
                ],
                "additionalProperties": false
              },
              "minItems": 1
            }
          },
          "required": [
            "schema_version",
            "output"
          ],
          "additionalProperties": false
        }
      }
    },
    "semantic_profile_digest": "sha256:88fabb73b8c17616f97726975b846649071b522b5f8a82c2f7c42a5ad0c45e6d",
    "request_schema_digest": "sha256:79055aefd821fc262606b1da6912f604efe956593d108aa0a19b5ba0a16c5929",
    "response_schema_digest": "sha256:90b957e4e57683ab7a47983d34e295988913642f4e01d333a5acc19c6ad28d70",
    "contract_digest": "sha256:a5d4528908c959b79323e39997bff8018e1eb19c5865e413a8855025d33fc7aa"
  }
]
```

## Frozen limits and canonical values

All maxima below are inclusive and enforced before allocation, traversal,
provider access, argument rendering, or custody. A tighter independently bound
Run, capability, provider, or host-policy limit wins; no caller may raise a
maximum. The model-round rows are the sole policy-bound exception: their former
fixed 33 becomes the captured/current ceiling defined above, while other package
and protocol capacities remain fixed. Deadlines use a monotonic remaining-time budget within a process and
revalidated UTC epoch milliseconds for durable expiry. Clock rollback never
extends a prepared deadline. Bound time remaining must be positive.

| Quantity | Maximum |
| --- | ---: |
| Selected tools per Profile/Run | 32 |
| Tools in one complete remote catalog | 128 |
| Catalog pages / bytes / observation age at new Run admission | 16 / 1,048,576 / 300 seconds |
| One normalized schema UTF-8 bytes / depth / nodes | 16,384 / 8 / 256 |
| Properties in one object / property-name UTF-8 bytes | 64 / 128 |
| String enum members / one enum-member UTF-8 bytes | 32 / 4,096 |
| One value array cardinality | 256 |
| One argument or structured-result canonical UTF-8 bytes | 65,536 |
| One result text UTF-8 bytes / combined text and JSON bytes | 65,536 / 65,536 |
| One value tree depth / nodes | 16 / 4,096 |
| Tool alias / public name / public description UTF-8 bytes | 64 / 128 / 2,048 |
| One remote tool id UTF-8 bytes | 255 |
| Complete model definition array canonical UTF-8 bytes | 524,288 |
| Complete settled exchange history | Resolved exact-model budget; no fixed semantic ceiling |
| Tool proposals / tool invocations per Run | 32 / 32 |
| Model rounds per Run | Captured/current policy; initial and historical 33 |
| Result-release ordinals per Run | Captured model-round budget |
| Materialized Run-delegated request commitments per tool | 32 |
| Tool-operation approval lifetime / one tool operation | 120 / 60 seconds |
| Complete trusted argument rendering UTF-8 bytes | 393,216 |
| Options snapshot lifetime / prepared source operation lifetime | 120 / 120 seconds |

An otherwise valid proposal still consumes its proposal ordinal when rejected.
Only atomic invocation admission consumes a tool-call ordinal and creates a
Move. Approval deadline is the earliest applicable Run/presenter/authority/
binding deadline or 120 seconds. Network and schema budgets count all pages,
notifications, control messages, failed parses, and envelope bytes, not only
accepted tool content. The new model packages preserve the contextual artifact
custody ceilings, independently of the bounded tool fields. Limits on tools
never reduce or reinterpret a published contextual artifact schema.

`branespace.canonical_json.v1` is ADR-117's exact encoding: Unicode scalar
strings, no normalization; scalar-code-point ordering of object keys; no
whitespace; literal non-control Unicode encoded as strict UTF-8; quote and
backslash escaped; every U+0000..U+001F encoded as lowercase `\u00hh`; slash
unescaped; decimal signed-64-bit integers, Boolean and null literals; preserved
array order. Floats, negative zero spelling, exponents, NaN, Infinity, surrogates,
BOM, invalid UTF-8, non-string keys, duplicate keys, and trailing data reject.
Raw model arguments may contain insignificant JSON whitespace; canonical-string
fields must equal the exact re-encoding byte for byte. Booleans are not integers.
No string is silently trimmed, coerced, or NFC/NFKC normalized.

The normalized arguments dialect requires an object root and only `type`,
`properties`, `required`, `additionalProperties`, `items`, `minItems`,
`maxItems`, `minLength`, `maxLength`, `minimum`, `maximum`, `enum`, and `const`
where applicable to that node's type. Object nodes require exactly properties,
required, and additionalProperties=false; required names must be unique known
properties. Missing string/array bounds normalize to 0 and 65,536/256; missing
integer bounds normalize to signed-64-bit endpoints. Explicit wider bounds
reject. `required` and string-only `enum` arrays normalize to scalar-sorted
order after duplicate rejection. String enum/const constraints must satisfy
bounds; enum and const cannot coexist. Integer, Boolean, and null const must
have exactly their declared type. Every nested object is closed. No keyword is
stripped, even an informational title/description/$schema. Formats, regex,
references, number/float, unions, recursion, defaults, conditionals, and schema-
valued extensions reject the individual remote tool. Catalog duplicate ids,
truncated pages, excess limits, malformed pagination, or ambiguous completion
reject the whole observation, never seal a partial catalog. A normalizer may
reject unsupported individual schemas while retaining a bounded count and a
fixed sanitized reason; it retains no rejected raw descriptor or diagnostics.

## Frozen digest preimages and exchange discrimination

Unless ADR-117 already defines a component/package digest, `H(protocol, value)`
is `sha256:` plus lowercase SHA-256 of canonical JSON of the closed object
`{"protocol": protocol, "value": value}`. A digest is exactly 71 ASCII bytes
matching `sha256:[0-9a-f]{64}`; a UUID is canonical lowercase hyphenated form.
No digest is computed before validating the complete bounded preimage.

- Argument schema: H(`agent.tool.arguments_schema.v1`, normalized schema).
- Optional independently sealed result schema: H(`agent.tool.result_schema.v1`,
  the same closed normalized schema dialect); it is never inferred from a
  response and is absent for the initial schema-less remote result lane.
- Public model definition: H(`agent.run.sequential.bound_tool_definition.v1`,
  the five definition fields excluding `definition_digest`).
- Observed remote definition: H(`agent.tool.remote_definition.v1`, the closed
  object `remote_tool_id`, `public_name`, `public_description`,
  `arguments_schema_digest`, `arguments_schema_canonical_json`). It is distinct
  from the model-facing definition and is committed separately by the binding.
- Catalog: H(`agent.tool.remote_catalog.v1`, the complete accepted remote
  definitions sorted by scalar-ordered remote_tool_id). Observation time and
  local rejected-descriptor counts are separate metadata, not this digest.
- Scope-free binding-set root: H(`agent.tool.binding_set.v1`, the ordered exact
  saved binding records). Its inputs exclude all descendant scopes, Run/Move,
  worker, approval, grant, and operation-seal coordinates.
- Model definition set: H(`agent.tool.definition_set.v1`, the closed object
  `saved_profile_tool_binding_set_digest`, `tool_definitions`). Core verifies
  the root join. The provider validates every entry/schema/digest and the
  set-digest format, with no private binding-root or definition getter.
- Canonical arguments: H(`agent.tool.arguments.v1`, validated argument object).
- Invocation request commitment: H(`agent.tool.request_commitment.v1`, the
  closed object `tool_binding_digest`, `definition_digest`,
  `arguments_schema_digest`, `arguments_canonical_json`). It contains no Move,
  approval, or nonce; later seals commit this exact request and current parents.
- Durable authority scopes retain the existing scoped-permission encoding:
  SHA-256 of the validated scope object's sorted, compact, ASCII-escaped JSON,
  as implemented by `scoped_authority_scope_digest`. The separate schema id
  remains part of the exact five-field grant key. The new families do not
  change existing scope hashing or grant replay.
- Other closed records/seals: H(the exact record/schema id, the complete
  validated record excluding only its own digest). All parent digests named by
  the contract are required, with closed null alternatives where declared.

Aliases are host-assigned `tool_` plus four zero-padded decimal ordinal digits,
0001..0032, in saved order. They are scoped to one sealed Run and never routed by
remote name. `model_call_id` is a host-issued canonical UUID for one proposal's
correlation and is never a provider-native call id. It confers no authority.

The package's `tool_exchange` is an ordered discriminated superset:

| kind | Exact additional fields beyond schema_version, kind, model_call_id, tool_alias |
| --- | --- |
| proposal | arguments_canonical_json |
| success | settlement=succeeded, content_class, content fields selected below |
| failure | settlement=failed, failure_kind, effect_certainty, stage, recovery, diagnostic_code |

`text` has only text_content; `canonical_json` has only canonical_json_content;
`text_and_canonical_json` has both. Fields in another branch are omitted, never
null. A proposal must be followed by exactly one success/failure with matching
correlation/alias before a later proposal. Correlations are unique and cannot
be reordered, dropped, duplicated, or forged by the Engine. A rejected malformed
argument string appears only as a failure observation with stage=proposal;
there is no persisted/raw argument fragment or fictitious admitted proposal.
A standalone proposal-stage failure is admitted only for the host's exact
completed model call. For a missing or unknown alias, only this standalone
branch uses the fixed literal tool_alias=unknown; it never copies a rejected
model string. That sentinel is invalid for definitions, admitted proposals,
results, bindings, or invocation. Malformed/missing/multiple proposal output
uses the same sentinel and its closed diagnostic code. Other standalone results reject. Failure fields use only
the package enums; confirmed_effect requires recovery=stop, unknown is absent.
Core validates the exact private transcript and current one-use release seal
before reconstructing this array; provider validation repeats its public shape.

`response_kind=assistant` requires only assistant_text and stop_reason;
`tool_proposal` requires only proposal; `malformed_proposal` requires only
malformed_reason, beyond schema_version/response_kind. Empty assistant text is
allowed only with stop_reason=max_output_tokens or provider_stopped. Native
zero/mixed/multiple alternatives map to the fixed malformed reason. Invalid
provider-contract envelopes are provider failures, not partial proposals.

A catalog success has exactly catalog_canonical_json, observed_catalog_digest,
and tool_count beyond schema_version/status. The inner JSON is the complete
accepted remote-definition array above, maximum 128 entries; its length and
digest must match. Failure has only failure_code. Rejected-schema counts remain
host operation metadata. Invocation success requires remote_response_received
and at least one result_text/result_canonical_json; result_schema_digest appears
only with structured JSON and must match an independently sealed result schema.
A schema-less structured remote result omits that optional digest and remains
bounded untrusted canonical data. Failure requires failure_code and forbids all
result fields. Post-dispatch failure under unclassified_remote is unknown,
even with correlated error evidence; no failure frame or retry is released.

## Frozen scope-free saved binding records

The saved record is `agent.tool.binding.v1`, with `schema_version=1`.
Its digest is H(`agent.tool.binding.v1`, the entire closed record). The
binding-set root remains H(`agent.tool.binding_set.v1`, the ordered records).
These are data records, not capability packages or grants. The exact fields
are:

```text
schema_id
schema_version
binding_id
ordinal
source_class
source_id
projection_id | null
remote_tool_id | null
remote_source_binding_digest | null
remote_client_binding_digest | null
provider_id
provider_plugin_id
capability_name
contract_steward_plugin_id
contract_id
contract_digest
activated_manifest_digest
runtime_artifact_revision
steward_activated_manifest_digest | null
steward_runtime_artifact_revision | null
public_name
public_description
arguments_schema_digest
arguments_schema_canonical_json
definition_digest
result_schema_digest | null
result_schema_canonical_json | null
request_projection_digest | null
response_projection_digest | null
agent_tool_contract_policy_digest | null
agent_tool_policy_digest
effective_policy
authentication_class
connection_binding_digest | null
client_registration_selection_digest | null
authorization_binding_digest | null
protected_resource_digest | null
oauth_resource_indicator_digest | null
resource_endpoint_binding_digest | null
oauth_protected_resource_compatibility_digest | null
oauth_protected_resource_network_policy_digest | null
bearer_response_guard_digest | null
recipient_confidentiality_acceptance_digest | null
remote_endpoint_projection_digest | null
endpoint_digest | null
observed_catalog_digest | null
observed_catalog_revision | null
observed_remote_definition_digest | null
model_tool_compatibility_digest
model_options_observation_digest
tool_options_snapshot_id
remote_client_options_snapshot_id | null
```

`binding_id` and option-snapshot ids are canonical host-issued UUIDs. Ordinals
are contiguous integers from one through the selected set's length, at most
32; booleans are not integers. Binding ids and exact source/tool selections
are unique in a set. Every member commits the same aggregate tool-options
snapshot and exact model compatibility/observation. The empty set is valid.
The bounded saved record is at most 65,536 canonical UTF-8 bytes, and its set
at most 2,097,152 bytes under the existing 4,096-node bound. Definition material
retains its independent, stricter aggregate disclosure bound.

The public definition is reconstructed from the ordinal's host alias and the
five stored definition fields; its digest must validate. A remote binding also
validates the distinct observed remote definition against its stored name,
description and schema. A typed record contains its exact projected result
schema and digest; the two result-schema fields are jointly null or present
for the remote lane, and the initial schema-less catalog lane leaves them null.
`effective_policy` is exactly the nine previously frozen policy-class fields
plus `risk_floor`, after the closed policy intersection. It supplies no new
policy authority.

The projection, both projection digests, contract-policy digest, and steward
release coordinates are non-null exactly for typed tools. Remote source/client,
endpoint projection/endpoint, observed catalog revision/digest, observed remote
definition, remote-client snapshot, and remote tool id are non-null exactly for
MCP. Catalog revision is the positive canonical event sequence of the exact
`kernel.agent_tool.catalog.observed` fact. It is not the catalog operation's
state-machine revision, an in-memory counter, or a provider-supplied version.
It remains the original selection lineage when a later equivalent observation
supplies readiness; neither that revision nor any saved binding bytes are rewritten.
The remote invoke package remains
the exact Core-tools coordinate; neither the catalog package nor a substitute
provider package can occupy it. Typed steward release coordinates identify the
independent activation that admitted the projections and contract policy; the
inert Core-tools MCP steward has no invented runtime activation.

`authentication_class` is exactly `none | static_bearer | oauth_bearer` and
reflects the independently admitted source or typed compatibility path. Typed
static-bearer selections are ineligible. Every MCP selection and every OAuth
selection has a connection binding; a secretless typed selection may have a
connection binding. All OAuth, typed-only OAuth, and bearer fields use the
same exact presence matrix as the Agent-use scope above. No credential,
authority scope, grant, Run, worker, proposal, request commitment, approval,
delegation allowance, budget, or invocation/release seal is a saved field.
Options/preparation/currentness services must independently validate every
parent; successfully parsing this record proves only its closed structure.

The model scopes' `definition_disclosure_class` and `result_disclosure_class`
are the fixed literals `untrusted_tool_definitions` and
`untrusted_tool_results`, respectively. The corresponding Agent-use flow
fields use the same literals. `arguments_to_tool_class` is the exact admitted
tool `data_egress_floor`; MCP fixes it to `external_provider`. These labels
classify the governed flows and never change the provider, recipient, scope
root, or grant. In the v3 context scope, `canonical_scope` is the complete
validated model-tools scope object, with its separately checked scope digest.

## Frozen typed projection records

Both inert projection records have exactly `schema_id`, `schema_version=1`,
`contract_steward_plugin_id`, `capability_name`, `contract_id`,
`contract_digest`, and `mapping=closed_top_level_identity`, plus their fields
below. Core validates them against the exact ADR-117 package; a matching digest
does not establish activation or grant authority.

- `agent.tool.request_projection.v1` adds `request_schema_digest`,
  `arguments_schema_digest`, `request_schema_version`, `request_fields`, and
  `model_authorable_fields`. The two field arrays are unique scalar-sorted
  names; `request_fields` is the complete package request property set and
  `model_authorable_fields` is exactly that set without `schema_version`.
  The required request version has an integer const. Removing only that field
  derives the argument schema; optional arguments retain omission. The
  steward's classification covers each field's entire nested value and cannot
  classify a host selector, credential, or authority as a business argument.
- `agent.tool.response_projection.v1` adds `response_schema_digest`,
  `result_schema_digest`, and nonempty unique scalar-sorted
  `model_disclosable_fields`. The selected complete top-level schemas derive
  one normalized closed result schema. Requiredness and omission are preserved.
  Core first validates the entire response package, then copies only the
  declared present fields. The steward's disclosure classification covers each
  entire nested value under the safety restrictions above.

Projection records contain no schemas copied from a provider, callable,
fallback, redaction expression, authority-scope template, or result body.
Registration derives their schema material from the exact steward package.

The registration input for `agent.tool.projection.v1` omits only
`agent_tool_policy_digest`; Core fills that field from the exact joined
provider policy after deriving the policy's activation and artifact revisions.
The published facet retains the exact field set above. Caller-supplied copies
of those three derived fields reject; a placeholder used for shape validation
never becomes published evidence.

`model.infer.tool_contract_compatibility.v1` has exactly `schema_id`,
`schema_version=1`, `provider_id`, `model_id`, `contract_steward_plugin_id`,
`contract_id`, and `contract_digest`. It names exactly one of the two new
Core-model packages and one literal model id. Core derives provider ownership
and release coordinates from its enclosing active contribution and verifies
the exact provider sidecar. No wildcard, general native-tool flag, or model-name
heuristic supplies compatibility.

## Frozen remote contribution records

The source facet has exactly `schema_id=agent.tool.remote_source.v1`,
`schema_version=1`, `source_id`, `public_name`, `connection_type_id`,
`connection_type_declaration_digest`, `endpoint_setting_field`,
`transport_class=streamable_http`, `authentication_class`,
`catalog_contract_id`, `catalog_contract_digest`, `invoke_contract_id`,
`invoke_contract_digest`, `authorization_profile_id`,
`authorization_profile_digest`, `registration_requirement_class`,
`client_registration_declaration_id`, and
`client_registration_declaration_digest`. The two packages are exactly the
Core-tools catalog and invoke v1 packages. The last five fields are null for
`none` and `static_bearer`; for `oauth_bearer` they name the exact profile and
same-release inert declaration, with
`registration_requirement_class=plugin_declaration`. These selectors do not
substitute for ADR-160's independent declaration and profile validation.
The fixed shape contains no URL, handler, gateway selector, credential, or
validated registration coordinate.

The client record has exactly `schema_id=agent.tool.remote_client.v1`,
`schema_version=1`, `client_id`, `catalog_provider_id`, `invoke_provider_id`,
`connection_type_ids`, `transport_class=streamable_http`, the same four exact
package fields as the source, `catalog_agent_tool_policy_digest`, and
`invoke_agent_tool_policy_digest`. Connection types are a nonempty unique
scalar-sorted array of at most 256 literal identifiers; no wildcard is valid.
Registration omits exactly the two policy digests. Core fills them from the
distinct provider policies after validating each actual handler, provider,
package sidecar, ownership, activated manifest, and runtime artifact. The
remote-client runtime binds the two already registered capability-specific
handlers by these exact provider ids; it exposes no third handler or generic
invoker. Duplicate client ids and duplicate source ids within a release reject
the whole contribution. The enclosing active contribution supplies ownership
and release coordinates; neither record invents them. Each record digest uses
its schema id and complete canonical payload under the existing tool-value
digest algorithm. Source payloads are bounded to 8192 canonical UTF-8 bytes;
client payloads to 65536 bytes. Public names are 1 through 128 UTF-8 bytes.

The normalized `agent.tool.remote_source.binding.v1` payload is closed to
`schema_id`, `schema_version=1`, `origin_class`, `source_id`,
`connection_type_id`, `connection_type_declaration_digest`, `transport_class`,
`authentication_class`, the five nullable OAuth fields of the source facet,
`endpoint_field_projection_digest`, `owner_plugin_id`,
`activated_manifest_digest`, `runtime_artifact_revision`, `source_facet_digest`,
`source_brane_id`, `source_revision`, `source_content_digest`, and
`source_relation_digest`. For `plugin_facet`, the four plugin fields are
nonnull and all four brane fields are null. For `custom_brane`, the inverse
holds; source id equals the source brane's UUID and revision is a positive
signed-64-bit integer. OAuth custom sources use `local_operator`, with null
declaration selectors; OAuth plugin sources retain `plugin_declaration` and
their exact declaration selectors. Non-OAuth sources have all five fields null.
The record contains no connection instance, endpoint value or chosen client.
Its digest is H under its schema id; it does not carry a self-referential digest
inside the payload. The endpoint-field projection digest is H under
`agent.tool.remote_endpoint_field_projection.v1` of the exact object
`{schema_version: 1, connection_type_id, connection_type_declaration_digest,
endpoint_setting_field}`. It commits the declared field, not its value.

The independent `agent.tool.remote_client.binding.v1` payload is closed to
`schema_id`, `schema_version=1`, `client_id`, `provider_plugin_id`,
`activated_manifest_digest`, `runtime_artifact_revision`, `client_facet_digest`,
`connection_type_id`, `transport_class`, the two provider ids, four package
fields and two policy digests from the client record. The selected connection
type must be a literal member of that record's supported set. Its digest is H
under its schema id. Both normalized payloads are bounded to 8192 canonical
UTF-8 bytes. Their constructors validate metadata only. Neither a constructor,
a matching digest nor an options snapshot authorizes a catalog read or invoke;
selection requires an explicit option from the same current host snapshot.
The host's remote connection revision is the sequence of that connection's
latest canonical lifecycle event, not its wall-clock update timestamp. An
active connection projection must match its current created/updated payload.
This metadata fence is sealed separately and does not change ADR-074's existing
connection-binding digest protocol. Options or prepared operations become stale
after a later connection lifecycle event even when timestamp and content agree.

## Frozen saved remote client selection

The explicit gateway choice uses `agent.tool.remote_client.selection.v1` and
the following closed record. Bindings are the complete validated normalized
metadata records above; no endpoint value, setting, secret reference, grant,
registration, credential, handler, or catalog definition is stored here.

```json
{
  "schema_id": "agent.tool.remote_client.selection.v1",
  "schema_version": 1,
  "selection_id": "UUID",
  "revision": 1,
  "state": "selected",
  "source_binding": {},
  "client_binding": {},
  "connection_id": "conn_ followed by 32 lowercase hex characters",
  "connection_revision": 1,
  "connection_event_id": "UUID",
  "connection_binding_digest": "sha256:...",
  "endpoint_projection_digest": "sha256:...",
  "remote_client_options_snapshot_id": "UUID",
  "option_id": "UUID"
}
```

The record is at most 32768 canonical UTF-8 bytes. `selection_id` is UUIDv5
with namespace the UUID encoded by the 32 hexadecimal characters after the
validated connection id's `conn_` prefix and name
`agent.tool.remote_client.selection.v1/` followed by the exact normalized
source id. This distinguishes the same plugin source on different connections.
Both normalized bindings have the same connection type and transport. Revision
and connection revision are positive signed-64-bit integers; the latter names
the exact earlier active connection lifecycle event, whose UUID is also stored.
The record digest is H under its schema id.

`selected` and `cleared` are the only states. The first explicit save creates
revision 1 with expected revision 0. Each subsequent save or clear advances the
exact predecessor by one; clear requires a selected predecessor and preserves
every field except state and revision. Save requires a fresh, exact option
from a live host snapshot and canonical connection/source/client revalidation
inside its transaction. Clear requires no live provider. Neither grants nor
discovers anything. Duplicate command keys are metadata inspection only and
cannot reapply a choice after it was cleared or replaced.

The first event creates the selection brane with this schema id. Its relation
`agent.tool.remote_client.selection.connection.v1` uses UUIDv5 with namespace
`selection_id` and that relation type as its name. It has schema version 1,
weight 1, and exactly position 1 role `selection` type `brane`, then position 2
role `connection` type `event`. The target is the selected connection lifecycle
event. Each save atomically replaces this relation under the save event; clear
retains the previous relation. Replay validates the closed lineage and exact
connection event and can rebuild these brane/relation projections without
creating a token or effect. Capture and discovery currentness require the same
selected record and revision, so clear/reselect cannot revive old custody even
when all normalized digests match. No normalized source/client schema or OAuth
registration-selection binding changes.

## Frozen v2 worker and session envelopes

`agent.run.sequential.binding.v2` retains the complete current native-tool
binding field set, with `schema_version=2`, the exact function-tool Agent and
model packages, the matching tool-aware model scope identity, and
`agent_worker_handler_facet_id=agent.run.worker_handler.sequential.v2`. It adds
exactly `function_tool_bindings` (the ordered scope-free binding records),
`function_tool_binding_set_digest`, and `model_tools_authority_scope` (the
canonical model scope object). The root and model scope are recomputed and
must match the separately recorded model provider, model id, scope identity
and digest. Scopes remain outside the scope-free root. The outer digest uses
`agent.run.sequential.binding_digest.v2`; v1 bytes and validation are unchanged.

The host-fixed runtime requirement uses `agent.run.sequential.runtime_requirement.v2`
and `schema_version=2`. It retains the current optional Memory/native-tool and
required computer roles, selects the exact tool-aware model package, and adds
these fixed values: `provider_context_schema_id=agent.run.sequential.provider_context.v2`,
`tool_leaf_consumer_requirement_schema_id=agent.run.tool_leaf_consumer_requirement.v1`,
`tool_leaf_consumer_mode=finite_run_bound`,
`function_tool_minimum_participants=1`, and `function_tool_maximum_participants=32`.
Its worker facet is `agent.run.worker_handler.sequential.v2` and its digest
protocol is `agent.run.sequential.runtime_requirement_digest.v2`. Parsing these
records does not publish a profile or authorize execution. The v2 worker
declaration additionally requires an explicit
`host_derived_tool_leaf_requirements=true`; v1 declarations omit that field.

The v2 semantic-start provider context retains the current native-tool context
fields and adds exactly `tool_definitions`, `tool_binding_set_digest`, and
`tool_definition_set_digest`. The bounded definition array and its root-derived
digest must match. Its schema identity is
`agent.run.sequential.provider_context.v2` with `schema_version=2`.
Its two new operation names are `tool_model_inference` and `tool_use`.
The first receives the retained exact `layout` and `generation` shapes plus
`transcript_ordinal` (null on the first model callback and exactly 1 thereafter).
The second has this closed request field set:

```json
{
  "agent.run.tool_use.request.v1": ["schema_id", "schema_version", "proposal_ordinal", "tool_ordinal", "arguments_canonical_json"],
  "agent.run.tool_use.response.v1": ["schema_id", "schema_version", "proposal_ordinal", "observation", "result_ordinal", "transcript_ordinal"]
}
```

These request/response versions are exactly 1. Proposal ordinals increase once
per proposal or rejection and tool ordinals select only the saved finite set;
both are bounded 1–32. A success publishes the next result ordinal; a failure
uses null. The transcript ordinal is always 1. Ordinals are inert selectors
inside the already Run/worker/session/launch-affine IPC envelope, never
reconstructed public handle objects or authority. The child maps them only to
its own identity-only handles; the host independently matches its own custody.

`agent.run.sequential.model_callback_result.v2` has `schema_version=2` and
exact common fields `schema_id`, `schema_version`, `response_kind`, and
`transcript_ordinal`. Its mutually exclusive remaining fields are:
`assistant` → `assistant_text`, `stop_reason`;
`tool_proposal` → `proposal_ordinal`, `tool_ordinal`, `model_call_id`,
`arguments_canonical_json`; `rejected` → `proposal_ordinal`, `observation`.
The arguments are already host-validated canonical JSON and are rechecked in
the child. No model output can directly select a provider or supply a handle.

The worker observation has the exact fields `schema_id`, `schema_version`,
`model_call_id`, `tool_alias`, `settlement`, `failure_kind`, `effect_certainty`,
`stage`, `recovery`, and `diagnostic_code`, using the known-settlement axes
defined above. Successful observations use null failure/diagnostic fields,
`stage=response`, and `recovery=engine_may_replan`; result material is represented
only by a separate identity-only handle. Failure observations translate through
closed mappings into the separately frozen untrusted model frame. Unknown
effect outcomes have no observation representation.

The public worker facade retains the existing independent callbacks and exposes
`tool_definitions`, `tool_definition_set_digest`,
`invoke_bound_tool_model_inference(layout, generation, transcript)`, and
`invoke_bound_tool(proposal, tool, arguments)`. Model callback results contain
exactly one assistant value, admitted proposal, or rejected observation plus
the current transcript handle. Invocation results contain the safe observation,
an optional result handle, and the current transcript handle. The old model
callback cannot execute through v2. A normal failed tool observation travels
in a successful IPC envelope; callback-integrity failures use the closed
`agent.run.sequential.callback_error.v2`, never a recoverable observation.

### Optional ordered-text composition (amended 2026-09-16)

The separate optional SDK extension
`branespace.plugin_api.runtime.agent_model_input_v1.AgentModelInputContextV1`
exposes keyword-only
`invoke_bound_composed_tool_model_inference(layout, generation, transcript=None)`.
The module exports only `AgentModelInputContextV1`; it provides no generic invoker.
It is available only to `agent.run.sequential.conversation_function_tools_trusted_host.v1`
and `agent.run.sequential.conversation_contextual_function_tools_trusted_host.v1`.
The Engine explicitly chooses this operation; Core never promotes a flat call.
Existing `AgentRunProviderContextV2`, flat callbacks, public Agent/model packages,
binding/provider-context identities and worker generation identities stay exact.
This is an additive optional SDK and semantic-operation extension, not a new
worker transport major or a provider/model routing mechanism.

The IPC operation is `tool_model_composed_inference`. Its closed payload fields
are exactly `layout`, `generation`, and `transcript_ordinal`, with the same
validation and transcript ordering as `tool_model_inference`. Both operations
share the existing model-call/proposal/result counters, pending-proposal gate,
transcript identity, callback result v2 and callback error v2. The composed
callback error role is exactly `tool_model_composed_inference`; the flat callback
keeps `tool_model_inference`. The IPC response retains the exact requested
operation and ordinal. It cannot create a second budget or continuation lane.
The same deferred result custody, final delivery window, revocation, deadlines
and uncertain-effect rules apply. A failed or uncertain composed call never
falls through to a flat invocation or replays the model request.

Core first resolves the complete original layout with unchanged exact handle
ownership, uniqueness, order and completed Memory Recall checks. For this
operation only, it materializes one text block whose text is the resolved text
values joined with exactly `"\n\n"`; it then appends the unchanged admitted
artifact blocks in their existing order. It does not strip, normalize, truncate,
drop or reorder text, nor re-seal Memory or base sources as transient handles.
The original typed layout remains the selection evidence. At most eight
artifacts plus the one text block fit the existing 16-block model contracts.
Tool definitions, tool exchange, generation, bound model identity and all
authority/currentness checks remain unchanged. Pre-Move validation and actual
dispatch use the same selected materialization.

This amendment introduces no new aggregate text cutoff or token-capacity
guarantee. Existing source, input, transport, artifact and transcript bounds
remain enforced. The plugin continues to own context selection and framing;
composition itself authorizes no context omission or automatic retry.
Contextual providers may observe a different number of text segments; no
universal provider-byte or model-behavior equivalence is promised.

The existing `kernel.agent.move.sequential_model_input_selection.recorded`
event receives a distinct payload version for composed calls. Its exact fields
are:

```json
{
  "schema_id": "agent.run.sequential.model_input_selection.v2",
  "schema_version": 2,
  "text_composition": "ordered_text.v1",
  "fields": [
    "schema_id", "schema_version", "invocation_id", "job_id", "run_id", "move_id",
    "agent_provider_id", "agent_provider_plugin_id", "execution_profile",
    "binding_digest", "authority_scope_digest", "memory_mode",
    "memory_recall_move_id", "layout_entries", "text_composition",
    "payload_persisted", "response_data_persisted"
  ]
}
```

The JSON above declares field names and fixed literals, not an event instance;
`fields` is not a payload field. All retained fields have their exact v1
validation. Original `layout_entries` remain ordered contiguous positions with
unique `kind`/`handle_ordinal` pairs. A Memory entry still requires this Run's
exact canonical completed Recall Move; disabled Memory forbids such entries.
Both persistence flags remain false. Only the two function-tool profiles admit
selection v2; its composition literal is mandatory and admits no other value.
The unchanged model intent links that exact event through
`model_input_selection_event_id`. Strict readback and terminal integrity verify
the version, mode and existing Run/Move/Recall identities before using the fact.
Flat calls keep exact selection v1; historical v1 facts are never upgraded or
interpreted as composed input. No raw text, artifact bytes or opaque handle is
persisted, and the selection supplies no new authority.

## Frozen function-tool turn and Run binding event

Only the two function-tool conversation profiles admit the content-free event
`kernel.conversation.turn.agent_run_bound`, version 1. It uses the existing
`kernel.conversation.runtime` source and the exact local operator actor. Its
closed payload has these fields:

```json
[
  "schema_version",
  "turn_id",
  "conversation_id",
  "accepted_event_id",
  "previous_revision",
  "generation_id",
  "host_generation_id",
  "execution_profile",
  "preset_id",
  "preset_revision",
  "agent_run_invocation_id",
  "job_id",
  "run_id",
  "agent_binding_digest",
  "initial_challenge_id",
  "plan_commitment"
]
```

The version is exactly integer 1; `previous_revision` is a positive integer
strictly below the signed 64-bit maximum so the next revision is representable.
Turn, conversation, accepted-event, generation, host-generation, invocation,
Job, Run, and initial-challenge ids are canonical correlation UUIDs. The preset
identity/revision use their existing exact grammar. `agent_binding_digest` is
the exact binding-v2 SHA-256 digest and `plan_commitment` is the approved initial
plan's existing HMAC-SHA-256 commitment. The event payload is bounded to 8,192
canonical JSON bytes. It contains no request text, arguments, result, token,
credential, memory, or provider prose.

The writer requires an existing canonical running turn with no earlier Run
binding, its exact accepted-event and process-generation claim, the approved
request's turn selectors, current saved Profile revision and selected Agent
and model coordinates. A cancellation-requested, terminal, absent, foreign,
or already-bound turn cannot create a new Run through this path. The dispatch
generation and mounted runtime host generation remain distinct commitments;
neither is inferred from the other.

Under the initial-consumption transaction's existing lifecycle write lock,
Core creates Job/Run/delegation, consumes the exact initial approval, appends
this event, and updates the existing turn projection by revision CAS. The
projection retains its running state and records the invocation, Job, Run,
event id/sequence and next revision, with no Move or terminal-output fields.
Failure rolls back the whole transaction. Strict consumed/session and binding
readback precede any worker launch; uncertain readback never grants retry or
launch authority. This is not a separately callable binding or reassignment
command.

Readers validate this event's single exact association against canonical
turn/Job/Run facts and the consumed challenge. A bound running turn can be
inspected with zero Moves; an active Run may subsequently accumulate Moves
without revising this association. Terminal publication may add the existing
Move-bearing execution relation. Restart or turn-only uncertainty retains the
bound Job/Run and never fabricates a settlement, output, or completed Run.
Older profiles, turn events, and execution-relation participant shapes remain
unchanged. No additional durable table, turn identity, or lifecycle state is
introduced.

## Frozen initial function-tool consent variant

The existing sequential initial-challenge ceremony admits the exact variants
below. Each uses `schema_version=1`; no existing schema tag accepts their added
fields. Packet, displayed plan, result and decision tags must agree, and a
legacy packet cannot authorize a function-tool binding. The durable record
remains `agent.run.supervised_challenge.sequential_trusted_host.v1`, with the
existing prepared/approved/consumed/expired/invalidated state machine and the
exact two function-tool profile/request pairs. There is no new durable consent
object or generic invocation route.

The closed field inventories are:

```json
{
  "agent.run.prepare_request.sequential_function_tools_trusted_host.v1": [
    "agent_provider_id",
    "computer_allowance",
    "computer_cwd",
    "computer_predicates",
    "delegation_lifetime_seconds",
    "function_tool_binding_set_digest",
    "image_generation_model_id",
    "image_generation_provider_id",
    "image_generation_provider_plugin_id",
    "memory_mode",
    "memory_observe_provider_id",
    "memory_recall_provider_id",
    "memory_scope_id",
    "model_id",
    "model_provider_id",
    "presenter_session_id",
    "request",
    "resource_reference",
    "saved_profile_id",
    "saved_profile_revision",
    "schema_id",
    "schema_version",
    "web_search_model_id",
    "web_search_provider_id",
    "web_search_provider_plugin_id"
  ],
  "agent.run.plan.sequential_function_tools_trusted_host.v1": [
    "actor_id",
    "agent_binding_digest",
    "agent_provider_id",
    "agent_provider_plugin_id",
    "agent_runtime_artifact_revision",
    "agent_worker_containment",
    "agent_worker_trust_class",
    "approval_method",
    "authority_scope",
    "challenge_expires_at",
    "challenge_id",
    "command_name",
    "command_origin",
    "computer_allowance",
    "computer_binding_digest",
    "computer_cwd",
    "computer_output_flow_id",
    "computer_predicates",
    "concurrency",
    "delegation_lifetime_seconds",
    "execution_profile",
    "function_tool_binding_set_digest",
    "function_tool_bindings",
    "function_tool_warning_id",
    "host_generation_id",
    "invocation_id",
    "issued_at",
    "limits_digest",
    "memory_mode",
    "memory_observe_provider_id",
    "memory_plugin_id",
    "memory_recall_provider_id",
    "memory_scope_id",
    "model_data_egress_class",
    "model_id",
    "model_provider_class",
    "model_provider_id",
    "model_provider_plugin_id",
    "policy_digest",
    "presenter_id",
    "presenter_nonce",
    "presenter_session_id",
    "principal_class",
    "request",
    "request_schema_id",
    "resource_descriptor_digest",
    "resource_reference",
    "saved_profile_id",
    "saved_profile_revision",
    "schema_id",
    "schema_version",
    "warning_id"
  ],
  "agent.run.challenge_packet.sequential_function_tools_trusted_host.v1": [
    "challenge_id",
    "challenge_token",
    "prepare_request",
    "safe_computer_resource_descriptor",
    "schema_id",
    "schema_version"
  ],
  "agent.run.prepare_result.sequential_function_tools_trusted_host.v1": [
    "challenge_packet",
    "fingerprint",
    "plan",
    "plan_commitment",
    "schema_id",
    "schema_version"
  ],
  "agent.run.approval_decision.sequential_function_tools_trusted_host.v1": [
    "challenge_packet",
    "decision",
    "presenter_proof",
    "schema_id",
    "schema_version"
  ]
}
```

The saved profile id and revision must equal the actual conversation-turn
request metadata; the selected Agent identity must agree as well. The full,
ordered `function_tool_bindings` array revalidates as `agent.tool.binding.v1`
records and its `agent.tool.binding_set.v1` digest must equal
`function_tool_binding_set_digest` in both packet and plan. At live composition,
the complete array, digest, execution profile and `agent_binding_digest` must
match the exact current `agent.run.sequential.binding.v2`. Computer identity,
policy, limits, presenter, output flow and predicates retain their existing
exact correlation checks. Client labels never replace these evidence joins.

The exact transient variant carries disabled Memory or the existing correlated
same-plugin, same-scope Recall/Observe pair and complete optional native image/Web
selections. Its closed fields and packet/plan correlation stay exact. Before Run
consumption, bound Memory requires the existing active-generation pin, admitted
pair, exact scoped grants and challenge-affine initial owner; runtime transfer,
Recall handles and post-terminal Observe retain ADR-121/ADR-123 custody and facts.
Native roles retain their independent exact bindings, grants and effect owners.
These are retained-role selections, not function-tool grants. The original variant
permits only `per_operation` function-tool selections. It grants no
`agent.run.tool_delegation_allowance.v1`. A typed `run_delegated` selection is
rejected unless a separately closed initial variant displays and seals the
complete materialized request set described above. Neither contextual profile
carries inline attachment bytes in these packets; contextual artifact custody
retains the existing separate host boundary. No unsupported role is silently
dropped or converted to another profile.

#### Web initiation without additional effect delegation (amended 2026-09-14)

The 2026-09-14 no-additional-effect initiation amendment applies ADR-147's
existing ordinary-conversation rule only to an explicitly requested, already
accepted Core-owned trusted Shell Send. Direct CLI/HTTP initial endpoints retain
their explicit ceremony. The internal host path requires all of these facts:

- the exact original `sequential_function_tools_trusted_host.v1` initial variant
  for one of this ADR's two current conversation execution profiles;
- a nonempty computer predicate set whose every `approval_requirement` is
  `per_operation`, and every selected function-tool binding's
  `operation_approval_class=per_operation`; an empty tool set is valid;
- no `function_tool_delegations` or `response_construction` field in either
  request or plan, including an explicitly empty construction selection; the
  delegated, constructed and delegated-constructed initial variants are excluded;
- the exact accepted turn, selected Profile revision, complete current binding,
  request/history/artifact custody, active presenter session and all required
  grants, catalog readiness and private launch custody.

Bound Memory and native image/Web selections remain eligible in the original
variant under their unchanged contracts, grants, active-generation/admitted-pair
custody, callbacks and Move/failure rules. No role may be omitted to become
eligible. Constructed variants still require their separate initial display and
approval; finite typed-read request sets still require their explicit allowance.

Only the existing internal implicit outer-approval transaction may revalidate
that exact accepted turn/current composition and compare-and-swap the fresh
original prepared challenge. This creates no remembered consent or fabricated
new human proof. The private initial owner retains its owning thread, active
runtime/presenter, complete plan, private token/nonce, full currentness checks
and both challenge/catalog deadlines before the transition and normal
consumption. The unchanged one-use prepared/approved/consumed lifecycle,
plan HMAC, atomic Job/Run/turn binding, strict readback and worker-launch order
remain. Ambiguity is not retried; no old or expired custody is reconstructed,
replaced or renewed inside the attempt.

This transition grants no additional effect authority. Every computer and typed
tool operation retains its prescribed exact decision. MCP requires its exact
operation consent or independently active explicitly remembered tool/connection
consent. Ordinary grants never imply argument consent. Catalog freshness alone
neither renews nor invalidates remembered consent. Page reads, discovery,
settings writes, prior approval and elapsed time never initiate a new Run.

The additive `sequential_function_tools_delegated_trusted_host.v1` initial
variant (clarified 2026-09-09) uses the same five `agent.run.*` schema prefixes
as the original variant. Its prepare request adds `function_tool_delegations`;
its plan adds that field and `function_tool_delegation_deadline`. Each request
entry contains exactly `binding_id`, `maximum_call_count`, and `requests`.
Each plan entry additionally contains the host-derived `destination`. Requests
are complete materialized typed request objects, including the fixed schema
version. The current exact projection must reproduce each object without
coercion. Entries follow saved binding order and cover every `run_delegated`
binding exactly once, with no other binding. Both total requests and total
maximum calls are at most 32, positive per entry; request commitments are unique
within each entry. All existing packet, plan, presenter, currentness and HMAC
joins apply. The fixed UTC deadline is after issuance and no later than issuance
plus the displayed delegation lifetime. The presenter displays every request,
destination, effect/egress class, maximum count and deadline before consumption.
Neither an empty set, missing entry, stale projection nor unapproved packet can
start this variant. Original variants and their bytes remain unchanged.

The consumed initial challenge authorizes only the exact resulting
`agent.run.tool_delegation_allowance.v1` records. Their request commitments use
the saved binding's existing request protocol. Each rendered-request digest is
`H("agent.run.tool_delegation_request_rendering.v1", {binding_digest,
destination, request})`, where the exact full request and destination occur in
the authenticated displayed plan. Canonical allowance publication records the
exact consumed challenge, plan commitment, Run and binding; replay grants no
live custody. Each matching proposal derives a distinct closed
`agent.run.tool_delegated_operation_approval.v1` record, retaining ordinary
operation coordinates plus `delegation_allowance_id` and `delegation_allowance_digest`. Its
`approved` state records derivation from initial consent, not another human
decision. Reservation consumes that record atomically with the allowance count,
Run budget, Move and existing invocation intent, whose `allowance_digest` is
non-null. No proposal may substitute a request, exceed the count, extend the
deadline, or reuse this authority in another Run. Missing or exhausted allowance
disables the tool before its Move; it never falls back to a new blanket grant.

#### Request-limited Web Shell approval (2026-11-25)

The trusted local Web Shell may sign an explicit `request` scope on a reviewed
MCP or SDK execution-context tool using the remembered decision proof. A
request consent records its private conversation and approved source operation.
Each derived operation must have the same Job, Run, worker generation, presenter,
binding, tool identity and model recipient. As for standing tool consent, the
review explains that subsequent arguments may differ and can perform any
action the tool permits. Each operation binds its own canonical arguments.
Only the original Run owner
holds the lookup for request receipts after acknowledged decision readback.
The request receipt records its `source_profile_id`. Only standing approvals
have a `profile_id` for the Profile permissions index. Request receipts remain
inspectable through their source Run.
A new turn, Run or presenter does not acquire a prior request's consent.

The additional signed `request_connection` choice covers only the selected MCP
bindings enumerated in the original host rendering. It identifies each name,
effect and the connection. The receipt commits each binding, tool identity and
its Agent and leaf authority. A derived call must match one member, the original
live request and connection authority. New selections and changed authorization
require a fresh choice. Existing `request` signatures retain their single-tool scope.

#### Explicit remembered MCP consent (amended 2026-09-09)

The owner-approved choices are **Allow once**, **Always allow for this conversation**,
and **Remember for this Profile**. The default remains once. Broader choices
permit future, still validated model-authored arguments only for the exact MCP
tool and connection, subject to ordinary Run bounds, grants, active presenter,
currentness, dispatch fences and settlement rules. These MCP variants do not apply
to typed tools, OAuth ceremonies, other tools, other connections or other Profiles.
Conversation consent also commits the selected Profile; Profile consent may
apply in other conversations using that Profile. No server annotation selects
or broadens consent. Revocation prevents subsequent admission and preserves
earlier effect evidence. There is no automatic replay or automatic regrant.

The closed `agent.tool.remembered_approval.v1` record contains exactly
`schema_id`, `schema_version` (integer 1), `consent_id` (UUID), `revision`,
`state`, `scope`, `profile_id`, `conversation_id`, `tool_identity_digest`,
`tool_name`, `source_id`, `source_approval`, `issued_at`, and `updated_at`.
`scope` is `conversation | profile`; `conversation_id` is a UUID for the former
and null for the latter. Profile identities retain `preset_` plus 32 hex digits.
Tool/source labels are bounded nonempty text, at most 1024 UTF-8 bytes each.
The record is at most 16384 canonical bytes. Its only states are active/revision
1 and revoked/revision 2. Revocation changes only state, revision and updated
time. Its UUID is never reactivated. Both times are fixed UTC seconds; issuance
equals the source approval transition time and precedes its operation deadline.
The source is the exact ordinary approved `agent.run.tool_operation_approval.v1`
snapshot, including the actual Web proof digest or controlling-terminal origin.
It retains no raw arguments, credential material or signing key.

The subject brane has that record's schema identity. Canonical
`kernel.agent_tool.remembered_approval.transitioned` events, source
`kernel.agent_tools`, contain exactly integer `schema_version=1`, `consent_id`,
`record_digest=H(record.schema_id, record)`, and `record`. First publication
commits atomically with the source operation's verified approved transition.
Readback joins that canonical source transition and the subject's first event.
A lost acknowledgement grants no in-memory authority. Listing and withdrawal
need no live tool preparation. Withdrawal is an exact local command for the
consent id, Profile and observed revision; repeating it acknowledges revocation
of that same immutable identity without affecting a later consent.

The tool identity is `H("agent.tool.remembered_identity.v1", {tool, model,
model_scope_schema_id, agent})`. `tool` is the full saved binding except
`binding_id`, `ordinal`, `observed_catalog_digest`, `observed_catalog_revision`,
`remote_client_options_snapshot_id`, `tool_options_snapshot_id`, and
`model_options_observation_digest`. `model` contains exactly the current model
scope's `provider`, `model`, `data_egress`, and `connection`. `agent` contains
`execution_profile`, `agent_provider_id`, `agent_provider_plugin_id`, and
`agent_runtime_artifact_revision`. Freshness-only observations grant no consent
and cannot change its recipient. Every retained identity coordinate must still
match. A fresh catalog is required even when remembered consent applies.

Web broader choices use the additive closed
`agent.run.web_shell_tool_operation_presenter_proof.v2`: the v1 fields with
integer `schema_version=1` and exactly one added `remember_scope` equal to
`conversation | profile`; `decision` must be `approve`. Its MAC preimage uses
its own schema id plus NUL and canonical unsigned fields. The proof digest uses
that schema id plus `.digest`. The complete host rendering identifies the
conversation/Profile and explains future-argument consent. The usual Origin,
session, rendering, request, nonce, deadline and MAC joins remain mandatory.
CLI uses one of four exact visible terminal phrases: `APPROVE TOOL <digest>`,
`CONVERSATION TOOL <digest>`, `PROFILE TOOL <digest>`, or `DENY TOOL <digest>`.
It has no noninteractive switch for creating remembered consent.

Subsequent calls derive `agent.run.tool_remembered_operation_approval.v1`,
containing the ordinary operation fields plus `remembered_approval_id`,
`remembered_approval_revision` (integer 1), and `remembered_approval_digest`.
Its initial state is approved/revision 2, followed only by consumed, expired or
invalidated/revision 3. It requires source class `remote_mcp` and null
`presenter_decision_proof_digest`: the remembered record is the consent basis,
not a fabricated new human decision. Canonical historical reads join the
record's approved revision even after revocation. Creation and atomic invocation
reservation additionally require its current active revision and the host's
exact conversation/Profile/tool identity. Existing operation durations, Run
budgets, Move/intent/seal atomicity, and conservative outcome handling apply.

#### Explicit remembered typed-tool consent (amended 2026-09-28)

The owner's request for **Always allow for this conversation** extends the
remembered mechanism to SDK execution-context typed tools. Eligibility requires
a validated saved binding v2, `source_class=typed_capability`,
`authentication_class=none`, and an exact validated
`agent.tool.execution.authority_scope.v1` leaf. The host advertises only
`conversation`; it never offers or accepts typed Profile-wide consent. Both the
selected Profile and conversation remain exact. Other typed tools, native
computer operations, OAuth ceremonies and remote-channel presenters remain
ineligible. The default remains **Allow once**, with no automatic selection.

The additive `agent.tool.typed_remembered_approval.v1` record has exactly the
fields, size limit, timestamp, source-approval and two-revision lifecycle rules
of the MCP record above, with integer `schema_version=1`. Its `scope` must be
`conversation` and its `conversation_id` must be a UUID. Its ordinary approved
source snapshot must be `typed_capability`, use no connection authentication,
and commit the exact execution authority leaf. These requirements do not widen
the existing MCP record validator or reinterpret any historical bytes.
The subject brane uses this typed schema id; the existing canonical transition
event, source, atomic publication and readback joins remain unchanged.

The typed identity is `H("agent.tool.typed_remembered_identity.v1", {tool, model,
model_scope_schema_id, agent})`, using exactly the projections and observation
exclusions above. The retained v2 binding includes the execution context, host
service fingerprints, plugin release, descriptor and policy authority. Every
retained coordinate must match current authority. Changing arguments alone is
permitted; changing the tool, service authority, provider, model recipient,
Agent, Profile or conversation cannot reuse consent outside its exact scope.

The trusted host rendering identifies the tool, destination, Profile and
conversation and explains that future validated arguments may include updates
or deletions the tool permits. A Web choice uses the existing authenticated
presenter proof v2 with `remember_scope=conversation`; CLI offers the existing
`CONVERSATION TOOL <digest>` phrase only when that scope is advertised. The host
rejects an unsupported scope before recording approval. No proof, bearer,
plugin hint or ordinary grant selects remembered consent automatically.

Subsequent calls derive `agent.run.typed_tool_remembered_operation_approval.v1`
with exactly the MCP derived-record fields, integer `schema_version=1`,
approved/revision 2 then consumed, expired or invalidated/revision 3, and null
`presenter_decision_proof_digest`. It requires a typed source, no connection
authentication and the exact execution authority leaf. Only the matching typed
consent variant may authorize it; the existing MCP derived variant still
requires the MCP consent variant. Historical joins preserve the original
active revision even after revocation. Current active consent and exact
identity are checked again at creation and atomic invocation reservation.

The same inspect/revoke operations cover both variants; typed inspection has
null `connection_binding_digest`. All grants, risk classification, argument
validation, host-service authority, Run bounds, deadlines, presenters and
per-call Move/intent/seal journals remain mandatory. Remembered consent does
not bypass plugin-defined review or authorize an automatic retry. Revocation
prevents subsequent admission, preserves prior evidence and never turns an
uncertain effect into success, failure or replay authority.

The plan envelope contains exactly `canonical_json_protocol`, `digest_protocol`
and `plan`. Its canonical JSON protocol remains `branespace.canonical_json.v1`;
the digest protocol is
`agent.run.plan_commitment.function_tools.hmac_sha256.v1`. The commitment uses
the existing raw 32-byte challenge token as the HMAC-SHA-256 key over the entire
canonical envelope, including the saved revision and full tool inventory. The
wire value remains `hmac-sha256:` plus lowercase hex, and the fingerprint and
controlling-terminal `run <fingerprint>` phrase retain the existing rules.

Existing limits remain exact: the challenge expires 300 seconds after issue;
prepare requests are at most 2,000,000 canonical bytes, packets and displayed
plan envelopes 2,097,152 bytes, and prepare results and initial decisions
4,194,304 bytes. The request itself remains bounded by 1,048,576 bytes.
`function_tool_warning_id` is
`agent.run.warning.function_tools_trusted_host.v1`; trusted rendering explains
definition/result disclosure to the selected model, separate exact operation
approval, unclassified MCP effects, and the absence of function-tool Run
delegation. All scalar data is escaped by the existing trusted renderer; the
token is not displayed. Durable challenge metadata contains neither raw request
content nor tool definitions, credentials, the token or a presenter key.

Approval and consumption remain one-use. Only the original accepted Shell-turn
variant may use the closed no-additional-effect initiation above; all other
initial variants and direct initial endpoints retain their exact ceremony.
Denial, expiry, stale composition or lost presenter creates no Run and dispatches
nothing. Command credentials grant or remember no effect consent. This contract
does not make an unjoined transport, retained role or callback eligible.

## Frozen Run approval and consumer records

The following field inventories close the metadata records described above.
The slash-qualified entries describe nested objects, not new schema identities.
All three top-level records carry their exact schema id and integer version 1.
Parsing or constructing one supplies no grant, presenter proof, or dispatch
permission. Only the dedicated host path can join them to current authority.

```json
{
  "agent.run.tool_leaf_consumer_requirement.v1": [
    "agent_activated_manifest_digest",
    "agent_plugin_version",
    "agent_provider_id",
    "agent_provider_plugin_id",
    "agent_runtime_artifact_revision",
    "agent_worker_facet_digest",
    "capability_name",
    "contract_digest",
    "contract_id",
    "contract_steward_plugin_id",
    "execution_profile",
    "job_id",
    "run_id",
    "saved_profile_tool_binding_digest",
    "saved_profile_tool_binding_set_digest",
    "schema_id",
    "schema_version",
    "source_class",
    "worker_generation"
  ],
  "agent.run.tool_operation_approval.v1": [
    "agent_use_scope_digest",
    "approval_id",
    "authentication_class",
    "authorization_binding_digest",
    "bearer_response_guard_digest",
    "call_ordinal",
    "canonical_request_digest",
    "challenge_id",
    "client_registration_selection_digest",
    "connection_binding_digest",
    "data_egress_class",
    "deadline",
    "destination_model",
    "effect_class",
    "endpoint_digest",
    "execution_profile",
    "issued_at",
    "job_id",
    "leaf_consumer_requirement_digest",
    "leaf_scope_digest",
    "leaf_scope_schema_id",
    "nonce",
    "oauth_protected_resource_compatibility_digest",
    "oauth_protected_resource_network_policy_digest",
    "oauth_resource_indicator_digest",
    "presenter_decision_proof_digest",
    "presenter_origin",
    "presenter_session_id",
    "proposal_id",
    "protected_resource_digest",
    "provider",
    "recipient_confidentiality_acceptance_digest",
    "resource_endpoint_binding_digest",
    "result_disclosure_class",
    "revision",
    "run_id",
    "saved_profile_tool_binding_digest",
    "saved_profile_tool_binding_set_digest",
    "schema_id",
    "schema_version",
    "source_class",
    "source_model_move_id",
    "state",
    "trusted_rendering_digest",
    "worker_generation"
  ],
  "agent.run.tool_operation_approval.v1/provider": [
    "activated_manifest_digest",
    "capability_name",
    "contract_digest",
    "contract_id",
    "contract_steward_plugin_id",
    "provider_id",
    "provider_plugin_id",
    "runtime_artifact_revision"
  ],
  "agent.run.tool_operation_approval.v1/destination_model": [
    "authority_scope_digest",
    "authority_scope_schema_id",
    "model_id",
    "provider_id",
    "provider_plugin_id"
  ],
  "agent.run.tool_delegation_allowance.v1": [
    "data_egress_class",
    "deadline",
    "destination_digest",
    "effect_class",
    "execution_profile",
    "issued_at",
    "maximum_call_count",
    "nonce",
    "presenter_decision_proof_digest",
    "presenter_origin",
    "presenter_session_id",
    "rendered_request_digests",
    "request_commitments",
    "saved_profile_tool_binding_digest",
    "saved_profile_tool_binding_set_digest",
    "schema_id",
    "schema_version"
  ]
}
```

Job, Run, worker-generation, approval, challenge, source-model-Move, proposal,
presenter-session, and nonce coordinates are canonical host-issued UUIDs.
The worker generation is the exact live worker instance, not a restart-stable
provider id. Release and worker-facet digests must match that instance's
activation. The leaf requirement contains no leaf provider selector, payload,
argument commitment, grant, operation approval, Move, or seal. A requirement
for another profile, caller, Run, worker, release, binding root, or exact leaf
package cannot substitute for the selected Run's requirement.

The approval's provider and destination-model objects have the exact nested
field sets above. Its complete record is bounded to 16,384 canonical UTF-8
bytes. Model scope identity is fixed by the execution profile. Source,
authentication, connection, OAuth and bearer commitments use the saved binding's
closed presence matrix; endpoint_digest is non-null for MCP and null for typed
selections, whose destination is already committed by their exact capability
and connection/resource bindings. Effect, egress, request, and model-recipient
commitments must join the separately derived saved binding, Agent-use scope,
leaf scope, consumer requirement, validated proposal and tool-aware model scope.
No approval operation constructs or widens any of those scopes or grants.

Prepared revision is 1, approved and denied revision is 2, and consumed revision
is 3. Expired/invalidated revision is 2 after prepared or 3 after approved.
Every Web decision carries its verified proof digest; revision 3 retains that
same digest after approval. A prepared or directly expired/invalidated Web
record has no decision proof. The verified controlling-terminal branch always
has a null Web-proof digest. Both branches bind the exact host-issued presenter
lifetime id. Parent changes require invalidation, not replacement of a pending
record's fields. A transition CAS preserves every commitment except the state,
revision, and the proof first recorded by the decision.

Times are UTC RFC 3339 seconds. An operation approval's deadline is strictly
later than issuance and at most 120 seconds after it. Decisions and consumption
require issuance <= now < deadline; explicit expiry requires now >= deadline.
Independent parent loss may invalidate earlier. The event records the exact
transition time. Expiry, invalidation, denial, and consumption are terminal.

A delegation allowance is bounded to 16,384 canonical UTF-8 bytes. It contains
one through 32 unique exact request commitments, with one trusted rendered-
request digest at each matching ordinal, and a maximum call count from one
through 32. Its destination_digest equals its saved-profile tool-binding digest,
which already commits the entire exact leaf destination. Admission additionally
requires that binding to be typed, effectively read-only and run_delegated, with
matching egress. No raw requests or renderings are persisted in this metadata
record. Its host presenter validates those transient materials before approval.
The separately sealed Run deadline and currentness checks bound its lifetime;
a matching request digest alone confers no allowance or leaf authority.

### Exact Web tool-operation decision proof

The closed proof object has exactly `schema_id`, `schema_version`,
`presenter_session_id`, `target_kind`, `approval_id`, `challenge_id`, `decision`,
`canonical_request_digest`, `trusted_rendering_digest`, `fingerprint`, `actor_id`,
`authority_scope`, `shell_origin`, `issued_at`, `expires_at`, `presenter_nonce`,
and `mac`. Its schema id is
`agent.run.web_shell_tool_operation_presenter_proof.v1`, version is integer 1,
target kind is `tool_operation`, and decision is `approve` or `deny`. The two
digests and approval/challenge/session identities equal the prepared approval's
commitments. Its UUID presenter nonce equals that approval's host-issued nonce.
The fingerprint is the first 16 lowercase hexadecimal digits of the trusted
rendering SHA-256 digest. The complete object is at most 16,384 canonical bytes.

MAC is HMAC-SHA-256 under the existing memory-only presenter session key, over
the ASCII schema id, one NUL byte, and the existing canonical JSON UTF-8 encoding
of the exact proof without `mac`. MAC text is `hmac-sha256:` plus 64 lowercase
hexadecimal digits. The persisted decision-proof digest is H using the proof
schema id plus `.digest` as domain and the complete authenticated proof as value.
The generic v1 presenter proof is not interchangeable with this proof.

Actor, authority and Origin match the active generation-bound presenter session.
Both session and prepared approval issuance precede proof issuance; issuance is
not in the future, and now precedes expiry, which cannot exceed either session
or approval expiry. Only a Web prepared record can receive this proof. Under
the session lock Core verifies the target and MAC, consumes the nonce, and
performs only the bounded prepared-to-approved/denied durable CAS and readback.
It never dispatches under the presenter lock. Nonce consumption survives a
callback exception, including an uncertain CAS outcome; no retry of that proof
is permitted. Session loss wipes keys and nonce custody. A session admits at
most 4,096 tool-operation decision nonces before renewal is required; it never
evicts a nonce from a live session, including on clock rollback.

### Exact invocation reservation and limits

`agent.run.tool_limits.v1` has exactly `schema_id`, integer `schema_version=1`,
`binding_set_digest`, `maximum_calls`, `maximum_argument_bytes`,
`maximum_result_bytes`, `per_tool`, `issued_at`, and `deadline`. `per_tool` follows
the complete saved binding order; each entry has exactly `binding_digest` and
the three maximum fields. Aggregate and per-tool ceilings are 32 calls,
2,097,152 argument bytes and 262,144 successful result bytes. Positive narrower
limits are permitted; each per-tool maximum cannot exceed its aggregate maximum.
Core seals this finite value before proposals. Every reservation in a Run
commits the same limits. Call and argument spend are permanent; successful result
spend counts admitted bytes. A new call's result limit fits both remaining result
budgets and never exceeds 65,536 bytes. No resumed worker reconstructs authority
from these records.

The per-operation reservation is the closed
`agent.run.tool_invocation.reservation.v1` object with exactly `schema_id`,
integer `schema_version=1`, `invocation_id`, `move_id`, `approved_record`, `limits`,
`argument_bytes`, `result_limit_bytes`, `issued_at`, `deadline`, `nonce`, and
`oauth_fences`. Its full approved record is the exact immutable revision-2
content-free record, enabling replay of the authority commitments; it is not
another approval. The record is bounded to 32,768 canonical bytes. Invocation,
Move and nonce are host-issued UUIDs. Canonical argument size is from 2 through
65,536 bytes. Deadline is after issuance, at most 60 seconds later and within
both approved and Run deadlines. OAuth fences have exactly `credential_revision`,
`access_token_release_seal_digest`, and `credential_use_fence_digest`; all are
null except for OAuth, which requires a positive signed-64-bit credential
revision and both exact digest commitments. They contain no credentials.

The reservation digest is H under its schema id. The invocation seal digest is
H under `agent.run.tool_invocation.operation_seal.v1` of the exact object
`{reservation, approved_record_digest, consumed_revision: 3,
dispatch_fence_revision: 1}`. Only the host's matching one-use identity object
can reach the dedicated dispatch fence; its digest or replayed record cannot
reconstruct it. Reserve, budget check, running Move, intent event, invocation
brane/causal relation, approved-to-consumed CAS, and seal creation share one
transaction. The seal is published to its host owner only after acknowledged
commit and exact readback. Any loss dispatches nothing and never retries.

The Move metadata schema `agent.run.tool_invocation.move_metadata.v1` contains
integer `schema_version=1`, `invocation_id`, `approval_id`,
`approval_record_digest`, `job_id`, `run_id`, `source_model_move_id`, `proposal_id`,
`call_ordinal`, `binding_digest`, `request_commitment_digest`, and both
`payload_persisted=false` and `response_data_persisted=false`, plus `schema_id`.
The proposal id is the host-admitted model-call correlation UUID. The tool Move
immediately follows its completed source model Move in a completed contiguous
prefix. Call ordinals are contiguous reservation ordinals. A causal relation
whose id equals the invocation id links, in order, the invocation brane, tool
Move, source model Move, Run, operation-approval brane, and reservation event,
using roles `invocation`, `tool_move`, `source_model_move`, `run`,
`operation_approval`, and `reservation_event`. Its type is
`agent.run.tool_invocation.causal.v1`; its source is the reservation event.

Dispatch moves event revision 1 to 2 exactly once. The fence digest is H under
`agent.run.tool_invocation.dispatch_fence.v1` of `{reservation_digest,
operation_seal_digest, fact}`, where fact is the complete closed dispatch event
payload before adding `dispatch_fence_digest`. Its host `dispatched_at` is within
the reserved deadline. `credential_use_fence_digest` equals the reserved OAuth
fence, or null. A known settlement advances the current revision by one and
records `result_bytes` and host `settled_at` in addition to its closed axes.
Failed settlement has zero result bytes. Every dispatched bearer response,
including a known typed failure, requires its exact response-admission digest;
pre-dispatch and non-bearer settlements have null. A pre-dispatch
settlement can only be failed/no-effect. A dispatched unclassified MCP failure
has no known settlement. A read-only policy cannot claim a confirmed effect.
The settlement event and completed Move atomically form the receipt projection;
no raw result is persisted. Unknown dispatch retains a running Move and no
settlement, and cannot be consumed or replayed again.

## Frozen static MCP recipient acceptance

### Exact Web recipient review

Static recipient acceptance uses its own closed Web proof, never a generic Run
or tool-operation decision. It authorizes only recipient acceptance and the
exact catalog grant; neither inspection nor signing dispatches a request.
Core issues at most sixteen live, process-owned reviews, each lasting at most
60 seconds and bounded by the source/client selection snapshot. There is no
automatic acceptance on inspection, restart, credential readiness or grant replay.

The host renders an ASCII JSON document (sorted keys, two-space indentation,
escaped non-ASCII characters) containing exactly `disclosure`, `source_id`,
`client_id`, `endpoint`, `connection_id`, `connection_revision`,
`source_binding_digest`, `client_binding_digest`, `connection_binding_digest`,
`endpoint_projection_digest`, `bearer_response_guard_digest`,
`network_policy_class`, `data_egress_class` and `catalog_risk_class`. Disclosure
states that the exact recipient receives the credential, must be trusted not to
reflect it, remains an untrusted source of content, and that fixed response
scans do not guarantee confidentiality. The rendering digest is
`H(agent.tool.static_mcp_recipient_rendering.v1, rendering_text)`. It precedes
the acceptance record digest; the fingerprint is its first sixteen hex digits.
An unchanged current accepted record may be reused. Any invalidation or binding,
connection-event, disclosure or guard-policy change requires a fresh revision.

The canonical request digest is
`H(agent.tool.static_mcp_recipient_request.v1, request)`, whose closed fields
are `authority_requirement_id`, `source_id`, `connection_id`,
`selection_revision`, `expected_grant_revision`, `acceptance_digest`, `grant`,
`issued_at`, and `expires_at`. Grant is the existing exact five-field scoped
grant tuple. Expected grant revision is null or its positive canonical event
sequence. Request timestamps are host-issued UTC seconds. This request follows
the acceptance digest, so the grant and signed proof have no circular preimage.

The public review has schema id `agent.tool.static_mcp_recipient_review.v1`,
integer version 1 and exactly `schema_id`, `schema_version`,
`authority_requirement_id`, `acceptance_digest`, `canonical_request_digest`,
`trusted_rendering_digest`, `fingerprint`, `issued_at`, `expires_at`, and
`rendering`. It contains neither a signing key nor credential material.

The proof has schema id `agent.tool.web_shell_static_mcp_recipient_proof.v1`,
integer version 1 and exactly `schema_id`, `schema_version`,
`presenter_session_id`, `host_generation_id`, `target_kind`,
`authority_requirement_id`, `decision`, `canonical_request_digest`,
`trusted_rendering_digest`, `fingerprint`, `actor_id`, `authority_scope`,
`shell_origin`, `issued_at`, `expires_at`, and `mac`. Target kind is exactly
`static_mcp_recipient`, decision is exactly `accept`, and the host-issued
requirement UUID is also the one-use nonce. The request and rendering digests
must equal the exact host review. The complete proof is at most 16,384 bytes.
MAC encoding, preimage and proof digest use the same HMAC/canonical-JSON rules
as the tool-operation proof above, with this distinct schema id as domain.

The private Shell signer requires the exact displayed review and active parent
presenter before and after signing; no raw key or general signer is exposed.
Host generation, actor, authority and Origin must match the active root session.
Both session and review issuance precede proof issuance; issuance is not in the
future and now precedes expiry, which cannot exceed either session or review
expiry. Under the root-session lock Core verifies the target/MAC and consumes
the requirement nonce before the bounded atomic grant/acceptance CAS and readback.
This shares the existing root session's 4,096 decision limit; no live nonce is
evicted or restored after callback failure. The callback performs no effect and
never reenters the presenter registry. Duplicate completed command inspection
may return metadata but never consumes another proof or repairs acceptance.
After an uncertain response, an explicit retry may resend only the exact retained
signed command and idempotency key while the original presenter remains active.
It never signs again, renews consent or
automatically retries. A changed selector, review or key requires fresh review.

### Record and event custody

The static-Bearer MCP catalog and invocation consumers share one current
`agent.tool.recipient_acceptance.static_mcp.v1` brane per exact source and
connection. This is the existing recipient-confidentiality acceptance, not a
new capability grant. Its closed record has exactly these fields:

```json
[
  "schema_id",
  "schema_version",
  "acceptance_id",
  "revision",
  "state",
  "source_id",
  "source_binding_digest",
  "client_binding_digest",
  "connection_id",
  "connection_revision",
  "connection_event_id",
  "connection_binding_digest",
  "endpoint_projection_digest",
  "bearer_response_guard_digest",
  "trusted_rendering_digest"
]
```

Schema id is exactly the identity above; schema version is integer 1. The
record is at most 4,096 canonical UTF-8 bytes, with no unknown fields. State
is exactly `accepted | invalidated`; revision and connection revision are
positive signed-64 integers. Source id is the normalized plugin-facet
identifier or canonical custom-source UUID. Connection id is the existing
ADR-074 `conn_` identity. Acceptance id is the canonical UUIDv5 using the
connection's 32-hex suffix as UUID namespace and
`agent.tool.recipient_acceptance.static_mcp.v1/` plus exact source id as name.
It remains stable across replacement and invalidation; it is never reused for
another source or connection. All digest fields use existing SHA-256 syntax.
Record digest uses `H(agent.tool.recipient_acceptance.static_mcp.v1, record)`.

The connection event UUID and revision identify the unique latest canonical
connection create/update snapshot, with its exact connection binding digest.
That digest already commits the declared `bearer_token` reference binding
under ADR-074; this record stores no reference, token derivative or secret
version. It does not invent an OAuth credential-use fence for static secrets.
Source, separately selected gateway, endpoint and guard policy must be freshly
revalidated by the host. Accepted metadata alone never makes them current.
The rendering digest commits the trusted recipient disclosure, including the
exact endpoint and the non-reflection limitation. Rendering bytes never enter
the acceptance event. The decision proof is downstream of the record digest,
so proof creation and catalog scope derivation have no circular preimage.

`kernel.agent_tool.recipient_acceptance.accepted` appends the full record and
record digest with the trusted-presenter origin (`cli_tty | web_shell`) and
verified presenter-decision-proof digest and exact `catalog_grant_event_id`.
For the controlling-terminal branch, the host renders the exact recipient
review and requires `ACCEPT RECIPIENT ` followed by its fingerprint. It checks
the original review expiry before and after the terminal decision and current
source, selection, grant and recipient evidence before the atomic write. The
private decision has schema `agent.tool.static_mcp_recipient_cli_decision.v1`
and exactly `schema_id`, `schema_version` (1), `presenter_origin` (`cli_tty`),
`decision` (`approve`), fresh UUID `nonce`, and the review's
`authority_requirement_id`, `acceptance_digest`, `canonical_request_digest`,
`trusted_rendering_digest`, `issued_at` and `expires_at`. Its decision digest
is H under that schema. Only the host can construct it after the actual terminal
decision; no CLI flag or application argument supplies an acceptance digest.
That causal UUID identifies the earlier canonical granted event whose closed
catalog authority commits this acceptance digest, source, gateway, connection
binding and guard. The host verifies the actual proof
and exact policy before the metadata store is called. A digest supplied by a
caller, raw Boolean, inspection, HTTP bearer, replay or provider response is
not proof. Acceptance and its exact catalog grant commit in one transaction;
neither can be published partially. The first event also creates the brane and
one `agent.tool.recipient_acceptance.connection.v1` relation from `acceptance`
(brane, ordinal 1) to `connection` (event, ordinal 2). Replacement moves that
relation to the exact newly admitted connection event in the same transaction.

`kernel.agent_tool.recipient_acceptance.invalidated` requires the exact current
accepted predecessor and its digest. Only state and revision change, and the
only diagnostic is `credential_reflection_blocked`. Its relation retains the
last accepted connection event. Already-invalidated exact replay changes
nothing; a stale predecessor cannot invalidate a later explicit acceptance.
Initial acceptance has revision 1/expected revision 0; every transition has
revision = expected + 1. A new explicit acceptance may follow either state,
but must revalidate the full binding, disclosure, proof and host policy. An
invalidated acceptance can never be made current by rereading its old record,
rewriting a projection, regranting an old scope, retrying a catalog operation,
or replaying an earlier successful command.

These events use the existing `kernel.agent_tools` source and bounded envelope.
Replay validates the whole predecessor chain and causal connection events;
projections are disposable and reconstruct only metadata, with no presenter,
grant, secret read, credential custody or live response admission. Every live
catalog/tool/definition/result readiness check conjunctively requires the
exact current accepted revision/digest and current binding. Invalidation is
atomic with the corresponding guarded rejection where a rejection fact exists;
an uncertain invocation gains no fabricated settlement. A repaired revision
changes dependent scope commitments, requiring explicit Profile rebind/regrant.
OAuth acceptance and its full fresh-generation repair remain governed by
ADR-160 and cannot use this static-only record or ceremony.

## Frozen durable event and CAS rules

Every event uses the existing substrate envelope and one closed metadata payload.
`schema_version=1`, positive `revision`, and its exact subject/causal brane id
are mandatory. No payload contains arguments, rendering, result, provider text,
URLs, secret references, or credential bytes. Digests are metadata only after
admission. Relations are created atomically with their owning first event;
canonical source is `kernel.agent_tools`. Current projection rows replay in
ledger order and never invent a missing predecessor. Transaction rollback
publishes neither a partial event nor a usable seal.

| Event | Subject and closed additional payload | Admission |
| --- | --- | --- |
| kernel.agent_tool.remote_source.created | source_brane_id, content, content_digest, connection_id, connection_created_event_id, source_binding_digest | revision=1, absent source, one source-to-connection relation |
| kernel.agent_tool.remote_source.updated | source_brane_id, expected_revision, content, content_digest, connection_id, connection_created_event_id, source_binding_digest | exact live predecessor; revision=expected+1; replace relation atomically if changed |
| kernel.agent_tool.remote_source.disabled | source_brane_id, expected_revision | exact live predecessor; revision=expected+1 |
| kernel.agent_tool.remote_source.deleted | source_brane_id, expected_revision | exact nondeleted predecessor; revision=expected+1; terminal logical deletion |
| kernel.agent_tool.remote_client.selected | selection_id, expected_revision, record, record_digest | exact null-or-current predecessor; closed selected record; atomic selection brane and connection-event relation |
| kernel.agent_tool.remote_client.cleared | selection_id, expected_revision, record, record_digest | exact selected predecessor; only state/revision change; no provider or effect authority |
| kernel.agent_tool.catalog.reserved | operation_id, source_binding_digest, client_binding_digest, record, record_digest | revision=1; absent operation; exact current catalog grant and connection; atomic operation brane and causal relation |
| kernel.agent_tool.catalog.dispatch_started | operation_id, source_binding_digest, client_binding_digest, expected_revision, record_digest, dispatched_at_epoch_ms, dispatch_fence_digest | revision=2; exact reserved predecessor; current source/client/connection/grant and conditional credential fence; one-use durable marker before request or credential release |
| kernel.agent_tool.catalog.observed | operation_id, source_binding_digest, client_binding_digest, catalog_digest, accepted_count, rejected_count, observed_at_epoch_ms, expires_at_epoch_ms, response_admission_digest; v2 adds tool_definition_digests, tool_inventory_digest | complete admitted catalog; bearer admission required exactly for bearer source |
| kernel.agent_tool.catalog.rejected | operation_id, source_binding_digest, client_binding_digest, diagnostic_code | one terminal catalog outcome; no rejected content or content digest |
| kernel.agent_tool.operation_approval.transitioned | approval_id, expected_revision, from_state, to_state, record_digest, record, run_id, source_model_move_id, transitioned_at | closed approval graph; initial prepared revision=1 has expected_revision=0/from_state=null |
| kernel.agent_tool.invocation.reserved | invocation_id, run_id, move_id, source_model_move_id, binding_digest, request_commitment_digest, approval_record_digest, allowance_digest, leaf_requirement_digest, operation_seal_digest, call_ordinal, record, record_digest | exactly one approval/allowance digest nonnull; complete content-free reservation record; atomic budget/Move/intent/consumption |
| kernel.agent_tool.invocation.dispatch_started | invocation_id, run_id, move_id, expected_revision, dispatch_fence_digest, credential_use_fence_digest, dispatched_at; protected_resource_dispatch only for typed OAuth | one-use exact revision/currentness; fence committed before credential or bytes; credential fence null iff no OAuth; ADR-160's closed typed resource commitment is required for that variant |
| kernel.agent_tool.invocation.settled | invocation_id, run_id, move_id, expected_revision, settlement, failure_kind, effect_certainty, stage, recovery, diagnostic_code, response_admission_digest, result_bytes, settled_at | known only; exact Move completion and receipt in same transaction; unknown has no settlement event |
| kernel.agent_tool.proposal.rejected | run_id, source_model_move_id, proposal_ordinal, binding_digest, diagnostic_code | completed source model Move; no tool Move; unknown alias uses binding_digest=null |
| kernel.agent_tool.recipient_acceptance.accepted | acceptance_id, source_binding_digest, acceptance_digest, expected_revision, record, presenter_origin, presenter_decision_proof_digest, catalog_grant_event_id | exact null-or-current predecessor; verified disclosure/proof/policy; atomic exact catalog grant and brane/connection-event relation |
| kernel.agent_tool.recipient_acceptance.invalidated | acceptance_id, source_binding_digest, acceptance_digest, expected_revision, diagnostic_code | exact current acceptance; only credential_reflection_blocked; atomic dependent readiness fence |

A catalog reservation `record` is the closed `agent.tool.catalog_operation.v1`
object with exactly `schema_id`, integer `schema_version=1`, `operation_id`,
`authority_scope`, `risk_class`, `connection_id`, `connection_revision`,
`grant_event_revision`, `request_commitment_digest`, `issued_at_epoch_ms`,
`deadline_epoch_ms`, `nonce`, and `credential_fences`. It is at most 16,384
canonical UTF-8 bytes; its event is at most 32,768 bytes. Operation and nonce
are host-issued UUIDs. The authority scope is the complete exact catalog scope
above, never an invoke scope. The grant's caller is the fixed source-only
catalog caller, capability is `mcp.catalog.read`, and effective registered risk
is `high` or a stricter `critical`. Connection and grant revisions are their
positive canonical event sequences. The request commitment equals H of the
fixed `mcp.catalog.read.request.v1` record `{schema_version: 1}`. Epoch times are
positive signed-64-bit integers with a deadline 1..60,000 milliseconds after
issuance. Its separate monotonic cutoff can only be tighter.

`credential_fences` has exactly `credential_revision`,
`access_token_release_seal_digest`, and `credential_use_fence_digest`. All are
null for unauthenticated/static sources. An OAuth authority scope requires a
positive signed-64-bit revision and both admitted exact digests. This metadata
never reconstructs a credential, lease, fence, context, or operation seal.
The record digest is H under its schema id. Every catalog event repeats the
exact operation, source-binding and client-binding identities from that record.

Reservation creates a brane of this record's type at `operation_id` and the
`agent.tool.catalog_operation.causal.v1` relation with the same id and source
reservation event. Ordered participants are position 1 role `operation` type
`brane`, then position 2 role `connection` type `event`, position 3 role `grant`
type `event`, and position 4 role `reservation` type `event`. The connection
and grant targets are their exact earlier canonical event ids. The grant fact
is active, has the exact five-field key and canonical scope, and the connection
fact is the exact active binding. Relations and branes are replayable projections.

Dispatch advances revision 1 to 2 exactly once. Its host timestamp is within
the reserved interval (issuance inclusive, deadline exclusive). `dispatch_fence_digest` is
H(`agent.tool.catalog_operation.dispatch_fence.v1`, `{record_digest, fact}`),
where `fact` is that complete dispatch payload before adding the fence digest.
Current source/client/connection/grant checks and any conditional credential
fence acquisition precede this CAS in the same host admission boundary. The
context's private one-use identity, not this digest or replay, authorizes the
attempt; a lost commit acknowledgement never authorizes another attempt.

A successful observation follows dispatch at revision 3. Its host observation
time is within the operation interval and no earlier than dispatch; expiry is
exactly 300,000 milliseconds later. Accepted count is 0..128. The current closed
catalog response admits every definition or fails as a whole, so rejected count
is zero. Its catalog digest derives only from the complete admitted normalized
response. Response admission is non-null exactly for a bearer scope. Rejection
is terminal at revision 2 before dispatch or revision 3 after dispatch. Its
fixed diagnostic is one of the catalog response's six failure codes; it retains
no rejected content or digest. Missing, repeated, skipped or terminal-successor
facts reject. A rejected catalog is not proof of no network request.

The owner-approved 2026-11-16 selected-equivalence amendment writes observed facts
with `schema_version=2`. `tool_definition_digests` is the complete sorted unique list
of existing definition digests, with exactly `accepted_count` entries (at most 128).
Each digest already commits the remote id, name, description and canonical schema;
no raw tool ids or unselected definitions become durable. `tool_inventory_digest` equals
H(`agent.tool.remote_catalog_inventory.v1`, that list). Admission and replay reject
duplicates, count/order/digest mismatches and malformed entries. All facts retain
their 32,768-byte cap, including the complete bounded v2 digest inventory.
Existing observed v1 facts retain their original schema and whole-catalog comparison rule.
Original/readiness witnesses and the first conflict undergo complete operation replay.
Intervening canonical observations use one set comparison of structurally valid selected
definition facts under the same reserved-operation joins; their inventory checksum is
not an additional permission proof and is recomputed only when the fact is replayed.

Only admitted catalog metadata is canonical durable observation truth; the
complete validated definitions remain bounded transient custody for at most
300 seconds and their original operation's mounted generation. Process restart,
owner close or custody loss never reconstructs those definitions from a digest
or themselves trigger rediscovery. Fresh discovery requires explicit Discover or
the bounded user-triggered preflight above under an already active exact grant. Saved
Profiles later own their independently admitted complete selected definitions.
Run preparation may join those saved definitions to current durable catalog
metadata after restart, within the same bounded observation readiness window.
That join restores neither discovery contents nor operation authority.
The original saved observation first passes canonical lineage validation and the
permanent later selected-definition mismatch check. New preparation then uses the latest
complete canonical observation for that exact source/client/connection, or the
original when no later observation exists. Its authority scope, connection id and
canonical connection revision must equal the original. Under the owner-approved
2026-11-16 amendment, a different full catalog digest is admitted only when complete
per-tool evidence proves every saved selected definition unchanged. Definition identity
includes remote id, public name, description and canonical argument schema; names or
schema equality alone cannot prove equivalence. New evidence retains bounded inert
definition digests, not raw tool identities or complete unselected definitions.
The entire operation lineage, projections and conditional response-admission
metadata validate; equality of a selected tool name or schema alone is insufficient.
A later missing or changed selected definition permanently invalidates the original
selection even if a subsequent observation changes back. A legacy differing catalog
without complete per-tool evidence also fails closed; new evidence cannot retroactively
prove that gap unchanged. Old records remain readable and are never rewritten.
Unrelated tool changes select no new tool and change no saved identity, consent or grant.
Rejected or unfinished operations are
never readiness evidence. The selected readiness fact must satisfy
`observed_at_epoch_ms <= now < expires_at_epoch_ms`; its monotonic cutoff is derived
from that remaining interval. An unadmitted prepared tool retains this exact
readiness event revision and cutoff and revalidates them, rather than selecting
a later witness.

The 2026-09-30 catalog-lifetime amendment separates that fresh-admission check
from an admitted Run's source checks. Freshness must pass before establishing
the exact Run's retained authority. Thereafter its original finite approved
Run/delegation deadline, checked on both clocks, bounds the selected definitions;
it is never derived from a later catalog read or extended on use. The host retains
the original readiness revision, source operation, saved binding and mounted
route. Every invocation and settlement still validates complete canonical lineage,
permanent later-mismatch quarantine, current source/client/connection/credential
and recipient authority, active exact grants, cancellation and remaining budgets.
Skipping catalog age alone is not invocation authority; the enclosing exact Run
and operation owners must independently enforce their original finite authority.
Unadmitted preparation, unrelated Runs, restart and lost custody cannot use this
retained-Run path. Discovery contents retain their own 300-second lifetime.

New operation approvals keep their existing maximum of 120 seconds; reserved
operations keep their existing maximum of 60 seconds. Each is bounded by its
original Run/delegation, presenter and other applicable authority deadlines,
without clipping to catalog age. No issued approval or operation is extended.
A response arriving within its operation's deadline may be admitted across only
catalog expiry; credential/response admission and all other settlement guards
remain mandatory. Late or unadmitted results preserve uncertainty and cannot
authorize retry. Existing live/historical Runs and receipts are not migrated.
This deliberately permits an unobserved remote change to remain undetected
through the original Run lifetime. Neither the retained schema nor per-call
rediscovery proves remote implementation immutability; no such guarantee is made.

Saved binding ids still derive from the original operation and options snapshot;
binding-set roots, grants and remembered consent are not replaced or renewed.
The catalog-read grant remains independent from invoke grants: new discovery
requires its exact active grant, while reading already admitted metadata creates
no discovery or invocation authority. Ordinary read-only inspection performs no
network work, and expiration alone authorizes neither rediscovery nor unknown
operation replay. The existing explicit Discover action or bounded preflight
above may provide a new witness without requiring the user to re-save an
unchanged Profile. Neither path renews an unadmitted preparation or an admitted
Run's original deadline.
The saved tool binding's `remote_client_options_snapshot_id` names the canonical
saved remote-client selection retained by the admitted observation. A later
read-only review can use fresh option selectors for that same saved choice;
those temporary selectors do not replace its durable lineage. Preparation
continues to require the exact saved selection and all current source, client,
connection, endpoint, authorization, provider and observation commitments.
Rebuilding these operation brane/relation projections never changes a prefix,
settles it, dispatches, or creates usable context authority.

For custom sources, `content` is a closed object of at most 8,192 canonical
UTF-8 bytes. Its fields are exactly the frozen remote-source facet fields,
except `schema_id=agent.tool.remote_source.custom.v1` and `source_id` is absent.
The owning event supplies that UUID identity. OAuth content requires
`registration_requirement_class=local_operator`, exact authorization-profile
coordinates, and null client-registration-declaration coordinates; non-OAuth
content retains all five null fields. This is source metadata only: no endpoint
value, connection settings, secret reference, validated registration, client
selection, or credential is included. `content_digest` is
`H("agent.tool.remote_source.custom.v1", content)`; a digest-only fact cannot
reconstruct the source and is ineligible. Content admission must still join the
exact active connection declaration before creation or replacement.

`connection_created_event_id` names the unique earlier
`kernel.connection.created` event from `kernel.connections` whose closed payload
contains the exact `connection_id`. The relation has type
`agent.tool.remote_source.connection.v1`, schema version 1, weight 1, and exactly
two ordered participants: position 1, role `source`, target type `brane`, target
id `source_brane_id`; position 2, role `connection`, target type `event`, target
id `connection_created_event_id`. Its stable id is UUIDv5 with namespace
`source_brane_id` and name `agent.tool.remote_source.connection.v1`. Its semantic
`source_relation_digest` is
`H("agent.tool.remote_source.connection.v1", relation_metadata)`, where
`relation_metadata` has exactly `schema_version=1`, `source_brane_id`,
`connection_id`, and `connection_created_event_id`. This commits the original connection
identity, not one mutable connection snapshot. Connection revision and binding
digest remain separate currentness fences. No connection brane or target-type
extension is required.

The initial source event creates the source brane and relation atomically. A
replacement updates the relation projection atomically only if the connection
changes; its `source_event_id` is the most recent source event that changed
those participants. The source brane retains its initial event id. A live
predecessor means `active`; creation starts active, replacement preserves
active, disable moves active to disabled, and deletion moves active or disabled
to deleted. There is no re-enable transition. Disabled and deleted records
retain metadata and the relation for inspection but are never selectable.
Every transition advances the positive signed-64-bit revision exactly once,
including unchanged-content replacements. Identity reuse, missing predecessors,
wrong expected revisions, changed immutable identities, overflow, nonmatching
digests, and a connection event that is missing, ambiguous, or later than its
source event reject. Rebuild validates the complete history before replacing
only these projections; it never reads a credential, selects a gateway,
refreshes a catalog, or dispatches an effect.

For approval transitions, `record` is the complete closed content-free approval
record and `record_digest` must match it. The initial event creates its subject
brane at `approval_id`, with brane type `agent.run.tool_operation_approval.v1`,
in the same transaction. Later events advance that brane's event-derived
projection. Replay validates every predecessor and exact immutable commitment;
a digest-only event cannot reconstruct a record and is not an eligible format.
`transitioned_at` is the host-observed UTC RFC 3339 seconds used for that state
transition. Its event envelope may be committed later. Projection rebuild
neither approves, renews, dispatches, nor recovers private proposal material.

Approval records follow only prepared->approved->consumed, prepared->denied,
and prepared/approved->expired/invalidated. Consumed/denied/expired/invalidated
are terminal. Duplicate same idempotency commitment returns safe metadata only;
a differing request with the same id rejects. Readback uncertainty never
replays dispatch. Receipt reconstruction joins a known settlement to its exact
reserved invocation, completed Move, Run, and originating model Move. Unknown
inspection derives only from a durable dispatch prefix without settlement and
never fills missing success/failure facts.

Current function-tool presets use ADR-163's stable computer selection and the
exact family. Under the 2026-09-11 amendment, an explicit save may replace an
active current-v5 preset with a function-tool document at the same identity,
with a fresh matching options snapshot and exact revision/nonterminal fences.
The existing replacement event records the entire successor document; replay
validates its preceding current-v5 lineage. Creation time and historical
documents remain exact. The existing Agent default may reference either current
document and advances atomically when its selected revision is replaced.
No accepted Agent request or execution package is mutated. New API
leaves are the eight flat versioned paths in Exact Plugin API Leaves above;
parent packages have no convenience reexports.

The 2026-09-12 editor clarification adds scope-free `selection_key` and
`review_digest` projections to saved selections and momentary options. They
are read-model comparisons, never command selectors or persisted binding fields.
For the bounded 2026-09-13 preflight, a saved MCP selection summary may also
project nullable `connection_id` from its original canonical observed-operation
lineage. Core validates that exact event, complete operation history and
projections and matches its source, client, connection and catalog commitments
to the saved binding before exposing the connection coordinate. Historical
inspection does not require current catalog readiness and never reconstructs
definitions or restores authority. Missing, inconsistent or corrupt lineage
leaves `connection_id` unavailable; current inventory, a source name or sole
availability cannot substitute a different connection. The saved summary's
`catalog_operation_id` remains null, even when `connection_id` is present:
neither this historical coordinate nor a saved summary is a live options handle,
grant, readiness witness or dispatch context. New preparation still requires
the independent exact current joins and admitted readiness described above.
`selection_key` is H under `agent.tool.editor_selection.v1` of the exact saved
fields `source_class`, `source_id`, `provider_id`, `provider_plugin_id`,
`projection_id`, `remote_tool_id`, and `connection_binding_digest`.
`review_digest` is H under `agent.tool.editor_review.v1` of the complete saved
binding except `binding_id`, `ordinal`, `definition_digest`,
`tool_options_snapshot_id`, `remote_client_options_snapshot_id`,
`observed_catalog_revision`, and `observed_catalog_digest`. The alias-derived
definition digest is excluded, but its complete public name, description and
argument schema remain committed, as does the selected remote definition digest.
Policy, endpoint, account, OAuth, model compatibility and release commitments
remain included. The aggregate catalog digest is excluded so another unselected
tool's change does not replace or invalidate this selected definition.
Only equality of both comparisons permits carrying an already selected tool
to a fresh option. Missing or changed selections remain visible and require
an explicit row choice or removal; availability alone never adds a tool.
Local inspection may restore admitted catalogs for already selected sources,
but never automatically discovers, signs in, grants, or invokes anything.
The explicit save still consumes only the current matching snapshot and exact
binding IDs under existing revision and nonterminal-turn fences. All existing
durable records, tool packages and invocation authority retain their bytes.

The preset's existing canonical `execution_profile` field is one exact saved
selection: `agent.run.sequential.conversation_function_tools_trusted_host.v1`
pairs only with `model.infer.tools.v1`, and
`agent.run.sequential.conversation_contextual_function_tools_trusted_host.v1`
pairs only with `model.infer.contextual_tools.v1`. Create and complete-replace
requests explicitly supply this selection; the host derives the model contract
for the whole options snapshot and every selected compatibility record. The
field remains required with an empty binding set. Replay restores that exact
selection. Existing text-profile events already carry it and remain exact;
legacy preset families acquire no new field or execution meaning. Profile
replacement can change the mode only with a fresh matching selection snapshot
and the ordinary revision/nonterminal fence. A submitted turn must satisfy its
selected profile's existing text/artifact request contract; it never implicitly
changes the saved profile or its authority.

## Frozen conformance vectors

These golden values are independent fixtures, not permission to accept a
partial or coerced value. JSON source strings in rejected_json are intentionally
invalid for this contract. Unknown-effect cases must never settle or replay.

```json
{
  "accepted": [
    {
      "value": {},
      "canonical_json": "{}",
      "arguments_digest": "sha256:07aa2b28f417aef7386f290ca3e281f2c40ab7b62456872684125ad124b5d962"
    },
    {
      "value": {
        "b": 1,
        "a": "\n"
      },
      "canonical_json": "{\"a\":\"\\u000a\",\"b\":1}",
      "arguments_digest": "sha256:7d2104e2664882d6d38357a2ebd0adb124834d5340723bb9e9f4dadc4a131884"
    },
    {
      "value": {
        "é": "🙂",
        "a": -9223372036854775808,
        "z": 9223372036854775807
      },
      "canonical_json": "{\"a\":-9223372036854775808,\"z\":9223372036854775807,\"é\":\"🙂\"}",
      "arguments_digest": "sha256:ac95dd7eccecd3165b73699448a8d9d011010825b0fe8d5048db9fb2efbc5ecd"
    },
    {
      "value": {
        "array": [
          null,
          true,
          false,
          "/",
          "\\",
          "\""
        ]
      },
      "canonical_json": "{\"array\":[null,true,false,\"/\",\"\\\\\",\"\\\"\"]}",
      "arguments_digest": "sha256:e7f8c80f0960f4f4cea615d5a081e49bec8e7f6ae62cdf26360a7b4df0198fd2"
    }
  ],
  "rejected_json": [
    "{\"a\":1,\"a\":2}",
    "{\"n\":1.0}",
    "{\"n\":-0}",
    "{\"n\":1e0}",
    "{\"n\":9223372036854775808}",
    "{\"s\":\"\\ud800\"}",
    "{} trailing",
    "﻿{}"
  ],
  "rejected_schema_keywords": [
    "$ref",
    "$schema",
    "title",
    "description",
    "format",
    "pattern",
    "default",
    "anyOf",
    "oneOf",
    "allOf",
    "not",
    "if",
    "then",
    "else",
    "unevaluatedProperties"
  ],
  "unknown_effect_cases": [
    "consumed_marker_with_proven_no_bytes_sent",
    "remote_is_error",
    "post_dispatch_timeout",
    "post_dispatch_credential_reflection",
    "post_dispatch_worker_loss",
    "post_dispatch_malformed_response"
  ],
  "known_no_effect_cases": [
    "invalid_arguments_before_move",
    "approval_denied_before_move",
    "stale_scope_before_move",
    "marker_unconsumed_pre_dispatch_failure",
    "oauth_reconciliation_required_before_tool_dispatch"
  ]
}
```

## Frozen tool presenter session derivation

The 2026-09-08 clarification closes delivery of the existing Job-specific
memory-only child key. The HTTP session response carries this exact public
descriptor, never a key. Its fields are:

```json
[
  "actor_id",
  "authority_scope",
  "expires_at",
  "host_generation_id",
  "issued_at",
  "job_id",
  "parent_presenter_session_id",
  "presenter_session_id",
  "schema_id",
  "schema_version",
  "shell_origin"
]
```

`schema_id` is `agent.run.web_shell_tool_operation_session.v1`; version is
exact integer 1. Job, generation, parent presenter, and child presenter ids are
canonical UUIDs. Actor, home authority,
exact Shell Origin, Core generation, and parent id equal the live parent
binding. Child id is newly allocated by Core. Issuance and expiry use the
existing whole-second UTC format, and expiry never exceeds parent or Run expiry.
The descriptor is at most 16,384 canonical JSON bytes.

Core and the trusted Shell derive 32 bytes using HKDF-Expand-SHA-256 from
[RFC 5869 section 2.3](https://www.rfc-editor.org/rfc/rfc5869#section-2.3).
The already uniform, random 32-byte private parent presenter key is the PRK;
no extract step is needed. The exact `info` is UTF-8 bytes of
`agent.run.web_shell_tool_operation_session_key.v1`, followed by one zero byte
and the complete canonical JSON descriptor. For this single output block:

```text
child_key = HMAC-SHA-256(parent_key, info || 0x01)
```

Only this child key signs `agent.run.web_shell_tool_operation_presenter_proof.v1`.
The parent HMAC key never leaves its existing private closure. The Shell imports
the derived bytes as a non-extractable, memory-only HMAC key and clears retained
key references on parent invalidation or terminalization. Core retains its
existing bounded child record and one-use nonces. Derivability never replaces
live registry checks: child retirement, parent replacement or expiry, Run loss,
and exact-binding drift still reject proofs. Reading or repeating public
metadata grants no approval, retry, rotation, or reattachment authority.
No new durable state, provider API, or generic signer is introduced.

## Optional exact computer artifact acquisition (amended 2026-09-26)

This extension applies only to the optional contextual-tools v2 execution
profile. It changes none of the published execute, Agent request/response or
contextual-model packages. The SDK exposes
`computer_artifact_acquisition_available` (absent means false) and
`acquire_computer_artifact(request)` only when the host has prepared the exact
optional source. The private worker operation is `computer_artifact_acquisition`,
with the existing serial operation ordinal and one closed `request` field.
The request is `{schema_version: 1, path: <absolute path>}`; no provider, model,
resource, permission or byte limit is caller-selected.

For newly offered unified v4 acquisition proposals, the version 2 worker request
also requires `purpose`, either `preview` or `inspect`. The host binds the purpose
and exact path in the proposal. Both use the same version 1 computer-provider
read. For `preview`, the host returns `attached_to_conversation` after the
canonical capture and skips model disclosure. For `inspect`, it returns
`admitted` only after separate disclosure approval. Version 2 results carry
the same bounded artifact metadata for those two positive outcomes. Denied or
unavailable results carry only the version and state. A preview receipt proves
attachment, not rendering, model inspection, or delivery to anyone else.
Version 1 retains its original inspection semantics.

The inert `ai.branespace.core.computer_resources` steward owns the separate
`computer.artifact.acquire.v1` package for capability `computer.artifact.acquire`
at critical risk. Its package digest is
`sha256:20ae5c0036089d3d222c8380468b17f77458b2d6e8dd5014b965200ab5438a82`.
A provider declares an explicit same-release association from its selected
computer provider to a distinct acquisition provider; it has no generic parent
handler invocation path. The exact child supervisor protocol admits a separate
bounded acquisition frame, validates the association at loading and child
handshake, and consumes the same one-operation child custody. Existing execute
frames and their byte limits do not change.

The request path has at most 4,096 UTF-8 bytes. Sealed context carries a positive
remaining byte ceiling at most 16 MiB, operation ID, cancellation and a deadline
at most 120 seconds. Current policy may lower that ceiling. An acquired response
contains only `schema_version: 1`, `outcome: acquired` and `artifact`, whose exact
fields are `display_name`, `media_type`, `size_bytes`, `sha256`, `data_base64`.
Canonical padded base64 must decode to the claimed size and SHA-256. The name
is normalized bounded display metadata, never a path; the media type is a
normalized declared type, not a claim that the document is harmless or decodable.
The alternative `outcome: unavailable` carries only a closed reason code.
Partial reads cannot be acquired. Provider code owns native interpretation and
read behavior; Core never opens the request path or infers content from stdout.

The 2026-11-25 folder amendment permits a derived local read only for a
provider release that explicitly registers directory-relative no-follow reads.
Its `agent.run.computer_artifact_folder_read_approval.v1` records the consumed
folder choice event and a new exact path commitment. It can never authorize a
disclosure. The Shell continues to show the acquired file and its model recipient.

Two distinct reviews use `agent.run.computer_artifact_approval.v1` with
`stage: read|disclose`. A prepared record can become approved, denied, expired or
invalidated; approved can become consumed, expired or invalidated. Each positive
review has a 300-second maximum lifetime and exact Run, worker, source,
operation, challenge, host-generation and presenter identities. Read commitments
use the domain `agent.run.computer_artifact_read_request.v1`; disclosure commits
to the canonical artifact/version/content, selected model scope and operation.
The trusted rendering commitment and separate presenter proof domain prevent
substitution with a command or tool approval. Private review text is not durable.
Canonical brane `core.agent.computer_artifact_approval` and event
`kernel.agent.computer_artifact.approval.transitioned` retain state and
commitments. A table, when present, is only its projection.

The read approval is consumed atomically with one new retained Move's intent,
after exact resource reservation and before child dispatch. It consumes no old
computer-execute allowance. This Move has type
`agent.run.computer_artifact_acquisition.v1`, with separate closed metadata,
intent and terminal schemas under `agent.run.computer_artifact_acquisition`.
The canonical intent/terminal event names end in `.intent_recorded` and
`.terminal_recorded` under `kernel.agent.run.computer_artifact_acquisition`.
Known acquired/unavailable reads complete that Move; an absent acknowledgement
leaves it running and prevents continuation. The terminal commits to acquired
content digest and size, not an invented artifact identity. Only after strict
receipt readback can the existing artifact owner publish the snapshot graph and
`core.conversation.turn.acquired_artifact_version` relation. The canonical
`kernel.conversation.turn.artifact_acquired` event records turn, Run, source and
operation lineage; acquisition does not depend on eventual turn completion.

Disclosure approval is consumed separately and joins
`kernel.conversation.turn.artifact_disclosure_admitted`. Before each model entry,
the host rechecks the exact canonical graph/content, Run and worker custody,
disclosure proof and current model grants. The live collection is immutable per
admitted version, private to one Run and cumulative with initial inputs: at most
eight versions and 16 MiB. A captured snapshot retained after disclosure denial
still occupies the acquired material budget; there is no repeated per-call reset. The unchanged
contextual model encoder receives exact approved bytes, never paths or storage
access. Worker results contain only `schema_version: 1`, a state
`admitted|denied|unavailable`, and, only for `admitted`, an `artifact` object with
`artifact_id`, `version_id`, `display_name`, `media_type`, `content_size_bytes`.
Unknown state is a stopping error through the distinct
`agent.run.computer_artifact_acquisition.callback_error.v1` envelope; no worker
result can settle it as known unavailable or authorize another attempt.

Turn inspection presents acquired versions separately from submitted inputs and
generated outputs, using the canonical acquired-input event/relation and exact
acknowledged acquisition receipt. An explicit later attachment can select that
same version through existing input admission, without rereading its source.
Acquired-only provenance is not a default history input and grants no later
model disclosure. Subsequent explicit submission follows the existing submitted
attachment and history-selection rules.

Initial supported human presentation is the local trusted Web Shell. Other
origins and older profiles report this optional source absent rather than
borrowing Web or execute authority. No remote MCP binary/media lane, ambient
workspace ingestion, model-provider filesystem read, automatic retry, automatic
approval, or restart resumption is introduced.

## Retained remote registration and dispatch clarifications

Clarification on 2026-09-07: the explicit gateway choice is an event-backed selection brane for one source and
connection, separate from both normalized source and client commitments. Save and clear use an exact
predecessor revision; clearing or replacing the selection invalidates its captured discovery custody. Restart
preserves inspectable intent, never an options token, grant, handler, catalog definition, or dispatch context.
The companion closes these selection events and their typed relation to existing connection events.

Clarification on 2026-09-07: remote source and client registration use closed inert records. Core derives the
client's two policy digests only after joining its distinct ordinary providers, retained handlers, and exact
package sidecars to the same activated release. A source joins its owner's exact connection declaration; OAuth
selectors alone cannot establish registration eligibility. The companion fixes these record shapes.
Publication creates no selection or operation context and performs no connection or credential access.
Normalized source and client bindings remain separate commitments. The host's connection-revision fence uses
the latest canonical connection lifecycle event, so coincident timestamps cannot preserve a stale selection.
This leaves ADR-074's existing connection-binding digest unchanged.

Amended in place on 2026-09-07: the custom-source creation and replacement facts now include the complete
closed non-secret source content, rather than its digest alone, so canonical events can reconstruct the
accepted brane. The exact connection relation targets that connection's unique earlier creation event using
the existing event participant type. Its digest commits the connection id and creation-event id; no second
connection identity or credential-bearing source object is introduced. Disabled sources cannot be updated or
re-enabled; deletion remains terminal. The companion fixes replay and projection mechanics under the existing
ownership and CAS rules.

Clarification on 2026-09-07: `connection.endpoint.v1` commits the exact sealed HTTPS endpoint without
normalization or network admission. Projection retains declaration and field provenance; strict destination
policy admits the exact value before dispatch; canonicalization cannot silently retarget a granted source.

Only `ai.branespace.core.remote_tool_catalog_caller` receives the source-only catalog-caller exception: no
runtime, provider, stewardship, or invoke authority. `ai.branespace.core.tools` stewards the fixed MCP
packages. MCP wire/session behavior belongs to the gateway plugin. Its one-operation remote connection context
exposes only the sealed endpoint, exact argument schema, conditional credential access, durable one-use
dispatch marker, and conditional raw bearer-response admission. No shared connection resolver, arbitrary
setting, vault, network client, or cross-plugin runtime import is exposed. ADR-160 governs the exact-instance
OAuth and bearer-response joins.

Clarification on 2026-09-08: static-MCP recipient acceptance is event-backed, with accepted/invalidated
revisions and a separate signed recipient review coupled to exact catalog grants. Replay restores metadata
only; repair requires fresh explicit rebind/regrant.

Clarification on 2026-09-07: dispatch-marker acknowledgement returns the host's exact monotonic cutoff. The
tighter Run, approval, or policy deadline constrains credential access, connection establishment, and every
catalog page. Invalid, expired, missing, or lost acknowledgement permits no request or bearer release;
ADR-160's credential and response-admission fences remain mandatory.

Amended in place on 2026-09-07: the frozen event table omitted the durable prefix required by the one-use
marker. Catalog operations now include reservation and dispatch-start events, as branes with exact
connection/grant causes. Replay retains interrupted prefixes without contexts or retry authority. Only
complete admitted metadata is durable; definitions expire and require fresh discovery after custody loss.
Rejection proves no catalog was admitted, not absence of a request. The companion fixes record and CAS
mechanics.


## Host-owned pending operator input overlay (2026-10-04)

Under ADR-134 and ADR-159, a supported local function-tool model invocation may
append at most 16 operator updates, each at most 16,384 UTF-8 bytes, to ordinary
text context. Their input branes target the exact active turn and its bound Run.
The overlay is separate from Engine-owned sealed-block layout, instructions,
tool exchange and artifacts. Core records input identities and model invocation
identity before provider entry. Reuse on later calls records another delivery;
failed or uncertain provider outcomes are not successful model acknowledgement.
No private provider representation, synthetic proposal, tool result, worker
callback change, or new effect authority follows from this overlay.

## Shared compaction source custody (2026-10-25 amendment)

For a Profile with the reviewed `context.compact.v1` role, the host may publish a
complete settled portable proposal/observation pair as structured content of a
conversation-owned source brane. Its canonical source event binds the Run and
the exact model disclosure Move and invocation that admitted retention, the
model-start event, portable schema and content digest. A typed source/fact
relation makes that evidence reconstructible; these disclosure coordinates do
not impersonate the original tool-effect Move. Ordered sources and accepted
summary generations use typed relations and individual source/position facts;
no JSON array replaces normalized provenance. Retention of raw provider payloads
and hidden reasoning remains forbidden.

The host releases only already-authorized model-facing values. Compaction cannot
trigger tool invocation, resolve an uncertain outcome, synthesize missing results
or erase outstanding call identity. A retained source cannot authorize another
effect. Every new model disclosure still requires the exact current model scope.
A summary records actual direct inputs separately from original transitive
coverage; source deletion or lost ownership invalidates readback and reuse.

The provider's registered request-preparation facet executes within model egress
authority and the exact connection scope. Native serialization, capacity discovery
and counting belong to that provider; Core binds the resulting immutable request
to its complete count, target and settings revision. Measurement is not a new
model generation and does not grant a generic invoker or credential access outside
that scope. A summary generation is a separately journaled model child and cannot
recursively enter compaction.

The function-tool worker receives a v2 history descriptor containing only
`schema_version`, `message_count` and `coverage_digest`, plus opaque
`conversation_history_handles`. Its explicit model layout must include every
issued history handle exactly once. The host resolves canonical ordered sources
at that position under the saved Profile's current authority; raw conversation
history is not duplicated in worker metadata. Source traversal is paged without
a semantic message-count or character window.

For the standard Agent, a settled native/computer source additionally binds the
exact completed effect Move and the typed request/result actually delivered by
the host. Only the host can issue that result handle. Pending and uncertain Moves
are excluded; selecting a result cannot promote it into model instructions.
