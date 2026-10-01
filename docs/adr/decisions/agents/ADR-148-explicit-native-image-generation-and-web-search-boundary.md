# ADR-148: Explicit Native Image Generation And Web Search Boundary

Date: 2026-08-29

## Status

Accepted

Amended in place on 2026-09-29, with ADR-131 and ADR-159, for live native-tool
discovery and explicit, one-use local-operator compatibility checks. Existing
Agent grants, contract packages and role schemas remain exact.

Amended by ADR-159 on 2026-09-15 for function-tool Profile preparation only:
native-tool options may be retained as configuration observations for unchanged
release, settings and selected connection dependencies. Credential access,
operation validation and permission checks remain current at invocation.

Accepted on 2026-08-29 after a real durable conversation asked an OpenAI model with native image generation for a picture, but the Agent could reach only text inference and trusted-host computer execution. It wrote an SVG approximation; the same missing boundary prevents provider-native Web search.

Amended by ADR-163 on 2026-09-05. Current sequential configuration uses preset family v5 with restart-stable computer selection; family v4 becomes exact legacy state under ADR-163's bounded migration and nonterminal-turn compatibility rules. The text-v4/contextual-v5 Agent packages and every native-tool selection, contract, credential, egress, and authority rule remain unchanged.

Amended in place on 2026-08-29 after the first real native PNG proved the immutable `image.generate.v1` 786,432-byte ceiling too small. The v1 package and v2 Agent profiles remain exact; that amendment introduced additive v2 and v3.

In-place clarified on 2026-08-29: Web search may be independent from the leaf model. Standard selection prefers one exact ready model-provider route, then one ready independent provider with one exact owned target. This adds no generic function calling, tool passthrough, or cross-plugin call.

In-place corrected on 2026-08-29: a connection-bound tool is ready only with its exact usable default and all declared credentials present. Inspection may test vault presence but reads no value or ref. An unconfigured tool is omitted; credential loss makes a bound preset unavailable, never substituted.

Amended in place on 2026-08-30 after immutable-package audit found that conversation-history text had been widened under ADR-147's already-published request-schema-v1 identities. The first-published conversation-v1 component and package bytes are restored as historical-only. Free-form prior-message text moves to request-schema v2 and text execution/semantic/contract profile v4. A later real-image rehearsal keeps exact historical `agent.run.sequential.conversation_contextual_tools_trusted_host.v4`, `agent.run.semantics.sequential.conversation_contextual_tools_trusted_host.v4`, and `agent.run.request.sequential_conversation_contextual.v2` immutable and moves current artifact-bearing turns to contextual v5/request-schema v3 with Core-private byte custody. Conversation profiles v1/v2/v3, contextual v4, and preset families v2/v3 remain outside live registration and new binding. Current managed presets use family v4; its deterministic upgrade is eventful and waits for every exact current bound provider to be ready.

Amends: ADR-004, ADR-071, ADR-079, ADR-081, ADR-123, ADR-131, ADR-135, ADR-144, ADR-146, ADR-147

Builds on ADR-010, ADR-023, ADR-034, ADR-065, ADR-074, ADR-097, ADR-117, ADR-118, ADR-134, ADR-137, and ADR-145.

Amended by ADR-159 on 2026-09-06: the generic-tool exclusion gains only separate function-tool profiles; native image/Web callbacks, exact text-v4/contextual-v5 packages, contracts, grants, and custody remain unchanged.

## Context

`model.infer.v1` is text-only. Hidden provider tools would expand old grants and
digests with new effects, types, costs and provenance; direct SDK calls would
bypass Core routing, policy, connection custody, validation and Moves. Raster
artifacts and untrusted search evidence require distinct custody and contracts.

Ordinary conversations and OpenAI are concrete consumers. The admission gate
is met because public contracts, authority, roles, profile identities, egress
and artifact custody change. Deferral, hidden tools, trusted-host reconstruction
and explicit capabilities have different safety and portability tradeoffs;
the choice is independent of any prompt, model family, endpoint or provider.

## Decision

### Observed Compatibility Without Model-Name Allowlists

Native-tool options v2 may link an exact same-plugin account-catalog provider
with the same connection type. V2 separates `available`, `unverified` and
`unavailable`; v1 keeps its closed vocabulary. Catalog presence and names prove
no support. Exact provider-advertised support may be available; otherwise an
operator may check one exact account-visible candidate and tool contract.

