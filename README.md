# branespace.ai

**Your personal AI operating space for agentic, multimodal human-machine collaboration.**

branespace is a local-first foundation for making human intent, AI agents,
software tools, memory, artifacts, and devices part of one persistent semantic
space.

Instead of treating a conversation, a model call, a file, an agent run, and a
computer as unrelated features, branespace represents meaningful things as
**branes**: durable objects with identity, provenance, relations, lifecycle,
and policy. The long-term aim is an operating space in which people can see,
govern, revisit, and connect their work with machines.

The implementation follows one rule above all:

> **Small kernel. Durable events. Branes everywhere. Capabilities before
> actions. Plugins before features.**

The kernel owns stable primitives and safety boundaries. Concrete intelligence,
memory strategies, model providers, tools, channels, computer resources, and
future device interfaces belong in plugins. Read the [vision and
philosophy](VISION.md) for the fuller reasoning behind that direction.

## Project status

The first production-engineering milestone is complete. It culminated in a
privately verified **`0.1.0rc1`** pretag bundle covering a deliberately narrow,
end-to-end local stack: durable state, plugin contracts, permissions, model and
Memory bindings, synchronous sequential agent runs, trusted-host computer use,
restart inspection, and stopped-node recovery. Tagging and publication remain
separate owner-controlled actions.

This is still an **internal engineering release candidate**, not a general
public release:

- public distribution is not authorized until licensing terms are selected;
- the qualified release envelope is macOS arm64 with CPython 3.14 and exact
  pinned Core and plugin revisions;
- supported HTTP access is loopback-only;
- plugins and workers run as the current operating-system user with
  `containment=none`;
- interrupted runs can be inspected after restart, but are not resumed or
  automatically retried; and
- Linux, Windows, remote nodes, hostile plugins, distributed execution, and
  general-purpose sandboxing are not yet supported.

See the [support policy](SUPPORT.md) for the exact envelope and
[security policy](SECURITY.md) for the trust and non-claim boundaries.

## What works today

From a Core checkout, and with compatible plugin catalogs where required, you
can:

- initialize and diagnose a private local Branespace home;
- persist events, branes, typed relations, objects, settings, Jobs, Runs, and
  Moves in the local substrate;
- discover plugin source manifests and manage durable plugin lifecycle state;
- inspect capabilities, bindings, permissions, connections, and runtime state;
- create and inspect local conversation graphs and bounded context windows;
- run model, Memory, computer, and sequential-agent paths when their exact
  providers and authorities are configured;
- operate the authenticated local HTTP surface and its Web Shell integration
  contract; and
- create, independently verify, and restore stopped-node snapshots.

The source tree also includes declarations for future and test-only providers.
A manifest in `plugins/` is not proof that a provider is installed, activated,
trusted, configured, or production-qualified.

## Quick start

Core requires Python 3.14; this repository pins Python 3.14.5. Until a licensed
public package exists, start from a source checkout:

```sh
python3.14 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[server]"

export BRANESPACE_DEMO_HOME=/tmp/branespace-demo
branespace init --home "$BRANESPACE_DEMO_HOME"
branespace doctor \
  --home "$BRANESPACE_DEMO_HOME" \
  --plugin-source-root plugins
```

This creates a disposable local home and its SQLite database. It does not
activate plugins, contact a model provider, or grant execution authority. Use
a private persistent path instead of `/tmp` when you are ready to retain data.

### Inspect the plugin catalog

```sh
branespace plugins list \
  --home "$BRANESPACE_DEMO_HOME" \
  --plugin-source-root plugins
```

This combines inert source discovery with durable lifecycle inspection. It
does not import plugin runtime modules or activate anything.

### Create a durable conversation object

```sh
branespace conversations create-text-message \
  --home "$BRANESPACE_DEMO_HOME" \
  --plugin-source-root plugins \
  --text "A first durable brane."

branespace conversations list --home "$BRANESPACE_DEMO_HOME"
```

The command records a conversation brane, a message brane, typed relations,
events, and a content-addressed text object.

### Run the loopback HTTP node

```sh
branespace serve \
  --home "$BRANESPACE_DEMO_HOME" \
  --plugin-source-root plugins \
  --host 127.0.0.1 \
  --port 8765
```

The status endpoint is then available at
`http://127.0.0.1:8765/api/v1/status`. Non-loopback exposure is outside the
current support and security envelope.

### Create and verify a stopped-node snapshot

After stopping every process that uses the home, choose a destination that
does not already exist:

