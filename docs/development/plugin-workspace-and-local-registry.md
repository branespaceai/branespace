# Plugin workspace and local Registry development

This is an R&D workflow, not a release-qualification or production publication
procedure. The governing ownership and trust decision is [ADR-006](../adr/decisions/extensions/ADR-006-plugin-supply-chain-staging-and-activation.md).

## Stop the development services

Before restarting the local stack, run this from any directory:

```sh
bash /path/to/branespace/tools/development/stop-dev-services.sh
```

The script identifies Core, Web Shell, Vite and local Worker services in this
checkout and its sibling `branespace_web` and `branespace_plugins` directories.
It stops their launchers and workers, waits up to ten seconds for graceful
shutdown, then force-stops identified survivors. It does not delete data or
undo remote effects. Python 3, `ps` and `lsof` are required; it uses Core's
virtual environment when available.

Use `--dry-run` to preview selection, `--timeout 20` to allow a longer graceful
shutdown, or `--ports 8774,5173,5179` to change which TCP ports are checked.
Port selection does not authorize killing arbitrary owners. Success confirms
the configured development, preview and inspector ports are free at that check.
An unrelated owner is left running, reported by PID/address, and produces exit
status 1. Unknown launchers and independently managed respawning services may
require separate inspection. Repeating the command after shutdown is harmless.

## First local start: Registry, Core, and Web Shell

Use this path when starting the complete developer experience for the first
time. It keeps four facts separate:

- the Registry on `5179` serves inert plugin metadata;
- Core on `8774` owns durable state and every command;
- the Web Shell on `5173` is the browser UI and proxies `/api` to Core; and
- plugin implementations are discovered only from source roots explicitly
  supplied to Core.

### 1. Prepare the three sibling checkouts

Set paths for your machine. `BRANESPACE_DEV_HOME` is disposable in this
example; choose a private persistent path when you want to retain data.

```sh
export BRANESPACE_WORKSPACE=/absolute/path/to/projects
export BRANESPACE_CORE="$BRANESPACE_WORKSPACE/branespace"
export BRANESPACE_PLUGINS="$BRANESPACE_WORKSPACE/branespace_plugins"
export BRANESPACE_WEB="$BRANESPACE_WORKSPACE/branespace_web"
export BRANESPACE_DEV_HOME=/tmp/branespace-dev
```

The OAuth and MCP implementations are independent checkouts under
`$BRANESPACE_PLUGINS/core.connections`, `$BRANESPACE_PLUGINS/integration.mcp`,
and `$BRANESPACE_PLUGINS/provider.mcp`. Their canonical plugin IDs and runtime
artifacts are unchanged. Core's `plugins` catalog contains only inert contract
stewards and the source-only remote-tool catalog caller; test snapshots under
`tests/fixtures` are not development source roots.

The local macOS computer provider has a nested catalog at
`$BRANESPACE_PLUGINS/agentic_computer_resource_local/plugins`. Supply that root
explicitly as well: discovery does not recursively scan repository directories.

#### Choosing the MCP plugins

For an MCP server, install, enable and activate **MCP Connections**
(`ai.branespace.integration.mcp`) and **MCP Gateway**
(`ai.branespace.provider.mcp`). The first supplies the connection types and setup
declarations; the second performs the MCP protocol operations. For OAuth
sign-in, also activate **Core Connection Authorization**
(`ai.branespace.core.connections`). That plugin handles authorization; it is
not an MCP client.

In **Settings → Connections**, add the server and open **Sign-in and tools**.
Complete the offered sign-in, gateway selection and catalog-access review,
then select the intended tools in the run profile. Installation alone does
not grant tool access. The current gateway supports its declared public HTTPS
Streamable HTTP transport; local stdio servers are not supported.

#### Maintaining plugin descriptions

Each plugin repository can place an optional `catalog.json` beside its
`plugin.json`, or use `registry/catalog.json` in its existing Registry directory.
The root file takes precedence; even an invalid root file prevents fallback.
The Shell uses its summary on plugin cards and its description
in the About section, separately from Core's lifecycle facts. Explain the
plugin's purpose, required companion plugins, setup path and current limits.
Explicitly identify contract-only and placeholder plugins.

```json
{
  "schema_version": 1,
  "plugin_id": "example.plugin",
  "summary": "A short explanation of what this plugin provides.",
  "description": "Explain when to choose it, how to set it up and what it currently supports."
}
```

In version 1 these are the only accepted keys. The ID must match the manifest.
Summary and description are nonempty plain text bounded to 512 and 4096 UTF-8
bytes; the file is bounded to 8192 bytes. Duplicate keys, control characters
other than newline/tab, symlinks and nonregular files are rejected. Missing or
invalid prose leaves lifecycle inspection available with its existing fallback
text.

Version 2 accepts the same keys plus one optional `preview`, a screenshot for
the plugin details dialog:

```json
{
  "schema_version": 2,
  "plugin_id": "example.plugin",
  "summary": "A short explanation of what this plugin provides.",
  "description": "Explain when to choose it, how to set it up and what it currently supports.",
  "preview": {"path": "registry/preview.webp", "alt": "The example workspace with its toolbar"}
}
```

