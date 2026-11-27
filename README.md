# branespace.ai

<img src="shell/web/public/branespace-logo.png" alt="branespace.ai logo" width="480" />

**Your personal AI operating space for agentic, multimodal human-machine collaboration.**

> **Modular Intelligence. Unified Experience.**

branespace is a local-first, plugin-native AI operating space designed so
models, agents, memory systems, compute resources, software, devices, and
interfaces can participate through explicit contracts in one persistent
semantic world.

Instead of treating a conversation, a model call, a file, an agent run, and a
computer as unrelated features, branespace represents meaningful things as
**branes**: durable objects with identity, provenance, relations, lifecycle,
and policy. The architecture is intended to let replaceable participants change
while durable identity, history, relations, provenance, and artifacts remain
part of the user’s space.

The implementation follows one rule above all:

> **Small kernel. Durable events. Branes everywhere. Capabilities before
> actions. Plugins before features.**

The kernel owns stable primitives and safety boundaries. Concrete intelligence,
memory strategies, model providers, tools, channels, computer resources, and
future device interfaces belong in plugins. Read the [vision and
philosophy](docs/vision/VISION.md) for the fuller reasoning behind that direction.

## Project status

The first production-engineering milestone is complete, covering a deliberately
narrow end-to-end local stack: durable state, plugin contracts, permissions,
model and Memory bindings, synchronous sequential agent runs, Core-owned
durable Agentic sessions, trusted-host computer use, restart inspection, and
stopped-node recovery.

This repository is still an **early source preview**, not a generally supported
public release. The historical private pretag candidate is superseded; its
qualification does not cover today's source. See the current
[release status](docs/release/README.md).

- personal Core and Web Shell access remains loopback-local by default;
- SQLite is bundled and default; PostgreSQL, Oracle, MySQL and SQL Server have
  Core adapters with separate driver, native-platform and deployment requirements;
- the bounded managed profile provides authenticated service access to private
  conversations, model runs, exact-version attachments and queues; clients do
  not receive privileged database access;
- plugins and workers run as the current operating-system user with
  `containment=none`;
- interrupted runs can be inspected after restart, but are not resumed or
  automatically retried; and
- native Linux desktop and Windows product readiness, hostile plugins,
  general-purpose sandboxing and broad enterprise production support are not
  established by the current R&D evidence.

Implemented adapters and managed access do not constitute release qualification.
The unified-storage R&D branch now keeps canonical text-message relevance state
and vectors in selected Core storage, including a bounded Oracle native-index
workflow. Canonical record text facets now use the same selected database through
indexing and retrieval. The whole-instance correction is unfinished: Memory,
remaining relevance facets and structured-data ownership and normalization gaps
still need work. The [storage ownership audit](docs/design/storage/ownership-audit.md)
and [current text-vector checkpoint](docs/design/storage/message-vector-storage-rd.md)
record the scope and remaining work. The [Memory runtime checkpoint](docs/design/storage/memory-corpus-storage-rd.md)
now connects retention, generation reads and recall to selected storage through
existing runtime and profile permissions. Mounted-runtime checks pass on SQLite;
plugin workflows pass on four real database engines. All five adapters implement
corpus persistence. Memory management and logical forgetting now use that same
store. Job-bound rebuilding, shadow vectors, checkpoints and promotion now use
selected storage too, with actual-plugin checks on four engines. Current-version
Memory snapshot/archive replacement has focused evidence on SQLite, PostgreSQL,
Oracle and MySQL, including unfinished rebuilds and tombstones. Actual Memory
installation/activation, retention, remount/recall and forgetting now pass on
those four engines without creating a private database. The Memory plugin no
longer contains private SQL or migrations; its current tests use typed storage
interfaces and the selected-database Core workflows. Native Memory ANN,
SQL Server execution/recovery, remaining legacy Core storage facets and the full
installed workflow remain unfinished.
Physical artifact files intentionally remain outside relational storage.
Read the [storage coverage](docs/design/platforms/core-storage-coverage.md) and
[cross-platform readiness](docs/design/platforms/cross-platform-readiness.md)
for their actual evidence limits. There is no public support SLA. See the
[security policy](.github/SECURITY.md) for private reporting and trust boundaries.

