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
  app/                 # CLI, process entrypoints, runtime environment inspection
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
plugin lifecycle registry counts, inert activation/runtime-loaded counts,
declared capability catalog counts, and active capability provider counts.
Source catalog roots are never inferred from the repository root.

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
python -m unittest discover -s tests -v
```

If `python3.14` is not available, install Python 3.14 first, then recreate
`.venv`. The virtual environment is intentionally local and should not be
checked into source control.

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
```
