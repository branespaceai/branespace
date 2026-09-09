# Agent tools, MCP, and OAuth

This guide describes the current R&D implementation. It has focused local
verification and disposable worker rehearsals, without release qualification.
Use compatible Core, Agentic Engine, and model-provider source versions
together; a separately installed release needs its own update.

## Set up a tool Profile

1. Open **System → Settings → Connections**. **Add MCP server** creates an
   anonymous or Bearer-token source. For OAuth, choose **MCP with OAuth** in
   **Plugin connections**, then **Add connection**. Give it a name and endpoint
   settings such as `{"endpoint":"https://your-service.example/mcp"}`.
   Choose the source's compatible MCP client explicitly and review catalog
   access before refreshing it.
2. For an OAuth connection, use its authorization controls to review the
   metadata request and then the exact
   service, client, permissions, and optional refresh access before signing in.
   Static bearer connections use a saved secret reference and a separate
   recipient review. Credentials are never Profile settings or prompt text.
3. In **Profiles → Create profile → Agent with tools**, choose the input support
   and load compatible model and tool options. Choose the exact
   typed tools and MCP tools for the Profile and save it. Refresh an expired
   catalog and explicitly review any changed selection before saving again.
4. Review the Profile's required permissions. Select that Profile in a
   conversation, set its Run limits, and submit your request.

Installation, sign-in, and catalog discovery do not automatically select tools
or authorize a Run. A running Run keeps its original finite tool selection.
Compatible Profiles can also use Memory, computer actions, native image
generation and Web search. Contextual Profiles retain explicit artifact inputs
and generated-artifact publication.

## Remember an MCP approval

The first tool-operation review offers:

| Choice | What later calls may do |
| --- | --- |
| Allow once | Execute this exact reviewed call. |
| Allow for this conversation | Use this exact MCP tool and connection again in this conversation and Profile. |
| Remember for this Profile | Use this exact MCP tool and connection in other conversations that select this Profile. |
| Deny | Refuse this call without dispatching it. |

The two remembered choices cover future arguments to that tool. For example,
five updates through the same selected MCP tool can run after one remembered
approval. A different tool or connection needs its own approval. The initial
Run review, required grants, argument validation, Run limits, OAuth readiness,
and current provider checks still apply. A changed tool definition, authority,
connection, model, or provider identity requires fresh consent.

Remembered choices are durable local records. Open **Profile permissions →
Remembered MCP approvals** to inspect or revoke them, including approvals for
bindings that are no longer available. Revocation prevents new admission; it
does not undo a call already admitted or rewrite past Run evidence.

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

```sh
branespace agent-tools remote-sources list --home "$BRANESPACE_DEMO_HOME"
branespace agent-tools remote-clients list --source SOURCE --connection CONNECTION \
  --home "$BRANESPACE_DEMO_HOME" --plugin-source-root plugins
branespace agent-tools catalog-grant-requirement show \
  --source SOURCE --connection CONNECTION \
  --home "$BRANESPACE_DEMO_HOME" --plugin-source-root plugins
branespace agent-tools refresh --source SOURCE --connection CONNECTION \
  --home "$BRANESPACE_DEMO_HOME" --plugin-source-root plugins
```

`remote-clients select` explicitly chooses a client. The catalog grant has
`authorize` and `revoke` commands. `grant-requirements list`, `authorize-all`,
and `revoke` inspect and manage the saved Profile's exact permission scopes;
they require its current revision and the same Run limits used for execution.

```sh
branespace agent-sessions run-tools SESSION_ID \
  --home "$BRANESPACE_DEMO_HOME" --plugin-source-root plugins \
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
projection, policy, provider declaration, and runtime sidecar. Supported typed
reads are local/secretless or use the admitted OAuth resource context. Legacy
static-secret typed contexts remain outside this slice. Remote MCP supports
anonymous, static-bearer, and OAuth connections under its separate contract.

Public leaves include `branespace.plugin_api.contracts.agent_tools_v1`,
`branespace.plugin_api.contracts.model_infer_tools_v1`,
`branespace.plugin_api.runtime.agent_run_provider_context_v2`, and the
`connection_authorization_oauth_v1` contract and `connection_authorization_v1`
runtime leaves. These are bounded values and host-supplied protocols, not a
generic capability dispatcher. Do not import application services or private
custody implementations.

The exact contracts are in [ADR-159's companion](../adr/companions/2026-09-06-profile-bound-agent-tools-v1-contract.md)
and [ADR-160's companion](../adr/companions/2026-09-06-oauth-authorization-v1-contract.md).
The [security policy](../../.github/SECURITY.md) describes the current trust model.
