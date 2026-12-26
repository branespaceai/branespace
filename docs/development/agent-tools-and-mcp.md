# Agent tools, MCP, and OAuth

This guide describes the current R&D implementation. It has focused local
verification and disposable worker rehearsals, without release qualification.
Use compatible Core, Agentic Engine, and model-provider source versions
together; a separately installed release needs its own update.

## Set up a tool Profile

1. Open **System → Settings → Connections → Add connection**. The single grid
   contains saved accounts, providers and MCP servers. Follow **Service →
   Connection details → Review → Finish**. Choose the MCP connection type,
   enter its name and Server URL, and supply its authentication choice or token.
   Advanced plugin settings remain available as JSON, but ordinary endpoint
   entry uses a field. Finish saves the connection and MCP source together in
   the guided flow, then opens **Sign-in and tools**. These are two durable
   commands: a failed source save keeps the proven connection and offers an
   explicit retry without creating another connection.
2. **Sign-in and tools** has two stages for OAuth, **Sign in** and **Tools**.
   Other connections begin at **Connection method**. Review the service, client,
   permissions and optional refresh access before signing in.
   Static bearer connections use a saved secret reference and a separate
   recipient review. Credentials are never Profile settings or prompt text.
   Returning from the provider refreshes local sign-in status automatically.
   After sign-in, confirm the gateway if a current choice is needed. With saved
   access, choose **Discover tools**. For first-time access, **Allow access and
   discover tools** saves the grant, checks its scope, and reads the tool list.
   A rejected discovery shows the reason and any diagnostic code Core recorded.
   Reopen this flow with the row's **Setup**
   action. **Details**, **Edit**, and confirmed **Delete** manage that same row.
3. Create or edit an **Agent** in **Profiles**. Choose the engine and model.
   When both support file input with tools, the default is **Text and files**.
   You can change **Input support** before saving. Select typed tools and MCP
   tools in **Tools & connections**, review any changed definitions, and save
   the Profile.
4. Review the Profile's required permissions. Select that Profile in a
   conversation, set its Run limits, and submit your request.

If a saved text-only Profile lists a file but cannot inspect it, expand
**Worked for…** on the reply and choose **Set up file inspection**.
The editor selects **Text and files**. Choose **Review changes**, then
**Save and review permissions**. After reviewing access, retry your request.

Installation, sign-in, and catalog discovery do not automatically select tools
or authorize a Run. A running Run keeps its original finite tool selection.
When you send a message or choose **Review current permissions**, the Shell
refreshes selected MCP catalogs whose evidence has expired or is close to expiry,
using only catalog access already granted. An unchanged catalog preserves the
saved Profile, tool selections and permissions; no re-save is needed. Changed
definitions, missing access or an uncertain refresh stop that attempt with
recovery guidance. Opening a page or an automatic permission-status check does
not discover tools, and a refresh never extends an already prepared Run.
Compatible Profiles can also use Memory, computer actions, native image
generation and Web search. Contextual Profiles retain explicit artifact inputs
and generated-artifact publication.

### Image and Web model discovery

In the Profile's **Tools & connections** step, **Fetch image and Web tools**
reads configured providers' catalogs. OpenAI choices come from the account's
live model list, with a short process-local cache; they are not a maintained
native-tool model-name list. Account visibility alone does not prove tool support.

Choose a model marked **Compatibility not checked**, then explicitly choose
**Check compatibility**. This sends one potentially billable request with fixed
test content, never your Profile or conversation. Image and Web support are
checked separately. A validated result enables that exact selection; saving and
authorizing the Profile remain separate steps. A successful check survives Core
restart for the same connection, plugin release and contract. Changing those
dependencies requires a new check, but catalog refresh does not revoke grants.

An unknown check outcome is not retried automatically. Fetch choices later to
see whether the original check completed. Connection, quota and transport
failures do not establish that a model is unsupported. The image check discards
its generated output; it does not add an artifact to your conversation.

Ollama discovers local model capabilities from live model metadata. Repeated
discovery reuses unchanged digest-scoped metadata; actual invocation still
checks the local runtime. Its vision capability describes image input, not
image generation. Anthropic and Gemini connection scaffolds currently have no
execution/discovery runtime and therefore supply no executable native choices.

### OAuth client setup

For a new MCP URL, choose **OAuth**, then **Save and set up sign-in**. Choose
**Read sign-in settings** to prepare Branespace’s public client when the issuer
supports it. To choose another client method or set a fixed permission limit,
select **Customize the client or limit account permissions** before reading
the settings. Otherwise, choose account permissions at the provider.
Review the client identity and choose **Save and use this client**, or
**Register and use this client** when creating a client at the service. A compatible
saved client skips client creation. Confirm the client and metadata adapter,
review the public metadata lookup, then choose **Open sign-in page**. Finish
consent at the provider. Exact signed reviews are available under **Technical
details** when the Shell shows a summary.