## What works today

From a Core checkout, and with compatible plugin catalogs where required, you
can:

- initialize and diagnose a private local Branespace home;
- persist events, branes, typed relations, objects, settings, Jobs, Runs, and
  Moves in the local substrate;
- discover plugin source manifests and manage durable plugin lifecycle state;
- import, create, and edit plugin-packaged skills, available across Agent
  Profiles with explicit `$name` / `/name` invocation and progressive loading;
- explicitly probe, trust, enable, and browse official or custom plugin-registry
  sources without granting them package-install authority;
- inspect capabilities, bindings, permissions, connections, and runtime state;
- open System → Notification Center for a persistent local inbox and paginated
  ongoing work, including owner-reported indexing progress; explicitly mark
  notices read or dismiss them without approving or retrying their operations;
- create and inspect local conversation graphs and model-aware context preparation;
- submit, reopen, rename, archive, cancel, and inspect durable Agentic sessions
  from the CLI or the disposable Web Shell projection;
- run model, Memory, computer, and sequential-agent paths when their exact
  providers and authorities are configured;
- create **Basic Inference** or **Agent** profiles in Settings → Profiles;
  edit any current Agent to add MCP connections and tools while preserving its
  identity, history, other selections, and Agent default. The current engine
  plans and decomposes tasks within one worker; it does not spawn child agents;
- select a shared context-compaction provider for Basic Inference, Agent and router
  Profiles; see the [R&D implementation and verification](docs/design/agents/context-compaction.md);