This dedicated local-operator command uses explicit consent naming provider,
model and capability after disclosing fixed synthetic content and possible
charges. It is not an Agent Run or generic invoker. Kernel policy admits only
registered high-risk image/search providers, without synthetic plugin grants.
The host consumes one durable operation reservation before the typed provider
membrane. Duplicate identities never dispatch again; unsettled reservations
remain outcome-unknown across restart. No automatic retry, fallback model,
user content, profile mutation or grant is permitted.

The host validates the exact contract response; the provider must establish
actual native tool execution, not merely HTTP/text success. Only metadata-only
terminal receipts persist; image bytes and search text are discarded. Success
binds provider/plugin, manifest/runtime revision, contract, model, connection
binding digest and lifecycle event revision, and fixed test-template digest.
Canonical facts validate unchanged receipts across restart. They prove observed
compatibility, not current health, entitlement or authorization: aliases may
change, and normal invocation validation/failure rules remain. Transient failure
neither proves unsupported status nor revokes older compatible evidence.
Explicit `unavailable` provider metadata always wins.

Catalogs remain transient. Local receipt inspection repeats no network discovery
or paid probes during preparation/invocation. Source/connection changes invalidate
old evidence without deleting grants or silently changing saved selections.

### Two Closed Capabilities, Never A Generic Tool

Branespace admits exactly these independent high-risk capability packages:

| Purpose | Capability | Contract | Request | Response | Authority |
| --- | --- | --- | --- | --- | --- |
| Raster generation | `image.generate` | `image.generate.v2` | `image.generate.request.v2` | `image.generate.response.v2` | `image.generate.authority_scope.v2` |
| Provider-mediated Web search | `web.search` | `web.search.v1` | `web.search.request.v1` | `web.search.response.v1` | `web.search.authority_scope.v1` |

`ai.branespace.core.tools` stewards both inert ADR-117 packages. Stewardship
grants no provider, routing, compatibility, selection, invocation, or
authority. There is no `provider.tool`, `tool.invoke`, arbitrary tool name,
provider JSON passthrough, function schema, or generic capability invoker.

Both requests carry one exact host-bound requested model id. For an independent
Web-search provider, that field names the provider-owned, versioned search
target selected in the profile; it does not claim that the provider owns or
implements the separately selected leaf model. Image generation
accepts one bounded non-empty prompt and one safe normalized output display
name whose `.png`, `.jpg`, `.jpeg`, or `.webp` suffix selects the required
response media type. Web search accepts one bounded non-empty query and an
explicit source limit from one through eight. Routing, provider id, connection,
credentials, authority, Run, Move, destination, and persistence are never
request fields.

An image v2 success contains exactly one non-empty PNG, JPEG, or WebP draft as
`data_base64_chunks`. It has at most eleven non-empty canonical padded RFC 4648
chunks. Each encoded chunk is at most 1,048,576 ASCII characters and decodes to
at most 786,432 bytes; their ordered decoded aggregate is at most 8,388,608
bytes. Its safe display name, closed media type, decoded byte count, media
signature, and `sha256:` digest must all agree with the exact joined bytes.
The immutable v1 package remains a single canonical-base64 field bounded to
786,432 decoded bytes and is not widened in place. A Web-search success
contains one bounded non-empty answer and one to eight ordered, unique source
records. Each record contains only a bounded normalized HTTP(S) URL without
credentials or fragment and a bounded title. Raw page bodies, cookies,
headers, scripts, provider request ids, provider tool-call objects, and private
diagnostics are excluded.

Every response includes the exact provider id, provider plugin id, request
schema, and response schema in a closed provider trace. The host validates the
request before provider execution and the response before accepting success.
Provider protocol translation remains plugin-local.

### Authority Is Separate And Exact

Every active provider for either capability contributes one matching exact
authority descriptor with provider id, provider plugin id, provider class,
conservative data-egress class, and connection type. Core derives a separate
closed scope for the capability and exact model. The durable grant key remains
the ordinary exact caller, capability, risk, schema id, and canonical scope
digest.

An `image.generate` grant cannot authorize Web search, model inference,
computer execution, or a later provider/model. A `web.search` grant cannot
authorize image generation or arbitrary URL fetching. Existing model and
conversation-context grants are necessary for their own disclosures but do
not substitute for either tool grant. Onboarding and profile selection never
grant authority.

The trusted Shell may inspect, explicitly grant, and revoke the exact required
set derived from one prepared profile. The client supplies no raw scope,
provider classification, risk, connection type, caller, or digest. Granting
does not start a Run or invoke a provider. Revocation is independently
persistent and does not revoke unrelated model, context, image, search, or
computer authority.