After sign-in, **Allow access and discover tools** reads the catalog for this account.
If catalog access is already allowed, choose **Discover tools**. A failed request
shows its diagnostic code. Reopening setup puts an older failure under
**Previous discovery**. Once tools are available, pick a Run Profile and choose
**Choose tools** to open its tools step with this account selected. Select the
tools you need, then **Save and review permissions** to review the saved profile.

Providers such as Cloudflare can omit named scope lists; Branespace represents
that as an empty requested set: choose permissions in the provider's consent
flow, and Branespace records the exact returned set for the new sign-in. Named
requests still reject unrequested scopes, and refresh must preserve the saved
set exactly. Scope lists support up to 512 tokens within the existing message
size limits. Branespace never invents scope strings. Tokens remain in the
secret vault; a registration response cannot silently change the callback or
request a confidential client secret.

The initial URL flow supports public HTTPS metadata, one advertised issuer,
RFC 7591 public registration, PKCE S256 and issuer-bound callbacks. It does not
claim compatibility with every OAuth service. Pre-registered plugin and local
operator clients remain supported. A registration whose response was lost is
shown as uncertain and is never automatically repeated, including after restart.
See [OAuth URL onboarding](oauth-url-onboarding-proposal.md) for implementation
and verification notes under Accepted [ADR-005](../adr/decisions/governance/ADR-005-settings-connections-secrets-and-oauth.md).

### Sign-in recovery and development updates

**Sign-in result unconfirmed** means Core could not confirm the outcome of the
sign-in or credential refresh. Choose **Check sign-in result** to reconcile the saved attempt.
This never resends an authorization code or token request. If no usable result
can be recovered, the wizard offers **Sign in again** for a new reviewed attempt.
Use the refresh button beside the sign-in status to check it again. Open
**Manage sign-in** to sign in again, edit client settings, or disconnect this
device. **Continue to tools** opens tool setup. When the current catalog
includes a count, it appears beside that action.

OAuth credentials are opaque: Core and MCP Gateway accept bounded, visible ASCII
tokens, including colon-separated tokens, without decoding or changing them.
Whitespace, control characters, non-ASCII characters, and oversized credentials
remain rejected. This validation applies at token receipt, credential release,
and HTTP dispatch; it does not grant access or weaken exact recipient checks.

**MCP Gateway 0.1.7** reads every catalog page and excludes tools with input
constraints it cannot represent. Compatible tools remain available, including
when another tool uses a regular expression. Every advertised tool counts
toward the catalog limit. Duplicate identities, incomplete pagination, or a
nonempty catalog with no usable tools reject discovery. An HTTP 401 or 403 now
produces the diagnostic code `authorization_required`.
An already activated gateway uses a saved runtime artifact. Replace and activate
the plugin through its normal lifecycle, then restart a source-development Core
with the same home and catalog roots. Restarting alone does not update that
saved plugin copy. A previous uncertain sign-in is preserved and needs a new
sign-in after recovery has been checked. No conversation deletion is needed.
After updating the gateway, use **Connection method → Connection options →
Confirm gateway choice**, then review catalog access again. This updates the
gateway selection without clearing the connection or repeating a ready sign-in.

## Remember a tool approval

For ordinary messages, select the Profile and press **Send**. Branespace uses
its saved permissions without a separate **Allow this Run?** dialog. Each tool
still needs its own action approval or a matching remembered choice. Finite
typed-read allowances and response filters retain their initial review.

Choose how long the approval should last. The review shows only eligible choices.

| Choice | What later calls may do |
| --- | --- |
| Allow once | Execute this exact reviewed call. |
| Allow for this request | Reuse this tool and source until the current prompt finishes. |
| Allow all for this request | Use the listed MCP tools on this connection until the current prompt finishes. |
| Always allow for this conversation | Use this exact eligible tool again in this conversation and Profile. |
| Allow all for this conversation | Use the listed MCP tools on one connection across messages in this conversation and Profile. |
| Approval details → Remember for this Profile | Use this exact MCP tool and connection in other conversations that select this Profile. |
| Deny | Refuse this call without dispatching it. |

When a Profile selects two or more tools on one MCP connection, the Web Shell
lists them and flags tools that may make changes. For example, if the list
contains search and update, **Allow all for this conversation** lets both work
across messages here. Check the list carefully. Later calls may use different
arguments, including updates or deletions. Adding a tool requires a new review.
For one tool, choose **Always allow for this conversation**.

