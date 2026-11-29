# branespace Web Shell

This is the browser Web Shell source for branespace.ai.

The Web Shell is a human-facing operating shell over one trusted local
Branespace node. It is a presentation and typed-intent surface—not the kernel,
the Python package, backend plugin authority, or durable truth.

## Current R&D candidate

The current candidate preserves the original status, permission, audit,
recovery, and fixed capability-probe controls and adds:

- synchronous pre-render capture and erasure of both one-use launch handoffs;
- closure-owned command bearer and non-extractable presenter HMAC key custody;
- a closed catalog of audited, bundled, same-realm frontend modules;
- independent lazy Agentic view instances with bounded load, mount, and
  disposal behavior;
- one exact model-only Agent Run adapter backed by Core runtime, provider
  options, submission, event, and inspection routes;
- Core-owned durable Agentic sessions whose submitted text, validated terminal
  output, exact run identity, and lifecycle survive Shell refresh, navigation,
  browser closure, and Core restart according to the documented crash rules;
- a host-owned System surface for plugin lifecycle commands, plugin-settings
  whole-document compare-and-swap, durable Agentic composition presets, and
  independent embedding-target presets for every active `model.embed`
  provider, plus explicit registry-source management and catalog browsing;
- a bundled first-run contribution that installs and activates exact discovered
  local plugin releases, first offers an explicitly checked official/custom
  registry or an explicit local-sources-only path, onboards deduplicated
  provider connections without exposing secrets, and independently compiles
  inference and embedding defaults;
- an optional late-bound spatial presentation with exact cross-session semantic
  neighborhoods, labeled collision-safe reader artifacts, an accessible
  Related list, and one shared-camera accelerated spatial view with
  orbit/pan/dolly/touch/focus controls and full-mode DOM restoration.

This remains an R&D candidate, not a production-qualified frontend. Spatial is
lazy and uses pinned Three.js with WebGPU when available, WebGL otherwise, and
an accessible DOM fallback if acceleration cannot initialize. Device-loss
recovery remains open, and final release qualification has not been run.
Semantic scores and spatial coordinates, selection, camera transforms,
active-tab choice, and DOM instances are disposable presentation state.
Non-archived Core sessions are reconstructed as Agentic views after trusted
Shell reattachment.

Bundled native modules execute in the Shell's JavaScript realm and are part of
its trusted computing base. They are not sandboxed. There is no public
frontend-package manifest, arbitrary dynamic module URL, marketplace, stable
frontend SDK, remote-Core topology, or supported CORS topology.

**System → Modules** discovers settings, credentials, and optional manager views
from ready, activated plugin declarations. The shared forms render the declared
schema; implementation defaults and strategy remain plugin-owned. Standard
capability-model selectors use the declared capability and Core's model catalog,
without provider-specific fields in the Shell. Custom plugin managers use the
separate verified sandboxed-view lane. Existing audited bundled companions keep
their exact backend dependencies; installing a plugin does not inject arbitrary
code into the Shell's trusted JavaScript realm.

**System → Settings → Profiles → Capability contracts** exposes owner-described
kernel policies on their matching capability rows. Computer Execute controls
delegated action allowance and validity. Agent Run controls model rounds for
profiles using native function tools; its initial value of 33 is editable, not
a fixed maximum. A prepared run retains its reviewed limits, while a tighter
current policy can refuse later work. Plugin settings and recommendations never
raise these policies or grant permission.

The System surface reports backend lifecycle phases separately:

```text
source discovered -> installed -> enabled -> activated -> runtime loaded
```

The same lifecycle application commands are admitted from the CLI and trusted
local HTTP. Settings edits require redeemed command authority and the exact
activated settings schema; secrets remain references, never settings values.
Registry recommendations cause no network access on mount: the user must check
and confirm an exact registry identity before Core persists it. Core, not the
browser, performs bounded discovery and catalog reads. Registry acquisition is
deliberately unavailable until package, manifest, digest, and signature
contracts are compatible end to end.
The saved families are the exact model-only Agentic composition preset and the
independent embedding-target preset. The latter stores provider/plugin/model
selection intent, not credentials or vector-space authority. Capability-contract
profile identities remain read-only semantics.

## Development

For presentation changes, follow the
[Web Shell UX conventions](src/brane_uikit/docs/web-shell-ux.md). They collect
the shared UIKit patterns and intentional exceptions agreed during the redesign.

### Brand assets

