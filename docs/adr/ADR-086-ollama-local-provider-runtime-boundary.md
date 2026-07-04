# ADR-086: Ollama Local Provider Runtime Boundary

Date: 2026-07-04

## Status

Accepted

## Context

ADR-071 accepted `model.infer` as the provider-agnostic model inference
capability. ADR-073 accepted the first text-only request and response
contracts. ADR-079 accepted exact provider/model scoped authority. ADR-080
accepted metadata-only durable model invocation facts. ADR-081 accepted the
official provider runtime boundary. ADR-082 and ADR-083 accepted trusted local
model invocation and authority commands. ADR-084 accepted the source-only
first-party local model caller plugin. ADR-085 proved the production-shaped
OpenAI cloud smoke path through the real caller, provider, connection, secret,
authority, and event substrate.

The next provider boundary should prove local-first model execution without a
cloud API key or a provider SDK. Ollama is the narrowest useful candidate
because it exposes a local HTTP API on loopback and is commonly used for
privacy-sensitive or cost-sensitive local models.

## Problem Statement

branespace needs a deterministic first local model provider runtime that
preserves plugin, connection, authority, and event boundaries.

The runtime must answer this narrow question:

```text
How can an approved local caller invoke a selected local Ollama model through
the existing model.infer substrate?
```

It must not answer broader questions about model catalogs, model pulls,
remote local-network nodes, Ollama Cloud, chat, agents, routing, Web Shell
invocation, or conversation branes.

## Decision

Add a strict local-only Ollama provider runtime:

```text
provider plugin id: ai.branespace.provider.ollama
provider id: ai.branespace.provider.ollama.local
provider class: local_runtime
data egress class: local_process
connection type id: ai.branespace.provider.ollama.connection.runtime
```

The provider runtime registers `model.infer`, declares model inference
authority metadata, resolves its own default runtime connection through
`ProviderInvocationContext`, and calls native Ollama `POST /api/generate`
using Python standard-library HTTP.

The connection type has no required secrets. It may contain provider-owned
non-secret runtime settings:

```text
base_url
temperature
top_p
```

The default base URL is:

```text
http://localhost:11434/api
```

The first slice accepts only loopback HTTP API roots:

```text
http://localhost:<port>
http://localhost:<port>/
http://localhost:<port>/api
http://127.0.0.1:<port>
http://127.0.0.1:<port>/
http://127.0.0.1:<port>/api
http://[::1]:<port>
http://[::1]:<port>/
http://[::1]:<port>/api
```

It rejects non-HTTP schemes, non-loopback hosts, URL userinfo, query strings,
fragments, paths other than an empty path, `/`, or `/api`, and
`https://ollama.com/api`.

The provider maps `model.infer.request.v1` to non-streaming Ollama generate:

```json
{
  "model": "<selected model id>",
  "prompt": "<joined text input>",
  "stream": false
}
```

`generation.max_output_tokens` maps to `options.num_predict`. Connection
`temperature` and `top_p` map to Ollama `options` when present and valid.

The provider maps one non-streaming response object with a non-empty
`response` string to `model.infer.response.v1`. It does not expose raw Ollama
JSON, timings, token counts, thinking output, logprobs, or raw diagnostics.

## Consequences

This creates the first local model execution path while keeping the model
inference substrate provider-agnostic.

Connection setup does not grant authority. A caller still needs exact
authority for caller plugin id, provider id, provider class, model id, data
egress class, and connection type id.

Automated tests use fake HTTP and no real Ollama daemon. A live local smoke
run is optional, host-dependent, and outside the required suite.

## Non-Goals

This ADR does not add model pulls, model listing, model defaults, provider
routing, LAN runtime support, Ollama Cloud, OpenAI-compatible Ollama endpoints,
API keys, environment-variable reads, `.env` reads, HTTP/Web Shell invocation,
chat, conversations, assistant identity, memory, agents, artifacts, streaming,
tool calls, multimodal input, embeddings, semantic search, or cost accounting.

## Manual Live Smoke Recipe

A local operator can run a manual smoke only after installing and running
Ollama outside branespace and making the selected model available outside
branespace.

The sequence is:

```text
branespace init
install, enable, and activate ai.branespace.core.local_model_caller
install, enable, and activate ai.branespace.provider.ollama
onboard an ai.branespace.provider.ollama.connection.runtime connection with no secrets
set that connection as the global default for the Ollama connection type
grant exact model.infer authority for caller/provider/model
invoke trusted local model inference with explicit caller/provider/model/input
```

The manual recipe remains explicit: no implicit provider default, no implicit
model default, no model pull, and no daemon management.
