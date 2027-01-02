# ADR-018: Supervised Runtime Generations, Onboarding Expansion, and Desktop Package Custody

Date: 2026-12-09

## Status

Accepted

Consolidates outer-supervisor child runtime generation rollover (`exit 75 / 76 / 77 / 78`),
post-drain exclusive storage maintenance handover, host-controlled closed onboarding runtime
expansion and deterministic starter Saved Profiles, and cross-OS desktop installer, code-signing,
execution-lease, and per-user login service custody across macOS, Windows, and Linux.
Cross-references refer to the consolidated `ADR-001` through `ADR-020` decision corpus.

## Context

Personal desktop nodes must activate new plugins, prepare native domain-record tables (`ADR-008`),
complete first-run provider/agent setup (`ADR-009`, `ADR-011`, `ADR-013`, `ADR-015`), and apply
signed OS application updates without dropping stable loopback Shell listeners (`ADR-017`),
corrupting shared database connections (`ADR-001`), allowing untrusted request payloads to import
arbitrary Python, or running background user workspaces as root or privileged Windows Services.

## Decision

### 1. Outer Supervisor Topology and Controlled Generation Rollover (`exit 75 / 76 / 77 / 78`)

- **Outer supervisor vs. isolated child processes:** Installed `WebShellSession` holds the per-home
  runtime lock, shared Core storage runtime custody (`personal_storage_runtime`), `0o600` POSIX
  control socket / current-user DACL Windows named pipe, private ephemeral Core listener, and stable
  Shell listener (`SO_EXCLUSIVEADDRUSE` on Windows; `ADR-017`), supervising two clean-exec child
  processes via `--listen-fd`: `Core` (`--core-child`) and stdlib-only `Shell` (`server.py` over
  `MaterializedWebShell`; fixed-origin `branespace serve --shell-url` supervises `Core` only and
  stops after `1` failed attempt, while standalone unsupervised runs return `runtime_reconciliation
  = "manual_development_restart"` and HTTP `503 runtime.restart_unavailable`).
