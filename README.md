# [branespace.ai](https://branespace.ai/)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="shell/web/public/branespace-unified-gradient-on-dark.svg">
  <img src="shell/web/public/branespace-unified-gradient-on-light.svg" alt="branespace.ai" width="280">
</picture>

[![Core and Web Shell CI](https://github.com/branespaceai/branespace/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/branespaceai/branespace/actions/workflows/ci.yml)
[![Python 3.14](https://img.shields.io/badge/Python-3.14-3776ab)](pyproject.toml)
[![License: AGPL-3.0-only](https://img.shields.io/badge/license-AGPL--3.0--only-346147)](LICENSE)

**Fully modular intelligence and an agentic AI system for personal and enterprise use.**

Today’s software is fragmented. On one side, you have non-AI software, SaaS, business apps, and databases scattered across orgs and users. On the other side, you have the modern AI paradigm and assistants like OpenClaw, Claude, Codex, Hermes, n8n, etc. Attempts to adopt and unify these two worlds are often messy or painfully slow.

That’s what Branespace wants to solve. A single, unified experience. Think of it as a universal, highly customizable AI-native assistant that gives you the modern agentic stack and can replace or work alongside the legacy software you use.

Codex, Claude Code and other coding agents can write almost any software. But coding an app and running it in a team or a production enterprise are two completely different things. Branespace lets any part of the software be delivered as a module. Once installed, it becomes part of the larger system, fully connected to the AI stack, in personal, enterprise and organizational environments.

Branespace is an open-source, personal AI operating space built around modular intelligence.

“Modular” means truly modular, literally, down to the last component. With scoped permissions, explicit approvals and an auditable history of actions, Branespace works as both a personal AI assistant and a managed system for an enterprise.

From agents and harnesses to memory architectures, open or closed model providers, compute resources, tools, MCPs, channels, third-party integrations, real-time mini-apps, AI model routers, and full-blown applications, the pieces connect through plugins. A plugin can support agentic collaboration or something as simple as a Gmail connector. Branespace itself supplies the abstract kernel behind them.

[Official website](https://branespace.ai/)

[Official documentation](https://docs.branespace.ai/)

[Official plugins registry](https://registry.branespace.ai/)

## Install

On Apple silicon, download the disk image and open it in Finder. For other installation options, choose your package manager below. On a fresh Linux system, run the Linux bootstrap once to configure the signed APT or DNF repository and install Branespace. [Get Branespace](https://branespace.ai/get-started) · [Installation guide](https://docs.branespace.ai/source-installation)

| Platform | Package manager | Install |
| --- | --- | --- |
| macOS | Homebrew 7.0.10 or later | `brew install --cask branespaceai/tap/branespace` |
| Windows 11 x64 (23H2 or later) | Chocolatey | [Download the signed package](https://branespace.ai/get-started?platform=windows), then run `choco install branespace --source .` |
| Ubuntu | APT | `sudo apt install branespace` |
| Red Hat Enterprise Linux or CentOS Stream | DNF | `sudo dnf install branespace` |

On Windows, save the package in an empty folder and run the Chocolatey command there as administrator. Press Start, type **Branespace**, open it, then click **Open Branespace** (or paste `%ProgramFiles%\Branespace\bin\Branespace.exe` into File Explorer’s address bar on older installs). Windows on Arm and PCs without Chocolatey can use the signed installer. [Windows installation options](https://branespace.ai/get-started?platform=windows)

If Windows Setup reports that `MSVCP140.dll` is missing or outdated, install the latest [Microsoft Visual C++ v14 Redistributable](https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist?view=msvc-170) for your PC (x64 or ARM64, version 14.44.35228 or later). Restart Windows if prompted, then reopen Setup. Keep your existing workspace.

For a direct installation, download the script to a file so you can inspect it before running it. On macOS, use your ordinary account.

```sh
curl -fsSLo install.sh https://branespace.ai/install.sh
bash install.sh --version 0.1.0
```

On Ubuntu, install the download and signature verification tools first if they’re missing.

```sh
sudo apt update && sudo apt install ca-certificates curl gpg gpgv
```

The installer needs administrator privileges to configure your system package manager. Run the commands directly in a terminal. On Ubuntu, piping the installer through `tee` can leave APT suspended. Wait for the Branespace installation confirmation and the shell prompt.

```sh
curl -fsSLo install.sh https://branespace.ai/install.sh
sudo bash install.sh --version 0.1.0
```

## Install from source

Start from a checkout of this repository with **CPython 3.14**. These commands create a personal SQLite instance in a dedicated directory under your user account and run its health checks.

**macOS or Linux**

```sh
python3.14 -m venv .venv
. .venv/bin/activate
python -m pip install -e ".[server]"

export BRANESPACE_DEMO_HOME="$HOME/.branespace-source"
branespace init --home "$BRANESPACE_DEMO_HOME"
branespace doctor --home "$BRANESPACE_DEMO_HOME" --plugin-source-root plugins
```

**Windows PowerShell**

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[server]"

$env:BRANESPACE_DEMO_HOME = Join-Path $HOME ".branespace-source"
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
  keep the exact Core version and rerun maintenance. [Update guide](https://docs.branespace.ai/source-installation#source-updates-and-selected-storage)
- **Access.** Personal Core listens on loopback. For shared access the managed service
  has a separate setup with TLS, sign-in and a narrower feature set. [Managed hosts](https://docs.branespace.ai/managed-hosts)
- **Trust.** Model and embedding connections are separate choices. A cloud provider
  receives the data sent for its operation. Backend plugins and computer tools can act
  with your operating-system account's privileges. Install trusted code and review
  permissions before enabling a tool. [Security and private reporting](.github/SECURITY.md)

### Verify a plugin registry before installing

Browsing a registry doesn’t authorize it to supply plugin code. When prompted,
choose **Check package signing root**. For the official registry at
`https://registry.branespace.ai`, compare all 64 characters of the displayed
SHA-256 fingerprint with [`OFFICIAL_ROOT_SHA256` in Branespace’s published Core source](https://github.com/branespaceai/branespace/blob/ccd01ca01730a0224f64ddfeeb42cca58e214bd9/branespace/app/services/extensions/registry_acquisition/sources.py#L25).
For a custom registry, get the fingerprint from its owner through a separate
trusted channel.

Choose **Trust this signing root** only if you’ve verified an exact match.
Otherwise, close the dialog. Installing the plugin is a separate step.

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
their browser API from the host. [Plugin SDK guide](https://docs.branespace.ai/sdk-today) · [Example manifest](https://docs.branespace.ai/plugin-anatomy) · [Python plugin API](branespace/plugin_api) · [Workspace app types](shell/web/public/plugin-app-api.d.ts)

## Notes

Even Branespace’s database backend is replaceable. Start privately with SQLite, or use an existing PostgreSQL, Oracle, MySQL or Microsoft SQL Server installation to keep storage under your control. Managed deployments add sign-in, scoped permissions and auditing. You can use public and private plugin registries together.

Think of it as composing software like LEGO. A module can offer its capabilities to an agent, a human-facing interface, or both. Saved profiles let you switch models, tools and memory together with one selection. Your conversations and artifacts stay in your workspace when you switch profiles.

“Operating space” means your conversations, data, applications and artifacts stay connected through shared objects called *branes*. A relevance provider can use a latent space to find connections beyond those explicitly recorded. A full application can work on its own and contribute capabilities or interactive mini-apps to other workflows. You can ask an agent to compose dashboard components in natural language.

Spatial 3D mode offers another way to explore your operating space, with future AR and VR interaction in mind.

You can run local models and services on a private LAN, connect remote providers, or combine both in the same workspace. I’m looking forward to seeing how the brane ecosystem develops.

## Project and license

Read the [project vision](docs/vision/VISION.md) for the ideas behind the workspace
and the [architecture decisions](docs/adr/README.md) for its contracts. Issues and
design discussions are welcome. Please read the [contribution and licensing policy](LICENSING.md)
before proposing non-trivial code.

Core and the Web Shell are licensed under the [GNU AGPL, version 3 only](LICENSE),
unless a file carries a separate notice. For commercial licensing, contact
`licensing@branespace.ai`.