SDK execution-context typed tools with v2 bindings and no connection authentication
support single-tool request and conversation approval. Other typed tools retain
individual approval or a finite read allowance. Grants, argument validation,
Run limits, OAuth readiness and current provider checks still apply. Changes
to a tool definition, authority, connection, model or provider require fresh consent.

Conversation and Profile choices persist locally. In **Settings → Profiles**,
open the Profile's details, expand **Remembered approvals** and select
**Refresh remembered approvals**. You can revoke a choice even if the tool is
no longer available. Revoking a group withdraws that choice for the whole list.
Separate approvals, past Run records and already admitted calls stay intact.

If a required initial review expires before you approve it, the conversation
explains that the Run did not start. Send a new message when you are ready;
Branespace does not resubmit an expired or uncertain request automatically.

## Approve a finite set of typed reads

A typed tool may declare either individual approval or a finite read allowance.
For the latter, the conversation's Run details show an argument editor and
maximum call count for each selected tool. Enter the exact allowed argument
objects. The initial review shows the host-materialized requests, their
destinations, call limits, and deadline.

Only those requests may run under that approval. An unlisted request, expired
allowance, or exhausted call count cannot create a tool effect. There are at
most 32 listed requests and 32 allowed calls across the Run. This mechanism
does not turn arbitrary MCP tools into trusted read-only operations.

## Optional response filters

Optional response filters are available in the conversation's Run details.
Enable **Filter this response**, then enter the installed filter provider IDs
in order. Core shows the exact operators in the initial review. The link-filter
example uses `ai.branespace.provider.public_text_link_filter.default`.
Filters transform final response text after model and Memory processing;
generated artifacts retain their existing publication rules. A required filter
failure withholds the conversation text while keeping the completed Run and its
tool receipts inspectable. Filters are explicit per Run and never replayed from
saved answers. In the CLI, use `--response-construction` and repeat
`--response-operator PROVIDER_ID` in the desired order.

## CLI

All commands use an explicit local home. Commands that resolve providers also
need `--plugin-source-root` for each catalog in the chosen source composition.
Use `--help` on the exact command for required selectors. Setup changes and Run
consent use the controlling terminal, while the Run prompt comes from stdin.

Use the same home and source roots as the running Core. The examples below use
the [explicit plugin workspace](plugin-workspace-and-local-registry.md), with
MCP Connections and MCP Gateway installed and activated from their independent
repositories. OAuth also requires Core Connection Authorization. Existing
Core-local installations need the workspace guide's replacement and activation
steps before using the new paths.

```sh
export BRANESPACE_CORE=/absolute/path/to/branespace
export BRANESPACE_PLUGINS=/absolute/path/to/branespace_plugins
export BRANESPACE_DEMO_HOME=/absolute/path/to/existing-home

branespace agent-tools remote-sources list --home "$BRANESPACE_DEMO_HOME"
branespace agent-tools remote-clients list --source SOURCE --connection CONNECTION \
  --home "$BRANESPACE_DEMO_HOME" \
  --plugin-source-root "$BRANESPACE_CORE/plugins" --plugin-source-root "$BRANESPACE_PLUGINS"
branespace agent-tools catalog-grant-requirement show \
  --source SOURCE --connection CONNECTION \
  --home "$BRANESPACE_DEMO_HOME" \
  --plugin-source-root "$BRANESPACE_CORE/plugins" --plugin-source-root "$BRANESPACE_PLUGINS"
branespace agent-tools refresh --source SOURCE --connection CONNECTION \
  --home "$BRANESPACE_DEMO_HOME" \
  --plugin-source-root "$BRANESPACE_CORE/plugins" --plugin-source-root "$BRANESPACE_PLUGINS"
```

`remote-clients select` explicitly chooses a client. The catalog grant has
`authorize` and `revoke` commands. `grant-requirements list`, `authorize-all`,
and `revoke` inspect and manage the saved Profile's exact permission scopes;
they require its current revision and the same Run limits used for execution.

```sh
branespace agent-sessions run-tools SESSION_ID \
  --home "$BRANESPACE_DEMO_HOME" \
  --plugin-source-root "$BRANESPACE_CORE/plugins" --plugin-source-root "$BRANESPACE_PLUGINS" \
  --preset-id PROFILE_ID --preset-revision PROFILE_REVISION \
  --idempotency-key UNIQUE_REQUEST_ID \
  --computer-allowance 4 --delegation-lifetime-seconds 600 \
  --exact-executable /usr/bin/env per_operation < prompt.txt
```