The official 256×256 gradient symbol (the open lowercase "b") is bundled with
UIKit at
[`src/brane_uikit/components/icon/branespace-mark.png`](src/brane_uikit/components/icon/branespace-mark.png).
Use `BraneMark` in Solid views or `createBraneMarkElement()` in imperative DOM
views so headers and conversation marks stay consistent. The browser's
[`public/favicon.png`](public/favicon.png) is the logo kit's own favicon, a
white symbol on violet, not a copy of the mark. Keep the original colors in
every skin.

About shows the horizontal logo from the kit's horizontal refinements, whose
first letter is the gradient "b", supplied once for dark surfaces
([`public/branespace-unified-gradient-on-dark.svg`](public/branespace-unified-gradient-on-dark.svg))
and once for light ones
([`public/branespace-unified-gradient-on-light.svg`](public/branespace-unified-gradient-on-light.svg));
CSS shows the one that matches the skin's color scheme. The earlier 1502×848
logo in [`public/branespace-logo.png`](public/branespace-logo.png) remains for
the repository README only. All of these are exact copies of the supplied
artwork.

System → About opens a compact modal with the full logo, release version,
license, source links, and the website, documentation, and plugin
registry. Vite reads the version from
[`branespace/release_identity/__init__.py`](../../branespace/release_identity/__init__.py)
at startup/build time, so it identifies this build rather than polling a
connected Core. Restart the development server after changing that version.

### Dialog windows

Use `DialogWindow` from `@brane-uikit` for every Shell-owned modal. Kobalte
owns the portal, focus trap, Escape handling and scroll lock; the shared UIKit
recipe owns the header, typography, spacing, surface, circular close button,
scrolling body and optional footer. Choose a size preset instead of adding
feature-specific window chrome. DOM-based views use `createDialogController`,
which renders the same component and must be disposed with the view.

Callers keep their existing save, authorization and cancellation decisions.
Onboarding requires its explicit close confirmation, and busy operations can
lock dismissal. Nested windows return focus to their opener. Settings retains
its content owner across closure so background inventory and drafts survive.
Native file selection and printing remain browser-owned.

### Local startup

From the Core repository, initialize a stable development home and install
dependencies once:

```sh
python -m branespace init --home "$HOME/.branespace-dev"
python -m branespace doctor --home "$HOME/.branespace-dev" --plugin-source-root plugins
npm --prefix shell/web ci
```

Install dependencies in the sibling `branespace_web` checkout with `npm ci`. Then start the
three local processes in this order so Vite never begins by proxying to a Core
listener that does not exist yet.

Terminal 1, from `branespace_web`:

```sh
npm run dev:registry
```

The Registry package's `predev` hook applies its local D1 migrations. Do not
run the D1 prepare command separately during ordinary startup.

Terminal 2, from the Core repository:

```sh
export BRANESPACE_DEVELOPMENT_MODE=1
export BRANESPACE_DEVELOPMENT_REGISTRY_URL=http://127.0.0.1:5179

python -m branespace serve \
  --home "$HOME/.branespace-dev" \
  --plugin-source-root plugins \
  --plugin-source-root ../branespace_plugins \
  --plugin-source-root ../branespace_plugins/agentic_computer_resource_local/plugins \
  --host 127.0.0.1 \
  --port 8774 \
  --shell-url http://127.0.0.1:5173/
```

Use the complete one-time `Trusted Web Shell launch URL` printed by Core to
pair the browser. This fixed-origin launcher supervises Core replacement after
plugin changes while keeping the Core port and browser binding stable. Vite
remains separately owned.

Terminal 3, from the Core repository:

```sh
BRANESPACE_API_TARGET=http://127.0.0.1:8774 npm --prefix shell/web run dev
```

Open Core's complete trusted launch URL in a fresh browser tab. This is the
primary product entry, rather than the plain `http://127.0.0.1:5173/` URL. Do
not paste it into an already-loaded plain Shell tab. It contains two
short-lived, one-use handoff codes in the URL fragment. The irreducible
bootstrap erases the complete fragment before rendering or network access,
redeems command authority first and presenter material second, and never places
the resulting bearer or key in browser storage or contribution contexts.

For a fresh home, open **System → Settings → Onboarding Wizard** and choose
your inference and embedding models independently. With the first-party source
catalog configured, DeepSeek, Groq, LM Studio, Mistral AI, OpenRouter and xAI
are available for inference. LM Studio and Mistral AI also offer embeddings.
**Finish setup** installs and activates the selected providers and the standard
foundation, including the host's computer provider. Core mounts the runtimes
and saves your exact model choices. If an existing release needs repair, use
the wizard's plugin review action to apply the change and reconnect the Shell.

