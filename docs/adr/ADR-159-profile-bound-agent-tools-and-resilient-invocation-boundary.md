# ADR-159: Profile-Bound Agent Tools And Resilient Invocation Boundary

Date: 2026-09-04

## Status

Proposed

Builds on ADR-004, ADR-010, ADR-016, ADR-023, ADR-028, ADR-034, ADR-040, ADR-064,
ADR-071, ADR-074, ADR-079, ADR-097, ADR-116, ADR-117, ADR-118,
ADR-123, ADR-131, ADR-134, ADR-135, ADR-136, ADR-137, ADR-138, ADR-139,
ADR-145, ADR-146, ADR-147, and ADR-148.

The intended acceptance-time amendments are listed in Consequences. They are
not active precedence metadata while this ADR is Proposed. One atomic
acceptance change must create and declare the single exact ADR-159 normative companion,
move the mechanical material into it, reduce this ADR to the durable choice and
tradeoffs, add the closed `Amends:` line and every reciprocal older-ADR note,
and update the Current Decision Spine and executable architecture invariants.

## Context

Modern model providers can return structured function-tool proposals, and two
concrete Branespace consumers now need that behavior. Integration plugins such
as Slack or Notion need to expose selected, typed operations to an Agent, while
a user-configured remote MCP server needs to expose a changing catalog whose
individual tool schemas were not known when Core was released.

The existing boundary cannot honestly represent either case. `model.infer.v1`
is text-only. Current conversation profiles expose only the exact image and Web
search callbacks accepted by ADR-148. ADR-004, ADR-123, and ADR-148 expressly
reject a generic capability invoker or open plugin RPC. Current sequential
worker handling also turns every known callback failure into a poisoned worker
session and failed Run, even though ADR-147 describes a tool failure as an
ordinary typed observation the Engine may use while replanning.

Injecting a provider `tools` array into `model.infer.v1` would silently widen an
old contract, grant, egress decision, response shape, and provider claim.
Giving the Agent a capability registry would instead create ambient authority.
Treating MCP names, descriptions, annotations, or JSON Schemas as trusted
contracts would let a remote server choose its own risk, retry, custody, and
effect semantics.

The admission gate is met. Typed integration tools and arbitrary remote MCP are
two concrete consumers of one stable Agent-tool boundary. The choice changes
public contracts, plugin communication, model egress, profile binding, Move and
worker state semantics, durable provenance, and external-effect recovery.
Fixed roles only, an ambient generic invoker, a finite profile-bound broker, and
continued deferral have materially different tradeoffs. The decision is
independent of one provider, tool name, endpoint, prompt, or UI.

This proposal deliberately exceeds the register's ordinary 400-line review
budget because the proposed exception crosses the existing generic-invoker,
permission, model-egress, Move, and external-effect rules at once. The review
copy keeps the exact boundary evidence adjacent so those exceptions cannot be
accepted accidentally. Before acceptance, the mechanical schemas, finite
limits, transition tables, and conformance vectors must be extracted into at
most one ADR-159 normative companion, the ADR must be reduced to the durable
choice and tradeoffs, and the architecture reviewer must record that deliberate
complexity check. No companion is live while this ADR remains Proposed.

## Decision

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
option, and readiness tables are rebuildable projections only. The
acceptance-time companion must fix their metadata-only payloads and replay
invariants before this custom path may be implemented.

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
losing fails before token release. Only while that fence is held may
`require_oauth_access_token()` consume the one-use release seal and return the
same revision's admitted token. The fence is held through token release and
the request's known settlement; refresh cannot advance the pointer meanwhile,
and crash or uncertain settlement preserves the fence until explicit
reconciliation resolves or supersedes it. No token or request byte is released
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
same normalized schema value and commits both strings plus the operation into
`request_commitment_digest`. The gateway obtains the same immutable schema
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
version admits only MCP text content and bounded
structured canonical JSON. Images, audio, binary content, embedded resources,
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
public value types, and acceptance-time vectors define the additional inner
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
request commitment before Move creation or dispatch. Arbitrary MCP is always
`per_operation`: its remote schema and
annotations cannot prove that an operation is harmless. The presenter warns
that the unclassified server may cause destructive, financial, or physical
effects. This lane nevertheless grants no recognized physical-resource or
financial-transfer authority; a known physical-actuation or regulated-
financial operation is ineligible in v1 and requires a future typed contract
with its stricter resource, principal, locking, limit, and approval semantics.
Branespace does not claim that it can detect a dishonest remote server's hidden
effects.

Every `per_operation` lane uses one exact host-owned, content-free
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
unsupported keyword into a broader schema. The acceptance-time companion must
fix canonicalization, Unicode and integer rules, complete limits, and vectors.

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
the package. The acceptance-time companion must freeze both arrays' exact
property schemas, cardinality and byte limits, canonicalization vectors, and
digest preimages.