Each Agent invocation creates one just-in-time ADR-123 Move for its exact bound role.
The Move and ordinary capability facts retain metadata-only intent and terminal
provenance; prompt, query, image bytes, answer, sources, provider bodies, and
secrets do not enter generic durable facts. A provider and Engine perform no
automatic retry when dispatch or external effect cannot be proven. Unknown
provider custody is never converted to success or safe failure.

### Additive Conversation Profiles Bind Explicit Roles

The generic `agent.run.sequential.trusted_host.v1` and generic contextual v1 profiles remain live and byte-exact for
their already-admitted CLI/HTTP callers. ADR-147's conversation-v1 profiles retain first-published bytes solely for
historical validation; their request schemas keep the original non-empty unpadded prior-message rule. Free form uses:

| Accepted artifacts | Current execution/contract profile | Semantic profile | Request schema |
| --- | --- | --- | --- |
| none | `agent.run.sequential.conversation_tools_trusted_host.v4` | `agent.run.semantics.sequential.conversation_tools_trusted_host.v4` | `agent.run.request.sequential_conversation.v2` |
| one or more | `agent.run.sequential.conversation_contextual_tools_trusted_host.v5` | `agent.run.semantics.sequential.conversation_contextual_tools_trusted_host.v5` | `agent.run.request.sequential_conversation_contextual.v3` |

Request-schema v2 preserves every corresponding v1 field, closure, bound, authority, and lifecycle rule except that
prior-message text may be any non-empty string, including leading or trailing whitespace and whitespace-only text. It
does not change the current submitted goal or make history operative.

Both current profiles retain ADR-147's exact model, optional Memory, computer,
conversation, workspace, presenter, and companion-provider boundaries. It adds
only two independently bound roles:

```text
agent.run.image_generation_provider -> image.generate.v2
agent.run.web_search_provider        -> web.search.v1
```

Each role seals one exact provider id, provider plugin id, model id, contract, artifact, authority descriptor, and
connection classification. The standard preset prefers a compatible exact tool route owned by the selected
model-provider plugin. When no such route is ready, it may select an independent provider only if exactly one provider
exposes exactly one ready provider-owned target for that capability. It does not infer compatibility from the
leaf-model name, copy the leaf-model id into another provider, or choose among multiple independent routes. An absent,
unconfigured, incompatible, or ambiguous optional role is omitted from automatic managed-standard selection so
ordinary model/Memory/computer chat remains usable; it is never silently mapped to `model.infer` or computer execution.
Once an exact role is bound, later credential loss makes that preset unavailable and never deletes or substitutes the
stored role.

Current managed-standard configuration uses preset family `agent.run.composition_preset.sequential_trusted_host.v4`,
mapped only to the text-v4/contextual-v5 pair. Only ADR-146's deterministic managed default may gain a newly ready absent optional role or
upgrade from historical family v2 or v3. Upgrade waits until every exact bound Agent, model, Memory, computer, image, and
search provider is current and runtime-ready, then compare-and-swap replaces the managed record and default through
canonical events. It never rewrites a historical row, mutates an equal-shaped custom or null-tool opt-out, exposes
secret or provider identity, grants tool authority, or authorizes retry.

Tool-capable `agent.run.sequential.conversation_tools_trusted_host.v2` and
`agent.run.sequential.conversation_contextual_tools_trusted_host.v2` retain exact image-v1/Web-search-v1 bindings;
`agent.run.sequential.conversation_tools_trusted_host.v3` and
`agent.run.sequential.conversation_contextual_tools_trusted_host.v3` retain exact image-v2/Web-search-v1 bindings.
Those four execution, semantic, and contract profiles, the conversation-v1 pair, contextual v4, and preset families v2/v3 are
immutable historical coordinates. They are absent from live source registration and cannot satisfy provider
compatibility, preset availability, new binding, preparation, or dispatch. A separate read-only validator may
recognize an existing durable record only from its complete exact historical package coordinates; doing so confers no
current authority. Core never mixes a historical component with the current text-v4/contextual-v5 pair.

The Engine alone interprets and decomposes the current goal, determines causal
tool need, supplies bounded prompts/queries, consumes typed observations,
verifies and replans. Core detects no picture/search words, synthesizes no tools,
chooses no queries, rewrites no prompts and infers no intent. The Engine gets
only typed callbacks, never a registry, provider id, service locator or generic invoker.
Prior conversation, Memory, artifacts, roles and earlier results remain evidence;
they cannot independently trigger search, images, retry, mutation or publication.
Only the current submitted user turn is operative.