`path` is relative to the folder that holds `plugin.json`, even when the sidecar
is in `registry/`. It has at most 240 UTF-8 bytes and eight `/`-separated
components in NFC form, with no empty, `.` or `..` component, backslash, colon,
control character, trailing dot or space, or Windows device name, and no
component may be a symlink, nor may the folders between the source root and
`plugin.json`. `alt` is 1-256 bytes of single-line plain text; Core trims
surrounding whitespace, including U+FEFF, as the Shell does. The image must be a
still PNG, JPEG or WebP of at most 524,288 bytes, 4,096 pixels per side and
4,194,304 pixels in total. Animated images are refused, including one-frame PNG
and WebP animation containers. Core identifies the format from the bytes, not
from the file name.

In either version, unknown top-level keys and duplicate keys at any depth reject
the whole sidecar. A malformed `preview`, including unknown keys inside it,
drops only the preview and keeps the prose. Core versions without preview
support reject a version 2 sidecar entirely and fall back to their generated
description, so keep version 1 while a plugin must support those versions. The
plugin list never opens the image: Core reads it only when the details dialog
opens, and a missing or invalid image leaves the placeholder there. Previews come
from local sources only; Registry listings and packages carry no standalone
preview.

Descriptions and preview declarations are inert publisher information under
ADR-006. They introduce no new executable identity or authority, grant no
permissions and establish no runtime compatibility, and prose does not belong in
`runtime_artifacts`. Existing manifest, runtime-artifact and signed-package
integrity rules still cover any included bytes: a `catalog.json` in a signed
package is covered by that package, and a preview file that is also a declared
runtime artifact stays part of that artifact's identity. Core reads them from
explicitly configured source catalogs. The Registry development importer
carries the prose, never the preview, into listing metadata during an explicit
import; editing a sidecar does not update a running Registry database by itself.
The development package remains byte-identical when only this prose changes.

Prepare Core and the Web Shell once:

```sh
cd "$BRANESPACE_CORE"
python3.14 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]" --group plugin-tests
npm --prefix shell/web ci
branespace init --home "$BRANESPACE_DEV_HOME"
```

Prepare the public Web workspace once:

```sh
cd "$BRANESPACE_WEB"
npm ci
```

`branespace init` is idempotent, but using a new development home is the
clearest way to rehearse first-run onboarding. Never remove an existing home
merely to retry a failed command; inspect its state first.

After changing Core code or updating its artifact for an existing personal
home, stop Core, its Web Shell supervisor and other commands using that home.
From the updated Core environment, run:

```sh
branespace storage-maintain --home "$BRANESPACE_DEV_HOME"
```