Each provider claims support independently for an exact model. Provider-native
function names, call ids, argument strings, message shapes, SDKs, and endpoint
behavior remain adapter-private. Account model listings and name heuristics do
not prove compatibility.

Support is carried only by a provider-owned
`model.infer.tool_contract_compatibility.v1` runtime facet, never by the model
catalog. Its exact fields are `compatibility_id`, `provider_id`, `model_id`,
`contract_id`, `contract_digest`, `semantic_profile_id`,
`request_schema_digest`, and `response_schema_digest`. Core derives and seals
the provider plugin, activated-manifest digest, runtime-artifact revision, facet
digest, and exact model-options observation used for the selection. One record
claims one tools contract for one model; contextual and non-contextual support
are separate records. It stages atomically with the exact provider and ADR-118
sidecar and is revalidated at profile preparation and before each model call.
Missing, ambiguous, stale, or mismatched compatibility makes the new profile
unavailable with no inference fallback.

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

Acceptance must freeze each component digest and the resulting ADR-117 package
digest in the single ADR-159 companion. Neither package reuses an old semantic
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
bearer and the finite reversible wrapper encodings fixed by the acceptance-time
companion. A match rejects and makes the transient payload unreachable, records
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
presenter disclosure and `.github/SECURITY.md` acceptance-time update.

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

Remote MCP currentness is explicitly **observed-catalog currentness**, not a
claim that the server is immutable. Core canonicalizes the last complete
bounded catalog response, seals its digest and each selected definition digest,
and, for a bearer-backed read, commits the matching host-created response-
admission digest in the catalog operation fact before publication. It requires
an observation within the host's bounded readiness window before
Run preparation. Before invocation, Core revalidates that exact local catalog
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
endpoint URL, including its exact non-empty path, with no user-info, query, or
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
<acceptance-frozen digest>)` coordinate fixed by that Agent profile. A release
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
`(ai.branespace.core.tools, mcp.catalog.read.v1, <acceptance-frozen digest>)`.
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
that tool unavailable; it never chooses another package or provider. Acceptance
must amend ADR-117 for this one host-derived exact-consumer branch and ADR-010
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
conversation profiles instead require the additive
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
changes profile, or falls back to the old model contract. ADR-138 and ADR-145
must receive reciprocal amendments at acceptance; their v2 scope and existing
profiles remain byte- and behavior-exact.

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

Catalog authority is bootstrapped before tool selection. After the user has
saved one exact remote source and explicitly selected its exact gateway client,
the trusted Shell may ask Core for that source's Core-derived
`mcp.catalog.read` grant requirement. Explicitly granting that source scope
starts no network work. A separate trusted Discover action consumes a bounded
catalog-read operation and publishes the observed catalog; only then can the
user select remote tools and assemble a profile. Catalog activation, sole
gateway availability, discovery, and tool selection substitute for none of
these steps.

For a selected profile, the trusted Shell presents one profile-level
tool-aware-model scope, its exact v3 conversation-context scope, and the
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

Acceptance must add only these versioned public leaves; providers may not
import private Core services to implement the decision:

```text
branespace.plugin_api.contracts.agent_tools_v1
branespace.plugin_api.contracts.model_infer_tools_v1
branespace.plugin_api.contracts.mcp_catalog_read_v1
branespace.plugin_api.contracts.mcp_tool_invoke_v1
branespace.plugin_api.runtime.agent_tool_contributions_v1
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

## Alternatives Considered

### Widen `model.infer.v1`

Rejected because it would reinterpret published request, response, provider,
grant, egress, and digest identities.

### Give The Engine A Capability Registry Or Name/Payload Invoker

Rejected because a plugin or model could reach capabilities outside the exact
profile and turn a convenience API into ambient plugin RPC.

### Add One Fixed Agent Callback Per Integration

Rejected as the only design because it preserves typed semantics but cannot
represent a user-selected changing MCP catalog. Typed callbacks remain the
preferred lane where their stronger contracts exist.

### Trust MCP Schemas And Annotations As Contracts

Rejected because a remote server cannot assign its own authority, risk,
settlement, retry, or disclosure semantics.

### Fail The Run For Every Tool Error

Rejected because a known no-effect failure is useful Agent evidence and should
not destroy unrelated work. Host-integrity failures remain Run-fatal; uncertain
effects stop the turn while preserving the unclosed running lifecycle prefix.

## Consequences

Agents can use model-native function proposals across explicitly selected typed
integrations and arbitrary remote MCP without mutating old inference contracts
or exposing an ambient registry. One broken, denied, stale, or unavailable
tool can become visible evidence while the Agent continues, but possible
external effects remain fail-closed and non-retriable.