- develop installed workspace apps with human-directed physical-file Open/Save/
  Export, verified packaged resources and optional browser workers through the
  [v5 app API](docs/development/plugin-workspace-and-local-registry.md#developing-workspace-apps-with-physical-files);
- retrieve related messages across the whole active conversation and adjust
  particle priority with durable contextual feedback; see
  [message relevance and feedback](docs/development/message-relevance-and-feedback.md);
- manage named Memory collections in System → Settings → Profiles, preserve
  compatible embeddings across provider updates, and rebuild with a saved local
  or cloud embedding connection after explicit approval;
- save inference and embedding targets independently, including cloud
  inference with local, self-hosted, or organization-plugin embeddings;
- operate the authenticated local HTTP surface and its Web Shell integration
  contract; and
- create and verify selected-database backups, and explicitly recover the same
  stopped personal instance with its physical files.

The top-level `plugins/` catalog contains inert Core contract stewards and the
source-only remote-tool catalog caller admitted by ADR-159.
Concrete first-party providers live in independently versioned repositories;
conformance-only providers live under `tests/fixtures/plugin_catalog`. A
manifest in any source catalog is not proof that a provider is installed,
activated, trusted, configured, or production-qualified.

## Quick start

Core requires Python 3.14; this repository pins Python 3.14.5. Until a public
package is published, start from a source checkout:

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

New personal instances use bundled SQLite by default and create a local identity
without a braneID account. The current R&D storage profile admits the exact Core
artifact used at initialization. After changing Core code or installing an updated
artifact, stop Core, its Web Shell supervisor and other commands using that home,
then run:

```sh
branespace storage-maintain --home "$BRANESPACE_DEMO_HOME"
```

This explicitly admits the new artifact and applies its checksummed forward
migrations while preserving the store, local principal and existing data. If
interrupted, retain those exact artifact bytes and rerun the command; reinstalling
older bytes does not roll back schema changes. Managed namespaces require their
separate drain and maintenance authority and are refused by this personal command.
The pre-release SQL baseline cutover on 2026-10-25 supports fresh stores only.
Development databases and backups created with the retired migration history are
incompatible with this baseline. Keep their matching source checkout to inspect
them; reset or replace a development home and its dedicated database only when
explicitly chosen. Setup and maintenance never rewrite old migration receipts.
Future schema changes append checksummed migrations to this immutable baseline.

This fresh-instance R&D path does not adopt earlier unbound development databases.
An independent Core can also select PostgreSQL through the CLI. Install the
`postgres` extra, provision a dedicated namespace destination with separate
operator/runtime credentials and verified TLS, and supply the private non-secret
[destination file](docs/design/platforms/managed-core-storage-rd.md):

```sh
branespace init --home "$BRANESPACE_DEMO_HOME" \
  --storage-engine postgresql --destination /private/path/core-destination.json
branespace doctor --home "$BRANESPACE_DEMO_HOME"
```

Use a fresh home for this selection. Credential values remain in the referenced
vault; ordinary startup needs only the runtime credential. Subsequent `init`,
`dev`, `serve` and `storage-maintain` retain the selected provider. Independent
PostgreSQL is also available as a Personal Core choice in native database setup.
The form accepts separate runtime and migration passwords, saves them in the OS
vault, and records only owned references. Review the exact TLS destination before
creation; interrupted attempts offer explicit reconciliation without repeating an
uncertain password write. Continue opens normal Core with fresh Shell authority.
Model/foundation onboarding uses the ordinary Core interfaces. This is focused
R&D support, not release or enterprise qualification.

Oracle is available in native database setup for personal Core and the bounded
managed model service. Install the `oracle` extra, then provision a dedicated
schema owner, a separate runtime account and verified TCPS as described in the
[Oracle setup instructions](docs/design/platforms/managed-core-storage-rd.md#oracle-destination).
Personal CLI initialization accepts `--storage-engine oracle` with that adapter's
destination file. SQLite remains the default; personal Oracle requires no braneID
account. The [native evidence](docs/design/platforms/core-storage-coverage.md#oracle-implementation-batch-in-progress--2026-10-11)
covers Oracle 23 with python-oracledb 26.0.1 in R&D, not production qualification.

MySQL and SQL Server are also available for these two Core profiles. Install the
`mysql` or `sqlserver` extra and provision the adapter's restricted runtime and
separate migration accounts. The current native profiles target **MySQL 8.4** and
**SQL Server 2025**; SQL Server additionally requires registered **Microsoft ODBC
Driver 18.1 or later** and its native driver manager. SQL Server requires a
dedicated Core database with a separate database-owner maintenance login; ID uses
a different database. See the
[MySQL destination](docs/design/platforms/managed-core-storage-rd.md#mysql-destination)
and [SQL Server destination](docs/design/platforms/managed-core-storage-rd.md#sql-server-destination)
instructions for TLS, database privileges and CLI coordinates. These are focused
R&D implementations; the [adapter evidence](docs/design/platforms/core-storage-coverage.md#mysql-and-sql-server-implementation-batch--2026-10-12)
does not qualify every deployment or the complete managed/ID product.

Personal Core can also select an explicitly admitted, separately packaged adapter
through `storage-provider inspect`, `storage-provider admit` and
`init --storage-provider`. The [storage package R&D guide](docs/design/platforms/core-storage-packages-rd.md)
describes exact artifact review, host compatibility, destination input and forward
replacement. Admission is separate from ordinary feature-plugin activation.
An admitted adapter that declares native setup fields also appears in database
setup. After admission, launch `serve --shell-url` with `--storage-setup` (or use
`shell launch --storage-setup`), review the exact adapter, and choose Create.
The form keeps credential values in the OS vault. Packages without setup field
declarations remain available through the CLI.

Teammates join a designated managed service instead of independently initializing
its namespace. A separate
[managed model-only R&D profile](docs/design/platforms/managed-core-storage-rd.md)
provides explicit PostgreSQL or Oracle service initialization and drained maintenance.
The [PostgreSQL managed restore rehearsal](docs/design/platforms/managed-core-restore-rd.md)
adds explicit captain backups and same-deployment restoration with a new history,
preserved deletion exclusions and renewed authority. It requires the exact native
PostgreSQL tool profile and independent admission custody; missing-tail disaster
recovery and production backup qualification remain unsupported.

### Inspect the plugin catalog

```sh
branespace plugins list \
  --home "$BRANESPACE_DEMO_HOME" \
  --plugin-source-root plugins
```

This combines inert source discovery with durable lifecycle inspection. It
does not import plugin runtime modules or activate anything.

### Pair an iMessage channel (R&D)

The independent `channel.imessage` plugin connects an explicitly paired chat to
a saved function-tool Agent Profile, with one-use phone approvals and canonical
conversation replies. Guided local setup lives in **System → Modules → iMessage**;
Core owns listening independently of that window. Advanced foreground hosting
remains available through `branespace channels`.
Follow the [setup guide](docs/design/channels/imessage-integration.md) for the
separate transport, Profile and disclosure permissions. The installed-plugin
rehearsal uses a simulated native helper; real Mac/iPhone interoperability has
not yet been verified.

### Configure a plugin registry source

Registry recommendations are local metadata: listing them does not contact the
official service or create durable state. Probe a source explicitly, inspect
the presented identity digest and key fingerprints, then add it with those
exact confirmed values:

```sh
branespace plugin-registries list --home "$BRANESPACE_DEMO_HOME"
branespace plugin-registries probe \
  --base-url https://registry.branespace.ai
```

Run `branespace plugin-registries add --help` for the confirmation fields, and
`plugin-registries catalog` to browse an enabled source. Package installation
requires a separate signing-root confirmation; browsing consent never grants
code acquisition authority. With the current development Core (`registry` or
`server` extra), use the source's current ID and revision:

```sh
branespace plugin-registries acquisition-probe SOURCE_ID --expected-revision SOURCE_REVISION
branespace plugin-registries trust SOURCE_ID --expected-revision SOURCE_REVISION --expected-root-sha256 CONFIRMED_ROOT_SHA256
branespace plugin-registries inspect SOURCE_ID
branespace plugin-registries install SOURCE_ID PLUGIN_ID --version PLUGIN_VERSION --expected-revision NEW_SOURCE_REVISION
```

Use the same `--home` on each home-scoped command when selecting a non-default
home. Core verifies TUF metadata, exact package contents and host compatibility,
then installs the inert source through the existing lifecycle using the selected
database. Installation does not enable, activate, configure or grant permissions.
The Shell exposes these actions in **System → Registries**. Package acquisition
requires HTTPS; loopback HTTP is limited to explicit disposable test composition.
After an uncertain result, inspect the source revision and use
`reconcile-install` for the exact release to reconcile an existing receipt
without downloading again. This is staging R&D, not release qualification.

### Plan or apply first-run onboarding from the CLI

The first-run provider selection supports OpenAI, Anthropic, Google Gemini,
Ollama, vLLM, AWS Bedrock, Azure OpenAI, Google Cloud Vertex AI and Cloudflare Workers
AI when their plugin sources are supplied. The form follows each plugin's declared
connection settings and credentials. Azure uses an exact deployment name; Vertex
uses an exact publisher model ID. Use manual model entry when a provider does not
list the intended model. Other provider plugins can be installed from the Plugin
Registry after onboarding. Embeddings can use OpenAI, Gemini, local Ollama or
a configured vLLM embedding deployment.

vLLM connects to an existing server on the computer running Core, normally
`http://127.0.0.1:8000`. Optional key authentication keeps the key in the secret
vault. Serve a compatible chat or vision model, then fetch its exact model ID.
Embedding deployments need their exact model, dimensions and deployment revision
configured because the model catalogue does not report vector-space identity.
Their server URL and optional key are separate from inference; the default
embedding URL is `http://127.0.0.1:8001`.
The adapter does not install vLLM or download models. See the
[vLLM serving documentation](https://docs.vllm.ai/en/latest/serving/openai_compatible_server/).

Image understanding is available through compatible models in these providers.
OpenAI, Gemini, Azure, Bedrock, Vertex and Cloudflare also expose a separate
Image generation role in Profiles. Select an exact model and complete its
explicit compatibility check; provider-specific protocols and account access
still apply. Anthropic, local vLLM and the integrated Ollama API provide image understanding
without a native image-generation role. See the
[provider implementation notes](docs/design/agents/provider-onboarding.md)
for supported image paths and development verification.

Web onboarding offers a separate reviewed Ollama setup workflow. It identifies
the computer running Core, verifies an official runtime download when needed,
and acquires the chosen local inference and embedding models only after explicit
approval. Refresh reads the saved operation; it never retries an installation.
Cancellation does not undo files or model downloads. Inspect an interrupted
operation before requesting a fresh review. Runtime setup remains separate from
ordinary provider permissions and from the CLI onboarding apply command below.

CLI and Web onboarding are consumers of the same transport-neutral application
service. Compile a plan without changing local state:

```sh
branespace onboarding plan \
  --inference-provider ollama \
  --inference-model qwen3:8b \
  --embedding-provider ollama \
  --embedding-model pplx-embed-context-v1-4B
```

Apply it only after the required plugin repositories are present in the exact
source roots supplied to the command:

```sh
branespace onboarding apply \
  --home "$BRANESPACE_DEMO_HOME" \
  --plugin-source-root plugins \
  --plugin-source-root /absolute/path/to/branespace_plugins \
  --plugin-source-root /absolute/path/to/branespace_plugins/agentic_computer_resource_local/plugins \
  --inference-provider ollama \
  --inference-model qwen3:8b \
  --embedding-provider ollama \
  --embedding-model pplx-embed-context-v1-4B
```

Cloud-provider secret values are accepted only through the bounded
`--secrets-json-stdin` input, never as command arguments. The apply command
reports completed steps, stops on an uncertain outcome, and must not be blindly
replayed; inspect `branespace onboarding status` first.

### Use a local development registry

The public Web repository's Registry app runs its Cloudflare Worker bindings
against Wrangler's persistent local D1/R2-compatible state. Start that app at
`http://127.0.0.1:5179`, then opt one Branespace process into the loopback
recommendation:

```sh
export BRANESPACE_DEVELOPMENT_MODE=1
export BRANESPACE_DEVELOPMENT_REGISTRY_URL=http://127.0.0.1:5179

branespace plugin-registries list --home "$BRANESPACE_DEMO_HOME"
branespace plugin-registries probe \
  --base-url http://127.0.0.1:5179 \
  --allow-insecure-http
```

The environment changes only the uncontacted recommendation; it does not trust,
persist, or contact the source. The developer must still confirm the presented
identity and add it explicitly. Core does not scan sibling repositories, so
local lifecycle and onboarding commands still need explicit source roots.
Production keeps the official HTTPS recommendation in source; CI does not
rewrite it.

Port `5179` is only the Registry website and metadata service. For the browser
UI, also run Core on `8774` and the development Web Shell on `5173`, then
open the one-time trusted launch URL printed by Core. The exact three-process
commands and the optional local docs process are documented in
[Plugin workspace and local Registry development](docs/development/plugin-workspace-and-local-registry.md).
That fixed-origin Vite topology uses durable v2 browser pairing. After the
initial trusted launch, the paired browser can reopen the root bookmark and
recover across Core restarts. The `serve --shell-url` launcher owns controlled
Core replacement after plugin changes while retaining its listener and browser
binding. Vite and the Registry remain separately started processes.
On a new, empty home, this explicit native launch opens database setup before
Core starts. Review the default local SQLite selection, choose Create, then
Continue to Branespace; no ID account is required. In this separate Vite topology,
follow the new trusted Shell launch URL printed by Core after Continue. Running
`init` first remains the headless way to select SQLite. To reopen an interrupted setup or inspect
storage maintenance, stop the existing launcher and add `--storage-setup` to
`serve --shell-url` (or to an installed `shell launch`). A bookmark cannot grant
setup authority. With the corresponding `postgres`, `oracle`, `mysql` or `sqlserver`
extra installed, setup also offers personal remote Core and the bounded managed
model-service profile. SQL Server additionally requires Microsoft ODBC Driver 18
on the computer running Core. When that prerequisite is unavailable, its setup
choices remain visible but disabled, with the missing requirement shown.
Personal remote Core needs its own Core namespace and database connectivity; it
requires no braneID registration. Managed teammates join their administrator's
Core service rather than initializing that shared namespace themselves.
The Registry uses a strict port: if a second launch reports that `5179` is
already in use, verify and reuse the expected healthy Registry instead of
moving it to an arbitrary port.
The root Shell path is the product and includes user-facing System management
for registries, plugins, settings, and profiles. The separate `/developer/`
application path is reserved for Core diagnostics and does not duplicate the
product's System manager.

### Import a local artifact

Import one exact regular file into the local content-addressed object store and
canonical artifact graph without sending it to a model provider:

```sh
branespace artifacts import /absolute/path/to/document.pdf \
  --home "$BRANESPACE_DEMO_HOME" \
  --plugin-source-root plugins
```

The product Shell exposes the same bounded local operation for browser-selected
files and images. The initially shipped model-only Agent profile remains
text-only and cannot consume these artifacts; the Shell blocks that
composition instead of inlining bytes, leaking a host path, or implying model
egress that has not been authorized.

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
current support and security envelope. With the separate Vite Shell, add
`--shell-url http://127.0.0.1:5173/`. This launch supervises Core so successful
plugin lifecycle changes can apply through a controlled replacement and browser
reconnection on the same ports. Vite remains separately owned; plain `serve`
without a Shell URL does not supervise runtime replacement.

### Back up and recover a personal instance

The R&D backup commands use the instance's selected database adapter for SQLite,
PostgreSQL, Oracle, MySQL or SQL Server. Referenced physical files are streamed
into a separate ZIP64 archive. Windows SQLite backup/recovery has focused native
coverage; full installed-service and database-engine qualification remain pending.

`backup create` pauses an idle registered background instance, captures its
selected database and files, then restarts it at the same origin. Active work
postpones backup. A previously stopped instance stays stopped. The native macOS
app also provides **Back up…** for registered instances. Its first backup creates
private recovery custody beside the service registration; an existing recovery
directory is preserved. A failed restart is reported separately from a completed
backup.

For an unregistered development instance, stop its processes first and supply
`--admission-directory` on its first backup. Choose a new private directory outside
both the instance home and backup. Keep that directory for future backups and
restoration; it holds independent recovery admission and is not part of the backup
itself. Use durable private locations for real data; these example paths are
disposable:

```sh
branespace backup create \
  --home "$BRANESPACE_DEMO_HOME" \
  --destination "$HOME/branespace-demo-snapshot" \
  --admission-directory "$HOME/branespace-demo-recovery"

branespace backup verify \
  --home "$BRANESPACE_DEMO_HOME" \
  --snapshot "$HOME/branespace-demo-snapshot"
```

Later backups omit `--admission-directory` and use a new `--destination`. Verification
and explicit restoration still require a stopped instance. The
selected adapter needs its configured maintenance authority and native utilities;
use `--native-tool-directory` when those utilities are outside its normal lookup.
The manifest binds the database, physical files and required non-secret boot
configuration. Separate plugin-owned external databases, secret vaults and the
recovery directory require their own custody. This does not import old split-store
snapshots or clone an instance into a new home.

Recovery targets the same selected database and instance. Preparing it captures a
safety backup of the current state and closes startup admission without replacing
data. Inspect the returned attempt and all review pages before applying it:

```sh
branespace backup restore prepare \
  --home "$BRANESPACE_DEMO_HOME" \
  --snapshot "$HOME/branespace-demo-snapshot" \
  --safety-directory "$HOME/branespace-demo-before-restore"

branespace backup restore inspect \
  --home "$BRANESPACE_DEMO_HOME" --intent '<restore-id>'

branespace backup restore apply \
  --home "$BRANESPACE_DEMO_HOME" --intent '<restore-id>' \
  --review-digest '<review-digest>'
```

`inspect` without `--intent` lists saved attempts. Follow `next_offset` using
`--offset` to read further review pages. The digest acknowledges the complete
review; it does not declare earlier external effects undone or authorize replay.
Successful restoration preserves known permanent deletions and creates a new
history. Old work stays historical, and the browser needs fresh native pairing.
If replacement was entered but its result was not confirmed, use
`branespace backup restore reconcile --home "$BRANESPACE_DEMO_HOME" --intent '<restore-id>'`.
This observes the saved attempt without repeating database replacement. An
unconfirmed replacement keeps startup closed for recovery.

Managed deployments retain the separate
[captain backup and restore workflow](docs/design/platforms/managed-core-restore-rd.md).
These commands have focused disposable R&D evidence; they are not a qualified
disaster-recovery service or a route for changing the selected database provider.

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
       └──── selected Core storage + content-addressed objects ┘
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
python -m pip install -e ".[dev]" --group plugin-tests
```

Integration tests that start a standard agent load the starter plugins from
the sibling `branespace_plugins` checkout. Set `BRANESPACE_TEST_ENGINE_ROOT`
if that checkout lives elsewhere. The `plugin-tests` group installs the native
Python dependencies used by Local Vector Relevance.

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
python tools/repository/architecture_guard.py --check
python tools/repository/test_tiers.py run --help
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

### Local notifications

The Notification Center stores immutable plain-text notices in `notifications`,
local-operator read/dismiss state in `notification_attention`, and a checked
projection marker in `notification_projection`. These are projections of
canonical notification events and branes, not a competing event or task store.
The inbox is shared by this installation's authorized browser profiles.

An activated plugin with an exact runtime artifact revision can publish from
its admitted app-lifecycle hook using
`context.publish_notification(source_key="ready.v1", title="Ready", body="Local setup completed.")`.
The host supplies plugin and release provenance. Titles are limited to 160
characters, bodies to 2,000, and source keys to 128; each callback permits at
most 16 publication attempts. Use a stable key for the same immutable fact;
changed content requires a new key. Handle unavailable publication separately
from the operation's outcome. The publisher expires with the hook, including
timeout or cancellation, and cannot be retained for later background work.

Successful Agent replies appear in their conversations. The inbox and opt-in
desktop alerts report failed, cancelled, and uncertain turns. Routine index
updates are also quiet. Core delivers notices after the owner commits, so a
crash can interrupt delivery after the operation has finished. Arbitrary scheduled
jobs and messaging receivers do not yet have an admitted background publisher.
Model and Memory invocation contexts deliberately expose none. Never copy
secrets, prompts, private provider content, or raw errors into a notice.
Ongoing work reads existing owners independently of notification delivery;
provider-private progress remains indeterminate where no public count exists.

## Scheduled tasks

Open **Scheduled** from the workspace view menu to create a task, choose a saved
Profile, and set a once, hourly, daily, weekly or monthly time. The local
scheduler is a first-party plugin included during onboarding; other providers
can implement the same `schedule.next.v1` contract. Existing instances can
install and activate **Local Scheduler** through plugin management.

**System → Modules → Local Scheduler** configures the conversation default.
New tasks use a new conversation for each run; choose **Continue this task’s
conversation** to retain one conversation per task. Advanced task settings can
override the default. Tasks support editing, pause/resume, deletion, recent run
history and opening each run’s conversation. Deleting a task keeps its conversations.

Core must be running. Missed times are skipped after shutdown or sleep;
overlapping occurrences and occurrences beyond the four-run concurrency limit
are skipped. Failed, cancelled or uncertain runs pause the task for review.
Profiles and per-action permissions are checked when each occurrence runs;
creating a schedule does not approve its future tool operations. Profiles are
captured by revision; edit the task to explicitly select an updated Profile.

## Security and privacy

Local-first is the default, not an absolute security claim.

- New personal homes use SQLite and a local object store without braneID.
  Choosing a remote Core database or joining a managed service is explicit;
  a shared database does not grant access to another person's resources.
- Secrets are not settings. Settings and connection records contain secret
  references; supported vault backends hold the values.
- Personal Core binds to loopback. The separate managed service uses native TLS,
  configured identity, enrolled origins and private resource checks. It exposes
  only the bounded managed profile, not every local route or feature, and is not
  a generally qualified enterprise release.
- Inference and embedding selection are independent egress decisions. Cloud
  providers receive the request data sent to them; locally hosted providers
  can keep either path local.
- Registry discovery and catalog browsing are explicit network-egress
  decisions. Core validates and proxies the selected endpoint; the browser
  does not contact registry origins directly, and registry credentials are not
  accepted by this anonymous-browsing milestone.
- Trusted-host computer execution can act with the current user's authority.
  Approval and capability mediation are not an operating-system sandbox.
- Do not install unreviewed or hostile plugins. Use a dedicated OS account or
  machine when stronger separation from other local data is required.

Report suspected vulnerabilities through the private process in the
[security policy](.github/SECURITY.md). Never include credentials, private
Memory content, raw computer output, or live handoff tokens in reports.

## Documentation

- [Vision and philosophy](docs/vision/VISION.md) — why branespace exists and what its
  architecture is trying to preserve.
- [Architecture Decision Register](docs/adr/README.md) — current durable
  decisions and their authority model.
- [AI-agent instructions](AGENTS.md) — tactical repository and R&D rules for
  Codex and other coding agents.
- [Security policy](.github/SECURITY.md) — trust model, reporting, and security
  non-claims.
- [Plugin-authored construction operators](docs/development/plugin-construction-operators.md)
  — the SDK and trusted local CLI for construction history / Linear Operators
  Stack participation.
- [Agent tools, MCP, and OAuth](docs/development/agent-tools-and-mcp.md)
  — source-development setup, remembered approvals, finite read allowances,
  CLI commands, and recovery behavior.
- [Skills as plugins](docs/development/skills.md) — import, authoring,
  invocation, resource limits, and Run revision provenance.
- [Native statistics](docs/development/native-statistics.md) — optional provider
  reporting, daily token usage, and database-independent Core boundaries.
- [Release operations](docs/release/README.md) — installation, verification,
  recovery, and versioned operator contracts.
- [Personal desktop lifecycle](docs/design/platforms/personal-desktop-lifecycle.md)
  — macOS/Linux login-service commands, macOS app packaging and current R&D evidence limits.
- [Web Shell development](shell/web/README.md) — the separate local frontend
  development loop.
- [Web Shell UX conventions](shell/web/src/brane_uikit/docs/web-shell-ux.md) —
  shared UIKit patterns, product copy, interaction rules, and scoped exceptions.

## License

Unless otherwise noted, this repository is licensed under the **GNU Affero
General Public License, version 3 only** (`AGPL-3.0-only`). See
[`LICENSE`](LICENSE) and [`LICENSING.md`](LICENSING.md).

The AGPL keeps the main Branespace system open, including covered modified
versions offered to users over a network. The project may publish genuinely
standalone SDK, protocol, schema, and client packages under the Apache License
2.0 when those package boundaries are declared explicitly.

No blanket proprietary-plugin exception is currently granted. Official
first-party in-process plugins use `AGPL-3.0-only`; the licensing of independent
third-party plugins depends on their own license and technical integration
boundary.

Separate commercial licenses may be available from the copyright holder for
organizations that need proprietary distribution or embedding terms. Contact
`licensing@branespace.ai`.

The Branespace name and logos are not licensed for misleading or unofficial
branding. A separate trademark policy will govern use of the project marks.

## Contributing

Public contributions are welcome after the project publishes its contributor
agreement and contribution policy. Until then, please open issues and design
discussions rather than submitting non-trivial code intended for merge. This
preserves clear copyright provenance and the project's ability to maintain both
the public AGPL release and separate commercial licensing.