This admits the updated artifact and applies checksummed forward migrations
while preserving the existing store and data. `serve` does not perform that
upgrade. If maintenance is interrupted, retain the exact target artifact and
rerun the same command. Managed namespaces use their separate
[drain and maintenance workflow](../design/platforms/managed-core-storage-rd.md#run-and-maintain).

### Existing OAuth or MCP installations after source extraction

With Core stopped, replace each plugin previously installed from Core's old
`plugins/core.connections` or `plugins/mcp` paths through the normal lifecycle.
For each plugin you intend to keep enabled, substitute its canonical ID:
`ai.branespace.core.connections`, `ai.branespace.integration.mcp`, or
`ai.branespace.provider.mcp`.

```sh
branespace plugins install PLUGIN_ID --home "$BRANESPACE_DEV_HOME" --plugin-source-root "$BRANESPACE_CORE/plugins" --plugin-source-root "$BRANESPACE_PLUGINS"
branespace plugins enable PLUGIN_ID --home "$BRANESPACE_DEV_HOME"
branespace plugins activate PLUGIN_ID --home "$BRANESPACE_DEV_HOME" --plugin-source-root "$BRANESPACE_CORE/plugins" --plugin-source-root "$BRANESPACE_PLUGINS"
```

Restart with all explicit roots as below. Existing connection records remain
in the same home. Source-path replacement changes the installed release identity;
complete any fresh selection or permission review requested by Core. Restarting
alone cannot rebind a saved manifest path or grant authority.

### 2. Terminal 1 — start the local Registry

```sh
cd "$BRANESPACE_WEB"
npm run dev:registry
```

Expected origin: `http://127.0.0.1:5179`. Leave this process running. The
Registry package's `predev` hook applies local D1 migrations to its persistent
Wrangler state before Vite starts. Do not run the prepare command separately as
part of ordinary startup. The bounded development catalog does not fetch plugin
repositories.

Run exactly one local Registry instance. The development server intentionally
uses `strictPort`, so `Port 5179 is already in use` normally means the Registry
from an earlier terminal is still running; it does not mean another Branespace
app was assigned the same port. Verify the existing listener before starting a
replacement:

```sh
lsof -nP -iTCP:5179 -sTCP:LISTEN
curl -fsS http://127.0.0.1:5179/api/registry/v1/health
```

If the response reports `status: "ok"` and the expected local Registry
identity, reuse that process and continue with Terminal 2. Otherwise, identify
the exact owning process from `lsof`, stop it from its original terminal, and
then start the Registry once. Do not silently choose another port: Registry
identity metadata, Core's development recommendation, and browser origins must
continue to agree on the exact origin.

### 3. Terminal 2 — start Core

```sh
cd "$BRANESPACE_CORE"
source .venv/bin/activate

export BRANESPACE_DEVELOPMENT_MODE=1
export BRANESPACE_DEVELOPMENT_REGISTRY_URL=http://127.0.0.1:5179

branespace serve \
  --home "$BRANESPACE_DEV_HOME" \
  --plugin-source-root "$BRANESPACE_CORE/plugins" \
  --plugin-source-root "$BRANESPACE_PLUGINS" \
  --plugin-source-root "$BRANESPACE_PLUGINS/agentic_computer_resource_local/plugins" \
  --host 127.0.0.1 \
  --port 8774 \
  --shell-url http://127.0.0.1:5173/
```

Core prints a one-time `Trusted Web Shell launch URL`. Use it once to pair this
browser profile after Vite starts. Later, bookmark the plain Shell origin or a
conversation URL: the paired browser renews access after reload, sleep, or a
Core restart. The bookmark itself grants no authority. This launcher retains
the Core listener and supervises controlled Core replacement after successful
plugin lifecycle changes; Vite and the Registry remain externally owned.

### 4. Terminal 3 — start the Web Shell

```sh
cd "$BRANESPACE_CORE"
BRANESPACE_API_TARGET=http://127.0.0.1:8774 \
  npm --prefix shell/web run dev
```

Expected origin: `http://127.0.0.1:5173`. Open Core's complete `Trusted Web
Shell launch URL` in a **fresh browser tab**. Do not replace the address in a
tab that already shows the plain Shell: changing only the fragment does not
rerun trusted bootstrap, and the page stays read-only. The root path is the
product Shell. Core diagnostics are available separately at
`http://127.0.0.1:5173/developer/` when Core is launched with that path.

Vite uses [ADR-017](../adr/decisions/surfaces/ADR-017-web-shell-topology-proxy-and-browser-binding.md) durable browser bindings at this fixed origin, including the
same initial pairing, renewal, revocation, and proxy Host checks. Core saves
the home's installation identity and exact Shell port; a later different port
fails closed instead of silently rebinding. A browser previously using v1
reattachment needs one explicit v2 pairing after this code update. Thereafter
neither an eight-hour presenter expiry nor a Core restart requires another
trusted launch. Losing browser storage or explicitly revoking its binding does
require pairing again. Saved onboarding is independent and is not repeated.
Vite has no retained listeners or supervised process recovery, so this remains
focused development testing rather than installed-runtime qualification.

### 5. Complete onboarding in the Shell

Open **System → Onboarding Wizard**, then:

1. Select **Local development Registry** and choose **Next: Inference**. Core
   checks the selected endpoint. Review the presented identity, then choose
   **Confirm registry & continue**. A source already saved and enabled can
   continue directly. The local-only option skips registry contact.
2. Select inference and embedding providers independently.
3. For OpenAI, enter an API key unless an existing default connection is being
   reused unchanged. The Shell sends the value only in the bounded onboarding
   command; Core stores a secret reference rather than an ordinary setting.
4. For Ollama, make sure the local Ollama service is running and pull the exact
   inference and embedding models you intend to select.
5. Review the exact choices, then choose **Finish setup**.

The Core contract stewards should report **source ready**. They are inert
contract manifests and are deliberately never installed, enabled, activated,
or runtime-loaded. For a clean home, the wizard owns the complete lifecycle:
it installs, enables, activates, and mounts the Agentic engine, the selected
Ollama or OpenAI provider runtime, and the local vector relevance runtime, then
creates the provider connection and independent inference and embedding
defaults. Do not run manual `plugins install`, `plugins enable`, or
`plugins activate` commands before clean first-run onboarding.

Core can expand the live runtime generation after a successful apply, so the
new profile and spatial provider should become available without restarting
Core. Existing release changes need an explicit review through the wizard's
plugin action. Successful supported plugin lifecycle commands trigger one
controlled Core replacement, and the paired browser renews access on the same
origin. The Registry and Vite processes remain running.

### 6. Verify the result

From another terminal with the Core virtual environment active:

```sh
branespace onboarding status \
  --home "$BRANESPACE_DEV_HOME" \
  --plugin-source-root "$BRANESPACE_CORE/plugins" \
  --plugin-source-root "$BRANESPACE_PLUGINS" \
  --plugin-source-root "$BRANESPACE_PLUGINS/agentic_computer_resource_local/plugins"

branespace plugins preflight \
  --home "$BRANESPACE_DEV_HOME" \
  --plugin-source-root "$BRANESPACE_CORE/plugins" \
  --plugin-source-root "$BRANESPACE_PLUGINS" \
  --plugin-source-root "$BRANESPACE_PLUGINS/agentic_computer_resource_local/plugins"

branespace doctor \
  --home "$BRANESPACE_DEV_HOME" \
  --plugin-source-root "$BRANESPACE_CORE/plugins" \
  --plugin-source-root "$BRANESPACE_PLUGINS" \
  --plugin-source-root "$BRANESPACE_PLUGINS/agentic_computer_resource_local/plugins"
```

A completed first run has both defaults, zero blocked activation candidates,
and a healthy kernel status. The Shell's System overview is the live-process
runtime projection; a separate CLI process can inspect durable lifecycle state
but does not own the server's mounted runtime generation.

In the Shell's **Agentic Workspace**, Core's saved default run profile should
show the model chosen during onboarding. Select a non-default saved profile
only deliberately. Before the first run, choose **Authorize this profile** to
create the exact persistent, revocable model grant and the exact bounded prior
completed-turn text disclosure grant for that destination and profile;
authorization does not submit the goal. Historical attachments are excluded
from that disclosure. Provider/plugin identities are available under
**Technical details** for diagnosis without becoming the primary labels.
The model selector is refreshed from a configured provider account when that
provider implements account-catalog discovery. A temporary choice applies to
one run and leaves the saved onboarding default unchanged.

The file/image picker imports each selected file into Core's local artifact
store. The currently shipped saved run profile is text-only: an imported file
is shown in the composition but deliberately blocks **Run in Core** until it is
removed. This proves local artifact import without pretending the current
Agent can consume or materialize that file. Removing the selection does not
delete the durable artifact.

### First-start troubleshooting

| Symptom | Meaning and next check |
| --- | --- |
| `Required local plugins are unavailable` lists the local computer resource | Include `$BRANESPACE_PLUGINS/agentic_computer_resource_local/plugins` in Core's explicit source roots, restart Core, then choose **Check again**. The parent repository directory alone does not discover this nested catalog. A registry connection cannot supply the missing local files. |
| `Trusted command authority is required` or mutating controls are disabled | Choose **Reconnect**. A browser that has never paired, lost its storage, or was explicitly revoked needs a trusted pairing link. Pairing does not repeat onboarding. |
| A required API-key message appears | Supply the selected cloud provider's key, or leave its connection settings unchanged when reusing an existing default. Do not put keys in argv, URLs, logs, or ordinary settings. |
| `The local branespace node returned HTTP 422` after updating | Do not click repeatedly. Run `branespace onboarding status` and `branespace plugins preflight`, then inspect the Core terminal. A home affected by the earlier steward-activation defect may show `core.models` enabled and blocked; rerunning current onboarding safely disables that stale steward lifecycle intent and resumes from authoritative state. |
| The wizard reports a plugin repair | Open the offered plugin review, inspect and apply its exact lifecycle action, then return to setup after managed reconnection. `serve --shell-url` supervises Core replacement; plain `serve` without a Shell URL has no managed replacement. A missing source root still requires changing the launch command. |
| `serve` refuses with `missing migration …` and prints an `init` command | Keep Core stopped and run that exact `branespace init --home …` command once, then restart Core. The command is offered only for a recognized missing migration tail. Never run it concurrently with Core. |
| `serve` reports a checksum, unknown-history, or migration-ledger integrity problem without an `init` command | Keep the node stopped, preserve the affected home privately, and restore a separately verified pre-failure snapshot or diagnose the ledger. Do not force a migration. |
| Core warns that an installed plugin release differs from its source release | Open Plugin Manager and review the replacement from the explicit local source. A restart alone does not replace an immutable release. Apply the intended lifecycle actions there; the supervised launcher handles runtime reconciliation. CLI administration remains an explicit stopped-node alternative. |
| Agentic Workspace says exact authorization is required | Use the explicit authorization review during onboarding, or choose **Authorize this profile** for the selected saved profile. The review binds revocable grants to the exact model destination and bounded conversation context: submitted requests from completed, failed and cancelled turns, completed assistant text, and accepted artifacts when the execution profile supports them. Unfinished assistant output and outcome-unknown turns remain excluded. Saving or selecting a profile does not implicitly grant authority. |
| The selected onboarding model is not shown | Confirm the default with `branespace onboarding status`, then use **Refresh Core**. The Workspace reads saved profiles and must not substitute the first model from a provider catalog. |
| A provider model is visible but disabled | The configured account advertises it, but the installed provider adapter has not declared that model compatible with inference. Choose an adapter-supported model. |
| Selecting a file disables `Run in Core` | The file was imported locally, but the current `agent.run.single_move.model_only.v1` profile is text-only. Remove it from this composition to run; an attachment-aware execution profile is required before an Agent can consume it. |
| Registry browsing works but onboarding says a plugin source is missing | Browsing does not install code. Install the compatible release after explicitly confirming its HTTPS registry signing root, or start development Core with the explicit local `branespace_plugins` source root. |
| Registry startup reports `Port 5179 is already in use` | A Registry instance is usually already running. Inspect `lsof -nP -iTCP:5179 -sTCP:LISTEN`, then call `curl -fsS http://127.0.0.1:5179/api/registry/v1/health`. Reuse a healthy expected Registry; otherwise stop only the exact owning process and start it once. Do not move the Registry to an arbitrary port. |
| Registry startup says inspector port `9229` is unavailable and selects another inspector port | This is a development-inspector message, not an application-port assignment. With `5179` also occupied, it is another sign that a Registry development process may already be running; verify `5179` as above. |
| One of `5173`, `5179`, or `8774` refuses connections | Check the process table above: Shell, Registry, and Core are separate listeners. Restart only the missing process with the documented command. |

The remaining sections explain the same workspace as a reference for routine
development, local catalog maintenance, and eventual publication design.

## Repository layout

Use three sibling workspaces:

```text
projects/
  branespace/          Core, CLI, HTTP surface, and Web Shell
  branespace_plugins/  independently versioned plugin repositories
  branespace_web/      public site, docs, and Cloudflare Registry Worker
```

`branespace/plugins` contains only inert Core contract stewards. Concrete
providers, agent engines, Memory implementations, channels, search adapters,
and other integrations belong in their own repositories under
`branespace_plugins`. Core never discovers that sibling path implicitly.

The current extracted repositories are:

- `agentic_computer_resource_local`
- `agentic_engine`
- `channel.slack`
- `memory`
- `provider.anthropic`
- `provider.gemini`
- `provider.ollama`
- `provider.openai`
- `provider.public_text_link_filter`
- `search.brave`
- `spatial.local_lexical`

Each extracted directory is an independent Git repository. Before any public
publication, assign its real origin, commit its source, select a license, and
qualify it independently. A directory with no immutable commit and no origin is
a development checkout, not a registry release coordinate.

## Start the Registry Worker with local D1

From `branespace_web`:

```sh
npm ci
npm run dev:registry
```

The Registry package's `predev` hook applies D1 migrations, then the development
command selects the Worker `development` environment, uses the dedicated
persistent Wrangler state under `branespace_web/.wrangler/state/registry`, and
serves the Registry on `http://127.0.0.1:5179`. The local Worker has a distinct
non-official registry identity. Production builds retain
`https://registry.branespace.ai` and `ai.branespace.registry.official`; no
source rewrite is needed in CI.

The local processes have distinct responsibilities and origins:

| Origin | Owner | Required for |
| --- | --- | --- |
| `http://127.0.0.1:5179` | Registry Worker + local D1/R2 state | Registry metadata browsing and source probes |
| `http://127.0.0.1:8774` | Branespace Core HTTP surface | Web Shell API operations |
| `http://127.0.0.1:5173` | Branespace Web Shell Vite server | Browser UI |
| `http://127.0.0.1:5177` | Public landing-page app | Optional landing-page development only |
| `http://127.0.0.1:5178` | Public documentation app | Optional docs development only |

The CLI is not another listener. It calls the same application services in its
own process and reads the same Branespace home. Opening port `5179` therefore
opens the Registry website, not Core or the Web Shell.

Inspect local tables with:

```sh
npm run registry:db:inspect:local
```

The checked-in D1 migrations currently install a bounded prototype catalog.
They do not fetch plugin repositories. That behavior is deliberate: starting a
Worker must not perform ambient network access or make an unpinned working tree
look published.

For temporary local R&D metadata, prepare a reviewed SQL file and import it into
local state only:

```sh
npm run registry:db:import:local -- /absolute/path/to/development-listing.sql
```

Do not use the local command with `--remote`. D1 state is a projection; the
plugin repository and its exact immutable coordinate remain source truth.

## Point Core and CLI at the local Registry

In the shell used to start Branespace:

```sh
export BRANESPACE_DEVELOPMENT_MODE=1
export BRANESPACE_DEVELOPMENT_REGISTRY_URL=http://127.0.0.1:5179
```

These variables replace only the process-local, uncontacted recommendation.
They do not probe, trust, persist, enable, or contact the Registry. Confirm it
through the same ceremony used for every custom source:

```sh
branespace plugin-registries list --home /tmp/branespace-dev
branespace plugin-registries probe \
  --base-url http://127.0.0.1:5179 \
  --allow-insecure-http
branespace plugin-registries add --help
```

Use the exact registry id and identity digest returned by `probe` when running
`add`. The Web Shell presents the same recommendation and calls the same
application service through authenticated loopback HTTP.

ADR-006 admits signed acquisition from an explicitly trusted HTTPS registry.
Local HTTP registries remain metadata-only in normal runtime composition. For
source development, keep the explicit local catalogs below; for staging package
installation, follow the signing-root confirmation and exact-version commands
in the repository README. Start source-development Core with both catalogs:

```sh
branespace init --home /tmp/branespace-dev
branespace serve \
  --home /tmp/branespace-dev \
  --plugin-source-root /absolute/path/to/branespace/plugins \
  --plugin-source-root /absolute/path/to/branespace_plugins \
  --host 127.0.0.1 \
  --port 8774
```

The second root is explicit. Adding or moving a sibling repository changes no
running node until the operator supplies a source root and restarts/reconciles
the relevant lifecycle state.

## Start Core and the Web Shell

The Registry does not start or host Branespace. Keep it running, then start
Core in a second terminal. Export the development Registry settings in this
terminal because they are process-local composition settings:

```sh
export BRANESPACE_DEVELOPMENT_MODE=1
export BRANESPACE_DEVELOPMENT_REGISTRY_URL=http://127.0.0.1:5179

branespace serve \
  --home /tmp/branespace-dev \
  --plugin-source-root /absolute/path/to/branespace/plugins \
  --plugin-source-root /absolute/path/to/branespace_plugins \
  --host 127.0.0.1 \
  --port 8774 \
  --shell-url http://127.0.0.1:5173/
```

Keep the one-time `Trusted Web Shell launch URL` printed by Core. Start Vite in
a third terminal:

```sh
BRANESPACE_API_TARGET=http://127.0.0.1:8774 \
  npm --prefix shell/web run dev
```

Open Core's complete trusted launch URL in a fresh browser tab. This is the
primary browser entry, not the plain `5173` URL. Do not paste it into an
already-loaded plain Shell tab: a fragment-only navigation does not reload the
bootstrap. The plain
`http://127.0.0.1:5173/` page is deliberately read-only; without the two
one-use handoffs it cannot mutate registries, plugins, connections, settings,
or onboarding state.

For diagnostics, start Core with the same command but set
`--shell-url http://127.0.0.1:5173/developer/`, then open that new one-time URL.
The developer console and product Shell share the same trusted bootstrap,
and application services. They remain deliberately distinct browser
applications: the product path owns registry, plugin, settings, and profile
management without fetching diagnostic panels; the developer path hosts Core
diagnostics without duplicating the product workspace or System manager.

## CLI onboarding uses the same business logic

The CLI may inspect, compile, and apply onboarding without the Web Shell:

```sh
branespace onboarding status \
  --home /tmp/branespace-dev \
  --plugin-source-root /absolute/path/to/branespace/plugins \
  --plugin-source-root /absolute/path/to/branespace_plugins

branespace onboarding plan \
  --inference-provider ollama \
  --inference-model qwen3:8b \
  --embedding-provider ollama \
  --embedding-model pplx-embed-context-v1-4B

branespace onboarding apply \
  --home /tmp/branespace-dev \
  --plugin-source-root /absolute/path/to/branespace/plugins \
  --plugin-source-root /absolute/path/to/branespace_plugins \
  --inference-provider ollama \
  --inference-model qwen3:8b \
  --embedding-provider ollama \
  --embedding-model pplx-embed-context-v1-4B
```

For a cloud provider, pass the exact bounded JSON secret document on standard
input with `--secrets-json-stdin`; never put a key in argv, a URL, settings,
logs, or checked-in development SQL. CLI calls the application service with
`local.cli`; HTTP calls it with `local.http`. Provider selection, connection
merging, lifecycle reconciliation, and independent inference/embedding preset
compilation live only in that application service.

## Developing workspace apps with physical files

An installed editor can use the opt-in [ADR-019 v5 workspace profile](../adr/decisions/surfaces/ADR-019-sandboxed-plugin-views-and-workspace-bridge.md).
Open, Save, Save As and Export operate on the filesystem available to the person
using the Shell. They do not upload the file to Core, create a domain record,
or require Branespace artifact storage. A mounted/network volume is selectable
when the browser's operating-system picker exposes it.

Declare a new view identity and include every packaged resource in the same
plugin's `runtime_artifacts`:

```json
{
  "view_type_id": "editor.workspace.v5",
  "title": "Scene editor",
  "description": "Edit scenes and save ordinary files on your computer.",
  "script_path": "web/editor.js",
  "bridge_version": 5,
  "placement": "workspace",
  "record_access": [],
  "operation_access": [],
  "file_access": ["open", "save", "export"],
  "worker_access": true,
  "resources": [
    { "resource_id": "geometry.worker", "path": "web/geometry.js", "kind": "worker" },
    { "resource_id": "default.palette", "path": "web/palette.bin", "kind": "data" }
  ]
}
```

Use only the file actions needed by the app. `worker_access` defaults to false;
worker resources require it to be true. Resources have unique lowercase dotted
identifiers and paths, with at most 32 per view. Worker sources remain
self-contained classic JavaScript. Scripts, workers and binary resources use
the existing 16 MiB runtime-file bound, the package remains bounded at 64 MiB,
and stylesheets retain their 1 MiB bound. These are shipped-code/resource bounds,
not limits on user-selected documents. Empty binary resources are supported.

The fixed host supplies `window.braneView` before evaluating the app bundle.
It owns initialization and ordered request identities; do not install a second
v1-v4 handshake listener. TypeScript authors can include the host API
[declaration file](../../shell/web/public/plugin-app-api.d.ts) without a runtime import. Wait for `ready` before using the API. For example:

```javascript
const view = window.braneView;
let target;

// Connect these callbacks to the app's Open and Save controls.
async function openScene() {
  await view.ready;
  const opened = await view.files.open();
  if (opened.outcome !== "opened") return;
  await loadScene(opened.blob); // Stream/parse only what the editor needs.
  if (target) await view.files.release(target);
  target = opened.target;
}

async function saveScene() {
  const saved = await view.files.save({
    name: "scene.json",
    mediaType: "application/json",
    blob: new Blob([serializeScene()], { type: "application/json" }),
    ...(target ? { target } : {})
  });
  if (saved.outcome === "saved") target = saved.target;
  // Handle cancelled/refused/unknown/download_started explicitly in the app.
}

async function exportMesh() {
  // Export never replaces the current document's target.
  return view.files.export({ name: "mesh.obj", mediaType: "text/plain", blob: exportedMesh });
}

async function prepareGeometry() {
  const worker = await view.createWorker("geometry.worker");
  worker.postMessage({ vertices: buffer }, [buffer]);
  // Ordinary Worker/OffscreenCanvas/transferable APIs stay inside the frame.
  // Call worker.terminate() when the task or document ends.
  const palette = await view.readAsset("default.palette");
  return { worker, palette: palette.blob };
}

async function closeDocument() {
  // This forgets only the destination reference; it never deletes a file.
  if (target) await view.files.release(target);
  target = undefined;
}
```

Wire file metadata uses `name`, `media_type` and a native immutable `blob`;
the helper exposes camelCase `mediaType`. Blob contents do not pass through the
64 KiB domain-record or plugin-operation JSON payloads. The host forwards Blob
data to browser file APIs without reading the whole file into a byte array.
Browser/file-system capacity and plugin memory consumption still apply.
Calling `files.save` without `target` performs Save As. Retain the new target
only after `saved`, and release any old destination the editor no longer uses.

The trusted Shell presents every file action. Opening the view or holding a
target token does not authorize a silent read/write; there is no autosave,
directory access or arbitrary path API. Targets are private to one live mount,
are limited to 16 retained selections, and end on close, refresh, revocation or
release change. Release selections no longer used by the editor. Open-only apps
receive no retained writable target.

Feature detection determines the available browser interaction. With native
file-picker support, Save can overwrite the selected file after fresh trusted
confirmation, and Save As can select a different destination. Otherwise Open
uses a file input and save/export presents **Download a copy**. The fallback
does not overwrite the original file and reports `download_started`, not
`saved`. Only successful native writer close reports `saved`. Keep the draft
for `cancelled`, `refused`, `outcome_unknown` or a lost connection; do not retry
an uncertain save automatically. A picker that is already open can itself
create/change a selected destination even if the view closes meanwhile.

Worker admission allows local blob workers, including plugin-created nested
workers; it does not enforce a hard worker-count/CPU/RAM/GPU quota. The host
verifies packaged resource bytes, while opaque origin and CSP still block
Shell-origin access and ordinary network fetches. Resources may become local
Blob URLs for images/fonts/media; release app-created URLs when done. Closing
the view ends its interactive workers. Shared/service workers and threaded
WebAssembly requiring cross-origin isolation are outside this profile.

V5 sequences replace the lifetime request-ID Set: sessions can exceed 1,024
requests without closing. Finite rate/concurrency bounds remain, and duplicate
or old sequences never redispatch an effect. V1-v4 retain their existing
contracts; adopting v5 requires a new declaration and the v5 helper. Rebuild
and reactivate the exact plugin release, restart Core/load the matching Shell
when updating host code, then reopen the app and review its declared access.

## Registering a live document with the Agent SDK

A bridge v6 workspace can offer the current draft to a trusted Agent presenter.
The [example board](../../tests/fixtures/workspace_apps/board) is an installable JavaScript
plugin with a complete manifest and working Apply, Discard and Undo controls.
The same API serves a board, a scene or a timeline. Add two capability packages
under `capabilities.contracts` with your app's request and response schemas.
Reference them in the workspace view. A JavaScript-only app may leave
`entrypoints` empty. Its runtime artifacts must contain its declared view assets.

```json
{
  "view_type_id": "board.workspace.v6",
  "title": "Board",
  "description": "Edit cards on a board.",
  "script_path": "board.js",
  "bridge_version": 6,
  "placement": "workspace",
  "record_access": [],
  "agent_access": { "describe": "board.inspect.v1", "propose": "board.preview.v1" }
}
```

Register handlers when the editor opens a document. Here, `board` stands for
your editor, and its revision changes whenever the draft or selection used by
a proposal changes.

```js
const live = window.braneView.agent?.openDocument({
  label: board.title,
  revision: () => String(board.revision),
  describe: query => board.describePage(query),
  propose(change, call) {
    const issue = board.validate(change);
    if (issue) return { status: "invalid", reason: issue };
    board.stagePreview(call.previewId, change, call.revision);
    return { status: "previewed" };
  },
  discardPreview: id => board.removePreview(id),
});
```

The package's semantic profile supplies the tool description, up to 2,048
UTF-8 bytes. Core can prepare both as regular model function definitions from the
verified release. Return bounded objects that match the two packages. Use a page
cursor for large documents. The portable schema requires bounded strings and
arrays. Fixed-point integers or decimal strings can represent fractional
coordinates. A successful proposal returns `{"status":"previewed"}`. Its
validation error can give the Agent a correction of up to 512 UTF-8 bytes.
The transport limit is 64 KiB per JSON payload.

Keep previews separate from edits. The editor's Apply action checks the base
revision, commits one undo step and calls `live.finishPreview(id)`. Discard
removes just that preview and calls the same method. Async handlers receive an
`AbortSignal` in `call.signal`. Call `live.close()` when the document closes.
Registering another document also retires the old handlers.

Offer **Open conversation** in the app menu when `braneView.agent.openConversation`
is available. Call it directly from the person’s menu action to show or focus
the private chat named for the app and its open document. The person can move
or resize the chat and keep working in the app. Reopening returns to the same chat.
When an animated menu closes, keep focus in the chat if the Shell has already
focused it. For a Kobalte `Menubar.Content`, use
`onCloseAutoFocus={event => { if (!document.hasFocus()) event.preventDefault(); }}`.
Each additional window or replacement document gets its own chat. If the usual
profile cannot use the app’s tools, **Choose a compatible profile** lists the
saved Agents that can. This choice applies to the app chat. Send a follow-up
after the current reply so it can use the same live document.
Before the first turn, the Shell shows the document and the recipients selected
by that profile. A single confirmation covers further reads and proposals for
this attachment. If a later turn would share the chat history with a new
recipient, the Shell names it and asks first. Closing or replacing the document
retires the attachment. Keep Apply, Discard and Save inside your app.
[SDK types](../../shell/web/public/plugin-app-api.d.ts)

## Developing contextual plugin views

The source development contract is [ADR-019 bridge v3](../adr/decisions/surfaces/ADR-019-sandboxed-plugin-views-and-workspace-bridge.md).
It lets a plugin package its own interactive presentation for a semantic record.
The plugin owns its controls and draft state; Core does not need to know whether
it renders a slider, table or multi-step editor. This section describes source
development, not installed-release adoption or qualification.

Add a new immutable view identity to the plugin's `view_types`. For example,
assuming `example.item.v1` is declared by the same manifest:

```json
{
  "view_type_id": "item.context.v1",
  "title": "Item workspace",
  "description": "Inspect an item and propose changes from its conversation context.",
  "script_path": "views/item-context.js",
  "style_path": "views/item-context.css",
  "bridge_version": 3,
  "placement": "contextual",
  "record_access": [
    { "record_type_id": "example.item.v1", "operations": ["read", "propose_update"] }
  ],
  "subject_access": [
    { "kind": "domain_record", "record_type_id": "example.item.v1" }
  ]
}
```

Include the self-contained classic JavaScript bundle and optional CSS in that
release's `runtime_artifacts`. The host verifies the exact assets before mounting
its fixed iframe. Generate the interface from authorized live data inside that
bundle; do not load remote scripts, choose an iframe URL, or send freshly generated
executable HTML/JavaScript over the bridge. Changing a declaration's access scope
requires a new view identity; preserve existing application-view declarations.

V3 requires contextual placement. `subject_access` contains at most eight distinct
same-manifest record types and must match the `record_access` type set exactly.
Every entry requires `read`; `propose_update` is optional. That `read` permits only
the host-bound subject through `context.read`, not arbitrary record IDs or browsing.
Additional domain operations use the existing finite `operation_access` contract
references and `plugin.operation`, with their own host policy and approval.

After accepting the host initialization on
`branespace.sandbox_view.bridge.v3`, reply `ready` with the supplied `mount_nonce`
on the supplied application port. Requests use that port, a fresh bounded
`request_id`, and the same nonce. Fetch the current subject with:

```json
{
  "protocol": "branespace.sandbox_view.bridge.v3",
  "kind": "request",
  "mount_nonce": "host-supplied-mount-nonce",
  "request_id": "read-1",
  "method": "context.read"
}
```

The response's `result.subject` identifies the bound record, while
`result.record.document` and `result.record.record.revision` hold its current
document and revision. `result.host` supplies bounded display information.
There is no implicit access to conversation messages or embeddings. Keep a local
draft and submit `domain_records.propose_update` with only `expected_revision`
and the complete replacement `document` added to the request envelope. The draft
is limited to 64 KiB of canonical JSON; omitted optional fields are removed by
full replacement. Never send a target, authority, action ID or confirmation.

The trusted host validates the schema, rereads its exact record/source and shows
the proposed changes for review before using ordinary canonical CRUD. A separate
[ADR-008](../adr/decisions/domain_records/ADR-008-domain-records-authority-modes-and-presentations.md) update-presentation declaration is not required for this proposal path.
Existing v1/v2 application views and host CRUD forms retain their interfaces;
their query/read/`present_*` methods cannot be called through v3. On completion,
request fresh context. On conflict, retain the draft for explicit reconciliation;
never silently apply it to a newer revision. An unknown outcome must not trigger
an automatic retry, and closing a view does not cancel a dispatched write.

The user authorizes the exact renderer for the current conversation. This grant
stays in memory; source authority is independently checked for every bound
subject. Revocation, leaving the conversation, refresh or renderer/source changes
invalidate access. Ranking refresh keeps an open editor's subject stable; it
does not authorize another record or replace unsaved work. Verify this lifecycle
in disposable development data before preparing any release change.

### Previewing a conversation file

An installed plugin can render a file held by the open conversation in a related
card. Include the self-contained script in the same release's `runtime_artifacts`
and add an entry to `view_types`. Shumbark's declaration is

```json
{
  "view_type_id": "shumbark.scene.preview.v1",
  "title": "3D scene",
  "description": "Explore a saved Shumbark scene.",
  "bridge_version": 7,
  "placement": "contextual",
  "script_path": "web/shumbark-preview.js",
  "record_access": [],
  "operation_access": [],
  "subject_access": [{
    "kind": "file_version",
    "media_type": "application/vnd.branespace.shumbark",
    "extensions": [".shumbark"],
    "magic": "SHUMBARK",
    "max_bytes": 16777216
  }]
}
```

In the frame, read the saved version once when it mounts.

```js
const { name, mediaType, sizeBytes, sha256, capturedAt, blob } =
  await braneView.request("context.read");
```

`blob` is a browser `Blob` with the declared media type. `sha256` is its
lowercase hexadecimal digest and `capturedAt` is the saved version's timestamp.
Use `braneView.subscribeAppearance` for theme and motion preferences. The host
checks the current release and the file's conversation, ownership, suffix, size,
type and signature. If two renderers match the same file, neither receives it
automatically. An attachment or a reviewed file acquisition establishes custody.
Sending that file to a model requires its own approval.

The first eligible card opens in 3D. Readers can switch between Text and 3D in
the header or the particle menu. Selecting another scene releases the previous
frame. The browser remembers the choice for each conversation and file version.

## Development seed and publication maturity

The next safe development-seed command should consume a reviewed lock whose
entries contain either:

- an origin URL plus exact immutable Git commit; or
- an explicit local checkout plus `non_publishable: true`.

It should validate Core `plugin.json`, create deterministic package and listing
projections, record the resolved coordinate and dirty-tree state, upload only to
local Wrangler storage, and import D1 rows transactionally. It must be an
explicit command, never a `dev`, server-start, or migration side effect. The
newly extracted repositories do not yet have origins or initial commits, so no
truthful fetch lock can be checked in today.

A production publication path should later be a separate authenticated
ceremony:

1. Plugin-repository CI validates the exact Core manifest, tests, package
   contents, license, and compatibility against an immutable commit.
2. A preparation tool emits one reviewable candidate containing listing
   metadata, exact source coordinate, package bytes and size, manifest and
   package digests, and publisher signatures.
3. An authenticated staging endpoint verifies publisher ownership, closed
   schemas, digests, compatibility, signatures, archive safety, and policy;
   automated scanning and human moderation record an audit decision.
4. A separate compare-and-swap promotion makes that exact candidate visible or
   current. Yank, quarantine, rollback, and key rotation are explicit audited
   state changes.

[ADR-006](../adr/decisions/extensions/ADR-006-plugin-supply-chain-staging-and-activation.md) now governs the implemented first-party staging
publication and Core acquisition path. Production submission and open publisher
enrollment remain closed. Manual
D1 SQL may support disposable local R&D and, if absolutely necessary, a
reviewed production metadata correction, but it is not a plugin publication
API and must not imply install authority.
