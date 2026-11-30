# [branespace.ai](https://branespace.ai/)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="shell/web/public/branespace-unified-gradient-on-dark.svg">
  <img src="shell/web/public/branespace-unified-gradient-on-light.svg" alt="branespace.ai" width="280">
</picture>

[![Core and Web Shell CI](https://github.com/branespaceai/branespace/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/branespaceai/branespace/actions/workflows/ci.yml)
[![Windows application build](https://github.com/branespaceai/branespace/actions/workflows/windows-application.yml/badge.svg?branch=main)](https://github.com/branespaceai/branespace/actions/workflows/windows-application.yml)
[![Python 3.14](https://img.shields.io/badge/Python-3.14-3776ab)](pyproject.toml)
[![License: AGPL-3.0-only](https://img.shields.io/badge/license-AGPL--3.0--only-346147)](LICENSE)

Today’s software is fragmented. On one side, you have non-AI software, SaaS, business apps, and databases scattered across orgs and users. On the other side, you have the modern AI paradigm and assistants like OpenClaw, Claude, Codex, Hermes, n8n, etc. Attempts to adopt and unify these two worlds are often messy or painfully slow.

That’s what Branespace wants to solve. A single, unified experience. Think of it as a universal, highly customizable AI-native assistant that gives you the modern agentic stack and can replace or work alongside the legacy software you use.

Branespace is an open-source, personal AI operating space built around modular intelligence.

“Modular” means truly modular, literally, down to the last component. With scoped permissions, explicit approvals and an auditable history of actions, Branespace works as both a personal AI assistant and a managed system for an enterprise.

From agents and harnesses to memory architectures, open or closed model providers, compute resources, tools, MCPs, channels, third-party integrations, real-time mini-apps, AI model routers, and full-blown applications, the pieces connect through plugins. A plugin can support agentic collaboration or something as simple as a Gmail connector. Branespace itself supplies the abstract kernel behind them.

[Official website](https://branespace.ai/)

## Install

Choose the installation method for your platform. Each tagged release identifies its supported operating systems, architectures and package sources. [Installation guide](https://docs.branespace.ai/source-installation) · [Releases](https://github.com/branespaceai/branespace/releases)

| Platform | Installation |
| --- | --- |
| macOS | Download [install.sh](https://branespace.ai/install.sh) and run it with Bash. When the release lists Homebrew, use `brew install --cask branespaceai/tap/branespace` with Homebrew 7.0.10 or later. |
| Linux with APT | Match your distribution, release and CPU to the published download, then run [install.sh](https://branespace.ai/install.sh). It configures the signed APT repository and installs Branespace. |
| Linux with DNF | Match your distribution, release and CPU to the published download, then run [install.sh](https://branespace.ai/install.sh). A listed CentOS Stream 10 build uses DNF 4 and its matching transaction helper. |
| Windows | Run [install.ps1](https://branespace.ai/install.ps1) in administrator PowerShell. For Chocolatey, save the release’s signed `.nupkg` in an empty folder, then run `choco install branespace --source .` from that folder. |

Download the script to a file so you can inspect it before running it. For the 0.1.0 release on macOS, use your ordinary account.

```sh
curl -fsSLo install.sh https://branespace.ai/install.sh
bash install.sh --version 0.1.0
```

On Linux, the installer configures the system package manager and requires administrator privileges.

```sh
curl -fsSLo install.sh https://branespace.ai/install.sh
sudo bash install.sh --version 0.1.0
```

On Windows, open an administrator PowerShell window. If the installer reports a missing `MSVCP140.dll`, install the [Microsoft Visual C++ v14 Redistributable for x64](https://aka.ms/vc14/vc_redist.x64.exe), then rerun the same PowerShell or Chocolatey command. For an offline PC, download the Microsoft installer on another computer and transfer it first.

```powershell
& {
    $ErrorActionPreference = 'Stop'
    $url = 'https://branespace.ai/install.ps1'
    $file = Join-Path ([Environment]::GetFolderPath('ProgramFiles')) ('Branespace-install-' + [guid]::NewGuid() + '.ps1')
    $web = @{Uri=$url; UseBasicParsing=$true; MaximumRedirection=0}
    $etag = (Invoke-WebRequest @web -Method Head).Headers['ETag']
    Invoke-WebRequest @web -OutFile $file
    if (-not (Get-Item -LiteralPath $file -Stream * | Where-Object Stream -eq 'Zone.Identifier')) {
        Set-Content -LiteralPath $file -Stream Zone.Identifier -Encoding Ascii -Value '[ZoneTransfer]','ZoneId=3'
    }
    $digest = (Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($etag -cne ('"sha256:' + $digest + '"')) { throw 'The installer download did not match the release.' }
    $signature = Get-AuthenticodeSignature -LiteralPath $file
    if ($signature.Status -ne 'Valid' -or $signature.SignatureType -ne 'Authenticode' -or !$signature.TimeStamperCertificate) { throw 'Windows could not verify the signed installer.' }
    $sha = [Security.Cryptography.SHA256]::Create()
    try { $cert = [BitConverter]::ToString($sha.ComputeHash($signature.SignerCertificate.RawData)).Replace('-','') } finally { $sha.Dispose() }
    if ($cert -cne 'C64F3415A57F2D893B92976F8313C69C5D481D44F11EFB7DC0C5891106C225AF') { throw 'The installer publisher did not match Branespace.' }
    $policy = @(Get-ExecutionPolicy -List)
    if ($policy.Count -ne 5) { throw 'Could not read Windows PowerShell policy.' }
    $options = @()
    if (-not ($policy | Where-Object ExecutionPolicy -ne 'Undefined')) { $options = @('-ExecutionPolicy','AllSigned') }
    $powershell = Join-Path ([Environment]::SystemDirectory) 'WindowsPowerShell\v1.0\powershell.exe'
    & $powershell -NoProfile @options -File $file -Action Install
}
```

The command checks the release download and its timestamped publisher signature. On a new unmanaged PC it starts one PowerShell process with `AllSigned`. If Windows asks about the verified publisher, choose **Run once**. If an administrator has configured a policy that blocks the script, use your organization’s approved installation route.

After installation, sign in with a standard Windows account outside the Administrators group and open Branespace. First-run Agentic setup uses the local computer provider, which requires that account type even when PowerShell is running without elevation.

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
