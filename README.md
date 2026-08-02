# Branespace

**Your personal AI operating space for agentic, multimodal human-machine collaboration.**

Designed for the agentic, multimodal, and embodied AI era, branespace organizes
human intent, AI agents, software tools, and physical-world devices into a
connected semantic space of persistent objects called branes. Through a new
spatial GUI paradigm, it makes conversations, memory, artifacts, agents, and
devices visible as part of the same living operating space.

branespace is a local-first AI operating space/substrate, not merely a chatbot.
The kernel is intentionally small and plugin-oriented: everything important
becomes a brane, while concrete integrations and feature surfaces belong behind
plugin and capability boundaries.

## Architecture North Star

branespace is not built around chat, agents, tools, models, files, or plugins as
separate product silos. Its deeper abstraction is the **brane**: a persistent
semantic object that can represent a conversation, message, memory, artifact,
agent run, model, tool, plugin, device, robot, human contact, generated app, or
future physical-world interface. Plugins do not merely add features to
branespace; they introduce new kinds of branes, capabilities, relations,
surfaces, and behaviors into one unified local-first operating space.

The kernel must stay abstract, invisible, and stable. It defines the durable
event, brane, relation, capability, policy, setting, secret, object, job, run,
move, plugin, and permission substrate. Everything concrete should arise through
plugins, projections, runtime adapters, storage backends, channels, UI surfaces,
or capability providers.

Plugins communicate through kernel-mediated contracts, not direct imports or
private service calls. Events, branes, relations, capabilities, projections,
policies, and streams are the sanctioned interaction primitives.

## Current Architecture And Reserved Boundaries

```text
branespace/
  app/                 # CLI, app services, process entrypoints, runtime inspection
    services/          # transport-neutral application service composition
  bootstrap/           # built-in local bootstrap code required before plugins exist
    adapters/
    home/
  surfaces/            # inbound access surfaces, including the local HTTP surface
    http/
  kernel/              # domain objects, ports, and use-case services
    domain/
    ports/
    services/
  data_layer/          # persistence/database adapters only
    sqlite/

plugins/               # repo-local plugin source catalog; not a Python package
shell/                 # future human-facing shells, including shell/web
```

All SQL, SQLite imports, migrations, and database routines live under
`branespace/data_layer`. The kernel defines domain objects, ports, and services;
it does not import the app, bootstrap code, surfaces, or data layer. Bootstrap
code is reserved for blank local-node startup before plugins exist;
provider-specific integrations belong in plugins.

Inbound access surfaces such as HTTP belong under `branespace/surfaces`, not in
the kernel and not in a flat generic adapters package. Process entrypoints under
`branespace/app` compose surfaces with bootstrap, data-layer, and kernel
services.

`branespace/app/services` contains application services: transport-neutral
composition functions that wire concrete adapters, runtime discovery,
transactions, and kernel services into callable operations. They do not own
kernel/domain rules and do not format CLI or HTTP responses.

Top-level `plugins/` is a repo-local plugin source catalog. It must not contain
`plugins/__init__.py`; branespace source modules must not import `plugins` or
`plugins.*`. Source discovery reads `plugin.json` files as data from explicitly
supplied roots and does not import plugin runtime modules.

Top-level `shell/` is reserved for future human-facing shell source such as
`shell/web`. The shell is not part of the Python package and must not own
durable truth.

Current status checks cover home directories, database reachability, migrations,
the event ledger, the brane registry, runtime tables, object-store
configuration, explicitly supplied plugin source manifests, installed/enabled
plugin lifecycle registry counts, durable permission grant counts, inert
activation/runtime-loaded counts, declared capability catalog counts, declared
plugin contract counts, declared settings schema counts, and active capability
provider counts. Source catalog roots are never inferred from the repository
root. Declared brane type, relation type, event type, projection, stream,
settings schema, and capability contracts remain catalog data; they do not
activate plugins, register providers, grant permissions, write settings, or load
runtime modules. The active provider registry is explicitly named
`ActiveCapabilityRegistry` to keep it distinct from declared capability
catalogs.

