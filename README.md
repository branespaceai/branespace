<p align="center">
  <a href="https://branespace.ai/">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset=".github/readme/logo-dark.svg">
      <source media="(prefers-color-scheme: light)" srcset=".github/readme/logo-light.svg">
      <img src=".github/readme/logo-any.svg" alt="branespace.ai" width="260">
    </picture>
  </a>
</p>

<h1 align="center">Modular intelligence. Unified&nbsp;experience.</h1>

<p align="center">
  An open-source workspace where business apps and AI agents work&nbsp;together.<br>
  It runs on your computer and opens in your&nbsp;browser.
</p>

<p align="center">
  <strong>Modular down to the agent harness.</strong> The agent's engine, memory, context compaction, task router, models and tools are all plugins. Replace any of them, even with your own, and keep your conversations and&nbsp;files.
</p>

<p align="center">
  Apps are plugins too. They can share context with the agent, and you can still open each one and work&nbsp;in&nbsp;it&nbsp;directly.
</p>

<p align="center">
  <a href="#install"><strong>Install</strong></a> ·
  <a href="https://docs.branespace.ai/">Docs</a> ·
  <a href="https://github.com/branespaceai/branespace_plugins#readme">Plugins</a> ·
  <a href="https://branespace.ai/showcases">Showcases</a> ·
  <a href="#for-teams-and-companies">For&nbsp;companies</a>
</p>

<p align="center">
  <a href="#install"><img src="https://img.shields.io/badge/runs%20on-macOS%20%C2%B7%20Windows%20%C2%B7%20Linux-2f6fc4?labelColor=1c2340" alt="Runs on macOS, Windows and Linux"></a>
  <a href="https://registry.branespace.ai/plugins"><img src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fregistry.branespace.ai%2Fapi%2Fregistry%2Fv1%2Fplugins&query=%24.total&label=plugins&labelColor=1c2340&color=6c57eb" alt="Plugins in the Registry"></a>
  <a href="https://github.com/branespaceai/branespace/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/branespaceai/branespace/ci.yml?branch=main&label=CI&labelColor=1c2340&color=4a5578" alt="CI status"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-AGPL--3.0--only-4a5578?labelColor=1c2340" alt="License: AGPL-3.0-only"></a>
</p>

<p align="center">
  <a href="https://branespace.ai/media/branespace-erp-3d-showcase.mp4">
    <picture>
      <source media="(prefers-reduced-motion: reduce) and (max-width: 900px)" srcset=".github/readme/hero-phone-still.webp">
      <source media="(prefers-reduced-motion: reduce)" srcset=".github/readme/hero-still.webp">
      <source media="(max-width: 900px)" srcset=".github/readme/hero-phone.webp">
      <img src=".github/readme/hero.webp" alt="Watch the video: someone asks whether part 121EG01Y02 is in stock. The agent answers from Simple ERP and shows the part as a 3D model. The stock record opens in the ERP itself. Then the workspace shows the 3D model next to the ERP results, and the model is turned around." width="838">
    </picture>
  </a>
  <br>
  <sub>Demo data in Simple ERP, an example app. The waits are cut, approvals aren't shown, and the messages are edited. The part is an illustration made from its ERP description. <a href="https://branespace.ai/media/branespace-erp-3d-showcase.mp4">Watch&nbsp;the&nbsp;video</a></sub>
</p>

## AI will change enterprise software

Coding agents can already write business apps, so companies will build more of the software they use. People will ask an agent for things they look up by hand today. The harder part is running all of this in a company, with the right context, data and permissions.

Branespace is built for that part. An app is a plugin: once it's installed and activated, you can give an agent access to it, with the same permission system and history as your other Branespace apps, on infrastructure you control. A company can adopt AI one process at a time, next to the systems it already runs.

