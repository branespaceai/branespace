# [branespace.ai](https://branespace.ai/)

<img src="shell/web/public/branespace-logo.png" alt="branespace.ai" width="280" />

[![Status: source preview](https://img.shields.io/badge/status-source_preview-7155b0)](docs/release/README.md)
[![Python 3.14](https://img.shields.io/badge/Python-3.14-3776ab)](pyproject.toml)
[![License: AGPL-3.0-only](https://img.shields.io/badge/license-AGPL--3.0--only-346147)](LICENSE)

Branespace is a local-first workspace for conversations, AI agents and the things they work on.
Ask how many contacts are in your CRM, then ask to see the 3D scene you made for one of
them. With the Simple CRM and Shumbark plugins installed, you can explore the chart and rotate
the scene right beside the conversation. Later, you can reopen the conversation and see which
tools ran and what they produced.

Core keeps the conversation, its files and their relationships in your own workspace.
You choose the models, tools and memory available to each agent. A personal instance
starts with SQLite and a local identity. You can work with a local model or connect a
cloud provider and review what the agent may send to it. The Web Shell lets you follow
the same work in a conversation or explore its connections in a spatial view.

## Install from source

**Branespace is a source preview.** There is no generally supported production release or
public installer yet. The desktop packaging work covers the following routes.

| Platform | Packaging in development |
| --- | --- |
| macOS | Shell installer for the desktop app and an experimental Homebrew cask. |
| Linux | Install script and signed APT (`.deb`) and DNF (`.rpm`) packages. |
| Windows | PowerShell installer and Chocolatey package. |

[Platform and installation guide](https://branespace-docs-staging.ivansivak.workers.dev/source-installation) · [Release status](docs/release/README.md)

To try Core, start from a checkout of this repository with **CPython 3.14**. The
commands below create a personal SQLite instance and run its health checks. Use a
fresh home for this preview. Both examples keep your data in a dedicated folder under your
user account.

**macOS or Linux**

```sh
python3.14 -m venv .venv
. .venv/bin/activate
python -m pip install -e ".[server]"

export BRANESPACE_DEMO_HOME="$HOME/.branespace-preview"
branespace init --home "$BRANESPACE_DEMO_HOME"
branespace doctor --home "$BRANESPACE_DEMO_HOME" --plugin-source-root plugins
```

**Windows PowerShell**

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[server]"

$env:BRANESPACE_DEMO_HOME = Join-Path $HOME ".branespace-preview"
.\.venv\Scripts\branespace.exe init --home $env:BRANESPACE_DEMO_HOME
.\.venv\Scripts\branespace.exe doctor --home $env:BRANESPACE_DEMO_HOME --plugin-source-root plugins
```

**To start chatting**, follow the Web Shell's local startup instructions. You'll need
Node.js and compatible checkouts of the first-party plugins and Web workspace.
Open the one-time launch URL printed by Core, then use **System → Settings → Onboarding
Wizard** to choose your model provider and profile. [Web Shell setup](shell/web/README.md#local-startup) · [First-party plugins](https://github.com/branespaceai/branespace_plugins) · [Web workspace](https://github.com/branespaceai/branespace_web)

## Storage, updates and privacy

- **Storage.** SQLite comes bundled. When creating an instance, you can also choose
  PostgreSQL, Oracle, MySQL or SQL Server. Each needs its driver, a dedicated database
  or schema, and separate runtime and maintenance credentials. [Database setup](docs/design/platforms/managed-core-storage-rd.md)
- **Source updates.** Stop Core, its Shell supervisor and any other processes using the
  home. Run `branespace storage-maintain --home "$BRANESPACE_DEMO_HOME"` against the
  same personal home, then run `doctor` and restart. If maintenance is interrupted,
  keep the exact Core version and rerun maintenance. [Update guide](https://branespace-docs-staging.ivansivak.workers.dev/source-installation#source-updates-and-selected-storage)
- **Access.** Personal Core listens on loopback. For shared access the managed service
  has a separate setup with TLS, sign-in and a narrower feature set. [Managed hosts](https://branespace-docs-staging.ivansivak.workers.dev/managed-hosts)
- **Trust.** Model and embedding connections are separate choices. A cloud provider
  receives the data sent for its operation. Backend plugins and computer tools can act
  with your operating-system account's privileges. Install trusted code and review
  permissions before enabling a tool. [Security and private reporting](.github/SECURITY.md)

### Back up and recover a personal instance

<details>
<summary>Back up a development home and inspect a same-instance restore</summary>

Stop the unregistered development instance. For its first backup, choose new private
locations outside the home for the snapshot and for recovery credentials. Keep the
recovery directory separately. Future backups use a new destination and the existing
recovery credentials.

```sh
branespace backup create --home "$BRANESPACE_DEMO_HOME" \
  --destination "$HOME/branespace-snapshot" --admission-directory "$HOME/branespace-recovery"
branespace backup verify --home "$BRANESPACE_DEMO_HOME" --snapshot "$HOME/branespace-snapshot"
```

A backup captures the selected Core database and the physical files Core references.
Keep separate backups of secret vaults and any external services you depend on.
Restore targets the same stopped instance and selected database. Prepare a safety
snapshot and inspect every page of the review before applying the replacement.

```sh
branespace backup restore prepare --home "$BRANESPACE_DEMO_HOME" \
  --snapshot "$HOME/branespace-snapshot" --safety-directory "$HOME/branespace-before-restore"
branespace backup restore inspect --home "$BRANESPACE_DEMO_HOME" --intent '<restore-id>'
branespace backup restore apply --home "$BRANESPACE_DEMO_HOME" \
  --intent '<restore-id>' --review-digest '<review-digest>'
```

If replacement started and the result is uncertain, use `branespace backup restore
reconcile` with the same `--home` and `--intent` to check its outcome. Managed hosts
have a separate [operator restore procedure](docs/design/platforms/managed-core-restore-rd.md).

</details>

## Build a plugin

A plugin can add a model provider, tool, skill, or a whole workspace app with interactive
cards. Start with a `plugin.json` manifest declaring what it offers. For Python providers,
use the documented, versioned contracts in `branespace.plugin_api`. Workspace apps get
their browser API from the host. [Plugin SDK guide](https://branespace-docs-staging.ivansivak.workers.dev/sdk-today) · [Example manifest](https://branespace-docs-staging.ivansivak.workers.dev/plugin-anatomy) · [Python plugin API](branespace/plugin_api) · [Workspace app types](shell/web/public/plugin-app-api.d.ts)

## Project and license

Read the [project vision](docs/vision/VISION.md) for the ideas behind the workspace
and the [architecture decisions](docs/adr/README.md) for its contracts. Issues and
design discussions are welcome. Please read the [contribution and licensing policy](LICENSING.md)
before proposing non-trivial code.

Core and the Web Shell are licensed under the [GNU AGPL, version 3 only](LICENSE),
unless a file carries a separate notice. For commercial licensing, contact
`licensing@branespace.ai`.