```sh
branespace backup create \
  --home "$BRANESPACE_DEMO_HOME" \
  --destination /tmp/branespace-demo-snapshot \
  --confirm-stopped

branespace backup verify --snapshot /tmp/branespace-demo-snapshot
```

Snapshots deliberately exclude secret values, logs, and ephemeral run
coordination. Read the [backup, restore, and rollback
runbook](docs/release/0.1.0rc1-backup-restore-rollback.md) before using this for
non-disposable data.

## Architecture in one screen

```text
                         human or local client
                                  │
                 ┌────────────────┴────────────────┐
                 │                                 │
                CLI                  Web Shell → loopback HTTP
                 │                                 │
                 └────────── application services ┘
                                  │
       ┌──────────────────────────┴──────────────────────────┐
       │                                                     │
  capability microkernel                              plugin runtimes
  events · branes · relations                         models · Memory
  policy · permissions                                agent engines
  Jobs · Runs · Moves                                 computer resources
       │                                                     │
       └────────── SQLite + content-addressed objects ────────┘
```

Canonical facts are appended as durable events. Tables, indexes, layouts,
summaries, and embeddings are projections or derived state. Plugins interact
through versioned kernel-mediated contracts rather than importing one another's
implementations. The [Architecture Decision Register](docs/adr/README.md) is
the entry point for durable architectural authority.

## Development

Install the development environment from the repository root:

```sh
python3.14 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"
```

Keep the feedback loop narrow while developing. Exercise the closest real
interface, then run the smallest relevant test module. For example:

```sh
python -m unittest \
  tests.integration.conversations.test_conversation_commands -v
```

Once the behavior is stable, run the relevant architecture or test lane and
the static checks appropriate to your change:

```sh
python -m ruff check .
python -m ruff format --check .
python tools/architecture_guard.py --check
python tools/test_tiers.py run --help
```

Do not use the exhaustive release matrix as an ordinary debugging loop.
Release qualification freezes exact source coordinates and runs the complete
cross-repository gates deliberately, after focused behavior and integration
checks pass. AI-assisted work must also follow [AGENTS.md](AGENTS.md), including
its R&D and release-qualification workflow.

Before changing an architectural boundary, start at the
[ADR register](docs/adr/README.md), follow its current decision spine, and read
only the governing decisions for the change. An implementation step does not
automatically justify a new ADR.

## Security and privacy

Local-first is the default, not an absolute security claim.

- Core stores local metadata in SQLite and content in the local object store
  unless an explicitly selected provider receives it.
- Secrets are not settings. Settings and connection records contain secret
  references; supported vault backends hold the values.
- The supported server binds to loopback. Core does not provide TLS termination
  or a supported remote-network boundary in this release.
- Model selection is an egress decision. Cloud providers receive the request
  data sent to them; locally hosted providers can keep that path local.
- Trusted-host computer execution can act with the current user's authority.
  Approval and capability mediation are not an operating-system sandbox.
- Do not install unreviewed or hostile plugins. Use a dedicated OS account or
  machine when stronger separation from other local data is required.

Report suspected vulnerabilities through the private process in
[SECURITY.md](SECURITY.md). Never include credentials, private Memory content,
raw computer output, or live handoff tokens in reports.

## Documentation

- [Documentation map](docs/README.md) — ownership, authority, and lifecycle for
  the maintained documentation set.
- [Vision and philosophy](VISION.md) — why branespace exists and what its
  architecture is trying to preserve.
- [Architecture Decision Register](docs/adr/README.md) — current durable
  decisions and their authority model.
- [AI-agent instructions](AGENTS.md) — tactical repository and R&D rules for
  Codex and other coding agents.
- [Security policy](SECURITY.md) — trust model, reporting, and security
  non-claims.
- [Support policy](SUPPORT.md) — exact supported release envelope and known
  limitations.
- [Release operations](docs/release/README.md) — installation, verification,
  recovery, and versioned operator contracts.
- [Changelog](CHANGELOG.md) — release-level product changes.
- [Web Shell development](shell/web/README.md) — the separate local frontend
  development loop.

## Contributing

There is not yet a public contribution or licensing policy. Public visibility
does not by itself grant permission to copy, modify, or redistribute the code.
Internal contributors should follow the development workflow above, preserve
the plugin and kernel boundaries, and keep each change narrowly scoped.

When public licensing and contribution terms are selected, this section should
link to the resulting `CONTRIBUTING.md` and code of conduct.
