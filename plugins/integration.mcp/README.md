# MCP Connections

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
discovery. The explicit adapter-selection and discovery flow is still being
implemented.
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

This R&D checkpoint includes local registration and selection. Core also has
an internal event-backed first-approval journal with exclusive attempt leases,
restart inspection and proven pre-exchange cancellation. Its dedicated metadata
path joins the exact activated provider to direct-operator kernel policy, durable
one-use dispatch and metadata-only terminal traces. The two-read budget survives
restart and uncertain acknowledgements cannot replay an attempt. Its live parent
participants still need the Connect presenter and discovery coordinator. The
callback receiver, browser ceremony, token custody and OAuth tool readiness are
still under implementation. The registration command itself does
not start a receiver or contact the issuer.
The sealed metadata HTTPS reader has been tested through the activated handler
and separately with a disposable TLS server. The registry/policy/journal/handler
path has also passed a disposable integrated test with explicit parent fixtures;
this does not make a configured OAuth source ready for use.