### Provider Compatibility Is Explicit

An account model listing proves only that an id exists for that account. Model
name prefixes, family substrings, pricing pages, text-inference success, or
provider defaults never prove support for either capability. A provider owns
the bounded compatibility declaration for each exact capability/model pair and
must reject a declared unsupported pair before sending content. Unverified
pairs admit only the explicit synthetic check above.

An independent Web-search provider declares support for its own exact search
targets/contracts, never importing or enumerating leaf-provider models. Core
binds that target; the Engine receives only the typed callback. An Ollama leaf
and Brave search retain separate providers, connections, grants, effects and provenance.

For either same-provider or independent routes, provider compatibility alone
does not make a connection-bound option ready. The host also resolves the exact
activated connection-type owner, its exact available global default, and the
presence of every secret requirement declared by that type. This is a
non-authorizing availability check: it never reads a secret value, returns a
ref, passes connection data to the Engine, or repairs an incomplete connection.

An official provider may implement both capabilities through a provider-native
multi-output API internally, but it exposes only the selected public contract
per invocation. One public `image.generate` invocation forces at most one
provider-native image-generation call. Image dimensions remain provider-local,
not a Core request field; the initial official provider fixes its request to
1024 by 1024 pixels so output and cost remain bounded before response
validation. One public `web.search` invocation may
perform at most eight provider-internal search, page-open, or page-find actions
under one explicit built-in-tool budget; those internal actions do not become
additional Branespace capabilities, Moves, or grants. A provider may consume a
bounded provider stream internally for transport liveness, but intermediate
events and partial payloads do not cross the plugin boundary. It returns only
the final bounded typed result, with no unrelated model output or
provider-native tool object. Provider-specific endpoint paths, parameters,
SDKs, citations, image blocks, safety metadata, and source extraction stay in
the plugin.

### Image Bytes Converge At Existing Artifact Publication

Core retains validated image bytes in Run-scoped custody. Only the safe display
name, media type, size, and digest cross the worker callback as Engine evidence.
The Engine receives no object-store handle, data URL, artifact id, path, or
publication authority.

Only successful Run settlement admits drafts to ADR-144/147's bounded all-or-none
artifact transaction; bytes become durable only there. Cancellation, denial,
invalid output, failed settlement or publication publishes nothing. Published
images follow ADR-145 context, preview, download, retention and explicit next-turn
exclusion rules, without a special browser artifact universe.

The native-image source may publish one validated image of at most 8,388,608 bytes.
ADR-144's generic limits remain 786,432 bytes per draft and 2 MiB aggregate;
computer/workspace limits and independent-source contracts/validation stay exact.

### Search Results Are Bounded Untrusted Evidence

Only validated answers and ordered source records reach the live Engine as
untrusted evidence; final responses may include ordinary Markdown links. URLs
confer no browser, network, computer, instruction, citation-correctness or truth
authority. Core neither fetches, executes, silently enriches nor stores them in a
new source database. Conversation truth records what the Agent said, not proof
of linked claims. A durable research-source/citation graph requires separately
admitted ownership and a contract.

## Alternatives Considered

| Rejected alternative | Reason |
| --- | --- |
| Pass provider tools through `model.infer` | Old contracts and grants would silently gain effects, output types, custody and costs; generic callers would receive provider-specific ordering and parsing. |
| Let the Engine import provider code or invoke any capability | Bypasses Core contracts and authority, giving one plugin ambient reach into present and future providers. |
| Use trusted-host programs for every image and search | Not equivalent to the selected native service; requires broader computer authority and obscures provider/model egress and provenance. |
| Add one generic provider-tool contract | Raster bytes and search evidence differ in validation, authority, custody and persistence; an open name/payload map becomes unbounded plugin RPC. |
| Infer support from names or account catalogs | Names and availability change independently of endpoint/tool compatibility; false positives disclose content before discovering the mismatch. |

## Consequences

A compatible model in an ordinary durable Agent conversation can use native raster generation and bounded
provider-mediated Web search. Core remains outside prompt routing; the Engine gains no ambient capability access.
Raster bytes reuse durable artifacts and Shell previews; search evidence stays bounded and explicitly untrusted.

The cost is additive image v2/Agent identities, exact grants and roles, compatibility evidence, Run-scoped image custody
and typed observations; predecessors remain readable. Audio, video, file search, code interpreters, browser automation,
arbitrary functions, source archives, citation graphs, parallel tools and generic discovery remain out.