The cost is a new profile and worker ABI, two additive model contracts, exact
tool projection and catalog machinery, a profile-gated distinction between a
completed Move's failed tool settlement and lifecycle Move failure, durable
receipt facts, stronger result-egress authority, and conservative behavior for
unclassified MCP.

If accepted, this proposal requires reciprocal, exact amendments to ADR-004,
ADR-010, ADR-016, ADR-028, ADR-034, ADR-040, ADR-064, ADR-071, ADR-074, ADR-079, ADR-116, ADR-118,
ADR-117, ADR-123, ADR-131, ADR-134, ADR-135, ADR-136, ADR-138, ADR-145,
ADR-147, and ADR-148. ADR-137 and ADR-139 are reused without widening in the
initial slice. The acceptance pass must create and declare the single
companion, move the mechanical material into it, shrink this review copy, and
name the exact old and new rules atomically: the absolute generic-invoker
exclusion gains only this finite profile-bound exception; ADR-010 gains only
the providerless, host-fixed critical Agent-use gate whose active caller is
proven by the exact Agent package/context-v2/worker facet and exact scoped grant;
ADR-016 gains only the exact source-only
`ai.branespace.core.remote_tool_catalog_caller` declarative caller for typed
`mcp.catalog.read`, with no stewardship, provider, runtime entrypoint, or invoke
authority;
ADR-010 and ADR-028 gain only the sealed dynamic-leaf manifest-requirement
check while the same Agent caller retains the exact leaf grant; ADR-117 gains
only `agent.run.tool_leaf_consumer_requirement.v1` as the Run-sealed exact
consumer requirement that substitutes for this Agent release's static leaf
package declaration and still intersects every provider source reference,
runtime sidecar, active generation, trust, policy, scope, and grant; ADR-034 rejects
the host gate, delegated leaf path, and typed catalog coordinator through every
generic envelope and recognizes only their dedicated metadata-only causal
facts; ADR-040 and ADR-123 gain only the trusted CLI/Web Shell presentation,
content-free pending metadata, expiry/revocation, and atomic consumption rules
for `agent.run.tool_operation_approval.v1` plus the exact authenticated
`agent.run.web_shell_tool_operation_presenter_proof.v1` decision branch; the closed plugin
vocabulary gains only
`agent.tool.projection.v1`, `agent.tool.request_projection.v1`,
`agent.tool.response_projection.v1`,
`agent.tool.remote_source.v1`, `agent.tool.remote_client.v1`,
`agent.tool.contract_policy.v1`, `agent.tool.policy.v1`,
`agent.tool.arguments_schema.v1`,
`model.infer.tool_contract_compatibility.v1`, and the
operation-scoped
`agent.tool.remote_connection_context.v1`; ADR-117's static outer schema
language remains unchanged while the new packages own their fixed inner-string
validation;
the host gains only `agent.tool.remote_source.binding.v1`, the custom-source
brane/event/relation family, and
`agent.tool.remote_endpoint_projection.v1`,
`agent.run.tool_delegation_allowance.v1`,
`agent.run.tool_leaf_consumer_requirement.v1`,
`agent.run.tool_operation_approval.v1`,
`agent.run.web_shell_tool_operation_presenter_proof.v1`,
`agent.run.tool_invocation.v1`,
`agent.run.tool_invocation.operation_seal.v1`,
`agent.run.sequential.tool_observation.v1`,
`agent.run.sequential.tool_result_material.v1`,
`model.infer.tool_result.untrusted.v1`,
`model.infer.tool_observation.untrusted.v1`, and
`agent.run.tool_result_release.v1`; ordinary
`model.infer.authority_scope.v1` remains exact while the two additive model
scopes, the v3 conversation-context scope, and Agent/tool scopes are
introduced; ADR-074's provider-owned connection rule gains only the exact-
instance, normalized-endpoint, sealed one-operation remote connection context
and the jointly accepted protocol-neutral
`connection.bearer_response_guard.v1`; every static- or OAuth-bearer catalog
or result release additionally joins the trusted presenter and host-policy
recipient-confidentiality acceptance with Core's final host-only response-
admission digest over the raw-response handle and canonical normalized result.
The exact-token and fixed-wrapper scan remains defense in depth and does not
make a recipient treated as hostile eligible for arbitrary-MCP disclosure;
and existing profiles, Move
lifecycle meanings, conversation terminalization, bindings, provider contexts,
and native tools remain unchanged outside the new profile family. Because the
v1 remote-source and connection-context shapes include the OAuth bearer
membrane, ADR-159 and ADR-160 may be Accepted only together in the same atomic
architecture change, with both companions and every reciprocal amendment. One
cannot be accepted first, and a Proposed ADR cannot supply or later widen the
other's authority. Until joint acceptance, none of those rules or any
production eligibility changes.
