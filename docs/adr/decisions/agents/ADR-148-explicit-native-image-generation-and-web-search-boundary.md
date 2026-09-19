# ADR-148: Explicit Native Image Generation And Web Search Boundary

Date: 2026-08-29

## Status

Accepted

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

`model.infer.v1` is intentionally text-only and owns no tools. Passing a provider-native `tools` array through that contract would hide additional network effects, output types, authority, cost, and provenance behind an old
grant and an old digest. Letting the Agent call a provider SDK directly would
instead bypass Core routing, policy, connection custody, contract validation,
and Moves.

Image generation and Web search also have materially different results. One
returns bounded binary content that may become a durable artifact; the other
returns bounded untrusted external evidence. A single generic provider-tool
envelope would erase those differences and become an ambient extension point.

The admission gate is met. An ordinary conversation and the OpenAI provider
are concrete consumers; the change introduces new public contracts, exact
authority, Agent roles, profile identities, egress, and artifact custody.
Deferral, hidden provider tools, trusted-host reconstruction, and two explicit
capabilities have materially different safety and portability tradeoffs. The
choice is independent of one prompt, model family, endpoint, or provider.

## Decision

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

Each invocation creates one just-in-time ADR-123 Move for its exact bound role.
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

The Agentic Engine alone interprets the current user goal, decomposes it,
chooses whether either role is causally necessary, supplies its bounded prompt
or query, consumes typed observations, verifies the result, and replans within
the Run. Core does not detect picture/search words, synthesize provider tools,
choose queries, rewrite prompts, or infer intent. The Engine receives only the
two typed callbacks, not a capability registry, provider id, service locator,
or generic role invoker.

Prior conversation, Memory, accepted artifacts, available roles, and earlier
tool results remain context and evidence. They cannot independently trigger a
new search, image, retry, mutation, or publication. The current submitted user
turn remains the sole operative goal.

### Provider Compatibility Is Explicit

An account model listing proves only that an id exists for that account. Model
name prefixes, family substrings, pricing pages, text-inference success, or
provider defaults never prove support for either capability. A provider owns
the bounded compatibility declaration for each exact capability/model pair and
must reject an unsupported pair before sending content.

An independent Web-search provider instead owns one or more explicit search
target identities. Its compatibility declaration applies to that exact target
and contract; it neither imports nor enumerates the leaf provider's models.
Core binds the independently selected target and the Engine consumes only the
typed callback, so an Ollama leaf model and a Brave search target remain two
separate providers, connections, grants, effects, and provenance chains.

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

After successful Run settlement, Core merges each generated image draft with
the same bounded all-or-none artifact publication transaction governed by
ADR-144 and ADR-147. The exact bytes become durable only there. Cancellation,
denial, invalid output, failed Run settlement, or publication failure publishes
nothing. A published image then follows ADR-145 context, preview, download,
retention, and explicit next-turn exclusion rules without a special browser
artifact universe.

This specialized native-image source may publish its one validated image of at
most 8,388,608 bytes. It does not widen ADR-144's generic provider-authored
artifact-draft limits of 786,432 bytes per draft and 2 MiB aggregate, or any
computer/workspace output limit. Those independent sources keep their exact
contracts and validation paths.

### Search Results Are Bounded Untrusted Evidence

The Web-search callback returns only its validated answer and ordered source
records to the live Engine worker. The Engine treats both as untrusted evidence
and may include ordinary Markdown links in its final response. URLs confer no
browser, network, computer, instruction, citation-correctness, or truth
authority. Core does not fetch, execute, persist as a new source database, or
silently enrich them.

The completed conversation message remains ordinary conversation truth about
what the Agent said, not proof that a linked claim is true. A future durable
research-source or citation graph requires its own admitted ownership and
contract; it is not fabricated by this first bounded search capability.

## Alternatives Considered

### Pass Provider Tools Through `model.infer`

Rejected because old text-inference contracts and grants would silently gain
new effects, output types, provider custody, and cost. Tool order and output
parsing would also become provider protocol visible to generic callers.

### Let The Engine Import Provider Code Or Invoke Any Capability

Rejected because it bypasses Core contracts and authority and gives one plugin
ambient reach into every present and future provider.

### Use Trusted-Host Programs For Every Image And Search

Rejected because local programs are not equivalent to a selected provider's
native service, require broader computer authority, and obscure provider/model
egress and provenance.

### Add One Generic Provider-Tool Contract

Rejected because raster bytes and external search evidence have different
validation, authority, custody, and persistence. An open name/payload map would
be an unbounded plugin RPC protocol.

### Infer Support From Model Names Or Account Catalogs

Rejected because names and availability change independently from endpoint and tool compatibility. False positives disclose content before discovering the
mismatch.

## Consequences

A compatible model in an ordinary durable Agent conversation can use native raster generation and bounded
provider-mediated Web search without turning Core into a prompt router or the Engine into an ambient capability
client. Generated raster bytes reuse the durable artifact/Shell preview path; search evidence remains bounded and
explicitly untrusted.

The cost is additive image v2 and current Agent identities, exact grants and roles, compatibility declarations, Run-scoped
image custody, and typed observations while predecessors remain readable. Audio, video, file search, code interpreters,
browser automation, arbitrary functions, source archives, citation graphs, parallel tools, and generic discovery
remain out.