For a Profile with finite typed reads, add `--read-request-set reads.json`.
The JSON array contains one entry for each selected delegated-read binding,
in Profile order. Arguments contain ordinary input fields; the host supplies
fixed contract fields:

```json
[
  {
    "binding_id": "00000000-0000-4000-8000-000000000001",
    "maximum_call_count": 2,
    "arguments": [{"document_id": "selected-document"}]
  }
]
```

The terminal prints exact one-time, conversation, and Profile approval phrases.
Remembered consent cannot be created by a noninteractive approval flag.

```sh
branespace agent-tools remembered-approvals list \
  --profile PROFILE_ID --home "$BRANESPACE_DEMO_HOME"
branespace agent-tools remembered-approvals revoke CONSENT_ID \
  --profile PROFILE_ID --expected-revision 1 --home "$BRANESPACE_DEMO_HOME"
```

OAuth commands are under `branespace connections oauth`: `connect`,
`reauthorize`, `show`, `reconcile`, and `disconnect`. Connect and reauthorize accept an explicit source and connection;
typed integrations use `--consumer-class typed_capability` with their provider
as `--source`. `--allow-refresh` adds refresh permission to the review. The
configured `--core-port` must match the running local Core and client registration.

## Results and recovery

Tool receipts remain inspectable from their conversation and Run after refresh
or process restart. Known failures can return a bounded limitation to the model;
some failures disable the affected tool or stop later tool calls. An uncertain
external effect remains `outcome_unknown`: Core withholds unsupported success
claims and does not automatically resend it.

OAuth `show` is a local status read. `reconcile` can finish an already validated
local publication; it does not resend an uncertain token request. Disconnect
withdraws local use and cleans up saved credential bundles. It does not claim
that the remote service revoked its authorization.

## Plugin authors

Typed tools contribute an exact capability contract, request/response
projection, policy, provider declaration, and runtime sidecar. Plugins own their
tool names, arguments, result schemas and business logic. The generic SDK does
not interpret SQL, CRM operations or other application languages. Existing
local/secretless and OAuth typed reads remain supported. An optional execution
context adds effectful tools and declared host services; it does not replace
existing CRUD or sandboxed-view contracts. Legacy static-secret typed contexts
remain outside this slice. Remote MCP supports anonymous, static-bearer, and
OAuth connections under its separate contract.

### Declaring an execution context

Add an `execution_context` to the existing `AgentToolContractFamily` declaration:

```python
"execution_context": {
    "schema_id": "agent.tool.execution_context.v1",
    "schema_version": 1,
    "host_services": [],
}
```

The handler receives `(request, context)` and returns its ordinary declared
capability response. The host materializes fixed fields and caller authority;
only the selected argument projection reaches the model. An empty service list
is valid: an arbitrary plugin tool need not depend on records. Registered policy
still defines risk, effects, egress and approval. This local context does not
grant an ambient network or credential channel.

The public protocol is
`branespace.plugin_api.runtime.agent_tool_execution_context_v1.AgentToolExecutionContextV1`.
After determining the outcome, call `context.complete(receipt)` exactly once,
then return the normal response. For example, a confirmed successful write uses:

```python
context.complete({
    "settlement": "succeeded",
    "effect_certainty": "confirmed",
    "failure_kind": None,
    "recovery": "engine_may_replan",
    "diagnostic_code": None,
})
```

Use `no_effect` for a completed read or a known failure before any effect. The
closed failure and recovery values come from the tool observation contract;
do not invent labels or claim a known outcome after losing the response. A
missing or invalid acknowledgement, or an exception after dispatch, preserves
uncertainty. An invalid result cannot conceal a host-confirmed write. The
receipt is a provider contract claim under the installed-plugin trust model,
not independent proof of what arbitrary Python code did.

The context permits at most 64 service calls, with bounded JSON payloads, on
its invocation thread. It expires when the callback ends and cannot be saved,
transferred to a background task, or reused. There is no service discovery or
generic capability dispatch through this object. The host seals new v2 saved
bindings to the context declaration and each exact service fingerprint; old
v1 bindings remain valid on their original path. A changed source or service
binding requires a fresh tool selection and permission review.

### Optional canonical record access

Plugins that need their canonical records can declare the existing record
owner as one finite host service:

```python
"host_services": [{
    "service_id": "domain.records.service.v1",
    "scope": {"record_access": [{
        "record_type_id": "your.plugin.contact.v1",
        "operations": ["describe", "query", "read", "create", "replace", "tombstone"],
    }]},
}]
```

