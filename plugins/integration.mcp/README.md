# MCP Connections

This R&D integration declares two connection types and their inert Agent tool
source facets: public HTTPS MCP, and HTTPS MCP with the single named
`bearer_token` vault requirement. The required `endpoint` is the only setting.
No endpoint, token, gateway, default connection, or permission is supplied.

The separate MCP Gateway plugin performs protocol translation through Core's
operation context. These plugins communicate only through Core contracts and
never import one another. Activation does not select a gateway, read a catalog,
release a credential, or authorize a tool. OAuth source admission awaits the
exact host registration and authorization joins governed by ADR-160.
