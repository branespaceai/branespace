# MCP Connections

The source directory is now `plugins/mcp/integration.mcp`; the catalog root
remains `plugins`. Existing installations from the old flat path need the
[explicit replacement and activation steps](../provider.mcp/README.md#source-checkout-layout).

This R&D integration declares three connection types: public HTTPS MCP, HTTPS
MCP with the single named `bearer_token` vault requirement, and OAuth MCP for a
public client. The first two also have inert Agent tool source facets. The
OAuth type supports explicitly created custom sources. The required `endpoint`
is the only setting.
Its activated runtime publishes one pure public-metadata adapter for that exact
OAuth type and the standard authorization profile. The adapter receives bounded
public documents; it receives no connection object, credential or effect context.
Core validates its callable's artifact provenance and preserves all supplied
evidence when normalizing. Publication does not choose the adapter or authorize
discovery. Core's explicit adapter-selection and discovery flows are available
through the CLI and Web Shell.
No endpoint, token, gateway, default connection, or permission is supplied.
Normal host connection commands enforce its 1 through 2048 character bound.
The R&D host selection service offers an expiring compatible-client snapshot
for one exact connection; it requires an explicit option even when only one
gateway is available. Options expose neither the endpoint nor secret references.

The separate MCP Gateway plugin performs protocol translation through Core's
operation context. These plugins communicate only through Core contracts and
never import one another. Activation does not select a gateway, read a catalog,
release a credential, or authorize a tool.

Local source setup is available through the CLI, using an already created
connection and explicitly supplied home and plugin catalog:

```text
branespace agent-tools remote-sources create --connection CONNECTION_ID --display-name "My MCP source" --authentication oauth_bearer --home HOME --plugin-source-root CATALOG
branespace agent-tools remote-sources list --home HOME --plugin-source-root CATALOG
```

`update`, `disable`, and `delete` require the exact expected source revision.
Mutations print their idempotency key to stderr before the attempt. Repeating
the same complete command and key reads its recorded result. Source creation
requires the activated `ai.branespace.core.connections` profile and records
public setup intent; the source remains unavailable for OAuth tool use.

The controlling-terminal registration command then reviews one exact source:

```text
branespace connections oauth-client-registrations register --source SOURCE_ID --expected-source-revision 1 --issuer-constraint https://issuer.example --resource-constraint https://mcp.example/mcp --client-id PUBLIC_CLIENT_ID --client-class public --client-auth none --default-scope read --allowed-scope read --core-port 8765 --home HOME --plugin-source-root CATALOG
branespace connections oauth-client-registrations show REGISTRATION_ID --home HOME
```

Use the actual issuer, protected resource and public client id from the
operator's existing client registration. The resource must match the source's
validated endpoint. `--core-port` is the configured local Core listener port;
the callback host and `/api/v1/oauth/callback` path are fixed. The command
displays the full immutable record and any exact predecessor before requesting
its confirmation phrase on `/dev/tty`. Source, connection, profile or catalog
changes during review invalidate publication. An uncertain outcome reports the
registration id for inspection.

Select that registration explicitly from a fresh controlling-terminal option:

```text
branespace connections oauth-client-selections select --source SOURCE_ID --expected-source-revision 1 --core-port 8765 --home HOME --plugin-source-root CATALOG
branespace connections oauth-client-selections show SELECTION_ID --home HOME
```

The selection command presents the compatible current registration, exact
source and connection, and any previous selection. Type the displayed
`SELECT <option id>` phrase to choose it, or `CANCEL`. One available option is
still an explicit choice. Options expire after 120 seconds; source, connection,
registration or profile changes invalidate them. The saved selection remains
inspectable after replacement or restart, and an uncertain result reports its
selection id. Selection does not grant authorization or make OAuth tools ready.

Core's CLI and Web Shell now provide Connect, reauthorization, inspection,
reconciliation, and disconnect. The live flow owns the metadata review,
provider selection, browser authorization, exact loopback callback, token
exchange, protected credential custody, and subsequent tool readiness.
Registration and selection alone do not connect an account or grant tool use.
Uncertain token requests are not resent automatically; reconciliation only
finishes already-proven local publication.

See the [Agent tools and OAuth guide](../../../docs/development/agent-tools-and-mcp.md)
for setup, Profile permissions, remembered MCP consent, and recovery. These are
source-development workflows with disposable integration evidence, not a
qualified release or proof that a particular remote service is compatible.