Capability source data may also declare an exact versioned package containing
bounded semantic, request-schema, and response-schema content, plus exact
provider/consumer compatibility references. These remain source claims only:
resolution proves neither runtime-provider conformance, trust, activation,
authority, nor provider selection.

Activation is event-backed contract admission only. It appends activation phase
events and derives current activation status from those events plus explicit
source manifests. It does not load runtime code, register active capability
providers, execute plugin SQL, grant permissions, enforce settings schemas, or
create a phase-status table.

ADR-122 keeps computer execution plugin-owned and outside agent engines. Its
accepted companion fixes the first direct-supervised profile only: Core exposes
a safe runtime resource projection while keeping provider binding private,
requires one `local.cli` controlling-terminal approval over an exact
token-keyed plan, records intent before one provider attempt, and quarantines
every alias of a physical resource after an unknown outcome. CLI and
authenticated HTTP call the same application service, but raw HTTP cannot
self-approve and only HTTP execute uses idempotency. Execution-handler
registration is admitted only when the exact provider runs under a dedicated
single-purpose supervisor with exclusive child-process custody. This
direct-supervised profile remains unchanged by later agent profiles.

ADR-123 now admits the distinct, synchronous
`agent.run.sequential.trusted_host.v1` architecture: the engine owns its
dynamic sequential loop and semantic verification; Core imposes no Move or
inference-cost budget; one exact leaf model and trusted-host computer resource
are bound; and Memory is an explicit `disabled|bound` choice. The finite
computer delegation supports trusted CLI and host-owned Web Shell approval,
plus optional per-operation approval selected per predicate. Every known
validated computer response terminalizes its admitted Move; while the same
callback and engine worker remain live and unfrozen and the delegation remains
non-revoked, it returns automatically and may flow onward only through the
exact bound model/egress or transient initiating-operator result.

The source package now exists, and the external Agentic Engine `0.3.0` source
candidate has an exact current-Core computer -> model -> computer proof through
its clean-exec worker. Core now exposes the profile through the production
`agent-runs sequential-invoke` and `agent-runs sequential-approve` CLI path,
sequential inspection dispatch, the authenticated local HTTP route family, and
the host-owned Web Shell presenter handoff/session/proof path. Those surfaces
share the transport-neutral application service and preserve one-use consent,
optional exact per-operation consent, computer T1/T2 custody, shared physical
locking and quarantine, cancellation, no-content duplicate projection, and
metadata-only non-resuming inspection.

This public Core path is conformance evidence, not release authority.
Production eligibility still requires the external Agentic Engine, a real leaf
model/provider, and the real macOS current-user computer provider to operate
together against final exact clean Core and plugin pins, with the scoped
acceptance matrix and external review passing.

## Development Environment

Branespace currently targets Python 3.14. The repository includes a
`.python-version` file pinned to Python 3.14.5.

Create and use a local virtual environment:

```sh
python3.14 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"
python -m ruff check .
python -m ruff format --check .
python -m unittest discover -s tests -t . -v
```

If `python3.14` is not available, install Python 3.14 first, then recreate
`.venv`. The virtual environment is intentionally local and should not be
checked into source control.

`branespace doctor` also reports whether Python's default TLS trust store is
available. A `python.org` macOS installation can repair a missing store with:

```sh
"/Applications/Python 3.14/Install Certificates.command"
```

Do not bypass certificate verification. Packaged Branespace runtimes must ship
with a working default trust store.

The `dev` extra includes the local HTTP surface test stack. To install only the
runtime HTTP server dependencies outside a dev environment:

```sh
python -m pip install -e ".[server]"
```

Useful CLI smoke checks:

```sh
python -m branespace doctor
python -m branespace init --home /tmp/branespace-home
python -m branespace dev --home /tmp/branespace-home
python -m branespace serve --help
python -m branespace plugins list --home /tmp/branespace-home --plugin-source-root plugins
python -m branespace plugins install ai.branespace.core.settings --home /tmp/branespace-home --plugin-source-root plugins
```

For an installed, enabled, and activated computer provider that satisfies
ADR-122's supervisor gate, the direct local surface is:

```sh
python -m branespace computer-resources list \
  --home /tmp/branespace-home \
  --plugin-source-root plugins \
  --plugin-source-root /path/to/provider-catalog

python -m branespace computer-executions execute \
  --home /tmp/branespace-home \
  --plugin-source-root plugins \
  --plugin-source-root /path/to/provider-catalog \
  --executable /usr/bin/printf \
  --cwd /tmp \
  --argument=%s \
  --argument=hello

python -m branespace computer-executions show <operation-id> \
  --home /tmp/branespace-home
```

`execute` mounts one runtime generation, presents its safe resource records on
the controlling terminal, and requires exact resource selection and exact
plan approval there. It never auto-selects a sole provider. References printed
by the standalone `list` command are diagnostic and expire with that process.
Both source roots are required here: the Core catalog supplies the exact
source-only contract steward, while the external catalog supplies the activated
provider.

Authenticated HTTP exposes only `GET /api/v1/computer-resources`,
`POST /api/v1/computer-execution-challenges`,
`POST /api/v1/computer-executions`, and metadata-only
`GET /api/v1/computer-executions/{operation_id}`. The exact challenge packet
returned by preparation must first be approved out of band with
`computer-executions approve`, then submitted unchanged for execution. Only
the execute request has an `Idempotency-Key`; neither the raw bearer token nor
its full `Bearer ...` presentation is a valid key.

## Local Web Shell Development

The Web Shell currently runs as a two-process local development loop:

```text
Chrome
-> Vite Web Shell at 127.0.0.1:5173
-> /api proxy
-> Branespace HTTP node at 127.0.0.1:8774
-> local Branespace home
```

Use a stable development home so the status surface does not reset when
temporary directories are cleaned:

```sh
python -m branespace init --home "$HOME/.branespace-dev"
python -m branespace doctor --home "$HOME/.branespace-dev" --plugin-source-root plugins
```

Start the Python HTTP node from the repository root:

```sh
python -m branespace serve \
  --home "$HOME/.branespace-dev" \
  --plugin-source-root plugins \
  --host 127.0.0.1 \
  --port 8774
```

Install Node dependencies once, then start the Web Shell in another terminal:

```sh
npm --prefix shell/web install
BRANESPACE_API_TARGET=http://127.0.0.1:8774 npm --prefix shell/web run dev
```

Open Chrome at:

```text
http://127.0.0.1:5173/
```

The Web Shell calls same-origin `/api/v1/status`; Vite proxies `/api` to
`BRANESPACE_API_TARGET`. The variable is read by `shell/web/vite.config.ts`, not
by browser runtime code, so it does not need a `VITE_` prefix.

If the shell reports missing directories or a missing database, verify that
`init`, `doctor`, and `serve` all use the same `--home` path. The `serve`
command intentionally does not create missing homes or databases.

To inspect source-discovered plugin manifests beside durable local lifecycle
state without installing, enabling, activating, or loading plugins:

```sh
python -m branespace plugins list \
  --home "$HOME/.branespace-dev" \
  --plugin-source-root plugins
```

To install a source-discovered plugin into the durable local lifecycle registry:

```sh
python -m branespace plugins install ai.branespace.core.settings \
  --home "$HOME/.branespace-dev" \
  --plugin-source-root plugins
```

This records `installed` state and appends the corresponding kernel event only.
It does not enable, activate, runtime-load, run migrations, register active
capability providers, grant permissions, or import plugin runtime code.

### JetBrains / PyCharm

The recommended IDE loop is the same two-process setup:

1. Create a Python run configuration named `branespace serve for web dev`.
   - Module: `branespace`
   - Parameters:
     `serve --home /Users/<you>/.branespace-dev --plugin-source-root plugins --host 127.0.0.1 --port 8774`
   - Working directory: repository root
   - Environment: `PYTHONUNBUFFERED=1`

2. Create an npm run configuration named `start web dev`.
   - `package.json`: `shell/web/package.json`
   - Command: `run`
   - Script: `dev`
   - Node runtime: project Node.js
   - Package manager: project npm
   - Environment: `BRANESPACE_API_TARGET=http://127.0.0.1:8774`

Run the Python configuration first, then the npm configuration. Debug the shell
in Chrome at `http://127.0.0.1:5173/`.