Version 0.1 does this for one person on one computer. A small team can try sharing Simple CRM or Simple ERP records in a Supabase database. Team deployments cover private conversations so far. [What works for teams](#for-teams-and-companies)

## What you can ask for

One request can use several plugins. In the second example, the agent counts the domains in a Cloudflare account, then makes a 3D scene with that many spheres.

<p align="center">
  <a href="https://github.com/branespaceai/branespace_plugins/blob/main/crm.simple/README.md"><picture><source media="(prefers-reduced-motion: reduce) and (min-width: 1012px)" srcset=".github/readme/card-crm-still.webp" width="49%"><source media="(prefers-reduced-motion: reduce)" srcset=".github/readme/card-crm-still.webp"><source media="(min-width: 1012px)" srcset=".github/readme/card-crm.webp" width="49%"><img src=".github/readme/card-crm.webp" width="410" alt="Prompt: How many contacts do we have in CRM? And how many opportunities? The agent looks both up in Simple CRM, and each answer comes back as a chart."></picture></a>
  <a href="https://branespace.ai/showcases#showcase-cross-plugin"><picture><source media="(prefers-reduced-motion: reduce) and (min-width: 1012px)" srcset=".github/readme/card-spheres-still.webp" width="49%"><source media="(prefers-reduced-motion: reduce)" srcset=".github/readme/card-spheres-still.webp"><source media="(min-width: 1012px)" srcset=".github/readme/card-spheres.webp" width="49%"><img src=".github/readme/card-spheres.webp" width="410" alt="Prompt: Create a scene with as many spheres as there are domains in my Cloudflare account. The agent calls its tools, then a 3D scene with eight spheres appears and is turned around."></picture></a>
  <a href="https://github.com/branespaceai/branespace_plugins/blob/main/shumbark/README.md"><picture><source media="(prefers-reduced-motion: reduce) and (min-width: 1012px)" srcset=".github/readme/card-review-still.webp" width="49%"><source media="(prefers-reduced-motion: reduce)" srcset=".github/readme/card-review-still.webp"><source media="(min-width: 1012px)" srcset=".github/readme/card-review.webp" width="49%"><img src=".github/readme/card-review.webp" width="410" alt="Prompt: Create a cockpit windshield wiper blade for an Airbus A350. The model waits in the 3D studio with Apply and Discard buttons. After Apply, it is turned around."></picture></a>
  <a href="https://github.com/branespaceai/branespace_plugins/blob/main/cutroom/README.md"><picture><source media="(prefers-reduced-motion: reduce) and (min-width: 1012px)" srcset=".github/readme/card-cutroom-still.webp" width="49%"><source media="(prefers-reduced-motion: reduce)" srcset=".github/readme/card-cutroom-still.webp"><source media="(min-width: 1012px)" srcset=".github/readme/card-cutroom.webp" width="49%"><img src=".github/readme/card-cutroom.webp" width="410" alt="Prompt: Split the first video track into 2-second intervals. The video editor shows one long clip, then the split clips, which are then moved by hand."></picture></a>
  <br>
  <sub>Cut from the <a href="https://branespace.ai/media/branespace-demo.mp4">full demo</a> and the <a href="https://branespace.ai/media/branespace-erp-3d-showcase.mp4">ERP demo</a>, without the waits. Most approval steps aren't shown, prompts are lightly edited, and the first card joins two messages. The Cloudflare example needs Branespace <a href="#run-from-source">from source</a> for&nbsp;now.</sub>
</p>

## Install

**[Get Branespace](https://branespace.ai/get-started)** from the website, or follow the steps for your system. Developers can also [run it from source](#run-from-source).

### macOS

You need macOS 27.0.1 or later on Apple silicon.

```sh
brew install --cask branespaceai/tap/branespace
```

[Install without Homebrew](https://branespace.ai/get-started?platform=macos) · [macOS guide](https://docs.branespace.ai/source-installation#macos)

### Windows

You need Windows 11 23H2 or later on an Intel or AMD PC, and administrator rights.

[Download the installer](https://branespace.ai/get-started?platform=windows), open it and approve the Windows prompt.

[Other ways to install](https://docs.branespace.ai/windows-installation) · [Windows on Arm, 25H2 or 26H2](https://docs.branespace.ai/windows-installation#windows-arm64)

### Linux

You need one of these, with a graphical desktop:

- Ubuntu 24.04 or 26.04, with kernel 7.0 (the HWE kernel on 24.04)
- CentOS Stream 10, with kernel 6.12
- Red Hat Enterprise Linux 10.3 on an Intel or AMD processor, with kernel 6.12

On Ubuntu, first install the tools the installer needs:

```sh
sudo apt update && sudo apt install ca-certificates curl gpg gpgv
```

Then install Branespace:

```sh
curl -fsSLo install.sh https://branespace.ai/install.sh
sudo bash install.sh --version 0.1.0
```

[Linux guide](https://docs.branespace.ai/source-installation#linux)

### First start

Open Branespace and choose **Set up Branespace**. Your browser opens and guides you through the rest. You'll choose a model: a local one (setup can install Ollama for you), or a cloud one such as OpenAI's with your own API key. You don't need a Branespace account.

[First start, step by step](https://docs.branespace.ai/source-installation#first-launch) · [Add Simple ERP and other plugins](https://github.com/branespaceai/branespace_plugins#install-a-plugin)

## How it works

<p align="center">
  <picture>
    <source media="(max-width: 1099px)" srcset=".github/readme/space-phone.svg" width="480">
    <source media="(prefers-color-scheme: dark)" srcset=".github/readme/space-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset=".github/readme/space-light.svg">
    <img src=".github/readme/space-phone.svg" width="100%" alt="Your apps and data on one side and your AI stack on the other both connect to one kernel, which handles permissions, approvals, identity and history. The AI side lists the agent engine, context compaction, memory, models, tools and channels.">
  </picture>
</p>

Branespace itself is a small kernel with a browser interface. It has no agent loop of its own: an engine plugin plans the work. Other plugins provide the memory, models, tools and context compaction, which keeps long conversations within the model's limit. You save a combination as a profile and can pick a different one for each message, or let the task router pick for you. The engine, memory, compaction and router have one plugin each so far, and you can write your own.

- **Shared context.** Conversations, the files in them, records and agent runs are all *branes*: objects with their own identity, history and connections. You, your agent and your apps work on the same ones.
- **Permissions and approvals.** Every tool an agent uses goes through the kernel. Apps, connected services and commands on your computer ask first. An approval can last for one call, one request or, with some tools, one conversation or all conversations with that agent profile. Web search and image generation don't ask each time. You allow them when you set up a profile, and other profiles that use the same search or image provider and model share that permission. You can revoke saved approvals and permissions later.
- **A history you can check.** Each turn records the tools it used and how they ended. If Branespace can't tell whether an action went through, it says so and never repeats it on its own.
- **Your database.** SQLite by default, or PostgreSQL 17, MySQL 8.4, Oracle 23 or SQL Server 2025. You choose it during setup, and you can't move the workspace to another one yet. [Database setup](https://docs.branespace.ai/storage#engines)

[Architecture decisions](docs/adr/README.md) · [Vision](docs/vision/VISION.md)

## Plugins

| | In the Registry today |
| :-- | :-- |
| **Apps** with their own interface | Simple CRM, Simple ERP, Shumbark Studio 3D, Cutroom Studio video editor |
| **Agent stack** | Agentic Engine, context compaction, memory, task router, scheduler, web search, commands on your computer |
| **Models** on your computer | Ollama, llama.cpp, LM Studio, vLLM |
| **Models** in the cloud | OpenAI, Anthropic, Gemini, Mistral AI, OpenRouter and 12 more |
| **Integrations** through MCP | Cloudflare, HubSpot, Jira and Confluence, Linear, Stripe and 6 more, or another MCP server that has a public HTTPS address and supports MCP version 2026-07-28 |
| **Channels** to reach your agent | Slack, Microsoft Teams, Email, WhatsApp, Telegram, Discord and 6 more |
| **Skills** for one tool or service | GitHub, Notion, Figma, Google Drive, Shopify, QuickBooks and 31 more |

[See all plugins](https://github.com/branespaceai/branespace_plugins#readme) or [browse the Registry](https://registry.branespace.ai/plugins).

Before you choose:

- Most plugins that connect to a service are new and haven't been used with a live account yet. Their READMEs say what was checked.
- Integrations don't work in the installed app yet, because it leaves out one part they need. To use one, [run Branespace from source](#run-from-source).
- Some apps can't share a workspace yet if you want to back it up: Cutroom Studio with Simple CRM or Simple ERP, or Simple CRM, Simple ERP and Home Assistant together. With a database other than SQLite, Cutroom Studio and Home Assistant can't either. Uninstalling an app doesn't help, because its data stays.
- To use apps, connected services or channels, an agent needs a model with tool support. The Anthropic, Gemini, Azure OpenAI, AWS Bedrock, Vertex AI, Workers AI and vLLM plugins don't have it yet.
- Nearly all skills work by running command-line tools on your computer, with your approval, so they need macOS or Linux. 11 of the 37 run only on macOS.

## Build your own

The smallest plugin is a skill: a few lines of Markdown, no code. Open **System → Settings → Plugins Manager → Skills** and choose **New skill**. Replace the sample text with this, then choose **Create skill plugin**.

```markdown
---
name: reorder-check
description: Find stock positions at or below their reorder point.
---

Read the stock positions in Simple ERP. List every item at or below its
reorder point, with its warehouse and quantity. Don't change any record.
```

Then choose **System → Restart**. In a conversation whose agent [can use Simple ERP](https://github.com/branespaceai/branespace_plugins#install-a-plugin), ask it to run the reorder-check skill.

When you need more, write a tool, a model provider or your own agent engine in Python, or a full app with its own interface. For now, use Branespace [from source](#run-from-source) for your own plugins with code.

[Plugin anatomy](https://docs.branespace.ai/plugin-anatomy) · [Plugin SDK](https://docs.branespace.ai/sdk-today) · [Plugins to learn from](https://github.com/branespaceai/branespace_plugins#build-your-own)

<a name="run-from-source"></a>
<details>
<summary><strong>Run Branespace from source</strong></summary>
<br>

You need CPython 3.14 and a checkout of this repository. These commands create a personal workspace in its own folder and check it. On macOS or Linux:

```sh
python3.14 -m venv .venv
. .venv/bin/activate
python -m pip install -e ".[server]"

export BRANESPACE_DEMO_HOME="$HOME/.branespace-dev"
branespace init --home "$BRANESPACE_DEMO_HOME"
branespace doctor --home "$BRANESPACE_DEMO_HOME" --plugin-source-root plugins
```

In Windows PowerShell:

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[server]"

$env:BRANESPACE_DEMO_HOME = Join-Path $HOME ".branespace-dev"
.\.venv\Scripts\branespace.exe init --home $env:BRANESPACE_DEMO_HOME
.\.venv\Scripts\branespace.exe doctor --home $env:BRANESPACE_DEMO_HOME --plugin-source-root plugins
```

To use it in the browser, follow the [Web Shell setup](shell/web/README.md#local-startup), which uses the same workspace. Its commands are written for macOS and Linux. In each new terminal, run `. .venv/bin/activate` in this folder before any `python` command. You also need Node.js 24 (24.16 or later) and checkouts of [branespace_plugins](https://github.com/branespaceai/branespace_plugins) and [branespace_web](https://github.com/branespaceai/branespace_web) next to this one.

</details>

## For teams and companies

Start with one person and one task:

1. **Connect one system you already run**, if its MCP server has a public HTTPS address and supports MCP version 2026-07-28. MCP is a standard way for agents to use a service. For now this needs Branespace [from source](#run-from-source), and a system inside your network needs its own plugin.
2. **Put an agent to work on it.** You choose its model and tools, and approve actions when it asks. In the [full demo](https://branespace.ai/media/branespace-demo.mp4), an agent reads a Cloudflare account and builds on what it finds.
3. **Build the app you're missing.** Start from Simple CRM or Simple ERP. They're small open examples, not finished products.

You can do all of this in a personal workspace today. For a team, two things are ready to try:

**Shared CRM and ERP records.** Simple CRM and Simple ERP can keep their records in your own account at Supabase, an online database service. Several people and their agents then work on the same data, and if two edit a record at the same time, the second save is refused. We've tested this with a local database, not with a live Supabase project yet, so start with sample data.

This suits a small team that trusts each other: everyone can change or delete every record, and the records don't show who did it. Someone who knows databases first sets up a Supabase project for each app: [CRM setup](https://github.com/branespaceai/branespace_plugins/blob/main/crm.simple/README.md#provisioning-supabase), [ERP setup](https://github.com/branespaceai/branespace_plugins/blob/main/erp.simple/README.md#provisioning-supabase). Use these projects for nothing else, because their secret keys open everything in them. Back up the records there too, because Branespace's own backups leave them out. Then everyone connects with a secret key of their own and switches to remote records under **System → Settings → Data Authority**. Records you already have aren't copied. Agents need their CRM or ERP tools chosen again, and they answer without charts.

**Conversations on your own server.** A team deployment needs a Linux or macOS server, a database (PostgreSQL 17, MySQL 8.4, Oracle 23 or SQL Server 2025) and a sign-in service: your own [braneID](https://github.com/branespaceai/branespace_web/blob/main/apps/id/docs/README.md), or one that can issue the same tokens. Members chat with a model and can attach files. Apps, connected services, skills, tools, memory, channels and schedules aren't included yet and stay in each person's own workspace.

The server stores everyone's team conversations, so whoever runs it or its database could read them. Each member sees only their own and can't share them yet. Joining doesn't upload personal conversations. Each member also installs Branespace, and their own copy calls the model and keeps the API key. [What team deployments include](https://docs.branespace.ai/managed-hosts#scope)

Planning a pilot? [Enterprise services](https://branespace.ai/enterprise) cover deployment, custom plugins and support.

## Where it stands

- **Version 0.1.** Expect changes between releases.
- **Your data.** A personal workspace lives on your computer by default. A cloud model's provider receives your messages and whatever the agent adds to answer them, such as earlier messages, memories and records from your apps. A cloud embedding model also receives text from your conversations, even if your chat model is local. Connected services and search providers receive what the agent sends them. [Privacy](https://docs.branespace.ai/privacy)
- <a name="back-up-and-recover-a-personal-instance"></a>**Backups aren't reliable yet.** You can't back up a workspace, or restore an older backup of it, after any of these:
  - A plugin fails to start, or a call to a model or another plugin fails.
  - You activate [some apps together](#plugins).
  - It holds more than 10,000 saved items, such as messages, tool results, files and record changes.
  - On a Mac, an agent opens a file from your computer.

  [Back up and recover](https://docs.branespace.ai/storage#recovery) · [Backup commands](docs/release/runbooks/0.1.0-backup-restore-rollback.md), plus `--admission-directory <new folder>` for the first one
- **Plugins are trusted code.** A plugin's Python code runs with your account's privileges, not in a sandbox. Install only what you trust. [Security](.github/SECURITY.md)
- **License.** [AGPL-3.0-only](LICENSE). There's no general exception for closed-source plugins, so read [how the license applies to plugins](LICENSING.md#plugins) before you build one for your company. For commercial licensing, write to `licensing@branespace.ai`.

Questions, ideas and bug reports are welcome. Please [open an issue](https://github.com/branespaceai/branespace/issues) before you write a larger change, because it can't be merged until the contributor agreement is ready. Report security problems [privately](.github/SECURITY.md#reporting-a-vulnerability), not in an issue.