The product includes user-facing System management for registries, plugins,
settings, and profiles. Core diagnostics are confined to the separate developer
console at `http://127.0.0.1:5173/developer/`; that diagnostic application does
not duplicate the product's System manager. To give that console authority,
launch Core with its developer path and open the resulting trusted URL.

To test the capability probe control, prepare the first-party probe plugins
through the CLI before starting or restarting the Python server:

```sh
python -m branespace plugins install ai.branespace.system.provider_probe \
  --home "$HOME/.branespace-dev" \
  --plugin-source-root tests/fixtures/plugin_catalog
python -m branespace plugins enable ai.branespace.system.provider_probe \
  --home "$HOME/.branespace-dev"
python -m branespace plugins activate ai.branespace.system.provider_probe \
  --home "$HOME/.branespace-dev" \
  --plugin-source-root tests/fixtures/plugin_catalog

python -m branespace plugins install ai.branespace.system.caller_probe \
  --home "$HOME/.branespace-dev" \
  --plugin-source-root tests/fixtures/plugin_catalog
python -m branespace plugins enable ai.branespace.system.caller_probe \
  --home "$HOME/.branespace-dev"
python -m branespace plugins activate ai.branespace.system.caller_probe \
  --home "$HOME/.branespace-dev" \
  --plugin-source-root tests/fixtures/plugin_catalog
```

Then open the trusted launch URL and inspect the capability probe panel. The
shell first checks authenticated local HTTP readiness for the fixed probe. When
readiness reports `ready`, click `Invoke` and inspect the result. That probe
panel does not mutate lifecycle or grants; lifecycle controls live in System.

The Agentic workspace never substitutes fake providers when Core has no active
provider. A usable run requires one active handled `agent.run` provider, one
active handled `model.infer` provider, and at least one available model from the
saved default or explicitly selected run profile. The normal view shows the
profile's display name and exact model; provider and plugin ids remain in a
closed **Technical details** disclosure. If the exact profile is not yet
authorized, **Authorize this profile** creates its exact persistent, revocable
model grant together with the exact bounded prior completed-turn text
disclosure grant for that destination and profile. Historical attachments are
excluded from the disclosure. Authorization does not run the profile. Every
later submission receives a fresh private idempotency key. A lost or ambiguous
response locks that view and is not automatically retried.

For providers that implement an account catalog, the workspace fetches the
configured account's current model list when it opens a saved profile. The
saved model remains the explicit default. Choosing another adapter-supported
model changes only the next run composition; it does not silently rewrite the
saved profile. Account-visible models whose adapter compatibility is not yet
declared remain visible but disabled.

### Durable Agentic sessions

An Agentic tab is a projection of exactly one Core-owned durable session. Core
accepts each turn before provider execution and retains its submitted text,
validated terminal output, exact selected composition, and Agent Run
identities. Reloading or closing the Shell only disconnects the lifecycle
projection; it never cancels accepted work. A later trusted Shell launch lists
the non-archived Core sessions and recreates their tabs. A direct
`/?session=<session-id>` link selects the exact session after authority
reattachment.

Core exposes the lifecycle states `queued`, `running`,
`cancellation_requested`, `cancelled`, `completed`, `failed`, and
`outcome_unknown`. The Shell reconnects through bounded Server-Sent Events and
falls back to polling, always rebuilding from Core rather than browser state.
This is lifecycle snapshot streaming, not provider-token streaming: the current
`model.infer.v1` contract publishes output only after Core has validated and
durably attached the terminal message.

**Stop** is an explicit idempotent cancellation request. A queued turn can be
cancelled before dispatch. A running turn first becomes
`cancellation_requested`; Core does not claim that an already dispatched model
request or external effect stopped. Rename and Archive are also Core commands;
Archive preserves history, which can be restored from Archived conversations.
Press **Cmd+Shift+A** on macOS or **Ctrl+Shift+A** on Windows/Linux to archive the
active conversation immediately and select its neighbor. The shortcut works in
the composer, ignores held-key repeats, and is inactive while a dialog or menu is
open. The Archive menu item retains its confirmation dialog. A plain tab close
only closes that disposable view.

After a graceful server shutdown, the worker settles its bounded in-flight
call before runtime unload. After hard process loss, undispatched queued turns
may continue on restart, while an unproven dispatched turn becomes
`outcome_unknown` and is never retried automatically. Core selects bounded text
from prior completed turns only under the exact persistent, revocable v2
conversation-context grant for the selected destination and profile. That
grant is separate from leaf-model authorization. The trusted Shell also
submits bounded exact input/output versions from completed turns by default;
an incomplete bounded read sends none of those prior files.

