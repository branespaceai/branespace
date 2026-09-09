# MCP gateway R&D

This plugin owns the concrete MCP wire protocol behind the existing
`mcp.catalog.read.v1` and `mcp.tool.invoke.v1` capability contracts. It has no
connection settings, credentials, default endpoint, or automatic source selection.
Each call requires a host-created remote connection context.

The gateway registers one inert client for the three explicit connection types
owned by MCP Connections: public HTTPS, static Bearer HTTPS, and OAuth. Core derives
the client's catalog and invocation policy digests from the exact mounted
provider pair. The connection owner and gateway activate independently, with
no cross-plugin import. Registration does not select the sole client or grant
connection access.

The two providers explicitly target MCP **2026-07-28** Streamable HTTP. They send
the version and request metadata on every POST, accept JSON or request-scoped
SSE, and make no initialization, session, alternate-version, callback, or replay
request. The protocol reference is the official
[Streamable HTTP specification](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http).

Discovery starts at page one and admits a complete catalog of at most 128 tools,
16 pages and one MiB of total operation traffic. Every definition must fit
Core's existing closed arguments dialect. Unsupported schema keywords,
`x-mcp-header`, unsealed output schemas, duplicate tools, cursor cycles and
observed list changes reject the observation. Icons and annotations supply no
routing, authority or risk facts. There is no gateway cache.

One invocation sends the exact host-selected tool name and canonical arguments.
The gateway validates the operation's schema before the dispatch marker, adopts
the marker acknowledgement's exact monotonic cutoff before credential access
or connection establishment, and keeps that cutoff across every catalog page.
It obtains an optional bearer only after that marker and submits all observed raw response
bytes to the host's conditional bearer admission method. The host still owes the
separate normalized-response scan and settlement check. Only text and bounded
structured JSON can cross the result contract. Remote errors are correlation
evidence; they do not prove absence of effects. A post-marker transport, parsing,
admission or timeout failure raises the fixed `mcp_outcome_unknown` error and is
never retried.

Production transport accepts only one fixed public HTTPS endpoint with an exact
nonempty path. It rechecks all observed A/AAAA addresses before each connection,
rejects mixed or changed sets, connects to one approved numeric address, and
preserves normal TLS certificate and hostname verification. It uses no proxy,
redirect, address fallback, compression or retry. HTTP framing, headers, control
messages, pages and bodies share finite byte and time budgets. Timed-out DNS work
cannot be cancelled by Python; its bounded resolver slot remains occupied until
it returns. This is not a process sandbox or a remote rollback guarantee.

The disposable tests exercise the staged runtime through an explicit loopback
test seam and separately verify a real TLS handshake and wrong-hostname
rejection. Synthetic bearer contexts do not establish production grants, vault
custody, OAuth lifecycle, catalog publication, or Run authority. Those joins are
owned by Core's source/client selection, OAuth, catalog, Profile, and Run
services. See the [R&D setup guide](../../docs/development/agent-tools-and-mcp.md)
for the combined workflow. No live account or installed home is needed for
the disposable tests.