- **`generation_id`, `supervisor_lifetime_id`, and private latch exit codes:** Mounted Core
  `generation_id` rotates on every Core child replacement. `supervisor_lifetime_id` persists across
  automatic plugin rollovers (`exit 75`), POSIX native record-schema preparation handoffs (`exit
  78`), and crash recoveries, rotating **only** on confirmed operator restart (`POST
  /api/v1/shell/runtime/restart` enforcing `expected_generation_id` -> `exit 76`, reconciled across
  browser tabs via `ADR-017`'s IndexedDB `managed-runtime-hold` single-flight state machine) or a
  new outer supervisor launch (`exit 77` settles supervised application updates). Confirmed
  rollovers (`exit 75` / `76`) exempt their first replacement launch from the `3`-in-`60s` crash
  budget (`exempt_first_attempt_from_budget = true`), whereas failed shutdown aborts rollover. Any
  exit without an armed `SupervisedRuntimeRolloverLatch`, or any failed readiness probe (`60s` on
  initial Core launch; `30s` on Shell and restarted Core children), consumes the `3`-in-`60s`
  budget before the non-authorizing desktop login runner (which never opens browsers, pairs,
  initializes storage, or resumes effects) latches `state.json` `"state" = "needs_attention"` and
  exits `0` (stopping OS service crash loops with zero silent ledger or migration rollback).
- **Pre-lifecycle activity fence and post-response drain:** `PluginLifecycleAdmission` rejects
  plugin lifecycle and onboarding mutations with HTTP `422` (`plugin.agent_activity` /
  `plugin_agent_activity`) whenever in-process agent operations, nonterminal
  `conversation_agent_turns` (`ADR-010`), or pending `routing_attempts` (`ADR-020`) exist.
  `RuntimeRolloverAfterResponseMiddleware` arms rollover strictly after sending the HTTP response,
  triggering `begin_request_drain` (`30s` HTTP drain, `210s` Core shutdown budget) to fence new
  intake and deterministically settle scheduler, relevance, channels, OAuth, sequential challenges,
  and `5s`-graced computer execution gates before closing storage.

### 2. Exclusive Storage Maintenance Handover (`ADR-001` §6, `ADR-006`, `ADR-008` Parity)

- **Plugin native record-schema preparation (`exit 78`, POSIX-only in `0.1.0`):** When POSIX HTTP
  activation requires native DDL (`activation_record_schema_preparation_required`), Core records
  `branespace.plugin_record_preparation_intent.v2`, returns HTTP `202` (`monitor_token`), and exits
  `78` (`--record-preparation-fd`). After children exit, the supervisor writes
  `<app_home>/runs/plugin-record-preparation.json` (`branespace.native_record_preparation.v1`),
  serves `PreparationMonitor` (`POST /api/v1/plugins/record-preparation/{status,stop,resume,claim}`;
  HTTP `502` on all other Core routes), converts its retained lock via
  `maintenance_after_settlement()`, revalidates storage history and release digests, runs
  `prepare_record_schema_under_maintenance` + `activate_plugin` once, and spawns replacement
  children (holding `PreparationMonitor` fail-closed across crashes or supervisor restarts with
  **zero auto-resume** [`attempt = not recovered`] until explicit operator action).
- **Advisory update inspection vs. native updater execution authority (`exit 77`):** Advisory update
  checks (`branespace.application_updates.v1`, `HTTPS`-only, `follow_redirects = false`,
  `trust_env = false`, zero telemetry; promising neither cryptographic freshness nor rollback
  prevention) compute a bare 64-hex `proposal_digest` over `{configuration, candidate}`, while
  native CLI `direct_update.py` separately inspects remembered current-user workspaces into a bare
  64-hex `expected_update` digest over `{application, consumers}` (exiting `1` with
  `update_selection_changed` on any drift; **zero `local.http` browser routes or HTTP `409`
  endpoints exist for desktop application updates**, distinct from plugin `update-setup`).
  **Exclusive maintenance authority** to execute forward Core migrations
  (`admit_selected_core_update`; `ADR-001` §6) belongs solely to the verified native updater after
  settling running instances (`InstanceUpdateGroup` -> `exit 77`) and capturing mandatory
  pre-migration backups (`database_backup_required`), restarting only workspaces where
  `was_running = true` (Open/Start never clears an update attention hold, and restored binaries
  never imply database rollback).

### 3. Host-Controlled Onboarding Runtime Expansion and Starter Profiles (Zero Restart)

- **Distribution and change:** Desktop binds one host policy to the approved Core wheel and
  `RECORD`. Standalone CLI and development require a trusted installation or reviewed checkout.
  All read it once per generation and refuse expansion if unavailable. Bundled, local and offline
  baseline releases keep their exact pins. An installed newer first-party provider may qualify
  offline through the existing official Registry signer alone, only with explicit setup approval
  for that manifest and verified runtime bytes in the signed package. Require the host-pinned
  bootstrap root, enabled official source, current-history receipt and exact installed source in
  verified custody (ADR-006). Only the running verified desktop and its exact packaged catalog
  identify a replaceable starter. Changing its installed source through the existing release
  review resets activation and carries no grants. Keep the offline baseline unchanged.
  Recheck before import and reuse. No registry can change membership,
  roles, tiers or preferences. The official signer can approve both distribution and setup,
  so losing control of it affects both. An ordinary publication grants no setup eligibility.
- **Closed expansion set (additive, non-widening):** One verified host policy bounds the eligible
  model providers for a host generation (`ADR-009`), binding each `plugin_id` and `version` to its
  approved manifest contract digest and runtime artifact revision (`ADR-006`). Both mounted and CLI
  onboarding expansion (as well as first-use preflight, warm reuse, and retained mounted onboarding
  participants) verify the approved release before importing its code, including in development,
  independently of the plugin sources being evaluated. A source root (including an explicit
  `--plugin-source-root`) only identifies discovery inputs; an inventory file, plugin declaration,
  installed row, setting, or client request alone never widens eligibility, and policy membership
  confers zero implicit installation, activation, registration, permission, or execution. The policy
  distinguishes bundled `starter` providers from `optional` catalog entries (shown only when
  discovered or installed), while the host retains its fixed non-model set: `5` foundations
  (`ai.branespace.core.agentic_engine`, `ai.branespace.context.compaction`,
  `ai.branespace.scheduler.local`, `ai.branespace.relevance.local_vector`, and
  `ai.branespace.memory.local_vector` restricted to its `3` `observe/recall/revectorize` resolvers
  and verified for settings digest currentness), `1` OS-matched
  `ai.branespace.provider.computer.local_{macos,windows,linux}` (`ADR-015`), `10`
  `ONBOARDING_SOURCE_ONLY_PLUGIN_IDS` contract stewards reconciled to `disabled`, and
  `ai.branespace.core.conversations` kept activation-only. Closed HTTP DTOs (`extra = "forbid"`,
  `strict = true`, bounded `provider_key`, `<= 16` `settings`, and `<= 16` `secret_values` across
  `inference` and `embedding` roles while rejecting plugin IDs, paths, and entrypoints) cannot widen
  `included_plugin_ids`. Onboarding leaves the bundled remote catalog caller outside this set
  and never changes its lifecycle.
- **Additive `0 -> 1` in-process swap and non-authorizing starter presets:** Candidate loading is
  strictly additive (`0 -> 1` per newly activated onboarding plugin, raising
  `OnboardingRuntimeRestartRequired` on any retained digest or contribution drift rather than
  replacing active plugins), verifies zero discovery/activation errors and zero
  `app_lifecycle_hooks`, and atomically swaps `_runtime_inspection`, `_computer_resources`, and
  `_loading_result` under `_generation_lock` **without restarting Core or the outer supervisor**.
  Full setup (`apply_onboarding` / `POST /api/v1/onboarding/apply`, `local.http` or `local.cli`) is
  the default when the installed or bundled local computer plugin supports the user's non-elevated
  or Windows UAC-filtered-administrator session (`offers_standard_windows_setup`), creating or
  updating onboarding-owned (never adopting user-created) non-authorizing `Basic Inference`,
  `Embedding`, and deterministic UUIDv5 `Agent` `v5`
  (`https://branespace.ai/ids/onboarding/standard-sequential-preset/v1/<inference_preset_id>`;
  `ADR-013`, `ADR-015`) presets. On Windows UAC-filtered-administrator logins, `Chat only`
  (`apply_chat_only` / `POST /api/v1/onboarding/apply-chat-only`) is a **separate explicit choice
  and save operation** that activates only conversation/compaction/engine plus the selected
  inference provider and saves a deterministic UUIDv5 `Basic Inference` preset
  (`https://branespace.ai/ids/onboarding/chat-only-preset/v1/<identity>`). Both save operations
  write **zero `permission_grants` or `scoped_permission_grants`** (`ADR-004` human grants remain
  required before execution; selecting Windows PowerShell via `GET/POST
  /api/v1/onboarding/windows-powershell` is **optional** during onboarding and governed by
  `ADR-015`'s Windows shell policy; interrupted `onboarding.ollama.{inspect,setup}` jobs require
  `acknowledge_interrupted = true` [`ADR-009`]).

### 4. Cross-OS Desktop Package, Code-Signing, Lease, and User Login Service Custody

`verify_web_shell_release` and `require_installed_core_matches_wheel` verify `desktop.json`
(`branespace.desktop_app.v1`) -> `shell-compatibility.json` -> `compatibility-lock.json`
(`branespace.desktop_release_inputs.v1`) -> `shell.tar.gz` -> `integration-contract.md` -> every
`branespace/*` file against `core.whl` `.dist-info/RECORD` (`O_NOFOLLOW`, link-count `1`, rejecting
`.pyc`/editable installs) -> `desktop-runtime.json` -> `starter-plugins.json`, pinning TLS CA roots
(`branespace-ca.pem`). The exact desktop catalog contains the onboarding foundations, host policy
`starter` providers and Core's declarative `ai.branespace.core.remote_tool_catalog_caller`
(`ADR-006`, `ADR-014`). The caller requires explicit installation, enablement and activation.
Bundling grants no catalog access and cannot authorize `optional` providers for setup.

Native entrypoints acquire shared execution leases
(`BRANESPACE_APPLICATION_LEASE` `flock(LOCK_SH)` on POSIX;
`BRANESPACE_WINDOWS_APPLICATION_LEASE` `ReOpenFile` without write/delete share on Windows) before
loading Python, and immutable application trees stay strictly disjoint from private user
`BRANESPACE_HOME` (never opened by elevated hooks or deleted on uninstall):

- **macOS (`darwin`):** Developer-ID-signed, Apple-notarized `Branespace.app` (`ai.branespace.desktop`,
  portable CPython `3.14`) distributed via `Branespace.dmg` (`direct` or `homebrew` `stage_only
  true` cask coordinated by non-authorizing `branespace.homebrew_private_handoff.v1` forbidding
  downgrade replay; no `.pkg`), verified via `codesign --verify --deep --strict`, swapped atomically
  via `renamex_np(..., RENAME_SWAP)`, and run at login by user `LaunchAgent`
  (`LimitLoadToSessionType = "Aqua"`, never root `LaunchDaemon`).
- **Windows (`win32`):** Authenticode + `payload.cat` SHA-256 catalog-verified
  `BranespaceInstaller.exe` (`branespace.windows_download.v1` `direct` or external-tree `chocolatey`
  `.nupkg` matching pinned `signer_sha256` fingerprints; no MSI), `Branespace.exe` /
  `BranespaceService.exe` Job-Object C launchers, protected 3-ACE NTFS DACLs (`Administrators` and
  `SYSTEM` Full Control, `Users` Read/Execute, zero reparse/hardlinks/ADS), and non-elevated user
  `WindowsUserTask` (`LogonType = 3`, `RunLevel = 0`, explicit `SYSTEMDRIVE`, never a Windows
  Service). A Windows x64 release may explicitly include standalone and member servers
  with Desktop Experience. The package commits to their exact OS builds separately from
  its client version range. Admission requires native server identity and the desktop
  installation type. Unknown installations, Server Core and domain controllers are excluded.
  Windows client and Server update indexes refer to the same owner-specific bytes and
  full compatibility digest. The client index retains its original profile shape so
  earlier clients can still check for updates. Server uses its own index exclusively.
  Neither index grants installation authority or changes the per-user execution model.
- **Linux (`linux`):** Root-owned `/opt/branespace` (`apt` `.deb` `DPkg::Pre-Install-Pkgs` v3 +
  OpenPGP `Signed-By`; OpenPGP-signed RPMs with the `libdnf5` plugin on DNF5 or the
  `branespace-dnf4-transaction` companion on DNF4, retained after removal until fresh proof of
  zero holds or registrations; GUI `pkexec --branespace-reviewed-update`) or personal
  `~/.local/share/branespace/application` (`renameat2` `RENAME_EXCHANGE`), plus `SystemdUserService`
  (`Linger = "no"`, `UMask = 0077`).

#### Linux repository history

The issuer normally checks the preceding repository reports against independently retained
digests. If all reports for the specified transition are missing, the release owner may
explicitly authorize recovery after independent review. The issuer must stop on a partial set,
an invalid report, conflicting evidence or a failed check. It cannot mix the two paths or switch
automatically.

The issuer verifies the entire selection before accessing the signing key. An independently
pinned approval binds the active release, the exact successor, all affected feeds, the
verification tools, the complete file inventory and an expiry. Check signed indexes, package
signatures where applicable, contents, dependencies and immutable history against trusted
identities. Each recovered feed’s predecessor must match an independently rebuilt application,
pass fresh package inspection and pass the standard desktop check after inspection. Keep the
same inspection and desktop checks for each successor.

A changed selection or missing input stops the transition. Before the first signature for a
feed, the issuer atomically records use of that feed’s authorization in durable state shared
across builders. A consumed authorization cannot be replayed. An uncertain outcome requires
reconciliation before further action.

This review establishes which historical files can be retained. Original admission remains
unknown. Every successor package must pass the usual build, inspection, signing, installation
and publication checks. Keep the new repository reports, their independently recorded digests
and the recovery record separately.

### 5. 5-Engine Custody, Post-Restore Fences, Digests, and Cloud-VM Operator Seam

Zero dedicated SQL tables or new typed `relations` exist for generation rollover, desktop service
files, or update proposals (reusing 5-engine `plugin_lifecycle`, `plugin_record_*` [branes
`kernel.plugin.record_schema_{layout,preparation}`], preset, settings, connection, grant, and `jobs`
projections; `ADR-001`). `kernel.storage.history_transitioned.v1` invalidates pre-restore mounted
generations (`session.history.require_current`) and `RecordPreparationIntent` `storage_history_id`
pins (while `initial_pairing_issued = false` resets strictly on explicit `origin_rebind`;
`ADR-017`). Contract, record, and Windows shell-review digests use `branespace.canonical_json.v1`
`sha256:<64hex>`, whereas `proposal_digest` and `expected_update` digests use bare 64-hex SHA-256,
operational JSON files enforce trailing-`\n` equality, and starter presets use `NAMESPACE_URL`
UUIDv5. In `0.1.0`, `compose_managed_service` (`branespace.managed_service.v1`; `ADR-016`) omits
onboarding expansion, desktop login services, and self-updaters—delegating cloud-VM rollout, TLS,
and drained `open_managed_operator` migrations cleanly to enterprise operator infrastructure.

## Consequences

Plugin activations, native schema preparations, first-run onboarding, and signed macOS/Windows/Linux
application updates execute under explicit quiescence fences, exclusive maintenance handoffs, and
non-elevated user login services without dropping stable Shell origins or widening runtime imports.