The workspace also accepts bounded files and images into local artifact
storage. Import creates durable artifact/version identities over exact local
bytes and does not itself send content to a model provider. Pending composer
chips are unsent files only; after acceptance, file cards remain in the
transcript. Compact context controls can exclude one exact version from the
next prompt without deleting history. Core still validates exact selectors,
materialization, provider compatibility, and current egress authority.

Inference and embeddings need not use the same provider. First-run setup can,
for example, compile OpenAI inference and Ollama embeddings as separate defaults.
System → Settings → Profiles also exposes any active conforming `model.embed` provider,
including self-hosted and organization plugins. The resolved vector-space digest
is shown live but is not persisted as preset authority, and changing the default
never mutates or revectorizes an existing corpus.

The bundled executable onboarding paths in this R&D milestone are OpenAI and
Ollama. Anthropic and Gemini are displayed as contract-only and cannot be
selected yet because their shipped plugin manifests declare connection schemas
but no inference or embedding capability entrypoints. The Shell does not invent
provider authority that those plugins do not implement.

The browser calls same-origin `/api/v1/status`; Vite proxies `/api` to
`BRANESPACE_API_TARGET` during development. This variable is read by
`vite.config.ts`, not by browser runtime code, so it does not need a `VITE_`
prefix.

## Production-style local serving

Build the separately pinned Shell artifact, then serve it from the loopback-only
static server. The server proxies same-origin `/api` requests to an exact
loopback Core origin and rejects unexpected Host headers.

```sh
npm --prefix shell/web ci
npm --prefix shell/web run build
BRANESPACE_CORE_ORIGIN=http://127.0.0.1:8774 \
  npm --prefix shell/web run serve:production
```

Start Core with `--shell-url http://127.0.0.1:4173/` and open the one-use launch
URL it prints. `BRANESPACE_SHELL_HOST`, `BRANESPACE_SHELL_PORT`, and
`BRANESPACE_SHELL_DIST` are process-only server settings; the host must remain
loopback and the Core origin must be exact loopback HTTP with an explicit port.

To open the production-style developer console with trusted command authority,
start Core with `--shell-url http://127.0.0.1:4173/developer/`. Use the root
Shell URL for ordinary product sessions and System management; diagnostic
panels remain developer-only.

Vite uses port `5173` with `strictPort: true`. If the port is already occupied,
first determine whether the expected Shell is already running and reuse it when
appropriate. A development home retains its exact paired Shell origin, including
the port. For an alternate-port experiment, use a separate disposable home with
Core's `--shell-url http://127.0.0.1:5174/`, then start Vite explicitly:

```sh
BRANESPACE_API_TARGET=http://127.0.0.1:8774 npm --prefix shell/web run dev -- --port 5174
```

Open only the new one-time trusted launch URL printed by that Core process.
Changing Vite's port does not rebind an existing home's origin. A conflicting
`--shell-url` fails closed; restarting the same home does not replace its pairing.

## JetBrains / PyCharm

Use two run configurations:

1. Python module configuration:
   - Name: `branespace serve for web dev`
   - Module: `branespace`
   - Parameters:
     `serve --home /Users/<you>/.branespace-dev --plugin-source-root plugins --host 127.0.0.1 --port 8774`
   - Working directory: repository root
   - Environment: `PYTHONUNBUFFERED=1`

2. npm configuration:
   - Name: `start web dev`
   - `package.json`: `shell/web/package.json`
   - Command: `run`
   - Script: `dev`
   - Environment: `BRANESPACE_API_TARGET=http://127.0.0.1:8774`

Run the Python configuration first, then the npm configuration.

## Verification

Focused frontend checks are:

```sh
npm --prefix shell/web run typecheck
npm --prefix shell/web run test:interaction
npm --prefix shell/web run build
```

These checks are R&D evidence only. They do not qualify browser behavior,
production packaging, or a release candidate.

The repository regression workflow runs Shell typechecking and the complete
interaction suite in a separate job using the committed npm lock, Node 24.16.0
and npm 11.13.0. This job does not build or publish a Shell artifact and runs
independently of the Python regression lanes.

## Packaging boundary

`npm run build` produces content-hashed assets from the exact lockfile. The
Shell remains a separately pinned artifact and is never copied into Core. Core
owns command authority and the API; the loopback Shell server owns only static
assets and the narrow same-origin proxy.
