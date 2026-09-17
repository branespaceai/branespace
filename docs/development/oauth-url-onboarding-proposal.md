# OAuth URL onboarding — implementation notes

Status: R&D, 11 September 2026. Architecture authority is Accepted ADR-160 and
its exact companion; this document describes the implementation and testing.

## User flow

Settings → Connections → Add connection → MCP with OAuth → enter the server URL.
Save the connection, then open Sign-in and tools:

1. Choose **Connect**, then **Read sign-in settings**.
2. Choose an issuer if the server advertises several. Select public client
   metadata, native-client registration or a supplied public client ID. Review
   scopes, choose **Review client setup**, then **Confirm client setup**.
3. Choose **Continue to sign-in**. Select the saved client and metadata adapter,
   review discovery and browser consent, then sign in at the provider. Existing
   compatible client registrations skip creation.
4. Select the MCP gateway, review catalog access, discover tools and select them
   in an Agent with tools Profile. Tool approvals remain separate.

**Client identity and permissions → Change client setup** replaces a custom
connection's issuer, public client ID or requested scope choices through fresh
reviews and the existing immutable registration slot. Sign in again afterward.
No client, token or permission is reused across issuer identities.

## Local OAuth and the public identity document

The website source contains `apps/site/public/oauth/client-metadata.json`, for
publication at `https://branespace.ai/oauth/client-metadata.json`. It contains the
application name, public client ID and native loopback callback metadata only.
It does not forward or receive a user's authorization code or token.

The provider redirects the user's browser directly to
`http://127.0.0.1:8765/api/v1/oauth/callback` (8774 in this development home).
State and PKCE bind the response to the local pending attempt. The normal flow
requires the browser and Core to be on the same computer. Public publication of
this JSON is a separate step; the wizard reports an unavailable client document
if the URL does not yet serve it, and offers the other advertised methods.

## Interoperability boundary

- MCP 2026-07-28 discovery supports the Bearer challenge's resource-metadata URL,
  resource path/root fallback and RFC 8414/OpenID Connect discovery order.
- Public clients support CIMD, native RFC 7591 registration and supplied IDs.
  Multiple issuers require a choice. PKCE S256 remains mandatory.
- Issuer identity comparisons are literal. Callback `iss` is required when
  advertised; any supplied value must match, including on errors. Unrecognized
  callback extension fields are ignored within the bounded query parser.
- Challenge scopes are authoritative for the requested operation. Otherwise
  basic resource scopes are used. The browser review combines these with the
  user's defaults and prior grants for the same issuer/resource. Refresh opt-in
  adds `offline_access` only when the server advertises it.
- Root HTTPS resources work. The existing public-DNS, no redirect/proxy and
  restricted URI policies remain. Private networks, stdio, confidential DCR,
  private-key client authentication and automatic same-Run scope escalation are
  outside this implementation. A 401/403 does not replay a tool call.
- Existing canonical setup records remain readable. New execution uses current
  packages and schemas; old records do not revive expired approvals.

## Verification and live testing

Focused tests cover activated plugin setup, signed reviews, discovery provenance,
issuer choice, CIMD and DCR, manual client replacement, callback/token storage,
replay, stale/denied approval, parser limits and lost registration responses.
External services and vault values are disposable fixtures. The focused commands and outcomes for the standards update follow below.

The earlier live Cloudflare test registered a public client and opened sign-in.
Account consent was not completed. Live account token exchange, catalog discovery
and account tool use still require the operator's own test. No release
qualification, compatibility repinning or exhaustive product suite was run.

Protocol references:

- [MCP authorization](https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization).
- [MCP client registration](https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization/client-registration).
- [RFC 8252 native applications](https://www.rfc-editor.org/rfc/rfc8252.html).
- [RFC 9207 issuer identification](https://www.rfc-editor.org/rfc/rfc9207.html).

## Focused verification — 11 September 2026

These are R&D checks. Commands run from the Core repository unless noted.

- 29 unit checks passed:

  ```sh
  .venv/bin/python -m unittest tests.unit.connections.test_oauth_standards tests.unit.connections.test_oauth_discovery tests.unit.connections.test_oauth_client_setup tests.unit.connections.test_oauth_metadata_http tests.unit.connections.test_oauth_token_custody
  ```

- 82 OAuth contract checks passed:

  ```sh
  .venv/bin/python -m unittest discover -s tests/contract/authorization -t .
  ```

- 79 boundary, ADR and generic-exclusion checks passed:

  ```sh
  .venv/bin/python -m unittest tests.architecture.connections.test_connection_lifecycle_boundaries tests.architecture.capabilities.test_accepted_agent_tools_adrs tests.architecture.repository.test_project_metadata.ProjectMetadataTests tests.contract.tools.test_generic_exclusions
  ```

- 17 integration checks passed, including a complete disposable CIMD/OIDC sign-in,
  client replacement, callback exchange, reauthorization and replay rejection:

  ```sh
  .venv/bin/python -m unittest tests.integration.extensions.authorization.test_client_setup tests.integration.extensions.authorization.test_web_setup tests.integration.extensions.authorization.test_callback_exchange.OAuthCallbackExchangeTests.test_reauthorization_cancellation_preserves_ready_then_replacement_advances_generation tests.integration.extensions.authorization.test_callback_exchange.OAuthCallbackExchangeTests.test_callback_rejects_mixup_and_replay_before_any_token_request
  ```

  After final scope-input validation, these two affected scenarios passed again:

  ```sh
  .venv/bin/python -m unittest tests.integration.extensions.authorization.test_client_setup.OAuthClientSetupTests.test_metadata_document_oidc_discovery_and_optional_issuer_reach_ready tests.integration.extensions.authorization.test_callback_exchange.OAuthCallbackExchangeTests.test_reauthorization_cancellation_preserves_ready_then_replacement_advances_generation
  ```

- 10 MCP transport checks passed. The command needed permission to bind disposable
  loopback test listeners; the initial sandbox refusal was not a protocol failure.

  ```sh
  .venv/bin/python -m unittest tests.integration.extensions.mcp_gateway.test_transport
  ```

- Shell typechecking and 18 interaction checks passed:

  ```sh
  npm --prefix shell/web run typecheck
  npm --prefix shell/web run test:interaction -- src/host/OAuthClientConfiguration.interaction.test.tsx src/host/OAuthConnectionSetup.interaction.test.tsx src/bridge/oauthConnectionClient.test.ts
  ```

Ruff passed for the affected OAuth modules, HTTP surface, plugin/API contracts,
fixtures, MCP transport and endpoint projection. `git diff --check` passed.
The docs and site production build scripts passed in the sibling Web repository;
the built client JSON is byte-for-byte identical to its public source. A missing
canvas-context/hover guard in the site's margin animator was fixed to unblock its
existing TypeScript build.

Core Connections 0.1.2 and MCP Gateway 0.1.1 were installed and activated in the
existing development home through normal plugin lifecycle commands. Core was
restarted only after checking that all 14 saved sessions were idle. The stopped
Web Shell dev server was restored, followed by a fresh trusted local launch.
Browser inspection confirmed the saved OAuth connection reports Not signed in,
Connect is enabled, and Client identity and permissions exposes Change client setup.
Conversations and the four saved connections remain present. Public website
publication and live provider account consent/token/catalog/tool testing remain
unrun; no production qualification or compatibility repinning was performed.