Use only declared record types owned by the providing plugin; declare only the
operations needed. At runtime,
`branespace.plugin_api.runtime.domain_records.service_v1.DomainRecordServiceV1(context)`
provides those methods. `describe()` supplies schemas; `query()` supplies bounded
summary pages; `read()` retrieves exact documents. Replacements and tombstones
require the current revision. The host supplies action identities and verifies
the selected source, current authority and permissions. Agent tool permission
alone grants no record access. Core-local and remote authoritative routes reuse
their existing owners. If a service can use a remote authority, the tool must
declare a conservative egress policy that covers it.

Application filters, record relationships and operation languages belong to
the plugin. CRM and ERP demonstrate schema/select/insert/update/delete tools
over this service, including explicit bounded paging. They do not implement
arbitrary SQL, joins or atomic multi-record transactions in Core. A separate
tool can expose an entirely different interface through the same SDK.

### Trying CRM and ERP from source

The source implementations are Simple CRM **0.6.0** and Simple ERP **0.4.0**.
Replace and activate their installed releases through the normal plugin
lifecycle, then restart the source-development Core and Shell. A source edit or
restart alone does not replace an installed immutable plugin artifact. Do not
remove your home or recreate conversations. These source versions have focused
R&D verification, not release qualification.

In **Settings → Profiles**, edit the Agent used by the conversation and add
`crm_dml` and/or `erp_dml` from **Tools & connections**. Save, review the Profile's
required permissions, and review individual tool operations when requested.
The plugin's selected record authority must also be configured and authorized.
The Agent can discover each plugin's current schema through the tool before
reading or editing records. Query continuations are explicit, updates replace a
single complete document with its current revision, and deletion is logical.

Semantic particles have separate requirements from Agent tools. A plugin may
show **Local records: Ready** while **Semantic indexing** or **Conversation
relevance** still says **Permission needed**. Review those exact permissions in
the plugin settings; a record's presence in CRUD does not prove it was embedded
or admitted to the conversation's relevance query. Conversation notices now
identify unavailable sources and link to existing permissions/indexing recovery.
They do not grant access or hide particles from other working sources.

A successful local `crm_dml` SELECT now returns a separate bounded
`presentation_json` field under the new `crm.records.dml.v3` contract. Its
installed v4 view offers an interactive chart and sortable table in Related.
The source snapshot is capped at 50 returned rows, 12 scalar columns and 24 KiB,
with omitted columns and partial coverage shown. SELECT still creates no CRM
report record. Explicit `report` operations and their existing v3 views remain
available. Earlier SELECT turns cannot acquire a chart retroactively: their
raw results were ephemeral. Run a fresh selection after updating the plugin
and refreshing its exact saved Agent tool binding.

The mechanism is generic: an installed contextual view declares
`bridge_version: 4`, empty record/operation access, and `tool_result_access`
with its own provider, capability, exact contract reference and top-level
response field. The field is empty to decline a view, or a JSON object string
of at most 32 KiB. Core retains only that admitted field after proved successful
settlement from a secretless local typed execution-context tool. It offers
content-free metadata in the same conversation; consent and current renderer,
source and conversation checks precede `context.read`. V4 permits no selectors,
record browsing, writes or remote-result retention. No chart vocabulary enters
Core, and a presentation failure never changes tool settlement or retries a call.

The local-vector provider's new recipe blends 70% word/bigram TF-IDF cosine and
30% embedding cosine in separately normalized blocks. Literal phrase windows
can nominate candidates missed by ANN. Its new immutable ranking identity
requires a fresh projection generation; lowering a slider cannot upgrade an old
index. This R&D change does not alter model input preprocessing or indexing
scheduling. The Shell labels the existing cosine cutoff “Minimum relevance”.

The new workspace and contextual views use plugin-owned Solid/Kobalte builds
with a pinned copy of `brane_uikit`. They follow effective Shell appearance
changes without remounting the editor or losing a draft. Other plugin authors
remain free to use their own interface implementation.

Public leaves include `branespace.plugin_api.contracts.agent_tools_v1`,
`branespace.plugin_api.contracts.model_infer_tools_v1`,
`branespace.plugin_api.runtime.agent_run_provider_context_v2`, and the
`connection_authorization_oauth_v1` contract and `connection_authorization_v1`
runtime leaves. These are bounded values and host-supplied protocols, not a
generic capability dispatcher. Do not import application services or private
custody implementations.

The governing architecture decisions are [ADR-014](../adr/decisions/agents/ADR-014-agent-tool-broker-mcp-media-and-files.md)
and [ADR-005](../adr/decisions/governance/ADR-005-settings-connections-secrets-and-oauth.md), with exact wire schemas in the `branespace.plugin_api` contract leaves above.
The [security policy](../../.github/SECURITY.md) describes the current trust model.
