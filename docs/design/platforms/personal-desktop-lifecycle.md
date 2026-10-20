# Personal desktop lifecycle — R&D

The owner approved the installation/lifecycle plan on 2026-10-14. ADR-162 owns
the bounded personal desktop startup amendment; ADR-164 retains child recovery
and settlement, and ADR-174 retains managed-service authority. This document is
an implementation plan, not additional architecture authority.

## Goal and completion checkpoints — 2026-10-15

The owner explicitly set completion of the whole five-part installation and
instance-lifecycle plan as the active goal. Work remains in R&D. Completion
requires working user workflows and their stated verification, not just source
implementation or a successful artifact build.

| Part | Current evidence | Work still required |
| --- | --- | --- |
| Onboarding and browser continuity | macOS installed setup/recovery and Linux Firefox storage choice, pairing, onboarding and conversation have focused R&D evidence below; controlled Linux shell revision drift is corrected and a fresh four-conversation workflow passes | Clean-host installation, actual sleep/wake and logout/reboot; Windows workflow |
| Background availability and native lifecycle | macOS LaunchAgent and Linux systemd user service have native rehearsals; fresh Linux native-window onboarding, handoff, Stop/Open and a separate user-manager restart rehearsal preserve drafts, browser bindings and subsequent conversations | Real graphical login, Windows portability and startup, remaining repair scenarios |
| Scripts and authenticated application delivery | Signed macOS runtime/app/DMG preparation, accepted R&D notarization ticket and exact-version bootstrap; isolated Site/R2 delivery checks | Complete desktop dependency/legal assembly and accepted-ticket installation/update rehearsal, Linux and Windows delivery |
| Package managers | Installation ownership boundaries are explicit | Homebrew, Chocolatey and signed APT/DNF packages and their install/update/remove workflows |
| Instance updates, backup and recovery | Explicit local macOS app replacement/storage review and existing stopped-node snapshot primitives | Provider-aware personal backup/recovery, package-manager ownership and complete update/uninstall workflows |

Apple accepted R&D job `67e2b7ab-fd67-4071-93c7-a465f2d0fc50`; the later
acceptance checkpoint below records stapling and Gatekeeper verification. That
earlier app does not qualify the expanded desktop dependency closure.
The new Docs/Site UX was deployed to isolated staging on 2026-10-15. Its
installation-channel availability wording must be reconciled with actual
delivery before public release; staging presentation is not distribution evidence.

Release qualification remains a separate owner-approved gate after focused and
disposable integrated rehearsals pass and source is ready to freeze. Public
publication is also separate. This tracker does not amend an ADR or qualify a
platform, architecture, storage provider or package channel.

## First slice: macOS login startup

Register an already configured, stopped installed Core/Shell pair as a current-user
LaunchAgent. Retain exact release inputs, interpreter and installation identity in
private operational configuration outside the Core home. Reuse release verification
on registration and every startup. No source checkout or development server is an
installed-release substitute.

Automatic starts are quiet and never issue pairing or database setup authority.
The existing supervisor owns children, listener custody and bounded graceful exit.
launchd may recover an unexpected outer exit, with private bounded restart accounting;
a known startup error or exhausted child budget stops for explicit attention.
That failure remains stopped across later logins until an explicit start/open.
The service must not compete with an already running foreground supervisor.

Native commands cover install, start, status, open, stop and remove. Open waits
for verified local control readiness and opens only the stable origin. Stop
unloads this login session's job; the registration still starts at the next login.
Remove unregisters only owned files and never deletes the Core home or bindings.
The native app slice below composes first-run setup and these controls. Download
scripts and package-manager integration remain subsequent work.

## Native commands

Use the Python environment that owns the installed release, as the signed-in
macOS user. Complete its database setup and initial browser pairing interactively,
then stop its foreground launcher. Keep its exact release inputs in persistent
paths. These are the same inputs accepted by `branespace shell launch`:

```sh
branespace shell service install --home /absolute/instance/home \
  --shell-artifact /absolute/release/shell.tar.gz \
  --shell-compatibility /absolute/release/shell-compatibility.json \
  --expected-shell-compatibility-sha256 "sha256:<authenticated-record-digest>" \
  --core-compatibility-lock /absolute/release/compatibility-lock.json \
  --core-wheel /absolute/release/branespace.whl \
  --integration-contract /absolute/release/integration-contract.md
```

Replace all example paths and the digest with the selected release's actual
coordinates. Supply any required `--plugin-source-root` paths from that same
launch selection. Installation registers and starts the service. Repeating it
accepts only the identical selection; a changed release requires explicit removal
and registration. This command does not acquire Python, artifacts or dependencies.

```sh
branespace shell service status --home /absolute/instance/home
branespace shell service open --home /absolute/instance/home --browser safari
branespace shell service stop --home /absolute/instance/home
branespace shell service start --home /absolute/instance/home
branespace shell service remove --home /absolute/instance/home
```

Status reports `running`, `starting`, `stopped` or `needs_attention`, plus a bounded
reason, current registration and a ready origin when available. A retained failure
requires explicit retry. Status, stop and removal do not open the Core database.
`start_at_login` describes the saved registration, not a check of macOS's disabled
background-item overrides.
An unconfirmed stop retains registration; inspect status before another action.
Removal keeps the Core home, browser bindings, release files and empty lock
directory. It is not an instance or application uninstall.

Registration lives under `~/Library/LaunchAgents/ai.branespace.desktop.<home-hash>.plist`.
Its private selection and bounded operational state live under
`~/Library/Application Support/branespace/desktop/<label>/`. They contain no browser
credentials. No system daemon, elevated identity or startup-before-login is installed.
If macOS disables the background item, re-enable it through macOS settings;
the command does not override that OS choice. The native application below adds
graphical status and explicit retry; it does not add automatic repair or updates.

## Observable checks

- Exact prepared release starts without a browser or terminal lifetime dependency.
- Duplicate start/open retains one per-home runtime and the same origin.
- Native shutdown settles children; known failures do not cause restart storms.
- Unexpected outer exit has bounded recovery; explicit start can retry a stopped job.
- Changed installation/release, unsafe paths, wrong owner and incomplete setup fail closed.
- Removing registration preserves data and browser bindings.
- Browser expiry/reopening continues through ADR-162's existing binding renewal.

Use focused unit tests and an isolated launchd rehearsal. Record actual integrated
Core/Shell and browser evidence separately from native service-manager evidence.
A user reboot/login, real Safari/Chrome continuity, and clean-machine installation
are independent checks; do not infer them from a generated plist or a mocked test.

### Focused R&D observations — 2026-10-14

The native launchd probe used a disposable home and a synthetic HTTP runtime
behind the real desktop runner. It observed background startup, an unchanged PID
on duplicate start, recovery to the same origin after unexpected exit, stopping
after three repeated crashes, graceful unregistering and retained data. All test
jobs were removed. The initial probe exposed asynchronous `bootout` settlement;
the implementation now waits for observed removal and has a regression test.

A second native probe used the actual `python -m branespace shell service run`
entrypoint with a deliberately unavailable release. It exposed premature global
CLI storage admission, now corrected. The command quietly records startup failure,
does not initialize storage, and retains the failure on a later automatic start.

These probes do not establish full installed Core/Shell availability or browser
continuity after a real reboot. No release artifacts, compatibility locks or
canonical qualification receipts were rebuilt. The existing three focused browser
renewal/restart files passed 33 tests without frontend changes.

Focused Python checks cover the desktop commands, release/home selection, private
files, retry accounting, existing Shell CLI, supervisor recovery, private control
and governing ADR boundaries. The repository-wide structure guard still reports
eight unchanged baseline violations outside this slice (five directory budgets
and three source-file limits); the touched directories and source files conform.

Validation commands from the Core checkout:

```sh
.venv/bin/python -m unittest \
  tests.unit.app.desktop.test_cli \
  tests.unit.app.desktop.test_management \
  tests.unit.app.desktop.test_runner \
  tests.unit.app.desktop.test_selection \
  tests.unit.app.development.test_storage_runtime_admission -v
# 43 passed.

.venv/bin/python -m unittest \
  tests.architecture.application.test_desktop_service_boundary \
  tests.architecture.repository.test_project_metadata.AcceptedBrowserShellBindingAdrTests \
  tests.architecture.repository.test_project_metadata.AcceptedControlledRuntimeRolloverAdrTests \
  tests.unit.app.cli.test_web_shell_cli \
  tests.unit.app.runtime.test_web_shell_supervisor \
  tests.unit.app.runtime.test_web_shell_supervisor_restart_safety \
  tests.unit.app.runtime.test_web_shell_control -v
# 60 passed initially; one Unix-socket bind was denied by the command sandbox.
.venv/bin/python -m unittest \
  tests.unit.app.runtime.test_web_shell_control.WebShellControlTests.test_private_socket_round_trip_is_exact_and_secret_redacted -v
# The same socket test passed with permission for disposable local socket binding.

npm --prefix shell/web run test:interaction -- \
  src/bridge/authority/stableShellAuthority.test.ts \
  src/bootstrap/startShell.interaction.test.tsx \
  src/bridge/operational/runtimeRestartClient.test.ts
# 33 passed.
```

Ruff lint and formatting checks passed on all touched Python files. Test inventory
discovery/validation registered the 33 new test IDs without executing the full suite.
`git diff --check` passed. This is focused R&D evidence, not release qualification.

## Second slice: native macOS application — R&D

The native AppKit window is presentation over the existing installed supervisor
and login service. It adds no kernel service or new authority. Its private
`shell desktop` interface passes only closed status/reason values to the window;
the window never receives pairing links, browser keys or database credentials.

The intended first-run path is:

1. Open the downloaded app and install it in `~/Applications/Branespace.app`.
   Installation copies without replacing an existing app and preserves macOS
   quarantine. Instance data is kept outside the app.
2. Use the default `~/.branespace` instance or choose an instance folder. Start
   setup to select the database through the existing browser setup surface.
3. Complete browser pairing, then choose **Enable background startup**. This
   explicit action settles the first foreground supervisor and registers/starts
   the same release and instance under launchd. It refuses the transition until
   the selected database reports a committed, active binding for this exact
   installation and origin. Merely issuing the initial pairing URL is insufficient.
4. Subsequent app opens start/attach to the registered service and open the stable
   non-secret browser address. Closing the app leaves that service running.
   Before background startup is enabled, closing explicitly stops first-run setup.

The app also exposes explicit browser pairing, stop and instance selection.
Database failure cannot select SQLite or another database. Changed release or
installation identity cannot silently replace a saved registration. An uncertain
shutdown cannot trigger background registration or an automatic retry.

### Packaging interface

`tools/web_shell/distribution/desktop_app.py` assembles an unsigned `.app` from an
already prepared portable CPython runtime containing the exact installed Core and
its dependencies, plus the five exact release inputs. It runs the existing release
verifier using the bundled interpreter, relocates the app, and verifies again
before publishing the output. A copied virtualenv with an external base Python,
escaping runtime symlinks, hard links and existing output are rejected. Runtime
and release licenses/notices are retained. This tool does not download dependencies,
qualify a release, create receipts, authenticate a new release channel or update
an existing app.

The release-input directory must contain `shell-compatibility.json`,
`compatibility-lock.json`, `shell.tar.gz`, `core.whl` and `integration-contract.md`.
The compatibility digest is supplied separately from the authenticated release.
The app currently adds no plugin source roots; packages/providers required for
the intended database choices must be available through the existing admitted
installation/setup paths before claiming a complete distribution.

```sh
.venv/bin/python tools/web_shell/distribution/desktop_app.py \
  --runtime /absolute/prepared-portable-python \
  --release /absolute/exact-release-inputs \
  --expected-compatibility-sha256 'sha256:<authenticated-record-digest>' \
  --bundle-build 1 \
  --output /absolute/new/Branespace.app
```

Build separately on the matching Mac architecture. Native AppKit supplies a
clickable UI without adding a cross-platform GUI dependency to Core. The product
runtime has no Xcode, Node, checkout or separately installed Python requirement;
the packaging host needs Xcode command-line tools. The existing exact release
envelope remains enforced; this slice does not broaden supported OS/Python versions.

### Focused observations — 2026-10-14

The Swift window compiled with the native macOS toolchain. Portable CPython 3.14.5
for arm64 was acquired from the [official upstream release](https://github.com/astral-sh/python-build-standalone/releases/tag/20260602)
using its published SHA-256
`3a0373cc39fefd494754ef555267f245c720cddbaaabf63a7c9a4269f1e56532`.
Its isolated interpreter imported SSL and SQLite before and after relocation to
a path containing spaces; its prefix remained inside that runtime.

A disposable, deliberately unqualified app fixture used the portable interpreter
and copies of current development Core/dependencies. Its real CLI initially
exposed a fresh-home status bug: checking status attempted to read a nonexistent
configuration directory. The fixed path reports `setup_required` without creating
the home. The same fixture refused release verification with a closed error and
empty stderr. This was not a qualified or published Core/Shell app.

Focused regression checks cover committed pairing before handover, selected
database unavailability, uncertain stop, changed release, portable runtime custody,
status without storage admission and no-overwrite packaging. The actual assembler
also refused deliberately invalid release inputs without publishing an app.

During that initial probe, the desktop-control connection timed out. Native visual
inspection and the real installed lifecycle were subsequently exercised below.
Reboot/login, Intel Mac behavior, Developer ID signing and notarization remain
unverified. No public download or curl installer is published by this slice.

Validation commands for this slice:

```sh
.venv/bin/python -m unittest \
  tests.unit.app.desktop.test_application \
  tests.unit.release.web_shell_distribution.test_desktop_app \
  tests.unit.app.desktop.test_cli \
  tests.unit.app.desktop.test_management \
  tests.unit.app.development.test_storage_runtime_admission \
  tests.architecture.application.test_desktop_service_boundary \
  tests.unit.app.cli.test_web_shell_cli -q
# 57 passed.

xcrun swiftc -swift-version 5 -O -framework AppKit \
  tools/web_shell/distribution/DesktopApp.swift \
  -module-cache-path /private/tmp/branespace-desktop-rnd-20261014/swift-cache \
  -o /private/tmp/branespace-desktop-rnd-20261014/Branespace-final
# Compiled successfully; this does not prove interactive UI behavior.
```

Ruff lint/formatting passed on the seven touched Python files. Inventory discovery
registered 17 new tests (18,589 total) without running the full suite. The structure
guard still reports the same eight unrelated baseline violations listed above;
the touched paths conform. `git diff --check` passed. Temporary native compilation,
portable-runtime and invalid-bundle observations are focused R&D evidence only.

### Installed Core/Shell rehearsal — 2026-10-14

A disposable app used portable CPython 3.14.5, an exact wheel-installed Core,
the actual built Shell and retained runtime/dependency licenses. The app assembler
verified its inputs before and after relocation. Its native installer copied it
to `~/Applications/Branespace.app`; the rehearsal used a separate bundle identity
and temporary instance. The user's normal instance was not selected or modified.

This was **R&D, not release qualification**. The actual host was macOS 27.0.1
arm64 with Safari 27.0.1. The historical public pipeline targets a different
macOS/Safari coordinate and older source/dependency pins. Its strict dependency
audit also rejects PDF.js's target-incompatible optional production canvas package.
That public gate was not weakened or reported as passing. The private integration
fixture explicitly records `release_qualified: false`, the failed policy check,
actual build inputs and its source coordinates. Its five correlated inputs pass
the runtime's existing byte/custody verifier; that is not a public qualification
receipt or an eligible distributable release. No canonical lock was repinned.

The real interface exposed and resolved these defects:

- The temporary storage-setup surface rejected the real Shell proxy's Host tuple.
  It now validates the exact private listener Host and protected Shell Host before
  admitting the existing Origin-bound, expiring, one-use setup grant. Regression
  coverage rejects wrong or duplicate transport headers before reading the body.
- A browser connection closed by the server could leave the stable port in
  `TIME_WAIT`, causing immediate background handover/restart to fail. Installed
  Shell listeners now enable address reuse on first allocation, subsequent starts
  and explicit origin replacement. They do not enable port sharing. A real socket
  regression checks closed-connection reuse and refusal of an active listener.
- Build preparation could not capture the real Node executable or current source
  tree, and Vite left an empty temporary directory. Native-tool capture now has an
  explicit finite larger file bound; ordinary legal files retain their previous
  bound. Git source capture has a finite aggregate bound and bounded blob batches.
  Only the known empty Vite directory is removed; nonempty or aliased entries fail.

Observed end-to-end behavior:

1. Safari completed database selection and creation, then paired with normal Core
   after temporary setup retired. SQLite was the exercised database; this is not
   a restriction on the database abstraction or evidence for other adapters.
2. The native **Enable background startup** action settled foreground Core/Shell
   and started the same instance under launchd. The launcher showed running state.
3. Quitting the launcher left the service running. Closing and reopening the
   Safari workspace tab at the saved URL restored authenticated onboarding without
   a new pairing ceremony. The database retained one active browser binding.
4. Duplicate service start retained the same supervisor PID. A real HTTP request
   that actively closed its connection, followed immediately by stop/start, now
   succeeded at the same origin. Safari recovered after that full restart.
   Reopening the native app attached to the running service without replacing it.

The disposable LaunchAgent was stopped and unregistered after the checks. The
app was moved back into its temporary rehearsal workspace. Its database, single
active browser binding and bounded diagnostic observations were retained there.
Both rehearsal Safari tabs were closed; unrelated applications and tabs were kept.

Replacing the test Core build correctly refused the previous storage artifact
admission. Explicit stopped-instance `storage-maintain` admitted the new artifact,
applied zero migrations and preserved the selected database and browser binding.
The future updater must compose that existing maintenance lifecycle and explain
the refusal in the UI; copying a new app over the old one is not an update flow.

That rehearsal exposed a missing starter-plugin payload and obsolete onboarding
guidance. The following starter-catalog slice resolves model configuration from
the installed app; it does not qualify a complete public distribution.
Full browser-process exit, sleep/wake, OS logout/reboot, clean-machine installation,
Intel Mac execution, signing/notarization and public qualification were not run.

Focused checks for the setup and build fixes:

```sh
.venv/bin/python -B -m unittest \
  tests.integration.governance.authority.test_storage_setup_launch \
  tests.integration.governance.authority.test_storage_setup_http \
  tests.integration.governance.authority.test_storage_setup_authority -v
# 28 passed.

.venv/bin/python -B -m unittest \
  tests.architecture.governance.test_accepted_identity_storage_adrs \
  tests.architecture.application.test_desktop_service_boundary \
  tests.unit.release.web_shell_distribution.test_web_shell_candidate_preparation \
  tests.unit.release.web_shell_distribution.test_web_shell_acceptance_artifact_workspace -v
# 43 passed.

.venv/bin/python -B -m unittest \
  tests.unit.release.legal.test_web_shell_tree_custody \
  tests.unit.release.web_shell_distribution.test_web_shell_offline_npm \
  tests.unit.release.foundation.test_release_repository.ExactReleaseRepositoryTests.test_aggregate_limit_is_enforced_before_reading_blob_payloads \
  tests.unit.release.foundation.test_release_repository.ExactReleaseRepositoryTests.test_source_larger_than_one_capture_is_read_in_bounded_batches \
  tests.unit.release.foundation.test_release_repository.ExactReleaseRepositoryTests.test_accepts_an_exact_closed_worktree \
  tests.unit.release.foundation.test_release_repository.ExactReleaseRepositoryTests.test_rejects_assume_unchanged_byte_drift \
  tests.unit.release.foundation.test_release_repository.ExactReleaseRepositoryTests.test_rejects_ignored_or_untracked_material \
  tests.unit.release.foundation.test_release_repository.ExactReleaseRepositoryTests.test_rejects_hardlinks_and_non_git_modes -v
# 11 passed.

.venv/bin/python -B -m unittest \
  tests.unit.app.runtime.test_web_shell_supervisor \
  tests.unit.app.runtime.test_web_shell_supervisor_restart_safety \
  tests.unit.app.development.test_development_supervisor_process.DevelopmentSupervisorProcessTests.test_reusable_development_address_still_refuses_a_live_listener -v
# 34 passed, including real disposable sockets.
```

Ruff and diff checks passed. Inventory validation registered nine new test IDs
across these fixes (18,598 total); the full suite was not executed. The structure
guard still reports the same eight unrelated baseline violations listed above.
The touched files and directories remain within hard limits.

## Starter plugins

### Starter-catalog assembly (R&D)

The native app assembler now requires explicit source repositories, exact commits
and repository-relative catalog roots. For example, use clean disposable clones:

```sh
.venv/bin/python -B tools/web_shell/distribution/desktop_app.py \
  --runtime /private/build/portable-runtime \
  --release /private/build/release-inputs \
  --expected-compatibility-sha256 'sha256:<authenticated-digest>' \
  --bundle-build 1 \
  --plugin-source /private/build/core '<core-commit>' plugins \
  --plugin-source /private/build/official-plugins '<plugins-commit>' . \
  --plugin-source /private/build/official-plugins '<plugins-commit>' agentic_computer_resource_local/plugins \
  --output /private/build/Branespace.app
```

Onboarding owns the required set: its common foundations, the current host's
computer provider and all four supported model providers. On macOS this is 19
plugins. Assembly verifies each exact checkout and copies pinned manifest-declared
runtime files and migrations, preserving executable bits. Ancestor license and
notice files are retained separately with per-plugin provenance. Undeclared code,
tests and repository tooling do not enter the runtime catalog. Missing or ambiguous
required sources, missing declared files, unsafe source entries and absent license
text fail assembly before an app is published.

`Contents/Resources/plugins` is an explicit source root in the native launch spec,
including the saved background-service selection. Discovery remains inert. The
existing onboarding lifecycle owns installation, activation, model settings and
permission decisions. There is no startup repository scan or download. These are
trusted local bundle sources under ADR-130/146; remote acquisition still uses
ADR-176. The catalog inventory records local input provenance, not a signed
distribution or qualification receipt. Normal runtime artifact verification remains
responsible for plugin admission. Public source/legal/dependency qualification and
app signing remain separate gates.

The prepared Python runtime must satisfy the plugins' actual native envelope and
dependencies. The local Mac computer provider currently accepts the official
CPython 3.14.5 build `v3.14.5:5607950ef23` (`May 10 2026 07:38:09`) and checks its
private subprocess implementation. A different build with the same Python version
does not satisfy that guard. Local vector relevance declares `numpy==2.5.2` and
`usearch==2.26.2` in its own `pyproject.toml`; their transitive dependencies must
also be present. Core's `server` extra alone does not supply these plugin
dependencies. Manifest discovery and byte verification do not prove provider
readiness; exercise onboarding under the exact packaged interpreter before
qualification. No plugin-native guard is relaxed by the app assembler.

The installed control socket currently requires an encoded path of at most 103
bytes, including its `config/installed-runtime.sock` suffix. The native app now
checks that bound before startup and explains that a shorter instance folder is
needed. Invalid paths no longer create an empty instance as a side effect of
attempting to bind the control socket.

### Installed starter-catalog observations — 2026-10-14

A second disposable rehearsal used Core and Shell source `0de32756`, the official
plugin monorepo's pinned `a6c374e` source and the new assembler. The app contained
19 source plugins with 102 captured files (about 1.8 MB), including licenses and
provenance. Core's installed interpreter and the actual TypeScript/Vite Shell build
passed the existing exact-input verifier before and after app relocation. A first
attempt to reuse a Shell artifact from another commit was correctly rejected;
matching disposable inputs were then built. No canonical release lock or evidence
was changed.

The real interface exposed two prepared-runtime requirements that source-only
testing had hidden: the computer provider rejected a different CPython build, and
the relevance provider could not import its absent native dependencies. The
successful private runtime used a relocated copy of the existing supported
official Python framework, with its native library paths made relative, and the
plugin's pinned dependencies. Three focused native computer-provider checks passed
under that interpreter. Neither the provider's interpreter guard nor the runtime
artifact verifier was weakened. This experiment is not a reproducible public
runtime-preparation pipeline or signing/notarization evidence.

Observed through the installed app and Safari:

1. A long instance path displayed an actionable message before startup. Choosing
   a short, fresh temporary instance proceeded normally.
2. Database creation and browser pairing completed. Onboarding discovered the
   bundled sources without a registry download. A local deterministic Ollama
   fixture supplied inference and embedding models; no cloud credentials or real
   model service were used.
3. **Save and review permissions** saved both defaults, activated the required
   runtime plugins and reached the explicit permissions screen without a manual
   Core restart. Permission grants and a conversation run were not exercised.
4. Native **Enable background startup** handed the paired instance to launchd.
   Closing the launcher left the service available. A full service stop/start
   retained both exact model preset identities, the same browser origin and the
   app's bundled source root. Safari reloaded into the authenticated workspace
   without another pairing ceremony and displayed the saved default profile with
   authorization still required. Reopening the native launcher attached to the
   running service.

The disposable service was stopped and unregistered, its launcher closed and its
installed app moved back to the private rehearsal workspace. The local model
fixture was stopped and all rehearsal Safari tabs closed. Instance data and
diagnostics were retained; the user's normal instance and unrelated tabs were not
modified.

The private evidence is under
`/private/tmp/branespace-desktop-rnd-20261014/starter-final`; the instance is
`/private/tmp/bs-starter-final-20261014`. These paths contain disposable R&D data,
not release qualification. The earlier limitations on clean-machine, Intel,
sleep/wake, logout/reboot, signing and public qualification still apply.

Focused checks for this slice:

```sh
.venv/bin/python -B -m unittest \
  tests.unit.app.runtime.test_web_shell_control \
  tests.unit.app.desktop.test_application \
  tests.architecture.application.test_desktop_service_boundary \
  tests.unit.release.web_shell_distribution.test_desktop_app \
  tests.unit.release.web_shell_distribution.test_starter_plugins -q
# 35 passed. Real socket and Git-process tests require the unsandboxed runner.

cd shell/web
npm run test:interaction -- \
  src/host/onboarding/OnboardingWizard.interaction.test.tsx \
  src/host/onboarding/OnboardingRegistry.interaction.test.tsx
# 45 passed; jsdom reports its existing unimplemented scrollTo warning.
```

The actual captured catalog also passed the SQLite onboarding/reopen integration
scenario. Ruff, formatting and diff checks passed. Test inventory validation
registered 11 new IDs (18,609 total); the full suite was not run. The architecture
guard retains the same eight unrelated baseline errors; affected structure stays
within its limits.

### Reproducible runtime preparation — 2026-10-14

This is R&D tooling and focused conformance evidence, not release qualification.
`tools/web_shell/distribution/desktop_runtime.py` now prepares a fresh runtime
from an explicit PSF installer, an exact local wheelhouse and dependency lock,
and the same clean, commit-pinned starter source coordinates used by the app
assembler. It no longer copies the build machine's installed Python framework
or its site-packages. Running the preparation tool itself still requires the
repository's Python development environment and Apple's command-line tools.

The supported interpreter remains the existing computer provider's exact
CPython 3.14.5 build. The input is the
[official PSF macOS installer](https://www.python.org/downloads/release/python-3145/),
`python-3.14.5-macos11.pkg`, with SHA-256
`b28a8dc33c456dd06c97024697d63ca916cfb494594c06fa3e4ef4d41fa82335`.
Preparation checks both that digest and the PSF installer signing identity
before expanding the archive. It does not execute installer scripts or modify
system Python. The archive contains both native architectures; the preparation
and wheel checks use the actual build host, and only arm64 has been exercised.

Preparation retains the embedded `Python.app` used by the official command-line
launcher, the standard library, required native libraries, Tcl/Tk runtime data
and licenses. It excludes the outer developer framework metadata, static
archives, build configuration scripts and two dangling development-header aliases.
Copied native load references become runtime-relative, followed by ad-hoc
signing. Runtime identity, import paths and Tcl's script path are checked before
installation and again after relocation. The provider's Python or subprocess
guards are unchanged.

The starter audit now records the nearest pinned `pyproject.toml` and its static
runtime requirements for each plugin. Dynamic dependency discovery is refused;
project build backends and plugin code are not imported to obtain requirements.
Tool-only projects can declare no Python requirements. This does not prove that
every possible runtime import has been declared, which is why actual onboarding
remains part of the rehearsal.

Dependency preparation uses the existing exact-wheel capture and RECORD
validators. An isolated child uses the hash-pinned pip parser to check Python
requirements, native wheel tags, `branespace[server]`, starter requirements,
extras, markers and their complete transitive closure. Missing, incompatible or
unrequested packages and direct-URL requirements fail before installation.
Installation uses only the staged wheelhouse, with hashes, no source builds,
no dependency resolution, no bytecode generation and no pip configuration files.
The latter includes global/site configuration: pip's `--isolated` alone does not
disable those files. Pip-generated console wrappers and their external RECORD
entries are removed because the app invokes Python modules directly; standalone
wheel script payloads are refused. Installed payloads must still match every
authenticated wheel, including retained license material.

Example invocation, with caller-supplied private inputs and exact source pins:

```sh
.venv/bin/python -I -B tools/web_shell/distribution/desktop_runtime.py \
  --python-installer /ABS/private-inputs/python-3.14.5-macos11.pkg \
  --wheelhouse /ABS/private-inputs/wheelhouse \
  --dependency-lock /ABS/private-inputs/desktop-rnd.toml \
  --plugin-source /ABS/clean-core CORE_COMMIT plugins \
  --plugin-source /ABS/clean-official-plugins PLUGINS_COMMIT . \
  --plugin-source /ABS/clean-official-plugins PLUGINS_COMMIT \
    agentic_computer_resource_local/plugins \
  --output /ABS/private-build/new-runtime
```

The lock uses the existing `lock-version = "1.0"` format: one exact wheel name,
source URL and SHA-256 per package, including Core. The wheelhouse must contain
exactly those wheels plus the existing pinned `pip-26.1.1-py3-none-any.whl`.
Inputs are acquired separately; this command performs no dependency downloads.
The output parent must already be a canonical private directory. Existing
outputs are refused. Failed steps retain private diagnostics under a sibling
`.runtime-preparation-*` directory. Only a fully checked payload is published.

The resulting interpreter is
`new-runtime/prepared/runtime/bin/python3.14`; its starter audit and inert
catalog are in `new-runtime/prepared/starter`. Pass the runtime directory to
`desktop_app.py --runtime`, alongside the same source pins and exact Core/Shell
release inputs. The app assembler compares the prepared runtime's starter audit
digest with its newly captured catalog, refusing mismatched requirements.
`desktop-runtime.json` contains relative payload hashes, modes, link targets,
source digests, package versions, native image observations and explicit
limitations. It is an R&D inventory, not a signed receipt or update trust root.

The disposable rehearsal used the existing Core/Shell inputs at
`0de32756e856b827936ebd25930d1addbb5dd962` and official plugins at
`a6c374ecce7813a8f25a7bb2785bf16ef7623b2f`. It captured 27 exact wheels, including
NumPy 2.5.2, USearch 2.26.2 and their declared dependencies. Two preparations in
different directories produced identical inventories across 9,800 files,
directories and links. A third preparation after disabling pip configuration
produced the same inventory (SHA-256
`56354bfacc2862976026ef90aa6f7fd76dfbab8b35135ff2e4a1aaf9e0631c8a`).
The audit inspected 90 interpreter native images and 51
wheel native images. This establishes repeatability for these inputs and this
host/toolchain, not reproducibility across operating-system or signing-tool
versions.

The prepared interpreter completed real HTTP provider preparation, inference
and embedding model discovery, and onboarding apply against a fresh disposable
SQLite home and a loopback Ollama protocol fixture. Apply returned `configured`
with no restart required. The app assembler then verified and relocated an app
using this runtime. Its interpreter reopened the same home with the original
catalog, preserving both model preset IDs and reporting readiness `ready`.
A reopen using a different catalog path reported non-current activation;
moving an installed catalog is not established as an automatic update workflow.
Three selected macOS computer-provider native tests passed with no skips.
Permission grants and a first conversation were not exercised in this slice.

At that checkpoint, two portability gaps remained release blockers. The
following portability slice addresses them without treating this earlier
rehearsal as clean-machine qualification:

- Python's OpenSSL default certificate paths still refer to the system Python
  framework. A developer Mac with an existing certificate installation can hide
  this dependency. The installed application needs deliberate certificate-store
  composition, including clean worker processes, before online clean-machine
  testing. TLS verification has not been relaxed.
- Pillow's bundled JPEG library retains an unused build-machine `LC_RPATH`.
  Its actual static load dependencies resolve inside the runtime or to macOS;
  no external or `@rpath` load dependency is admitted. The unused search path is
  recorded without modifying authenticated wheel bytes and requires disposition
  before qualification. Static load-command inspection does not establish
  arbitrary dynamic-loading confinement.

Focused regression and architecture checks for that checkpoint:

```sh
.venv/bin/python -B -m unittest \
  tests.unit.release.web_shell_distribution.test_desktop_runtime \
  tests.unit.release.web_shell_distribution.test_desktop_dependencies \
  tests.unit.release.web_shell_distribution.test_starter_plugins \
  tests.unit.release.web_shell_distribution.test_desktop_app \
  tests.architecture.application.test_desktop_service_boundary -q
# 41 passed. Process-custody and temporary Git tests require the unsandboxed runner.
```

Ruff, formatting and diff checks passed. Test inventory validation registered 23
new IDs (18,632 total across 1,611 modules); it did not run the full suite. The
architecture guard reported the same eight unrelated baseline errors; the
affected source and test directories remain within their structural limits.

The private inputs, inventories, failed probes and HTTP observations are retained
under `/private/tmp/branespace-runtime-20261014`. The model fixture and test Core
processes were stopped; no app or service was installed into the user's normal
environment. Canonical dependency locks, dependent-repository pins and release
artifacts were not regenerated. Clean-machine, Intel, explicit permissions,
first conversation, signing, reboot and full release qualification remain unrun.

### Prepared TLS and native wheel portability — 2026-10-14

This R&D slice supplies the certificate step normally performed by Python's
[macOS certificate installer](https://docs.python.org/3.14/using/mac.html), using
an explicitly pinned offline input. The dependency closure includes certifi
2026.7.22, wheel SHA-256
`62f22742b58a1a33014a2b6b706588a8d7e2a88ae7bd1a6ebe8c992928483775`.
Its unmodified public roots and license remain installed; preparation copies
the same root bytes to `runtime/branespace-ca.pem` and creates an empty
`runtime/branespace-ca.d`. Both paths are selected explicitly at application
entry and in clean-exec Core, Agent, computer-provider and managed HTTPS child
composition. Ambient trust paths and TLS key logging are not inherited by
prepared children. Ordinary development interpreters retain their own defaults.

Missing prepared trust refuses process launch. Diagnostic and removal commands
can still start, with missing paths selected so they cannot silently use another
Python installation's roots. A pre-spawn Agent refusal retains definite cleanup
evidence; it is not misclassified as an attempted child launch. Connection-specific
CA configuration remains authoritative for that connection. The public roots
follow distribution updates; they are not a live macOS Keychain view, and no
certificate download or verification bypass occurs at runtime.

Native wheel preparation admits one examined transformation: Pillow 12.3.0's
arm64 wheel, source SHA-256
`e158cb00350dc278f3b91551101aa7d12415a66ebf2c91d8d5ac14e56ddd3ad0`.
It removes the exact unused `LC_RPATH` from `PIL/.dylibs/libjpeg.62.4.0.dylib`
and ad-hoc signs that derived library. A used, changed or unfamiliar search path
is refused. Original archives and their lock remain unchanged. A separate derived
wheel has a recomputed RECORD and SHA-256; pip installs that exact hash, and the
existing full installed-wheel validator remains unchanged. The runtime inventory
records original and derived archive/file hashes and the transformation. No
upstream URL is attributed to the derived bytes. All installed native images must
then have no RPATH and only contained or macOS-supplied static dependencies.
This does not establish confinement of arbitrary dynamic loading or trusted code.

Two actual Pillow transformations in distinct directories produced the same
derived wheel SHA-256:
`5ad9a116d631c0e26c10efced5d3727f9251f69795b4d2e0fa6aeac664d12205`.
Focused real TLS tests accepted the selected fixture root and rejected wrong
hostnames and unknown roots; explicit CA overrides retained precedence. Actual
HTTPS and Agent child processes received the selected trust without ambient
credentials, proxy settings or key logging.

The complete disposable rehearsal used Core and Shell source
`b27e22e26d5d5fc36a5438572611a7990ee3441a` and the same official plugin revision
`a6c374ecce7813a8f25a7bb2785bf16ef7623b2f`. An attempted reuse of the older Shell
fixture was correctly refused for mismatched source coordinates. A fresh offline
TypeScript/Vite build supplied the matching R&D fixture; no verifier was relaxed.
The fixture still explicitly records the existing unresolved public dependency
policy and legal-qualification limits, and is not a release artifact.

The prepared runtime contains 28 packages and 9,821 inventory entries. Its 90
interpreter and 51 wheel native images have no admitted RPATH. Inventory SHA-256:
`0a2c5b523d98d741a353760d382b4657e54a4e5654c9942d78363bc5b52ea0b8`.
The app verified before and after relocation, then its actual interpreter loaded
121 public roots from its own bundle even with deliberately unusable ambient CA
paths. Bundle SHA-256:
`9cc2a774b5198dcff14d9be1e66091f538975d867ce029a96bce15a55dfd730f`.
Local TLS checks rejected unknown roots and wrong hostnames and accepted the
explicit private fixture CA. The actual installed Agent worker also loaded the
bundled roots. A generated JPEG round-trip exercised the transformed library.

The installed `UrllibRegistryReadTransport` fetched staging's
`/.well-known/branespace-registry.json` over verified HTTPS with status 200.
Separate generic Python requests to the Registry/ID home pages completed TLS
but received Cloudflare HTTP 403/error 1010; these are not recorded as successful
application reads. No Cloudflare security setting was changed.

Fresh HTTP onboarding against a loopback Ollama fixture completed provider
preparation, both model discoveries and apply with `configured` and no failure.
Reopening the same disposable instance and app catalog preserved both preset IDs
and returned readiness `ready`. SQLite was the fixture's selected database,
not a platform restriction. Three exact macOS computer-provider native tests
passed without skips, retaining the existing Python/subprocess guards. The app's
runtime payload still matched its preparation inventory after all these probes.

Focused verification (88 passed):

```sh
.venv/bin/python -B -m unittest \
  tests.unit.app.desktop.test_tls \
  tests.unit.app.desktop.test_runner \
  tests.unit.app.desktop.test_cli \
  tests.unit.release.web_shell_distribution.test_macos_wheels \
  tests.unit.release.web_shell_distribution.test_desktop_dependencies \
  tests.unit.release.web_shell_distribution.test_desktop_runtime \
  tests.unit.release.web_shell_distribution.test_desktop_app \
  tests.integration.substrate.runtime.test_runtime_environment \
  tests.integration.extensions.runtime_agents.test_sequential_agent_worker_bootstrap \
  tests.integration.governance.managed_access.test_issuer_deadline \
  tests.architecture.application.test_desktop_service_boundary \
  tests.architecture.repository.test_project_metadata.AcceptedBrowserShellBindingAdrTests -q
```

Ruff, formatting, diff and the affected ADR checks passed. Test inventory
validation covers 18,650 IDs across 1,613 modules; it is not a full test run.
The repository architecture guard still reports the same eight unrelated
baseline violations. A broader attempted architecture run also exposed six
unchanged checks: stale development/server dependency expectations, an ADR-133
text expectation, ADR-175's missing section, and a stale registry-acquisition
module-layout expectation. Those gates are not claimed passing or repaired here.

Private inputs, failed probes and results remain under
`/private/tmp/branespace-portability-20261014`. The disposable instance is
`/private/tmp/bs-portability-onboarding-pulswja0/instance`; its fixture and Core
processes have stopped. No app or service was installed into the normal user
environment. This developer-Mac rehearsal is not clean-machine, Intel, reboot,
Developer ID/notarization or release qualification. Explicit user permission
grants and a first conversation were not exercised by that portability run;
the subsequent browser rehearsal below covers them on this developer Mac.

ADR-162 retains the durable packaging rule. Its former feasibility paragraph is
supporting history: the original browser experiment used macOS 26.6.2 arm64,
CPython 3.14.5, cryptography 46.0.7, Safari 26.6.2, Chrome 152, Firefox 155 and
Edge 152, with supplemental Playwright WebKit 26.5. It observed persistent
non-extractable P-256 keys, canonical SPKI/signatures, Python verification and
replay rejection. Those observations do not qualify the current runtime.

### Packaged runtime permissions and conversation rehearsal (2026-10-14)

R&D exercised the same relocated `Portability rehearsal.app`, whose Core and
Shell source coordinate is `b27e22e26d5d5fc36a5438572611a7990ee3441a`, against the
existing disposable instance above. The actual bundled interpreter ran
`-I -B -m branespace shell desktop open --resources <app-resources> --home <instance>`.
This is the native wrapper's Python entrypoint and installed supervisor, serving
the packaged Shell. The app was not copied into Applications and its Swift
installation window and login service were not exercised in this slice.

The ordinary desktop launch opened Safari at the instance's stable loopback
origin. Real browser pairing, presenter proofs and later renewal were used;
HTTP authority was not patched. The existing local Ollama protocol fixture was
restarted at this instance's saved endpoint. Its deterministic answers and
Memory decisions test integration, not model quality or a downloaded model.

Observed workflow:

1. The empty conversation required explicit authorization. Authorizing the
   displayed model, conversation context, retention and embedding requirements
   did not start a turn, infer text or embed content.
2. An explicit Send completed the first turn through the packaged engine worker.
   Safari displayed the submitted message, response and token usage. The fixture
   observed the expected inference, retention and embedding requests.
3. A full desktop stop preserved the visible conversation and showed commands
   paused while reconnecting. Desktop open restored command authority at the
   same origin without another pairing or grant. Reload also restored the same
   conversation. Read-only selected-storage snapshots confirmed identical turn,
   Run, content-object references and exact grant event revisions; no inference,
   retention or embedding request was replayed. Model-capability inspection is
   counted separately and may run when the profile is inspected.
4. Revoking only Conversation context changed exactly that grant and left the
   others intact. Send stayed disabled with a nonempty draft. Explicit
   reauthorization preserved the draft and did not submit it.
5. A separate Send completed a continuation under a different Core generation.
   The first turn remained unchanged, and the fixture confirmed that recalled
   Memory reached the agent's model request.

One diagnostic initially assumed the total scoped-grant count would remain six
after a second Send. Inspection of canonical grant revisions and the existing
sequential Memory authority adapter showed the expected additional recall/observe
pair for that exact admitted binding. The four user-approved model/context grants
were unchanged by the second Send; the two new Memory scopes differed from their
prior counterparts only in the exact binding digest. The failed count assertion
is retained alongside the corrected scope-aware checks. No product change was
needed, and no grant rule was relaxed to make the rehearsal pass.

Focused regression checks passed: eight backend tests (5.192 seconds) and eight
Shell interaction tests (2.08 seconds). Exact commands, from the repository root:

```sh
.venv/bin/python -B -m unittest \
  tests.integration.agents.sessions.test_agent_sessions.DurableAgentSessionServiceTests.test_turn_token_usage_survives_restart_and_http_projection_without_reexecution \
  tests.integration.agents.sessions.test_agent_sessions.DurableAgentSessionServiceTests.test_acceptance_is_idempotent_busy_safe_and_restart_readable \
  tests.integration.agents.sessions.test_agent_sessions.DurableAgentSessionServiceTests.test_restart_marks_dispatched_unknown_but_preserves_queued_work \
  tests.integration.governance.permissions.test_scoped_permission_grants_sqlite -q
npm --prefix shell/web run test:interaction -- \
  src/modules/agentic/profiles/authorization.interaction.test.ts
```

The interaction runner emitted jsdom's existing `Window.scrollTo` limitation;
actual Safari interaction was separately observed. No exhaustive suite,
repinning, artifact rebuild or canonical qualification ran. Private snapshots,
comparison checks, fixture counts, logs and the completed Safari screenshot are
under `/private/tmp/branespace-first-conversation-20261014`. The test tab, Core,
supervisor and fixture were closed; the disposable instance is retained.

This establishes the packaged permission/conversation/reopen path on this
developer Mac. Clean-machine installation, native installation-window coverage
for this runtime, login/reboot, sleep/wake, signing/notarization, real-model
quality and non-SQLite provider qualification remain separate checks. Related
source permissions remained independently ungranted; conversation authorization
did not implicitly enable that feature.

### Native storage review (R&D, 2026-10-14)

The desktop application exposes **Review storage…** for an explicit operator
entry into ADR-175's existing temporary setup surface. It verifies the same
installed release before stopping the selected instance, settles its registered
service and any foreground supervisor, then opens the saved selection in the
browser. Opening the review performs no migration and grants no ordinary Core
authority. The existing browser confirmation owns the exact binding digest and
exclusive storage maintenance; unavailable storage never selects a replacement.

After a successful review, the browser's **Open Branespace** action retires setup
authority and starts normal Core. The launcher then offers **Resume background
startup** for an already registered instance, or the existing **Enable background
startup** for an unregistered one. Resume revalidates release, instance identity
and selected storage before settling foreground Core and starting the unchanged
login job. A failed or uncertain phase does not advance or retry automatically.
Closing an unfinished review retains the database and pending maintenance.

The private desktop actions are `storage-review` and `resume`. Ordinary Open can
attach to the reviewed foreground without starting a second Core; Stop settles
both the service and review foreground. These are application compositions of
ADR-162/175, not new maintenance authority or an alternate migration mechanism.
The native UI retains ownership of the review process, and an older foreground's
exit cannot clear a newer process's status.

This does not implement app downloads, app replacement, changing an existing
release registration, storage-provider replacement, rollback or backup/restore.
An app differing from the registered release is still refused before stopping it.
The full updater must separately coordinate those exact release transitions.

The disposable native/Safari rehearsal passed on the developer Mac using Core
`76c30d121923015d26b0f40ffac675f21eb125ba` and the unchanged official plugin
coordinate `a6c374ecce7813a8f25a7bb2785bf16ef7623b2f`. A fresh portable runtime and
Shell were assembled from that Core coordinate. Only the rehearsal app's bundle
identifier was changed to isolate its saved instance preference. Its native
**Install in Applications** action used the vacant per-user app slot; the selected
instance was `/private/tmp/bs-storage-review-20261014/instance`.

The instance's SQLite storage had been initialized by the earlier portable app.
Ordinary startup refused its older adapter artifact. Native **Review storage…**
opened the recovery surface, which required **Review storage maintenance…** and
**Apply storage update** before changing storage. The operation preserved store,
history and initialization identities and `data/branespace.sqlite3`, advancing
the selection revision from 1 to 2. Browser **Open Branespace** then reached the
ordinary onboarding surface and committed its first browser binding. Native
**Enable background startup** handed that foreground to the real launchd service.

A second native review stopped that service and showed healthy storage directly,
without another migration. Browser continuation started foreground Core; native
**Open Branespace** attached while the background job stayed stopped. **Resume
background startup** then restarted the same service. The saved registration
digest, installation identity, browser binding, port, storage binding and revision
remained unchanged across this cycle. Safari reloaded the onboarding surface
without pairing again. No model or conversation setup was needed for this slice.
Native **Stop Branespace…** settled the service afterward. Its test registration
was removed, the loopback port was confirmed closed, and the test tabs and launcher
were closed. The app was moved out of Applications into the disposable evidence
directory; the instance and database were retained.

Focused verification passed:

```sh
.venv/bin/python -B -m unittest \
  tests.unit.app.desktop.test_storage_review \
  tests.unit.app.desktop.test_application \
  tests.unit.app.desktop.test_cli \
  tests.unit.app.desktop.test_management \
  tests.unit.app.desktop.test_runner \
  tests.architecture.application.test_desktop_service_boundary -q
# 49 tests, passed
.venv/bin/python -B -m unittest \
  tests.integration.governance.authority.test_storage_setup_launch \
  tests.integration.governance.authority.test_storage_setup_http \
  tests.integration.governance.authority.test_storage_setup_authority -q
# 28 tests, passed
```

Ruff checks and formatting, the test inventory, `git diff --check`, and a Swift 5
AppKit compilation also passed. The inventory update recorded the new focused
test module; it did not run the complete test suite. Local observations, snapshots,
build records and screenshots are retained under
`/private/tmp/branespace-storage-review-20261014`. This is disposable R&D evidence,
not canonical release evidence: the public pipeline's recorded host/dependency
limitations remain, and no compatibility lock or dependent repository was repinned.
Clean-machine behavior, actual logout/reboot, other database providers, interrupted
native review, app replacement and signing/notarization remain unqualified.

### Explicit installed-app handoff (R&D, 2026-10-14)

An app already replaced at its existing installation path can now offer **Review
app update…** when its exact release differs from the saved service registration.
The native confirmation binds the inspected old and new selections. It accepts
only an unchanged home, installation identity, interpreter path, release-input
paths and plugin-source roots; moving the app or changing those coordinates is
outside this bounded transition. Status does not select a release or open storage.

The private `update-review` action verifies the candidate before stopping the old
service, settles foreground Core, rechecks the selection and release, persists an
attention hold, then atomically replaces the saved release selection. The launchd
definition stays unchanged. If publication is interrupted, the old or new selection
remains held; neither login nor ordinary Open/Start clears this hold. A second
invocation with an obsolete confirmation cannot choose another release.

The existing browser storage review owns any separately confirmed migration.
Closing it leaves a native **Finish reviewing this update** state with **Review
storage…** available. Browser continuation then offers **Resume background
startup**. Resume verifies the current release and selected storage and settles
foreground Core under the same operator lock before clearing the hold and starting
the service. It preserves browser pairing and installation/origin identity; no
ordinary effects are replayed.

This implements the registration handoff after app replacement, not the download
or file-replacement operation itself. It does not authenticate new downloads,
handle package-manager ownership, change other instances' registrations, undo a
database migration, or provide automatic rollback. A full installer/updater still
needs to coordinate stopped app replacement before invoking this path.

Focused checks passed on Core `b8cf5ddb3c2f2c1cb042e68269182e052df73e6a`:

```sh
.venv/bin/python -B -m unittest \
  tests.unit.app.desktop.test_app_update \
  tests.unit.app.desktop.test_application \
  tests.unit.app.desktop.test_cli \
  tests.unit.app.desktop.test_management \
  tests.unit.app.desktop.test_runner \
  tests.unit.app.desktop.test_storage_review \
  tests.architecture.application.test_desktop_service_boundary -q
# 62 passed
.venv/bin/python -B -m unittest \
  tests.architecture.repository.test_project_metadata.AcceptedBrowserShellBindingAdrTests \
  tests.architecture.repository.test_project_metadata.AcceptedControlledRuntimeRolloverAdrTests \
  tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_cross_adr_amendments_have_reciprocal_metadata \
  tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_current_decision_spine_is_the_complete_accepted_corpus \
  tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_normative_companions_are_exact_single_layer_and_status_bound -q
# 14 passed
```

Ruff, Swift compilation, inventory validation and diff checks also passed. An
additional all-ADR metadata check still fails because unchanged ADR-175 lacks a
`Context` heading; this was verified against the preceding commit and retained
as baseline evidence. No unrelated ADR was rewritten. The complete product suite
and canonical qualification were not run.

The disposable installed-app rehearsal upgraded the same-path selection from
Core `76c30d12` to `b8cf5ddb`. The harness stopped the old app and service,
retained the old bundle, and copied the candidate into the vacant app slot;
that preparation did not exercise a product download or replacement feature.
The installed candidate then performed the actual native update-review workflow:

- The changed release offered **Review app update…**. Closing the first storage
  review left the durable hold in place. The actual quiet login entrypoint did
  not start Core, and ordinary Start refused to bypass review; storage was still
  unchanged and the normal browser port was closed.
- Reopening the app showed **Finish reviewing this update**. Explicit browser
  maintenance advanced the storage selection from revision 1 to 2, then native
  **Resume background startup** started the real launchd service.
- The database identity, destination, history and initialization identity,
  installation ID, browser binding, loopback origin and launchd definition stayed
  unchanged. The original paired Safari tab returned to onboarding after reload,
  without another pairing request or the stale command-authority warning.

The first disposable build attempt was denied process inspection by the sandbox;
the same source and wheel were resumed with that access and built successfully.
The failure and successful continuation are both retained, without dependent
repository repins. Rehearsal snapshots, screenshots and the machine-readable result
are under `/private/tmp/branespace-app-update-20261014`. The temporary service was
removed, its app and Core stopped, and its three browser tabs closed. Both app
versions and the instance data were retained; the user-owned tabs were preserved.
This is same-host SQLite R&D evidence, not release qualification or evidence of
clean-machine, actual logout/reboot, other-provider, signed-download or complete
updater behavior.

### Local app-file replacement (R&D, 2026-10-14)

The external native app now offers **Update installed Branespace…** for the
existing `~/Applications/Branespace.app`. Its explicit confirmation binds the
old and candidate file inventories and selected registration. This bounded
profile requires one registered personal instance at those exact paths; it
refuses another registration sharing the app, an incomplete prior review,
changed input or unknown remaining consumers. The installed native window must
be closed first; the updater settles the background service after confirmation.

The candidate is already an explicitly trusted local app. Inspection and isolated
release verification establish consistency, not download authenticity. The
updater copies it into a private same-volume workspace, preserves native file
metadata with `ditto`, and verifies the staged bundle before stopping the instance.
It holds the existing runtime exclusion and a startup attention hold through
Darwin's atomic bundle exchange. The old bundle remains retained in the workspace.
Unsupported exchange fails without a remove/rename fallback. The app path never
intentionally becomes vacant during this operation.

A private pending intent precedes the exchange. Reopening the same candidate
inspects exact file positions: an intact old/new pair may continue; a new/old pair
finishes its receipt without swapping again. Unknown or modified positions fail
closed. Neither the installer nor its receipt selects the new release or touches
the database. The installed app then performs the existing **Review app update…**,
separate storage review and explicit background resume. Retaining the old bundle
does not roll back database changes or authorize an automatic downgrade.

The workspace is `~/Applications/.branespace-app-updates`; completed attempts retain
their previous app and receipt, and incomplete staging is kept for inspection.
There is no automatic old-bundle cleanup in this slice. The operation coordinates
the selected instance and registered app consumers; it does not contain hostile
same-user processes or coordinate concurrent out-of-band administration. Download
signing, package-manager ownership, automatic updates, multi-instance replacement,
other platforms and clean-machine qualification remain separate work.

Focused validation for Core `afaf73a37422c7f40202c2902b5674a4bb27c47b`:

```sh
.venv/bin/python -B -m unittest \
  tests.unit.app.desktop.test_replacement \
  tests.unit.app.desktop.test_bundles -q
# 18 passed, including native ditto/quarantine and Darwin exchange checks.
.venv/bin/python -B -m unittest \
  tests.unit.app.desktop.test_app_update \
  tests.unit.app.desktop.test_application \
  tests.unit.app.desktop.test_cli \
  tests.unit.app.desktop.test_management \
  tests.unit.app.desktop.test_runner \
  tests.unit.app.desktop.test_storage_review \
  tests.architecture.application.test_desktop_service_boundary \
  tests.architecture.repository.test_project_metadata.AcceptedBrowserShellBindingAdrTests \
  tests.architecture.repository.test_project_metadata.AcceptedControlledRuntimeRolloverAdrTests -q
# 74 passed.
.venv/bin/python -B -m unittest \
  tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_cross_adr_amendments_have_reciprocal_metadata \
  tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_current_decision_spine_is_the_complete_accepted_corpus \
  tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_normative_companions_are_exact_single_layer_and_status_bound -q
# 3 passed.
```

Ruff, native Swift compilation, touched-path structure checks and diff checks
passed. Inventory discovery validated 18,694 tests without running that suite.
The quarantine experiment observed macOS normalizing the synthetic sending-agent
field; the flags and timestamp survived, as did the separate test extended
attribute. Its first failure and corrected observation are retained with the
focused logs in `/private/tmp/branespace-app-replacement-20261014`.

The first full native rehearsal proved file exchange, retained old bytes and
unchanged storage, but exposed a handoff defect: macOS reused the external installer
because it had the same bundle identifier. The launcher now explicitly requests
a new application instance at the installed path. Replacement also admits a
changed native bundle with an unchanged Core compatibility record; the exact
bundle still binds consent and retains the storage-review hold. That behavior has
a focused regression test. The first app, receipt, database and failure observation
were retained before preparing a fresh rehearsal.

After the handoff fix, the same focused command set (including the additional
native-only update case) passed together: **96 tests in 0.857 seconds**. Swift
compilation and the updated inventory (18,695 tests, discovery only) passed.
The corrected disposable app uses Core
`094323a26259c8defcc05dfe44f6d298e4439323`; its separate build log and source,
runtime and plugin coordinates are retained in
`/private/tmp/branespace-app-replacement-fixed-20261014`.

The corrected native rehearsal passed the complete local replacement path:
external installer confirmation, atomic exchange, launch of the installed app,
release re-registration, separate browser-confirmed storage maintenance and
explicit background resume. Process inspection confirmed that the installed app
had launched and the external installer had exited before the test selected that
window. Closing the review app during a pause retained its startup hold; reopening
it resumed the unfinished review.

The original Safari tab reconnected after refresh without another pairing. The
installation identity, local address, active browser binding, database identity,
history, initialization and destination were unchanged. Storage selection advanced
from revision 1 to 2 with the newly admitted adapter artifact. The service job
definition was unchanged, and both the installed candidate and retained old app
still matched their pre-exchange file inventories. These observations are saved
in `rehearsal-result.json` alongside the stage snapshots and native screenshots.

Cleanup removed the temporary service and its isolated app preferences, verified
that the app and Core had stopped and the local port had closed, and retained
both app versions, the exchange receipt and instance data. Four rehearsal tabs
were closed; all 16 pre-existing Safari tabs remained open.

This is a same-host disposable SQLite rehearsal, not qualification for public
distribution, clean machines, real logout/reboot, other storage providers or
authenticated downloads. No exhaustive product suite or dependent repository
repin was performed.

### Installed crash recovery (R&D, 2026-10-14)

The retained disposable instance and a copy of the preceding app were used to
exercise recovery through the real LaunchAgent, installed Core/Shell and Safari.
Core remained at `094323a26259c8defcc05dfe44f6d298e4439323`; only the native
presentation was recompiled after observing its unhelpful failure message.
No runtime artifact, compatibility lock or dependent repository was repinned.

Three fully ready Core replacements retained the supervisor, runtime lifetime,
origin and browser binding. The initial probe incorrectly assumed four such
recoveries would fit within the one-minute crash window: its third completion
was at 65.231 seconds. The resulting observation timeout and timings are retained;
they do not establish a product retry-budget failure. A focused follow-up
interrupted replacement Core startup before readiness, without changing the
product's limits. After four interruptions the service stopped with
`runtime_recovery_failed` and no remaining children.

Unloading and reloading that exact LaunchAgent ran its quiet entry once and
preserved the failure state, rather than resetting recovery. This is job-reload
evidence, not an OS login or reboot test. Reopening the native app also left the
failure held. Its message now explains that automatic recovery stopped and points
to **Open Branespace** for an explicit retry. That action restored the background
instance, and the original Safari tab recovered without refresh or another
pairing. The existing `interrupted_start` message likewise identifies the action;
no recovery authority, retry budget or state transition changed.

A subsequent single outer-supervisor crash verified parent-death cleanup of both
old children, launchd recovery with a different supervisor/runtime lifetime, and
the same installation, address, storage selection and browser binding. Recovery
was observed after 15.777 seconds. The original Safari tab remained usable and
completed its source-list refresh without a page reload or new pairing. These
tests used an idle disposable instance; they do not qualify recovery of in-flight
provider effects or other database adapters.

Focused validation:

```sh
.venv/bin/python -B -m unittest \
  tests.unit.app.desktop.test_management \
  tests.unit.app.desktop.test_runner \
  tests.unit.app.desktop.test_application \
  tests.unit.app.desktop.test_app_update \
  tests.architecture.application.test_desktop_service_boundary -q
# 46 passed in 0.276 seconds.
CLANG_MODULE_CACHE_PATH=/private/tmp/branespace-recovery-20261014/clang-cache \
  /usr/bin/xcrun swiftc -swift-version 5 \
  -module-cache-path /private/tmp/branespace-recovery-20261014/swift-cache \
  -O -framework AppKit tools/web_shell/distribution/DesktopApp.swift \
  -o /private/tmp/branespace-recovery-20261014/Branespace-fixed
# Native compilation passed with disposable caches.
git diff --check
```

The first compiler invocation could not write its default cache outside the
sandbox; selecting disposable caches resolved that environmental restriction.
The changed source and its containing directory remain within structural limits.
The updated native failure message and retry were checked in the running app.
Bounded observations,
fault scripts, preserved failure timing and screenshots are under
`/private/tmp/branespace-recovery-20261014`; `rehearsal-result.json` explicitly
records `release_qualified: false`. Actual sleep/wake, logout/reboot and a clean
machine remain unrun. No exhaustive product suite was run.

Cleanup removed the test service and isolated app preferences, verified that
its owned processes and listener were gone, and retained the app, prior native
executable and instance data. The two test tabs were closed; all 16 pre-existing
Safari tabs remained open.

### First authenticated macOS download — approved direction (2026-10-14)

The owner approved this approach on 2026-10-14 for implementation and staging
preparation, separately from public release and qualification. ADR-162's matching
in-place amendment is the architecture authority; this remains an implementation
plan. The owner's individual Apple Developer Program enrollment became active
on 2026-10-14. This Mac now has a usable Developer ID Application identity for
team `5CB3KJH4XF` and a validated `branespace-notary` Keychain profile. Credentials
remain in Keychain; the disposable signing rehearsal is recorded below.
ADR-176 authenticates plugin
packages; its Registry publisher and signing service must not acquire authority
to replace the application, Python interpreter or native launcher.

The smallest next public delivery profile would use an explicitly selected,
immutable macOS release, signed with the owner's Apple Developer ID and notarized
by Apple. Manual download and a small Bash bootstrap would deliver the same app
to the existing native installation, setup and update review. The existing
compatibility record and lock remain the release identity and compatibility
authority; a delivery listing only maps those coordinates to packaged bytes.

Developer ID is a requirement of this prebuilt macOS app profile, not of every
Homebrew installation. A source-built formula has a different build and trust
model. An official macOS cask distributing the prebuilt app must pass Gatekeeper
without bypassing system protections. Membership is therefore not a prerequisite
for developing a future formula. See [Homebrew's package distinction and
Gatekeeper requirements](https://docs.brew.sh/Acceptable-Casks) and
[its formula/cask trust models](https://docs.brew.sh/Homebrew-Security-and-Supply-Chain#casks-have-a-different-trust-model).

#### Approved trust and ownership

1. The owner chooses the Developer ID team and controls signing credentials.
   A release workflow signs only reviewed, frozen inputs; a public website,
   Registry submission or plugin signer cannot request arbitrary application
   signing. The public Team ID and bundle identifier are pinned in the reviewed
   installer source. Private keys remain in the signing environment.
2. Authenticate the app before executing any of its Python, native helpers or
   self-verification code. On macOS, require Apple's certificate chain, the
   pinned team and app identifier, complete resource/code integrity and successful
   Gatekeeper assessment. Check the exact requested release coordinates and
   archive digest as well. An ad-hoc signature, any other valid developer, or a
   self-reported compatibility digest is insufficient.
3. The first bootstrap script is obtained through the official HTTPS website.
   That website and the script are initial trust inputs: a malicious replacement
   script could remove its own checks. A checksum obtained from the same
   compromised location does not solve this. Document that limitation rather
   than claim independent bootstrap authentication or protection against a
   compromised website. A previously trusted verifier or independently supplied
   digest is needed for stronger bootstrap assurance.
4. Start with explicit version selection. No unattended application updater,
   automatic downgrade, or claim of signed channel freshness is introduced.
   Authenticated automated release discovery, if added later, needs its own
   application release root and a standard updater implementation. Do not reuse
   the plugin Registry root or implement TUF in shell. Native signatures alone
   do not establish that a release is the newest one.
5. Acquisition grants no service, pairing, provider, storage migration or plugin
   permission. After authentication, the existing native installer owns copying
   or replacement and the existing setup/storage review owns activation. The
   first profile retains the current personal app path and rejects conflicting
   ownership. Package-manager support must establish its update owner before
   that channel ships; the script must not overwrite another manager's files.

The durable change is a bounded ADR-162 amendment admitting a separate
application acquisition authority before its existing trusted-local replacement
boundary. ADR-176 retains plugin-only scope. Apply the register, security guidance
and executable boundary checks together with the amendment. A new numbered
ADR is unnecessary: the concrete consumer and durable trust choice are clear,
but this is a bounded extension of the existing installed-runtime owner, not a
new kernel or general package-management authority.

#### Signing the actual runtime

The retained R&D app contains 244,560,603 payload bytes and 142 Mach-O files:
one native launcher, 90 Python/runtime files and 51 dependency images. It also
contains Python.app and Tcl/Tk frameworks. There is no Node executable in this
observed bundle. Its existing signatures are not a public distribution signature.
Both ordinary and unsandboxed `security find-identity -v -p codesigning` found
zero usable identities on this Mac during that initial probe. The owner then
activated Apple Developer Program membership and created the identity recorded
above. The later rehearsal distinguishes loadable code from a build-only object.

Use an explicit inventory and sign nested items inside out, then seal the app.
Apple warns against `codesign --deep` for signing because components can require
different entitlements and code outside standard locations may be missed. The
current runtime under Resources needs that explicit treatment and a notarization
rehearsal; successful resource sealing alone does not qualify its layout.
See [Apple's distribution signing guidance](https://developer.apple.com/documentation/xcode/creating-distribution-signed-code-for-the-mac/).

Keep the native launcher hardened without interpreter exceptions. Review the
Python entry processes separately: Apple's default library validation permits
Apple-signed libraries or libraries from the same team, which conflicts with
independently supplied native plugin dependencies. The proposed interpreter
profile permits the narrowly placed `disable-library-validation` entitlement
where the supported plugin loading path actually needs it. This does not admit
new dependency installation behavior or sandbox plugins. JIT, unsigned executable
memory, DYLD injection and debugging exceptions are not blanket defaults; any
needed exception requires a concrete runtime probe. See [Apple's library
validation contract](https://developer.apple.com/documentation/bundleresources/entitlements/com.apple.security.cs.disable-library-validation).

Signing changes native bytes. Preserve upstream provenance while producing
derived, signed dependency records before final runtime inventories and exact
artifact digests; never attribute transformed bytes to upstream wheel hashes.
The current wheel-normalization path already records such transformations.
Keep the pure-Python Core wheel and its exact installed-file checks intact.
The builder now derives bundle version fields from the selected release's
coordinates before signing. App resource sealing follows all content changes;
notarization/stapling and the final container follow Apple's packaging sequence.
The final downloadable bytes receive their own digest after those operations.
See [Apple's packaging guidance](https://developer.apple.com/documentation/xcode/packaging-mac-software-for-distribution).

The proposed initial container is a signed, notarized disk image with a stapled
ticket. It avoids extracting arbitrary archive paths in a shell script and allows
a read-only mount. Validate both the container and contained app, including the
expected identity, before launch. Keep mounted/staged material available through
the native install/update handoff; cleanup must not interrupt a still-running
installer. Offline assessment and a clean-machine first launch remain empirical
gates, not promises established by stapling alone.

#### Hosting and staged implementation

Reuse the existing website Worker for installer paths. Store large versioned
artifacts in a separate application-release R2 bucket, with separate staging and
production resources and no plugin publisher/signing binding. Worker Static
Assets have a [25 MiB per-file limit](https://developers.cloudflare.com/workers/platform/limits/).
The corrected disposable container is approximately 164 MB; R2 is the proposed
binary delivery store, not a new runtime database or compatibility authority.

Serve only explicitly mapped release keys through a download-only handler with
streaming responses, correct content types, lengths and ordinary 404s. Do not
turn missing installer/artifact paths into the site's HTML fallback. Publication
must refuse replacement of existing release coordinates with different bytes.
That publish policy is not a claim that R2 objects are inherently immutable.
Production DNS, public artifacts and package-manager publication remain separate
owner-authorized rollout steps. Existing website design changes stay untouched.

The focused implementation order is:

1. Finish the bundled CLI entry point and release-version metadata. Exercise
   direct invocation, symlinks, spaces, relocation and a fresh shell without a
   system Python prerequisite; do not edit shell profiles silently.
2. Prepare the signing inventory and narrowly scoped entitlements. Rehearse with
   the owner's Developer ID, then notarize disposable artifacts only with the
   required credential access and permission to submit those bytes to Apple.
3. Build the macOS Bash download/verification flow against disposable fixtures.
   Reject wrong identity/version/architecture, changed resources, missing or
   partial downloads and non-app responses before any candidate code runs.
4. Add the isolated staging delivery route and perform the complete disposable
   download → install → onboarding → login startup → explicit update rehearsal.
   Keep database selection and provider admission unchanged.
5. Seek release qualification only after the integrated rehearsal passes and its
   duration/scope are approved. Freeze, finalize signed bytes and qualify once;
   a source defect returns to R&D. Linux, Windows and package managers reuse the
   release coordinates and lifecycle, with their own platform trust enrollment.

The simpler alternative is continued local transfer of operator-trusted bundles,
which is useful for R&D but does not meet public frictionless installation.
A separate TUF application repository from the outset would add signed release
freshness, expiry and root rotation, but still needs a trusted first verifier on a
Mac without Python. It is not justified by the first explicit-version installer;
do not silently claim those guarantees for the smaller proposal.

#### Disposable resource-sealing probe

Evidence is local and non-canonical at
`/private/tmp/branespace-delivery-20261014/{probe.py,result.json,*.log}`.
The probe copied the previously trusted R&D app without executing it. Strict
recursive signature verification rejected the original unsealed bundle. A new
ad-hoc outer seal passed that check; adding one space to `desktop.json` then
failed with a resource-integrity error. The original resource remained unchanged.
No `--deep` signing was used. This establishes resource tamper detection only:
ad-hoc sealing neither authenticates Branespace nor proves notarization,
Gatekeeper acceptance, hardened-runtime plugin loading or release qualification.

### Bundled terminal launcher (R&D, 2026-10-14)

App assembly now includes `Contents/MacOS/BranespaceCLI`. This small native entry
point locates its own executable through symlinks and executes the adjacent
bundled Python with `-I -B -m branespace`, forwarding arguments directly. It
preserves the caller's working directory, terminal streams, process identity and
exit status. It never searches PATH for a replacement interpreter. Copying the
launcher out of its bundle or removing its runtime produces an actionable error.
The existing Python entry point still owns bundled TLS setup and CLI behavior.

The first implementation used lowercase `branespace` beside the graphical
`Branespace` executable. The signing rehearsal below exposed their collision on
a case-insensitive volume and replaced the internal CLI filename. A user-facing
`branespace` symlink can still target the distinct native CLI.

Packaging verification now uses this command for exact installed-release
verification before and after relocation. This adds no download trust and does
not install a command into the real user's PATH or edit shell profiles; the
download/bootstrap work must provide explicit, ownership-aware CLI integration.

Six native regression cases cover argument boundaries (including empty, Unicode
and shell-like values), terminal IO/exit status, relative symlink chains, app
relocation, process replacement/termination, a missing runtime and a copied
launcher. The packaging, TLS and desktop architecture checks passed together:

```sh
.venv/bin/python -m unittest \
  tests.unit.release.web_shell_distribution.test_desktop_app \
  tests.unit.app.desktop.test_tls \
  tests.architecture.application.test_desktop_service_boundary -v
# 24 passed in 1.306 seconds.

.venv/bin/ruff check tools/web_shell/distribution/desktop_app.py \
  tests/unit/release/web_shell_distribution/test_desktop_app.py
.venv/bin/ruff format --check tools/web_shell/distribution/desktop_app.py \
  tests/unit/release/web_shell_distribution/test_desktop_app.py
.venv/bin/python tools/repository/test_tiers.py validate
# 18,701 discovered tests; inventory validation only, not suite execution.
```

The real-runtime rehearsal is retained at
`/private/tmp/branespace-cli-20261014/{rehearse.py,result.json,*.log}`. Only the new
native command was compiled into a copy of the existing disposable app; no Core,
Shell, dependency or compatibility artifact was rebuilt. A fresh `zsh -f` in an
unrelated directory resolved a temporary `branespace` symlink with no Python in
PATH. Help and exact installed-release verification passed even with an invalid
`PYTHONHOME` and a `PYTHONPATH` containing a deliberately failing fake Branespace
module. Invalid arguments returned exit 2. The relocated app worked through an
updated symlink. The disposable user home stayed empty and no instance was
created. No real user command, service, shell configuration or database changed.

The challenge pass checked that the launcher neither invokes a shell for user
arguments nor introduces a parent process that could absorb termination. The
failure-path tests establish that it does not fall back to an ambient Python.
Scoped structure checks passed for distribution tools, their tests, this
documentation directory and repository tooling. The existing approved test-tier
manifest size exception remains unchanged. This is focused R&D evidence, not a clean-machine,
signed-download, public installation or release-qualification result.

### Exact macOS acquisition bootstrap (R&D, 2026-10-14)

`tools/web_shell/delivery/macos_installer.py` now renders a Bash bootstrap for
one explicit release, image URL, image digest and owner-supplied Apple Team ID.
It publishes nothing and refuses to replace an existing script. It requires a
regular, single-link image, bounds its size and detects changes during hashing.
The new `macos_release.py` projects packaging labels from the existing authenticated
compatibility record and the lock it binds. It does not replace the complete
installed-release verifier. App assembly now requires `--bundle-build`; Info.plist
retains the full prerelease version, target architecture/OS and compatibility
digest alongside Apple's numeric version fields.

The bootstrap uses OS tools only. Before any candidate code runs, it checks the
exact host, downloaded bytes, Developer ID certificate chain and pinned team,
container/app identifiers, sealed resources, Gatekeeper's notarized acceptance
and signed release coordinates. It mounts the authenticated image read-only and
waits for the native installer to close before detaching. An uncertain detach
retains temporary files and reports their location. `--verify-only` performs the
checks without opening the app; `--image /absolute/file.dmg` verifies a local copy.
Neither option bypasses authentication. Downloading ignores ambient curl config,
requires HTTPS/HTTP 200, follows no redirects and bounds transfer time and size.

The bootstrap currently enforces the exact OS version and architecture already
declared by the release's compatibility envelope. It does not silently turn a
single-host rehearsal into all-macOS compatibility. Widening that release policy
remains necessary before broad public distribution; database choice is unaffected.
No real user's PATH, service, app installation, pairing or storage changed.

Fourteen new test methods exercise labels and the shell workflow. Test copies
replace native verification/mount/launch commands with inert fixtures; those
tests prove ordering and rejection behavior, not Apple's signature enforcement.
Cases include changed bytes, wrong identity/coordinates, disabled Gatekeeper,
wrong host, partial downloads, redirects, missing apps and uncertain cleanup.
Together with existing packaging, desktop boundaries and ADR governance:

```sh
.venv/bin/python -m unittest \
  tests.unit.release.web_shell_delivery.test_macos_delivery \
  tests.unit.release.web_shell_distribution.test_desktop_app \
  tests.architecture.application.test_desktop_service_boundary \
  tests.architecture.repository.test_project_metadata.AcceptedBrowserShellBindingAdrTests \
  tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_current_decision_spine_contains_only_accepted_adrs \
  tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_current_decision_spine_is_the_complete_accepted_corpus \
  tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_normative_companions_are_exact_single_layer_and_status_bound \
  tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_superseded_adrs_have_reciprocal_metadata -v
# 45 passed in 15.617 seconds; ADR-162's existing 300-line bound remains enforced.

.venv/bin/ruff check tools/web_shell/delivery tools/web_shell/distribution/desktop_app.py \
  tests/unit/release/web_shell_delivery tests/unit/release/web_shell_distribution/test_desktop_app.py \
  tests/architecture/application/test_desktop_service_boundary.py
.venv/bin/ruff format --check tools/web_shell/delivery tools/web_shell/distribution/desktop_app.py \
  tests/unit/release/web_shell_delivery tests/unit/release/web_shell_distribution/test_desktop_app.py \
  tests/architecture/application/test_desktop_service_boundary.py
.venv/bin/python tools/repository/test_tiers.py validate
# Passed; 18,716 discovered tests. Inventory validation, not exhaustive execution.
```

The native negative probe is retained at
`/private/tmp/branespace-acquisition-20261014/{probe.py,result.json,*.log}`.
A tiny inert disk image received an ad-hoc seal. Native `codesign --verify --strict`
accepted its integrity, then the generated bootstrap stopped before mounting or
executing anything. The later positive signing rehearsal found that this stop
was caused by malformed inline requirement syntax, so it did not establish the
previously claimed pinned-identity rejection. That syntax is now fixed; the
same ad-hoc image is used in the corrected native negative check below. No new
identity or private key was created by that earlier probe. Native `plutil` also
confirmed the Gatekeeper plist field paths against a separate format fixture.
The earlier resource-sealing probe separately demonstrated rejection after
changing a sealed app resource.

The challenge pass checked authentication before parsing/mounting, exact release
binding, download configuration, and cleanup after uncertain attachment. It led
to explicit curl-configuration suppression and retention on failed detachment.
Scoped structure checks passed for delivery/distribution tools and tests,
desktop architecture tests, affected ADR/platform folders and repository tooling;
the existing test-tier manifest exception was unchanged. `git diff --check` passed.
At that point, actual Developer ID/notarized acceptance, offline first launch,
signing inventory and interpreter entitlements were untested. No staging release
route/R2 object, public download, release repin or canonical qualification
artifact was produced.
That acquisition-bootstrap slice left staging delivery for the next step below.
Full download/install/setup/update rehearsal and qualification remain later gates.

### Isolated application delivery (R&D, 2026-10-14)

The sibling web repository now routes exact application downloads through the
existing Site staging Worker and a separate private R2 bucket,
`branespace-app-releases-staging`. The plugin Registry has no binding to that
bucket. A small deployment map binds each version/OS/architecture/build path to
a content-addressed object, expected SHA-256 and size. GET streams matching bytes;
HEAD reads only object metadata. A missing or mismatched mapped object returns
503. Unknown installer paths return plain-text 404 instead of the site's HTML
fallback. No upload endpoint, automatic release discovery or update is added.

The handler uses R2's stored, upload-verified checksum. Conditional object puts
were rehearsed and refused replacement. These checks do not make R2 inherently
immutable or authorize a release: future publication must preserve existing
coordinates, complete signing/notarization before hashing final bytes, and review
the map before deployment. The application release publication workflow remains
unfinished. The checked-in configuration and final live staging map are empty.

Verification in the isolated web checkout:

```sh
node --test apps/site/tests/launch-mode.test.cjs
# 18 passed, covering existing presentation behavior and download failures.
./node_modules/.bin/tsc --noEmit --strict --target ES2022 --lib ES2022,DOM --module ESNext --moduleResolution Bundler --skipLibCheck apps/site/src/worker/index.ts apps/site/src/worker/downloads.ts apps/site/src/worker/html.d.ts
node apps/site/scripts/verify-downloads.mjs
# Strict typecheck and five disposable local R2 checks passed.
```

A remote rehearsal uploaded only 95 bytes of inert text, checked conditional
replacement refusal, then exercised HTTP GET/HEAD, complete Range responses,
wrong methods and unknown/query paths. The map and owned object were removed
afterwards. Staging's final Worker version is
`4042b868-2cef-41c1-84eb-d9f6629d5f44`. Existing site assets were retained;
staging homepage/OAuth hashes and production deployment/homepage hashes were
unchanged. No frontend design work was included. Private observations and operator
scripts are retained at `/private/tmp/branespace-download-staging-20261014/`.

This establishes delivery behavior only. No signed application was hosted or
executed, no installed user's service or data changed, and no release artifact,
dependent-repository repin or canonical qualification evidence was generated.
At that point Apple activation was pending and real Developer ID acceptance,
notarization and the complete integrated workflow were unrun. The later signing
rehearsal follows below. The web repository's `docs/CLOUDFLARE_DEPLOYMENT.md`
records the mapping contract and focused rehearsal procedure.

### Developer ID rehearsal and packaging corrections (R&D, 2026-10-14)

The owner completed enrollment, created a Developer ID Application certificate
and stored notarization credentials in the `branespace-notary` Keychain profile.
Native identity discovery and authenticated notarization history both succeeded.
No credentials were exported or added to repository configuration. Disposable
scripts, inventories, reports and failed inputs are retained under
`/private/tmp/branespace-signing-20261014/`; they are not canonical release evidence.

Three defects were found through real packaging and Apple interfaces:

1. `Branespace` and `branespace` were the same file on this Mac's case-insensitive
   volume. Compiling the CLI overwrote the graphical launcher. The CLI now uses
   `BranespaceCLI`; a regression checks that complete assembly and relocation
   preserve both executables and the Info.plist target. It fails against the
   previous builder. Both current launchers were compiled into the disposable
   copy, and the signed graphical installer visibly opened and quit successfully.
   No installation or instance action was selected.
2. `codesign -R` needs a leading `=` for inline requirement text. Without it,
   codesign interpreted the expression as a filename. Both bootstrap checks now
   use the correct syntax. A regression compiles the actual generated arguments
   with native `csreq`. Native verification accepts the owner-signed app and
   rejects the wrong team, an ad-hoc image and a changed sealed resource. The
   earlier ad-hoc negative claim is corrected above.
3. Apple's first submission rejected the Python build-only object
   `lib/python3.14/config-3.14-darwin/python.o` as unsigned and lacking a timestamp.
   The pinned Python Makefile uses it to rebuild the interpreter; the standalone
   runtime does not need it. Extraction now omits `.o` files alongside the
   already omitted static archives. Its regression preserves runtime files,
   configuration and licenses while rejecting build objects. The rejected image,
   object and Apple report remain available. Native dependency operations and
   exact Core verification passed after the object was removed from the copy.

The rehearsal explicitly signed 142 loadable native images inside out, followed
by Python.app, Tcl/Tk frameworks and the outer app. It used secure timestamps and
the hardened runtime, with no recursive `--deep` signing. Native verification
checked every image's owner team and signature, then the app's complete seal and
its pinned bundle identifier. The disk image has its own pinned identifier.

The interpreter experiment first used no exceptions: bundled native imports and
operations passed, while a deliberately ad-hoc external library was rejected
for a different Team ID. Adding only `disable-library-validation` to the nested
Python.app interpreter allowed that inert library to return 42, including in a
fresh interpreter child. The graphical launcher, CLI and `bin/python3.14` stub
retain empty entitlements. No JIT, unsigned executable memory, DYLD or debugger
exception was needed. This is evidence about native library loading, not plugin
sandboxing or blanket permission to install unreviewed dependencies.

Apple submission `1d753ba8-d708-41e6-a957-2a405f6b3655` is `Invalid`; its only
reported problems concern the build object. Corrected submission
`67e2b7ab-fd67-4071-93c7-a465f2d0fc50` is awaiting Apple's result. Neither submission
is a public release. The corrected pre-stapling image is 163,601,591 bytes.

Focused verification:

```sh
.venv/bin/python -m unittest tests.unit.release.web_shell_distribution.test_desktop_app -v
# 14 passed in 1.727 seconds, including real compiled CLI cases.
.venv/bin/python -m unittest tests.unit.release.web_shell_distribution.test_desktop_runtime -v
# 11 passed in 0.168 seconds outside the sandbox.
.venv/bin/python -m unittest tests.unit.release.web_shell_delivery.test_macos_delivery -v
# 15 passed in 15.530 seconds, including native requirement compilation.
.venv/bin/python -m unittest tests.architecture.application.test_desktop_service_boundary -v
# 6 passed in 0.003 seconds.
.venv/bin/python tools/repository/test_tiers.py validate
# 18,719 discovered tests; inventory validation only.
```

The runtime diagnostic test initially failed under sandbox process restrictions;
the same 11 tests passed outside it. An initial combined delivery test command
also named a nonexistent architecture module; the corrected commands above
passed. Ruff checks/formatting, Bash syntax and scoped structure checks passed.
The 37-source/14-directory structure check reported no errors and two existing
size warnings in unchanged files. The existing manifest exception is unchanged.

The challenge pass exposed limitations in mock-only command checks and CLI-only
packaging tests; actual signing, native requirement compilation and the GUI
rehearsal now cover those gaps. This copy intentionally retains an earlier R&D
Core/Shell release with Core pin `094323a26259c8defcc05dfe44f6d298e4439323`.
Current native launchers were added; the pure-Python Core files and exact Core
wheel remained unchanged. Its pre-signing runtime/dependency inventories are
retained as inputs, not misrepresented as final signed-byte provenance. Derived
signed dependency records and final runtime inventories were still outstanding
at this rehearsal; the following R&D slice addresses runtime preparation.
No compatibility lock was regenerated, dependent repository repinned,
installed service changed or public artifact
published. Clean-machine, Intel, offline and complete staged installation/update
checks remain outstanding.

#### Signed dependency provenance (R&D, 2026-10-14)

The manually signed rehearsal exposed a concrete provenance defect: signing
`pydantic_core` changed its native library bytes after the upstream wheel's
RECORD had been installed. The retained before-check in
`/private/tmp/branespace-signed-inputs-20261014/before.json` records that mismatch.
The existing runtime preparation path now signs the extracted PSF runtime
before installing dependencies, and signs native wheel contents before creating
derived archives, updating their RECORDs and installing them offline. Original
archives and lock hashes remain unchanged; derived archives have their own
hashes and are not attributed to the upstream download URL. Pure Python wheels,
including Core, remain byte-exact.

Optional `--signing-identity` and `--signing-team-id` arguments select an exact
public certificate fingerprint and expected Apple team. Each signing operation
verifies the Developer ID chain/team, strict integrity across architectures,
hardened runtime, secure timestamp and exact entitlements. Only the nested
Python.app interpreter receives `disable-library-validation`; other images have
empty entitlements. The final runtime inventory is captured after signing and
dependency installation. Its `packages` retain upstream hashes, while
`installed_packages` identify the actual derived installation inputs.

The first native probe found that the isolated build HOME hid the operator's
Keychain from codesign. The failed diagnostic is preserved. Only native codesign
commands now receive the operator's HOME; runtime probes and dependency tools
retain their isolated HOME and minimal environment. No key or password is read,
exported or recorded.

A controlled native wheel was signed with the configured Developer ID, repacked,
installed with pip offline and checked against its derived archive and installed
RECORD. The hardened bundled interpreter loaded its library and returned 42.
Changing the installed library afterward was rejected. Private inputs, the
changed negative fixture and result are retained under
`/private/tmp/branespace-signed-inputs-20261014/wheel-rehearsal`.

The full preparation rehearsal then reused the existing portability fixture's
immutable inputs, with Core source `b27e22e26d5d5fc36a5438572611a7990ee3441a` and
plugin source `a6c374ecce7813a8f25a7bb2785bf16ef7623b2f`. It signed 89 Python images
and 51 native images across eight dependency wheels, installed all 28 packages
offline and passed strict installed RECORD validation. Interpreter identity,
Tcl, TLS defaults and the entire final inventory survived relocation. Actual
Pydantic conversion, NumPy calculation, Pillow JPEG encoding/decoding,
cryptography hashing, USearch indexing/search and SQLite operations passed.
All input wheel hashes and the pure-Python Core archive remained unchanged.
The private `signed-runtime-result.json` and runtime inventory retain the facts;
neither marks the output publication-eligible or release-qualified.

Focused regression and boundary verification:

```sh
.venv/bin/python -B /private/tmp/branespace-signed-inputs-20261014/prepare_signed_runtime.py
# Disposable full runtime preparation and native operations passed.
.venv/bin/python -m unittest \
  tests.unit.release.web_shell_distribution.test_desktop_runtime \
  tests.unit.release.web_shell_distribution.test_macos_wheels \
  tests.unit.release.web_shell_distribution.test_desktop_dependencies \
  tests.architecture.application.test_desktop_service_boundary -v
# 41 passed in 0.327 seconds, outside the sandbox for native process probes.
.venv/bin/python tools/repository/test_tiers.py validate
# 18,726 discovered tests; inventory validation only, not suite execution.
```

The challenge pass checked post-signing hashes, untouched upstream inputs,
failure before output publication, pure-Python preservation, Keychain environment
scope and confinement of interpreter exceptions. Seven new regressions cover
these signing boundaries. Ruff and scoped structure checks passed; the latter
reported 37 sources, 14 directories, no errors and the same two pre-existing size
warnings. No new source file, architecture boundary or release authority was
introduced. App/container signing integration, accepted-ticket verification and
the complete staged installation/update rehearsal remain separate work. Apple's
corrected submission above still reported `In Progress` at this closeout; no
duplicate was submitted and no ticket was stapled. Release qualification was
not entered, and no installed instance, source pin or canonical artifact changed.

#### App sealing and disk-image preparation (R&D, 2026-10-14)

The next slice completes local app/container packaging while the earlier Apple
submission remains pending. `tools/web_shell/delivery/macos_package.py` consumes
an assembled app, an explicit compatibility digest/build number and the exact
Developer ID reference. It checks the release coordinates and prepared runtime,
captures a private copy, verifies the existing native signatures and entitlement
profiles, then signs only the two launchers and the outer app. Recursive signing
is never used. The prepared runtime and all resource bytes remain unchanged.

It creates a compressed read-only HFS+ disk image, signs its pinned
`ai.branespace.desktop.diskimage` identity with a secure timestamp, verifies both
the native signature and image checksum, and verifies the relocated app. A new
output directory is reserved exclusively only after success. Inputs are never
replaced; bounded native commands and failures retain private diagnostics. The
output contains the app, image and an R&D record with explicit
`notarization: not_submitted`, `publication_eligible: false` and
`release_qualified: false`. This tool does not submit notarization or publish an
artifact. Stapling later changes the image digest and therefore precedes final
bootstrap rendering.

Inspection exposed a missing app-assembly check: the runtime marker was matched
to starter requirements, but its recorded files were not compared with the
actual tree. A focused regression failed against the previous implementation.
Assembly and verification now compare the prepared file bytes and modes without
normalizing away a mismatch. The package stage also checks that neither sealing
nor verification changed the copied resources. Full payload inventories include
every file, even a resource named `desktop-runtime.json`; only the runtime's own
self-describing inventory omits itself.

The disposable rehearsal under `/private/tmp/branespace-package-20261014`
assembled current native launchers around the previously signed runtime and the
unchanged Core/Shell inputs described above. The resulting image is 93,485,952
bytes, with SHA-256
`8b7f9fe9880eba244722844f406acad0c15b325337ebfea28ff00f1eba78303a` before any
notarization or stapling. Native verification rejected both a different team and
a different image identifier. The actual image was mounted read-only; its full
app inventory matched the signed build, all 28 installed package RECORDs matched
their exact original/derived archives, and the bundled CLI verified the exact
release without creating an instance. The mount detached successfully. The
initial mounted-check harness attempted to mutate an immutable wheelhouse
snapshot; it detached on failure. Its diagnostics were retained, the harness
was corrected, and the same unmodified image passed the repeated check.

```sh
.venv/bin/python -B /private/tmp/branespace-package-20261014/rehearse.py
.venv/bin/python -B /private/tmp/branespace-package-20261014/verify_mount.py
# Disposable signed package and read-only mounted verification passed.
.venv/bin/python -m unittest \
  tests.unit.release.web_shell_distribution.test_desktop_app \
  tests.unit.release.web_shell_distribution.test_desktop_runtime \
  tests.unit.release.web_shell_distribution.test_macos_wheels \
  tests.unit.release.web_shell_delivery.test_macos_package \
  tests.unit.release.web_shell_delivery.test_macos_delivery \
  tests.architecture.application.test_desktop_service_boundary -v
# 71 passed in 17.796 seconds, including native launcher/requirement checks.
.venv/bin/python tools/repository/test_tiers.py validate
# 18,738 discovered tests; discovery validation only.
```

The challenge pass covered immutable input capture, failure before publication,
runtime-signature checks before local build verification, complete resource
preservation, existing-output refusal and the actual mounted image. Twelve new
regressions cover the changed behavior. Ruff and the scoped structure check
passed: 39 sources, 14 directories, no errors and the same two existing size
warnings. Local build verification is separate from public acquisition: the
download bootstrap still requires Gatekeeper notarization acceptance before
running downloaded code. The earlier Apple submission remains the only pending
job; this new disposable image was not submitted. Accepted-ticket/stapling,
Gatekeeper-positive, clean-machine, Intel and complete staged install/update
checks remain outstanding. No canonical release was rebuilt or published.

## Linux login startup — focused R&D, 2026-10-15

The same `shell service install/start/open/status/stop/remove/run` commands now
select a systemd **user** service on Linux. They retain the same prepared-instance
and exact-release checks, local control protocol, quiet runner and durable retry
hold. No kernel, plugin contract, browser authority or storage admission changes.
The macOS native-app and bundle-replacement commands remain macOS-only.

This first Linux implementation requires a non-root user, systemd user services
with logind, and the default `~/.config` location (unset or empty
`XDG_CONFIG_HOME` also selects that default). It rejects an enabled user-lingering
profile at registration, explicit start and automatic runner entry, and never
changes that OS setting. A boot-before-login deployment belongs to ADR-174.
It does not install systemd on hosts that use another service manager.

Each unit lives at
`~/.config/systemd/user/ai.branespace.desktop.<home-hash>.service` and joins the
user manager's `default.target`. Private selection and state live under
`~/.local/state/branespace/desktop/<label>/`. Stop retains login enablement;
remove disables and deletes only the owned registration, selection and status.
It retains the entire instance home, artifacts and browser bindings. A unit
disabled outside Branespace stays disabled during an ordinary explicit start;
status reports that distinction.

Paths are literal systemd arguments, without a shell. Percent specifiers and
quoting are escaped; environment expansion is disabled for the command. The
native client selects only the current user's local bus. Changed unit bytes,
another loaded fragment, drop-ins or a stale loaded definition refuse ordinary
operations. Native commands discard diagnostics rather than expose possible
launch material. Runtime readiness still requires the existing protected local
control response and runner lock; service-manager acceptance alone is insufficient.

Known startup/child-recovery failures stop through the existing retained runner
hold. Native failed-exec/crash recovery is also bounded to three starts per
minute. Explicit retry resets both budgets. The supervisor receives the initial
termination signal; systemd is configured not to force-kill remaining children.
Start and confirmed shutdown require an empty process group, including when
systemd labels a unit `inactive`. An unsettled stop preserves the registration
and data for inspection.

The implementation follows the systemd project's distributed
[service command and restart semantics](https://manpages.debian.org/trixie/systemd/systemd.service.5.en.html),
[execution environment rules](https://manpages.debian.org/trixie/systemd/systemd.exec.5.en.html)
and [termination semantics](https://manpages.debian.org/trixie/systemd/systemd.kill.5.en.html).

### Observed behavior and limits

A disposable Debian 13 container ran systemd 257 and Python 3.14.7 on Linux
aarch64, with no network or host mounts. It had its own cgroup namespace and a
temporary non-root account; booting the test manager required `SYS_ADMIN` inside
that container. No host login service or existing database container was changed.
This is a service-manager experiment, not an isolation guarantee or a desktop
login/reboot test.

The real CLI runner and local control socket were exercised with a **synthetic
runtime**. Observations included:

- background start and duplicate start retaining the same PID and origin;
- literal instance paths containing spaces, dollar signs, percent signs, quotes
  and a backslash;
- enabled startup after restarting the actual user manager;
- three forced outer crashes stopping automatic recovery, followed by explicit
  successful retry;
- graceful stop retaining login enablement, and known startup failure retaining
  its attention hold across a subsequent native start;
- disabled startup remaining disabled across explicit stop/start;
- an actual loaded drop-in being refused; and
- removal retaining the same installation identity, sentinel data and empty
  database directory.

The synthetic hook was then disabled. The real CLI rejected deliberately
unavailable release inputs, quietly recorded `startup_failed`, and created no
database. Positive installed-release verification was not replaced by this
negative scenario. The subsequent installed Core/Shell rehearsal below extends
this evidence; it does not turn the synthetic scenario into an installed one.

The first harness failed because its Python `.pth` import ran before shared
dependencies were available. Moving the test-only hook to `sitecustomize`
resolved that fixture issue. The native exercise then found a product defect:
systemd can garbage-collect a disabled, stopped unit before `reset-failed`.
Explicit start now admits that case only after re-observing the correct loaded,
inactive, empty unit. A regression covers the refusal cases too.

A separate adversarial probe left an uncooperative synthetic child after the
runner exited. systemd reported `inactive/dead`, PID zero, **but a populated
process group**. Branespace refused both removal and another start, retained the
registration, and did not kill the child. The test harness then explicitly
cleaned up its own child and removed the registration. This validates the
empty-group check rather than inferring settlement from a stopped main PID.

Private fixture source, failure state and observations are retained under
`/private/tmp/branespace-linux-startup-20261015/`. Focused checks:

```sh
.venv/bin/python -m unittest \
  tests.unit.app.desktop.test_systemd \
  tests.unit.app.desktop.test_selection \
  tests.unit.app.desktop.test_management \
  tests.unit.app.desktop.test_cli \
  tests.unit.app.desktop.test_runner \
  tests.unit.app.desktop.test_app_update \
  tests.unit.app.desktop.test_replacement \
  tests.architecture.application.test_desktop_service_boundary -q
# 74 tests passed on macOS.
```

The first five modules also passed under the actual Linux interpreter: 42 tests.
Discovery-only validation accounts for 18,749 tests in 1,620 modules; it does not
execute those suites. Ruff, diff checks and scoped directory/source-size checks
also passed. No release input was repinned, artifact rebuilt, compatibility lock
regenerated or qualification claim advanced for this service change.

### Installed Linux Core/Shell and binding recovery — R&D, 2026-10-15

A second disposable container used an actual wheel-installed Core from frozen
commit `f6ea7d290db1753915dc75968336a1d2489553ab` and the actual Web Shell built
on Linux. The container ran Debian 13, LinuxKit `7.0.14-linuxkit`, aarch64,
glibc 2.41, CPython 3.14.7 and systemd 257. Node 24.16.0/npm 11.13.0 were build
tools only. The installed runtime needed neither Node nor a source checkout.
Networking was disconnected before the lifecycle checks. There were no host
mounts or host credentials. The test account was non-root, with lingering off.

The immutable-input and current-host runtime verifier ran unchanged. The private
fixture explicitly records that public host, dependency/legal and release
qualification gates have **not** passed. No canonical compatibility lock was
repinned and no release artifact was published. The historic public contract
still selects macOS/Safari; a private runtime fixture is not evidence that this
contract admits a public Linux release.

Observed through the installed runtime, real loopback HTTP and systemd:

1. Exact Core-wheel, Shell archive, manifest, compatibility and host verification
   passed before startup. The actual built Shell HTML was served successfully.
2. Explicit SQLite initialization and pairing established one durable binding.
   A cryptographic HTTP client completed ECDSA plus launch-presenter HMAC
   registration, then renewed access without a bearer. Its private key and
   process credentials stayed in memory and were not written to diagnostics.
3. Attempting service installation while the foreground instance owned the
   runtime was refused. After settled foreground shutdown, native service
   installation started the same home and origin; duplicate Start kept its PID.
4. The same binding renewed access after foreground-to-service handover,
   an actual Core-child crash, a full service Stop/Start and a restart of the
   systemd user manager. Core-child recovery retained the outer service PID;
   native login registration restarted the complete installed runtime.
5. A wrong-Origin renewal was refused. Service removal left no owned unit,
   saved selection or Core/Shell process. The retained database had one active
   binding and one registration event, passed `PRAGMA integrity_check`, and
   retained the installation identity and origin.

The first attempts exposed fixture issues, retained separately: the build copy
omitted the release-version source file; the older container lacked the TUF,
securesystemslib and urllib3 dependencies; and the HTTP test client shadowed its
imported module. The fixture was corrected, dependencies were supplied offline
from the existing cache, and the exact workflow was rerun. Product source and
its verifier were not changed to make the scenario pass.

Private inputs, failed-attempt logs, the successful nine-check log and
content-free durable-state observations are retained under
`/private/tmp/branespace-linux-installed-20261015`. The successful commands were:

```sh
.venv/bin/python -B /private/tmp/branespace-linux-installed-20261015/run_installed_probe.py
.venv/bin/python -B /private/tmp/branespace-linux-installed-20261015/closeout.py
```

The first returned zero after the real runtime/HTTP/native-manager workflow;
the second confirmed cleanup and removed only its disposable container.
This is focused installed-runtime R&D. It does not exercise a Linux browser's
IndexedDB/UI, graphical login, physical reboot, sleep/wake, Agent/model
operations, other databases, Linux distributions, x86_64 or Windows. The actual
Safari coordinate in the fixture is declared but was not exercised. The
inherited container dependencies are not a self-contained Linux distribution.

## Public runtime compatibility — owner approved 2026-10-15

The installed rehearsal exposes a concrete delivery problem. Current runtime
admission compares Python, architecture and the exact OS version to the single
`qualified_host`. On Linux that OS version is the complete kernel release string.
It also requires the Node build platform/architecture to match the runtime.
The public builder separately admits only macOS and an exact Safari coordinate.
Consequently, ordinary OS updates can invalidate an otherwise unchanged installed
runtime, and public Linux/Windows packages cannot be prepared honestly under the
old first-public contract.

**Approved design; ADR-126 owns the decision:** keep exact artifact identity, but distinguish
the host observed during qualification from the hosts an authenticated release
explicitly supports. Apply this as a bounded ADR-126 amendment, with ADR-162's
acquisition/startup checks consuming that same policy. No new numbered ADR or
kernel abstraction is needed: both current owners already bind release identity,
supported envelopes and installed-runtime admission.

- Each release selects a closed, versioned runtime-support profile authenticated
  by its artifact/compatibility tuple. It binds the OS family, CPU architecture,
  bundled interpreter/dependencies and explicit supported OS bounds. Unknown,
  missing or malformed profile fields fail closed. No user setting may widen it.
- macOS and Windows bounds admit explicitly supported version/build ranges;
  ordinary security patches inside those bounds do not require repackaging.
  Windows client and Server targets remain explicit. Linux profiles additionally
  name the libc family and minimum ABI level, supported kernel bounds and the
  native service requirements. glibc does not imply musl support, and a container
  result does not qualify a desktop/login environment.
- Keep exact tested OS, browser, toolchain and hardware coordinates in evidence.
  Such observations do not themselves define or widen the admitted profile.
  Release qualification must substantiate the selected bounds. Numerical floors
  and claimed platform combinations remain unset until their inputs and native
  rehearsals justify them; this proposal grants no blanket platform support.
- Keep Core, Shell, plugin, runtime and dependency bytes exact. CPU-specific
  downloads remain distinct where native components require that. A database
  choice remains independent; each selected adapter retains its own admission
  and platform/deployment requirements under ADR-175.
- Record actual build-host coordinates without treating Node's build host as a
  runtime dependency. Browser support is separately declared and tested against
  the required WebCrypto, IndexedDB and transport features; the existing
  authenticated pairing and renewal protocol does not change.
- Introduce an explicit new record/manifest profile rather than reinterpreting
  existing v1 bytes. Existing records keep their exact-host checks. Installer,
  launcher, service and package-manager entrypoints must agree on admission and
  expose an actionable unsupported-host result without deleting or migrating
  an instance. Never fall back to another artifact, interpreter or database.

Alternatives are retaining exact-host rebuilds for every OS patch, or accepting
any host that reports Python 3.14. The former conflicts with dependable background
availability; the latter ignores native libraries and OS-service requirements.
Explicit supported bounds preserve a reviewable compatibility decision without
claiming that one tested machine represents every host.

Implementation updates the governing ADR/register and security wording,
closed schema/verifier invariants, builders and acquisition readers together.
Exercise admitted patch changes, unsupported major versions, architecture/libc
mismatches, malformed or unauthenticated profiles and unchanged legacy rejection
behavior before a disposable integrated installation. This changes runtime
admission, so the repository's Architecture Decision Workflow applies before
implementation. Release qualification and public publication remain separate.

The owner approved the policy on 2026-10-15; implementation is in progress.
A focused regression check confirmed that the
existing v1 verifier rejects macOS patch and Linux kernel patch changes. Its
archive/materialization test had incorrectly depended on the developer machine
still running the fixture's old OS; the test now supplies that exact host
explicitly, without replacing the admission check:

```sh
.venv/bin/python -m unittest tests.unit.app.runtime.test_web_shell_release_custody -q
# 5 tests passed in 2.469 seconds. Native process inspection required execution
# outside the filesystem sandbox; the original failing output was retained.
```

Ruff lint/format, diff and scoped structure checks passed. The explicit inventory
now contains 18,750 tests in 1,620 modules; discovery validated those identities
without executing the full suites. No qualification or browser-acceptance suite
was run for this checkpoint.

### V2 runtime admission implementation — R&D checkpoint, 2026-10-15

ADR-126 records the approved amendment; ADR-162 consumes it without changing its
browser companion. New `web_shell_compatibility.v2` records carry a closed
`envelope.support_profile`. New `web_shell_artifact_manifest.v2` manifests commit
to its canonical SHA-256 while retaining exact build, runtime, OS and browser
observations. V1 schemas and exact-host admission are unchanged. Core owns host
admission; the standalone Shell checks the digest field without importing Core
or executing profile data.

The explicit profile binds OS/CPU, exact CPython, browser features/version and
native service requirements. Numeric bounds are lower-inclusive, upper-exclusive.
Linux requires kernel bounds, observed loaded libc ABI and an installed systemd
minimum; user-manager availability and linger remain separate service checks.
The parser represents musl separately, but no musl detector is implemented:
unknown libc fails closed. Windows client/Server and version/build are distinct;
the Windows tests here supply facts, rather than exercising the VM.

Artifact/record builders accept an explicit v2 profile. Mac packaging projects
its bounds into signed labels and `LSMinimumSystemVersion`. The rendered Bash
bootstrap checks those same bounds before download and checks signed labels
before candidate execution. Legacy acquisition still requires the exact OS.
Node's authenticated build coordinates no longer become v2 runtime requirements.
Profile tampering fails at the selected record digest and the independent
commitment inside the selected Shell archive.

```sh
.venv/bin/python -m unittest \
  tests.unit.app.runtime.test_web_shell_release_custody \
  tests.unit.release.web_shell_distribution.test_web_shell_compatibility \
  tests.unit.release.web_shell_distribution.test_web_shell_artifact \
  tests.unit.release.web_shell_delivery.test_macos_delivery \
  tests.unit.release.web_shell_delivery.test_macos_package \
  tests.architecture.application.test_desktop_service_boundary \
  tests.architecture.repository.test_project_metadata.AcceptedBrowserShellBindingAdrTests -q
# 75 tests passed in 56.173 seconds. Native fixture process inspection required
# execution outside the filesystem sandbox. No release was deployed.
```

Log: `/private/tmp/branespace-support-final-focused-20261015.log`. Tests cover
archive/record construction and real verification with an admitted OS patch,
unchanged legacy rejection, exact interpreter checks, malformed profiles, numeric
bounds, CPU/libc/service mismatches, Windows client/Server separation, profile
tampering and rendered acquisition using inert native-command fixtures. The
installed-wheel identity helper remains mocked in the archive fixture as before;
this is not a complete installed rehearsal.

Native detector smokes observed this Mac as macOS 27.0.1/arm64/CPython 3.14.5 and
the existing Linux image as kernel 7.0.14-linuxkit/aarch64, loaded glibc 2.41,
systemd 257 and CPython 3.14.7. The Linux container had no network or host mounts,
a read-only filesystem and automatic removal. Admission and four unsupported
variants passed; its log is `/private/tmp/branespace-support-native-linux-20261015.log`.
All numerical ranges used here are disposable test inputs, not support claims.

An additional 61-test verifier/metadata run passed 56, exposing five existing
failures: three frozen dependency expectations, ADR-133's older closed-runtime
assertion and a required-section assertion for ADR-175. Their source/metadata
files are unchanged. Log: `/private/tmp/branespace-runtime-support-verifiers-20261015.log`.
The first v2 fixture correctly rejected Safari 18.6 against a 26.5 range; its
declared browser range was corrected before the final passing run.

Ruff, diff checks and changed source/test directory budgets passed. Two unchanged
legacy schemas exceed the skill's default 1,000-line limit: acceptance-audit-v1
(1,419) and compatibility-lock-v1 (1,092). Both new schemas are below the limit.
Discovery validated 18,762 test identities in 1,620 modules without running the
full product suites.

The frozen public candidate/lock pipeline still selects old Mac/Safari evidence.
It needs a separately evidenced v2 preparation path, including browser/ABI
observations and qualified bounds, before preparing new platform releases.
Safari remains the artifact schema's sole browser observation format. An installed
v2 integrated rehearsal and native Windows service/installer testing remain.
No canonical lock, release artifact or dependency pin was regenerated; no release
qualification or publication was performed. Apple's existing notarization request
remained `In Progress`.

### Explicit npm build targets — R&D checkpoint, 2026-10-15

The legal-evidence generator now accepts an explicit
`branespace.web_shell_legal_build_target.v2` through `LegalBundleSpec.build_target`
or `--build-target-json`. Its closed fields bind exact Node/npm versions, npm OS
and CPU names, and a Linux libc family. These are build coordinates, separate
from the installed Core runtime-support bounds above. Omitting the argument
preserves the legacy Mac target and its serialized materialization policy.

The new nested `branespace.npm_lock_materialization.v2` records can exclude
incompatible optional production packages as well as build dependencies. Every
coordinate remains in the inventory. A missing package must be dominated by an
incompatible optional root, with no mandatory edge from a retained package or
the project root. Shared descendants remain installed; an applicable optional
package cannot simply disappear. Linux libc selectors participate in this
decision. Exact replay reconstructs the records from the source lock, installed
bytes, authenticated tarballs and dist; it rejects changed targets or v1
relabelling. The existing license policy and installed-package byte checks remain.

The existing clean Mac build has 291 installed coordinates and 39 legitimate
platform exclusions, including 10 optional production coordinates. Its excluded
package identities are absent from the captured dist. This bounded identity
scan is not proof of semantic absence. The initial full legal capture correctly
stopped at `@napi-rs/canvas-darwin-arm64@1.0.8`: the installed tarball declares
MIT but contains no license text. Its parent package carries a license. The
following checkpoint resolves the exact provenance of that text; the initial
failure remains preserved and no license requirement was waived.

```sh
.venv/bin/python -m unittest discover -s tests/unit/release/legal \
  -p 'test_web_shell_legal*.py' -q
# 21 tests passed in 19.989 seconds, including 9 v2 cases and legacy behavior.
```

Logs and observations are retained under `/private/tmp/` as
`branespace-npm-all-legal-20261015.log`,
`branespace-npm-v2-real-build-20261015.log`, and
`branespace-npm-v2-real-classification-20261015.json`. The real capture reuses
the earlier disposable clean Mac source/build; it does not rebuild or repin a
canonical release. Test discovery validates 18,771 identities in 1,621 modules.
Ruff, formatting, diff checks and the touched directory/source budgets pass.
The repository-wide architecture guard still fails on eight untouched baseline
violations: five overfull directories and three overlong source/test files.
Its complete log is `branespace-npm-v2-structure-20261015.log` in the same
temporary directory; unrelated source was not rearranged to hide those failures.
No Linux/Windows native npm build, complete installed v2 rehearsal, release
qualification or publication was performed in this slice. Apple's existing
notarization request remained `In Progress`.

### Native canvas license provenance — R&D checkpoint, 2026-10-15

The publisher's MIT text in the exact `@napi-rs/canvas@1.0.8` tarball matches
[its upstream source at commit 95db9ae7](https://github.com/Brooooooklyn/canvas/blob/95db9ae7783b6acb9320e6c36a22abd943d3351c/LICENSE)
byte for byte. The native package's README identifies it as the platform binary
for that parent; both package manifests declare MIT and the same repository, and
the parent declares the native package at the exact matching version.

The generator retains that original license and a provenance notice for pinned
1.0.8 native tarballs. It requires both exact tarball integrities, an authenticated
installed parent, matching repository/version/declared license and the pinned
license-text digest. The notice binds both tarball digests and the upstream source
URL. Bundle validation checks the corresponding parent/native records and exact
notice/text references. Unknown versions, substituted parents or licenses,
missing parents, corrupt cache material and altered provenance fail closed.
This preserves the publisher's declared license; it selects no new license for
Branespace or a dependency and grants no general cross-package inheritance.

The same clean Mac inputs now pass complete legal-bundle construction and exact
source replay: 330 lock coordinates, 291 authenticated installed packages, 39
platform exclusions, and retained SPDX/notices/license files. The disposable
bundle is `/private/tmp/branespace-portability-20261014/legal-macos-v2-provenance-rd`;
its manifest digest is
`sha256:f1bf29d7893c56dbd27e8f947f5e6a0000507f7b864c0db235376593c1902169`.
It reuses source `b27e22e26d5d5fc36a5438572611a7990ee3441a` and the earlier actual
Shell build. It is not a newly frozen or qualified application release.

```sh
.venv/bin/python -m unittest discover -s tests/unit/release/legal \
  -p 'test_web_shell_legal*.py' -q
# 28 tests passed in 25.061 seconds.
.venv/bin/python -m unittest \
  tests.unit.release.legal.test_web_shell_legal_canvas -q
# Focused provenance tests rerun after tightening the parent-license check.
```

The native package files and npm cache were not modified. R&D logs are
`/private/tmp/branespace-npm-v2-canvas-build-20261015.log`,
`/private/tmp/branespace-npm-provenance-regression-20261015.log`, and
`/private/tmp/branespace-npm-canvas-final-focused-20261015.log`.
The upstream byte comparison is recorded in
`/private/tmp/branespace-canvas-provenance-20261015/source-provenance.json`.
Test discovery validates 18,778 identities in 1,622 modules. This resolves the
two observed npm evidence blockers; v2 candidate preparation, installed platform
rehearsals, the frozen metadata gaps and release qualification remain open.

### Apple acceptance and real bootstrap verification — R&D, 2026-10-15

Apple accepted submission `67e2b7ab-fd67-4071-93c7-a465f2d0fc50` with no reported
issues. The downloaded report's job ID and SHA-256 matched the preserved
submission intent and original 163,601,591-byte image. A copy of those unstapled
bytes was retained before attaching the ticket.

`xcrun stapler staple` and `xcrun stapler validate` both passed. The freshly
rendered installer then ran against the exact local image with `--verify-only`.
Its real Developer ID, sealed-resource, team/identifier and compatibility-label
checks passed. Gatekeeper returned `Notarized Developer ID` for both the disk
image and its contained app with assessment-cache reuse disabled. The image was
mounted read-only, detached, and no installer mount remained. The bootstrap did
not execute or install the candidate.

The stapled image is 163,608,132 bytes with SHA-256
`40825265dbbf7aa4e3d68770f49d6e3c3ee994539cdecd2f8528b3f27200c7ee`.
The downloaded Apple report, preserved unstapled image, individual command logs
and `notarization-rehearsal-result.json` remain under
`/private/tmp/branespace-signing-20261014/`. Verification used the existing
`verify_notarized.py` there; no duplicate submission or release rebuild occurred.

This is the earlier disposable signed candidate. It predates the newly completed
dependency-evidence work and does not incorporate the new v2 runtime profile.
Network access was available to Gatekeeper; cold offline acceptance, clean-machine
installation, Intel coverage and complete staging install/update remain unrun.
The result explicitly retains `release_qualified: false` and
`publication_eligible: false`. Apple is no longer the blocker for the signing
rehearsal; qualification and public release remain separate.

## Native v2 candidate preparation — R&D checkpoint (2026-10-15)

Both candidate-preparation entry points now accept an explicit
`--support-profile-json`. The v2 path captures the actual native runtime, Node/npm
platform and CPU, and installed Safari identity. It requires those observations
to fit the declared profile and rejects changes during preparation. The existing
v1 path retains its exact historical host and browser checks. The initial v2
observer handles macOS/Safari; Linux and Windows observers remain work to do.

The native disposable rehearsal used source
`4f8c50252afb067825c191e75ca7767522237b78`, an object-derived clean checkout,
Node 24.16.0/npm 11.13.0, and a private cache containing 291 SRI-authenticated
public package objects. Offline installation, TypeScript checking, Vite build,
dependency/legal replay, strict artifact validation, and atomic receipt/archive
publication passed in 52.903 seconds. The 39 absent lock objects were the
inapplicable platform dependencies already covered by the v2 materialization
policy. No existing instance or dev home was used.

Observed coordinates were macOS 27.0.1 arm64, CPython 3.14.5 and Safari 27.0.1
build 22625.1.29.11.28. The disposable profile's OS and Safari bounds were
`27.0.1 <= version < 27.1`; this is a preparation exercise, not qualification of
every patch in that range or a published support floor. The profile digest is
`sha256:4582d457c0a2292bfbc47b6643a96ec248a0311617c89948d3ebce1087520d3c`.

The resulting archive digest is
`sha256:b551cb749ba73647b66c7698b94e089c1a8b16ee2a046ea8eedf7f19815eb8ba`;
the build-receipt digest is
`sha256:b0dd423a632830f6bd06634bbd775348a20d0b3f05ca4093832c80493c0ebde0`.
Inputs, logs, the private pair and `preparation-result.json` remain under
`/private/tmp/branespace-v2-candidate-20261015/`. The result explicitly retains
`release_qualified: false` and `publication_eligible: false`.

Focused verification passed: 15 preparation tests (including both CLIs,
profile snapshots, observation drift and Intel/native Node spelling), two
artifact-workspace regressions, and the versioned runtime-support architecture
check. Ruff, changed-source/directory budgets, diff checking and the test-tier
inventory validation passed. Native process-custody tests required execution
outside the sandbox because its `/bin/ps` restriction prevents their existing
subprocess checks. The full architecture guard's previously recorded unrelated
failures were not rerun or changed. No exhaustive qualification suite, new
compatibility lock, signed app rebuild, or public publication was performed.

## Core source/archive coherence — R&D checkpoint (2026-10-15)

A disposable setuptools metadata capture exposed two stale packaging assumptions:
the archive checks still expected only `dev`/`server`, and the package source
allowlist predated the current storage-provider resources and project legal files.
Core currently declares eight optional extras with 38 requirements. Source and
archive checks now share those exact declarations, including identity, Registry
and the four remote-database driver extras. The base Core dependency list remains
empty. The archive checks also require the owner-selected AGPL-3.0-only declaration
and all four exact legal files.

Git-derived staging includes the five database profile JSON files, SQL beneath
the five declared storage-provider migration roots, and the project legal files.
The PostgreSQL database README is explicitly source-only, matching package-data
selection. Unknown JSON, SQL outside those roots, and other unclassified package
data remain rejected. Wheel legal files and the complete migration inventory are
checked byte-for-byte against the captured source, alongside exact archive-member
and RECORD checks. The obsolete duplicate migration-count assertion was removed
from archive validation; frozen dependency locks and smoke expectations were not
rewritten.

One disposable construction from the exact package inputs at
`89967cd14f42b42fad474ec23b515c3368ecc02f` passed wheel, raw sdist, normalized sdist,
metadata, member and payload verification in 9.786 seconds. It covered 3,456 source
files. Its wheel SHA-256 is
`074cd5bc306ebb3788d7b2ab7f12552c6a7236e44b63a2755b9c46f0be8fabbe` and normalized
sdist SHA-256 is
`0d5d55966a72f1eaa9e81ca3c90d055df3db94a255bfe0ff2594e211e76b2e23`.
The artifacts and `archive-rehearsal-result.json` are retained under
`/private/tmp/branespace-core-metadata-20261015/`, with the before/after metadata
diagnostics. This was one R&D construction, not the reproducibility or release
qualification workflow.

The release-input gate now explicitly checks that selected server/dev requirements
are covered by the frozen lock names and versions, even when host/Git checks are
disabled for inspection. The current server gate correctly rejects missing
`pillow`, `pyyaml`, `securesystemslib`, `tuf` and `urllib3`. Canonical locks, their
digests, and the legacy Core legal-compliance profile remain unchanged. Current
source/archive coherence does not admit that expanded dependency closure for a
release; disposable dependency-profile construction and legal verification are
the next packaging slice.

There are 65 passing focused tests across metadata, Core release tools, source
staging, legal-compliance fixtures and the three relevant project-metadata checks.
The existing legal CLI fixture was corrected to place NOTICE and COPYRIGHT under
`docs/legal`, matching the real repository. Exact command records and logs are in
the disposable workspace. Ruff, changed-source/directory budgets, diff checking
and test-tier inventory validation passed. The full suites and previously recorded
unrelated architecture failures were not rerun. These artifacts retain
`release_qualified: false` and `publication_eligible: false`; complete paired
Core/Shell installation, dependency qualification, signing and publication remain
separate work.

## Complete desktop dependency closure — R&D checkpoint (2026-10-15)

Desktop preparation now explicitly requests Core's `identity`, `mysql`, `oracle`,
`postgres`, `registry`, `server` and `sqlserver` extras, alongside the existing
starter-plugin requirements, pip and pinned public CA bundle. Selecting these
package dependencies does not select or activate a storage provider. Development
tools remain outside the runtime closure, and native driver readiness continues
to belong to the existing storage-setup contract.

The disposable workspace `/private/tmp/branespace-dependency-profile-20261015`
contains 38 exact wheels. Its ten additional third-party inputs were checked
against their exact public PyPI release-file SHA-256 values before RECORD/path
validation and native inspection. The Core wheel is the preceding source/archive
rehearsal's `89967cd14f42b42fad474ec23b515c3368ecc02f` input. Existing pins were
preserved; this private input profile is not a canonical release lock.

The old server-only root rejected that complete set as outside its requested
closure. The implemented root validates all 38 wheels with the prepared
CPython 3.14.5 interpreter. Native inspection then exposed one additional
portability dependency: upstream `pyodbc` 5.3.0's arm64 wheel loads unixODBC from
`/opt/homebrew/opt/unixodbc/lib/libodbc.2.dylib`.

A private feasibility build used the official unixODBC 2.3.14 source archive,
authenticated by SHA-256
`4e2814de3e01fc30b0b9f75e83bb5aba91ab0384ee951286504bb70205524771`
from [Homebrew's formula metadata](https://formulae.brew.sh/api/formula/unixodbc.json).
Building its included loader removed the external libtool dependency. A separate
R&D pyodbc derivative bundles that driver-manager library, uses a relative native
load path, retains upstream license files and has a regenerated, validated RECORD.
Its SHA-256 is
`a6db30df63d4ef0b2506fb299002ff22cd647f9a7ea4c0def6825ec969743e0b`;
the upstream wheel remains unchanged and the derivative claims no upstream URL.

Using a disposable copy of the already prepared interpreter with an empty
site-packages directory, the actual dependency installer installed all 38 packages
offline with hash and inventory checks. All 69 dependency native images passed
the existing contained-or-system-library check. Before and after relocation,
actual imports loaded the bundled ODBC manager, PostgreSQL's binary adapter,
Oracle thin mode, PyMySQL and identity dependencies. NumPy and Pillow operations
also passed. Empty private ODBC configuration kept this check independent of
installed driver registrations; no database connection, selection or activation
was attempted. The rehearsal completed in 26.657 seconds.

Focused verification:

```sh
.venv/bin/python -m unittest tests.unit.release.web_shell_distribution.test_desktop_dependencies -q
.venv/bin/python -m unittest tests.unit.release.web_shell_distribution.test_macos_wheels tests.unit.release.web_shell_distribution.test_desktop_runtime -q
.venv/bin/ruff check tools/web_shell/distribution/desktop_dependencies.py tests/unit/release/web_shell_distribution/test_desktop_dependencies.py
.venv/bin/ruff format --check tools/web_shell/distribution/desktop_dependencies.py tests/unit/release/web_shell_distribution/test_desktop_dependencies.py
```

The 12 dependency and 24 native-preparation tests pass. One native test first
failed because sandbox process inspection prevented its child-command log from
being created; the same 24-test command passed with process inspection available.
Test inventory discovery validates 18,792 tests; this is discovery, not suite
execution. Both touched source files and their directories meet structural limits.

`inspection-result.json`, `implemented-desktop-plan.log`, `odbc-rnd/build-result.json`
and `install-rehearsal/result.json` retain the observations. All outputs remain
explicitly ineligible for publication. The source-derived ODBC packaging recipe
still needs integration into the release tools, complete legal/source-offer
preparation and signing; the normal builder still refuses the unmodified upstream
wheel's external library reference. Microsoft's SQL Server driver remains a
separate prerequisite reported by onboarding. Real database connections, other
architectures/platforms, complete application assembly and qualification were
not tested by this slice.

## Integrated native ODBC preparation — R&D checkpoint (2026-10-15)

The source-derived ODBC recipe is now part of the existing macOS wheel/runtime
preparation tools. The CLI requires `--unixodbc-source` with the exact upstream
2.3.14 archive. Preparation authenticates that input and the matching pyodbc wheel,
rejects unsafe archive members, builds privately with the included loader, and
checks the compiled architecture and minimum deployment target. It preserves
each platform's standard ODBC registration location and replaces the external
driver-manager load with a contained relative library. No system installation
or driver registration occurs.

The reviewed Apple Silicon input is the preceding checkpoint's pyodbc wheel.
The Intel input was separately authenticated against PyPI and inspected with
`otool`: `pyodbc-5.3.0-cp314-cp314-macosx_10_15_x86_64.whl`, SHA-256
`3f1bdb3ce6480a17afaaef4b5242b356d4997a872f39e96f015cabef00613797`.
Its original library reference is `/usr/local/opt/unixodbc/lib/libodbc.2.dylib`.
The recipe retains the respective wheel deployment targets of 11.0 and 10.15;
these build targets do not establish supported Branespace OS bounds. Intel native
compilation/execution and clean-machine compatibility remain untested.

The derivative retains the complete authenticated source archive, explicit build
options, compiler/SDK observations, original license texts and final RECORD
digests. Its metadata identifies the added LGPL library and GPL material in the
complete source archive instead of retaining an inaccurate MIT-only declaration.
The legacy public legal verifier still rejects mandatory GPL-family dependency
terms. This work does not waive that policy or provide public redistribution
clearance; the expanded dependency/legal profile needs a separate disposition.

In `/private/tmp/branespace-odbc-integration-20261015`, the real
`desktop_runtime.py` CLI prepared a fresh runtime from the captured PSF installer,
38-wheel input set, exact starter sources and unixODBC archive. Its normal offline
installation, native-reference checks, relocation, payload inventory and bundled
TLS probe passed in 71.236 seconds. Captured source coordinates were reused;
canonical release locks and dependent repositories were not repinned.

Actual operations in that fresh runtime then verified identity imports,
PostgreSQL's binary driver, Oracle thin mode, PyMySQL, pyodbc and the bundled
driver manager, NumPy, Pillow JPEG, Pydantic, cryptography, USearch, in-memory
SQLite and prepared TLS roots. An inert private driver registration was enumerated
without loading its nonexistent driver or contacting a database. The existing
onboarding check reported the missing Microsoft ODBC Driver 18 explicitly.
The installed inventory remained byte-exact after the probes.

Copies of the new pyodbc extension and bundled library were Developer ID signed
with the owner's existing identity. Signature, team, hardened-runtime and
timestamp verification passed, followed by actual import/loading from those signed
copies. The prepared runtime was not mutated. This is native-binary signing
evidence, not a newly signed/notarized application or a database connection test.

Focused verification passed 42 tests:

```sh
.venv/bin/python -m unittest tests.unit.release.web_shell_distribution.test_macos_wheels tests.unit.release.web_shell_distribution.test_desktop_runtime tests.unit.release.web_shell_distribution.test_desktop_dependencies -q
```

The new cases cover input substitution, missing inputs, source traversal/symlinks,
case aliases, wrong native architectures/deployment targets, exact retained
source/license/recipe bytes, derived RECORD integrity and the CLI's early missing
argument error. Ruff, formatting, scoped structural budgets and diff checks pass.
Test inventory discovery validates 18,798 tests; the complete suite was not run.
The review found and corrected late reporting of an omitted native source input.

The workspace retains `complete-preparation-result.json`, `fresh-runtime-result.json`,
the runtime's own `desktop-runtime.json`, and private native/signature logs. All
outputs remain R&D and ineligible for publication. Expanded legal evidence,
actual database connections, complete Core/Shell application assembly and release
qualification remain outstanding.

## Python wheel tag comparison — R&D checkpoint (2026-10-15)

Inspection of the complete desktop inputs exposed a mechanical verifier defect:
Authlib's `py2.py3-none-any` filename correctly declares two expanded WHEEL tags,
but the legal checker previously required the compressed filename string to be
one of those tags. The comparison now requires exact set equality between the
filename's Cartesian product and the expanded metadata. Missing, extra, malformed
and compressed metadata tags fail. Cardinality and membership checks avoid
materializing an untrusted filename's potentially enormous product.

This follows the PyPA [compressed-tag specification](https://packaging.python.org/en/latest/specifications/platform-compatibility-tags/#compressed-tag-sets)
and [WHEEL metadata format](https://packaging.python.org/en/latest/specifications/binary-distribution-format/#file-contents).
Single-tag wheels and build tags remain supported. No license policy, frozen
dependency lock, compatibility lock or release coordinate changed.

The actual Authlib 1.8.0 wheel now passes inspection. The private workspace
`/private/tmp/branespace-odbc-integration-20261015` retains the previous rejection
in `legal-input-inventory-before-tags.json` and the 38-package / 40-variant replay
in `legal-input-inventory.json`. Nine other variant inspections still fail on
the legacy Core metadata expectations or dependency-license policy; these
failures remain explicit. A per-wheel pass does not establish complete native
dependency or redistribution evidence.

Validation passed: 35 focused tests using
`.venv/bin/python -m unittest tests.unit.release.legal.test_python_wheel_tags tests.unit.release.legal.test_release_legal_generator tests.unit.release.legal.test_release_legal_agpl -q`,
plus Ruff and formatting checks. Test inventory discovery records 18,807 tests
across 1,624 modules; it did not execute the complete suite. All inspection
outputs remain R&D and ineligible for publication.

## Desktop dependency redistribution — proposed owner decision (2026-10-15)

Status: **Proposed; owner approval pending.** This is a dependency-disposition
proposal for the complete desktop distribution. Approval authorizes implementation
and disposable rehearsal; qualification and public release retain their existing
gates. Core and first-party plugins retain the approved `AGPL-3.0-only` license.

The old Python legal profile rejects every mandatory GPL-family dependency and
recognizes a small set of SPDX identifiers. The actual desktop dependency closure
includes the following additional terms and embedded components:

| Input inspected | Observed declaration or payload | Proposed handling |
| --- | --- | --- |
| CFFI 2.1.1 | `MIT-0` | Recognize the upstream identifier; retain its exact license text. |
| NumPy 2.5.2 | `BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0` | Retain every required term and nested license file. |
| python-oracledb 26.0.1 | `UPL-1.0 OR Apache-2.0`; separate third-party license collection | Select the already supported Apache alternative; retain the complete upstream collection and notices. |
| Pillow 12.3.0 | `MIT-CMU`; native libraries and an embedded CycloneDX inventory | Retain the exact inventory and component terms, including FTL, IJG, libtiff and X11 where present; establish actual inclusion separately from optional source declarations. |
| Psycopg and psycopg-binary 3.3.6 | `LGPL-3.0-only`; libpq, OpenSSL, LDAP and Kerberos libraries in the binary wheel | Admit these exact LGPL components only with their source, notices and demonstrated rebuild/replacement path; separately account for each bundled library. |
| unixODBC 2.3.14 and included libltdl | LGPL library code; GPL tools in the complete retained source archive | Keep the library and source-only tool roles explicit, retain complete source and build instructions, and verify the chosen upstream version terms. No GPL tool executable is added to the desktop app by this proposal. |
| Pillow's FriBiDi shim | LGPL declaration with a source digest in the embedded inventory | Include it in the scoped LGPL review and source/rebuild materials; establish whether and where the component is actually incorporated. |

The proposed policy admits the listed upstream permissive identifiers and these
specific LGPL components when their complete evidence passes. It does not turn
unknown/custom licenses or arbitrary GPL dependencies into automatic approvals.
Dual-license alternatives remain explicit. A declared license is recorded
separately from any selected alternative and from the evidence satisfying its
distribution requirements. A commercial Branespace license grants no additional
rights over these third-party components.

Before a distributable artifact can pass, require an exact inventory covering the
Python interpreter, every installed wheel, embedded/vendored code, native
libraries, and starter plugins. Bind each included component to its package or
source digest, retained original notices and license texts, selected terms, and
required source/build/replacement materials. Missing provenance, missing text,
unresolved inclusion, or an unproven replacement path remains a failure.

For copyleft components, prepare the corresponding-source bundle alongside the
binary and its authenticated manifest, including our changes and the material
needed to rebuild the combined distribution. Rehearse a user-controlled rebuild
and replacement without the project's private signing keys. Retain both LGPL
and the incorporated GPL texts where required. Publishing a source URL alone is
not treated as completion of these gates. The precise release materials must be
verified against each component's actual terms; this proposal is not a legal
compatibility certification.

Current evidence is private R&D under
`/private/tmp/branespace-odbc-integration-20261015`. The 38-package input inspection
authenticated all upstream wheels and both derived variants. Pydantic-core's
embedded inventory validates 101 required Cargo components and two excluded
components; its source/text corpus now passes the disposable verification below.
Pillow's generic
inventory is not sufficient to infer that every optional library was bundled.
Psycopg's wheel includes ten native client-library images but only declares its
top-level LGPL text; the source/notice capture below now accounts for those
inputs, while native rebuilding, replacement and legal integration remain open.
Cryptography's statically linked native dependencies and the Python installer's
native libraries also require complete accounting. Pip's source/notice capture
below now accounts for its declared vendors and identifies its native launchers;
rebuild obligations and release-legal integration remain open.

Primary references: [Psycopg's binary distribution model](https://www.psycopg.org/psycopg3/docs/basic/install.html#binary-installation),
[Psycopg 3.3.6 license](https://github.com/psycopg/psycopg/blob/3.3.6/LICENSE.txt),
[Cryptography's native installation model](https://cryptography.io/en/latest/installation/),
[LGPL 3.0](https://www.gnu.org/licenses/lgpl-3.0.html), and
[LGPL 2.1](https://www.gnu.org/licenses/old-licenses/lgpl-2.1.html).
Exact installed package bytes and the retained unixODBC source are the evidence
for the version-specific observations above.

## Embedded dependency legal corpus — R&D checkpoint (2026-10-15)

The Python legal inspector now recognizes the exact conventional filename
`THIRD_PARTY_LICENSES.txt`, including the python-oracledb wheel's declared
90,513-byte collection. Inspection retains that file, LICENSE and NOTICE without
changing their bytes. Missing, binary, empty, invalid UTF-8 and unrecognized
documents still fail, and license-expression acceptance remains unchanged.
Before/after observations are `oracle-legal-files-before.json` and
`oracle-legal-files-after.json` in the existing private ODBC workspace.

The release-legal API and CLI now accept an optional `cargo_legal_corpus` /
`--cargo-legal-corpus`. The existing exact-component verifier validates the
captured corpus against the wheel's embedded SBOM before the existing renderer
includes its texts and manifest digest. Input files cannot alias other inputs or
published files. Output must remain outside the corpus, and full recapture before
staging and commit rejects additions, substitutions and removal. Omitting the
input preserves the legacy explicit "not supplied" result. This does not enable
wheelhouse redistribution or make the current desktop profile qualified.

The disposable workspace `/private/tmp/branespace-cargo-legal-rd-20261015` holds
101 crate archives whose SHA-256 values match the exact Pydantic-core 2.46.5 SBOM,
retained legal documents, acquisition records and a verified 158-text corpus.
That count includes generated source-provenance notices, clearly distinguished
from unchanged upstream license texts. Alternative-license and supplementary
documents are retained too. Coverage follows the SBOM's all-target required
scope; it does not establish which components were linked into the Mac binary.

One crate, `wit-bindgen-rt` 0.39.0, omitted its workspace license document. Its
authenticated `.cargo_vcs_info.json` names upstream commit
`f2393e6e98fa5f9236cac580db8a3fc9de6a4b70`. The fetched crate manifest exactly
matches the archive's `Cargo.toml.orig`; the parent manifest declares the same
version, repository and inherited license expression. The unchanged parent MIT
text and those source documents are retained with their digests. Five manifests
use Cargo's [documented legacy slash spelling](https://doc.rust-lang.org/stable/style-guide/cargo.html)
for `MIT OR Apache-2.0`; that normalization is confined to this private source
inspection, and the normalized declarations match the SBOM.

The corpus manifest SHA-256 is
`de18ee906a053f103f239b295cac01c8918eaba43e83f16e35d3086017ed7c1c`;
its parent wheel SHA-256 is
`1a353f84de772f423b5ffb11d7ae352fbbef0f446f3c0b0af0f8236d7233606e`.
`corpus-result.json` records the exact SBOM identity and per-document provenance.
The complete current-desktop compliance pipeline still needs its expanded
profile, native component accounting and the proposed owner license disposition.
No canonical lock, release coordinate or production publication changed.

Validation: `.venv/bin/python -m unittest tests.unit.release.legal.test_cargo_corpus_generation tests.unit.release.legal.test_python_legal_files tests.unit.release.legal.test_python_wheel_tags tests.unit.release.legal.test_release_legal_generator tests.unit.release.legal.test_release_legal_agpl -q`
passed 51 focused tests. Ruff, formatting, scoped structural budgets and
`git diff --check` pass. Test inventory discovery validates 18,823 tests across
1,626 modules without executing the full suite. The new generator/CLI tests use
disposable fixtures; the real 101-component corpus was checked independently
against the exact wheel SBOM. Neither result is release qualification.

### Pip vendored inputs — 2026-10-16 R&D

The exact pip 26.1.1 wheel already selected for desktop preparation now has an
inert source/notice capture. Its SHA-256 is
`99cb1c2899893b075ff56e4ed0af55669a955b49ad7fb8d8603ecdaf4ed653fb`.
All wheel RECORD entries verify. The 18 declarations in its `vendor.txt` map
exactly to the bundled modules, with the explicit setuptools/`pkg_resources`
name mapping. Its 284 component payload files and 22 notice documents match the
published pip source archive byte for byte. This is payload provenance, not an
independent assertion that every vendored version label or license is correct.

The PyPI source archive omits vendoring patches. The official 26.1.1 GitHub tag
resolved to commit `4432a371c6471e6a93c3eb39b3e9ab2b876b13b9`; its archive supplies
nine patches and the build/vendoring configuration. All 287 shared vendor-tree
files match the source archive. Five typing stubs occur only in GitHub; their
exact omission agrees with the upstream build configuration's explicit `.pyi`
exclusion. No changed shipped file or arbitrary omission was accepted. The
source archives were retained with hashes after HTTPS acquisition from PyPI and
the official repository; no signed-tag authentication is claimed. This follows
[pip's documented vendoring inputs](https://pip.pypa.io/en/stable/development/vendoring-policy/).

The platform-independent pip wheel also includes six distlib Windows PE launchers
(two each for x86, x86-64 and arm64). They are inventoried as native binaries,
not source-only files. All six exactly match the declared distlib 0.4.0 source
archive, as does its license text. That complete archive and its seven launcher
C/resource/project inputs are retained. None of those binaries was executed or
rebuilt in this inspection; their presence is not Windows support evidence.

The private workspace `/private/tmp/branespace-pip-vendoring-20261016` retains the
versioned upstream metadata, three source archives, unchanged texts, patches,
configuration, source files, `corpus-result.json` and `native-result.json`.
The pip PyPI source SHA-256 is
`d36762751d156a4ee895de8af39aa0abeeeb577f93a2eca6ab62467bbf0f8a78`;
the matching GitHub archive SHA-256 is
`41a912405bae8df0e93cc1870128d37ba21e321f050f00b909fc3398f9a159ad`;
the distlib source SHA-256 is
`feec40075be03a04501a973d81f633735b4b69f98b05450592310c0f401a4e0d`.

The exact offline inspection commands were:

```sh
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B /private/tmp/branespace-pip-vendoring-20261016/inspect.py
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B /private/tmp/branespace-pip-vendoring-20261016/inspect_native.py
```

Both passed. Ten negative checks rejected changed code/notices/native bytes,
missing source/notices, undeclared components and unaccounted upstream files.
Retained documents and build inputs passed independent hash readback. Initial
source-tree mismatches were inspected before narrowing the comparison to the
explicit upstream exclusion; the observation and original inspector are retained.
These are private input-preparation results. License disposition, preferred-source
and rebuild obligations, integration into the complete release-legal profile,
other embedded components and qualification remain open. No policy was accepted,
release lock repinned, application rebuilt, package installed or product suite run.

### Psycopg native-library inputs — 2026-10-16 R&D

The selected Psycopg 3.3.6 inputs now have an inert source/notice capture. The
macOS arm64 binary wheel SHA-256 is
`5927b7ba63153cd8e9862987290a2b783a5c590daf2a4ef981700cc3569166d4`.
Both wheel RECORD inventories verify. All 85 pure-Python package payload files
match both the published source archive and the official release source at
`a67654d1e7afbf9b3a619557838f62de1c790e7c`. Six binary-package support files match
after the package renaming specified by upstream's conversion recipe.

The two generated C files in the binary wheel differ from the C source archive.
Both identify Cython 3.3.0, but build metadata and generated content differ; no
source-equivalence assertion follows from those headers. The complete archives,
both generated variants, 20 preferred-source `.pyx` files, six `.pxd` files and
seven build/packaging inputs are retained. The PyPI C source archive alone lacks
those `.pyx` inputs and is not treated as the complete preferred source.

The exact release's [native-library recipe](https://github.com/psycopg/psycopg/blob/a67654d1e7afbf9b3a619557838f62de1c790e7c/tools/ci/build_libpq.sh)
and packaging workflow identify these additional inputs:

| Source retained | Observation from the selected wheel/runtime |
| --- | --- |
| PostgreSQL 18.6 | Existing disposable runtime reports build and runtime libpq version `180006`. |
| OpenSSL 3.5.8 | Bundled libcrypto contains the corresponding version string. |
| OpenLDAP 2.6.14 | Both LDAP library images contain corresponding build-source paths. |
| MIT Kerberos 1.22.2 | All five Kerberos/com_err library images contain corresponding build-source paths. |

These observations support the source mapping; they are not independently
reproducible-build evidence. Upstream versioned HTTPS acquisitions retain hashes
and GitHub tag resolutions without claiming signature authentication. Twenty
notice documents are copied unchanged from the seven complete source archives;
some describe source components not proven linked into this wheel. Capturing
them does not by itself establish complete legal compliance.

Static Mach-O inspection accounts for the two extension modules and ten bundled
library images. Every non-system dependency resolves to that bundled inventory;
the remaining dependencies are five explicit macOS system-library/framework
paths. The initial inspector omitted the system Kerberos framework, rejected it,
and retained that observation before adding its exact observed path. No Homebrew
library path is admitted. The recipe's PostgreSQL GSS-default patch passes an
exact-source dry run with fuzz disabled; original and patched source are retained.

The private workspace `/private/tmp/branespace-psycopg-inputs-20261016` contains
the acquisition records, archives, `native-images.json`, `source-inspection.json`,
`patch-dry-run.json` and `capture-readback.json`. The source inspection passed:

```sh
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B /private/tmp/branespace-psycopg-inputs-20261016/inspect_sources.py
```

All 58 retained files passed hash readback. The source report SHA-256 is
`ca43aa4b3b8fb0c01a533636584ad842374a6961a40645ed2453360db4d71ce5`.
An import-only check used the already prepared disposable runtime without
connecting to a database. Native source rebuilding, user-controlled replacement,
license disposition and release-legal integration remain open. No upstream build
script ran, product dependency changed, release artifact was rebuilt or product
suite was run; this is input preparation rather than release qualification.

## Complete-runtime v2 lifecycle — disposable R&D checkpoint (2026-10-15)

The prepared 38-package macOS runtime now passes native app assembly with a
source-matched v2 Core/Shell pair. Core and Shell both use
`89967cd14f42b42fad474ec23b515c3368ecc02f`; their runtime source trees are unchanged
through packaging-tool checkpoint `38b2fc17`. The Shell was prepared offline from
the verified npm cache in 47.272 seconds. App assembly took 27.525 seconds and
passed the normal installed verifier before and after relocation. Exact starter
inventory and runtime file inventory still match after the running rehearsal.

This uses a private compatibility fixture explicitly marked `rehearsal_only`
and `qualification: not_performed`. The real Shell archive and its build/legal
provenance were retained without rewriting them. The app is unsigned and was
not published. None of these observations qualifies the complete desktop
dependency/legal profile or replaces the existing release gates.

Through the bundled native CLI and real Safari storage page, a new disposable
home explicitly selected SQLite. PostgreSQL, Oracle and MySQL remained available;
SQL Server correctly reported the missing Microsoft ODBC Driver 18 prerequisite.
Bundled local plugin sources and a loopback-only model fixture then supplied
inference and embedding defaults. The conversation profile's exact local grants
were authorized. Chrome completed one synthetic conversation through the
installed Core, and Safari reopened that same persisted exchange.

The normal native background-enable command transferred the foreground instance
to its own launchd job. A controlled `SIGKILL` of only its verified idle Core
child recovered to ready state in 2.477 seconds. Both existing browser tabs
recovered authority without another pairing link, retaining the response.
Read-back confirmed unchanged instance identity, origin, storage selection,
both browser bindings and service registration. The normal service-remove
command then removed the job and registration while retaining instance data;
native status returned `prepared`, with background startup disabled. The model
fixture stopped, test tabs closed, and temporary runtime locks were released.
The separate development home and its running processes were untouched.

Evidence and exact commands are under
`/private/tmp/branespace-v2-integrated-20261015`, especially
`shell-preparation-result.json`, `assembly-result.json`, `crash-probe.json`,
the before/after snapshots and `rehearsal-result.json`. This is disposable
integration evidence, not canonical release evidence. No product source changed
in this slice, and no exhaustive product suite was run.

Limits: the initial Safari display appeared blank, and its accessibility tree
later retained a setup dialog absent from screenshots. Reload restored a
consistent conversation view; the cause remains unproven. Conversation relevance
and source-indexing permissions were left ungranted, so complete five-step
onboarding is not established by this rehearsal. No in-flight crash, sleep/wake,
logout/reboot, remote database, Windows, or Linux browser scenario was exercised.

### Onboarding completion and restart follow-up (2026-10-15)

The same disposable app and home now complete the remaining onboarding flow in
Chrome. The owner-facing permission dialogs separately authorized the exact local
conversation relevance route, the loopback embedding model, and source indexing.
The wizard enabled **Finish setup**, closed normally, and removed the missing
permission warning. No app rebuild or product source change was needed.

A normal native stop/open cycle then replaced the running Core. The existing
Chrome tab recovered command authority without a reload or a new pairing link.
Reopening setup read back the conversation profile and both semantic permission
categories as authorized, with **Finish setup** enabled. A second synthetic
conversation completed after restart. The deterministic model fixture recorded
two generation requests (conversation and structured retention), five embedding
requests, and one agent request containing recalled test memory. These are
protocol observations, not evidence of model or semantic-ranking quality.

Content-free snapshots confirm unchanged instance identity, Shell port, storage
selection and both active browser bindings. Cleanup returned native state to
`prepared`, with no registered service or held runtime lock; the loopback fixture
exited successfully and the Chrome test tab closed. The native Safari interface
reported no accessible window, so the earlier Safari display issue remains open
and native-opened Safari tabs could not be inspected or closed in this follow-up.

Evidence is in `onboarding-completion-result.json`, the `onboarding-*.json`
snapshots, `resume-model-calls.json` and the `onboarding-*.png` screenshots under
`/private/tmp/branespace-v2-integrated-20261015`. Snapshot comparisons and fixture
call assertions pass. This is a focused real-interface R&D rehearsal; no
exhaustive suite, release qualification, clean-machine test or public publication
was performed. Core and Shell source remain unchanged through `4d95ce35`.

### Safari display and same-tab recovery follow-up (2026-10-15)

With the Mac unlocked, native Safari controls became available again. The
preserved `89967cd1` app/home reopened at its plain loopback origin using the
existing browser binding and rendered both saved exchanges. The setup wizard,
its close confirmation, and the restored conversation agreed between native
accessibility observations and screenshots. The earlier blank page and stale
setup dialog were not reproduced; their original cause remains unproven.

A native Stop/Open cycle paused command authority and then restored it in the
same Safari tab without navigation, reload or another pairing link. This was a
display/reconnection check of the preserved older candidate: its profile-unavailable
projection remained, the loopback model fixture was not restarted, and no new
conversation was submitted. It does not validate later source changes or replace
the current installed workflow rehearsal.

Cleanup returned the instance to `prepared` with no registered service or held
runtime locks. Storage, installation identity, port and both existing browser
bindings matched the prior stopped snapshot. The one temporary tab closed and
all 15 pre-existing Safari tabs remained. Content-free comparisons and screenshots
are recorded in `safari-display-followup-result.json` under
`/private/tmp/branespace-v2-integrated-20261015`. No product source change,
exhaustive suite or release qualification was part of this follow-up.

### Portable Linux Python input — R&D checkpoint (2026-10-15)

The previous Linux test image supplies a system-built Python whose extension
modules depend on host OpenSSL, SQLite, libffi, compression and terminal libraries.
It cannot serve as a self-contained downloadable runtime by copying its Python
directory. A bounded experiment instead used Astral's official
[CPython 3.14.8, 20261013 standalone build](https://github.com/astral-sh/python-build-standalone/releases/tag/20261013).
The upstream [archive documentation](https://docs.astral.sh/python-build-standalone/distributions/)
distinguishes install-only payloads from full archives with component provenance.
This is an R&D input choice, not an approved numerical Linux support range or
a public release coordinate.

The exact stripped aarch64/glibc archive, SHA-256
`d8ae14f303d3971431184cf423ae5467202de2bc19bf6491a490250b87647d4b`,
ran after relocation to a path containing spaces in a disposable Debian 13
container. The test ran as uid 65534, with network disabled and access to the
image's original Python denied. SQLite, TLS context creation, ctypes, readline
and four compression formats worked. None of its nine ELF images reported a
missing native dependency. This does not establish ABI support on older glibc,
other distributions or CPUs, or a complete Branespace dependency closure.
The first fixture attempt hit Docker overlay `EXDEV` when hiding the original
Python; the corrected probe denied access and asserted that denial as the test
user. Its failure evidence remains alongside the successful observations.

The install-only archive retains Python/pip notices but omits native-component
license texts. The new `tools.web_shell.linux.python_input` command therefore
captures the separately pinned full archive's unmodified `PYTHON.json`, available
license texts and a content-free inspection report. It verifies the archive hash,
metadata identity, bounded regular provenance files, exact license references
and ELF architecture headers without executing candidate code or extracting a
runtime. Known gaps return exit 1; malformed or changed input returns exit 2.
No result confers license approval, ABI qualification or publication eligibility.

The real full archive (`45fe97bf0d07d7cef3fee5f1cab6e4a7d7e99a22e0d5f842e005ef61a9656c73`)
contains 16 ELF images and 19 license texts. Preflight correctly reports two
absent referenced texts, `LICENSE.zlib-ng.txt` and `LICENSE.zstd.txt`, and the
malformed upstream value `glibc-max-symbol-version:2.17)`. It preserves that
value rather than silently repairing it or admitting an OS range. Exact missing
source/notice provenance and independent ABI measurement remain preparation work.
The full archive's additional files were inspected, not executed by the earlier
stripped-archive probe.

Evidence is under `/private/tmp/branespace-linux-portable-20261015`, including
`probe-result.json`, `initial-failure.json` and `captured-input/inspection.json`.
The disposable container was removed; the existing database container was not
changed. The 15 focused tests pass with
`.venv/bin/python -m unittest tests.unit.release.linux_runtime.test_python_input -q`.
Ruff, formatting and scoped structural checks pass. No Core/Shell artifact,
compatibility lock, final installer or canonical qualification evidence changed.

### Linux source notices and dependency portability — R&D checkpoint (2026-10-15)

The two missing notice references are now recoverable from the exact upstream
build inputs. The standalone-Python release tag resolves to commit
`9e40cba825ca0997a01cab9f60a0b15ffb976af2`; its pinned `pythonbuild/downloads.json`
identifies zstd 1.5.7 and zlib-ng 2.2.4 source archives and their hashes.
`tools.web_shell.linux.python_input` accepts the three additional local inputs
`--build-manifest`, `--zstd-source` and `--zlib-ng-source` together. It verifies
those pins, reads only bounded regular notice files and retains their exact
bytes and source-member provenance. No source code runs and nothing downloads
through this command. Conflicting archive notices are rejected, not replaced.

The real capture now contains 22 texts: the original 19, the two referenced
notices and zstd's alternative `COPYING` text. The upstream manifest declares
BSD-3-Clause for zstd; preserving its alternative text does not choose another
license. `PYTHON.json` remains byte-for-byte unchanged. The malformed upstream
CRT claim still returns exit 1 with `unrecognized_crt_declaration`; license-policy
approval and publication eligibility remain false. The 28 focused tests pass:
`.venv/bin/python -m unittest tests.unit.release.linux_runtime.test_python_input tests.unit.release.linux_runtime.test_python_notices -q`.
Ruff, formatting, test-inventory discovery and scoped structural checks pass.

GNU readelf 2.44 independently measured all 16 ELF files in the full Python
archive. Their maximum required glibc symbol version is 2.17. Two Tcl libraries
retained `/tools/deps/lib` search paths; removing those paths in a disposable
copy preserved a working Tcl interpreter after relocation. This measurement
does not turn the malformed metadata into a valid declaration or establish an
OS support range.

A separate native experiment installed all 38 exact Core, identity, registry,
storage and starter-runtime dependencies offline after verifying their upstream
wheel hashes. The first resolver-selected Cryptography 46.0.7 wheel required
glibc 2.34. The same release offers a verified `cp311-abi3-manylinux_2_28_aarch64`
wheel; replacing that candidate avoids the unnecessary higher requirement.
The first unprivileged, relocated probe exposed a missing `libodbc.so.2` for
pyodbc. Its failure report is retained. Exact unixODBC 2.3.14 source was then
built offline as an unprivileged user in an immutable AlmaLinux 8 arm64 image
(`sha256:4c9f026cc86e30fd77ba50dc34a3b87cac7a897343bb0f1b267476cf826bd209`).
The driver manager was placed beside pyodbc and referenced with an origin-relative
loader path in the disposable runtime.

With the original image Python inaccessible and networking disconnected, all
probed modules loaded on Debian 13. Core CLI help, SQLite, PNG round-trip, NumPy
arithmetic, Tcl evaluation, prepared CA roots, PostgreSQL's bundled libpq and
Oracle thin mode worked. ODBC reported an empty driver list, as expected without
a separately installed SQL Server driver. No external database connection, account,
provider selection or feature activation was attempted.

The same runtime and functional probe also passed in AlmaLinux 8's glibc 2.28
userspace with networking disabled. After those changes, all 94 ELF files had
no unresolved libraries on Debian 13 and no absolute loader search paths. Their
maximum required glibc version is 2.28; the C++ requirements reach
`GLIBCXX_3.4.21` and `CXXABI_1.3.9`. These two userspaces share Docker's host
kernel, so this does not qualify older kernels, every Linux distribution or a
desktop login session. The selected wheel hashes and native mutations are
recorded separately; the original failing inputs and reports remain available.

Evidence is under `/private/tmp/branespace-linux-portable-20261015`, including
`captured-input-with-notices`, source archives, raw readelf observations,
`linux-wheel-inputs.json`, the original failing `dependency-probe.json`, and
`dependency-probe-with-odbc.json`. The revised wheel inputs are in
`linux-wheel-inputs-glibc228.json`; `dependency-probe-almalinux8.json` and
`dependency-portability-result.json` record the second userspace and final
assertions. Both disposable containers were removed. This is a dependency
experiment, not a distributable runtime: wheel RECORD/notices integration, automated native
preparation, desktop integration and release qualification remain. No Core/Shell
source, canonical compatibility lock or final release artifact changed.

### Automated Linux ODBC preparation — R&D checkpoint (2026-10-15)

`tools.web_shell.linux.odbc_wheel` now turns the examined aarch64/glibc pyodbc
wheel and exact unixODBC 2.3.14 source archive into a derived wheel. The command
takes local `--wheel` and `--unixodbc-source` inputs, a fresh private `--workspace`
and a fresh `--output`. It builds as the caller, never installs into the host,
and uses bounded processes with a clean environment. Its builder needs gcc,
g++, make, GNU readelf, patchelf and ps. The initial disposable run lacked ps;
process custody failed before source execution, and that failure is retained.

The built manager must preserve the original wheel's glibc 2.17 symbol
requirements, exact reviewed dependencies, AArch64 ELF identity and SONAME.
Only the expected origin-relative pyodbc search path is added. Full source,
upstream notices and the build recipe accompany the library. Common source-notice
and wheel-RECORD routines are now shared with macOS; the derived bytes have a
new digest and no upstream download URL. Their metadata describes the added
license obligations without granting license-policy or publication approval.

The real offline, unprivileged AlmaLinux 8 build produced R&D wheel digest
`121a3f3400c1f004c5ab8907b351f139420e59ee52340a3df76af2f3dd411025`.
Pip installed it with required hashes, then the runtime moved to another path
containing spaces. All 14 wheel payloads matched installed bytes, all 17
installed RECORD rows verified, and the only loaded ODBC manager was the bundled
copy. The 38-package runtime's targeted native/CLI probe passed again, with no
external database connection or SQL Server driver installation. This does not
qualify an OS range or desktop session. The 26 focused Linux/macOS preparation
tests pass; Ruff, inventory discovery and scoped structural checks pass.

Evidence is under `/private/tmp/branespace-linux-native-packaging-20261015`,
including the derived wheel/receipt, first failure, private build logs and
installed/relocated probe results. CPython extraction/normalization, the retained
upstream CRT declaration issue, complete runtime assembly and desktop integration
remain; no canonical compatibility lock or final release artifact was rebuilt.

### Automated Linux Python base preparation — R&D checkpoint (2026-10-15)

`tools.web_shell.linux.python_runtime` now prepares the examined CPython 3.14.8
aarch64/glibc base from local `--archive`, `--build-manifest`, `--zstd-source`
and `--zlib-ng-source` inputs, with fresh `--workspace` and `--output` paths.
The native Linux builder needs readelf, patchelf and ps. No network, host
installation or service registration is part of this command.

Extraction requires a case-sensitive filesystem so distinct terminfo names
cannot be merged. It rejects changed input bytes, unsafe paths, escaping or
dangling links, special entries and reused output. The output keeps the original
PYTHON.json, exact upstream manifest and all 22 notice texts separately from
the runtime. The malformed upstream CRT declaration stays unchanged and remains
an explicit blocker; measured requirements never replace that declaration or
grant publication eligibility.

The command inspects all 16 ELF images, removes only the two examined Tcl build
search paths, then checks unchanged dependency, symbol-version, SONAME and
interpreter facts. Its probes run before and after relocation and verify the
runtime inventory. Linux ODBC preparation now shares its bounded native command
and ELF reader with this concrete second consumer.

The actual offline, unprivileged Debian 13 container run passed: 6,654 runtime
entries were retained, only the two Tcl libraries changed, and the interpreter
plus all 15 shared images loaded before and after relocation. The final output
also passed with the image's `/usr/local` Python made inaccessible to the test
user. Compression round-trips, SQLite in memory, TLS context construction and
Tcl evaluation passed. These are Python-base checks, not a complete application,
desktop session or OS-range qualification. The 65 focused Linux/macOS preparation
tests pass, together with Ruff and scoped structure checks.

Evidence and the case-preserving prepared-base archive are under
`/private/tmp/branespace-linux-python-preparation-20261015`. The disposable
container was removed. Application dependency/CA assembly, installed desktop
integration and qualification remain separate; no Core/Shell bytes, canonical
compatibility lock or final release artifact changed.

### x86-64 Linux Python preparation — R&D checkpoint (2026-10-16)

The Python input and preparation commands now accept explicit
`--architecture x86_64`, alongside the unchanged default `aarch64` selection.
Each selection binds its own archive digest, metadata target and ELF machine;
the tool does not infer a target from candidate metadata. The x86-64 interpreter
is an ET_EXEC image, uses `/lib64/ld-linux-x86-64.so.2` and has a different set
of required GLIBC symbol versions from the ARM64 input. Those actual differences
are checked while preserving the same private extraction, notice capture,
bounded Tcl normalization and before/after relocation workflow.

The examined input is Astral's ordinary GIL, baseline x86-64 CPython 3.14.8
`20261013` full pgo+lto archive, SHA-256
`6ea47477c59736c51914214a1608cc4fceb37a238e5b0ba6bb351bb665d6aca6`.
The archive's 136,671,288-byte libpython exceeded the existing 128 MiB generic
release-file reader. The Linux preparation reader now hashes files in bounded
chunks with a separate 160 MiB native-input limit. It refuses links, special
files, oversize inputs and changes during capture. The general release-file
limit is unchanged. The original failure and its exact file facts are retained.

The real preparation command passed as uid 65534 in a Debian 13 amd64 container
with networking disabled, no host mounts and capabilities dropped. This was
x86-64 execution through Docker's emulation on an ARM64 Mac, not a physical
x86-64 qualification run. All 16 ELF images were inspected, only the two
examined Tcl build paths were normalized, all 15 shared images loaded, and
compression, SQLite in memory, TLS context construction and Tcl evaluation
passed before and after relocation to a path containing spaces. The 6,654-entry
runtime inventory, including 5,258 regular files, remained unchanged across the
probes. All 22 notice texts are retained. The malformed upstream CRT declaration
remains an explicit blocker; measured symbol requirements do not qualify an OS
range or repair that upstream claim.

Focused verification used `python -B -m unittest` with the
`tests.unit.release.linux_runtime` modules `test_python_input`,
`test_python_archive`, `test_python_runtime` (36 tests), followed by
`test_python_notices`, `test_application_runtime`, `test_odbc_wheel` and
`test_tk_runtime` (48 tests). All 84 tests pass. The checks cover explicit target
mismatch, wrong executable type/loader/ABI and bounded streaming capture while
preserving existing ARM64 preparation behavior. Ruff and scoped source layout
checks pass. No exhaustive product suite or release qualification ran.

Disposable inputs, failure logs, source-file hashes and successful native logs
are under `/private/tmp/branespace-linux-x64-20261016`. The retained preparation
record SHA-256 is
`ee558034d9506732c4a70125e7b8dfe83147b5cb4200e053d53c9d8a93477693`.
The containers were stopped. The complete x86-64 application dependency closure,
application assembly, graphical session, services, installers and qualification
remain separate. No canonical lock, final release or live instance was changed.

### Automated Linux application assembly — R&D checkpoint (2026-10-15)

`tools.web_shell.linux.application_runtime` now combines an explicitly selected
Python preparation record, the exact local wheel closure and pinned starter
plugin sources. Its inputs include `--python-base`, the caller's expected
preparation SHA-256, `--wheelhouse`, `--dependency-lock`, repeated
`--plugin-source ROOT COMMIT CATALOG`, and fresh workspace/output paths. It
performs no downloads, instance setup, service registration or qualification.
The base record now binds its retained provenance inventory as well as runtime
bytes. Application assembly keeps those notices and the original input blockers.

The shared dependency installer handles relative Linux console aliases while
retaining exact installed RECORD checks. Common command execution and private
runtime-tree checks now live under `tools/web_shell/native`, with existing macOS
consumers unchanged. The system-Git validator applies macOS filesystem flags
only on macOS; Linux still requires root-owned, non-writable, executable regular
`/usr/bin/git`. All native images are inspected, including NumPy extensions with
no versioned requirements. Relative bundled-library paths are preserved; missing,
escaping or unexpected external libraries fail. The observed system zlib,
resolver, libc and C++ libraries remain explicit installer prerequisites, not
bundled libraries or an inferred support guarantee.

The real offline Debian 13/aarch64 command passed with 38 pinned packages,
94 ELF images and 13,605 runtime inventory entries. TLS loaded the exact bundled
CA roots with hostname verification enabled. Runtime/dependency probes passed
before and after relocation and again at the final path with the builder's
`/usr/local` Python inaccessible to the unprivileged test user. The SQL Server
manager is the bundled unixODBC derivative; no vendor driver or external database
connection was exercised.

A second disposable application path combined this runtime, its Linux starter
catalog and source-matched Core/Shell inputs from
`89967cd14f42b42fad474ec23b515c3368ecc02f`. Existing v2 release verification passed
without creating a home. The installed HTTP rehearsal then explicitly selected
SQLite for its disposable home, paired and renewed a client binding, recovered
from an idle Core-child crash in 4.588 seconds, and renewed the same binding after
a complete supervisor stop/start without new pairing. Wrong-Origin renewal was
refused, the stopped database passed integrity checking, and both runtime
inventories remained unchanged.

This is HTTP-client evidence, not browser IndexedDB/UI or native service-login
qualification. The artifact parser still has only the Safari observation format.
The private fixture therefore retains the actual, unexercised Mac Safari
coordinate and original Mac Node/npm build evidence; neither is relabeled as a
Linux observation. Native Firefox 153.5.0esr was measured separately but was not
substituted into that contract or exercised through the UI. The macOS-only
desktop CLI wrapper also remains separate from this generic installed-runtime
rehearsal. Extending the v2 browser-evidence format and Linux desktop entrypoint
is still required for a complete Linux installation experience.

The focused command passed 85 tests:

```sh
.venv/bin/python -m unittest \
  tests.unit.release.linux_runtime.test_application_runtime \
  tests.unit.release.linux_runtime.test_python_runtime \
  tests.unit.release.linux_runtime.test_python_archive \
  tests.unit.release.linux_runtime.test_odbc_wheel \
  tests.unit.release.web_shell_distribution.test_desktop_dependencies \
  tests.unit.release.web_shell_distribution.test_desktop_runtime \
  tests.unit.release.foundation.test_release_repository -q
```

Ruff, diff, eight scoped structure checks and their parent-directory budgets passed.
Inventory-only discovery validated 18,890 test identities in 1,632 modules;
full product suites were not run.
Preparation failures and their corrections, installed HTTP results, source
comparisons and the case-preserving runtime archive are retained under
`/private/tmp/branespace-linux-application-20261015`. The disposable container
was removed after its processes stopped. The upstream malformed CRT declaration,
redistribution-policy approval, complete legal closure, OS-range qualification,
native browser/login coverage and public release remain separate. No canonical
compatibility lock or final release artifact was rebuilt.

### Native Linux Firefox observations — R&D checkpoint (2026-10-15)

The v2 artifact and compatibility formats now accept a closed Linux Firefox
observation alongside their existing Safari format. The Firefox observation
records the native architecture, exact version/build, browser executable and
application metadata digests, and exact geckodriver executable/version digests.
Legacy v1 stays Safari-only. Explicit browser platform/architecture facts must
agree with the declared runtime profile. The compatibility schema validator now
enforces exactly one alternative, preserving the existing Safari constraints.

`tools.web_shell_browser_support.firefox` reuses the bounded W3C client and
retained-process supervision. It requires explicit root-owned native Linux
executables, creates a private disposable headless profile, checks the actual
session's version/platform/`moz:buildID`, and compares input coordinates again
after shutdown. It downloads nothing and does not grant release qualification.
Existing Safari selection and single-attempt handling of ambiguous effects remain
unchanged.

A real Debian 13/aarch64 rehearsal ran as uid 65534, without external networking,
using Firefox 153.5.0esr (build 20261006170429) and Mozilla geckodriver 0.37.1.
The driver archive was checked against its published SHA-256 before extraction.
The actual browser passed secure-loopback fetch, EventSource, ECDSA P-256 signing,
refusal to export its private key, and IndexedDB CryptoKey storage. After a page
refresh, the restored non-extractable key signed successfully and its public key
verified the signature. Final-source execution and normal cleanup passed in
3.747 seconds. Killing only the disposable test client also drained all browser
descendants; that check passed in 2.402 seconds. No binding or private key material
was exported as evidence.

The initial probe exposed two test-input errors and a container-init issue;
failure diagnostics were retained before correction. The successful fixture used
Docker init to reap orphaned children. Cleanup validation was not weakened.
These are native browser primitive and lifecycle checks, not an installed Shell
onboarding or background service-login rehearsal. Full Firefox distribution
dependency custody, Linux release qualification and public support claims remain
separate from these executable/build observations.

Focused verification covered 120 distinct test cases across these commands:

```sh
.venv/bin/python -m unittest \
  tests.unit.release.web_shell_browser.test_firefox \
  tests.unit.release.compatibility.test_schema_alternatives \
  tests.unit.app.runtime.test_web_shell_release_custody \
  tests.unit.release.web_shell_distribution.test_web_shell_artifact \
  tests.unit.release.web_shell_distribution.test_web_shell_compatibility
.venv/bin/python -m unittest discover -s tests/unit/release/web_shell_browser -t .
.venv/bin/python -m unittest \
  tests.unit.release.compatibility.test_compatibility_lock \
  tests.unit.release.web_shell_distribution.test_web_shell_candidate_preparation
```

The first two commands passed 51 and 47 tests, including 11 overlapping Firefox
cases. The third passed 32 of 33 initially: its document-link check found an
existing link to an R&D source document presented as a packaged release link.
The backup runbook now uses the repository's explicit `Source only` label, and
that exact failing test passed on rerun. Nine focused desktop-service and Shell
restart architecture tests also passed. No full product suite or qualification
gate was run. Inventory-only validation records 18,910 tests in 1,634 modules.

Ruff and diff checks passed. Eleven affected structure scopes passed. The schema
directory still reports two pre-existing size violations in untouched v1 files:
`acceptance-audit-v1.schema.json` (1,419 lines) and
`compatibility-lock-v1.schema.json` (1,092 lines). The changed v2 schemas remain
within the limit; no structural exception was added. Disposable observations and
failure diagnostics are retained under
`/private/tmp/branespace-linux-browser-20261015`. The browser containers and the
temporary local image were removed after verification. The user's development
home and PyCharm runtime were not used or stopped.

### Installed Linux Firefox setup and recovery — R&D checkpoint (2026-10-15)

A disposable installed application assembled from Core/Shell commit
`b2264f457591d18ecd8b5e16bb197432b5da4780` passed seven real-browser checks on
Debian 13/aarch64, Python 3.14.8 and Firefox 153.5.0esr. It ran as uid/gid 65534
with external networking disconnected and builder Python inaccessible. The
installed runtime contained all 38 selected dependencies. The Linux test fixture
retained every non-manifest Shell payload and the actual Mac Node/npm build
receipt byte-for-byte; its narrow compatibility inputs are disposable R&D
inputs, not qualified support bounds.

The browser displayed all five storage choices, explicitly created a SQLite
home, and completed normal browser pairing with a non-extractable IndexedDB key.
Page refresh restored the same binding. After an idle Core-child crash, browser
navigation recovered the same instance and binding. A full supervisor stop/start
followed by browser navigation also preserved the binding, installation identity,
origin and storage configuration without issuing another pairing credential.
Stopped-instance SQLite integrity was `ok`. These checks establish reconnection
after navigation; automatic recovery without navigation was not established.

The passing command was:

```sh
docker exec --user 65534:65534 --workdir /tmp \
  --env HOME=/tmp/linux-shell-rd --env PYTHONDONTWRITEBYTECODE=1 \
  branespace-linux-shell-rd-20261015 \
  '/tmp/linux shell app/runtime/bin/python3.14' -I -B \
  /tmp/linux-shell-rd/installed_browser_probe.py browser-fifth
```

The subsequent `onboarding-sixth onboarding` run used the same command prefix
and a loopback-only model protocol fixture. Model discovery and selection worked,
but **Save and review permissions** failed while publishing the bounded runtime
generation. A normal runtime-loader diagnostic identified only Local Linux
Computer Provider 0.1.0 as `failed_entrypoint`; the other activated runtimes
loaded. Its native admission explicitly requires Python 3.14.7 and kernel
7.0.12-linuxkit, while this installed candidate uses Python 3.14.8 and kernel
7.0.14-linuxkit. A direct admission probe reproduced
`LocalLinuxProviderUnavailableError`. Its separate private CPython launcher
recognition still passed. No provider admission was bypassed and no command
execution was attempted through the unavailable provider.

Full onboarding permission completion and a conversation therefore remain
unproven on this candidate. The next slice is a separately tested Linux
computer-provider admission update, followed by the same installed browser
scenario. The Shell's v2 compatibility policy does not itself waive this
provider's independent admission checks.

Initial assembly failures came from disposable fixture permissions: Git-tracked
file modes had been changed before verification. Restoring the exact tracked
modes made application assembly pass. Browser-harness selector and model-fetch
expectation errors were also corrected after preserving their failure records.
The installed application source was unchanged throughout the browser runs.

Results, input digests, failure diagnostics and the final R&D harness are retained
under `/private/tmp/branespace-linux-shell-20261015`; `summary.json` separates the
seven passing checks from the onboarding blocker. Browser and application
processes drained after each run. The disconnected disposable container is
retained for follow-up. The user's development home and PyCharm runtime were
neither used nor stopped. This was a real-interface R&D investigation. No product
suite or qualification gate was run, and no canonical compatibility lock or final
release artifact was produced. This checkpoint changes documentation only and
was checked with `git diff --check` and retained-result assertions.

### Linux computer admission and conversation — R&D checkpoint (2026-10-15)

Official plugin monorepo commit `846e043` updates Local Linux Computer Provider
to 0.1.1. It recognizes the observed Python 3.14.8/kernel 7.0.14-linuxkit pair
alongside the previously tested 3.14.7/7.0.12 pair. Interpreter build, ABI, debug
and GIL flags, kernel build, current principal and the private CPython launcher
remain checked. Mixing the two pairs is rejected. These are narrow native R&D
envelopes; this change establishes neither general Linux support nor a new
containment claim. The provider remains `trusted_host`, `containment=none`.
No Registry version was published.

The final provider bytes passed 27 native tests in the disconnected Debian 13
container, using the installed Python 3.14.8 and Core runtime with builder Python
inaccessible. The checks cover admission, principal and launcher drift, literal
arguments, binary output, environment/stdin handling, deadline/output limits,
cancellation, launch failure, uncertain reaping, and Core worker/supervisor
custody. All passed without skips in 2.677 seconds. After strengthening the
positive admission fixtures to use independently written host observations,
14 focused admission/resource tests passed on the Mac; runtime bytes were
unchanged. Ruff, format and affected-directory structure checks also passed.

The native test command used the existing isolated container:

```sh
docker exec --user 65534:65534 --workdir /tmp \
  --env PYTHONDONTWRITEBYTECODE=1 branespace-linux-shell-rd-20261015 \
  '/tmp/linux shell app/runtime/bin/python3.14' -I -B \
  /tmp/linux-provider-candidate/run_native.py
```

The installed browser run `provider-third onboarding` then passed 15 checks:
explicit SQLite selection among all five database choices, browser pairing,
five-step onboarding, explicit model and relevance permissions, one conversation
through a loopback-only model protocol fixture, refresh, Core-child crash and
full supervisor restart. Recovery in that run included page navigation. Binding,
installation identity, origin and storage selection persisted; stopped-instance
SQLite integrity was `ok`. This validates the installed wiring with a deterministic
model fixture, not model quality or general machine compatibility.

Two later runs exposed separate failures. `provider-automatic` accepted a first
turn but failed with `sequential_run_preparation_unavailable` before any Agent Run
or model inference. Subsequent first turns succeeded, so this intermittent
preparation failure remains unresolved. `provider-automatic-diagnostic` completed
the conversation but, after the Core crash, recovered browser authority while
leaving the profile list unavailable and the composer disabled. That run made no
page navigation after the crash. Failed homes and bounded diagnostics are
preserved under `/private/tmp/branespace-linux-provider-20261015`, alongside the
native results and the passing navigation-based browser run.

### Profile refresh after Core recovery — R&D checkpoint (2026-10-15)

Core/Shell commit `c8fd8de6` refreshes each retained conversation view's read-only
profile observations when the existing host authority state returns to `active`.
The existing controller preserves the selected profile and drafts, coalesces
invalidations for inactive views, and rechecks exact run permissions. It does not
retry a submission or grant permission. A suspended connection does not refresh;
revoked run permission continues to disable Send while allowing draft editing.

The new regression scenarios failed before the fix. The following focused checks
now pass:

```sh
cd shell/web
npm run test:interaction -- \
  src/host/workspace/composition/WorkspaceChrome.interaction.test.tsx \
  src/modules/agentic/profiles/selection.interaction.test.ts \
  src/modules/agentic/profiles/loading.interaction.test.ts
npm run typecheck
```

All 40 tests passed. An existing spatial-view test also failed on an isolated
unchanged checkout because it clicked a removed Refresh button. It now delivers
a conversation-stream snapshot and checks updated content with the same cards
and canvas. The affected composition directory passes the structure checker:
nine entries, maximum 973 source lines. `git diff --check` passed.

A freshly prepared disposable Shell from that commit then passed all 17 installed
Firefox checks, including a new conversation after a Core-child crash and another
after a full supervisor restart, **without page navigation** after either event.
The same browser key, binding, installation identity, origin and storage selection
persisted, no new pairing was issued, and stopped-instance SQLite integrity was
`ok`. Core-crash recovery plus the next conversation took 26.511 seconds. This is
one successful integrated run, not a startup-time or reliability guarantee.

```sh
docker exec --user 65534:65534 --workdir /tmp \
  --env HOME=/tmp/linux-provider-onboarding-rd --env PYTHONDONTWRITEBYTECODE=1 \
  branespace-linux-shell-rd-20261015 \
  '/tmp/linux shell reconnect candidate/runtime/bin/python3.14' -I -B \
  /tmp/linux-provider-onboarding-rd/installed_browser_probe.py \
  reconnect-first onboarding automatic
```

This reused the unchanged Core wheel after verifying that `branespace/` and
`pyproject.toml` were identical to its source commit `b2264f45`. The new Shell's
actual build receipt and every non-manifest payload were preserved; Linux/Firefox
compatibility inputs were constructed only inside the disposable fixture. The
new candidate and the earlier failing app copies remain separate. Inputs, hashes,
the harness, passing results and bounded child diagnostics are retained under
`/private/tmp/branespace-shell-reconnect-20261015`. Browser, Core and Shell children
all exited after the run. The isolated container is retained without external
networking. The development home and PyCharm runtime were only inspected for the
owner's separate process question; no process there was stopped or modified.

The earlier intermittent `sequential_run_preparation_unavailable` failure remains
an open investigation. No exhaustive suite, public publication, canonical repin
or release qualification was performed.

### First-turn preparation diagnostics — R&D checkpoint (2026-10-15)

The preserved `provider-automatic` failure occurred before any Agent Run or
model inference. Its accepted profile remained active at the same revision;
its accepted limits were unchanged. The next focused fresh-home run completed
onboarding and its first conversation, so the earlier intermittent failure is
still unresolved. Repeated success is not an explanation of that failure.

Commit `073e05e9` connects three previously silent sequential-conversation
preparation catches to the existing content-free Run diagnostic reporter. They
record the fixed stage, bounded Core code locations and recognized storage-port
error categories. Initial challenge preparation now uses the same reporter
instead of logging raw exception prose. No prompt, model input, provider path,
credential or exception message is added to these diagnostics. Logging failure,
including a throwing logging handler, cannot change known pre-dispatch failure
or skip preparation cleanup. Canonical turn outcomes and retry authority are
unchanged.

The diagnostic tests were aligned with the existing storage-port error categories
instead of expecting SQLite-specific exceptions at the application boundary.
The focused command passed 30 tests on the Mac:

```sh
.venv/bin/python -B -m unittest \
  tests.unit.app.services.agent_sessions.test_sequential_start_diagnostics \
  tests.unit.app.services.agent_sessions.test_sequential_presenter_binding \
  tests.unit.app.services.agent_sessions.test_function_tool_start_diagnostics
```

The same 30 tests also passed inside the installed Linux runtime with a declared
source overlay. An attempted full application launch with that overlay was
correctly rejected: the modified installed Core did not match its exact wheel.
The failed start is retained. No release verifier was bypassed. A matching
Core wheel and Shell were then built once from `073e05e9` as disposable R&D
inputs, installed into another app copy, and passed the normal integrity check.
The wheel SHA-256 is
`84d695e496f8616cd0739931baba465e5d926199f5e873955d205790db68e44e`.

That matching candidate passed 13 browser checks covering storage selection,
pairing, onboarding, explicit permissions and the first conversation with the
loopback model fixture. Stopped-instance integrity was `ok`; bounded diagnostics
contained no Run failures. The focused browser command was:

```sh
docker exec --user 65534:65534 --workdir /tmp \
  --env HOME=/tmp/linux-provider-onboarding-rd --env PYTHONDONTWRITEBYTECODE=1 \
  branespace-linux-shell-rd-20261015 \
  '/tmp/linux shell matched diagnostics candidate/runtime/bin/python3.14' -I -B \
  /tmp/linux-provider-onboarding-rd/first_turn_probe.py first-turn-matched onboarding
```

Ruff, format and `git diff --check` passed. The three affected code directories
pass the structure checker, with 7, 12 and 8 entries and maximum source-file
lengths of 956, 963 and 983 lines respectively. Commands, hashes, failed and
passing results, diagnostic fields and the exact R&D harness are retained under
`/private/tmp/branespace-turn-preparation-20261015`. Test browser, Core and Shell
processes exited. The user's development runtime and home were untouched.
No exhaustive gate, canonical repin, public publication or qualification occurred.
The next implementation slice is the Linux desktop CLI and existing systemd
user-service path; the first-turn investigation remains open for the new bounded
diagnostics to resolve on recurrence.

### Linux desktop command wiring — R&D checkpoint (2026-10-15)

Commit `192f5ede` connects the installed `shell desktop` interface to the
existing personal systemd user-service implementation. Ordinary status/open,
explicit background enrollment, storage review, app re-registration and resume
now admit Linux. Local macOS bundle inspection/replacement still rejects Linux
before reading a candidate or starting an operation. Closed native responses
also distinguish unsupported OS-user/configuration/manager profiles without
exposing diagnostic prose.

Two application paths previously constructed `LaunchAgent` directly: resume
after storage review and validation of an old registration before app update.
Both now use the existing platform manager. Linux update review therefore
checks the actual unit bytes and loaded definition, including changed fragments,
drop-ins and pending reloads. Current release/storage admission and settled
foreground shutdown still precede resume. The update attention hold still blocks
ordinary startup; no database choice, pairing authority or effect is replayed.
This applies ADR-162's accepted personal-login profile without changing it.

Four new regression cases first reproduced three failures and one error on the
unchanged implementation. After the fix, the following command passed 76 tests:

```sh
.venv/bin/python -B -m unittest \
  tests.unit.app.desktop.test_cli \
  tests.unit.app.desktop.test_application \
  tests.unit.app.desktop.test_storage_review \
  tests.unit.app.desktop.test_app_update \
  tests.unit.app.desktop.test_systemd \
  tests.unit.app.desktop.test_replacement \
  tests.architecture.application.test_desktop_service_boundary
```

The first five modules also passed 55 tests using the actual wheel-installed
Linux Core. No source override was used. A matching disposable Core wheel and
Shell were built from the same commit; the installed desktop `verify` command
passed before creating a home. The wheel SHA-256 is
`2965d8461c67e3ab3f9b941293e6308631631bc78f8b93d0125ea6e1c9f96518`.

Ruff, formatting and scoped structure checks pass. The CLI, runtime and test
directories contain 3, 12 and 13 entries, with maximum source lengths of 148,
270 and 343 lines. Private inputs, commands and fixture diagnostics are retained
under `/private/tmp/branespace-linux-desktop-20261015`. No canonical artifact,
compatibility lock, release qualification or public distribution was advanced.

The installed browser/systemd rehearsal completed all five onboarding steps,
explicit permission review and a conversation. Real desktop Enable handed the
foreground instance to the user service. Duplicate Enable preserved its PID;
Open returned only the same origin. The same browser completed another
conversation after that handoff and a third after explicit desktop Stop/Resume,
without navigation or re-pairing. Storage selection, installation identity and
the non-extractable browser binding remained unchanged.

Restarting the actual test user's systemd manager automatically started the
registered service with a new PID. The same browser binding and command authority
recovered, but the next Send reported **"Run controls could not be checked"**.
That installed scenario failed and remains open. The stopped failure database
contains exactly three durable turns and passes `PRAGMA integrity_check`; the
fourth message was not submitted or automatically replayed. No task-limit hit
occurred in the test user's service hierarchy. The next diagnostic must identify
the failing read/currentness boundary rather than infer a cause from the generic
UI error. Relevant read paths are `bootstrap/runControlsState.ts` and
`bridge/agents/runControlsClient.ts`; both retain authority fences. This is
distinct from the earlier accepted-turn preparation failure.

A separate focused storage/update-review rehearsal passed eight checks. It
verified the same installed bytes, created storage and a browser binding,
enrolled the user service, and explicitly re-registered a changed disposable
compatibility envelope at the same paths. Ordinary Open remained blocked during
the review hold. After the existing UI's return-to-Branespace action, explicit
Resume settled the foreground Core and started systemd with the same binding.
Removal deleted only the owned service registration. This checks re-registration
and storage-reviewed resume; it does not exercise replacement of Linux binaries
or qualify a download/update channel.

The earlier review fixture incorrectly waited for a second native launch URL.
The already paired instance uses the existing return button instead; the failed
attempt is retained separately. Final read-only checks found no owned service
units, saved selections, Core/Shell/browser processes or held runtime locks.
All four initialized test homes passed SQLite integrity checks and were retained,
including the three-turn recovery failure. The disposable container is stopped.

The container uses Debian 13/aarch64, bundled Python 3.14.8, Firefox 153.5.0 and
systemd 257. It has no external network or host mounts. Its private cgroup mount
needed writable access for systemd. Fixture corrections are retained separately:
temporary mounts initially hid Docker-copied inputs; the browser test-driver
scope inherited a 76-task limit; and a foreground helper initially retained its
session lock after shutdown instead of matching the real entrypoint's context
manager. Inputs/workspaces now use the test account's home, only the driver scope
uses the existing 512-task container ceiling, and the helper releases custody.
The corrected installed recovery failure above is not counted as a pass.
Neither these container checks nor a user-manager restart prove physical
login/logout, reboot, sleep/wake or release eligibility.

## Workspace interaction during recovery — R&D checkpoint (2026-10-15)

The installed `192f5ede` Linux failure was narrowed to Send remaining clickable
while command authority was reconnecting. A closed diagnostic trace observed
`runControls.source.refresh()` reject `state_unavailable` before any controls
request was sent. Automatic recovery then read both controls endpoints with
HTTP 200 about one second later. No eleventh turn was admitted; ten earlier
synthetic turns had completed. This was a pre-admission UI race, separate from
the intermittent accepted first-turn preparation failure tracked above.

Source checkpoint `79c60613` makes the mounted bundled workspace `inert` whenever
command authority is not active. Native browser interaction pauses while the
existing view, draft and selected profile remain mounted. The existing command
checks and active-transition refresh remain authoritative. Recovery does not
submit a draft, grant permission or replay an external effect. This implements
ADR-162's existing recovery behavior without changing its authority boundary.

Focused validation used these commands from `shell/web` with the existing Node
runtime at `/private/tmp/branespace-portability-20261014/build-tools/bin/node`:

```sh
node node_modules/vitest/vitest.mjs run --environment jsdom \
  src/host/workspace/composition/WorkspaceChrome.interaction.test.tsx \
  src/bootstrap/runControlsState.test.ts \
  src/modules/agentic/turns/runControls.interaction.test.ts
node node_modules/vitest/vitest.mjs run --environment jsdom \
  src/host/workspace/composition/ShellCompositionWorkspace.interaction.test.tsx
node node_modules/typescript/bin/tsc --noEmit
```

The 47 plus 10 tests and type check passed. The three strengthened authority
regressions failed before the change and pass afterward, including retained
view/draft/profile, locked and suspended states, revoked grants, and no automatic
submission. A stale tooltip expectation also failed on a clean `1e4498a9` source
export; its assertion was corrected to the existing “Spatial unavailable” copy.
Scoped structure checks and `git diff --check` passed. jsdom's existing unimplemented
`scrollTo` notices remain unrelated to these assertions.

Diagnostic outputs are retained under
`/private/tmp/branespace-run-controls-20261015`. The original three-turn failure
home was copied before later probes; those probes recorded every additional
synthetic turn. Test-driver mistakes (multiline transport validation, the fetch
receiver, and observer realm) are preserved separately from the reproduced
product race. The fix's source-matched disposable pair is prepared under
`/private/tmp/branespace-recovery-fixed-20261015`; it is not a canonical release
artifact or qualification record.

The installed `79c60613` Core/Shell pair passed a focused native Firefox check
on Debian 13/aarch64. During Stop/Resume, the mounted workspace became natively
inert: Send was excluded from pointer hit testing, focus left the workspace, and
an actual WebDriver Return key admitted no turn. Recovery restored the same
mounted view, composer and exact unsent draft. It did not submit automatically.
The next explicit Send completed normally. Restarting the actual test user
manager repeated the inert/active transition, changed the service PID, retained
the same browser binding and draft without page navigation, and allowed another
explicit Send. This is a user-manager restart, not a physical reboot.

The fresh full workflow preceding that focused check completed database choice,
pairing and all five onboarding steps, but its first accepted turn failed before
dispatch. Its closed diagnostic identifies mounted computer-resource declaration
drift, separate from the fixed Send race; the differing field remains under
investigation. The original failed turn and a stopped baseline copy are retained.
The focused recovery check explicitly opened a separate conversation, completed
three new turns, and left the failed turn unchanged. It is therefore focused
recovery evidence, not a passing fresh integrated installation workflow.

`recovery-focused-v1-result.json` and `recovery-focused-v1-cleanup.json` record the
observations. Read-back found three completed turns and the preserved failed turn,
SQLite integrity `ok`, unchanged instance identity/port/storage, no registered
test service or saved selection, no held runtime locks, and no remaining test
Core, Shell, browser or model process. The exact installed pair had no Core source
overlay; its earlier application-preparation receipt is retained only as baseline
provenance for the changed disposable copy. No release qualification was run.

The native coordinator was run with
`.venv/bin/python -I -B /private/tmp/branespace-recovery-fixed-20261015/run_focused.py`;
its bounded wrapper invokes the installed interpreter as the container's existing
non-administrator account and restarts only that test account's user manager.

Two subsequent fresh-home diagnostics retained the installed artifacts and
inserted a disposable Core-child observation wrapper, preserving the original
resource checks and exceptions. The first reached model dispatch but exceeded
the browser response deadline while global tracing remained enabled. The second
removed global tracing after attaching a narrow provider observer and completed
database choice, all onboarding permissions and the first conversation. Neither
reproduced declaration drift, so no differing field or correction is yet proven.
Stopped read-back found one completed turn in each diagnostic home; the first
browser deadline remains a failed test despite its later durable completion.
These instrumented runs do not replace the uninstrumented installation gate.
Results and cleanup observations are under
`/private/tmp/branespace-linux-declaration-20261015`. The container was stopped
after retaining both homes and verifying released locks and database integrity.

Two further disposable probes (`descriptor-drift-v3` and `descriptor-drift-v4`)
also completed fresh onboarding and the first conversation. The first observer
could not inspect the wrapped callback; the second observed the underlying
native callback. Neither reproduced resource declaration drift or changed its
implemented checks. `continuation-summary.json` records both stopped homes with
SQLite integrity `ok`, one completed turn each, released runtime locks, no test
service or saved selection, and no remaining runtime/browser process. The
network-isolated container was stopped. These additional instrumented successes
do not explain or close the original intermittent failure.

## Reloaded profiles and held-message recovery — R&D checkpoint (2026-10-15)

A report from the owner's development instance exposed two independent UX
defects. These focused fixes do not change approval authority, routing policy,
or the queued-input state machine.

The composer's profile loader already allowed 20 seconds, but its shared HTTP
catalog reader aborted at eight seconds. Chrome reproduced the catalog abort
at 8,005 ms after a reload; connection queuing accounted for roughly three
seconds. Explicit Retry succeeded, with the sequential catalog taking 5,753 ms.
The shared reader now uses the same bounded 20-second budget. Reader cancellation,
shared-request isolation, expiry and fresh-read behavior are preserved. A real
reload then completed without Retry, with the sequential catalog taking 9,679 ms.
This resolves the conflicting deadlines; it does not establish fast catalog
loading. Availability inspection and startup contention still warrant a separate
performance investigation.

The held follow-up was a failed routing attempt, not a permission request for
small talk. Read-only inspection found a paused queue, `routing_failed`, no
started turn and no classifier invocation. The saved Task Router had no settings
record. Its implementation requires a classifier, but its schema had previously
made that field optional. Plugin checkpoint `24e10cc` makes `classifier_model`
required. Core's existing generic configuration validation then excludes an
unconfigured router from ready choices and rejects profile creation before model
work. The generic routing contract still permits deterministic routers without
a classifier; deliberate fixture variants retain that coverage.

The Shell now displays a visible **Could not route · Review** button for this
case. Its dialog explains the failure and the explicit copy/resume/send recovery
steps. Other known hold reasons have distinct labels, while unknown outcomes
retain the warning to inspect the conversation before resubmitting. Raw internal
reasons are not displayed. The former information button opened successfully
during investigation, so a separate broken-click defect was not reproduced.
The new presentation removes the misleading “Needs review” label and makes its
existing recovery action apparent. Saved routing profiles also retain **Open
router settings** and **Refresh router choices** when their router is unavailable.

Chrome verified the new button and dialog in the existing conversation. Inspection
did not resume the queue, resend the prompt, choose a classifier, change grants,
or restart the development Core. The owner still needs to choose/configure the
router's classifier and review the affected profile before explicitly submitting
again. Source validation does not retroactively configure an installed plugin.
Local diagnostic material and the UI screenshot are retained under
`/private/tmp/branespace-chat-recovery-20261015`.

Focused validation from `shell/web`, using the same Node runtime as above:

```sh
node node_modules/vitest/vitest.mjs run --environment jsdom \
  src/bridge/agents/agenticClient.test.ts \
  src/modules/agentic/queue/controller.test.ts \
  src/modules/agentic/profiles/loading.interaction.test.ts \
  src/host/system/profiles/routing/RoutingProfileRepair.interaction.test.tsx \
  src/host/system/profiles/routing/routingProfiles.interaction.test.tsx \
  src/modules/agentic/queue/approvalDelivery.interaction.test.ts
node node_modules/typescript/bin/tsc --noEmit
```

All 89 frontend tests and the type check passed. Existing jsdom `scrollTo`
notices remain unrelated. Core checks used:

```sh
.venv/bin/python -B -m unittest tests.integration.agents.routing.test_inspection
.venv/bin/python -B -m unittest \
  tests.integration.agents.routing.test_inspection.MountedRoutingInspectionTests.test_required_classifier_is_rejected_before_profile_creation_or_model_work \
  tests.integration.agents.routing.test_invocation
.venv/bin/ruff check tests/integration/agents/routing/runtime_fixture.py \
  tests/integration/agents/routing/test_inspection.py \
  tests/integration/agents/routing/test_invocation.py
.venv/bin/ruff format --check tests/integration/agents/routing/runtime_fixture.py \
  tests/integration/agents/routing/test_inspection.py \
  tests/integration/agents/routing/test_invocation.py
```

The nine inspection tests and the 18-test invocation/strengthened-inspection
selection passed (26 distinct tests). The plugin's documented unittest command
passed all 22 tests; its Ruff checks and both repositories' `git diff --check`
passed. Scoped structural checks passed for the four affected Core/Shell
directories. The plugin root still has its existing mixed metadata/source-folder
layout, which the default structural checker reports; this change adds no files
there and does not claim full structural compliance. No exhaustive suite, release
artifact, compatibility repin, installed-plugin upgrade or qualification was run.

### Router setup follow-up (2026-10-15)

The subsequently approved [initial-classifier policy](../plugins/router-classifier-defaults.md)
now initializes an unconfigured required classifier once: valid plugin-authored
defaults take precedence, otherwise setup uses the user's exact saved Basic
Inference default. Existing settings are preserved. Focused onboarding/startup
tests pass, and the existing Oracle-backed development home saved `gpt-6.1-sol`
automatically after normal maintenance, activation and restart. The browser
reconnected and the existing routing Profile was saved against that revision.
Its ordinary access review is available; no grant, inference or held-message
replay was performed during verification. This closes the missing initial
configuration gap while retaining the explicit permission and recovery steps.

### Linux command launcher R&D (2026-10-15)

Linux runtime preparation now includes `bin/branespace`, a POSIX command shim
that resolves its own GNU `readlink` path and executes the adjacent bundled
Python with `-I -B -m branespace`. It retains arguments, working directory,
terminal streams, exit status and signals. A PATH symlink remains a link into
the complete application; copying the command alone produces an actionable
error. `/bin/sh` and GNU `/usr/bin/readlink` are explicit prerequisites.

Preparation records the command bytes and permissions and checks the exact
Core version before and after relocation. This is source implementation, not
a new release artifact. The existing isolated Debian 13 aarch64 runtime
(Python 3.14.8, Core 0.1.0rc1) passed real `--version` and `--help` calls before
and after moving it to a path containing spaces and an apostrophe. The moved
command also passed through a relative PATH symlink with deliberately wrong
host Python commands, `PYTHONHOME`, `PYTHONPATH`, and a shadow module in the
working directory. No instance home was created. The test copy was removed and
the owned container stopped; the user's Oracle container was not changed.

Focused commands and outcomes:

```text
/bin/sh -n tools/web_shell/linux/branespace.sh
.venv/bin/python -m unittest tests.unit.release.linux_runtime.test_application_runtime \
  tests.unit.release.linux_runtime.test_launcher
```

Shell syntax passed. On macOS, 13 tests passed and the five native Linux tests
were deliberately skipped. The latter five passed under the bundled Python
in the disposable Linux container, covering literal arguments, stdin, working
directory, PATH links, relocation, missing runtime, exit status and SIGTERM to
the original process. Ruff, `git diff --check`, and structural checks of
`tools/web_shell/linux` and `tests/unit/release/linux_runtime` passed. Private
R&D observations are in `/private/tmp/branespace-linux-launcher-20261015/`.

No full application assembly, qualification, compatibility-lock update,
desktop menu integration, public installer or package-manager publication was
performed for this slice. AlmaLinux's older coreutils was inspected previously;
the new complete launcher scenario was exercised on Debian only.

### Linux desktop window and menu entry — R&D checkpoint (2026-10-15)

`tools/web_shell/linux/desktop_ui.py` adds a small native window over the existing
closed `shell desktop` commands. It uses Tk already present in the portable
Python runtime. Core retains instance selection, release verification, database
admission, pairing and service ownership. The window does not open a database,
interpret a pairing URL, create permissions or own a second service manager.

The window offers setup/open, enable/resume background startup, explicit stop,
browser pairing, instance selection and storage/app-update review. It remembers
only the last explicitly chosen instance folder in a private local preference.
Missing preferences do not create a home; malformed or redirected saved paths
require an explicit choice. Status and actions run outside the Tk event loop.
Stale observations cannot replace a newer choice. Storage review waits for a
confirmed stop and the owned foreground launcher's exit; an uncertain stop never
advances or repeats. Closing an owned first-run window requires confirmation and
waits for settlement. Closing after background handoff retains the service.

Runtime preparation now captures `desktop/desktop_ui.py` and
`bin/branespace-desktop` alongside the terminal command. The graphical launcher
uses the same isolated bundled interpreter after relocation. A separate command
can prepare an inert menu entry without publishing it or registering a service:

```console
.venv/bin/python -m tools.web_shell.linux.desktop_entry \
  --application /absolute/private/Branespace \
  --output /absolute/private/preparation/branespace.desktop
```

The entry uses Desktop Entry quoting, a fixed `/usr/bin/env --` exec, and no
shell evaluation. The fixed exec handles GIO's executable check before literal
percent expansion. Paths containing `=` or control characters are rejected.
Real `desktop-file-validate` and GIO launches preserved spaces, apostrophes,
quotes, dollar/backtick characters, backslashes, Unicode and literal `%f`/`%u`.
This is preparation only; the installer still owns menu publication/removal.

Focused host checks passed 92 tests with 15 native Linux/display tests skipped:

```console
.venv/bin/python -m unittest \
  tests.unit.release.linux_runtime.test_desktop_protocol \
  tests.unit.release.linux_runtime.test_desktop_entry \
  tests.unit.release.linux_runtime.test_desktop_window \
  tests.unit.release.linux_runtime.test_application_runtime \
  tests.architecture.application.test_desktop_service_boundary \
  tests.architecture.repository.test_import_and_core_boundaries \
  tests.architecture.repository.test_repository_architecture_policy.RepositoryArchitecturePolicyTests.test_test_tier_manifest_covers_current_inventory
```

In the offline Debian 13 arm64 R&D container, the same protocol, entry and window
modules plus `test_launcher` passed all 33 tests under Xvfb. They cover real child
output limits and timeouts, environment isolation, private preferences, native
menu parsing, Tk button states, stale status, confirmed and uncertain shutdown,
window close, update selection and foreground-to-background handoff. Ruff and
shell syntax passed. Test-tier identities were refreshed by discovery only.

A separate installed native-window rehearsal used the unchanged
`BranespaceRecovery` Core/Shell/runtime and an already paired disposable home:
Open started its foreground workspace; Enable completed the systemd handoff;
closing the window retained the service; reopening attached to it; explicit
Stop/Open restarted the same instance. Installation identity, selected database,
origin and browser bindings remained unchanged. The fixture performed only local
model discovery/embedding work. The test stopped the service and removed its
registration afterward, retaining the home and a pre-test copy. A fresh-window
probe also confirmed that observation alone creates no instance.

The virtual display exposed a remaining visual prerequisite: this portable Tk
build lacks Xft and falls back to a small fixed font with the default Xvfb font
path. Debian `xfonts-scalable` made additional families available only with an
explicit server font path; it did not establish acceptable default rendering.
Font provisioning/readable typography, a real desktop login/Wayland session,
fresh end-to-end setup through the window, menu installation, package ownership
and release qualification remain. No application artifact was rebuilt, release
pin changed, public support range asserted or qualification performed.
Private results and screenshots are under
`/private/tmp/branespace-linux-desktop-ui-20261015/`.

### Linux shell revision stability — 2026-10-15

A controlled counterexample reproduced the earlier first-turn failure path:
creating and removing an unrelated directory at the container root changed the
Linux provider's advertised shell revision. Its hash included parent directory
timestamps, size and link count, although the executable, symlink route and
principal were unchanged. Core correctly rejected the changed mounted
declaration before model dispatch. The original intermittent incident did not
capture the triggering filesystem mutation; this proves a concrete cause of
the same failure, not that incident's exact historical trigger.

Local Linux Computer Provider `0.1.2` retains directory device, inode, mode and
owner in the revision, along with complete symlink/executable identity and
executable bytes. It excludes directory fields changed by unrelated children.
Full before/after route observations still reject changes during a single read;
unsafe ownership or permission, executable/symlink drift and directory
replacement still reject or rotate the resource. Core's exact declaration seal,
permissions and registered contract are unchanged. Normal installation and
activation are required; loaded plugin releases are not patched in place.

The seven new focused tests first reproduced the directory-churn regression
against `0.1.1`, then passed with the correction. The complete focused Linux
provider set passed **34 tests, zero skips**, against installed Core and portable
CPython 3.14.8 as uid/gid 1000 in the offline Debian 13 arm64 container. Coverage
includes real execution, cancellation, output/deadline limits, exact staged Core
supervision and parent/worker death. Ruff check, Ruff format check and scoped
source/test structure checks passed. No exhaustive suite was run.

```console
PYTHONPATH=../branespace_plugins/agentic_computer_resource_local/plugins/provider.computer.local_linux \
  .venv/bin/python -B -m unittest discover \
  -s ../branespace_plugins/agentic_computer_resource_local/tests/linux \
  -p test_shell_identity.py -v

docker exec --user 1000:1000 --env HOME=/home/bs-test \
  --env TMPDIR=/home/bs-test/temporary --workdir /home/bs-test \
  branespace-linux-desktop-manager-rd-20261015 \
  /home/bs-test/BranespaceRecovery/runtime/bin/python3.14 -I -B \
  /home/bs-test/shell_identity_tests.py
```

The installed Firefox comparison used separate disposable homes and the same
frozen Core/Shell/runtime. The corrected application copy changed only this
plugin source; its existing preparation records remain baseline provenance,
not qualification of the modified copy. Each run chose SQLite explicitly from
all five available storage choices, completed pairing and onboarding, and
granted the normal permissions. After identical controlled directory churn,
`0.1.1` failed its first turn at the mounted-resource seal before any chat/model
generation call. With normally activated `0.1.2`, four explicit conversations
completed across background handoff, Stop/Resume and an actual test-user service
manager restart. The browser binding, origin and unsent drafts survived without
page navigation or automatic message replay. Model calls used the local fixture.

The initial browser fixture hit an existing process limit before onboarding;
its failure was retained and the driver moved to a bounded, separate systemd
unit. That failed attempt is not counted as a product pass. A baseline cleanup
command also reported a missing service registration; the final independent
audit confirmed zero registrations or saved selections, both home locks free,
SQLite integrity `ok`, and no remaining runtime/browser processes. The isolated
container was stopped with its homes retained. Private evidence was copied to
`/private/tmp/branespace-linux-shell-identity-20261015/` on the host.

This is focused R&D and disposable integrated evidence. Native-window fresh
setup and typography, real graphical login/Wayland, sleep/reboot, clean-host
installation, wider platform admission and release qualification remain. No
compatibility pin, canonical artifact or public distribution was updated.

### Linux native fonts and desktop preparation — 2026-10-15

The unreadable window was reproduced under the same default Xvfb display and
system font packages. The original portable Tk reported its `x11` font backend
and rendered both the requested 22-point bold heading and body as fixed 9-point
text. Rebuilding the same Tk `9.0.4` with Xft rendered the requested bold heading
and proportional body text, without editing the display server's font path.
This matches the upstream runtime's [open Xft issue](https://github.com/astral-sh/python-build-standalone/issues/740).

`tools.web_shell.linux.application_runtime` now requires local `--tcl-source`
and `--tk-source` archives alongside its existing inputs. Their exact upstream
hashes are checked before compilation. The bounded build uses Tcl only for its
build tools/stubs and replaces one Tk library; Python, the runtime Tcl library
and Tk scripts remain unchanged. It records the compiler, build options, native
requirements, old/new library hashes and both upstream notices. The output
retains R&D/non-publication status and captures its complete provenance files.
Build failures and changed inputs do not overwrite the selected library.

The examined library needs only glibc `2.17` symbols and has no build-directory
search path. X11, Xft, fontconfig and their closed, observed system-library
closure remain explicit OS dependencies; installing Tk alone is insufficient.
The native experiment caught missing `libXft` in the minimal Debian image before
rendering. The installer must provide that closure, fonts and a desktop URL
opener. No package installation or download is hidden inside runtime preparation.

The automated preparation passed as uid/gid 1000 in an offline AlmaLinux 8.10
builder. Only `lib/libtcl9tk9.0.so` changed, and the application native audit
accepted all 95 images. Its exact prepared bytes were then used by the Debian 13
desktop tests. Thirty-four native window, command and menu tests passed without
skips, including a new check that the requested heading size and bold weight
actually render. Seventy-four focused host/architecture checks passed:

```console
.venv/bin/python -B -m unittest \
  tests.unit.release.linux_runtime.test_tk_runtime \
  tests.unit.release.linux_runtime.test_application_runtime \
  tests.architecture.application.test_desktop_service_boundary \
  tests.architecture.repository.test_import_and_core_boundaries \
  tests.architecture.repository.test_repository_architecture_policy.RepositoryArchitecturePolicyTests.test_test_tier_manifest_covers_current_inventory -q
```

Ruff check/format, scoped structure checks and the preparation CLI help passed.
The test inventory was refreshed by discovery only. No exhaustive suite,
compatibility repin, final application assembly or release qualification ran.
Private source pins, build logs, measured fonts and before/after screenshots are
under `/private/tmp/branespace-linux-tk-xft-20261015/`.

A fresh native-window workflow then passed with those exact prepared Tk bytes,
the existing frozen Core/Shell/runtime and the corrected computer provider. The
window remained read-only before Open. Open used the normal desktop URL opener
and exposed all five storage choices; the browser explicitly chose SQLite,
paired, completed five-step onboarding, selected local inference and embedding
fixtures independently and approved the usual permissions. Three explicit
conversations completed across background handoff and Stop/Open. Closing the
window left the service running; reopening retained the same instance, browser
binding, conversation and unsent draft without page navigation or automatic
submission. Cleanup stopped the runtime, removed its test service registration,
released both home locks and returned SQLite integrity `ok`.

The first fixture attempt lacked desktop command files; the second typed before
the browser's handoff lock cleared. Both failures were retained. The final
fixture installed the existing desktop commands and waited for the observed
locked-to-ready transition. Neither attempt is counted as a product pass.
The modified application's earlier preparation records remain baseline
provenance, not qualification of its new Tk bytes. The desktop and builder
containers were stopped with their homes and build evidence retained. Actual
graphical login/Wayland, physical sleep/reboot, clean-host installation, menu
publication, wider OS admission and release qualification remain outstanding.

## Profile-read deadlines — 2026-10-15 R&D

The rendered Settings and Agent-editor paths reproduced the reported cancellation
warning with delayed API fixtures. Their eight-second browser budget could expire
before the OpenAI provider's existing ten-second catalogue budget, followed by
composition validation. Profile reads now have twenty seconds; explicit model
discovery and validation have sixty seconds. Both remain cancellable on replacement
or disposal. Deadline failures have distinct timeout copy, drafts and loaded rows
survive, and no automatic retry or mutation-authority change was added.

The final focused interaction run passed 63 tests across profile reads, transport,
routing, function-tool panels and profile presentation. The System surface/read
run passed 28 tests; selection, mutation and configuration tests also passed.
TypeScript typecheck and diff whitespace checks passed. Scoped structure checks
passed for transport, catalogue, composition and routing. The adjacent unchanged
`FunctionToolProfileEditor.interaction.test.tsx` has an existing 1,023-line
structure violation; the edited function-tool controller is within the limit.

Read-only requests to the running development server completed in 0.006–0.557
seconds for runtime and plugin catalogue endpoints. This does not establish the
cause of every reported slow request: live OpenAI discovery, browser connection
queueing and cold-start performance were not measured. No live prompt was
submitted and no service was restarted. This is focused R&D evidence, not release
qualification.

## Shared application inputs for native package installations — 2026-10-15 R&D

Status: owner approved, 2026-10-15. R&D design; not architecture authority.
The accepted in-place ADR-162 amendment governs this boundary.

### Concrete requirement and observed blocker

The approved installation plan includes APT and DNF. Their ordinary system-wide
payloads belong to root and must be readable by each desktop user. The original
personal desktop loader applied the private service-file checks to both the
application and instance state: `application.app_spec` required the resources
directory to belong to the current uid, read `desktop.json` as a private file,
and applied the same owner check to the starter plugin catalogue. Thus a normal
root-owned package could not reach the existing setup workflow.

Application inputs contain distributed code and public release metadata. Instance
selection, service registration, locks, browser binding and credentials are
separate private state. The intended outcome is that two ordinary users can read
one installed application while each controls only their own instance and service.

### Approved bounded amendment to ADR-162

Admit read-only application input paths owned by the current OS user or by root
on macOS/Linux. Explicit application readers check regular file/directory types,
trusted ownership, path components and absence of group/world write permission.
The application metadata file may be readable by other users. Redirected paths,
untrusted owners, special files, malformed metadata and writable shared inputs
remain rejected. Preserve the existing contained-link rules for runtime contents.

Keep the private service/instance readers unchanged: a root-owned or another
user's operational record is not a substitute for the current user's record.
The same distinction applies to the inert bundled plugin catalogue. Reading it
never installs or activates a plugin, grants a permission or initializes storage.

The exact bundled interpreter, existing release verification, compatibility
admission and chosen storage provider remain required. Root ownership is not a
signature, acquisition approval or evidence of release qualification. Administrators
who can replace executable code remain inside the existing host trust boundary.

A personal in-app replacement operation must continue to refuse shared/package
paths. Native package-manager replacement, release signing, update sequencing,
active-runtime preservation and uninstall are separate remaining implementation
boundaries; this amendment does not authorize copying over a running application
or changing another user's registration. It adds no kernel primitive or new
service and grants no startup, pairing, maintenance or effect authority.

ADR-162 already owns installed application identity and personal startup. This
is a bounded in-place amendment clarifying application-input custody; a new ADR
number or normative companion is unnecessary. The register, security policy and
executable ownership invariants accompany the accepted amendment.

### Alternatives and verification results

Retaining private-only inputs would require a separate full application copy for
every user and complicate package ownership and updates. Broadly relaxing the
existing private file helper would expose service state to the same exception.
Separate application readers keep the change confined to distributed inputs.

The original failure was reproduced through the real installed desktop command
in the network-isolated Linux test container. With the separate application
readers, both private and root-owned read-only payloads reach inert setup status
without creating a home. A second ordinary user can read the same application,
but cannot write its metadata or read the first user's instance configuration.
The private service reader still rejects that shared metadata. Real changes to
catalogue ownership and write permissions are refused before setup; fixtures also
cover links, special files, malformed metadata, changing reads and bounded trees.

The complete disposable native-window/Firefox workflow passed from
`/opt/branespace-package-rd`: explicit storage selection, pairing, all five
onboarding steps, permissions, conversation, background service handoff, window
close/reopen, and Stop/Open recovery. The browser recovered in place with its
unsent draft retained and no automatic message replay. Cleanup removed the test
registration, released runtime locks and left SQLite integrity `ok`. Both the
bounded login session and test container were stopped afterwards.

This used a disposable application fixture with exactly three source files
overlaid and its local wheel/RECORD/compatibility hashes updated accordingly.
The unchanged installed release verifier passed. The fixture remains explicitly
`rehearsal_only`, with qualification not performed; no source pin, dependent
repository or canonical release artifact was changed. The model endpoint was an
isolated synthetic fixture, so these conversations demonstrate the installation
and lifecycle flow, not live provider quality.

The first browser attempt failed before onboarding because the test PAM session
inherited a 76-task cgroup limit. Firefox's child/thread creation failed with
`Resource temporarily unavailable`. A bounded test unit with its own 512-task
limit passed a blank-browser probe and then the complete workflow; no browser
security setting or product code was changed for that correction. Failure and
success records are retained in
`/private/tmp/branespace-package-ownership-20261015/`, including
`before.json`, `ownership-result.json`, `private-boundary-result.json`,
`window-first-failure.json` and `window-result.json`.

Focused commands and results:

```sh
.venv/bin/python -m unittest tests.unit.app.desktop.test_inputs tests.unit.app.desktop.test_application tests.unit.release.web_shell_distribution.test_starter_plugins tests.architecture.application.test_desktop_service_boundary -q
# 43 passed
.venv/bin/python -m unittest tests.unit.app.desktop.test_selection tests.unit.app.desktop.test_bundles tests.unit.app.desktop.test_replacement tests.unit.app.desktop.test_management tests.unit.app.desktop.test_app_update tests.unit.app.desktop.test_runner tests.unit.app.desktop.test_systemd tests.unit.app.desktop.test_storage_review tests.unit.app.desktop.test_cli -q
# 89 passed
.venv/bin/python -m unittest tests.architecture.application.test_desktop_service_boundary tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_current_decision_spine_contains_only_accepted_adrs tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_current_decision_spine_is_the_complete_accepted_corpus tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_cross_adr_amendments_have_reciprocal_metadata tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_normative_companions_are_exact_single_layer_and_status_bound tests.architecture.repository.test_project_metadata.AcceptedBrowserShellBindingAdrTests -q
# 20 passed, including 8 repeated desktop boundary tests
```

Ruff, changed-path structure checks and `git diff --check` pass. The test-tier
inventory validates 19,008 discovered tests across 1,643 modules; this is discovery,
not execution of the whole suite. The global metadata suite was not rerun; its
previous unrelated ADR-175 heading failure remains outside this slice. Actual
graphical login/reboot, native package installation/replacement and release
qualification remain unrun. No public package publication follows from these checks.

## Debian native package installation/removal — 2026-10-15 R&D

A disposable Debian package now passes initial installation, native-window and
browser lifecycle, and removal in Debian 13.7 arm64. The isolated container had
no network and no host mounts. The existing R&D application fixture was packaged
without rebuilding release artifacts, updating compatibility locks or repinning
dependencies. This is package feasibility evidence, not an APT repository,
production package recipe, upgrade policy or platform qualification.

The local package `branespace-rd_0.0.0~rd20261015.1_arm64.deb` contains the
application under `/opt/branespace-deb-rd`, a `/usr/bin/branespace-rd` symlink and
one desktop entry. Its control archive has only metadata and checksums: no
maintainer scripts, implicit service registration, startup or database creation.
All 12,391 application file/link records match the source fixture. Root ownership,
read-only shared inputs and `dpkg --verify` pass. Both ordinary test users can run
the installed CLI's status command without creating an instance.

The first `apt-get --no-download` local-file invocation failed with an internal
pathname error before installing the package. The failure was retained and
`dpkg-query` confirmed absence. Removing that flag, while retaining the
network-isolated container, installed the same bytes successfully; no dependency
download, upgrade or package replacement occurred.

The seven-minute native-window/Firefox rehearsal used the installed application
and its exact bundled interpreter. It presented all five storage choices before
explicit SQLite selection, completed browser pairing and five-step onboarding,
then completed three conversations against the synthetic local model fixture.
Native background handoff preserved the installation and browser binding; closing
the window left the instance running. Stop/Open recovered the same composer,
view and draft without automatic submission. Cleanup removed the test user's
startup registration, released both runtime locks and verified SQLite integrity.
This drives the real native window and OS URL opener; it does not test clicking
an actual desktop menu or logging in/rebooting a graphical machine.

`apt-get -y remove branespace-rd` then removed only the fixture package. The
application, command and menu entry disappeared; all 121 retained instance paths
kept their bytes, owner and permissions exactly. SQLite remained healthy with
three completed conversations. The test display/login units and the dedicated
container were stopped; the existing database container was untouched.

Host evidence and disposable scripts are retained in
`/private/tmp/branespace-deb-install-20261015/`, including `package-result.json`,
`window-result.json`, `removal-result.json`, the first failure, installation and
removal logs, and `running-window.png`. The retained package has SHA-256
`ddf8865d3c754c95a39f8cf21be4488c0fb353833108dcf88f5d96e3734ac290` and is
255,998,354 bytes. The stopped container retains that package and full file
inventories. This fixture is explicitly ineligible for public publication.

Active package replacement, multiple-user update coordination, RPM/DNF, signed
repositories, other CPU/OS combinations and release qualification remain open.
The personal in-app updater continues to refuse shared/package application paths.

## Windows runtime relocation and native control — 2026-10-15 R&D

### Observed runtime feasibility

The dedicated non-administrator Windows Server 2025 test account ran a copied
CPython 3.14.8 directory, then ran the same probe after that copy was moved into
`runtime relocated 20261015`. The earlier copy location no longer supplied the
interpreter. Both invocations used `-I -B`; executable, prefix, base prefix,
every Python search path and the inspected native extension modules resolved
inside the selected copy. The development source `.pth` hook was absent and
`branespace` was not importable through an ambient source checkout.

Both probes passed an in-memory SQLite query, ECDSA P-256 signing/verification,
TLS context verification settings, and creation/update/destruction of a native
Tk window. Observed versions were SQLite 3.59.4, OpenSSL 3.5.9 and Tcl 9.0.4,
with Tk reporting `win32`. The copies include the seven previously installed
test distributions, not the complete desktop dependency closure. No network TLS
exchange, prepared CA-root policy, Core installation, browser pairing, service,
update or reboot was tested by this probe. The original interpreter remained
installed; path assertions establish module selection, not clean-host readiness.

The remote records are retained under
`C:\Users\CodexBuddy\branespace-rnd`: `relocation-probe.py`,
`runtime-first-result.json` and `runtime-moved-result.json`. A first attempt
failed because remote keyboard entry changed characters in the disposable probe;
the faulty script was retained as `relocation-probe-input-failed.py`. Re-entering
the script through clipboard paste resolved that fixture failure. No product
source or Windows security policy was changed for these runtime checks.

The two successful commands were:

```powershell
& (Join-Path $bRuntime 'python.exe') -I -B $bProbePath $bRuntime (Join-Path $bWork 'runtime-first-result.json')
& (Join-Path $bMoved 'python.exe') -I -B $bProbePath $bMoved (Join-Path $bWork 'runtime-moved-result.json')
```

Here `$bWork` is the test directory above, `$bRuntime` is its original
`runtime-relocation-20261015` copy, `$bMoved` is the subsequently moved
`runtime relocated 20261015` directory, and `$bProbePath` is the retained probe.
The Mac's `/private/tmp/branespace-windows-runtime-20261015/observed-results.json`
is explicitly a transcription of observed console results, not a remote-file
download or canonical release receipt.

The full CPython runtime is a feasible input for further R&D. The
[CPython Windows documentation](https://docs.python.org/3.14/using/windows.html)
states that its minimal embeddable distribution omits Tcl/Tk and pip; that archive
alone cannot supply the existing native window. This result does not select a
public download format or qualify redistribution of the tested directory.

### Approved bounded native-control admission

The owner approved this boundary on 2026-10-15. ADR-162's corresponding in-place
Windows amendment is the authority; this section records design and R&D scope.
The installed implementation still rejects Windows runtime locks and assumes
POSIX child descriptors. Approval and the relocated Python probe do not establish
that those implementation obligations have been completed.

The amendment admits Windows local named pipes for the existing
same-OS-user native control channel. The installed supervisor remains the owner
of one home's runtime lock, exact stable Shell origin and private Core listener.
The channel carries only the existing closed operations and bounded JSON frames.
Ordinary Open still issues no pairing authority; Pair remains explicit. A pipe
name is a non-secret rendezvous address, never an authentication credential.

The Windows adapter must create a local-only pipe with a protected, explicit
current-user DACL, reject remote clients, and refuse a pre-existing first server
instance. Before accepting or sending authority-bearing data, each endpoint must
validate its connected peer against the current local user; inability to prove
that identity fails closed. A client must not confer impersonation authority on
the server. Endpoint naming must bind the intended private home without treating
caller-supplied names or PIDs as authority. The same-user native-process and host
administrator exclusions remain those of the existing personal threat model.

Microsoft documents that a default named-pipe descriptor can admit read access
for Everyone/anonymous, so a default descriptor is unsuitable here. It also
documents first-instance refusal, remote-client rejection and overlapped I/O.
See [named-pipe access control](https://learn.microsoft.com/en-us/windows/win32/ipc/named-pipe-security-and-access-rights)
and [CreateNamedPipe](https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-createnamedpipea).
These API facilities inform the design; their presence does not prove the
adapter's identity, cancellation or cleanup behavior.

Connection, request, response and cleanup work must be bounded. The existing
16 KiB frame limit and closed request/result codecs remain intact. Native I/O
requires deadlines and verified cancellation/handle cleanup; a failed response
does not authorize retrying Pair, shutdown or origin rebind. A busy, foreign or
unverifiable endpoint remains unavailable instead of falling back to HTTP,
another port, broad ACLs or an elevated process.

Private files and runtime exclusion use the existing Windows bootstrap custody
rules. Child launch needs a Windows adapter for exact handle inheritance,
retained process handles, parent-death custody and listener transfer. It must
preserve ADR-164's settlement, generation identity, bounded restart and unknown
effect semantics. These are implementation obligations under the existing
supervisor ownership, not permission for a generic process-control capability.
The browser v2 proof, selected storage authority and plugin lifecycle are unchanged.

The accepted personal login-startup profile can then use a per-user Task
Scheduler task with the user's existing interactive token and ordinary privilege,
using Microsoft's documented [task security contexts](https://learn.microsoft.com/en-us/windows/win32/taskschd/security-contexts-for-running-tasks).
No stored password, elevation, boot-before-login service or database migration is
implied. The owner-approved personal startup policy already governs this behavior;
the newly approved decision is Windows native control admission. A real
CodexBuddy desktop login and a separately coordinated reboot test are still
needed before claiming login/reboot availability on the shared server.

Alternatives are retaining the Windows deferral, or adding an HTTP control
credential and authentication protocol. Deferral leaves the requested installed
workflow unavailable. An HTTP control boundary adds credential custody and
network-facing authority unnecessarily. A native same-user adapter preserves the
existing ownership model without a new service, dependency, kernel primitive or
normative companion. This is an in-place ADR-162 amendment; no new ADR number or
retired identity is needed. Acceptance updates the register, ADR-162,
security guidance and executable native-boundary checks together.

### Smallest subsequent verification

First prove a disposable same-user pipe exchange and refused conflicting server,
foreign-user and remote connections, with bounded stalled/oversized requests and
complete handle cleanup. Then integrate the existing control codecs and test
duplicate launch, explicit Pair, stable-origin conflict and settled shutdown.
Only after native child/listener custody works should a complete installed
onboarding/conversation/restart rehearsal and per-user login task follow.
Client Windows, Server builds, architectures, package signatures, PowerShell and
Chocolatey delivery, application updates and release qualification remain
separate evidence. No public platform-support claim follows from this proposal.

This documentation-only checkpoint was checked with `git diff --check`, a scoped
design-directory structure check, and inspection of the new section's links,
code fences and then-pending review status. No product suite was rerun for that
prose checkpoint; subsequent approval is recorded above.

### First native pipe experiment after approval

The dedicated CodexBuddy account now passes the bounded synthetic exchange in
`tools/development/windows_native_rehearsal.py` using its relocated CPython
3.14.8. The worker creates only randomly named local test pipes and child probe
processes. It does not start Core, access an instance, issue pairing, register a
service or change the server's accounts, IIS or SQL Server configuration.

The Windows APIs verified an explicit protected current-user-only descriptor on
both ends and the connected peer's process user before synthetic data exchange.
Duplicate server creation was refused, including a separate probe with spare
instance capacity to distinguish first-instance exclusion from a full pipe.
Anonymous clients were refused. An attempted server impersonation could obtain
only anonymous authority, demonstrating the client's explicit security quality
of service setting. Eight idle accept deadlines cancelled and settled without
handle-count growth. An oversized frame and a stalled request were refused;
the same server then completed another exchange. Eleven successful checkpoints
were observed, including repeated exchange/impersonation assertions.

The first probe expected access-denied for a duplicate single-instance pipe;
Windows returned pipe-busy instead. That failed expectation is retained in
`windows-pipe-first-failure.json`. The revised probe accepts the two appropriate
refusal codes and independently proves first-instance rejection with spare
capacity. `windows-pipe-first-pass.json` retains the initial eight-check pass;
`windows-pipe-result.json` holds the stronger eleven-check pass. These files and
the executed `windows_pipe_probe.py` remain under the test account's
`branespace-rnd` directory. The committed rehearsal has equivalent parsed logic
after formatting/import sorting; its non-import AST SHA-256 is
`ccfb9e9c8bc33ca6cc74c971ff4552b68df95bdd3719270b4e58bd2391987196`.

This is an isolated feasibility experiment, not the installed transport. It
uses only synthetic frames, with an explicit one-byte test acknowledgment before
disconnect; that acknowledgment is not an amendment to the application protocol.
An unacknowledged cancellation terminates only the disposable worker. The
installed adapter must instead preserve supervisor settlement and safe memory/
handle ownership through every failure. Foreign named-user and cross-machine
connection attempts, private-home endpoint binding, existing control codecs,
listener/child transfer, pairing and complete Windows startup remain untested.
The test pipe explicitly rejects remote clients; that flag is not itself a
cross-machine test. No Windows release-support claim follows.

The approval checkpoint updates ADR-162, its register, the existing companion's
implementation note, security guidance and one architecture regression test.
The browser proof and closed control operations are unchanged. The 21 selected
desktop/ADR checks pass; inventory discovery records 19,009 tests across 1,643
modules without executing the full suite. Release qualification remains unrun.

### Windows product control transport: focused R&D checkpoint, 2026-10-15

The application control API now dispatches to a Windows named-pipe adapter while
retaining the existing closed operations, request/result correlation and 16 KiB
codec. The adapter binds the current user's SID and the private config directory's
NTFS identity; retained no-reparse directory handles prevent path replacement.
It creates one local-only first pipe instance with a protected current-user-only
DACL, verifies the actual descriptor and OS-reported peer process user, and opens
clients with anonymous SQOS. It neither impersonates clients nor grants authority
from a caller-supplied PID or pipe name.

Overlapped transfers share an absolute transaction deadline. Cancellation must
settle before native buffers are freed. An unconfirmed cancellation retains the
native allocation/event/pipe until process exit and disables further control I/O;
the process-wide eight-operation budget bounds those retained allocations. It
does not terminate Core or retry an uncertain mutation. The successful-response
close path waits for client closure within the same deadline, avoiding an
unbounded flush and preserving the existing wire protocol.

An actual Windows test exposed a late-connection race: disconnecting after an
idle accept timeout could discard a client arriving at the deadline. The adapter
now preserves that connection for peer verification on the next poll. Focused
portable and native regressions cover that interleaving. A separate injected
cleanup failure verifies that a newly created pipe is closed if releasing its
temporary descriptor fails.

Validation used the dedicated non-administrator Windows Server 2025 test account
and its relocated Python 3.14.8. The exact changed sources and tests were copied
with a verified digest into its disposable component tree. The saved runner
`pipe-control-recovery-run.py` runs
`tests.unit.app.runtime.test_web_shell_control -v` through `unittest` with isolated
Python, an explicit component root, streaming diagnostics and a 40-second outer
bound. Its log, `pipe-control-tests-recovery.txt`, records **20 passed, 6 POSIX
tests skipped**, in 10.319 seconds. The ten native cases include separate-process
status/synthetic pairing, case aliases, conflicting servers, stable handle counts
after idle cancellation, malformed/partial/abandoned input recovery, anonymous
principal refusal, broader-DACL refusal, anonymous client impersonation level,
late connections and a lost mutation result without retry. No real pairing grant
or conversation was submitted.

The initial batch exceeded its outer bound because a test client passed `null`
instead of the codec's empty browser field for status; the fixture now reports
early child exits directly. The native failure log
`pipe-control-tests-corrected.txt` preserves the subsequent late-connection
failure before the product fix. A later command-wrapper quoting error occurred
before tests started; executing the saved runner removed that wrapper ambiguity.
These are R&D diagnostics, not canonical release evidence.

On macOS, this focused command passed **58 tests, with 10 native Windows tests
skipped**:

```sh
.venv/bin/python -m unittest \
  tests.unit.app.runtime.test_web_shell_control \
  tests.unit.app.runtime.test_web_shell_supervisor \
  tests.unit.app.runtime.test_web_shell_supervisor_restart_safety \
  tests.architecture.application.test_desktop_service_boundary
```

The kernel/bootstrap import-boundary checks (2 tests), Ruff on all changed Python
files and structure checks on the three affected source/test directories also
passed. This completes only the native transport slice. Windows runtime locking,
listener/child transfer, installed supervisor launch, real pairing, service
startup and complete installation/recovery remain open. Foreign named-user and
cross-machine attempts were not performed. No dependency repin, release artifact,
compatibility lock or release qualification was produced.

### Windows runtime exclusion and endpoint reservation, 2026-10-15

The next native probe reproduced two actual startup gaps: installed-runtime
locking refused Windows, and the POSIX socket-reuse setting allowed a second
same-user socket to bind the already listening test endpoint. Its original
diagnostics remain in `installed-startup-before.json` under the Windows test
account's `branespace-rnd` directory.

Installed runtime exclusion now uses the existing private NTFS bootstrap lock
with retained no-reparse ancestors. The application receives an explicitly
closable standard-library custody stack on both Windows and POSIX, so supervisor
shutdown, development shutdown, exit observation and application replacement
retain the lock for their existing scope. A typed bootstrap contention failure
maps to the existing already-active result; unverifiable files/permissions remain
launch failures. This changes no storage selection or service authority.

Windows loopback reservation now uses `SO_EXCLUSIVEADDRUSE` before bind. The
POSIX reuse path is unchanged. Windows does not substitute another port or force
reuse of an occupied stable origin. The choice follows Microsoft's documented
[exclusive address semantics](https://learn.microsoft.com/en-us/windows/win32/winsock/using-so-reuseaddr-and-so-exclusiveaddruse).
The supervisor must still retain each listener across child replacement.

The exact changed Windows source/test payload was verified before execution.
`startup-custody-run.py` invokes
`tests.unit.app.runtime.test_web_shell_control.InstalledEndpointCustodyTests -v`
through isolated Python with a 40-second outer bound. All **6 tests passed in
1.797 seconds**, recorded in `startup-custody-tests.txt`: same/separate-process
exclusion, case aliases, independent homes, explicit release, exact-child death,
hard-link refusal, typed busy/unverifiable errors, retained ancestor/lock rename
refusal, forced port-reuse refusal and same-port reuse after graceful connection
closure. The terminated process was the disposable lock fixture only.

On macOS, those focused tests passed **4 tests with 2 Windows-only skips**.
The following consumer regressions passed **79 tests**:

```sh
.venv/bin/python -m unittest \
  tests.unit.app.runtime.test_web_shell_supervisor \
  tests.unit.app.runtime.test_web_shell_supervisor_restart_safety \
  tests.unit.app.development.test_development_supervisor \
  tests.unit.app.development.test_storage_runtime_admission \
  tests.unit.app.desktop.test_replacement \
  tests.unit.app.cli.test_web_shell_cli
```

Desktop-boundary and bootstrap import checks passed **10 tests**. Ruff and
affected-directory structure checks passed. This remains a component R&D result;
the Windows installed supervisor still cannot transfer its complete child
descriptor set. Core/Shell child transfer, graceful parent-loss handling,
installed startup, real pairing and service lifecycle remain the next work.
No existing instance was stopped, and no release artifacts or qualification
inputs were regenerated.

### Windows child handoff and shutdown, 2026-10-15 R&D

The next native experiment confirmed that Python's Windows pipe descriptors and
Winsock handles occupy different namespaces. `fstat` cannot identify a socket
handle, and anonymous pipe identity fields are not sufficient to distinguish
roles. The implementation now transfers an explicit native handle list, validates
that the roles reference distinct OS objects, and adopts only the pipe handles
into the child's C-runtime descriptor table. Listener handles stay sockets.
Child creation serializes the temporary inheritance flags and restores them on
success or failure. Existing POSIX descriptor transfer remains unchanged.

Windows ready pipes use nonblocking reads/writes with absolute deadlines rather
than POSIX `select` or `fpathconf`. The standalone standard-library Shell uses
the same bounded transport behavior without importing Core. Both children observe
their parent's liveness pipe; Core requests ordinary Uvicorn shutdown through a
thread-safe flag, rather than self-signalling with Windows `SIGTERM`. Parent loss
before a shutdown tick or during lifespan settlement cannot produce a planned
rollover result. On Windows the supervisor waits for that graceful exit, then
uses its retained child-process handle only if the existing deadline expires.

The transfer follows Python's documented
[Windows handle-list requirements](https://docs.python.org/3.14/library/subprocess.html).
The private spawn lock serializes this supervisor's own child creation. It is
not a guarantee against an unrelated concurrent launcher that inherits every
handle, nor containment of a compromised same-user process.

The Windows test account ran the exact source payload through
`transport-run.py`, with a 40-second outer bound and protected local diagnostic
output in `branespace-rnd/child-shell-transport-tests.txt`. Payload SHA-256:
`1bdb646913a09c9fbac4ddbd6be288b0e19c52a3385dc0787d7f0e8ed8fabe07`.
All **14 tests passed in 2.584 seconds**:

- two child generations retain the same bound listener and exchange control
  messages while excluding an unrelated inheritable handle;
- duplicate native roles fail before adoption, failed spawn restores private
  inheritance flags, and partial/full pipe traffic respects its deadline;
- the actual standalone Shell transport serves HTTP, publishes readiness, exits
  on parent EOF and starts a second generation on the retained listener.

The last fixture deliberately substitutes inert in-memory assets for the
production artifact reader. It verifies the real Shell transport and lifecycle,
not Windows artifact custody. Production asset validation was not bypassed or
changed. The complete Core was not started in that Windows runtime, which still
lacks its server dependency closure.

On macOS, the focused final command passed **33 tests with 3 Windows-only skips**:

```sh
.venv/bin/python -m unittest \
  tests.unit.app.runtime.test_web_shell_protocol \
  tests.unit.app.runtime.test_web_shell_supervisor_restart_safety \
  tests.unit.app.server.test_web_shell_core_child
```

This includes real Uvicorn HTTP response/lifespan settlement after parent EOF,
Core control-socket admission, and retained-process shutdown escalation. The
initial consumer check also passed 51 tests across protocol, supervisor, Core
child and standalone Shell runtime. The first local retry was denied loopback
binding by the sandbox; it was rerun with the authorized loopback permission.
A new fixture initially passed an integer where the protocol requires a float
timeout; correcting that fixture yielded the results above.

Ruff check and format checking passed for all nine changed Python source/test
files. `git diff --check` passed before committing the slice.

The challenge pass checked raw-handle/descriptor ownership, alias rejection,
spawn cleanup, the readiness deadline, and parent loss racing a planned rollover.
The next observed blocker is the production Shell asset reader's POSIX directory
custody. That needs its Windows implementation before claiming full installed
startup, pairing or service recovery. No live instance, provider, service account
or permission grant was changed. No release artifact, compatibility lock,
dependency repin or release qualification was produced.


### Windows verified Shell assets, 2026-10-15 R&D

The real Windows asset-open probe reproduced `AttributeError: module 'os' has no
attribute 'O_DIRECTORY'`. The failure was preserved in the test account's
`branespace-rnd/assets-before.json` and `assets-before-trace.txt` before changing
its source. This slice ports the standalone Shell reader, within ADR-162's
existing private installed-runtime boundary; it does not change service authority
or admit a qualified Windows release.

A standard-library helper now opens local NTFS directories with retained native
handles. Ancestors remain held for the reader's lifetime; nested directories
remain held during each read. Normalized volume-GUID paths avoid reopening through
a drive-letter alias. Reparse points, hard links, device/stream aliases, named data
streams and non-regular files are rejected. Manifest inventory, byte/depth/count
limits and per-response content digests retain their existing meaning. Concurrent
close and reads are serialized so the native chain cannot disappear during a read.
The helper imports no Core or external dependency.

The first native test exposed an important implementation error: a directory
opened only for attributes could still be renamed despite omitting delete
sharing. Adding directory-list access made the sharing rule effective; the same
adversarial test then passed. This follows Microsoft's
[CreateFile sharing semantics](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-createfilew),
[handle-information API](https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-getfileinformationbyhandleex)
and [normalized final-path API](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-getfinalpathnamebyhandlew).
These checks do not contain a hostile same-user process or host administrator.

New Shell bundles include `_web_shell_windows.py` as an exact fourth server source.
Core custody, the manifest reader and both schema files accept only the original
three-file inventory or this four-file inventory. All individual bytes remain
manifest-bound; an arbitrary helper is rejected. Legacy bundle support is retained.
The builder consumes the new inventory automatically; only disposable unit
fixtures were built, with no release rebuild, compatibility repin or qualification.

Native Windows Server 2025 checks under `CodexBuddy`, using the copied Python
3.14.8 runtime, passed:

- `tests.unit.release.web_shell_runtime.test_shell_asset_custody`: **10 passed in
  0.837 seconds**. Real HTTP served verified bytes and refused changed bytes;
  traversal/alias requests, hard links, junctions, alternate streams, concurrent
  writers, unexpected inventory and resource bounds were refused. Root/dist/ancestor
  renames were blocked while held and succeeded after close. Failed manifest open
  released its handles. The initial failing output is retained separately.
- `tests.unit.app.runtime.test_web_shell_protocol.InheritedChildHandoffTests.test_standalone_shell_transport_restarts_and_exits_on_parent_eof`:
  **1 passed in 1.544 seconds**. The real Shell now loads the synthetic manifest
  and actual files, replacing the earlier in-memory transport fixture. It starts
  twice on the same retained listener, serves exact HTTP bytes, and exits cleanly
  after parent EOF in each generation.

The native logs are `branespace-rnd/shell-assets-tests-before-fix.txt`,
`shell-assets-tests.txt` and `shell-real-assets-child-tests.txt`. These are disposable
R&D observations, not canonical release evidence. The fixture's support metadata
is synthetic and does not qualify a Windows/browser combination.

Mac verification used these focused commands:

```sh
.venv/bin/python -m unittest tests.unit.release.web_shell_runtime.test_shell_asset_custody -q
.venv/bin/python -m unittest tests.unit.release.web_shell_distribution.test_web_shell_artifact tests.unit.app.runtime.test_web_shell_release_custody -q
.venv/bin/python -m unittest tests.unit.app.runtime.test_web_shell_protocol.InheritedChildHandoffTests.test_standalone_shell_transport_restarts_and_exits_on_parent_eof tests.unit.release.web_shell_distribution.test_web_shell_runtime -q
.venv/bin/python -m unittest tests.unit.app.runtime.test_web_shell_release_custody.WebShellReleaseCustodyTests.test_server_inventory_accepts_legacy_and_exact_windows_helper_only tests.architecture.application.test_desktop_service_boundary tests.architecture.shell.test_runtime_restart_boundary -q
```

Results, respectively: **5 passed / 5 native Windows skips**, **26 passed**, **15
passed**, and **12 passed**. Initial sandbox attempts denied loopback/process
inspection; rerunning those fixtures with the required local permissions produced
these results. No stopped Git fixture processes remained. Both manifest schemas
parse as JSON; no new schema-validator dependency was installed. Ruff check and
format checking passed on all eight changed Python files, and `git diff --check`
passed. `python -m tools.repository.architecture_guard --check` still fails on
five pre-existing directory-entry violations and three unchanged over-limit files
outside this slice. The affected directories contain four and eight entries;
changed source files stay below 1,000 lines. `_web_shell_artifact.py` is now 814
lines, above the guard's 800-line advisory threshold.

The challenge pass covered ancestor replacement, share-mode semantics, descriptor
cleanup, per-read mutation, closed source inventory and legacy admission. The
Windows Shell asset blocker is resolved. The full Windows Core/server dependency
closure, installed supervisor integration, pairing, login/reboot and recovery are
still outstanding. Existing Mac development and Windows IIS/MSSQL services were
not part of this rehearsal.

### Windows Core startup and metadata, 2026-10-15 R&D

The copied Python 3.14.8 runtime now contains the selected Core server and desktop
extras, installed from binary packages under the dedicated test account. `pip
check` passed, as did imports of the HTTP, cryptography, authentication, TUF and
selected database drivers. This is not the complete plugin dependency closure or
a live database-provider qualification. A disposable SQLite home initialized all
110 migrations; repeating maintenance after the source update needed none.

The 3,456 Core Python, SQL and JSON files on Windows match the local working tree
after the metadata fix, with aggregate SHA-256
`2c3a28da6c6f79bdd8e2f9450ad4df5fa1a53da54b06626a60907d1de758ebd4`.
The source match, dependency report and initialization output remain under the
test account's `branespace-rnd` directory. A profile-local `.pth` points the copied
runtime to these disposable sources for real isolated child startup; this is not
an assembled application release.

The first real Core child exposed the unsupported installed-runtime metadata
writer. Windows metadata now uses the existing native private-directory custody,
bounded canonical reads, exact publication and compare-and-swap replacement.
Initial publication cannot overwrite a destination that appears concurrently.
The short metadata lock is distinct from the supervisor's lifetime lock; native
testing caught and corrected an initial collision between them. Lost rename
acknowledgement remains an uncertain publication, without retry or rollback.
The instance identity, Shell port and pairing-issued marker keep their existing
meaning under ADR-162.

Native Windows verification ran:

```powershell
& '<copied-runtime>\python.exe' -I -B -m unittest tests.integration.substrate.local_access.test_home_paths -v
```

Result: **17 passed, 12 POSIX skips**, in 1.234 seconds. Seven new tests cover
identity/idempotence and stale replacement under the actual lifetime locks,
concurrent first writers and replacements, malformed/oversized records,
hard links/streams/public ACLs, an uncoordinated first writer and lost rename
acknowledgement. Existing native bootstrap checks also pass.

Mac verification used:

```sh
.venv/bin/python -m unittest tests.integration.substrate.local_access.test_home_paths tests.unit.app.desktop.test_selection -q
.venv/bin/python -m unittest tests.architecture.repository.test_import_and_core_boundaries tests.unit.app.development.test_development_supervisor tests.unit.app.runtime.test_web_shell_supervisor_restart_safety -q
.venv/bin/python -m unittest tests.unit.app.runtime.test_web_shell_supervisor_restart_safety.WebShellSupervisorRestartSafetyTests.test_windows_core_control_requires_an_established_loopback_stream -q
```

The first command passed **21 checks with 16 native Windows skips**. The second
passed **64 checks**, with one sandbox-denied loopback bind; the third reran that
single check with local binding permitted and passed. Ruff check and format
checking passed on the four changed Python files. The full architecture guard and
exhaustive suites were not rerun for this slice.

The actual Core child now starts under the real storage/runtime locks, sends its
v2 readiness frame, answers HTTP and exits cleanly on parent loss. A component
rehearsal then paired and renewed a synthetic browser binding through the actual
standalone Shell proxy. It used verified synthetic Shell assets and an ephemeral
test key, not a browser UI or a full application assembly. Core and Shell both
exited cleanly after the first generation.

That rehearsal exposed the next Windows defect: a replacement Core child reports
ready but cannot accept HTTP on the retained listener. Its log records
`WinError 87` while associating that listener with the new process's I/O completion
port. The Shell still serves its exact assets and no new pairing launch is
issued, but renewal times out before reaching Core. Minimal two-generation echo
probes reproduce the failure with raw inheritance, child-side duplication,
child-side `share/fromshare` and sharing directly to the target child. Ordinary
socket duplication therefore does not repair this observed restart path.
Microsoft's [I/O completion port association rules](https://learn.microsoft.com/en-us/windows/win32/api/ioapiset/nf-ioapiset-createiocompletionport)
explain why retaining an associated socket across process lifetimes needs a
different accept implementation. No listener fix is included in this checkpoint.

Preserved native outputs include `metadata-native-tests-20261015.txt`,
`core-child-start-20261015.json`,
`core-shell-pairing-first-restart-timeout-20261015.json`, the per-generation Core
and Shell stderr logs, and the three `listener-*-probe-20261015.json` records.
All fixture children were settled. No live Mac instance, Windows IIS/MSSQL
service, user profile permission, release artifact, dependency pin or canonical
release evidence was changed. Installed supervisor recovery, full onboarding,
login/reboot and release qualification remain open.

### Windows retained Core listener, 2026-10-16 R&D

The previous checkpoint's native restart defect is repaired. A two-generation
echo experiment first established that accepting outside the child-specific I/O
completion port preserves the retained listener. The Windows Core adapter now
uses one dedicated worker only for bounded `select` waits. Socket acceptance and
handoff stay on the existing ASGI event loop, using Python's
[accepted-socket transport API](https://docs.python.org/3.14/library/asyncio-eventloop.html#asyncio.loop.connect_accepted_socket).
Only fresh connections join that process's completion port; the supervisor keeps
the same listener across children. The Proactor loop retains subprocess and pipe
support. POSIX uses its existing Uvicorn listener path.

This is a transport implementation within ADR-162's existing process/listener
ownership. It changes no Origin, pairing, authority, restart budget or settlement
contract. Uvicorn still owns application lifespan, HTTP protocols, active
connections and request drain. The adapter has one pending wait and at most one
socket awaiting handoff. Failed/cancelled handoff closes that socket; shutdown
joins the wait worker. Acceptance failure requests ordinary bounded shutdown and
cannot report a successful planned rollover. Failed startup settles lifespan
without publishing readiness.

Native Windows verification ran the following with the copied Python 3.14.8
runtime and `-I -B`:

```text
-m unittest tests.unit.app.server.test_retained_listener tests.unit.app.server.test_web_shell_core_child -v
-m unittest tests.unit.app.server.test_web_shell_core_child.WebShellCoreChildServerTests.test_native_accept_failure_drains_and_cannot_report_planned_rollover tests.unit.app.server.test_web_shell_core_child.WebShellCoreChildServerTests.test_native_start_failure_settles_lifespan_without_publishing_readiness -v
```

The first command passed **15 tests in 28.606 seconds**; the two additional
failure-coordination tests passed separately after the challenge review. Coverage
includes real HTTP delivery, planned request drain, parent loss, replacement on
one retained listener, asynchronous subprocess/pipes, cancellation during handoff,
bounded acceptance, wait/transport/startup failure and joined worker cleanup.
Initial native attempts exceeded the old five-second test startup allowance.
Preserved stack traces place the delay in cold application imports; a readiness
trace then completed HTTP and clean shutdown. The test's Windows cold-start
allowance is now fifteen seconds; request and product shutdown budgets did not
change. Failure diagnostics now settle the fixture child before collecting output.

Mac verification passed **69 checks** with:

```sh
.venv/bin/python -m unittest tests.architecture.application.test_desktop_service_boundary tests.architecture.shell.test_runtime_restart_boundary tests.architecture.repository.test_import_and_core_boundaries tests.unit.app.server.test_retained_listener tests.unit.app.server.test_web_shell_core_child -q
```

The two later failure-coordination tests passed separately. Three existing real
HTTP scenarios also passed with the new accept adapter explicitly selected on the
Mac, supplementing the native Windows run. Ruff check, format checking and
`git diff --check` passed. Affected source directories remain below fifteen
entries and changed source files below 1,000 lines. Exhaustive qualification and
the repository-wide structure check were not rerun.

A fresh disposable SQLite home then passed actual Core/Shell child integration
across three generations on the same retained listeners. The first generation
paired a synthetic browser key and renewed it through the actual Shell HTTP proxy.
The second renewed without a new pairing launch under the same supervisor
lifetime; the third renewed under a new lifetime. Each replacement changed Core
generation and bearer authority while retaining the binding, installation identity
and Shell Origin. Exact synthetic Shell assets remained available. All six child
exits were zero. This uses an HTTP test client and synthetic assets, not a browser
UI, complete installed supervisor loop or qualified application assembly.

The 3,457 Core Python/SQL/JSON files match the working tree, with aggregate SHA-256
`619c573c7febe75576210329d5347906c8015b657597cdd16c7ebe3ff4ef8755`.
Native R&D records are `retained-listener-native-final-20261016.txt`,
`retained-listener-failure-coordination-20261016.txt`,
`core-source-match-listener-20261016.json`,
`core-shell-listener-pairing-20261016.json` and its per-generation stderr files
under the test account's `branespace-rnd`. The executable disposable probe is
retained there as `paired-core-shell-listener-20261016.py`; earlier failure logs
remain separate. No live development home, Windows IIS/MSSQL service, user profile
grant, release artifact or dependency pin changed. Full installed supervisor
integration, plugin closure, browser onboarding, login/reboot and qualification
remain open.

### Windows release-file custody and supervisor composition, 2026-10-16 R&D

Native preflight exposed two remaining POSIX assumptions before installed startup:
release-file capture used unavailable `os.O_NOFOLLOW`, and ordinary Windows
temporary directories inherited an ACL that did not meet the existing private
runtime boundary. Capture now uses the existing native NTFS handle adapter to pin
ancestors, reject reparse points, hard links and named streams, and retain exact
bounded bytes and native identity coordinates. This does not require private ACLs
on immutable application inputs or change release admission policy.

The supervisor now creates its disposable runtime directory with the existing
explicit current-user/admin descriptor. Web Shell materialization validates Windows
path aliases before writing, creates private directories and files exclusively,
checks exact bytes, and sets the read-only file attribute. Cleanup validates the
private tree and restores file writability before removing its own disposable
files. This remains trusted same-user custody, not containment against the owning
user or an administrator. A challenge review found and fixed cleanup of an
existing tree after a generated-name collision; the regression confirms that
existing bytes and read-only attributes survive rejection.

The native Python 3.14.8 command passed **10 tests in 0.214 seconds**:

```text
-I -B -m unittest tests.unit.release.web_shell_runtime.test_installed_release_windows_custody -v
```

Coverage includes bounded/exact capture, empty package members, distinct roles,
writer contention, pinned ancestors, hard links, alternate streams, junctions,
private ACLs, read-only materialization, case/device/path aliases, nonprivate
parents, generated-name collisions and partial-write cleanup. The final four
changed Python files were transferred byte-for-byte and compared on the VM.
Mac checks passed **15 release-custody tests** and **78 supervisor/import-boundary
checks**:

```sh
.venv/bin/python -m unittest tests.unit.app.runtime.test_web_shell_release_custody -q
.venv/bin/python -m unittest tests.unit.app.runtime.test_web_shell_supervisor tests.unit.app.runtime.test_web_shell_supervisor_restart_safety tests.architecture.repository.test_import_and_core_boundaries -q
```

The first sandboxed custody attempt could not inspect its disposable Git fixture
processes; rerunning with process inspection permitted passed. Native checks are
skipped on macOS. Ruff, formatting, affected source-size/directory checks and
`git diff --check` passed. Exhaustive suites and release qualification were not run.

A fresh native rehearsal then exercised actual `start_web_shell`, the supervisor
wait loop, Core and Shell processes, named-pipe status/open/shutdown and HTTP
pairing/renewal. It deliberately substituted a synthetic verified-release object
and synthetic page assets; this tests composition, not final artifact admission
or browser UX. Forced Core and Shell exits each replaced both children and renewed
the same binding at the same Origin with new generation/authority. Native shutdown
settled both children and removed temporary materialization. A complete supervisor
relaunch renewed the existing binding with a new supervisor lifetime and no new
pairing launch. All fixture children settled; the two deliberately killed children
exited nonzero as expected. The later collision-only cleanup fix passed its native
regression separately, without repeating this unchanged successful startup path.

Native records remain under the test account's `branespace-rnd`:
`supervisor-preflight-before-20261016.json`,
`supervisor-parent-probe-20261016.json`,
`supervisor-custody-after-20261016.json`,
`windows-release-custody-final-tests-20261016.txt`,
`release-custody-source-match-20261016.json`,
`installed-supervisor-probe-20261016.py`,
`installed-supervisor-probe-20261016.json` and its per-child stderr files.
No live development home, Windows IIS/MSSQL service, profile permission, release
artifact or dependency pin changed. Complete application dependency/plugin
assembly, actual release admission, browser onboarding, OS login/reboot and
qualification remain open.

### Windows fresh application dependency runtime, 2026-10-16 R&D

A fresh Windows CPython 3.14.8 tree now contains an offline, hash-checked
installation of Core and its 38 selected dependency wheels. The Core wheel was
built from `badf6232`; all 3,457 Python/SQL/JSON inputs match aggregate SHA-256
`04c91071fad987ef59be24e55f53c5697354498f8f7c07d04c4e6c9c63f2f8b3`.
The target-side dependency-closure verifier and `python -I -B -m pip check` pass.
No site-packages tree, executable `.pth`, virtual environment or developer import
hook was copied into the application runtime.

Actual native checks pass before and after moving the payload into a path with
spaces: isolated imports, exact installed Core/wheel matching, NumPy/usearch
nearest-neighbour lookup, AES-GCM, Pillow image encoding/decoding, Tcl 9.0.4 and
SQLite 3.50.4 operations. Identity, HTTP and all selected database-driver modules
import successfully. These checks make no model or external-database requests;
driver imports do not establish remote connection or deployment qualification.

The shared preparation helpers now explicitly support Windows' `Lib/site-packages`
and `Scripts` layout. Their exact function bodies pass a native disposable probe:
the pinned CA bytes match their installed wheel, all 12 generated absolute-path
console launchers are removed, the interpreter remains unchanged, and retained
wheel RECORD entries stay within site-packages. This probe extracts the two
function definitions from the transferred source; it does not claim execution of
the complete application builder. The focused dependency-preparation suite passes
17 tests, including mismatched CA refusal and unexpected external-record refusal.
The exact Core/wheel and native-operation checks also pass after normalization.

```sh
.venv/bin/python -m unittest tests.unit.release.web_shell_distribution.test_desktop_dependencies -q
```

The HTTPS observation found a portability defect: Python's Windows
default context adds OS-store certificates despite `SSL_CERT_FILE` and
`SSL_CERT_DIR`. On this VM it loaded 133 roots, including 12 outside the pinned
121-root bundle. Explicit `cafile` selection loaded exactly the pinned roots.
This agrees with [Python's documented Windows default-store behavior](https://docs.python.org/3.14/library/ssl.html#ssl.SSLContext.load_default_certs).
No OS certificate store or verification setting was changed.

The affected Core public clients now select the prepared CA file explicitly:
Registry reads, OAuth metadata/token connections, managed issuer requests,
managed metadata/execution clients and TLS readiness inspection. Explicit
connection CA configuration retains precedence. Ordinary interpreters retain
their defaults, and startup-storage driver trust remains governed separately.
The bundled OpenAI `0.1.44`, Anthropic `0.1.2` and Gemini `0.1.2` source transports
also pass their inherited selected CA file/directory to their isolated HTTPS
clients. Existing plugin releases and live profiles were not activated or changed.

A native Windows component probe executes the transferred Core modules and exact
provider child-program bodies in the relocated runtime. The actual contexts
contain exactly the bundle's 121 certificates; a guard against loading default
OS roots is not triggered. Missing selected CA files refuse before constructing
an opener. The probe uses synthetic response adapters and sends no network
request. Its source hashes are preserved in `tls-client-result.json`; the
installed Core wheel is unchanged. This is component evidence, not complete
application admission or provider qualification.

The shared application-preparation TLS self-check also uses explicit CA selection.
Its exact probe body passes on Windows with 121 selected roots and an assertion
that default OS-root loading is never called. The focused fixture regression
passes separately:

```sh
.venv/bin/python -m unittest tests.integration.substrate.runtime.test_runtime_environment.BundledTlsIntegrationTests.test_application_preparation_probe_checks_only_the_selected_roots -v
```

Focused verification passed: 16 Core TLS/runtime tests, 43 import-boundary tests,
62 provider transport/manifest tests, and three added missing-CA refusal tests.
After correcting two older fixtures to select their CA files explicitly, those
two tests and 15 affected managed-client/OAuth checks passed together.
The provider selections run from their own folders with Core, that plugin and
its `tests` directory on `PYTHONPATH`, using Core's Python 3.14 interpreter:

```sh
.venv/bin/python -m unittest tests.unit.app.desktop.test_tls tests.integration.substrate.runtime.test_runtime_environment -v
.venv/bin/python -m unittest tests.architecture.repository.test_import_and_core_boundaries -q
# provider.openai
python -B -m unittest test_http_transport_child test_manifest_and_registration -q
python -B -m unittest test_http_transport_child.OpenAIHTTPTransportRealChildTests.test_child_fails_before_request_when_selected_ca_file_is_missing -q
# provider.anthropic
python -B -m unittest test_http_transport_child test_anthropic_provider -q
python -B -m unittest test_http_transport_child.AnthropicHTTPTransportRealChildTests.test_child_fails_before_request_when_selected_ca_file_is_missing -q
# provider.gemini
python -B -m unittest test_http_transport_child test_provider -q
python -B -m unittest test_http_transport_child.GeminiHTTPTransportRealChildTests.test_child_fails_before_request_when_selected_ca_file_is_missing -q
```

The final affected-client selection was:

```sh
.venv/bin/python -m unittest \
  tests.integration.substrate.runtime.test_runtime_environment.BundledTlsIntegrationTests.test_selected_roots_verify_chain_and_still_reject_wrong_hostname_and_unknown_ca \
  tests.integration.substrate.runtime.test_runtime_environment.BundledTlsIntegrationTests.test_actual_agent_worker_receives_trust_without_ambient_environment \
  tests.integration.governance.managed_access.test_managed_client.ManagedMetadataClientTests.test_real_tls_metadata_requests_pin_context_and_keep_discovery_public \
  tests.integration.governance.managed_access.test_managed_client.ManagedMetadataClientTests.test_wrong_ca_and_hostname_fail_before_bearer_release \
  tests.integration.governance.managed_service.test_queue_client.QueueClientTests.test_preflight_then_distinct_bearers_and_maximum_text \
  tests.unit.connections.test_oauth_metadata_http -q
```

Disposable records remain under the test account's
`branespace-rnd/application-build-20261016`: `preparation-result.json`,
`functional-result.json`, `relocated-functional-result.json`,
`tls-observation.json`, `normalization-result.json`,
`normalized-functional-result.json`, `tls-client-result.json`,
`tls-client-probe.zip`, `tls-client-probe.txt`,
`tls-preparation-probe-result.json` and their probe sources/logs.
The runtime is at `relocated payload with spaces/runtime`. This is R&D, with no
release artifact, compatibility-lock regeneration or dependent-repository repin.
Plugin assembly, actual release admission, browser onboarding, login/reboot and
qualification remain open. Other optional plugin transports have not been
qualified against the Windows prepared runtime.

### Sequential Agent host failure diagnosis, 2026-10-16 R&D

The reported Desktop-listing failure stopped after Memory preparation, before
any model or computer operation. Its internal host exception had been discarded
by the callback-failure conversion, so the existing record cannot establish the
cause. A concurrent successful Run used the same engine, model and 30-minute
lifetime; expiry or a different configuration does not explain the failure.

The host now records bounded Core source coordinates, closed storage-error labels
and the closed callback operation name before conversion. Diagnostics do not log
exception messages, prompts, file contents, credentials or plugin source paths,
and logger failure cannot alter child termination. The native worker/diagnostics
and import-boundary selection passed 53 tests; the production host's skill-catalog
failure test and a disposable actual Agent/HTTP history test each passed separately.
After the owner restarted Core, a new explicitly submitted Desktop-listing attempt
succeeded in the Web Shell. The original cause remains unproven; no held prompt
was replayed and no permission was changed by this diagnostic work.

```sh
.venv/bin/python -m unittest tests.integration.extensions.runtime_agents.test_worker_failure_diagnostics tests.unit.app.services.agent_sessions.test_sequential_start_diagnostics tests.architecture.repository.test_import_and_core_boundaries -v
.venv/bin/python -m unittest tests.unit.agents.runs.test_sequential_agent_worker_host_session.SequentialAgentWorkerHostSessionTests.test_skill_catalog_writer_failure_is_logged_before_the_host_is_retired -v
.venv/bin/python -m unittest tests.integration.agents.debugging.test_selected_standard_history.SQLiteStandardDebuggerTests.test_http_history_before_and_after_turn_settlement_joins_actual_capture -v
```

### Development classifier interruption and indexing contention, 2026-10-16 R&D

The reported follow-up failures stopped in router classification before an Agent
turn was created. Windows TLS preparation had advanced the live OpenAI source
manifest from `0.1.43` to `0.1.44` while the development instance still had
`0.1.43` activated. Its exact connection-contract resolver rejected that source
drift. A read-only comparison against the actual selected Oracle store rejected
the newer source and accepted the activated manifest; after restoring the source,
the normal resolver and existing default connection both passed. The historical
handler exception was not retained, so this establishes the concrete failure
mechanism rather than recovering an original traceback. No model request,
permission change, activation or held-prompt replay was used for this check.

Plugin commit `83ed19c` restores the active provider sources. The Windows TLS
work remains on `codex/windows-runtime-ca-preparation` at `60c6d10`, with an
isolated checkout for further Windows preparation. Both branches are pushed to
the private plugin repository. Further preparation must use that checkout and
must not advance manifests in a source root used by the live development Core.

The pasted indexing diagnostics exposed a separate omission: safe database-write
admission deferral covered acquisition, operation creation and receipt checkpoint
settlement, but not target coalescing, promotion reservation or promotion. The
host now distinguishes contention proven before entering its own projection
transaction from failures raised by a planner, provider, transaction body or
uncertain commit. Those proven waits retain completed checkpoints and existing
failure evidence, return to the ordinary poll interval and never redispatch
provider work. Durable operation, grant and recovery rules are unchanged.

Three new tests reproduced four missed transitions before the fix. All 18
contention tests passed afterward, including real SQLite locks, checkpoint
retention, resumption and rejection of false admission markers. The related
maintenance, authorization, settlement and import-boundary selection ran 92
tests: 90 passed and two old diagnostic assertions still expected SQLite-specific
labels removed by the existing storage-port conversion. Those two tests were
updated to assert the current closed port-label contract and passed individually;
the logging implementation was not changed. Ruff and formatting checks passed.

```sh
.venv/bin/python -m unittest tests.integration.relevance.maintenance.test_database_contention -v
.venv/bin/python -m unittest tests.integration.relevance.maintenance.test_service tests.integration.relevance.maintenance.test_authorization tests.integration.substrate.operational_failures.test_relevance_settlement tests.architecture.repository.test_import_and_core_boundaries -v
.venv/bin/python -m unittest tests.integration.substrate.operational_failures.test_relevance_settlement.IndexingSettlementTests.test_database_diagnostic_prints_only_closed_storage_port_labels tests.integration.substrate.operational_failures.test_relevance_settlement.IndexingSettlementTests.test_raw_database_failure_diagnostic_before_session_exit_is_content_free -v
```

These are focused R&D checks, not release qualification. The live Core has not
been restarted to load the indexing correction, and a fresh explicit classifier
conversation remains untested. The separate relevance queries exhausted their
15-second budgets with 51–76 authority checks and 11–15 provider database scopes;
their latency is not resolved by this correction. The inclusive timing fields
overlap and must not be summed as independent elapsed time. Query deadlines and
authority checks have not been loosened.

### Windows private application metadata and catalogue reads, 2026-10-16 R&D

The personal application reader now uses the existing native NTFS handle adapter
for Windows metadata and inert bundled plugin sources. It retains root/child
handles, verifies native identity and name bindings, rejects reparses, hard links,
alternate streams and active writers, and checks protected current-user/admin
ACLs without changing them. Metadata stays bounded to 64 KiB; catalogue traversal
has entry/depth limits and rejects ambiguous names. Shared Windows package
ownership is not admitted by this slice. Runtime admission, activation, selected
storage and private service authority remain separate.

`app_spec` accepts the portable Windows interpreter at `runtime/python.exe` while
retaining exact executable, prefix and base-prefix checks. Its native fixture
reaches a launch specification using private metadata and an inert manifest,
without creating the supplied instance home or executing a sibling canary module.
The fixture substitutes interpreter coordinates; it is not a complete assembled
application or installed-release verification.

The exact candidate files were loaded in a disposable process over the prepared
Windows CPython 3.14.8 runtime. The installed Core wheel was not overwritten.
`python.exe -I -B -u probe.py` ran the source `tests/unit/app/desktop/test_inputs.py`:
**13 passed, 12 POSIX cases skipped**, in 0.271 seconds. This includes six native
filesystem cases and seven portable fault-injection cases. No tests failed.
Native records are `test-output.txt`, `results.json`, `sources.json` and the probe
under `branespace-rnd/application-input-probe-1b5cd194` in the dedicated test
account. The transferred archive SHA-256 is
`1b5cd194b9db6cb6a44ae4b450092e5f7605f7e95d34bcfd1531d9696f36c090`;
its source manifest SHA-256 is
`723bd485fe95296b0ed32d9a2b0222bd10ccb4d0b5e55b4a48ea074de53ad70e`.

The isolated Mac checkout passed **39 tests, six native Windows cases skipped**:

```sh
python -B -m unittest tests.unit.app.desktop.test_inputs tests.unit.app.desktop.test_application tests.architecture.application.test_desktop_service_boundary -q
```

Ruff check/format checking, `git diff --check`, and the skill structure checker
for the affected source/test directories passed. The challenge review covered
identity/ACL changes during reads, discovery ordering, native errors, path aliases
and the distinction between application inputs and service custody. This is
focused R&D evidence; exhaustive and qualification gates were not run. The next
composed gap is Windows desktop command/service selection: the current command
still requires macOS/Linux paths and service registration, independently of these
file readers. Full application assembly, real browser onboarding, login/reboot,
package delivery and provider-aware maintenance remain open.

## Windows private service records and locks, 2026-10-16 R&D

The isolated Windows desktop work now dispatches operational file access through
existing native bootstrap custody. `desktop/files.py` preserves its POSIX path
and selects `desktop/windows.py` on Windows. New private directories and files
have the protected current-user/Administrators DACL; existing permissions are
validated, never repaired. Retained no-reparse ancestors, local NTFS admission,
64 KiB record limits, exact no-clobber registration, native atomic replacement
and exclusive native locks preserve the personal-service boundary. Missing
records remain distinguishable from unsafe existing records. Publication
uncertainty is reported without retry, and a caller exception after lock
acquisition retains its original meaning.

Focused native verification used the prepared Python 3.14.8 under `CodexBuddy`.
A checksum-verified source overlay left the installed Core wheel unchanged and
confirmed all three installed bootstrap custody dependencies matched the source
manifest before execution. The twelve cases passed in 0.655 seconds: five portable
failure/dispatch cases and seven native cases. Native coverage includes exact
registration, replacement, malformed/oversized records, rejected file/directory
ACLs, hard links, alternate streams, concurrent writers, junction ancestors,
interprocess lock contention and retained directory/lock names. The existing
runner also persisted its stopped state and recovery-attention latch using
native records; its supervisor session was stubbed in that component test.

- Payload SHA-256: `9b750dce0a4c7ffa1c38251add8b78713b22d0680d191de1fa88465355960f9a`.
- Source-manifest SHA-256: `a5f3de8136db75c0f30d6fc88a751ebeba5789c5aa40d603cd53e2ab2a1b1f62`.
- Remote disposable output: `branespace-rnd/service-custody-probe-9b750dce/results.json`
  and `test-output.txt` beneath the test account profile.
- From the isolated worktree, the focused command was
  `/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest
  tests.unit.app.desktop.test_windows tests.unit.app.desktop.test_selection
  tests.unit.app.desktop.test_management tests.unit.app.desktop.test_runner -q`:
  38 cases, 31 passed and seven native-only skips. The same interpreter running
  `-m unittest tests.architecture.application.test_desktop_service_boundary -q`
  passed all nine architecture checks. Ruff and the skill structure check passed;
  both affected source/test directories contain fifteen entries.

A separate disposable Task Scheduler experiment established that this
non-administrator can create, inspect and remove a task for its own account with
an interactive token and the least-privilege run level, without storing a
password. Registered XML retained the exact current-user SID. The first COM
property comparison in the probe reported a mismatch; inspection of the persisted
XML and current token confirmed the identities match. The task did not execute
in the existing Administrator desktop session containing a `Run as CodexBuddy`
shell. It was disabled and removed. A separate full `CodexBuddy` desktop login
is needed for the login-task execution rehearsal.

Microsoft documents [current-user task registration](https://learn.microsoft.com/en-us/windows/win32/taskschd/security-contexts-for-running-tasks)
and the [interactive token's logged-on-user requirement](https://learn.microsoft.com/en-us/windows/win32/taskschd/principal-logontype).
Its [hard-termination setting](https://learn.microsoft.com/en-us/windows/win32/taskschd/tasksettings-allowhardterminate)
also means scheduler termination cannot substitute for Branespace's existing
cooperative settlement path. The Windows task adapter, quiet launcher, login/
reboot recovery, full release admission and browser onboarding remain unfinished.
These component checks do not qualify a Windows application or enable Windows
service commands, and the primary dev checkout remains unchanged.

## Windows login-task candidate, 2026-10-16 R&D

The isolated `codex/windows-desktop-inputs-rnd` branch now has a Task Scheduler
adapter connected to the existing personal desktop lifecycle. It is a candidate
awaiting native verification, not an established Windows installation path. The
primary development checkout and live home are unchanged.

The candidate uses the OS-resolved current-user profile and local app-data
folders, not environment aliases. Registration uses the local Task Scheduler COM
API through a fixed PowerShell script; bounded variable input is JSON on stdin.
It creates an exact per-instance task without replacing an existing task, with a
current-user interactive token, least-privilege execution, protected owner/system/
Administrators DACL, one login trigger and the selected interpreter/arguments.
Changed task definitions or ownership are rejected. The OS retry limit is two
restarts, one minute apart; the existing runner retains its attention latch and
all release, instance and pairing prerequisites. No password is stored.

Stop sends the existing native shutdown operation once, waits for exclusive
runner-lock custody, then cancels queued OS retries and requires an observed
settled task. Lost mutation responses preserve uncertainty. Removal preserves
instance data and retains the lock directory. Windows operational-file deletion
now validates and deletes the same retained native handle with sharing denied;
unsafe ACLs, hard links, alternate streams or active writers cannot fall through
to a path-based unlink. These native deletion cases are authored but not yet run.

Microsoft's [known folder identities](https://learn.microsoft.com/en-us/windows/win32/shell/knownfolderid)
provide the profile/local-data locations. Task Scheduler supports the
[one-minute minimum restart interval](https://learn.microsoft.com/en-us/windows/win32/taskschd/tasksettings-restartinterval)
and a [bounded restart count](https://learn.microsoft.com/en-us/windows/win32/taskschd/tasksettings-restartcount).
Its [exec-action environment expansion](https://learn.microsoft.com/en-us/windows/win32/taskschd/execaction)
is why the adapter rejects percent-bearing action paths rather than letting the
selected literal path change at login.

Focused local verification:

```sh
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest tests.unit.app.desktop.test_windows tests.unit.app.desktop.test_selection tests.unit.app.desktop.test_management tests.unit.app.desktop.test_runner tests.architecture.application.test_desktop_service_boundary -q
```

**62 cases: 51 passed, 11 native-only cases skipped**, in 0.153 seconds. Portable
checks cover path resolution, inert command arguments, closed failures, no
mutation retries, graceful-stop ordering, startup-not-ready timeout, unsettled OS
stop and removal proof, in addition to existing lifecycle/selection/architecture
checks. Ruff check/format checking and `git diff --check` passed. The skill
structure checker passed for `app/runtime/desktop`, `tests/unit/app/desktop`,
`bootstrap/windows` and `app/cli/commands/desktop`, with no exclusions.

A checksum-verified, exact-source disposable overlay is prepared for the existing
Python 3.14.8 test runtime. It verifies the installed native dependency baseline
before loading the candidate modules. Its two opt-in Scheduler cases create and
remove unique tasks without starting Core; one deliberately changes its own task
definition and checks that publication/start/stop/removal refuse it. The Mac
locked before this candidate could be transferred, so these are **unrun tests**.
No new native result, login-startup proof or release qualification is claimed.

The challenge pass identified two separate remaining prerequisites: a real
CodexBuddy desktop login is needed for interactive-token execution, and Task
Scheduler's `Hidden` setting alone does not establish a console-free launcher.
Actual task XML normalization/ACL readback, native removal, task execution,
quiet launch, real Core settlement and login/reboot recovery still need empirical
checks. The existing signed application/release and provider-aware maintenance
work remains separate. No exhaustive verifier, compatibility repin, final app
build or canonical evidence was run.

## RPM installation and repeatable Linux packaging — 2026-10-16 R&D

A signed disposable RPM now passes initial local-file DNF installation and
stopped-node removal on Fedora 44/aarch64, with glibc 2.43 and systemd 259.9.
The existing application and compatibility profile were reused unchanged;
AlmaLinux 8 supplied the unprivileged RPM builder. Neither container had host
mounts or network access during the package probes. No official signing key was
used, and this does not establish a signed DNF repository or platform qualification.

With `localpkg_gpgcheck=1` and repositories disabled, DNF rejected an unsigned
package, an unknown signer and a corrupted payload before installation. After
explicitly importing a one-day disposable test key into the test container's RPM
database, installation preserved all 12,391 application file/link records.
Root-owned read-only inputs, menu validation and `rpm -V` passed. Both ordinary
test users received `setup_required` without creating a home. The unchanged
installed-release verifier also accepted the existing compatibility profile.

One user then explicitly initialized SQLite. After stopped-node package removal,
the application, command and menu disappeared while all fifteen retained instance
paths kept their bytes, owner and modes. The database remained healthy with 84
tables; the second user could not read its private configuration. The signed RPM
SHA-256 was `59cf6095c3708ccb1652f561c67593515eeb6a9d6c6b71096155651a2c1379da`.
Reports and private diagnostics were retained under
`/private/tmp/branespace-rpm-install-20261016`; the private test key was not copied
out of its container. The first harness assumed `runuser` existed; after retaining
that failure, the probe resumed the installed package using explicit process
UID/GID selection, without reinstalling it or repeating the signature mutations.

The successful Debian and RPM mechanics now have a repeatable command in
`tools/web_shell/delivery/linux_package.py`. It inspects an existing prepared
application, requires its explicit SHA-256 inventory selection, projects its
existing v2 glibc/systemd requirements, and builds unsigned `branespace-rd`
fixtures as an ordinary Linux user. Example invocation from a source checkout:

```sh
python -B -m tools.web_shell.delivery.linux_package inspect \
  --application /absolute/prepared-application
python -B -m tools.web_shell.delivery.linux_package prepare \
  --application /absolute/prepared-application \
  --workspace /absolute/new-package-workspace \
  --expected-application-sha256 SHA256_FROM_INSPECTION \
  --format rpm
```

Choose `deb` for the Debian format. The command runs no application code and
performs no downloads, signing, installation, instance creation or service
registration. Its fixed R&D names and license-notice description are deliberately
ineligible for publication. Release labels, full legal closure and authenticated
repository delivery remain separate. RPM runtime scriptlets, triggers and private
library exports are refused; Debian contains only control metadata and standard
installed-file checksums. Package-time stripping and bytecode transformations are
disabled. Both actual archives are extracted and their application payload,
launcher target and menu checked before a successful preparation record appears.

The local inventory preserves file bytes, executable meaning, directories and
contained relative links while assigning root-readable package modes. New copies
discard source ACLs/xattrs rather than carrying workstation metadata into the
package. Unsafe ancestors, foreign ownership, writable/special modes, hard links,
special files, escaping links and entry/byte-limit violations are refused.
Source and output are recaptured to detect changes. This assumes a stable,
operator-owned preparation environment; it does not claim isolation from a
compromised same-user process or authenticate a downloaded application.

The actual command built both formats offline from the same 13,830-entry
application inventory, SHA-256
`45c840334ce562fccc946ad219cb43600db1dbb7783e6c9ee4b22b315c380f5b`.
The RPM SHA-256 was
`1ab849d7e4f2e9fd624af4ba089ffb406f182920106e2e1784d46b6d1b49d007`;
the Debian archive SHA-256 was
`5a4c726a9715580d0be9b1e1b5bf5353a606c00067f2e349775422a3a767fd55`.
The first source preflight correctly rejected three imported files retaining a
Mac UID. A separate builder-owned copy preserved their bytes and left the original
fixture unchanged. No permission check was relaxed. The final stricter inventory
was also checked against the already extracted RPM without another build.

The generated Debian package also passed installation, `dpkg --verify`,
ordinary-user CLI status without home creation, and removal. Its minimal test
image initially lacked the declared `libxft2` and `xdg-utils` dependencies;
`dpkg -i` correctly left it unpacked/unconfigured. That state and failure were
retained. APT completed those dependencies from the configured Debian repository;
the container was disconnected again before verification and removal. This was
an installation prerequisite, not a relaxation of the package dependencies.
Reports are retained under `/private/tmp/branespace-linux-package-command-20261016`.
Only owned test containers were stopped; the live development checkout/home and
existing Oracle container were unchanged.

Focused verification:

```sh
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest tests.unit.release.web_shell_delivery.test_linux_package tests.unit.release.linux_runtime.test_desktop_entry -q
```

The local run passed sixteen cases with five native-only skips. All fifteen new
package tests passed natively on both AlmaLinux and Debian, including Linux
set-ID modes, which this Mac silently discarded. Changed inputs, changed archive
payloads, unsafe source paths, output reuse and timed-out steps are covered;
timeouts retain the phase without retrying the command. The complete earlier
Debian GUI workflow was not repeated for this packaging-tool change. Signed
repository delivery, active package updates, graphical login/reboot and Windows
login-task execution remain open. This is focused R&D evidence, with no repinning,
new release assembly, exhaustive verifier or canonical qualification. Ruff,
format checking, `git diff --check` and the skill structure checks passed for
`tools/web_shell/delivery` and `tests/unit/release/web_shell_delivery`, with no
exclusions. Computer-use still reported the Mac locked after the latest Windows
availability message, so no Windows login-task execution result is claimed.

## Linux application repository trust — proposed 2026-10-16, approved 2026-10-19

**Status: owner approved on 2026-10-19; recorded in ADR-162.**
This is a bounded extension of ADR-162's existing application-acquisition rule,
not a new numbered ADR, a package-update decision or release qualification.
ADR-126 continues to own exact Core/Shell/plugin compatibility. ADR-175 continues
to own storage selection and maintenance.

The concrete consumer is the requested Linux install script plus ordinary APT
and DNF installation. The current R&D commands preserve package payloads, but
neither a bare SHA-256 beside a download nor the Registry's plugin signature
establishes authority for an operating-system application package.

Approved design (ADR-162 remains the architecture authority):

1. Use the operating system's native repository verification with a dedicated,
   owner-controlled OpenPGP application-release identity. Keep that signing key
   outside Cloudflare, outside the plugin Registry signer and outside build/test
   output. Staging and production have distinct keys, feeds and explicit pinned
   fingerprints. R&D fixture keys are never eligible as production roots.
2. HTTPS from the official website is the initial bootstrap trust, as in the
   approved macOS script. The inspected bootstrap pins the selected channel's
   public-key fingerprint, scopes its repository configuration and installs only
   the explicit requested version for the detected supported architecture.
   Serving the script and its pin together does not protect against compromise
   of that initial website/bootstrap. Key replacement requires an explicit
   operator-controlled configuration change; a downloaded feed cannot nominate
   its own replacement trust root.
3. APT must authenticate a signed `InRelease`/`Release`, its package-index hashes
   and the selected package hash, using a repository-scoped `Signed-By` keyring.
   Require signed expiry metadata and retain native expiry checks. An install
   helper must fail a required repository refresh instead of treating stale
   cached metadata as a successful fresh acquisition. Do not use `trusted=yes`,
   `--allow-unauthenticated` or disabled expiry/signature checks.
4. DNF must verify both signed repository metadata and RPM package signatures,
   with the channel key selected explicitly and no insecure or unavailable-feed
   fallback. These are separate checks; package signatures alone cannot authorize
   a substituted index. Native cache-refresh settings do not promise cryptographic
   freshness or rollback prevention. The initial profile selects an explicit
   version and makes no stronger replay/downgrade claim.
5. Publication verifies the requested package identity/architecture, exact bytes
   and full release selection before signing metadata. Publish immutable package
   objects and digest-named indexes before the signed catalog that references
   them. Use the already separate application-release R2 storage and Site delivery
   boundary; Workers serve public bytes and never receive signing keys. A partial
   publication must not make a missing or different package installable. Existing
   object coordinates cannot be overwritten with different bytes.
6. Scope the application repository to Branespace package names. Package-manager
   authority owns shared application files and normal OS dependency resolution.
   Acquisition cannot grant Core privileges, choose a database, create an instance,
   register startup, issue browser pairing, migrate data, replay an operation or
   make private plugin code public. Normal native onboarding owns those steps.
   Root-owned files do not replace installed-release verification.

Mac acquisition retains its approved Developer ID/Gatekeeper rule. Windows
publisher authentication, Homebrew/Chocolatey recipes, package-managed updates,
active-runtime preservation, uninstall coordination, production keys, qualification
and public publication remain explicit work in the full installation plan. This
proposal does not mark any of those requirements complete.

The alternative of relying on HTTPS plus adjacent checksums gives no independent
protection after the feed is modified. Adding another custom signature format or
application TUF service would duplicate APT/DNF's existing package chain for these
two concrete consumers. Deferral would leave their requested installation paths
unfinished. Native signatures with an operator-held key are the recommended
bounded choice; signer compromise remains outside the protection they provide.

Primary references: [APT's signed-archive chain and repository-scoped keys](https://manpages.debian.org/trixie/apt/apt-secure.8.en.html)
and [DNF's separate package and repository signature controls](https://dnf5.readthedocs.io/en/latest/dnf5.conf.5.html#repo-gpgcheck).
Native tests must cover valid acquisition, missing/wrong keys, altered catalogs,
changed package bytes, signed expiry where supported, and refresh failure after
an earlier valid cache. Passing those tests is R&D evidence, not approval or
qualification. Adoption is recorded with the ADR-162 amendment, register/precedence,
security-policy updates and focused executable boundary checks in the same change.

## Native signed repository experiment — 2026-10-16

**R&D only; this tests the preceding proposal without adopting it.** Existing
unsigned packages from `cadd9b5b` were reused; no application rebuild, dependency
repin, compatibility-lock change or production key was involved. Two disposable
one-day RSA signing identities stayed inside the isolated AlmaLinux builder.
Only public keys, public package fixtures and reports were transferred to the
Debian/Fedora clients. Native commands used local `file://` repositories with
both clients disconnected from Docker networks, no host mounts and no privileged
container mode. The unrelated Oracle container and live dev home were untouched.

The exact Debian input remained SHA-256
`5a4c726a9715580d0be9b1e1b5bf5353a606c00067f2e349775422a3a767fd55`.
A copy of the existing unsigned RPM was signed for this experiment, producing
SHA-256 `79ad43f5690b96ee7884ed72ff9b6f72474a32083f48769e9d4940cc454e2c32`.
The original unsigned RPM was preserved. These coordinates are disposable fixture
identities, not published release coordinates.

APT 3.0.3 on Debian 13 arm64 passed nine cases:

- unsigned repository, wrong scoped key, missing key, altered `InRelease`, altered
  compressed package index and expired signed metadata each failed `update` with
  exit 100;
- changed package bytes failed the signed index's SHA-256 comparison before
  installation;
- a valid cache followed by altered signed metadata failed the required refresh,
  while the previous cache remained; no installation was attempted after failure;
- valid signed metadata installed the explicit `branespace-rd=0.0.0~rd1` version;
  `dpkg --verify branespace-rd` returned no differences; the installed CLI running
  as UID 65534 reported `setup_required` without creating an instance; package
  removal completed and removed the application files.

The APT command used a per-case source, key and cache with `Signed-By` and
`APT::Update::Error-Mode=any`. Both uncompressed and compressed package indexes
were hashed by the signed Release. Signed `Valid-Until` was exercised without
turning off native expiry checks. APT authenticates the repository-to-package
hash chain; this test does not claim an individual Debian package signature.

DNF 5.4.6.0 on Fedora 44 aarch64 passed nine corresponding cases:

- absent metadata signature, wrong scoped metadata key, missing key, altered
  signed metadata and changed primary index each failed with exit 1;
- changed RPM bytes failed the signed index checksum; an unsigned RPM with
  otherwise valid signed repository metadata independently failed the package
  signature check before installation;
- a valid cache followed by altered metadata failed the forced refresh, retained
  the earlier cache and did not attempt installation;
- valid acquisition installed the explicit
  `branespace-rd-0.0.0-0.rd1.aarch64` package; `rpm -V branespace-rd` returned no
  differences; the installed CLI under the second ordinary test user reported
  `setup_required` without creating an instance; removal preserved the first
  test user's existing instance bytes, owners and modes exactly.

Each DNF case used a separate repository identity and cache. The native
`--dump-repo-config` result confirmed `pkg_gpgcheck=1`, `repo_gpgcheck=1`,
`skip_if_unavailable=0` and `includepkgs=branespace-rd`; operations used
`--refresh`. The wrong-key metadata case failed even though the correct package
signing key was already in the RPM database from the earlier local-file test.
This exercises the distinction between metadata trust and RPM package trust.
No cryptographic expiry or rollback prevention is claimed for DNF metadata.

The standalone fixture commands and full per-case output are retained under
`/private/tmp/branespace-native-repositories-20261016`, with `apt-reports` and
`dnf-reports` holding the results. The exact scenario commands were:

```sh
/usr/local/bin/docker exec branespace-linux-package-command-deb-20261016 /var/tmp/branespace-linux-package-command-20261016/input/runtime/bin/python3.14 -B /var/tmp/branespace-native-repositories-20261016/test_apt.py
/usr/local/bin/docker exec branespace-rpm-fedora-rd-20261016 /usr/bin/python3 -B /var/tmp/branespace-native-repositories-20261016/test_dnf.py
```

Both result files report `outcome=passed`, `release_qualified=false` and
`publication_eligible=false`. The native rejection logs were inspected for the
actual signature, key, expiry or checksum cause, not merely a nonzero exit.
After report retention, all three owned experiment containers were stopped;
Oracle remained running.

These tests establish native feasibility only. They do not implement the product
bootstrap or publication tool, test HTTPS/Cloudflare delivery, qualify a distro
or architecture, establish production key custody, exercise active package
updates, or replace the pending ADR approval. Product tests were not rerun for
this documentation-only addition; scope and `git diff --check` were checked.

## Windows console-free service entry candidate — 2026-10-16 R&D

The initial Windows task candidate executed its selected `python.exe` directly.
Its `Hidden` task preference does not prove a console-free process launch.
A separate native GUI-subsystem entry is prepared under
[`tools/web_shell/windows`](../../../tools/web_shell/windows/README.md), with
focused probes under `tests/unit/release/web_shell_delivery`. Native fixture
verification passed as recorded below; combined task execution remains unverified.

This packaging experiment preserves the exact interpreter rather than treating
`pythonw.exe` as interchangeable with the saved selection. The fixed entry is
`bin/BranespaceService.exe`; it derives only `runtime/python.exe` from its own
application position and accepts one instance-path argument. The child command
is the existing isolated `shell service run` entry. It uses an explicit executable
path, bounded Windows argument encoding and `CREATE_NO_WINDOW`, with only NUL
standard handles inherited. An unnamed non-inheritable kill-on-close job is
attached atomically during child creation. The wrapper waits and propagates the
child status; abnormal wrapper loss is abrupt cleanup, not proof of graceful
settlement. Core remains the owner of release/installation admission, runtime
locks, recovery holds and normal cooperative shutdown.

The C shim avoids adding a GUI framework, another Python process and interpreter
identity normalization. It does add a small native build input. Debian's official
MinGW-w64 GCC 14.2.0 and headers 12.0.0 were installed only in a new disposable
container, which was disconnected from networks before compilation. Compilation
ran as UID 65534 with `-Wall -Wextra -Werror -Wconversion`. The first compile
reported a duplicate `UNICODE` definition; that diagnostic is retained and the
source now guards compiler-provided definitions. The exact saved source then
compiled cleanly, along with a synthetic child executable and native argument
probe. No application, release lock or dependency repository was rebuilt/repinned.

Inspection found x64 PE32+, GUI subsystem 2, NX/dynamic-base/high-entropy flags,
an `asInvoker` manifest, and only Windows system DLL imports (`KERNEL32.dll`,
`msvcrt.dll`, `SHELL32.dll`). The cross-compiled service candidate SHA-256 is
`dbd21a940d9d70cd6bc80af65c034d59aacc8f56c439f1af6cd5ce794d3a1f37`.
This is neither a signed application nor Windows compatibility evidence.
The build commands are recorded in the source README and the disposable report
under `/private/tmp/branespace-windows-quiet-launcher-20261016/checked`.

The exact focused local command was:

```sh
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest tests.unit.release.web_shell_delivery.test_windows_quiet_launcher -v
```

**Six tests: one passed and five native-only cases skipped.** The passing test
compiles and executes the actual C argument encoder with eight golden cases,
multiple arguments, terminal backslashes, embedded quotes, Unicode and buffer
capacity guards. Five opt-in Windows cases are prepared for native parser checks,
a console-attached positive control, the console-free child, explicit wait/exit
status, launcher-loss cleanup of child/grandchild, and refused arguments or
misplaced/missing application inputs. They replace `runtime/python.exe` with a
synthetic probe only inside a disposable fixture tree; they do not execute Core,
create an instance, register a task, alter IIS/SQL Server or grant permissions.

The prepared native probe archive is
`/private/tmp/branespace-windows-quiet-launcher-20261016/native-probe.zip`, SHA-256
`996e51b6a863d137d557ff895765f3720a51b2cad401d41770eb85975be84266`.
Its manifest binds all three executable hashes and the Python test source hash
`46b2cb696c77d9d7a780819ebcb29b10776e3537246df4c0a435a7d30aa60b93`.
On 2026-10-16 the exact archive and all source entries were verified again before
transfer to the dedicated CodexBuddy account. All five native tests passed on
Windows Server 2025; the portable compiler case was skipped there as intended
(six discovered tests, 0.829 seconds, exit 0). Native checks observed the positive
console control, console-free child, exact arguments including Unicode/spaces,
wait/exit propagation, rejected inputs and launcher-loss cleanup. A final query
found zero remaining BranespaceService or QuietProbe processes.

The first PowerShell harness stopped because `ErrorActionPreference=Stop` treated
unittest's stderr diagnostics as a `NativeCommandError`; its empty log is retained.
A second invocation used `Start-Process -NoNewWindow -Wait -PassThru` with separate
stdout/stderr redirects, avoiding that harness error. The native log remains at
`C:\Users\CodexBuddy\branespace-rnd\quiet-launcher-native-20261016\attempt2.stderr.log`,
SHA-256 `328f53f8de6e6920e719f758d834ca83bc7064fb956340bd2a5003dc899fd289`.
Results and the hash were read back through Jump Desktop; that log was not copied
to the Mac. This run launched only synthetic fixture executables, not Core or a
service. It used a CodexBuddy shell inside an Administrator desktop. A full
CodexBuddy login session is still needed for the task/login checks.

The subsequent adapter slice below checks exact task-action binding locally.
Native job composition with the real installed runner still needs verification.
The complete Windows application,
GUI onboarding, signing, distribution legal closure, login/reboot and qualification
remain open. This candidate does not change ADR-162 or the service authority.

The challenge review checked executable selection, command-line ambiguity,
handle inheritance, pre-execution job assignment, bounded encoding and the
separation between abrupt cleanup and cooperative shutdown. Native argument
normalization now has the focused evidence above;
job nesting under Task Scheduler and real runner settlement remain unproven.
Ruff check/format checking and `git diff --check` passed. The skill structure
check passed for the new source directory (five entries) and delivery tests
(eight entries), with no exclusions; the twelve-line manifest and one-line
resource file were also inspected manually. Parent directory limits still pass.
The retained build manifest matches the saved C/header/resource sources, and
its test-source hash matches the prepared archive. The disposable build container
was stopped after its outputs were retained; the live dev checkout was unchanged.

## R&D: disable background startup from the native app (2026-10-16)

The macOS and Linux windows now expose **Disable background startup…** for an
unchanged registered application. The explicit confirmation explains that the
workspace stops, sign-in startup is removed, and instance data/browser pairing
remain. Ordinary Stop continues to retain the login registration. After removal,
the window reports that background startup is off and offers manual Open and
Enable again. Registration is observed separately from OS enablement, so an
already disabled OS job can still be removed.

This composes ADR-162's existing personal removal and native shutdown operations;
it introduces no new service, storage, pairing or effect authority. The private
`shell desktop disable` operation rechecks the exact selection under operator
custody, settles the service and any foreground workspace, then removes only the
registration/status files. Unknown shutdown preserves the registration and does
not retry. Both windows wait for their own foreground launcher to exit before
allowing another Open. A changed application still requires its existing review
path; this control does not admit a replacement release.

Focused checks passed:

```console
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest \
  tests.unit.app.desktop.test_application \
  tests.unit.app.desktop.test_cli \
  tests.unit.app.desktop.test_management \
  tests.unit.app.desktop.test_storage_review \
  tests.unit.release.linux_runtime.test_desktop_protocol -q
# 58 passed

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest \
  tests.architecture.application.test_desktop_service_boundary \
  tests.architecture.repository.test_import_and_core_boundaries \
  tests.architecture.repository.test_repository_architecture_policy.RepositoryArchitecturePolicyTests.test_test_tier_manifest_covers_current_inventory -q
# 53 passed

xvfb-run -a /home/bs-test/BranespaceXft/runtime/bin/python3.14 -B -m unittest \
  tests.unit.release.linux_runtime.test_desktop_protocol \
  tests.unit.release.linux_runtime.test_desktop_window -v
# 27 passed in the offline Debian test container

xcrun swiftc -typecheck \
  -module-cache-path /private/tmp/branespace-desktop-disable-swift-cache \
  tools/web_shell/distribution/DesktopApp.swift
```

The native Tk checks include confirmation/cancellation, disabled OS jobs, closed
output fields, uncertain shutdown, changed applications, and the foreground exit
race. The backend checks cover real private registration-file removal, unchanged
home bytes, exact selection changes while acquiring custody, and absence of
storage admission during removal. Ruff check/format and diff checks pass. The
branch's test-tier inventory was refreshed by discovery only, including six test
modules added earlier in this R&D branch; no exhaustive suite ran.

A separate component rehearsal exercised the exact candidate desktop operator
and Tk window against the **unchanged, verified installed runtime** in the
existing offline Debian container. Its test command adapter used the candidate
operator directly; the new private CLI dispatch has separate focused coverage.
Two Enable/Disable cycles used the real systemd user service and Core. Each
Disable removed the registration and stopped the workspace. Installation ID,
origin, database selection, the browser binding and all four stored objects were
retained. Original application source was verified, the pre-test disposable home
restored, and the container stopped afterward.

The attempted assembled-app rehearsal is not counted as a pass: the retained
fixture initially lacked newer desktop dependencies, then correctly required
storage re-admission after source changes. Explicit fixture maintenance settled
with zero migrations. Its subsequent package-verification rejection confirmed
that editing the frozen app does not produce a valid replacement artifact. Those
failures are retained; no verification was disabled and no release artifact or
compatibility lock was rebuilt. The successful component rehearsal kept the
installed application unchanged and loaded candidate operator code only in its
separate test clients.

Evidence and test scripts are retained under
`/private/tmp/branespace-desktop-disable-20261016/`, including
`operator-rehearsal.json`, `operator-rehearsal.log`, native-window results and the
initial failure logs. This is focused R&D evidence, not an assembled-app or
release qualification result. macOS visual interaction, the final source-matched
app rehearsal, login/reboot checks and Windows native probes remain open. The
computer-control tool still reported the Mac locked during this slice.

Affected executable source directories satisfy the structure limits. The
pre-existing generated `tools/repository/test-tiers.toml` exceeds the skill's
1,000-line limit (1,685 before this refresh; 1,691 afterward). It remains an
explicit structure follow-up; no exclusion or relaxed limit was added, and this
slice does not claim repository-wide structure conformance.

## Native package replacement investigation — 2026-10-16

**R&D feasibility evidence; no product update policy is adopted.** ADR-162's
shared-input amendment admits reading root-owned application files but explicitly
leaves package updates, active-runtime preservation and removal separate. The
existing R&D Debian/RPM preparation command remains an initial-install tool with
no maintainer scripts. The following experiment tests the missing lifecycle
boundary; it does not qualify application updates or change Accepted decisions.

The question was whether ordinary package-manager hooks can keep a running
Python application on one complete generation while its package is replaced or
removed. Eight tiny synthetic packages per format contained only two Python
modules and a generation text file. No Core wheel, plugin catalog, instance,
service, database, browser binding or application release was rebuilt or used.
The probe loaded one module before replacement and deliberately imported the
second afterward through a real, retained Python process. A separate case
paused installation after an idle check, then started that process before the
package manager unpacked its new files.

Native dpkg 1.22.22 and RPM 6.0.2 each passed five observation checks:

| Scenario | dpkg observation | RPM observation |
| --- | --- | --- |
| Update and remove without a runtime guard | The retained process held module 1.0 and imported module 2.0 after upgrade; after removal it remained alive with its resource file missing. | Same mixed-generation and missing-file result. |
| Fail only the old package's pre-removal hook | Upgrade returned 0: dpkg tried the new package's `prerm failed-upgrade`, which succeeded, then replaced the files. | Upgrade returned 1, but the new payload was already present when the old `%preun` failed. |
| Reject a known-active marker in the new pre-install hook | Upgrade returned 1 and retained generation 1.0. | Upgrade returned 1 and retained generation 1.0. |
| Reject a known-active marker before ordinary removal | Removal returned 1 and retained generation 1.0. | Removal returned 1 and retained generation 1.0. |
| Start a process after a successful idle check, before unpack | Upgrade completed and produced the same mixed-generation process. | Same successful upgrade and mixed-generation process. |

The marker cases test hook ordering and rejection, not a production process
identity, cross-user lock or shutdown implementation. The race is deterministic:
the hook records that it checked idle, the harness starts the old generation,
and only then permits unpacking. The real imports establish the resulting mixed
code; a nonzero package-manager exit alone is not treated as unchanged files.
Both synthetic packages were removed afterward and their target paths were
confirmed absent. All three owned containers were stopped after retaining logs.
They had no host mounts, no privileged mode and no connected Docker networks.
The live dev home, unrelated services and existing application fixtures were
untouched.

The standalone fixture source and reports are retained under
`/private/tmp/branespace-package-lifecycle-20261016`. The exact `probe.py` SHA-256
is `7bcff621d2b8e787814b488525ff4d8436d9ecdbb7bc04eee383315c9c5c5a03`.
`deb-evidence/deb-results.json` and `rpm-evidence/rpm-results.json` each record
five cases and `outcome=passed`, with `release_qualified=false`. Their `logs`
directories retain actual native command output, including Debian's fallback
and RPM's failed old erasure. These are local feasibility artifacts, not canonical
release receipts. The native scenario commands were:

```sh
/usr/local/bin/docker exec branespace-linux-package-command-deb-20261016 python3 -B /var/tmp/branespace-package-lifecycle-20261016/probe.py test deb
/usr/local/bin/docker exec branespace-rpm-fedora-rd-20261016 python3 -B /var/tmp/branespace-package-lifecycle-20261016/probe.py test rpm
```

Each fixture was prepared with `probe.py prepare deb` or `prepare rpm`, then
built with `probe.py build deb` or `build rpm`. The isolated AlmaLinux builder
used its existing `/usr/libexec/platform-python` and RPM 4.14.3 tools to produce
the synthetic RPM inputs. The Debian container built its own inputs. No download,
signing-key change, dependency repin or exhaustive verifier was needed.

Primary documentation agrees with the observed ordering:
[Debian maintainer scripts](https://www.debian.org/doc/debian-policy/ch-maintainerscripts.html)
define the old/new script fallback, and
[RPM scriptlets](https://rpm.org/docs/latest/man/rpm-scriptlets.7)
place old `%preun` after unpacking the new files and do not promise transaction
rollback. Separately, Chocolatey's
[documented upgrade behavior](https://docs.chocolatey.org/en-us/why/)
says a failing `chocolateyBeforeModify.ps1` produces a warning and continues.
Chocolatey was not executed in this experiment; that is documentation evidence
only, not native Windows verification.

The design consequences are bounded but material:

- A process check or shutdown hook alone cannot protect application files across
  package-manager replacement. Supported starts and file mutation need exclusion
  that remains effective across the whole transition, including gaps between
  maintainer scripts and interrupted transactions.
- The existing native `shutdown` result acknowledges a request; it is not proof
  that a conversation is idle or all external effects completed. Its child cleanup
  can escalate after the configured grace period. An automatic package update
  must not label that path as an effect-free pause or silently replay work later.
- Shared application ownership also requires accounting for other users and
  dormant login registrations. Protecting only the current process or current
  user's home does not finish package uninstall.
- Retaining versioned application generations could avoid replacement beneath
  running processes, but cleanup and native package-manager ownership must still
  be demonstrated. Keeping old executable bytes is not database rollback.

The next bounded design investigation must compare a native stop-and-hold flow
with retained application generations, including ordinary unattended package
maintenance and interrupted cleanup. The intended result remains a guided user
experience that does not require knowing Core process IDs or developer commands.
No automatic stop authority, machine-wide registry, new privileged service or
package-manager bypass is introduced by these findings. A concrete change to
ADR-162's lifecycle/ownership boundary still needs the architecture workflow and
owner approval before product implementation. Homebrew, Chocolatey, native login
and reboot checks, actual application integration and public qualification remain
open; these ten observations do not substitute for them.

## Normal application updates — approved design 2026-10-16

**Status: owner-approved design; implementation and qualification remain pending.**
The owner approved this revised design on 2026-10-16. Architecture authority is the
coordinated accepted amendment to ADR-162 and ADR-175 recorded in the ADR register.
Normal updates work from **Check for updates → Update** and ordinary Homebrew,
Chocolatey, APT and DNF commands. The earlier separate **Prepare for update**
workflow is withdrawn. A running background service alone must not block updates.

### Intended experience

| Entry point | Expected behavior |
| --- | --- |
| Check for updates | Show the installed version, installation owner, compatible available version and release notes. Checking does not stop work or install anything. |
| Update a personal installation | One native-authorized action verifies the candidate, waits for current work, coordinates replacement and any admitted storage maintenance, then restarts the previously running instance. |
| Update a package-managed installation | Use the owning manager (`brew`, `choco`, `apt` or `dnf`). The app delegates to that manager through a fixed native operation, using its normal privilege prompt where needed; it never overwrites manager-owned files itself. The equivalent terminal command performs the same coordination. |
| Work is still active | Show that the update is waiting. If work cannot settle within the bounded command window, postpone before replacing files and leave the current version usable. Do not kill or replay a conversation to satisfy an update deadline. |
| Update completes | Keep the home, chosen database, installation identity, stable browser origin and browser bindings. Reconnect the Shell automatically. No manual release re-registration, Core restart or routine storage-maintain command. |
| Update is interrupted or requires an exceptional migration | Show retained progress and a specific recovery action. Never report success from a missing acknowledgement, select a new database, or silently restore old data. |
| Uninstall | The owning installer removes its startup integration and application after settled shutdown, retaining instance data by default. A separate data-deletion action remains explicit. |

An update restarts only instances that were running before the operation; a
stopped instance stays stopped and can start normally on its next launch. Shared
installations account for every registered consumer, including other OS users
and dormant login entries. Idle services update without a preparation ritual.
Updates do not grant new plugin permissions, model access, pairing or effect
replay. Background update checking is distinct from unattended installation;
this proposal does not silently enable automatic downloads or scheduled updates.

### Approved coordination boundary

The recommended implementation coordinates a normal stop/replace/restart using
the owning installer. A package-wide guard prevents mixed application bytes;
same-user instance coordinators retain private runtime and storage authority.
A user-visible preparation command is not the mechanism for obtaining custody.

1. **Select one exact update through the installation owner.** A protected update
   intent binds the inspected old release and verified candidate, install owner,
   affected registrations and prior running state. Candidate availability,
   platform compatibility and integrity are checked before disrupting service.
   Package-manager signature/repository trust remains native. Direct macOS
   acquisition retains the accepted HTTPS/bootstrap and pinned Developer ID checks.
   Application discovery is separate from the plugin Registry; neither signing
   nor an HTTPS version list alone claims channel freshness or rollback protection.
   Authenticated channel selection and Linux repository trust still need their
   own completed design/approval before an Update button can promise them.
2. **Fence new work and wait for admitted work.** Request a reversible maintenance
   hold through each same-user coordinator before declaring an instance ready.
   The hold must serialize with submissions, Run starts, channels, schedules,
   maintenance and computer/effect ownership; a responsive HTTP status or a
   shutdown acknowledgement is insufficient. Wait for actual owner settlement.
   A busy or unreachable consumer postpones before file mutation. Cancelling
   preparation restores intake only when no replacement or maintenance has begun.
   Existing forceful shutdown escalation is not proof that a normal update is safe.
3. **Keep application custody through replacement.** A native entrypoint obtains
   a shared lease before loading replaceable application code and retains custody
   over its descendants. The owning manager obtains exclusive custody before
   unpacking and persists a protected pending record across hook gaps and reboot.
   Only verified package completion or explicit repair clears that hold. A failed
   old pre-removal hook or a one-time idle check cannot establish this exclusion.
4. **Keep private authority with its owner.** Minimal bounded registration records
   outside private homes account for package consumers; they carry no credentials,
   conversation data or executable commands. Same-user coordinators operate on
   their own instances. A package hook must not interpret user-supplied commands,
   load candidate Python as root to inspect homes, or treat administrator access
   to program files as permission to inspect private conversations. Dormant
   registrations reconcile the exact verified update on their next normal launch.
   Cross-user signalling and interrupted registration/removal require native proof.
5. **Make routine storage admission part of the same update.** The exact update
   action delegates admission of a verified compatible artifact for the already
   selected provider, destination and namespace. It does not accept whichever
   artifact happens to appear at startup. Normal checksummed forward maintenance
   uses ADR-175's exclusion and canonical admission receipts; its scope and
   recovery requirements must be known before replacement. Necessary provider
   backup/recovery prerequisites are checked first. A different provider, target,
   destructive/incompatible migration, missing maintenance authority or unavailable
   store enters guided recovery instead of an empty SQLite fallback. Retained
   old executables are not database rollback; no automatic schema downgrade or
   uncertain maintenance replay follows from this proposal.
6. **Verify, re-register and restart within the operation.** After exact package,
   release and storage checks succeed, update the selected registrations and
   restart the previously running instances at their existing origins. Preserve
   attention/recovery holds on any uncertain completion. The user can inspect
   which phase failed and repair it; automatic startup does not clear a failed
   update by guessing. A compatible success needs no second approval or Resume.
7. **Remove startup integration as part of uninstall.** The owner-authorized
   uninstall asks affected native workflows to settle and retire their exact
   startup definitions and registration records before removing application files.
   If a consumer cannot settle or its removal is uncertain, report that condition
   without pretending the application is fully uninstalled. Private data remains.

The shared guard and minimal inventory are accepted boundaries; the experiments
below do not establish a complete implementation. The ordinary update command
orchestrates them. All four package managers must be tested at the point
that actually prevents file replacement; warning-only hooks are insufficient.
No resident privileged daemon, setuid helper or kernel abstraction is proposed.
If native manager hooks cannot provide the required coordination, revisit the
mechanism rather than making users perform manual preparatory steps.

### Recorded decision and focused next proof

The accepted coordinated amendment replaces ADR-162's manual re-registration/
resume requirement and ADR-175's separate confirmation only for a narrowly
delegated compatible update. ADR-164's work/settlement authority remains governing.
The register, reciprocal precedence, security guidance and focused invariants
record the approval; no platform, repository or release is qualified and no new
ADR identity or normative companion is introduced.

The next disposable product proof is one idle background instance updated through
an ordinary package command and automatically restarted at the same origin.
Adversarial cases must cover active work arriving during preparation, another
user's consumer, new starts during unpack, interruption at every persisted phase,
failed storage admission, and uninstall with a dormant login registration. Test
native manager hooks independently before a complete installed rehearsal.

Retained immutable generations are an alternative if same-path coordination
cannot meet the experience: they avoid changing a running interpreter's inputs
but still need package-owned retention, cleanup and schema compatibility. A
manual prepare/update/review sequence is no longer an acceptable product fallback.
The earlier native guard results remain useful evidence about file custody only;
they do not prove automatic work draining, storage admission or restart.

### Disposable native guard experiment — 2026-10-16

A standalone model in the isolated Debian container used native `flock` custody,
a durable root-owned transition marker and real dpkg pre/post hooks around tiny
synthetic modules. Five grouped checks passed:

- active processes under UIDs 65534 and 1 each independently blocked an upgrade
  before files changed; stopping one did not bypass the remaining reader;
- after the preparation helper persisted the marker, released its exclusive
  lease and exited, both UIDs were denied a new start while the pre-install shell
  was deliberately paused before unpacking; verified completion
  admitted a process with both modules at generation 2.0;
- an installer process exiting with code 42 after preparation left startup held;
  wrong payload bytes prevented clearing it, and an explicit exact-file check
  after fixture repair permitted the next start;
- a registration-presence fixture remained after its owning process exited and
  blocked removal; a different UID could neither unregister it nor unlink its
  private record or the root-owned lease through native filesystem operations;
- after the owning UID retired its record and all readers had settled, dpkg
  removal succeeded and the synthetic payload was absent.

This model uses the host interpreter for package hooks and an existing prepared
user-readable interpreter for the two ordinary test processes. It exercises the
OS primitive before importing the synthetic payload; it is **not** the required
native pre-interpreter product launcher. The registration record is a stand-in,
not a real systemd service. It has no production record parser, secure path walk,
shared-inventory limits, release authentication, descendant-lifetime proof,
power-loss recovery evidence or application integration. Those remain implementation
obligations.

The first attempt stopped before its first scenario because the earlier fixture
had deliberately made `/usr/local` root-only. That restriction was preserved; the
corrected test selected the already prepared interpreter for ordinary users.
Failure evidence and the successful source/logs are retained under
`/private/tmp/branespace-package-guard-20261016/attempt-1` and `attempt-2`.
`attempt-2/results.json` records five cases, `outcome=passed`,
`release_qualified=false` and `product_code=false`. Source SHA-256 values are:

- `gate.py`: `6a980767bdfb0621c976522743863e20a682231a54a9b1a72022aa2c739197fc`;
- `rehearse.py`: `619ac709703906b921585778f724aea9d62247c71d025afe8a821affe0f2add7`.

The exact native command was:

```sh
/usr/local/bin/docker exec branespace-linux-package-command-deb-20261016 python3 -B /var/tmp/branespace-package-guard-20261016/rehearse.py
```

The synthetic package was purged, its payload was confirmed absent, the builder
restriction was rechecked, and the container was stopped. No application release,
compatibility lock, private home, installed OS startup definition or live Core
was modified. This is focused R&D evidence for a proposal, not release qualification.

### Homebrew cask transition experiment — 2026-10-16 R&D

Four grouped observations passed through 13 actual `brew install --cask`,
`brew upgrade --cask` and `brew uninstall --cask` commands. The fixture captured
installed Homebrew commit `cdc1ca503231b9a96da64526774915d913c3ec9f` and portable
Ruby 4.0.7 into a separate temporary prefix. Each local ZIP contained two inert
Python modules and a hook script; no Branespace application, home, startup entry,
release selection or database was involved. The casks used current structured
`*flight_steps` and a generic moved artifact, not legacy Ruby flight blocks.

| Observation | Actual result |
| --- | --- |
| Upgrade without a runtime guard | A retained process loaded generation 1 before upgrade and generation 2 afterward. It also survived package removal with its resource file missing. |
| Reject the new version's `preflight_steps` | Upgrade returned 1 and restored generation 1, but the target was already absent when the rejecting hook ran. Final rollback does not mean the old files stayed available throughout. |
| Reject the installed version's `uninstall_preflight_steps` | Both upgrade and ordinary uninstall returned 1 before moving the old payload. Generation 1 remained present. |
| Start after an idle check, before replacement | The old removal hook paused after its check; a new process started and loaded generation 1. Upgrade then completed, and that process loaded generation 2. |

The findings fit the proposed single-action update experience: the normal manager
command needs coordination before removal, with exclusion retained across the
transition. A new-version install hook alone is too late, and an old-version idle
check alone still races. The failed-install path also reran the old version's
install hooks while restoring its payload; a future completion hook must not
mistake that restoration for a successful update. These observations do not adopt
the proposed coordination boundary or prove application work settlement.

[Homebrew's current structured-hook documentation](https://docs.brew.sh/Cask-Cookbook#stanza-flight_steps)
allows a failing `run` step to abort and describes its sandbox restrictions.
The captured [upgrade implementation](https://github.com/Homebrew/brew/blob/cdc1ca503231b9a96da64526774915d913c3ec9f/Library/Homebrew/cask/upgrade.rb#L460)
starts old-artifact removal before installing the new artifacts. Native sandbox
access to Branespace's private coordinator, real signed `.app` behavior,
other-user consumers, interruption and automatic restart still need product
integration. The temporary prefix is Homebrew's nonstandard Tier 3 layout;
this is hook-ordering evidence, not qualification of the supported installation.

Sources, command logs, phase traces and `results.json` are retained under
`/private/tmp/branespace-homebrew-updates-20261016`. The exact command was:

```sh
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B /private/tmp/branespace-homebrew-updates-20261016/rehearse.py
```

`rehearse.py` SHA-256 is
`f97ec1fd977a9ab24c2379c6767729199ab9a8bc8113c33ed82166134491222f`;
`prepare.py` SHA-256 is
`df061ea60c2453d94bd119254337ee3eb3c2ccebe0d11acbdcf4efe4bf3711c0`.
The initial attempt stopped before installation because the outer session sandbox
prevented Homebrew's sandbox from starting. Its evidence remains in the sibling
`branespace-homebrew-updates-20261016-attempt-1` directory. The native rerun passed.
Homebrew fetched its public Core tap into the disposable prefix during upgrade;
all fixture payloads were local, and no other package was installed. All four
fixture payloads and their Caskroom registrations were absent after cleanup.
The temporary Homebrew prefixes, downloaded tap, caches and working directories
were then removed; sources, cask definitions, traces, logs and cleanup results
remain available. The isolated Cellar contained no installed formulae.
No live Homebrew configuration, Core instance, accepted ADR, release artifact or
compatibility lock changed. No product suite or release qualification ran.

## Recovery prerequisites for normal updates — 2026-10-16 R&D

This is an implementation inventory for the revised update proposal, not new
architecture authority or release qualification. Normal updates remain one action
through the installation owner; the inventory does not restore the withdrawn
manual preparation step.

The existing recovery paths have different scopes:

| Existing path | Observed boundary | Consequence for the updater |
| --- | --- | --- |
| Personal SQLite local-file snapshot v1 | `backup create`, `verify` and `restore` preserve selected storage and the offline principal. Capture requires exclusive stopped-runtime custody; unsettled maintenance is rejected. | A snapshot is a separate recovery input, not evidence that a running conversation settled or permission to restore it automatically. |
| Personal remote Core storage | The local-file snapshot reader rejects any selection outside its exact bundled SQLite profile. The public guide explicitly defers coordinated personal remote backup/restore. | Copying the home cannot satisfy a database-backup prerequisite. Determine the selected provider's actual recovery support before replacing files for a change that needs it. |
| Managed Core backup/restore | The existing commands require independent managed configuration, maintenance authority and recognized same-deployment restore custody. | Do not invoke them as a shortcut for a personal installation or treat their receipt as permission to restore another deployment. |
| Windows personal snapshots | Current snapshot capture/inspection uses POSIX descriptor, ownership and directory-publication operations. Native Windows runtime custody does not make that implementation portable. | A Windows backup path still needs implementation and native verification; no portable backup claim follows from the startup tests. |

The first automatic-update proof should use a candidate with unchanged selected
storage inputs so that ordinary application replacement and restart can be tested
without conflating them with database maintenance. Later proofs must separately
cover a changed provider artifact, compatible forward maintenance and exceptional
recovery. A compatible update must not ask the user to run `storage-maintain` by
hand. If a particular change requires a backup that the selected provider cannot
yet supply, explain that before disrupting the current instance; do not change the
database choice, accept a home-only copy, or infer schema rollback from retained
application files.

Three focused existing integration scenarios passed from the isolated worktree
on macOS in 24.639 seconds:

```sh
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest tests.integration.substrate.restore.custody.test_application.PersonalSnapshotAdmissionTests.test_public_round_trip_retains_selected_storage_and_offline_identity tests.integration.substrate.restore.custody.test_application.PersonalSnapshotAdmissionTests.test_live_runtime_prevents_creation_and_release_allows_it tests.integration.substrate.restore.custody.test_application.PersonalSnapshotAdmissionTests.test_unsettled_maintenance_is_rejected_in_both_source_and_inert_archive -v
```

They exercised the actual CLI with disposable homes, including source capture,
inert verification and restored-home admission. No native remote database,
Windows snapshot, installed updater, scheduler integration or release gate was
run. The live development home and Core process were untouched.

## Remaining work

1. Repeat the installed permission/conversation workflow on a clean machine.
   Resolve the public pipeline's host/dependency policy gaps
   before qualification. Native v2 macOS/Safari Shell preparation now passes;
   Core source/archive construction also passes. The complete macOS desktop
   dependency closure and integrated portable ODBC preparation pass in disposable
   R&D. Source-matched v2 app assembly, conversation, background handoff and idle
   recovery now pass in disposable installed integration. Full onboarding
   permission completion and persistence across a normal restart also pass in
   Chrome. Safari's same-tab display/reconnection follow-up also passes; the
   original display anomaly was not reproduced and its cause remains unproven.
   The expanded legal profile and complete release assembly remain separate.
2. Test actual sleep/wake and logout/reboot, and extend repair coverage beyond
   idle-instance crash recovery. Complete the approved download path with real Mac
   signed release assembly, release publication and an integrated rehearsal.
   Actual R&D notarization/stapling and Gatekeeper bootstrap verification now pass;
   isolated staging delivery has passed its inert-file checks.
3. Finish Linux graphical login/reboot checks and Windows installed-runtime
   portability, then their installers. The exact-host Linux Core/Shell service and
   HTTP binding/recovery rehearsal has passed. A relocated Python 3.14.8 runtime
   with all 38 selected dependencies now passes targeted native/CLI checks in
   Debian 13 and AlmaLinux 8. ODBC preparation now has an automated, tested wheel
   path; CPython extraction/normalization now passes through its automated
   preparation command. Automated application assembly and source-matched v2
   installed HTTP recovery now pass with builder Python inaccessible. The
   v2 artifact format now records Firefox accurately, and native Firefox
   persistence/process-custody probes pass. Installed Firefox storage setup,
   pairing and refresh now pass. The tested native provider update also permits
   full onboarding, explicit permissions and conversation. Automatic reconnection
   and another conversation after both Core-child and supervisor restarts now
   pass without page navigation. A controlled false shell revision change is now
   corrected in provider `0.1.2`; fresh onboarding and four explicit conversations
   across service transitions pass. The original incident's exact filesystem
   trigger remains unobserved. The desktop CLI now selects Linux's existing user
   service. The Run controls race is fixed, and focused installed Stop/Resume and
   user-manager restart checks preserve unsent drafts and permit the next explicit conversation
   without replay or page navigation. The native window now passes installed
   background handoff and Stop/Open checks, and menu preparation passes real GIO
   parsing. Readable Xft typography and fresh native-window onboarding through
   conversation, handoff and Stop/Open now pass. The same complete workflow now
   passes from a root-owned shared application; two-user read access and private
   instance isolation pass. Disposable Debian installation, the complete installed
   workflow and package removal with exact data retention now pass. Finish actual
   graphical login and menu launch,
   Windows installed-runtime portability, distribution and qualification inputs.
   A fresh Windows CPython runtime now contains the selected Core/dependency wheel
   closure and passes the relocation/native-operation checks above. Explicit
   bundled TLS trust selection now passes the affected Core and bundled cloud
   provider component probes; complete Windows application assembly remains open.
   The approved named-pipe boundary now has the focused product-transport evidence
   above. Verified Shell assets, two child generations on one port and clean
   parent-loss shutdown now pass natively. Selected Core server/desktop dependency
   preparation, native metadata persistence, real Core startup and first pairing
   through the Shell proxy now pass. The retained Core listener restart defect is
   fixed; three real Core/Shell generations now preserve pairing and Origin while
   renewing authority. Native release-file capture/private materialization and
   installed supervisor composition now pass, including child failure, native
   shutdown and complete supervisor relaunch. That rehearsal used synthetic
   release selection and page assets. Actual assembled release admission, the full
   plugin closure, application assembly and browser onboarding remain open.
   The approved v2 compatibility implementation still needs integrated platform
   evidence and qualification.
4. Homebrew, Chocolatey and signed APT/DNF distributions sharing installation behavior.
   Initial Debian package installation/removal and signed local-file RPM/DNF
   installation/removal pass. Both formats now have an unsigned R&D preparation
   command that verifies the actual archive payload. Active package replacement,
   release recipes and signed repository publication remain separate. Native signed
   APT/DNF feed acquisition now passes the disposable positive and negative cases
   above; product implementation awaits the repository-trust proposal's approval.
   Ten native package-transition observations now demonstrate why a pre-removal
   hook or one-time idle check cannot protect active application files; the
   package-update and uninstall coordination design remains explicitly unfinished.
   A two-UID native guard prototype now passes the five grouped checks above;
   the revised normal-update proposal above withdraws manual preparation and awaits
   approval of automatic coordination and bounded storage admission. Four native
   Homebrew hook observations now establish removal/install ordering, rejection
   behavior and the same check/start race; actual application integration remains.
5. Provider-aware backup/recovery and updates respecting package-manager ownership.

The first profile starts after OS login. A continuously available headless instance
needs the separate managed service profile and appropriate noninteractive credentials.
Database selection remains explicit and never silently falls back to SQLite.

## Windows task-to-launcher integration candidate — 2026-10-16 R&D

The isolated task adapter now derives `bin/BranespaceService.exe` from the exact
selected `runtime/python.exe` and supplies only the instance path. It rejects
another interpreter name, runtime position or non-normalized path before invoking
Task Scheduler. The existing fixed COM script still compares the complete task
XML and protected current-user descriptor. No arbitrary executable setting,
selection-schema change, new privilege or service authority is introduced.
The runtime/interpreter and release checks inside the runner remain independent.

Publish/start require both executable files to pass the existing native private
application reader and a bounded nonempty image-header check. This is file custody,
not publisher authentication or release verification. Inspect/cancel/remove do
not require the files to exist: they reconcile the exact registered action so
application damage cannot itself make registration retirement impossible. Stop
still requests Core shutdown once and waits for exclusive runner custody before
cancelling a queued OS retry; the launcher adds no force-stop or replay authority.

Focused regression verification from the isolated worktree was:

```sh
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest tests.unit.app.desktop.test_windows tests.unit.app.desktop.test_management tests.unit.app.desktop.test_selection tests.unit.app.desktop.test_runner tests.architecture.application.test_desktop_service_boundary -q
```

**65 discovered, 54 passed and 11 Windows-only skips**, in 0.176 seconds. New
cases cover the fixed action, rejected layout, private executable reads before
publish/start, and cleanup with unavailable application files. Native task-definition
fixtures now create private copies of the interpreter under the expected layout;
they never execute those stand-ins or initialize an instance. They remain unrun
for this revision. Ruff, formatting and scoped structure checks pass; both affected
Python directories retain fifteen entries, and the largest file is 689 lines.
The unrelated existing `tools/repository/test-tiers.toml` size violation remains
outside this slice; this is not a whole-repository compliance claim.

A separate disposable native composition probe is prepared at
`/private/tmp/branespace-windows-runner-20261016/composition.zip`, SHA-256
`08f65707cea2f3cde042c044225a6694b6353f029db4d202f37159b5ae20b0d5`.
It checks the prepared runtime baseline before copying it and overlays only the
nine changed Core files. A fixture-only startup hook substitutes synthetic release
admission and HTML, while the actual CLI, private selection, runner, supervisor,
Core/Shell children, native controls and browser binding renewal execute normally.
The intended observation is two console-free start/stop cycles at one stable
origin, duplicate exclusion, unchanged binding, settled children and released locks.
This probe has been syntax-checked but **has not run**. It is not an application
release, compatibility lock or qualification artifact.

Jump Desktop stopped accepting guest input during preparation; reconnecting the
viewer led to a black display. No probe was transferred or executed, and no Windows
service/task, IIS/MSSQL installation, live development home or primary checkout was
changed. Actual composition, native task-definition verification, full CodexBuddy
login, reboot, GUI onboarding and packaging/signing remain open. This source
candidate is not an operational Windows startup claim or release qualification.


## Windows launcher preparation command — 2026-10-16 R&D

The [Windows launcher guide](../../../tools/web_shell/windows/README.md#automated-preparation)
now provides a bounded, offline preparation command with captured source inputs,
actual image/manifest checks, retained diagnostics and atomic no-replace output.
Its real compiler result is byte-identical to the launcher already tested on the
Windows VM. Ten new preparation cases pass on macOS and Linux, the local portable
encoder case passes, and two native CLI failure probes pass. Five Windows runtime
cases were not rerun; combined runner/task/login, complete app assembly and signing
remain open. No C launcher or runtime authority changed.

The new test module is registered and the saved test inventory is reconciled with
current discovery, including three previously uncounted cases. This is discovery,
not execution of the full suite. The affected launcher and delivery-test directories
satisfy the structural limits. The pre-existing oversized `tools/repository/test-tiers.toml`
is now 1,692 lines and remains outside the 1,000-line budget; no structural exception
was introduced or full-repository compliance claimed. Its separate structural
remediation and exhaustive/release qualification remain outstanding.


## Shared Linux/Windows desktop window — 2026-10-16 R&D

**Implemented candidate; native Windows execution pending.** The existing Linux
Tk window moved from `tools/web_shell/linux/desktop_ui.py` to
`tools/web_shell/native/desktop_ui.py`. The Linux preparer copies the same fixed
application path as before. The new Windows preparer copies that shared source
into a fresh `desktop` directory using the existing protected Windows operational
file APIs. This remains preparation from explicitly selected local sources,
not release authentication, application assembly, installer ownership or
qualification. No application package, compatibility lock or dependent repository
was rebuilt or repinned.

Windows uses `pythonw.exe` for the window only. Existing Core commands retain
`runtime/python.exe`, isolated interpreter arguments and the closed desktop CLI.
The child environment comes from OS-derived user/system folders and omits ambient
Python paths, credentials and browser-command overrides. A console-free creation
flag is requested; native execution must verify that behavior in the complete app.
Preferences retain only the explicit home path through existing private NTFS
custody, without database selection, browser credentials or domain state.

The implementation review caught two Windows shutdown hazards. First,
`Popen.terminate()` does not provide the POSIX graceful signal used by the Linux
window. Windows Stop/Close now request the existing native shutdown instead.
Second, a stopped acknowledgement and the window's own foreground child exit can
arrive in either order. Close waits for both; Stop keeps controls held until that
child exits. Failure keeps the window available for inspection, with no force
kill, automatic retry or new lifecycle authority. The operator-command timeout
still reports an unconfirmed operation; it is not evidence of Core settlement.

The bounded pipe reader now uses Python's nonblocking pipe API on both platforms,
with the existing 8 KiB response bound, closed JSON projection and deadline.
The standard-library behavior is documented for Windows pipes since Python 3.12;
that is an implementation basis, not a substitute for the pending native test.

Focused verification:

```sh
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest tests.unit.release.web_shell_delivery.test_windows_desktop tests.unit.release.linux_runtime.test_desktop_protocol tests.unit.release.linux_runtime.test_desktop_entry tests.architecture.application.test_desktop_service_boundary -q
```

The local run discovered 38 tests: **33 passed and 5 native-only cases skipped**.
The new tests cover exact child arguments/environment, private preference dispatch
and failures, preparation refusal, and both shutdown acknowledgement/exit orders.
The Windows native pipe case remains skipped on macOS. The disposable Linux GUI
container ran the shared protocol and Tk window modules using the prepared Python
runtime and Xvfb: **27 passed**. That includes setup, service handoff, storage
review, background disable, font rendering and closing over deterministic command
doubles; it does not rerun the complete installed application or Windows.

The desktop controls were unavailable through Jump Desktop (`cgWindowNotFound`)
during this work. No Windows application, service, live Core, instance, grants or
queued prompt was changed. Native Windows preparation/window/pipe tests,
complete app assembly and onboarding, actual task integration and login/reboot
remain open. The normal-update proposal above remains proposed; this window
adaptation does not implement it or restore the withdrawn Prepare for update UX.

The exact Linux command was:

```sh
docker exec --user bs-test branespace-linux-desktop-manager-rd-20261015 /usr/bin/env -i HOME=/home/bs-test PATH=/usr/bin:/bin /usr/bin/xvfb-run -a /home/bs-test/BranespaceXft/runtime/bin/python3.14 -I -B /var/tmp/branespace-desktop-window-20261016/run_tests.py
```

The final 27-test run took 0.599 seconds; its retained host log is
`/private/tmp/branespace-desktop-window-20261016/linux-tests.log`. The disposable
container was stopped afterward. The preparation CLI's actual `--help` and
non-Windows refusal paths also passed without creating an application directory.
Ruff lint/format checks and diff whitespace validation passed. Test inventory
validation covers 19,192 discovered cases in 1,651 modules; it does not execute
the full suite. The affected native/window/test directories pass the structure
checker (largest changed source: 931 lines). The already oversized test inventory
is now 1,693 lines and remains unresolved; no exception or repository-wide
structural compliance is claimed. No release qualification was run.


## Windows graphical application entry — 2026-10-16 R&D

A fixed `application/bin/Branespace.exe` entry is now implemented and cross-built
for the shared native window. It derives the bundled `pythonw.exe`, shared UI
script and resource root from its own location, accepting only an optional
instance path. It does not create a shortcut, register a task, initialize a home,
choose storage, grant access or authenticate a publisher. Full application
assembly and native execution remain separate unfinished steps.

The service entry and its argument encoder were left unchanged. The builder
now has two closed entrypoint choices with distinct source capture, manifest
identity, output name and import checks. Both retain bounded compiler deadlines,
new-output publication and retained progress/failure evidence. The GUI entry adds
only the system USER32 import for a fixed startup-error dialog. It waits for its
window child and uses atomic job assignment for parent-loss cleanup; normal Core
Stop remains cooperative. Whether closing the complete Windows window preserves
its registered background service still needs native integration testing.

Actual offline MinGW preparation succeeded for both entries. The desktop image
is 130,797 bytes, SHA-256
`f292e438d9a3b67fc6d53b45caaaceef2f025a44d743aeb4f2cdc44fc967ad97`.
Its record digest is
`10fd16acb8b85372a95dbeb3f061b5289bf552b12236bfd27681b51fe74707b9`.
The rebuilt service image remains byte-for-byte identical to the native-tested
`dbd21a940d9d70cd6bc80af65c034d59aacc8f56c439f1af6cd5ce794d3a1f37` image.
The new service record is
`2db175ce26f8ae3c2527f7bea2bac14c27ece99a4e0b2c804001cd6f285d6aba`.
These records describe unsigned disposable preparations, not a compatibility
lock, complete dependency inventory, application package or canonical evidence.

Focused verification:

```sh
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest tests.unit.release.web_shell_delivery.test_windows_launcher_build tests.unit.release.web_shell_delivery.test_windows_quiet_launcher -q
```

On macOS, 19 tests were discovered: **14 passed and 5 Windows cases skipped**.
The actual C argument helper was compiled and run against fixed-layout,
Unicode/space/quote/trailing-slash and capacity failures. The offline Linux
builder discovered the same 19 tests: **12 passed and 7 skipped**, because it
has no host `cc` in addition to lacking Windows. Its cross-compiler did compile
both actual Windows entries. The existing service native results are retained;
the new desktop image has not executed on Windows.

The R&D sources, compiled images, preparation records and compiler logs are under
`/private/tmp/branespace-windows-desktop-launcher-20261016/native`. The owned
network-isolated builder was stopped. Jump Desktop still returned
`cgWindowNotFound`; no VM, application, service or live dev home was changed.
Native GUI launch/exit, full app assembly/onboarding, service handoff and
login/reboot remain open. No update authority, package replacement, dependency
repin, release artifact or qualification was added by this entrypoint work.

The focused `tests.architecture.application.test_desktop_service_boundary` module
also passed all 9 tests. Ruff lint/format and `git diff --check` passed. Inventory
validation loaded 19,195 cases across 1,651 modules without executing the full
suite. The affected Windows source and delivery-test directories pass the skill's
read-only physical-line/layout checker; the largest changed source is 310 lines.
The pre-existing 1,693-line `tools/repository/test-tiers.toml` still exceeds the
1,000-line limit, without growing in this change. No exemption or whole-repository
compliance is claimed. Final review covered fixed child paths, argument bounds,
handle/job lifetime, source capture and unchanged service bytes; native window
and background-service composition remain unverified, not inferred from tests.


## Windows dependency-build command custody — 2026-10-16 R&D

Inspection of the remaining Windows assembly path found three concrete POSIX
assumptions in the reusable dependency installer: the interpreter/site-packages
layout, retained descriptor-relative wheel staging, and process-group cleanup.
The earlier manual Windows dependency experiment does not turn those shared
helpers into a native preparation command. This step implements only the native
command execution prerequisite, keeping existing platform callers unchanged.

The candidate `tools/web_shell/windows/commands.py` reuses Core's current Win32
process layouts and protected file mechanisms. It retains exact child/job handles,
assigns a kill-on-close job at creation, limits inherited handles to standard
streams, and passes only OS-derived system paths plus an attempt-local temporary
folder in the environment. It bounds each captured stream at 1 MiB, rejects a
lingering descendant or unsuccessful exit, and records unconfirmed cleanup as a
failure. It neither reopens by PID nor claims OS sandboxing, network isolation,
undo of external effects or unconditional preemption of a blocked native call.

Each attempt gets an exclusively created private directory before process
creation. Reusing its label fails even if no output was produced. Nonempty logs
are retained during capture; a zero-length stream is represented by its byte
count. Review caught an incorrect initial use of the desktop service-record
writer, whose 64 KiB bound and nonempty requirement do not fit build output.
The corrected runner uses the existing native writer's explicit log bound;
service-record policy was not changed. Creation interrupts and uncertain cleanup
retain a failed attempt, without automatic retry or false success.

Focused command:

```sh
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest tests.unit.release.web_shell_delivery.test_windows_commands tests.unit.release.web_shell_delivery.test_windows_launcher_build tests.unit.release.web_shell_delivery.test_windows_quiet_launcher -q
```

The local run discovered 36 cases: **27 passed and 9 Windows cases skipped**.
The new module alone has 13 passing portable cases and 4 unrun native cases.
Portable tests use real local pipes and inert Win32 outcomes, including output
bounds, closed environment, nonzero exit, timeout, interrupted creation, remaining
descendants, lost accounting and preservation of an existing attempt. Native
creation, NTFS publication and cleanup remain unverified for this new runner.

The 28-file source-only probe ZIP is 38,979 bytes with SHA-256
`1f0a207f42adfbd2cca6bdaec215541e599fd29526431cee3303d4675a0a1762`.
It is retained at `/private/tmp/branespace-windows-build-commands-20261016/probe.zip`
and checks hashes before importing captured source. It requires the unelevated
CodexBuddy account and operates only on disposable temporary test directories.
Its isolated macOS import/test path passed (13 cases, 4 native skips). The native
probe was not transferred or executed: Jump Desktop again returned
`cgWindowNotFound`. No installed runtime, task, database or live dev home changed.

The runner must pass native testing before connection to Windows dependency
installation. Native wheel staging, installed-file validation, complete runtime
and application assembly, GUI onboarding and login/reboot are still open. This
candidate does not implement the pending normal-update proposal or enter release
qualification. No dependent source was repinned and no release artifact rebuilt.

Ruff lint/format and diff whitespace checks passed. The explicit inventory now
loads 19,212 cases across 1,652 modules; this is discovery, not full-suite
execution. The affected Windows source and delivery-test directories satisfy the
scoped physical-line/layout checks (largest new source: 383 lines). The existing
oversized test-tier manifest is now 1,694 lines after registering this module;
its structural remediation remains unresolved. No exemption or repository-wide
compliance is claimed. Final review covered log bounds, attempt reservation,
closed environment, native call flags, exact-handle cleanup and source-only probe
capture. Native testing is a blocking prerequisite to integrating this runner.

## Linux x86-64 portable ODBC input — 2026-10-16 R&D

The Linux ODBC preparer now accepts an explicit `--architecture x86_64` alongside
the unchanged default ARM64 selection. Each target fixes its upstream wheel name
and digest, extension name, ELF machine, native dependencies, symbol requirements
and compiler flags. Host or wheel metadata cannot silently select another policy.
The x86-64 recipe uses baseline `-march=x86-64 -mtune=generic`; foreign ELF files,
unreviewed dependencies/search paths and an increased ABI floor remain rejected.

The pinned [pyodbc 5.3.0 upstream wheel](https://pypi.org/project/pyodbc/5.3.0/)
has SHA-256 `08b2439500e212625471d32f8fde418075a5ddec556e095e5a4ba56d61df2dc6`.
The existing exact unixODBC 2.3.14 source pin and complete source/license payloads
are preserved. The measured manager imports GLIBC 2.2.5, 2.3, 2.3.2, 2.14 and 2.17;
the extension's imports remain unchanged after adding `$ORIGIN/pyodbc.libs`.
No application release lock, dependent repository or public artifact was repinned.

The complete changed CLI passed offline as UID 65534 on emulated Linux x86-64,
with AlmaLinux 8/glibc 2.28 and the previously prepared CPython 3.14.8 base.
The original configure probe exceeded its 120-second budget while still advancing
through libtool configuration. Its logs are retained. The successful probe and
product run used a four-minute configure budget; compilation remains bounded at
four minutes. The replacement disposable builder uses an init process to reap
orphaned build children, has no network or host mounts, and installs nothing on
the host. This is preparation evidence, not native-machine qualification.

The derived wheel SHA-256 is
`40535c4c2ccd64f0dc9479d2a40bc578aa7774e5fc462f44339d38cc99168c74`.
Its full RECORD passed validation. A fresh extracted copy was moved to a path
with spaces, with both its original prefix and build prefix made unavailable.
An isolated Python subprocess imported pyodbc 5.3.0 and `/proc/self/maps` confirmed
that it loaded exactly the relocated bundled `pyodbc.libs/libodbc.so.2`.
Driver enumeration returned an empty list; no SQL Server driver, credentials,
database connection or instance was installed or created.

Focused commands:

```sh
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest tests.unit.release.linux_runtime.test_odbc_wheel -v
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B /private/tmp/branespace-linux-x64-odbc-20261016/product_rehearsal.py
docker exec --user 65534:65534 branespace-linux-x64-odbc-init-20261016 /tmp/odbc-probe/runtime/bin/python3.14 -I -B /tmp/odbc-probe/relocation_probe.py
```

All 19 focused tests passed, including both target profiles and rejection cases.
Ruff lint/format, diff whitespace and the scoped structure checks for
`tools/web_shell/linux` and `tests/unit/release/linux_runtime` passed. Final review
covered explicit target selection, native dependency bounds, preserved wheel
validation and source notices, exact runtime loading and unchanged ARM64 defaults.
No complete product suite or release qualification ran; the ARM64 native build
was not repeated. Full x86-64 Tcl/Tk and dependency closure, application assembly,
installation/service behavior, physical-host testing and legal-policy completion
remain separate work.

Inputs, source hashes, both probe attempts, CLI logs, the preparation receipt,
derived wheel and relocation result are retained under
`/private/tmp/branespace-linux-x64-odbc-20261016`. The task-owned builders were
stopped after evidence capture; the live development Core and user databases were
untouched. Normal updater implementation remains governed by the separately
recorded owner-approved ADR-162/175 amendment; this dependency preparation does
not establish automatic update behavior.


## Reversible background update holds — R&D 2026-10-16

**Status: two owner-local slices implemented and tested; whole-instance update
coordination remains incomplete.** This implements part of the approved normal
update design under ADR-162/175. It adds no separate user preparation step.

The relevance maintenance worker can now pause new callbacks while an admitted
callback settles. Releasing the exact pause resumes the same worker. The scheduler
can pause new claims while its admitted startup, clock work, dispatch futures,
conversations and presentation owners settle. Idle paused ticks leave storage and
due times untouched. A clock jump observed during a pause retains the existing
missed-time policy for resume. Neither owner treats a timeout as settlement,
replays work, grants authority or reverses shutdown. Foreign and stale pause
handles are rejected; unresolved cleanup remains busy.

The closest full-interface experiment used normal startup/onboarding, registered
plugins, selected SQLite, HTTP, the host clock and a synthetic loopback model. A
due task remained unclaimed during an idle pause. After resume, a second pause
observed the actual running conversation as busy. That conversation completed
while the scheduler stayed paused. Resume and a normal restart preserved exactly
one completed occurrence. Existing ordinary/routed consent, revocation and
restart scenarios also passed.

Validation: 32 focused worker/schedule tests, the one complete pause scenario,
five existing scheduling/permission workflows, and 14 architecture checks passed
after correcting an existing stale module inventory for `routing/target_authority.py`.
Ruff lint/format, diff whitespace and five scoped source/test structure checks
passed. Test discovery was refreshed and validated for 19,242 tests in 1,652
modules; the exhaustive suites were not run. The existing 1,694-line
`tools/repository/test-tiers.toml` still exceeds the 1,000-line structural limit;
only its counts/hashes changed, without an exemption or additional entries.

Exact commands, timings, failed baseline observations and evidence limits are in
`/private/tmp/branespace-update-holds-evidence-20261016.md`; individual logs use
the `branespace-update-holds-` and `branespace-update-scheduler-` prefixes there.
All homes and model/tool services were disposable. This did not alter the live
development instance or publish/rebuild a release.

These pause handles cover their named background owners only. HTTP intake,
Agent Runs, channels, computer/effect ownership, mounted operations and direct
maintenance still need coordinated admission. Native package custody, compatible
selected-storage admission, replacement and restart then need one complete
disposable update rehearsal. No complete updater, package-manager update flow,
cross-platform qualification or release eligibility is claimed by this slice.

## Shared agent update admission — R&D 2026-10-16

**Status: agent/plugin admission and routing custody implemented; whole-instance
update coordination remains incomplete.** This continues the accepted normal
update amendment under ADR-162/175 without a separate user preparation step.

An update can now acquire a reversible hold over the existing agent/plugin
admission group only while both process custody and selected-storage activity
are idle. Busy probes preserve admitted nested continuations. Invalid or
unreadable activity refuses the hold without leaving intake paused. Routing
joins that group before reservation and retains custody through classification
and destination handoff. Canonical unsettled routing attempts remain busy after
a thread exits, alongside queued, running and cancelling conversation turns.
Foreign or stale handles cannot release a current hold.

Conversation and direct model/memory-aware HTTP submissions report explicitly
that an update-held request was not started. Function-tool submissions use their
existing bounded unavailable response. Same-key resubmission after release can
start once; HTTP cancellation does not retire admitted provider work.

Validation: 94 distinct focused tests passed, including normal-server ordinary
and routed conversations with a held model response, pause/resume and restart
without replay; existing plugin lifecycle, routing, tool consent, Memory HTTP
and architecture checks also passed. Ruff lint/format, diff whitespace and ten
scoped source/test structure checks passed. Discovery validated 19,259 tests in
1,652 modules, including 17 new tests; exhaustive suites were not run. The
existing 1,694-line test-tier inventory remains structural debt; only its
counts/hashes changed. Exact commands, timings, baseline failures and limits:
`/private/tmp/branespace-update-admission-evidence-20261016.md`.

This hold is not whole-instance readiness. Pending-message and channel intake
must settle their own claims before acquiring it; other effects, maintenance and
HTTP mutations still need coordination. Native package custody, compatible
selected-storage admission, replacement and restart remain to compose and
rehearse. No complete updater, cross-platform qualification or release
eligibility is claimed. All tests used disposable homes and synthetic providers;
the live development instance was untouched.

## Pending-message update hold — R&D 2026-10-16

**Status: reversible background queue intake implemented; full update coordination
and the tool/steering matrix remain incomplete.** The approved normal-update
policy now has an owner-local pause before pending-message claim persistence.
Unclaimed prompts retain their state, contents, order and user pause controls.
An admitted handoff finishes while the update waits. Startup, polling, dispatch
futures and unconfirmed durable handoffs remain busy; a lost acknowledgement or
failed executor cannot silently become idle. Paused routing receipts can settle
without claiming another prompt. Resume preserves review/uncertainty and never
replays a handoff. Shutdown waits for startup/poll custody and stays irreversible.

The actual background worker/HTTP/selected-SQLite scenario preserved a queued
prompt during the pause, executed it once after release, and retained one model
call and receipt after restart. Across focused checks, 38 distinct tests passed,
including routing uncertainty, claim and response races, unavailable readback,
existing queue/worker behavior and three architecture checks. Ruff, formatting,
diff whitespace and both affected source/test structure scopes passed. Discovery
validated 19,273 tests in 1,652 modules, including 14 new tests; exhaustive suites
were not run. The existing test-tier inventory length violation remains unchanged.

Four additional tool/steering regressions also fail with the immutable base
pending owner (`b5e3d9b9`): two queued hosted-tool scenarios reach the selected
intake's legacy-only refusal; two steering tests intercept the old callback
instead of the current transaction-scoped hook. These findings remain unresolved
and prevent a claim that the full queue/tool matrix passes. Exact commands,
baseline comparison, timings and limitations are recorded in
`/private/tmp/branespace-pending-update-evidence-20261016.md`.

HTTP queue mutations and other channel/effect/maintenance owners still require
coordinated admission before native package replacement, compatible storage
admission and restart. This slice used disposable data and synthetic providers;
it did not alter the live development instance or exercise Windows/native updates.


## Channel update hold — R&D 2026-10-16

**Status: reversible managed channel intake implemented; whole-instance normal
updates remain incomplete.** New tasks and `/new` receive a bounded refusal while
original approval, cancellation and status controls remain available. Received
messages drain before the transport is retired. The hold requires canonical idle
state, returned listener execution and settled computer custody; observing busy
custody does not shut down or quarantine it. Cancellation before replacement may
reopen only the exact route and host generation with fresh callback custody.
Failed listeners, changed routes and permanently stopped hosts are not restored.
The supervisor fences route starts, refuses startup-scan races and retains
unconfirmed partial holds without resuming successful children twice.

The disposable installed-plugin proof completes its original phone approval,
refuses another task, retires and reconnects the listener, and ignores a repeated
input without replaying the Run or computer effect. Across focused checks, 88
distinct tests passed. One existing architecture check fails because unchanged
ADR-159 is 454 lines against a strict fewer-than-450 limit, also present in base
`7c1e6ff1`. Ruff, formatting and five affected structure scopes pass. Discovery
validates 19,291 tests in 1,652 modules, including 18 new tests; exhaustive suites
were not run. Exact commands, logs and limits are recorded in
`/private/tmp/branespace-channel-update-evidence-20261016.md`.

Other HTTP/effect/maintenance owners still need coordinated admission before
native replacement, compatible selected-storage admission and restart. The four
previous tool/steering failures and the architecture length check remain open.
No release qualification, live development-home mutation or native Windows test
was performed. Debugging the owner's renewed semantic-space timeout takes
priority before the next update-composition slice.


## HTTP update intake — R&D 2026-10-16

**Status: personal HTTP admission implemented; whole-instance normal updates
remain incomplete.** New commands and OAuth callbacks are refused before body
parsing during the reversible hold. Existing authenticated approval, cancellation,
browser renewal and presenter controls remain available. Finite requests retain
custody across caller cancellation until response middleware and runtime-rollover
finalization finish. The coordinator can atomically seal intake only between
finite requests. Passive streams keep their ordinary drain and disclosure checks;
they do not indefinitely prevent update preparation. Shutdown stays irreversible.

A real response-finalizer regression exposed premature idle in the initial
route-only implementation and passes after moving custody around response
handling. The disposable selected-SQLite queue proof refuses a new prompt without
durable changes, executes it once after deliberate resume, and retains that result
after restart. The scheduled model/tool/model proof completes existing consent
while another schedule command is refused. Across focused checks, 34 distinct
product tests and 30 architecture tests passed. Two pre-existing architecture
checks also fail on base `8f3bde60`: restart-route command-policy imports and eight
missing entries in the mutating-route inventory. These remain open.

Ruff, formatting, diff whitespace and seven affected source/test structure scopes
pass. Discovery validates 19,302 tests in 1,652 modules, including 11 added tests;
exhaustive suites were not run. The existing test-tier inventory length violation
remains unchanged. Exact commands, the corrected test-path invocation, failure
evidence and limitations are in
`/private/tmp/branespace-http-update-evidence-20261016.md`.

HTTP settlement is not proof that Runs, external effects, plugin operations or
storage have settled. Other HTTP app variants and background workers still need
coordination before native replacement, compatible storage admission and restart.
No live development-home mutation, native Windows test, release qualification or
public release occurred. The Semantic Space correction is separately committed
in the development checkout; its owner's post-restart observation is pending.


## Memory update preparation and continuation controls — R&D 2026-10-16

**Status: Memory wake-owner hold implemented; coordinated normal updates remain
incomplete.** An idle worker verifies a fresh bounded read-only durable Job
snapshot before retaining a reversible hold. Live or unconfirmed rebuilds prevent
readiness; an empty process queue alone is insufficient. Busy work continues.
Notifications from already admitted commands buffer during the probe/hold and
prevent sealing, then run normally after release. Probe cancellation waits for
the storage read before restoring intake. The coordinator must fence command
sources before sealing this lane; shutdown remains irreversible.

The disposable selected-SQLite workflow completes its original Memory rebuild
and terminal history before the hold succeeds, without repeating provider phases.
Race checks cover new notices, repeated probe cancellation, unavailable/corrupt
reads, shutdown during a probe, failed workers and invalid handles. Memory
cancellation, routing cancellation and existing response-filter consent remain
available through the HTTP hold with their original authorization checks.

Focused verification passed 39 distinct product tests and 20 architecture tests.
One incomplete route-test fixture was corrected and its two tests passed on
rerun; the two previously recorded HTTP architecture failures remain unresolved.
Ruff, formatting, diff whitespace and six affected structure scopes passed.
Discovery validates 19,308 tests in 1,652 modules, including six new tests. The
existing inventory length violation is unchanged. Exact commands, timings,
failure explanation and limits are in
`/private/tmp/branespace-memory-update-evidence-20261016.md`.

Whole-instance coordination must still account for the remaining runtime/effect
owners and HTTP variants, then compose native package custody, compatible storage
admission and restart. Native Oracle/PostgreSQL, native Windows/package updates
and exhaustive qualification were not exercised in this slice. All work used
disposable data; the live development instance and public environments were
untouched. The owner's Semantic Space post-restart observation remains pending.


## Conversation consumer update hold — R&D 2026-10-18

The personal conversation worker now exposes the same reversible
`pause_for_update` / `update_pause_settled` / `resume_after_update` pattern as the
other runtime owners. A hold stops new database claims; issued claims and their
turns continue through ordinary execution and terminal settlement. Fresh wake
notifications cannot bypass it. Shutdown, a failed consumer and cancellation
make the worker unavailable to an update probe. Handles belong to one live
worker and its owning event loop.

A disposable SQLite scenario starts a turn, pauses intake during its model call,
lets that turn complete, then queues another turn. The queued turn stays intact
through repeated wake notifications and executes once after deliberate release.
Both outputs remain available through a reopened service. The initial scenario
failed because the worker had no update-hold interface; evidence is retained at
`/private/tmp/brane-worker-update-before-20261018.log`.

Challenge review identified and reproduced two races in the first implementation:
consumers awakened by a release could cross an immediately acquired replacement
hold, and shutdown could admit a hold while its pending-input owner was closing.
The consumer now checks the current hold immediately before issuing a database
claim, and shutdown closes update admission before awaiting pending-input cleanup.
The failed reproductions are retained in
`/private/tmp/brane-worker-update-repause-before-20261018.log` and
`/private/tmp/brane-worker-update-shutdown-before-20261018.log`.

Focused verification on the final source:

```sh
PYTHONPATH=. /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -q \
  tests.integration.agents.session_workers.test_worker_lifecycle \
  tests.unit.app.services.agent_sessions.test_retained_sequential_dispatch
# 17 passed, 11.222 seconds.

PYTHONPATH=. /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -q \
  tests.architecture.repository.test_import_and_core_boundaries
# 44 passed, 32.317 seconds.
```

Results are retained in `/private/tmp/brane-worker-update-verified-20261018.log`
and `/private/tmp/brane-worker-update-boundaries-20261018.log`. The lifecycle
checks include issued database claims, duplicate/stale/foreign handles, wrong
thread access, shutdown during a hold, failed/cancelled consumers, and ordinary
worker wake, publication and cancellation behavior. Six unchanged result-evidence
helpers moved into a neighboring module to keep the worker below 1,000 lines;
their ASTs were compared with the prior source. Ruff, formatting, both affected
directory structure checks and `git diff --check` pass.

This handle proves settlement of one worker's claims and turns only. The
coordinator must still combine HTTP, pending-input, scheduling, channel,
relevance, Memory, computer/effect and durable-activity custody before stopping
Core for native record preparation or application replacement. Automatic idle
schema preparation and the complete ordinary update journey remain unfinished.
No release qualification, package repinning, live development-home change or
public deployment was performed.


## Relevance query update hold — R&D 2026-10-18

The relevance query service now exposes a reversible update hold. It refuses
new operation reservations while retaining existing operations, startup
reconciliation and local receipt recovery. Release requires the exact live
owner handle; duplicate, stale, foreign, stopped and failed-owner probes cannot
establish readiness. Receipt recovery continues during the hold and does not
replay a provider invocation.

A receipt recorded after a caller timeout does not prove the provider thread
has returned. The service therefore observes both query and readiness invocation
lanes as well as the reserved-operation roster, reconciliation and active receipt
callbacks. It revalidates the hold after observing those lanes. An empty pending
receipt count alone is insufficient. This implements the accepted update
boundary and introduces no new permission, provider selection or retry rule.

The disposable selected-SQLite composition exercised real invocation-lane threads
whose callers timed out, followed by receipt settlement, a rejected fresh
reservation, provider return and deliberate release. The same scenario covers
query and readiness lanes. Focused owner tests additionally cover receipt retry,
startup reconciliation, active callbacks after roster removal, and concurrent
release during a readiness probe. The initial missing-interface failure remains
in `/private/tmp/brane-relevance-update-before-20261018.log`.

Focused verification:

```sh
PYTHONPATH=. /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -q \
  tests.integration.relevance.runtime.test_server_composition.RelevanceQueryUpdateTests \
  tests.integration.substrate.operational_failures.test_query_recovery_owner
# 18 passed, 2.091 seconds.

PYTHONPATH=. /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -q \
  tests.integration.substrate.operational_failures.test_query_settlement \
  tests.integration.substrate.operational_failures.test_query_reporting_recovery \
  tests.integration.substrate.operational_failures.test_relevance_settlement
# 60 passed, 44.499 seconds.

PYTHONPATH=. /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -q \
  tests.architecture.repository.test_import_and_core_boundaries
# 44 passed, 33.733 seconds.
```

The first settlement run found two outdated SQLite-specific diagnostic
assertions. Both fail identically with the four changed production modules loaded
from unchanged commit `c3c73a0d2301fe58d064406b7f56228c54ad2848`; evidence is in
`/private/tmp/brane-relevance-update-baseline-settlement-20261018.log`. The fixtures
now inject and assert the existing selected-storage error family. Their receipt
preservation, transaction rollback, no-replay, availability and privacy assertions
remain. Production diagnostic behavior is unchanged.

Final logs are `/private/tmp/brane-relevance-update-verified-20261018.log`,
`/private/tmp/brane-relevance-update-settlement-fixed-20261018.log` and
`/private/tmp/brane-relevance-update-boundaries-20261018.log`. Ruff, formatting,
the four affected source/test directory structure checks and `git diff --check`
pass. No native remote-database qualification or full update rehearsal was run.

This hold covers relevance query admission, receipt recovery and provider
invocation lifetime. The whole-instance coordinator must still combine it with
the existing indexing-maintenance and other runtime-owner holds, seal intake,
stop Core and obtain exclusive selected-storage maintenance custody. Automatic
record-schema preparation and complete package replacement remain unfinished.
No live development instance, release artifact, package pin or public environment
was changed.


## Managed queue update hold — R&D 2026-10-18

The local managed-queue dispatcher now supports the reversible update-hold
interface. A hold fences new claims without changing the remote queue control
revision or revoking the user's existing Resume arm. Issued claims include
head inspection, preparation, promotion, Engine completion and claim cleanup;
readiness remains false until that work settles. Explicit release permits new
claims only under the still-valid arm. Sign-out during a hold cannot be undone
by releasing it.

Event and capacity waits both recheck the current hold before issuing a claim,
including immediate release/re-pause races. Handles belong to one live owner
and event loop. Shutdown wakes paused workers and drains issued work. A failed
or cancelled worker cannot prove update readiness: its native thread may still
be running after the asyncio task disappears from the roster. Updates do not
cancel that work or replay an uncertain operation.

The real local HTTP workflow used a disposable selected-SQLite origin, local TLS
managed service, protocol login issuer and registered Engine with a deterministic
model. Resume during a hold kept the input pending, preserved the live arm and
created no operation custody or model call. Release ran the input once and left
settled origin custody with canonical execution owned by the managed service.
The original scenario reproduced the missing interface in
`/private/tmp/brane-managed-queue-update-before-sources-20261018.log`. The shared
Engine fixture now accepts the existing explicit `BRANESPACE_TEST_ENGINE_ROOT`
setting instead of requiring a sibling checkout. Its default is unchanged.

Focused verification:

```sh
BRANESPACE_TEST_ENGINE_ROOT=/private/tmp/branespace-unified-plugin-storage-20261017 \
PYTHONPATH=. /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -q \
  tests.integration.agents.pending_inputs.test_managed_queue_execution.SQLiteManagedQueueExecutionTests.test_local_http_queue_uses_selected_origin_and_requires_resume_after_login
# 1 passed, 18.288 seconds; local TLS fixture requires loopback listener access.

PYTHONPATH=. /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -q \
  tests.integration.agents.pending_inputs.test_managed_queue_owner
# 17 passed, 2.184 seconds.

PYTHONPATH=. /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -q \
  tests.architecture.repository.test_import_and_core_boundaries
# 44 passed, 32.820 seconds.
```

Final logs are `/private/tmp/brane-managed-queue-update-after-20261018.log`,
`/private/tmp/brane-managed-queue-update-owner-final-20261018.log` and
`/private/tmp/brane-managed-queue-update-boundaries-20261018.log`. Ruff, formatting,
three affected directory structure checks and `git diff --check` pass. The
controlled owner cases cover native completion during a hold, retained pending
work, capacity and immediate re-pause races, stale/foreign/cross-loop handles,
shutdown, cancelled native work and revocation during a hold.

This is a component hold, not the complete normal-update coordinator. The
coordinator must still fence HTTP intake and retain other managed-client sends,
login/session work and all other runtime owners before stopping Core and
acquiring selected-storage maintenance custody. Native remote-database update
rehearsals, package replacement and release qualification were not run. The
live development instance, public services and release pins were untouched.


## Composed managed-client update custody — R&D 2026-10-18

`LocalManagedServices` now combines queue, direct-send, human-session, context-join
and context-endpoint holds. New sends and sign-in ceremonies are fenced; admitted
work can complete. Live authenticated leases and nonterminal ceremonies prevent
readiness. Context reads, leave operations, identity checks, login operations and
sends retain their native-call custody after an HTTP observer is cancelled. Native
calls are awaited during ordinary owner closure; cancellation is not evidence that
a thread stopped. These are application lifecycle controls, not new permissions.

A shared helper serves the four concrete managed-client owners. The composed hold
retains partial acquisition and release progress. A failed child acquisition yields
a non-ready handle that the coordinator can release when postponing. Release stops
readiness before releasing any child; a failed release keeps the remaining exact
handles, and retry does not release successful children twice. The first version's
partial-release readiness defect was reproduced in
`/private/tmp/brane-managed-clients-partial-release-before-20261018.log` and corrected.
Review also reproduced and corrected a post-close session-state regression;
closed sessions continue to report signed out. Its failure evidence is in
`/private/tmp/brane-managed-client-closed-session-before-20261018.log`.

Verification:

```sh
PYTHONPATH=. /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -q \
  tests.integration.governance.managed_service.test_local_conversations \
  tests.integration.governance.managed_access.test_context_http.ManagedUpdateOwnerTests \
  tests.integration.agents.pending_inputs.test_managed_queue_owner.ManagedQueueOwnerTests \
  tests.integration.agents.pending_inputs.test_managed_queue_owner.ManagedClientUpdateCompositionTests
# 44 passed, 2.447 seconds.

BRANESPACE_TEST_ENGINE_ROOT=/private/tmp/branespace-unified-plugin-storage-20261017 \
PYTHONPATH=. /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -q \
  tests.integration.agents.pending_inputs.test_managed_queue_execution.SQLiteManagedQueueExecutionTests.test_local_http_queue_uses_selected_origin_and_requires_resume_after_login \
  tests.integration.agents.pending_inputs.test_managed_queue_owner.ManagedContextUpdateWorkflowTests
# 2 passed, 24.214 seconds; disposable local TLS listeners.

PYTHONPATH=. /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -q \
  tests.architecture.repository.test_import_and_core_boundaries
# 44 passed, 32.382 seconds during implementation.
```

The TLS scenarios use disposable selected-SQLite homes and a protocol issuer.
The composed hold keeps a resumed queued input pending without a model call;
release completes it once. An already admitted context join reaches ready while
the update waits, then publishes one context through the selected adapter on
explicit completion. Repeated completion returns the same result. The independent
Better Auth application and native remote-database updates are not qualified by
these scenarios.

Logs are `/private/tmp/brane-managed-clients-update-final-20261018.log`,
`/private/tmp/brane-managed-clients-update-native-final-20261018.log` and
`/private/tmp/brane-managed-clients-update-boundaries-20261018.log`. Ruff, formatting,
five affected directory structure checks and `git diff --check` pass. The final
focused checks also cover cancelled context reads, interrupted native identity
preparation, native cleanup on close, live leases, stale/cross-loop handles,
retained sends after browser cancellation and partial hold failures.

The full server update coordinator still must combine this owner with HTTP,
conversation, scheduling, channel, Memory, relevance, plugin-lifecycle and effect
owners, then stop Core and obtain exclusive selected-storage maintenance custody.
Automatic schema preparation, package replacement and release qualification remain
unfinished. No live home, public environment or release pin was changed.

## Composed server update preparation — R&D 2026-10-18

The personal server now composes the existing HTTP, pending-input, conversation
worker, scheduler, channel, managed-client, relevance-query, relevance-maintenance,
Memory and plugin-lifecycle holds into one loop-owned preparation owner. Computer
execution custody is checked before and after sealing. This implements the
preparation boundary already accepted by ADR-162/175; it creates no update
permission or public HTTP command.

The caller receives an opaque handle before asynchronous preparation begins.
Partial acquisition never establishes readiness. Preparation allows a one-second
settlement window for already issued finite work, including an idle worker's
outstanding database poll; longer activity postpones the attempt. This window is
not a cancellation deadline for a native database call. The fresh selected-storage
activity read and Memory discovery remain owned until they actually return.
Repeated caller cancellation waits for them, records any returned child hold, and
then restores intake. A failed release retains the remaining handles and leaves
readiness false; retry does not release successful children twice.

HTTP continuations remain available during preparation. Final sealing closes them
only after the owners settle. An intervening continuation, Memory notice or
computer execution prevents readiness. Postponement releases holds in reverse
order, with HTTP last. Ordinary server shutdown invalidates preparation first and
awaits any issued preparation probe before tearing down runtime custody; it never
resumes intake.

The first assembled-server reproduction established the missing composition
(`/private/tmp/brane-server-update-before-20261018.log`). Its first implementation
also reproduced the idle-worker poll race
(`/private/tmp/brane-server-update-idle-diagnostic-20261018.log`), which motivated
the bounded settlement window. The disposable HTTP rehearsal now creates a real
conversation through the bundled source contracts and the selected SQLite store.
While its command is held at a controlled test boundary, preparation refuses a
new command, postpones, and restores inspection. The original command then commits;
repeating its idempotency key returns the same conversation. A fresh preparation
succeeds afterward. The idle scenario also exercises ordinary shutdown while the
composed hold remains sealed.

Verification:

```sh
PYTHONPATH=. /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -q \
  tests.unit.app.server.test_update_preparation \
  tests.integration.onboarding.test_server_update_preparation \
  tests.system.computer.executions.test_server_lifespan_shutdown.ServerLifespanFailClosedShutdownTests
# 30 passed, 5.940 seconds.

PYTHONPATH=. /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -q \
  tests.unit.app.server.test_http_shutdown_diagnostics.HttpUpdateAdmissionTests \
  tests.unit.app.server.test_http_shutdown_diagnostics.HttpUpdateRouteBindingTests
# 9 passed, 0.143 seconds.

PYTHONPATH=. /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -q \
  tests.architecture.repository.test_import_and_core_boundaries
# 44 passed, 32.647 seconds.
```

Logs are `/private/tmp/brane-server-update-focused-final-20261018.log`,
`/private/tmp/brane-server-update-http-20261018.log` and
`/private/tmp/brane-server-update-boundaries-20261018.log`. The challenge pass
covers late continuations/effect custody, native-probe cancellation, partial
release, foreign/stale handles, concurrent preparation and cancelled lifespan
shutdown. Ruff, formatting, the three changed source/test directory structure
checks and `git diff --check` pass. New test modules have explicit tier assignments;
global test-inventory digest reconciliation remains separate and was not run.

A prepared server is not permission to replace files or perform DDL. The native
update operation must still invoke this owner on the server event loop, bind it
to the exact inspected update, complete ordinary request drain and shutdown, and
obtain exclusive application/selected-storage custody before replacement and
compatible maintenance. Package-manager coordination, automatic record-schema
activation, native provider rehearsals and release qualification remain unfinished.
This checkpoint changes no live home, public environment or release pin.

## Native update preparation exchange — R&D 2026-10-18

The installed runtime's existing OS-user-protected control channel now carries
closed update inspection, preparation and cancellation frames. The supervisor
forwards them through its inherited Core control socket; Core dispatches them to
the server's owning event loop. Existing status, pairing, origin-rebind and
shutdown operations keep their existing authority. This adds no browser route,
new permission, package write or selected-database maintenance operation.

Every attempt is bound to a Core generation UUID, update UUID and exact
installation-owner selection digest. The digest correlates the reviewed selection;
it is not evidence that release bytes, compatibility or installer ownership have
been verified. Those checks still precede this exchange in the normal update
operation. Inspection without an attempt is read-only and reveals the current
generation and active preparation, if any. A stale generation, changed selection,
unknown attempt or malformed frame never creates or releases a hold.

Preparation returns promptly while a retained task owns the reversible server
hold. Repeating an attempt inspects its state rather than acquiring again. Lost
acknowledgements and native observation timeouts do not cancel the accepted work.
Cancellation reports `cancelling` until issued probes actually settle, then releases
the exact hold. Cancelling before the retained driver starts also releases the
already acquired hold; the driver is not discarded with `Task.cancel()`. Partial
release failure remains inspectable and can be retried with the exact cancellation
request. Shutdown owns pending native drivers before lower runtime teardown.

Terminal attempt receipts remain in memory for that process generation, capped at
32 without eviction into replay. Exhaustion admits no new preparation. A new Core
generation rejects all prior-generation requests. These are transient operational
receipts, not durable installation intent or application-domain records. A future
installer cannot use an old `ready` response as replacement authority after Core
restarts or loses native control. Readiness inspection rechecks the retained
server/effect owners. An interrupted internal control stream is detached before
close and cannot be reused as a subsequent response, even if close itself fails.

The disposable two-hop rehearsal runs the actual public control handler, Core
control handler and assembled personal server event loop with protected Unix
sockets. Its child-process liveness is a test double; it does not launch a packaged
supervisor/child pair. It discards the preparation acknowledgement, reads back the
same ready attempt, confirms HTTP is fenced, refuses a changed cancellation
selection, and restores HTTP through the exact cancellation. Repeating the old
preparation returns `cancelled` and does not reacquire the hold. Separate checks
cover late acceptance after a timed-out observer, pre-start and in-flight
cancellation, receipt capacity, stale generations, partial releases, late effect
custody and interrupted internal streams.

The implementation challenge pass reproduced two protocol/cleanup defects and
corrected them: cancellation results must not assert `ready`, and a failed socket
close must not leave its interrupted stream reusable. Failure logs are
`/private/tmp/brane-native-update-cancel-response-before-20261018.log` and
`/private/tmp/brane-native-update-close-before-20261018.log`.

Verification:

```sh
PYTHONPATH=. /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -q \
  tests.unit.app.server.test_native_update_control \
  tests.unit.app.server.test_update_preparation \
  tests.integration.onboarding.test_server_update_preparation \
  tests.unit.app.runtime.test_web_shell_control \
  tests.unit.app.runtime.test_web_shell_supervisor \
  tests.system.computer.executions.test_server_lifespan_shutdown.ServerLifespanFailClosedShutdownTests
# 100 collected: 88 passed, 12 native Windows checks skipped; 8.791 seconds.

PYTHONPATH=. /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -q \
  tests.architecture.repository.test_import_and_core_boundaries
# 44 passed, 32.630 seconds.
```

The final equivalent `contextlib.suppress` cleanup style also passed the five
native protocol validation/stream tests. Logs are
`/private/tmp/brane-native-update-final-20261018.log`,
`/private/tmp/brane-native-update-boundaries-20261018.log` and
`/private/tmp/brane-native-update-validation-final-20261018.log`. Ruff, formatting,
changed-directory structure checks and `git diff --check` pass. The new module has
an explicit unit-tier assignment; the global inventory digest was not regenerated.

The next handoff must bind settled shutdown to this exact preparation and preserve
an installation-owner intent across replacement and restart. This exchange alone
does not obtain exclusive application/storage custody, stop the installed service,
replace files, perform compatible storage admission, update registrations or
restart instances. Native Windows transport, packaged process rehearsal, automatic
record-schema activation, full package-manager updates and release qualification
remain unfinished. The live development home and public environments were not
changed.


## Supervisor settlement custody checkpoint — 2026-10-18

R&D only. While preparing the exact native update shutdown handoff, a disposable
subprocess reproduction found that failed child cleanup released the installed
runtime lock while the child was still alive. The same cleanup path also released
selected-storage custody and marked the supervisor closed, preventing a retry.

The supervisor now retains its children, runtime lock, storage runtime gate and
materialized application until native child exit is observed. Cleanup can be
retried against the same retained handles. The shared shutdown helper independently
checks actual exit before reporting settlement; a helper return is insufficient.
Consumed liveness descriptors and control channels are detached before closing, so
a later retry cannot close an unrelated descriptor that reused the old number.
Output tails are joined only after process exit. The existing successful-shutdown
test fixture now models observable child exit instead of only returning success.

The focused challenge covers failed settlement, falsely successful cleanup,
descriptor reuse and a second cleanup attempt. New tests use an owned disposable
POSIX subprocess plus real installed-runtime and selected-storage locks. While the
child remains alive, another runtime cannot acquire the home lock and storage
maintenance cannot acquire exclusive custody. After the owned child exits, an
explicit retry releases both gates and repeated successful cleanup is idempotent.

```sh
PYTHONPATH=. /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -q \
  tests.unit.app.server.test_supervisor_settlement \
  tests.unit.app.runtime.test_web_shell_supervisor \
  tests.unit.app.runtime.test_web_shell_supervisor_restart_safety
# 39 passed; 0.446 seconds.
```

The baseline failed two cases; its log is
`/private/tmp/brane-supervisor-custody-before-20261018.log`. The final focused log is
`/private/tmp/brane-supervisor-custody-real-locks-final-20261018.log`. An intermediate
sandboxed run could not bind the localhost sockets required by two existing tests;
the final run used the approved disposable-test execution context. Ruff, formatting,
three affected-directory structure checks and `git diff --check` pass. The new
module has an explicit unit-tier assignment; no global test inventory or release
evidence was regenerated.

This correction preserves retryable custody while the supervisor process remains
alive. It does not make forced termination update readiness, survive supervisor
process death, retain shared application custody through descendants, or implement
the exact prepared shutdown/installer-intent/replacement/restart workflow. Those
normal-update requirements remain open. Native Windows settlement is unverified.
The development instance, main checkout and public environments were not changed.


## Exact prepared Core shutdown checkpoint — 2026-10-18

R&D only. The protected native update protocol now includes `stop_update`, bound
to the retained preparation's generation, update ID and selection digest. Core
rechecks the same sealed hold before requesting its existing graceful HTTP and
lifespan shutdown. A definite latch refusal leaves preparation reversible. Once
shutdown dispatch may have succeeded, cancellation and direct hold release cannot
reopen intake; a missing response or malformed callback result remains uncertain.
The shutdown latch cannot be upgraded into an operator or plugin restart.

Only completion of Core's existing planned graceful shutdown returns the dedicated
update exit status. The supervisor retains the exact Core/Shell process handles
before dispatch, serializes this transition with restart, and suppresses automatic
replacement of that generation. After observing the expected Core exit, it requests
Shell exit through its retained parent-liveness pipe. Both observed child exits are
required for `stopped`; acknowledgement alone, ordinary exit, crash, restart status
or Shell cleanup failure are insufficient. Repeated exact inspection reconciles a
lost reply without issuing shutdown again. A fresh exact `ready` result after a
definite refusal is the only path that releases the tentative supervisor attempt.
Ordinary child-settlement helpers now live alongside process ownership in
`web_shell/processes.py`; their forceful ordinary-cleanup behavior is not used to
establish update settlement.

The supervisor remains alive holding its runtime lock, selected-storage gate,
listeners and application materialization after child settlement. This is an
inspectable handoff, not permission to replace files. The installation owner's
protected pending record and exclusive application/storage custody must still be
connected before releasing that supervisor and entering replacement/maintenance.

The disposable integration rehearsal starts the actual assembled Core subprocess
against a fresh selected SQLite home, uses the production native control handlers
and supervisor wait loop, discards the outer stop acknowledgement, and observes
Core's clean update exit. A small owned subprocess models the Shell's parent-EOF
exit; this is not a packaged Shell rehearsal. Both real runtime and storage locks
remain held after child exit, wrong-generation/cancellation requests cannot clear
the handoff, and the supervisor does not restart the pair. Separate owned-process
checks cover a lost Core acknowledgement, other exit statuses and Shell failure.
A concurrent restart test verifies it cannot replace the retained children while
shutdown dispatch is underway. The challenge pass also verifies that an unknown
latch return cannot be treated as a definite refusal and reopen intake.

```sh
PYTHONPATH=. /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -q \
  tests.unit.app.server.test_native_update_control \
  tests.unit.app.server.test_update_preparation \
  tests.unit.app.server.test_web_shell_core_child \
  tests.unit.app.server.test_supervisor_settlement \
  tests.unit.app.runtime.test_web_shell_supervisor \
  tests.unit.app.runtime.test_web_shell_supervisor_restart_safety \
  tests.integration.onboarding.test_server_update_preparation \
  tests.unit.app.runtime.test_web_shell_control \
  tests.system.computer.executions.test_server_lifespan_shutdown.ServerLifespanFailClosedShutdownTests
# 140 collected: 128 passed, 12 native Windows checks skipped; 18.357 seconds.

PYTHONPATH=. /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -q \
  tests.architecture.repository.test_import_and_core_boundaries
# 44 passed; 32.418 seconds.
```

The standalone real-Core rehearsal passed in 4.508 seconds. Logs are
`/private/tmp/brane-update-stop-core-rehearsal-20261018.log`,
`/private/tmp/brane-update-stop-final-20261018.log` and
`/private/tmp/brane-update-stop-boundaries-final-20261018.log`. The first architecture
attempt lacked permission to create its disposable source fixtures; the approved
rerun above passed. Ruff, formatting, five affected-directory structure checks and
`git diff --check` pass. No final release artifacts, compatibility locks or global
test-inventory digests were generated.

This handoff is process-local and does not survive supervisor death. Durable
installer intent, descendant-retained shared application custody, file replacement,
compatible selected-database maintenance, registration reconciliation, restart and
complete package-manager updates remain unfinished. Native Windows shutdown,
remote-provider update rehearsal, automatic record-schema activation and release
qualification remain open. Main, the live development home and public deployments
were not changed.


## macOS native application entry checkpoint — 2026-10-18

R&D only. Inspection before implementing persistent application custody found
that both the AppKit controller and packaged login startup executed bundled Python
directly. A compiled native Swift probe opened an inheritable synthetic descriptor
and launched Python through Foundation `Process`. The child did not inherit that
same file descriptor. Retaining a lease only in the GUI would therefore not retain
it in a child after GUI death. Probe source and the observed result are under
`/private/tmp/brane-native-inheritance-20261018`; this is not a release artifact.

The AppKit controller now sends its existing fixed desktop command through the
application's `Contents/MacOS/BranespaceCLI`. Packaged launchd definitions use that
same native entry before bundled Python. AppKit's isolated environment, exact
argument values and output handling are unchanged. The compiled CLI continues to
preserve arguments, standard input/output, working directory and process exit.
Explicit source/venv service fixtures retain their existing path; that path is not
an application distribution with native custody.

Packaged publication and explicit startup verify the selected application layout,
current-user/root custody, regular native executable backing, permissions and
Mach-O header. A missing, indirect, writable, non-executable or script replacement
cannot fall back to the interpreter. This is input admission, not code-signing or
release-integrity evidence. Definition inspection and removal remain possible
when application files are missing. An uppercase `.APP` suffix cannot bypass native
entry selection. The existing read-only application-input consumer invariant now
includes launchd; private service-file ownership remains separate.

```sh
PYTHONPATH=. /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -q \
  tests.unit.app.desktop.test_selection \
  tests.unit.app.desktop.test_management \
  tests.unit.app.desktop.test_app_update \
  tests.unit.app.desktop.test_application \
  tests.unit.release.web_shell_distribution.test_desktop_app \
  tests.architecture.application.test_desktop_service_boundary
# 78 passed; 1.825 seconds.
```

The checks include execution of the compiled native CLI with the generated login
arguments and a disposable bundled-runtime stand-in. The changed AppKit source
also compiled to a disposable output without being launched or signed. Logs are
`/private/tmp/brane-macos-native-entry-verified-20261018.log` and
`/private/tmp/brane-macos-native-ui-build-20261018.log`. Ruff, formatting, affected
structure checks and `git diff --check` pass. The native-input consumer invariant
and a fixture's explicit selection replacement were corrected after focused
failures; no production refusal was weakened.

This establishes the native entry path; it does not yet acquire an application
lease, publish installer intent or authorize replacement. Native entry must acquire
its own lease, and controlled Core/Shell/worker creation must explicitly retain it:
Foundation closes unrelated descriptors, and the Python process owners currently
use explicit descriptor/handle allowlists. Persistent update state, native package
hook integration, compatible selected-storage admission and automatic restart
remain unfinished. No live launchd registration, application installation, main
checkout, development instance or public environment was changed.

### Native macOS application leases — 2026-10-18

R&D only. The native GUI and command entry now retain shared advisory custody of
an actual mapped executable before starting replaceable Python code. A disposable
native probe confirmed that macOS exposes the mapped image's vnode identity and
permits a shared `flock` on its read-only descriptor. The native helper compares
that identity with the opened file and rechecks its current pathname after
acquisition. A launcher paused before acquisition cannot adopt a newly replaced
inode, even after the replacement's pending hold has cleared. Regular executable
files must have one link, current-user or root ownership, and no privileged or
group/world-writable mode.

Each entry owns its own native image lease. The command exports the exact
FD/device/inode tuple through `exec`; the GUI retains its own descriptor but
relies on each Foundation-spawned command to acquire separate native custody.
Controlled Core/Shell, Agent worker, computer-provider worker and managed HTTPS
worker launches add the validated lease to their existing explicit FD and
environment allowlists. They do not inherit the rest of the parent environment.
A source/venv launch without a native lease retains its existing behavior; it
provides no installed-application exclusion. A malformed or lost inherited lease
fails before spawning. Agent worker classification retains that definite
pre-spawn failure instead of attributing it to an attempted child launch.

Runtime entry also checks a sibling operational hold named
`.<application-name>.branespace-update-pending` before and after shared acquisition.
Any existing object at that name blocks startup; runtime never parses, clears or
repairs it. This keeps the hold outside the replaced app and requires no writable
sidecar just to run an app from a read-only image. The bounded filename must fit
the filesystem's component limit. The owning installer must acquire exclusive
custody of **both** native entry images, persist its exact protected intent before
replacing either, retain the hold across every hook gap, and verify completion
before clearing it. Those installer operations are still absent. The runtime
check alone is not a durable update coordinator or a completed package guard.

The focused native checks use real compiled launchers and disposable app bundles:

- independent readers each prevent exclusive acquisition until their actual exit;
- a real controlled child retains the lease after intentional parent loss, until
  that child itself exits; killing a parent is never asserted to settle effects;
- file, directory, dangling-symlink and FIFO pending markers all block before the
  stand-in Python runtime and remain untouched;
- an exclusive installer fixture blocks entry before replaceable code, while a
  constructor-paused old native image refuses an already replaced executable;
- explicit child environments cannot forge the parent FD identity, and malformed
  or changed identities fail instead of reopening a replacement by path;
- an actual Agent worker receives the native descriptor through its clean
  environment and completes its normal bootstrap without ambient canary settings.

Verification commands and outcomes:

```text
PYTHONPATH=. <venv>/bin/python -B -m unittest -q
  tests.unit.release.web_shell_distribution.test_desktop_app
  tests.unit.app.desktop.test_selection
  tests.unit.app.desktop.test_management
  tests.unit.app.desktop.test_tls
  tests.unit.app.runtime.test_web_shell_protocol
  tests.unit.app.server.test_supervisor_settlement
  tests.unit.app.server.test_web_shell_core_child
  tests.integration.substrate.runtime.test_runtime_environment
  tests.integration.governance.managed_access.test_issuer_deadline
  tests.integration.onboarding.test_server_update_preparation.NativeUpdateShutdownTests
106 collected: 103 passed, 3 native Windows checks skipped; 22.795 seconds.
Log: /private/tmp/brane-native-lease-focused-20261018.log

PYTHONPATH=. <venv>/bin/python -B -m unittest -q
  tests.architecture.application.test_service_and_cli_layout_boundaries
  tests.architecture.application.test_app_service_package_layout
  tests.architecture.application.test_desktop_service_boundary
  tests.architecture.plugins.test_runtime_activation_boundaries
48 collected: 46 passed, 2 pre-existing failures; 25.680 seconds.
Log: /private/tmp/brane-native-lease-boundaries-20261018.log
```

The two architecture failures concern the older subprocess-owner inventory and
an existing Agent-worker diagnostic service import. A read-only comparison using
`HEAD` contents for every changed tracked Core source found the same 35 inventory
offenders (normalizing shifted line numbers) and confirmed the diagnostic import
already exists at `HEAD`. No allowlist was relaxed. The comparison is retained in
`/private/tmp/brane-native-lease-boundary-baseline-20261018.log`; these failures
remain qualification prerequisites, not passing evidence.

The native C helper and GUI also compiled successfully with Clang's
`-Wall -Wextra -Werror` and Swift 5/AppKit. Ruff check, format check, diff check,
and scoped structure checks passed for `app/runtime`, native build helpers,
distribution tools and the distribution test directory. All files and processes
used for native rehearsal were disposable; no installed app or dev home changed.

Remaining obligations include native installer intent construction, protected
registration inventory and verified completion; a native handoff that can retain
private runtime/storage gates while the old Python coordinator and GUI exit;
applicable native database-helper descendant custody; Linux/Windows entrypoints;
manager hooks, compatible storage admission and automatic restart. No package was
updated, signed, notarized, repinned or qualified. Advisory leases coordinate
cooperating native entries and installers; they are not code authentication or
containment against arbitrary same-user or administrator file mutation.


## Native update custody handoff checkpoint — 2026-10-18

R&D only. This implements the macOS same-user handoff within the accepted normal
update design. The installed supervisor stages a private, byte-checked copy of
its currently leased native CLI before exposing the session. Only the existing
exact Core update exit and actual Shell exit make the handoff eligible. On its
main thread, the supervisor duplicates its already-owned runtime/storage gates
and control/Core/Shell listeners, then replaces itself with that private native
image. Successful `exec` closes the old application lease; failure retains the
original gates and records one content-free failure without automatic retries.
A failed control-thread start removes its staged native image. Source/venv sessions without a native application lease keep their existing path.

The native holder validates its mapped private image, exact named gate inodes,
private configuration directory, local listening sockets, and same-user control
peers. It preserves the same process and open-file descriptions, including the
shared storage gate: it receives no schema-maintenance authority. Its existing
update protocol admits bounded canonical JSON inspection and idempotent queries
for the held generation/update/selection tuple. Malformed requests, other tuples
and cancellation cannot release custody. It has no operation to install files,
clear pending state, start replacement Python or admit a new storage artifact.
Unrelated inherited descriptors are closed using the actual native FD table,
including descriptors above a subsequently lowered soft file limit; standard IO
and the six admitted custody descriptors remain.

The disposable test uses the actual Core application with a minimal Shell EOF
fixture. Core settles normally, the fixture exits, the old application image
becomes exclusively lockable, and the original supervisor PID remains alive as
the native holder. Both instance gates still exclude competitors, both loopback
ports remain bound, and inspection works across the handoff. This is focused
process/lock evidence, not a packaged-Shell or complete installer rehearsal.
Terminating the owned holder in test cleanup is not update completion evidence.

An empirical macOS check found that `SO_ACCEPTCONN` through `getsockopt` rejects
these inherited listeners. The new native holder instead inspects each exact FD
with `proc_pidfdinfo`, then checks the socket type and bound address. Existing
Core listener-inspection code outside this slice is unchanged.

Verification commands and outcomes:

```text
PYTHONPATH=. <venv>/bin/python -B -m unittest -q
  tests.unit.release.web_shell_distribution.test_desktop_app
  tests.unit.app.development.test_storage_runtime_admission
  tests.unit.app.server.test_supervisor_settlement
  tests.unit.app.runtime.test_web_shell_supervisor_restart_safety
  tests.integration.onboarding.test_server_update_preparation
65 passed, no skips; 20.554 seconds.
Log: /private/tmp/brane-native-handoff-verified-focused-20261018.log

PYTHONPATH=. <venv>/bin/python -B -m unittest -q
  tests.architecture.application.test_service_and_cli_layout_boundaries
  tests.architecture.application.test_app_service_package_layout
  tests.architecture.application.test_desktop_service_boundary
  tests.architecture.plugins.test_runtime_activation_boundaries
48 collected: 46 passed, 2 pre-existing failures; 27.300 seconds.
Log: /private/tmp/brane-native-handoff-boundaries-20261018.log
```

The two failures remain the subprocess-owner inventory and existing Agent-worker
diagnostic import noted in the preceding checkpoint. The current and `HEAD`
failures match after normalizing shifted source line numbers. That read-only
comparison substitutes the previous content of all three changed tracked Core
modules and represents the new handoff module as absent at `HEAD`:
`/private/tmp/brane-native-handoff-boundary-baseline-20261018.log`. No allowlist
was relaxed; neither failure is counted as passing qualification evidence.

The real Core handoff also passed its dedicated high-FD check in 6.498 seconds
(`/private/tmp/brane-native-handoff-fd-custody-20261018.log`). Actual native GUI
and CLI compilation passed with Clang `-Wall -Wextra -Werror` and Swift 5;
`otool -L` found only system libraries in the copied CLI. These builds are
disposable outputs without Developer ID signing or notarization under `/private/tmp/brane-native-handoff-build-*`.
Ruff check, format check, diff check and the four previous scoped structure
checks passed. No installed application, dev home or startup service changed.

The stopped response alone does not authorize file replacement: an installer
must also acquire exclusive custody of all relevant application images. The
remaining workflow includes GUI closure, protected intent/registration inventory,
package-manager replacement, verified new-owner handoff, compatible selected
storage admission and automatic restart. Applicable database-helper descendants
and Linux/Windows native entrypoints also remain. This holder deliberately stays
in its held state until the future verified completion path takes custody. No
package was updated, signed, notarized, repinned or release-qualified.


## Native application replacement guard checkpoint — 2026-10-18

R&D only. The accepted normal-update boundary now has a macOS installer custody
component. Its internal CLI mode runs only from an exact private native copy
outside the installed app. Before creating an intent, it acquires exclusive
locks on both actual native application images and rechecks their named
identities. A live GUI/CLI consumer postpones acquisition without writing a
marker. There is no user-facing preparation command or privileged daemon.

Once acquired, a current-owner protected intent beside the app binds the canonical
application path, installation owner, update identity, old and candidate digests,
and consumer-inventory digest. It contains no instance-home path, credentials,
conversation data or executable commands. The native entrypoints already refuse
starts whenever that marker exists, including while package files are absent or
replaced. The guard holds both application images and the intent exclusively.
Its EOF/exit releases only process locks; the intent remains. Reacquisition
requires the same protected single-link record and exact canonical contents,
and excludes a concurrent guard. Invalid, partial, writable, indirect or changed
records are never silently repaired or removed.

The helper flushes the intent and parent namespace and requires `F_FULLFSYNC`
before acknowledging custody, including when reacquiring an interrupted attempt.
Apple documents the additional drive-cache flush in its
[fsync manual](https://developer.apple.com/library/archive/documentation/System/Conceptual/ManPages_iPhoneOS/man2/fsync.2.html).
A flush failure leaves the pending hold. The tests exercise process loss and a
failed flush; they do not simulate physical power loss or establish reboot
qualification. Normal `/Applications` parent admission accommodates its observed
root:admin permissions within the existing host-administrator trust boundary;
program directories and images still reject group/world write access. The check
of the actual `/Applications` directory is read-only.

This component provides custody, not release authentication or consumer discovery.
The owning update operation must independently verify the exact candidate,
installation owner, complete affected inventory and actual work settlement before
calling it. Supplying digests alone does not prove those prerequisites. The native
mode has no completion, intent-removal, package-execution, storage-admission or
restart operation. Closing it cannot report a completed update.

Focused verification:

```text
PYTHONPATH=. <venv>/bin/python -B -m unittest -q
  tests.unit.release.web_shell_delivery.test_native_application_guard
  tests.unit.release.web_shell_distribution.test_desktop_app
  tests.unit.release.web_shell_delivery.test_macos_delivery
  tests.unit.release.web_shell_delivery.test_macos_package
  tests.integration.onboarding.test_server_update_preparation
68 passed, no skips; 51.012 seconds.
Log: /private/tmp/brane-native-package-guard-verified-20261018.log

PYTHONPATH=. <venv>/bin/python -B -m unittest -q
  tests.unit.release.web_shell_delivery.test_native_application_guard.NativeApplicationGuardTests.test_real_core_handoff_retains_private_custody_across_installer_exit
1 additional integrated scenario passed; 5.909 seconds.
Log: /private/tmp/brane-native-package-guard-core-handoff-20261018.log
```

The additional scenario starts the actual Core with the existing minimal Shell
EOF fixture. After reversible preparation and exact stopped handoff, the native
installer guard acquires application custody. A disposable bundle is replaced,
then the guard exits. The original native instance holder remains alive, its
private storage gate still excludes maintenance, and new native application
entry remains blocked. The same protected intent can be reacquired without
replaying replacement. These are synthetic disposable package bytes; this is
not a signed candidate, real package-manager or complete update rehearsal.

The GUI compiled with all three native C objects and Swift 5/AppKit. Clang's
focused static analysis of `application_guard.c` completed without diagnostics;
C compilation used `-Wall -Wextra -Werror`. Outputs remain under
`/private/tmp/brane-package-guard-native-*`. Ruff check, format check, diff check
and scoped structure checks passed. The new module has an explicit unit-tier
assignment; global inventory freezing and the previously recorded architecture
failures remain separate work. No installed app, dev home, startup service,
release pin, signed artifact or public/staging deployment changed.

Remaining integration includes protected consumer registration/discovery, owning
installer/manager hooks, authenticated candidate selection, verified package
completion and transfer to a new instance owner, compatible selected-storage
admission, automatic restart and recovery presentation. Linux/Windows native
custody and package-manager behavior remain unqualified. The pending record is
not cleared until that verified completion or explicit repair path exists.


## Native replacement-byte inspection checkpoint — 2026-10-18

R&D only. The native application guard now independently inspects bundle bytes
without executing the candidate's interpreter. After exclusive acquisition, a
new attempt compares the actual installed bundle with its recorded previous
fingerprint before reporting readiness. Original-byte drift retains the pending
intent and reports that the update must be reconciled; it cannot silently
continue with a different installed version.

While custody is held, a framed `verify_candidate` command bound to the same
update identity compares the installed tree with the intended candidate. It
reports `candidate_bytes_verified`, `candidate_mismatch` or `guard_changed`.
The protected pending file, its current named inode, canonical parent and exact
contents are checked before and after inspection. The response grants no launch,
release authentication, storage admission, intent removal or completion. EOF,
malformed commands and attempts to send a completion operation retain the hold.
Reacquiring an interrupted attempt still requires its exact protected intent.

The fingerprint follows the existing `desktop.bundles.fingerprint` encoding:
ordered canonical ASCII JSON records with a newline, relative paths, permission
modes, per-file SHA-256 values and contained relative symlink targets. Native
inspection accepts current-user or root ownership under the approved shared
application-input boundary. It rejects unsafe write modes, non-regular file
objects, hard-linked regular files, dangling/escaping links and detected inode
or metadata changes. Enumeration and reads are bounded by 100,000 entries and
8 GiB, matching the existing local-bundle limits. These are input-size bounds,
not a promise that an arbitrary filesystem call can be cancelled or timed out.
SHA-256 uses the system CryptoKit framework; no candidate code, per-file child
process or new third-party library is involved.

Verification:

```text
PYTHONPATH=. <venv>/bin/python -B -m unittest -q
  tests.unit.release.web_shell_delivery.test_native_application_guard
  tests.unit.release.web_shell_distribution.test_desktop_app
  tests.unit.release.web_shell_delivery.test_macos_delivery
  tests.unit.release.web_shell_delivery.test_macos_package
  tests.integration.onboarding.test_server_update_preparation
73 passed, no skips; 72.297 seconds.
Log: /private/tmp/brane-native-candidate-inspection-focused-20261018.log

PYTHONPATH=. <venv>/bin/python -B -m unittest -q
  tests.unit.release.web_shell_delivery.test_native_application_guard.NativeApplicationGuardTests.test_changed_original_bundle_never_reports_ready_or_clears_its_intent
1 additional focused check passed; 1.918 seconds.
Log: /private/tmp/brane-native-candidate-original-drift-20261018.log
```

The cases compare native results with the independent existing Python
fingerprint, including Unicode, supplementary characters, quotes, backslashes,
control characters and contained links. They cover changed candidate bytes,
unsafe links/modes, a replaced pending inode with identical contents, commands
for another update and forbidden completion messages. Every successful byte
inspection leaves native application entry blocked. The actual Core/Shell-fixture
handoff and installer-loss scenario also remains passing.

Both native GUI and CLI compiled, and Clang's analysis of the guard completed
without diagnostics. `otool -L` confirmed that the CLI, including CryptoKit, uses
system libraries. Disposable outputs are under
`/private/tmp/brane-candidate-native-*`. Ruff, formatting, scoped structure and
diff checks passed. No application was installed, signed, notarized, repinned,
deployed or qualified; no dev home or startup service changed.

This is a current byte inspection, not a durable release/admission receipt. The
owning update operation must still prove authenticated candidate provenance,
complete consumer inventory and settlement, package completion, compatible
selected-storage admission, registration and restart before clearing the hold.
The native mode deliberately has no clearing operation yet. Manager wiring,
verified owner transfer, recovery presentation and the Linux/Windows equivalents
remain open; the previously recorded architecture and qualification obligations
are unchanged.


## Coordinated running-instance update checkpoint — 2026-10-18

R&D only. `app/runtime/custody/updates.py` composes the existing protected
native controls into one same-user running-instance update attempt. It captures
all runtime generations before preparation, binds each request to the same exact
update/selection, verifies all holds before shutdown, and waits for actual
supervisor-reported settlement. A stopped group still requires exclusive native
application custody; an acknowledgement or idle observation cannot replace it.

Busy or unreachable consumers postpone before shutdown. Acquired holds are
cancelled through their original generation/update binding. Lost replies are
reconciled through read-only inspection; prepare, cancel and stop mutations are
never automatically resent. Once shutdown dispatch begins, cancellation cannot
reopen intake. Partial or unknown shutdown remains unavailable with private
custody retained. The coordinator enforces one owning thread and bounded calls;
its observations are transient composition state, not new durable receipts.

A review regression proved that an unaccepted preparation could leave an
unnecessary recovery warning. After cancellation cannot find that attempt, only
fresh native inspection showing **idle in the same generation** proves that no
hold remains. A different generation, another active attempt or unavailable
inspection cannot supply that proof. The failing reproduction is retained in
`/private/tmp/brane-coordinated-update-unaccepted-before-20261018.log`.

The integrated native check now runs two actual disposable Core supervisors
sharing one application, with minimal Shell fixtures. It cancels preparation,
starts a fresh exact attempt, waits for both native handoffs, acquires the app
guard, verifies replacement bytes and loses/reacquires the installer guard.
Both private storage gates remain excluded throughout. Prepared-but-running
instances still prevent application replacement. The fixture's explicit runtime
list is not proof of a complete shared installation inventory.

Verification:

```text
PYTHONPATH=. <venv>/bin/python -B -m unittest -q
  tests.unit.app.server.test_native_update_control
  tests.unit.release.web_shell_delivery.test_native_application_guard
  tests.integration.onboarding.test_server_update_preparation
53 passed, no skips; 28.894 seconds.
Log: /private/tmp/brane-coordinated-native-update-final-20261018.log

PYTHONPATH=. <venv>/bin/python -B -m unittest -q
  tests.architecture.application.test_desktop_service_boundary
  tests.architecture.shell.test_runtime_restart_boundary
  tests.architecture.application.test_service_and_cli_layout_boundaries
27 passed; 20.348 seconds.
Log: /private/tmp/brane-coordinated-update-boundaries-20261018.log
```

The 13 focused coordination cases also passed independently. They cover busy or
unreachable consumers, another update, lost prepare/stop/cancel replies,
changed generations, lost readiness, invalid inventory/budgets and foreign
threads. Ruff, formatting, diff and three affected structure checks passed.

The updater must run outside the installation being replaced. Before using this
coordinator it must authenticate/preflight the candidate and storage transition,
and prove the complete consumer inventory, including dormant/cross-user
registrations. That caller integration, protected inventory, native owner
transfer, compatible storage admission, completion receipts and automatic
registration/restart remain unfinished. No public Update command is claimed by
this internal component. The existing standalone replacement helper has not
been substituted for the approved normal update. Dev homes/startup services,
release artifacts, deployment and qualification remain untouched; the complete
five-part goal remains open.


## Private saved-consumer inventory checkpoint — 2026-10-18

R&D only. `app/runtime/custody/registrations.py` captures the current macOS
user's saved startup registrations for one application, including stopped and
attention-held instances. It compares the exact saved launchd definition,
installation identity and selected release. Application aliases cannot hide an
affected consumer. Orphan startup definitions, changed selections and indirect
registration directories fail instead of silently disappearing from the scan.
Private instance metadata is read without opening the selected database.

The current service index now has a private content-free registration gate under
`.coordination`. Existing service install/removal, native background disable,
standalone re-registration and local replacement acquire it before per-instance
operator custody. The snapshot holds the same gate and affected operator locks.
Fresh inspection must match before its digest is used; leaving the context
retires the snapshot's currentness proof. Its bounded evidence contains only
registration/installation identifiers and selection/definition digests, not home
paths, commands or credentials. Privileged callers cannot inspect private
selections through this personal-user path.

This is the private saved-registration part of inventory, not the complete native
shared-package inventory. It does not enumerate other OS users, prove live
launchd state, establish running/foreground settlement, authenticate a candidate,
or authorize package replacement. The approved public minimal records and native
cross-user proof remain required before package-manager integration. Linux and
Windows inventory admission is not supplied by this macOS reader; the shared
registration gate uses the existing platform-specific private lock operations.

Verification:

```text
PYTHONPATH=. <venv>/bin/python -B -m unittest -q
  tests.unit.app.desktop.test_selection
  tests.unit.app.desktop.test_management
  tests.unit.app.desktop.test_application
  tests.unit.app.desktop.test_app_update
  tests.unit.app.desktop.test_replacement
  tests.unit.app.desktop.test_systemd
  tests.unit.app.desktop.test_windows
118 collected: 107 passed, 11 platform-specific skips; 0.675 seconds.
Log: /private/tmp/brane-registration-inventory-verified-20261018.log

PYTHONPATH=. <venv>/bin/python -B -m unittest -q
  tests.unit.app.desktop.test_selection.RegisteredConsumerInventoryTests.test_registration_gate_excludes_another_process_until_snapshot_closes
1 additional actual separate-process check passed; 0.716 seconds.
Log: /private/tmp/brane-registration-inventory-process-20261018.log

PYTHONPATH=. <venv>/bin/python -B -m unittest -q
  tests.architecture.application.test_desktop_service_boundary
  tests.architecture.application.test_service_and_cli_layout_boundaries
  tests.architecture.shell.test_runtime_restart_boundary
27 passed; 21.794 seconds.
Log: /private/tmp/brane-registration-inventory-boundaries-20261018.log
```

The wider run exposed 14 pre-existing replacement-fixture failures: the old
fixture lacked the native launcher required by the already committed startup
boundary. Executing that module with the four changed desktop production modules
loaded from HEAD reproduced all 14 failures without resetting the checkout
(`/private/tmp/brane-registration-replacement-baseline-20261018.log`). Its inert
fixture now includes native-entry metadata; it is never executed or presented as
a valid release. Production launcher checks were not weakened. Actual compiled
native custody remains covered by the separate native-guard scenarios.

Ruff, formatting, diff and the three affected structure checks passed. The new
checks exercise real private registration/startup files and an independent OS
process; native service-manager effects in the unit lifecycle fixtures remain
mocked. Shared inventory, running/stopped custody classification, verified owner
transfer, compatible selected-storage admission and automatic restart still need
integration. Existing qualification obligations remain open. No development home,
startup service, release artifact or deployment was changed.

## Selected-storage update inspection checkpoint — 2026-10-18

R&D implementation under the accepted ADR-162/175 normal-update boundary. This
checkpoint supplies exact pre-replacement database observations; it does not
complete the normal updater or qualify a release.

The startup storage factory now has an optional typed `inspect_maintenance`
operation. Each of the SQLite, PostgreSQL, Oracle, MySQL and SQL Server adapters
implements it inside `data_layer`, using its native read snapshot and canonical
identity, initial-history, provider-admission and migration-receipt checks. It
returns the old/candidate revisions, the exact checksummed migration catalog,
the applied prefix and pending steps. SQL, driver connections, credentials and
record contents do not cross that interface. The scope is an observation; it
makes no compatibility, DDL-permission or backup-readiness claim. An adapter
without the operation cannot silently enter the normal-update path.

`app/runtime/custody/storage.py` composes the operation for an exact selected
home, prior binding and candidate binding. Only the artifact and next selection
revision may change; provider, destination and digest, namespace-bearing
coordinates, store/initialization/history identity and initial binding remain
fixed. It requires an existing shared private storage gate, settled bootstrap
state and the instance OS user; POSIX root/package-hook inspection is refused.
The gate permits ordinary activity while excluding supported maintenance during
the inspection. Candidate bytes, manifest and bootstrap selection are checked
again before returning. No intent, admission event, table or selection is written.

The update inspection requests fresh provider artifacts instead of reusing the
normal runtime descriptor/package cache. A disposable candidate changing its
source during inspection exposed the cached-observation problem; the regression
now requires rejection. Normal runtime composition keeps its existing cache.
Packaged adapters receive the same fresh artifact inspection, while their code
continues to load through the existing admitted package boundary.

The packaged-adapter test fixture also needed its dependency inventory brought
up to date: native record-field, relevance-vector and Memory corpus helpers are now copied and
rewritten into the independent fixture package alongside its existing adapter
helpers; remote fixtures also include their transport helper. The production
private-import rejection remains unchanged. The real
package test inspects a forward migration before invoking the existing explicit
maintenance operation, and checks that inspection retained the prior binding.

The initial Oracle fixture could not start alongside the development Oracle
within Docker's approximately 4 GB memory budget. Its instance terminated with
an out-of-memory event; the fixture was removed. That pressure also stopped the
disposable MySQL container, which was restarted only after its terminal state
was confirmed and the Oracle fixture removed. The restarted fixture's assigned
port was re-read. These are disposable-environment failures, not Oracle runtime
conformance evidence. SQL Server native inspection is also still unrun.

Remaining normal-update work includes classification of the exact forward steps,
provider maintenance authority and backup/recovery prerequisites, durable update
coordination, native custody transfer to the new owner, exact automatic admission,
re-registration/restart, shared/cross-user consumers, and platform package hooks.
Unknown or destructive migration work is not made automatically eligible by a
valid inspection. The main development home and public delivery remain unchanged.


Focused verification used `PYTHONPATH=.` and
`/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B` in this isolated
checkout, with disposable TLS PostgreSQL/MySQL fixture coordinates:

```text
-m unittest -q
  tests.integration.substrate.restore.custody.test_update_inspection
  tests.integration.substrate.runtime.test_core_storage_maintenance.CoreStorageMaintenanceTests
  tests.integration.substrate.runtime.test_core_storage_maintenance.PackagedStorageFactoryTests
  tests.integration.substrate.runtime.test_core_storage_maintenance.NativeStoragePackageTests
```

That run collected 34 tests in 172.483 seconds: 25 passed, the seven external
package cases exposed the outdated fixture dependency closure, and the Oracle
and SQL Server native cases were skipped. After repairing that fixture, its real
update-inspection scenario passed (1 test, 15.534 seconds); five of the six other
package cases passed in their 43.598-second run. The remaining PostgreSQL-coordinate
case identified the remote transport helper omission and passed after its repair
(1 test, 4.752 seconds). Thus all 32 exercised focused cases pass across these
runs; the two unrun native cases remain separate. Evidence:

- `/private/tmp/brane-storage-update-inspection-complete-20261018.log`
- `/private/tmp/brane-storage-update-inspection-package-scenario-20261018.log`
- `/private/tmp/brane-storage-update-inspection-package-regressions-20261018.log`
- `/private/tmp/brane-storage-update-inspection-package-coordinates-20261018.log`

The package scenario was run by its exact unittest method selector
`NativeStoragePackageTests.test_actual_cli_initializes_reopens_and_maintains_an_external_adapter`;
the six-case rerun loaded `NativeStoragePackageTests` and excluded that already
passing method. The final method selector was
`NativeStoragePackageTests.test_adapter_rejects_coordinate_input_before_persistence`.
The checked fixture closure includes the engine, authorization journal, turn
custody, native record fields, relevance vectors and Memory corpus; remote
engines additionally include transport. No host-private import allowance was added.

The architecture command ran these four modules with `-m unittest -q`:

```text
tests.architecture.application.test_desktop_service_boundary
tests.architecture.application.test_service_and_cli_layout_boundaries
tests.architecture.application.test_backup_storage_boundary
tests.architecture.governance.test_accepted_identity_storage_adrs
```

It collected 58 checks in 23.035 seconds: 56 passed. Two existing ADR assertions
failed: ADR-175 has 361 lines against the test's `<350` bound, and an assertion
expects the old exact ADR-010 grant-persistence sentence. `git diff --quiet HEAD
-- docs/adr tests/architecture/governance/test_accepted_identity_storage_adrs.py`
confirmed both the assertions and every ADR source are unchanged from HEAD.
Neither assertion nor architecture authority was weakened in this slice.
Evidence: `/private/tmp/brane-storage-update-inspection-boundaries-20261018.log`.

Ruff check/format, diff whitespace, the exact new test-tier entry, and scoped
source/layout checks passed. Disposable database containers and their temporary
credentials were removed after their tests. The existing development Oracle was
confirmed running and healthy. This is focused R&D evidence; it is not a complete
integrated update rehearsal or release qualification.


### R&D checkpoint — exact forward review and additive maintenance (2026-10-18)

The selected adapter's read-only maintenance scope now carries an explicit list
of forward migrations reviewed by its trusted release owner. Each entry binds
its native version, name and SQL checksum; the declaration must be an ordered,
exact subset of that candidate's catalog. A changed checksum, duplicate, unknown
identity or reordered declaration is rejected. Pending undeclared migrations
require recovery review. The current adapters declare none: this is no blanket
approval of historical SQL or an inference from SQL text. Already-applied entries
are excluded from the pending compatibility decision.

The scope reports that pending schema work requires a verified database recovery
point. This reports a prerequisite; it does not capture or verify a backup, prove
DDL authority, authorize migration execution, or complete normal updates.
Code-only changes report no schema backup requirement. Artifact admission and
application compatibility remain separate obligations.

A real disposable MySQL rehearsal exposed an additive-upgrade bug: connection
admission required every candidate table before its pending migration could
create that table. MySQL, Oracle and SQL Server maintenance connections now
require the fixed original owned substrate, then retain the existing canonical
identity/history, exact prior admission and checksummed migration-prefix checks.
They do not accept a namespace-free maintenance mode. Ordinary runtime admission
still requires the full candidate table inventory; Oracle maintenance connections
cannot enter its runtime read pool. PostgreSQL's connection check already tests
namespace existence rather than the full candidate table inventory.

The MySQL case now inspects the old schema, applies the exact new-table migration,
refreshes runtime grants and admits the new revision. A second native case proves
that replacing the owned identity table with a view remains rejected by inspection,
target checking and maintenance. The uncertain started-DDL and stale-admission
case also passes. Equivalent additive cases are present for Oracle and SQL Server
but were not run without their native fixtures.

Focused commands used `PYTHONPATH=.` and
`/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B` in this isolated
checkout. The database run additionally used `BRANESPACE_TEST_MYSQL_FIXTURE` for
the dedicated disposable TLS fixture:

```text
-m unittest -q tests.integration.substrate.restore.custody.test_update_inspection
-m unittest -q tests.unit.substrate.storage.test_oracle_read_reuse
-m unittest -q
  tests.architecture.application.test_desktop_service_boundary
  tests.architecture.application.test_service_and_cli_layout_boundaries
  tests.architecture.application.test_backup_storage_boundary
```

The update-scope module collected 24 cases in 71.836 seconds: 19 passed and five
native PostgreSQL/Oracle/SQL Server cases were skipped. The Oracle read-owner
checks passed (3 tests, 0.306 seconds), as did the architecture checks (27 tests,
22.960 seconds). These are focused R&D checks, not a complete integrated update
rehearsal or release qualification. Logs:

- `/private/tmp/brane-storage-forward-mysql-before-20261018.log` — preserved failing additive scenario.
- `/private/tmp/brane-storage-forward-review-final-20261018.log` — passing focused module.
- `/private/tmp/brane-storage-forward-review-oracle-lease-20261018.log`
- `/private/tmp/brane-storage-forward-review-boundaries-20261018.log`

Ruff, diff whitespace and the structure checks for all ten affected source/test
directories passed. The existing test-tier module assignment remains unchanged.
The two pre-existing ADR assertions recorded in the preceding checkpoint were
not rerun or weakened. Provider backup verification, maintenance-authority
preflight, the actual normal-update coordinator, native custody transfer,
registration/restart and package-manager hooks remain unfinished. The permanent
plugin-record deletion gap is separate and remains open.

After diagnostic wording cleanup, `MaintenanceScopeContractTests` passed again
(4 tests, 0.085 seconds). The owned disposable MySQL container and its temporary
credentials were removed; the existing development Oracle remained running and
healthy.


### R&D checkpoint — maintenance-authority preflight (2026-10-18)

Two disposable reproductions exposed missing prerequisites. SQLite inspection
accepted an unwritable selected database file. MySQL inspection accepted an
operator whose database-scoped grant option had been revoked; actual maintenance
then appended the new provider-admission event before failing to refresh runtime
grants. The MySQL failure changed the event count from two to three despite the
unsuccessful maintenance operation.

The five selected adapters now inspect their existing maintenance privilege
profiles before returning an update scope and repeat those checks before admission
writes during maintenance. SQLite checks write access to the selected file and
write/search access to its journal directory. MySQL checks its existing bounded
operator identity and database-scoped grant authority. PostgreSQL checks effective
schema and object ownership. Oracle checks the exact owner, required schema
privileges and provisioned native-lock access. SQL Server uses its existing
schema-confined operator privilege profile. SQL and database facts remain inside
the selected persistence adapters; no feature-plugin or application SQL was added.

These observations do not reserve privileges, grant new access, prove that every
future DDL statement can run, or replace a verified recovery point. Capacity,
provider-specific DDL prerequisites, concurrent permission changes and actual
execution failures remain possible. The existing uncertain-outcome handling still
applies. Personal provider-aware backup capture/verification and the actual
normal-update coordinator remain unfinished.

The SQLite and MySQL reproductions pass after the correction without changing
bindings or admission events on rejection. A native PostgreSQL case also rejects
a readable but unowned schema during both inspection and maintenance, preserving
the original revision. Oracle metadata fact checks cover each missing required
privilege, wrong owner and missing native-lock access; they are not native Oracle
execution evidence.

Focused commands ran with `PYTHONPATH=.` and
`/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B` in this checkout:

```text
-m unittest -q tests.integration.substrate.restore.custody.test_update_inspection
-m unittest -q
  tests.architecture.application.test_desktop_service_boundary
  tests.architecture.application.test_service_and_cli_layout_boundaries
  tests.architecture.application.test_backup_storage_boundary
```

The first command used dedicated disposable TLS PostgreSQL and MySQL fixtures via
`BRANESPACE_TEST_POSTGRES_TLS_ROOT`, `BRANESPACE_TEST_POSTGRES_TLS_PORT` and
`BRANESPACE_TEST_MYSQL_FIXTURE`. It collected 28 cases in 90.786 seconds: 24 passed
and four native Oracle/SQL Server cases were skipped. All 27 architecture checks
passed in 24.305 seconds. Ruff, whitespace and affected-directory structure checks
passed. These are 51 exercised focused checks, not release qualification or a
complete integrated update rehearsal. Logs:

- `/private/tmp/brane-update-authority-sqlite-before-20261018.log`
- `/private/tmp/brane-update-authority-mysql-before-20261018.log`
- `/private/tmp/brane-update-authority-sqlite-after-20261018.log`
- `/private/tmp/brane-update-authority-mysql-after-20261018.log`
- `/private/tmp/brane-update-authority-focused-20261018.log`
- `/private/tmp/brane-update-authority-boundaries-20261018.log`

The two owned disposable database containers and their generated credentials were
removed after the tests. The existing development Oracle remained running and
healthy. No main-development home, binding, startup entry or running Core was
changed.


## Personal database recovery for normal updates — approved 2026-10-18

**Status: owner-approved 2026-10-18; native PostgreSQL capture and enrolled personal startup implemented in R&D; the complete workflow and qualification remain pending.**
Architecture authority is the coordinated accepted ADR-175/162 amendment and register.
ADR-162/175 already require a selected-provider recovery prerequisite before schema
changes. The earlier recognized-restoration boundary covered only managed deployments. A home-only copy cannot meet this prerequisite for personal Oracle,
PostgreSQL, SQL Server or MySQL installations. This proposal extends that existing
restoration boundary to the independently owned personal instance; it does not
convert the instance to a managed deployment.

### One selected database and a separate file archive

The user chooses **Back up** or an exact normal update requires a pre-migration
backup. The selected trusted adapter captures the one instance database, including
messages, plugin records, native vector layouts/vectors, events and migration
receipts. Core separately captures referenced physical files and the necessary
non-secret instance configuration. A manifest binds these domains, the exact
selected provider/artifact, immutable store identity, current history/event head
and each archive digest. Missing referenced files or an incomplete native archive
make the backup incomplete; a successful database utility exit alone is not a
verified recovery point.

Database code, native tools and archive/schema validation stay inside the selected
adapter behind a typed infrastructure interface. Ordinary feature plugins receive
neither a database connection nor backup/restore authority. Explicitly external
plugin databases retain their own owner/backup policy; this operation must report
that scope instead of silently claiming to include them. Vault contents and the
independent recovery anchor are not ordinary archived configuration.

### Personal ownership and stopped-instance custody

The instance's existing native owner authorizes backup and, separately, restoration.
A normal update delegates capture of its exact recovery point, never restoration.
No new account, managed membership or enrollment in a managed service is required.
The coordinator settles active work and retains exclusive personal maintenance
custody throughout capture, including private startup exclusion. The adapter uses
its native exclusion and a coherent snapshot of the exact selected namespace.
Maintenance credentials remain distinct from ordinary runtime credentials.
Supported concurrent writers, online vector preparation and schema changes cannot
cross that capture. A database administrator remains within the existing trusted
host/database boundary; this is not protection from an administrator's direct writes.

### Explicit recovery of the same instance

A personal restore targets the same selected provider, destination and immutable
store identity. A protected, bounded recovery anchor remains outside both the
restored database and home archive. It holds restore custody and current-history
admission, not an alternative relational data store. The same history transition,
exact intent/readback and deletion-exclusion rules used by recognized managed
restoration apply under personal native ownership instead of managed membership.
Restore preserves the immutable initialization and publishes a new current history;
it does not make an older backup appear to be today's database.

Before replacement, retain the complete available current tail, including known
permanent deletions and later/uncertain effect facts, and show the owner which work
needs review. Old queued requests, schedules and effect attempts do not run merely
because their rows reappear. Missing tail, conflicting anchor, an unavailable store
or an uncertain replacement keeps recovery closed. Cloning, changing database
provider/destination, missing-tail disaster recovery, schema downgrade and automatic
rollback are outside this proposal. A schema-changing update cannot count a backup
as sufficient unless the adapter has a demonstrated recovery route for that exact
schema/artifact pair; retained old executables alone are insufficient.

### What changes for the update workflow

Check compatible forward scope, native tool availability, maintenance authority
and the supported recovery route before disrupting service. Once idle work has
settled, capture and validate the required recovery point before replacing files
or running DDL. A verified compatible update can then continue through its existing
admission, re-registration and restart workflow. Failure before mutation postpones
the update; uncertain replacement/maintenance stays in explicit recovery. Successful
updates do not request a second approval or a manual storage-maintain command.

The approved ADR change is a bounded coordinated amendment to ADR-175 and its
ADR-162 precedence metadata, not a new numbered decision. Personal and managed
ownership remain distinct. The tradeoff is that destructive restoration remains
an explicit owner workflow, and unavailable current-tail recovery will not be
presented as an automatic rollback feature.

### Smallest observable proof

On disposable personal SQLite and PostgreSQL instances, capture messages, typed
plugin records and references, vectors and one physical artifact; make a later
permanent deletion; restore the selected backup to the same instance. Verify the
new history, retained initialization, preserved deletion, file/database agreement
and paused old work. Repeat the adapter contract on Oracle, MySQL and SQL Server,
and exercise Windows custody independently. Inject incomplete capture and lost
replacement/publication acknowledgements. Normal-update proof must additionally
show capture precedes schema mutation and that an unavailable recovery route stops
the update before replacement. These are focused R&D scenarios; qualification and
public release need their existing separate entry gates.


### R&D checkpoint — personal PostgreSQL native capture, 2026-10-18

The selected storage factory now exposes an optional typed personal backup port.
Its PostgreSQL implementation enrolls the exact host-staged anchor and captures
under the personal namespace's writer and schema-maintenance exclusion. It creates
no managed-service tables or membership. Native export, schema validation, object
roster, retained-tail capture and credentials remain inside the adapter. The host
must still retain independent personal maintenance and anchor custody.

Personal schema and native archive profiles were derived from a fresh disposable
PostgreSQL initializer. The existing managed profiles and ownership checks remain
separate. Capture validates the exact revision/history before creating an archive,
rejects existing output, and checks retained native exclusion again after the caller
finishes its work. A lost connection leaves an incomplete artifact requiring explicit
inspection; it does not establish a retained recovery point.

Focused native verification used an owned loopback-only `pgvector/pgvector:0.8.7-pg17`
container with PostgreSQL 17.11 and separate operator/runtime roles. These test names
were run through `unittest.TextTestRunner` after loading the private fixture's
`BRANESPACE_TEST_POSTGRES_*` environment:

- `tests.integration.substrate.restore.custody.test_personal_database_backup`
  (10 cases): exact personal profile, canonical event capture, writer/DDL exclusion,
  wrong identity/revision/history, managed-namespace refusal, changed schema,
  unchanged existing output, dead native custody, and real native readback of base
  data, 768-dimensional vectors and plugin record versions.
- `tests.integration.substrate.restore.native.test_fingerprint.PostgreSQLFingerprintTests.test_actual_initializer_reproduces_packaged_catalog_contract`
- `tests.integration.substrate.restore.native.test_native_tools.PostgreSQLNativeToolsTests.test_actual_archive_reproduces_packaged_object_roster`
- `tests.integration.substrate.restore.native.test_native_tools.PostgreSQLNativeToolsTests.test_real_native_replacement_exact_fingerprint_new_history_and_cohost_survival`

All **13 native cases passed in 20.415 seconds**. The two existing managed native-tool
checks used `VectorContainerTools` as their fixture transport, which verifies the
exact Debian tool version in this already-present R&D image. This does not qualify
host executable custody, TLS or release tools. Readback used a second owned disposable
database, installed the declared extension, reapplied only envelope-recorded native
grants and matched complete schema/data/sequence fingerprints. The vector case includes
negative zero and a float32 subnormal; the record case creates and replaces a plugin
record through its existing HTTP surface before capture. This synthetic readback is
not a new product cloning or cross-destination restore feature.

Architecture checks passed **18 cases**: the backup and desktop-service boundary
modules, the ADR admission/reciprocal-spine, restoration-lineage and storage-semantics
checks, and the data-layer import boundary. Scoped Ruff checks and formatting,
`git diff --check`, and the structure checker passed for the six affected code/test
directories. Review confirmed that managed restoration still uses its existing
profile and that ordinary plugins receive neither native handles nor backup authority.

This is database capture only. Personal startup does not yet propagate enrolled
history, and no personal CLI/UI enrollment or capture action is exposed. The complete
file/configuration archive, retained manifest coordination, explicit same-instance
restoration, update integration and other adapters' personal capture remain pending.
Do not enroll a user's home through this unfinished workflow. No real home, selected
database, release pin, compatibility lock or published artifact was changed. The owned
container and its generated credential file are removed after this focused run.


### R&D checkpoint — personal startup after backup enrollment, 2026-10-18

The startup factory now receives the exact history admission read from the independent
host anchor. All five selected adapters propagate it to their personal sessions and
available statistics, browser, maintenance, plugin-record and native-vector ports.
Host wrappers retain shared anchor custody through ordinary operations; backup retains
its separate exclusive owner. Missing, closed or mismatched anchor state prevents
ordinary access before native work. A handle captured before enrollment cannot adopt
that enrollment implicitly.

Conversation and plugin-configuration sessions expose their already supplied history
pin through a read-only typed property. Application readers use it when capturing a
new operation's history. An explicitly retained expectation still takes precedence;
the low-level `require_current(None)` continues to reject enrolled histories. This
corrects the initial-history assumption found through actual HTTP startup and plugin
record operations after enrollment. It creates no authority from database inspection,
restored browser credentials or permission renewal. The ADR-175 register clarification
records this interpretation without changing the approved recovery boundary.

Disposable SQLite tests cover HTTP identity startup, plugin-record create/read,
notification/relevance/operational readers, exact retained-history rejection, absent
or closed anchors, enrollment publication gaps, reader/maintenance exclusion and
compatible artifact maintenance. Real PostgreSQL tests enroll through the selected
factory, prepare and populate a native Memory vector layout, capture it, reopen ordinary
storage and apply a compatible artifact update while preserving history. The native
capture and readback regressions also continue to pass.

The challenge pass found that three maintenance adapters would create a second
transaction manager inside an existing read snapshot. They now pass the same manager
to the history reader; a focused regression checks Oracle, MySQL and SQL Server
composition. These three engines were not run natively in this checkpoint. Explicit
operation-history requirements were preserved in tool execution and credential paths;
redundant changes to those paths were removed.

Focused commands used the repository Python 3.14 environment and `python -B -m unittest -v`:

- `tests.integration.substrate.restore.custody.test_personal_history.PersonalHistoryTests`
  and `tests.integration.substrate.restore.custody.test_history_admission`.
- `CoreStorageBootstrapTests` and `CoreStorageMaintenanceTests` in
  `tests.integration.substrate.runtime.test_core_storage_bootstrap` and
  `tests.integration.substrate.runtime.test_core_storage_maintenance`.
- `SQLiteInboxTests` in `tests.integration.substrate.status.test_selected_notifications`
  and `SQLiteOperationalStorageTests` in
  `tests.integration.substrate.persistence.test_operational_storage`.
- `SQLiteSelectedRecordTests.test_http_replace_tombstone_replay_and_new_endpoint_recover_durable_state`
  and `.test_retained_history_and_home_cannot_be_retargeted` in
  `tests.integration.domain_records.test_selected_records`.
- `PluginRuntimeLoadingTests.test_runtime_loading_stages_provider_handler_without_invoking_it`
  in `tests.integration.extensions.runtime_core.test_plugin_runtime_loading`.
- `tests.integration.substrate.restore.custody.test_personal_database_backup` and
  `PersonalPostgreSQLHistoryTests` in the new history module, via `unittest.TextTestRunner`
  with the owned fixture's `BRANESPACE_TEST_POSTGRES_*` environment.
- Backup and desktop-service boundary modules, ADR admission/reciprocal-spine,
  storage semantics and restoration-lineage checks, and kernel/data-layer/bootstrap
  import and Core-consumer port boundaries.

After correcting the new test assertions and two outdated fixture assumptions,
**106 distinct current focused cases passed across these runs**, including 12 native
PostgreSQL cases and 22 architecture checks. The bootstrap fixture now distinguishes
unknown engines from supported server engines requiring explicit destinations; the
plugin-runtime fixture initializes a selected Core binding. Neither fix relaxes a
product check. The initial 42-case run retained its failures in
`/private/tmp/brane-personal-history-focused-20261018.log`; the repaired cases and
additional checks have separate `admission`, `consumers`, `runtime-loading`,
`native-regression`, `native-update`, `boundaries` and `imports` logs under the same
`/private/tmp/brane-personal-history-…-20261018.log` pattern.

Scoped Ruff format/check, `git diff --check`, and structure checks for all 45
changed Python directories passed. The main development checkout remains clean.

This completes enrolled-startup propagation, not the complete backup feature. The
combined physical-file/non-secret-configuration manifest, explicit same-instance
restoration, update integration and other adapters' personal capture remain pending.
No real home, dev Core, provider release pin, compatibility lock or public artifact
was changed. Native tests used only an owned local PostgreSQL container and generated
credentials, removed after verification. No release qualification was performed.


### R&D checkpoint — standard ZIP64 physical-file backup, 2026-10-18

Physical-file capture and restore now use Python's standard zipfile implementation,
ZIP64 members and fixed 1 MiB transfer buffers. The former 1 MiB per-file and 64 MiB
total-byte caps are removed, without replacement byte caps. File size affects I/O
time and required disk space.

The archive is objects.zip, with exact content bytes named by digest. Original names
and business references remain in the selected database. ZIP's stored method avoids
recompressing media. The existing digest-bound roster identifies expected members;
object manifest schema 2 rejects the old private prototype layout. Capture creates a
private ZIP exclusively and publishes roster metadata after closing/synchronizing it.
Failure removes only its own incomplete ZIP and cannot publish a complete receipt.

Restore verifies expected regular members, hashes and lengths, then publishes them
through the existing content-addressed store. ZIP entries never choose destination
paths. Corruption, unsafe links, duplicate/unexpected members and changed file identity
fail explicitly. An exact existing file can settle lost file-publication acknowledgement;
this never authorizes native database replacement replay. Newer files and permanent
deletion exclusions retain their behavior.

Focused commands used the repository Python 3.14 environment:

- python -B -m unittest -v
  tests.integration.substrate.restore.custody.test_backup_objects
  tests.integration.substrate.restore.custody.test_backup_archive
- python -B -m unittest -v
  tests.integration.substrate.objects.test_object_transfer
  tests.integration.substrate.objects.test_object_store.LocalObjectStoreTests
  tests.architecture.application.test_backup_storage_boundary
- python -B -m unittest -v tests.integration.substrate.objects.test_object_transfer
- python -B -m unittest -v
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_bootstrap_does_not_import_app_data_layer_or_surfaces
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_data_layer_does_not_import_app_bootstrap_or_surfaces
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_kernel_does_not_import_concrete_layers

**52 distinct focused cases passed** after correcting the ten new tests' missing
source/target-directory fixture setup. This includes a real 1 GiB sparse-source to
ZIP64 to restored-file round trip, verified by SHA-256 with peak Python allocation
below 16 MiB and whole-file object APIs disabled. Other cases cover source mutation,
partial writes, lost acknowledgement, empty files, corrupt/truncated/overlong members,
concurrent identical publication and symlink/hardlink refusal. Logs are under
/private/tmp/brane-zip64-{backup,transfer,transfer-repaired,boundaries}-20261018.log.
Scoped Ruff/format, git diff --check and four directory-structure checks passed.
The challenge pass checked incomplete publication, provenance, bounded memory and
unchanged business-data ownership.

This is not complete backup/recovery or release qualification. The PostgreSQL
exclusion application fixture now inspects ZIP membership, but its native scenario
was not rerun. Windows/Linux native file operations, required non-secret configuration
capture, personal restore and update integration remain unfinished or untested.
The pre-existing 10,000-reference roster limit remains a separate scalability task.
No encryption or malicious same-user isolation is claimed.

The owner's intended composition is native database backup/export through the chosen
adapter, standard file archives and a small manifest coordinating consistency.
PostgreSQL uses pg_dump/pg_restore; Oracle, MySQL and SQL Server currently still use
custom Core logical exports. Replacing those with appropriate native tooling remains
work; do not describe them as vendor-native backups. Actual dev homes, databases,
running Core, release pins and public artifacts were untouched.


### R&D checkpoint — MySQL native SQL backup and replacement, 2026-10-18

MySQL now delegates database export and reconstruction to `mysqldump` and `mysql`
through the existing data-layer recovery interface. Its former private JSON row
archive is removed; no legacy archive migration is provided. The output is valid
SQL with a metadata comment binding the exact catalog, history and sequence
fingerprints, followed by vendor-generated schema/data/routine/trigger SQL and
exact scoped runtime grants. Native tooling does not move SQL into application
services, expose database connections to feature plugins, or change storage ownership.

Native commands run directly, without a shell or credentials in arguments. A private
transient option file carries the existing adapter's credential and verified TLS
policy; ambient login paths are disabled. Archive bytes are streamed, hashed and
retained privately before replacement. Tool errors disclose only operation, exit
status and numeric server codes. Timed-out local children are terminated and reaped.
This R&D path admits matching MySQL 8.4 dump/client tools and retains the exact
captured patch version for restoration. Missing tools fail explicitly.

The challenge pass found and corrected two material issues. Dynamic table grants
and routine execution grants must be part of the native import itself, so a completed
import with lost acknowledgement can be confirmed by inspection without replay.
MySQL's ordinary cursor also buffered entire tables during verification; primary-key
pages now bound that memory while preserving the same read snapshot and interleaved
custody checks. A 1,000-row, 31.25 MiB synthetic table previously allocated 32,846,364
Python bytes; the revised reader passed the less-than-6-MiB allocation check. This
is a focused memory result, not a database-scale performance qualification.

A completed replacement restores the backup's closed `draining` state; an operation
which fails before import retains `migrating`. Tests now distinguish those outcomes,
require startup to remain blocked, and require explicit inspection without another
native dispatch. The existing external restore intent remains the authority preventing
replacement replay. Catalog normalization removes only the redundant column charset
spelling emitted by mysqldump; typed columns, collations, checks and literals remain
verified.

Focused verification used Python 3.14 and an owned loopback TLS MySQL 8.4.11 container
with separate database-scoped operator/runtime credentials. No existing container,
server database, development home or running Core was modified. Disposable databases,
container and generated credentials were removed after the checks. Tests used a
temporary current-schema catalog profile; the canonical release profile was not repinned.

Commands and outcomes:

- `python -B -m unittest -v` with
  `tests.integration.substrate.restore.mysql.test_native_tools.NativeMySQLProcessTests`,
  `NativeMySQLCatalogTests` from that module,
  `tests.integration.substrate.restore.custody.test_restore_intent`,
  `tests.integration.substrate.restore.custody.test_history_anchor.HistoryAnchorTests.test_shared_reader_blocks_restore_and_closed_anchor_blocks_old_handle`,
  `tests.architecture.application.test_backup_storage_boundary`, and
  `tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_data_layer_does_not_import_app_bootstrap_or_surfaces`:
  **18 passed** in 1.464 seconds.
- `python -B /private/tmp/brane-run-mysql-native-tools.py` with the new native module's
  `MySQLNativeToolRecoveryTests.test_fingerprint_row_reader_bounds_memory_and_allows_custody_checks`:
  **1 passed** after reproducing the original memory failure.
- The same disposable runner with the native module's
  `MySQLNativeToolRecoveryTests.test_corrupt_archive_fails_before_replacement_and_correct_archive_is_held_once`,
  `test_native_restore_preserves_unrelated_database`,
  `test_unknown_native_replacement_cannot_retry_or_reopen`,
  `test_completed_native_restore_with_lost_ack_is_inspected_without_replay`, and
  `MySQLNativeToolRecordTests`: **8 passed** together in 124.461 seconds.
  This covers native plugin fields, removal of later tables/grants, unrelated-database
  isolation, exact held archive bytes, corrupt metadata, lost acknowledgement and
  restored ordinary plugin writes without source plugins or import replay.

There are **27 distinct passing focused checks** across these runs. A corrected
absolute-client-path version-output fixture also passed separately. Logs are retained
under `/private/tmp/brane-mysql-native-{process-custody,row-memory-before,row-memory-after,record-ack,record-ack-repaired,composed-final,version-final}-20261018.log`.
Earlier native invocations exposed an unsupported shared `connect-timeout` option and
fixture port/version-output assumptions; their diagnostic logs were preserved. Scoped
Ruff, formatting, `git diff --check`, and the four affected code/test directory structure
checks passed. No exhaustive suite, compatibility lock or release artifact was produced.

This completes the MySQL native recovery-adapter slice, not personal backup/recovery.
The full personal coordinator, required non-secret configuration, personal restore,
update integration and remaining providers' personal capture still need work. Oracle
and SQL Server still use custom exports. Native-tool availability, Windows execution,
large-database duration policy and the exact supported tool-version envelope need
integrated rehearsal and qualification. Physical-file ZIP64 remains the separate
streaming path from the preceding checkpoint. Public release is not authorized here.


### R&D checkpoint — SQL Server native schema data export and recovery, 2026-10-18

SQL Server now uses Microsoft's BCP native binary format through the existing
selected-adapter recovery interface. A standard ZIP64 envelope contains the table
exports and bounded catalog/history metadata. The private JSON row codec and its
64 MiB row limit are removed. Database bytes stream through private files; physical
artifact files remain in the separate ZIP64 archive described above. Application
services and ordinary plugins receive no SQL, native handles or additional authority.

This is a schema-scoped native data export, not a whole-server or whole-database
`.bak` backup. The current operator owns only Branespace's schema; replacing an entire
SQL Server database could rewind a cohosted ID namespace, which ADR-175 forbids.
Native BCP runs under the same schema-scoped operator. Full-database restore privileges
are not added. The current path retains the prior exact-current-catalog requirement;
restoring across later plugin layout additions still needs implementation.

Commands invoke an absolute BCP executable directly, without a shell. Passwords are
provided through private transient input rather than arguments or environment values.
The existing strict TLS/hostname policy is preserved. Output remains private; surfaced
failures contain only exit status and numeric native codes. Timed-out local children
are killed and reaped. This R&D profile admits BCP 18 and requires the captured exact
native tool version at restore. Missing tools and unsupported password input fail
before dispatch. No claim of malicious same-user isolation or Windows qualification
is made.

Preparation retains and hashes the exact archive before opening its closed member
roster. Native files are extracted by explicit known names, never general ZIP path
extraction. Replacement retains namespace exclusion, clears only admitted tables,
imports native rows with identities and NULLs preserved, restores identity counters,
checks constraints and deferred references, and verifies the complete fingerprint.
Separate BCP connections mean an interrupted replacement can be partial; it remains
closed and cannot automatically replay. A completed replacement with lost acknowledgement
can instead be confirmed by inspection. Empty tables remain explicit empty native
members without launching unnecessary BCP processes.

The real-interface loop found and fixed three current-schema defects before reaching
backup: mismatched foreign-key identifier lengths in scheduling and vector relations,
SQL Server predicate syntax in captured revision/command metadata, and inconsistent
Memory/vector text collations. Widened identifier declarations retain their original
value-length limits with database checks. The native path also needed BCP's own
identifier syntax and explicit READ COMMITTED isolation for restoration DDL after
snapshot validation. The challenge pass checked schema scope, ordinary plugin access,
partial replacement, lost acknowledgement, credential handling and file/row streaming.

Focused checks used SQL Server 2025 (17.0.5005.3), BCP 18.6.0002.1, Python 3.14 and
Microsoft ODBC 18 in disposable Linux amd64 containers under emulation. They had no
published ports or external network. Operator/runtime credentials were separate;
fixture administrator access only created and removed disposable databases and the
unrelated-schema sentinel. A vendor process crashed once before initialization;
its diagnostic was retained, its container removed, and the fixture runner now detects
startup exit promptly. This was not treated as successful product evidence.

Commands and outcomes:

- `python -B -m unittest -v` with
  `tests.integration.substrate.restore.sqlserver.test_native_tools.NativeSQLServerProcessTests`,
  `tests.integration.substrate.restore.custody.test_restore_intent`,
  `tests.integration.substrate.restore.custody.test_history_anchor.HistoryAnchorTests.test_shared_reader_blocks_restore_and_closed_anchor_blocks_old_handle`,
  `tests.architecture.application.test_backup_storage_boundary`, and
  `tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_data_layer_does_not_import_app_bootstrap_or_surfaces`:
  **17 passed** in 1.665 seconds.
- The disposable `/private/tmp/brane-run-native-sqlserver-bcp-diagnostic.py` runner,
  using `SQLServerNativeToolRecoveryTests` from the new native-tool module:
  `test_corrupt_archive_fails_before_replacement_and_correct_archive_is_held_once`,
  `test_native_restore_preserves_an_unrelated_schema`,
  `test_completed_restore_with_lost_ack_is_inspected_without_replay`, and
  `test_partial_native_import_keeps_runtime_closed_and_cannot_retry`:
  **4 passed** in 95.472 seconds.
- The same runner with `test_native_plugin_fields_restore_without_plugin_sources`,
  `test_unknown_native_replacement_cannot_retry_or_reopen`, and
  `test_replacement_and_cleanup_failure_preserve_unknown_custody`:
  **3 passed** in 72.956 seconds. Plugin records were read through the normal typed
  interface with document fallback disabled.
- `test_native_rows_preserve_computed_values_unicode_nulls_and_large_binary` passed
  individually in the earlier diagnostic run, including a 2 MiB binary value,
  computed values, Unicode, NULL/empty values, decimals and a non-unit identity step.
  That run's separate complete-restore case exposed the isolation defect corrected
  before the four-case run above; the earlier batch is not described as all passing.
- Scoped Ruff, `git diff --check` and structure checks passed. Native tests used a
  temporary current-schema catalog profile; no canonical profile was regenerated.

This remains R&D, not complete personal backup/recovery or release qualification.
Personal capture for the remaining adapters, required non-secret configuration,
manifest coordination, explicit personal restoration, update integration, restoration
across later SQL Server plugin layouts, native Windows/macOS tool operation and
large-database duration/storage qualification remain pending. Oracle still uses its
custom logical database export. Actual homes, user databases, running Core, release
pins and public/staging artifacts were untouched. Owned fixture containers and their
generated credentials were removed.

### R&D checkpoint — Oracle native Data Pump feasibility, 2026-10-18

The native database export plus separate streaming ZIP64 file archive remains the
approved shape. Oracle's last custom database row codec is not yet replaced. This
checkpoint establishes the vendor mechanism before connecting it to Core's exact
history, native exclusion, dynamic catalog and personal recovery interfaces.

The new opt-in `tests.integration.substrate.restore.oracle.test_data_pump_feasibility`
uses `DBMS_DATAPUMP` in table mode, with an exact schema/table filter and one captured
SCN. It requires a DBA-provisioned Oracle DIRECTORY and separate generated owner and
runtime users. The owner receives its own-schema DDL permissions, scoped directory
READ/WRITE and execution of `DBMS_FLASHBACK`; neither full-database Data Pump roles
nor `CREATE ANY DIRECTORY` are granted. The ordinary runtime has no backup-directory
permission. Database administrator access only creates/removes the disposable fixture.

The scenario exports native float32 vectors (including signed zero/subnormal stored
values), an IVF index, foreign keys, exact decimals, Unicode, identity counters and a
2 MiB synthetic BLOB. It streams the native dump out through BFILE reads and back
through a connection-owned UTL_FILE handle. Native file transfer neither creates a
business-data BLOB row nor stores an open file handle in process-global package state.
The 32,767-byte UTL_FILE write size is a native per-call buffer bound, not an archive
size limit. Physical application files remain in their separate ZIP64 archive.

The test distinguishes job completion from client lifetime. A completed export can
be reattached and inspected; a detached import continues on the server. Reconnecting
observes that same job without a second START_JOB or incrementing its restart count.
The future adapter must retain exact native job identity and establish terminal state
before cleanup, catalog verification or reopening runtime. A terminated local client
alone cannot establish that a server-side replacement stopped.

Failure evidence informed the probe. The image's prebuilt memory settings exceeded a
2 GiB container limit; a newly owned fixture with reduced SGA/PGA settings ran without
changing the existing `oracle-free` container. Directly binding the synthetic 2 MiB
BLOB closed the thin-driver connection; chunked native LOB writes succeeded. This is
an isolated driver/fixture observation, not a general fix or a new application limit.
Oracle's verification-only operation can remove its master table despite KEEP_MASTER.
VERIFY_ONLY and VERIFY_CHECKSUM are mutually exclusive. A COMPLETED state and zero
job error count did not by themselves reject the altered-dump probe. The passing
scenario explicitly selects SHA-256 and retains both work-in-progress and error
diagnostics. Core's retained archive digest remains required independently of any
native utility's success status.

Commands and outcomes:

- `/private/tmp/brane-run-oracle-data-pump-test.py` invoked
  `python -B -m unittest -v tests.integration.substrate.restore.oracle.test_data_pump_feasibility`
  with a fresh disposable Oracle 26ai Free container (server 23.26.3.0.0),
  Python 3.14 and python-oracledb 26.0.1: **1 integrated native scenario passed**
  in 137.021 seconds. The corrected scenario includes the altered-dump rejection,
  exact restore, preserved IVF index/identity counters, separate-schema sentinel,
  no runtime directory grant and reconnect without native job restart.
- Earlier direct API probes established the native round trip. Two later
  corruption probes failed their expected rejection assertion with incomplete
  status/parameter handling; they are not counted as passing. Their local logs
  remain under `/private/tmp/brane-oracle-data-pump-test-20261018.log` and
  `/private/tmp/brane-oracle-data-pump-test-status-20261018.log`. The passing run is
  `/private/tmp/brane-oracle-data-pump-test-wip-20261018.log`.
- Scoped `ruff check --no-cache`, `ruff format --check --no-cache`, the skill's
  structure checker for `tests/integration/substrate/restore/oracle`, and
  `git diff --check` passed. No product or qualification suite was run.

The fixture published a random loopback-only port; it did not use network
isolation. Its test-only memory changes affected only the newly created container.
Owned containers, generated accounts and transient credentials were removed.

The challenge pass reviewed native job survival, corruption before replacement,
ordinary runtime grants, a cohosted namespace sentinel, exact scalar/vector/sequence
readback and transfer buffering. No Core storage adapter, schema profile, application
runtime, actual home/database, release pin or staging/public artifact changed here.
This is vendor feasibility evidence, not the complete Oracle adapter or release
qualification. Next work is the controlled Data Pump adapter integration, including
unknown-job reconciliation, dynamic plugin/vector catalog restoration and directory
configuration. Personal backup coordination, non-secret configuration capture,
restoration and normal-update integration remain unfinished.

Primary references: [Oracle DBMS_DATAPUMP](https://docs.oracle.com/en/database/oracle/oracle-database/26/arpls/DBMS_DATAPUMP.html),
[Oracle import verification parameters](https://docs.oracle.com/en/database/oracle/oracle-database/26/sutil/parameters-available-command-line-mode-import-oracle-data-pump.html),
and [python-oracledb LOB semantics](https://python-oracledb.readthedocs.io/en/latest/api_manual/lob.html).

### R&D checkpoint — Oracle Core uses native Data Pump archives, 2026-10-18

The Oracle adapter now writes a native Data Pump dump, replacing its custom JSON
row archive. `branespace-oracle-datapump-v1` contains `core.dmp` and bounded catalog,
identity-counter and provenance metadata in a streaming ZIP64 envelope. Application
files remain in the separate streaming ZIP64 archive implemented earlier. The
1 MiB buffer is a transfer chunk, not a file-size limit. The Oracle metadata parser
retains a separate 16 MiB bound; ordinary archive payload bytes are streamed.

This uses the existing typed storage recovery boundary. Driver calls, SQL, native
file transfer and Data Pump job handling remain under `data_layer/oracle`. The
optional `backup_directory` destination coordinate names a DBA-provisioned Oracle
DIRECTORY dedicated to this Core schema. The schema owner needs scoped READ/WRITE
and `DBMS_FLASHBACK` access; the ordinary runtime must have neither directory grant.
The application does not create server directories, receive full-database Data Pump
roles, or restore another application's schema. Physical RMAN recovery of an entire
cohosted database is outside this same-instance application recovery operation.

Capture holds the existing writer/DDL barrier, exports this admitted owner's tables
at one SCN, streams the dump through BFILE, retains its hash and rechecks the exact
source fingerprint. Preparation holds a private copy of the retained archive,
validates the closed member inventory and current fixed/dynamic schema recipes,
streams the dump back through a connection-owned UTL_FILE handle, then runs native
verification before replacement. UTL_FILE's 32,767-byte write bound is per call.
There is no replacement row codec or database row containing the archive.

Each native operation has an exact job name derived from retained backup identity.
Replacement dispatches once. Native status includes both error and work-in-progress
records; an eventual COMPLETED state cannot erase an earlier failure. Interrupted
export/verification cleanup cancels only its own read-only job and removes only
its own temporary files. An entered replacement is not cancelled, restarted or
replayed by that cleanup path. Its uncertain outcome leaves admission closed.
A new recovery lease may inspect an already completed replacement without START_JOB;
only exact catalog, row, counter and history confirmation can establish success.

The native round trip exposed three concrete fidelity issues:

- Data Pump adds a final line ending to PL/SQL trigger definitions. Catalog
  normalization now removes only trailing CR/LF, preserving source tokens and
  interior text. Generated expression-column names are normalized per index and
  position; Oracle reuses those hidden names across different tables.
- Two anonymous primary/unique constraints could cause native import to reuse a
  reverse-order index and omit the original forward-order index. Their fresh-schema
  definitions now name the constraints explicitly, preserving both access orders.
  No existing database or canonical recovery profile was migrated or repinned.
- Native import can reconstruct identity counters from rows and lose reserved
  cache gaps. The adapter validates and restores the captured high-water marks,
  then requires the existing exact fingerprint. Inspection after a lost acknowledgement
  does not repeat data replacement or counter changes. Existing invalid view/trigger
  definitions are recompiled before verification; their source is not rewritten.

Focused commands and observed results (Python 3.14, python-oracledb 26.0.1,
Oracle 26ai Free server 23.26.3.0.0 in newly owned disposable containers):

- `python -B -m unittest -v tests.integration.substrate.restore.oracle.test_native_data_pump.OracleNativeDataPumpTests.test_exact_archive_custody_and_once_only_replacement`:
  **1 passed in 135.725 seconds**. This verifies exact restoration, changed archive
  bytes rejected before mutation, held bytes surviving pathname replacement and a
  refused second replacement dispatch.
- The same class's `test_completed_replacement_is_inspected_without_replay` and
  `test_failed_export_cleans_only_its_readonly_job_and_preserves_source`:
  **2 passed in 142.047 seconds**. The former loses the acknowledgement after native
  import and counter restoration, then confirms through a fresh recovery lease with
  native job dispatch forbidden. The latter injects export interruption and verifies
  no remaining job/dump and an unchanged exact source fingerprint.
- `python -B -m unittest -v tests.integration.substrate.restore.oracle.test_record_archive.OracleRecordArchiveTests.test_backup_restore_preserves_native_fields_without_plugin_sources`:
  **1 passed in 273.196 seconds**. Native plugin field tables, relationships and
  values, including empty CLOB versus null, survive replacement without plugin files;
  the new history closes admission for the old provider.
- `python -B -m unittest -v tests.integration.substrate.restore.native_vectors.test_oracle.OracleIndexedArchiveTests.test_native_ivf_vectors_and_catalog_survive_actual_replacement`:
  **1 passed in 117.141 seconds**. A real provisioned 768-dimensional layout with
  16 vectors and an IVF index is exported, its vectors are deleted, then the native
  dump restores exact vector bytes and the complete admitted dynamic catalog. The
  fixture first corrected its dimension assumption and reused the existing snapshot
  transaction; those two failed fixture runs are not counted as product evidence.
- `python -B -m unittest -v tests.integration.substrate.restore.oracle.test_vector_archive.OracleVectorArchiveTests.test_exact_vectors_and_lexical_terms_survive_native_replacement tests.integration.substrate.restore.oracle.test_native_data_pump.OracleNativeDataPumpTests.test_entered_unknown_replacement_stays_closed`:
  **2 passed in 350.816 seconds**. Native variable-width float32 vectors and lexical
  terms are restored after synthetic deletion, newer work is not replayed, and an
  entered uncertain replacement cannot be dispatched twice or reopen admission.
- `python -B -m unittest -q tests.unit.substrate.storage.test_oracle_archive_vectors tests.unit.substrate.storage.test_oracle_native_archive tests.integration.substrate.restore.oracle.test_startup.OracleConnectionIdentifierTests`:
  **19 passed in 0.621 seconds**. These cover exact float32 bits/dimensions, bounded
  stream reads, closed archive members, counter validation, job failure/no-replay,
  scoped directory access, inert destination parsing and sanitized numeric errors.
- `python -B -m unittest -v tests.architecture.application.test_backup_storage_boundary tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_data_layer_does_not_import_app_bootstrap_or_surfaces`:
  **6 passed in 1.193 seconds**.

Failure evidence and remaining scope are explicit. One earlier isolated import
reported ORA-39002 with native master state FAIL and zero job error count; its cause
was not established. Later exact restoration and lost-acknowledgement checks passed,
but they do not explain that failure. Numeric native code chains and native phases
are now retained without SQL, credentials or message contents. A later two-test batch
printed success for `test_restoration_history_and_no_replay`, then hit its overall
480-second runner deadline during `test_entered_unknown_replacement_stays_closed`.
That interrupted result is not a pass; the same unknown-replacement scenario later
passed in the fresh-fixture batch recorded above. The earlier container showed
substantial memory-pressure events and no OOM kill; this is observed contention,
not proof of the timeout's cause. The runner removed that container and its generated credentials.
The record restore above used a fresh fixture, without changing the existing user
`oracle-free` database.

The current adapter still uses the existing bounded 300-second operation budget.
Large-database duration, cancellation and operator-configurable budgets need their
own focused treatment; these results do not qualify enterprise-scale backups.
Windows file/native transport, personal capture wiring for every provider,
non-secret configuration capture, matched database/file manifest coordination,
restoration UI and normal update integration remain separate open work. No release qualification, canonical
profile regeneration, source repinning or public/staging deployment is performed.

The final challenge pass covered scoped job/file cleanup, persistent native jobs,
exact catalog/row/counter restoration, native IVF data, plugin fields, held archive
bytes and failure admission. Scoped Ruff checks and formatting passed for all 14
changed Python files. The structure checker passed for the Oracle adapter and the
affected test directories; `git diff --check` and the changed-file secret-pattern
check passed. No exhaustive suite ran. Both owned fixtures and their transient
credentials were removed; the main development checkout and existing user database
were left unchanged. All source changes remain on the private R&D branch.

### R&D checkpoint — personal native capture composition (2026-10-18)

This implements the next part of the already accepted ADR-175 personal recovery
boundary; it is not release qualification or a finished Backup/Restore UI.
`app/services/backups/personal.py` now composes the selected provider's typed
`PersonalCoreStorageBackup` port with the physical-file ZIP64 archive and exact
non-secret boot configuration. The native/update owner may supply its existing
live maintenance custody, avoiding a nested runtime lock. The host does not import
SQL, a driver or a concrete database adapter, select another database, stop a
process or restore data. An unsupported adapter fails before anchor enrollment or
output creation. The archive custody implementation remains POSIX-only; another
host now receives an explicit unsupported result before enrollment.

The first capture stages the existing independent history anchor and asks the
selected adapter to acknowledge that exact enrollment. A lost enrollment
acknowledgement reuses its original intent. Both native database exclusion and
host maintenance remain held while the returned database snapshot, referenced
physical files, deletion exclusions, retained history and configuration are bound
into one manifest. The configuration artifact contains only the exact storage
binding and its adapter-validated non-secret destination coordinates. It does not
walk or copy arbitrary configuration, credential values, history-anchor state or
runtime registrations. Connection credential references remain references.

The shared archive helper now prepares a manifest separately from publishing it;
managed backup uses the same unchanged capture checks. Manifest schema 2 binds an
optional configuration artifact: personal capture requires one, whereas existing
managed capture continues with its separate configuration custody. There is no
legacy manifest migration. A personal manifest written while capture is active is
only a candidate. The independent anchor retains its completion receipt only
after the adapter's context exits successfully. A failed exit therefore cannot
make that candidate a completed backup. If acknowledgement is lost after receipt
publication, exact readback identifies the completed capture without recapturing
or overwriting its path.

Focused verification on the final source:

- `python -B -m unittest -q tests.integration.substrate.restore.custody.test_backup_configuration tests.integration.substrate.restore.custody.test_personal_backup.PersonalBackupTests tests.integration.substrate.restore.custody.test_backup_archive tests.architecture.application.test_backup_storage_boundary`:
  **26 passed in 0.190 seconds**. The host contract tests hold real maintenance and
  anchor locks, archive and restore a 2.2 MB physical file, preserve exact selection,
  reject changed configuration, missing files and inconsistent database evidence,
  and exercise lost enrollment/receipt acknowledgements. They also reject active
  runtimes, expired custody, unsupported hosts/adapters, linked or modified boot
  artifacts, alternate anchors and reuse of an existing output directory. The
  synthetic database port in those tests is not native database evidence.
- `python -B -m unittest -v tests.integration.substrate.restore.custody.test_personal_backup.PostgreSQLPersonalBackupTests`:
  **1 passed in 2.105 seconds** under the disposable PostgreSQL runner. This uses
  real selected-provider initialization and composition, a real message stored in
  the chosen database, PostgreSQL 17.11 native export, exact destination/configuration
  binding, retained completion readback and subsequent ordinary history admission.
  Only utility process transport is adapted to the owned container. No managed
  namespace is created. Message bodies are database content, so this native case
  has an empty physical-file roster; it does not establish native attachment coverage.
  The earlier composition run passed in 2.531 seconds before the unsupported-host
  check was added. Both owned fixtures and generated credentials were removed.

The challenge pass covered partial publication, source changes, lock lifetime,
credential/configuration scope, context-exit failure and unsupported hosts. It found
that a linked configuration artifact exposed a raw filesystem error; that failure
now becomes a typed unavailable result. It also added the early host-support guard.
Scoped Ruff, formatting, structure and diff checks accompany this change. No
exhaustive verifier, canonical profile, compatibility lock or release artifact was
run or regenerated.

Remaining work is material: the ordinary CLI still exposes its older SQLite-only
snapshot workflow, and neither the UI nor normal updates invoke this new coordinator.
Personal typed capture is wired only for PostgreSQL; the other native adapters still
need that wrapper. PostgreSQL's native object-reference validator currently accepts
its existing text/input/business-record contracts and refuses unsupported references;
attachment/artifact coverage must be extended and exercised before a general user
backup claim. Existing roster/count bounds and native operation deadlines also need
scale treatment. Personal restore/configuration recovery, full disposable integrated
rehearsal and Windows archive custody remain open. These tests do not demonstrate
an automatic update recovery route. The real development home/database and main
checkout were not changed.

### R&D checkpoint — selected MySQL personal backup (2026-10-18)

The selected MySQL factory now exposes the existing `PersonalCoreStorageBackup`
port. Its personal wrapper uses the existing native `mysqldump` export, catalog
verification and history/object capture. All SQL, native tools and credentials
remain in the MySQL adapter. It enrolls the exact host-staged anchor under the
initialization lock and the normal transactional writer gate, verifies the
selected provider revision and ordinary runtime privileges, and refuses an
already enrolled managed namespace.

Capture holds the initialization/DDL lock and the same gate used by ordinary
writers on a separate control connection. Native export reads a coherent snapshot
while those locks remain held through the host's configuration, physical-file and
manifest capture. The lease checks its original thread, initialization lock and
transaction scope during capture and again after the host finishes. An exit failure
cannot reach the coordinator's completion receipt. It neither changes database
choice nor gives personal backup authority over a managed-service lifecycle.

The first real edited-command rehearsal found an existing gap: the MySQL backup
validator only admitted managed queued-command ownership and rejected a valid
personal command with `Backup input content belongs to another authority.`
The validator now follows the existing personal command contract too. It requires
the canonical local identity to match the private conversation owner, rejects
conflicting managed origin records or captured-origin events, reads the correct
selected-database content schema, and checks each historical revision using its
owner's existing transition rules. A local actor label alone is insufficient.
No command is dispatched, granted access, retried or replayed by this change.

Observed focused commands and results in disposable TLS MySQL fixtures:

- Initial reproduction:
  `python -B -m unittest -v tests.integration.substrate.restore.mysql.test_personal_backup.MySQLPersonalBackupTests.test_capture_excludes_writers_and_schema_changes_and_retains_native_archive tests.integration.substrate.restore.mysql.test_personal_backup.MySQLPersonalBackupTests.test_pending_personal_commands_and_edits_are_captured_without_replay`:
  **one passed and one failed in 16.343 seconds**, establishing the personal
  command ownership gap above. The native export and database/DDL exclusion case passed.
- After correction, the five then-present tests in
  `tests.integration.substrate.restore.mysql.test_personal_backup.MySQLPersonalBackupTests`:
  **5 passed in 35.154 seconds**. These exercise actual selected-provider setup,
  real native export and matching host configuration, excluded concurrent writers
  and schema maintenance, wrong revision/history and managed-namespace rejection,
  interrupted export with released locks, edited queued commands remaining pending,
  and actual loss of the control transaction preventing a completion receipt.
- After the final challenge case was added:
  `python -B -m unittest -v tests.integration.substrate.restore.mysql.test_personal_backup.MySQLPersonalBackupTests.test_pending_personal_commands_and_edits_are_captured_without_replay tests.integration.substrate.restore.mysql.test_personal_backup.MySQLPersonalBackupTests.test_personal_command_with_managed_lineage_cannot_publish_backup`:
  **2 passed in 16.668 seconds**. The latter adds a conflicting managed-origin event
  to the disposable database and confirms the backup is refused before manifest
  publication. These runs cover six distinct native scenarios; one success case
  was repeated after extracting its shared fixture.
- `python -B -m unittest -q tests.architecture.application.test_backup_storage_boundary tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_data_layer_does_not_import_app_bootstrap_or_surfaces`:
  **7 passed**. Scoped Ruff, formatting, directory/line structure, changed-file
  secret-pattern and `git diff --check` checks also passed.

The native fixtures use existing test-only Docker utility transport and a disposable
catalog profile, without repinning canonical release profiles. Their generated
databases, users, containers and credentials are removed by the runner. The challenge
pass covered control/DDL exclusion, transaction-loss publication, selected history,
personal versus managed command ownership and failure cleanup. No exhaustive suite,
release artifact, qualification or public deployment ran; the real development home
and main checkout were not changed.

This adds MySQL to PostgreSQL's personal capture path. SQLite, Oracle and SQL Server
still need their personal wrappers; this checkpoint does not make a generic backup
CLI/UI or personal restoration available. Native attachment/artifact reference
coverage, scale/deadline treatment, Windows archive custody and normal-update
integration remain open as recorded above. Existing native restoration tests were
not rerun here: the new work captures a backup and does not implement personal
replacement or demonstrate its complete recovery route.

### R&D checkpoint — native SQLite database archive (2026-10-18)

The SQLite adapter now has a native database-copy primitive and inert archive
verification, using Python's SQLite backup API. A separate `BEGIN IMMEDIATE`
control transaction excludes ordinary writers and DDL while the read connection
supplies a coherent native copy. Capture retains that exclusion through the
caller's context; source replacement, lost transaction custody, expired deadlines
or failed exit cannot be reported as a completed snapshot. Opening this path
observes the existing DELETE journal policy without silently converting a WAL
source. The host remains responsible for personal process maintenance and the
independent history anchor; this primitive does not admit a managed namespace.

The source and copy must have the exact selected identity/history, current
migration ledger and shipped native schema. Plugin record tables are accepted by
canonical preparation receipts and their exact definition digests, including
retained pending preparation; a name prefix grants nothing. Native integrity and
foreign-key checks, streamed row fingerprints, event head and the actual
`sqlite_sequence` high-water values bind the copied database. The implementation
builds the fixed catalog from the shipped migrations in an isolated in-memory
schema; it never executes archive-supplied SQL or loads a plugin to verify it.

Database pages are copied through the native API. File hashing uses bounded
1 MiB buffers; there is no database-file size cap in this primitive. Private,
exclusive archive creation, held descriptors, source/destination identity checks,
readback and file/directory synchronization precede success. Existing files,
symlinks and hardlinks are not overwritten. FIFO input is rejected without
waiting for a writer. Cancellation may leave an owned partial native file, but
no successful artifact or completion manifest is returned from the failing call.

Focused evidence in disposable homes only:

- Initial native-copy scenario completed export and matching fingerprint readback,
  then exposed a test-fixture mistake: `events` does not use SQLite AUTOINCREMENT.
  The corrected scenario uses the real `memory_corpus_retentions` allocator with
  a high-water value above its existing rows; no implementation change was needed
  for native counter preservation.
- `python -B -m unittest -v tests.integration.substrate.restore.sqlite.test_archive`
  passed the first **8 tests in 4.939 seconds**, then the expanded **11 tests in
  7.174 seconds**. These runs covered actual backup, competing writer/DDL
  exclusion, changed bytes/history/schema, plugin table preparation, existing
  paths, cancellation, source-lock loss, deadlines, destination replacement and
  directory privacy loss.
- After the journal-policy and special-file review corrections,
  `python -B -m unittest -v tests.integration.substrate.restore.sqlite.test_archive tests.integration.substrate.restore.native.test_history.SQLiteStorageHistoryTests`
  passed **42 tests in 24.890 seconds** (13 native archive and 29 existing history
  scenarios). The FIFO check uses a three-second subprocess timeout, so a
  regression cannot indefinitely hang this check.
- `python -B -m unittest -q tests.architecture.application.test_backup_storage_boundary tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_data_layer_does_not_import_app_bootstrap_or_surfaces`
  passed **7 tests in 0.914 seconds**. Scoped Ruff and directory/source-line
  structure checks passed for both affected adapter directories and the new
  test directory.

This is an adapter foundation, not a completed user backup/recovery workflow.
SQLite still needs the `PersonalCoreStorageBackup` composition, exact physical
object roster, retained review/deletion continuity, and explicit restoration
integration. The existing CLI/UI still uses the earlier local snapshot path.
Windows archive custody, general large-database timing and release qualification
were not exercised. The current 300-second snapshot budget and inherited
256-table fingerprint roster remain bounded R&D profile limits; neither is a
claim of unrestricted database-scale support. The real dev home and selected
database were not used or modified. No release artifacts, compatibility locks
or canonical evidence were regenerated.


### R&D checkpoint — selected SQLite personal capture (2026-10-18)

The selected SQLite factory now exposes `PersonalCoreStorageBackup`. The existing
personal coordinator captures the native database archive, referenced physical
files in streaming ZIP64, non-secret configuration and retained review through
that port. The adapter retains native exclusion until capture exits; the host
retains its completed manifest receipt only afterward. Repeated backups reuse the
same enrolled history and capture a new event head. This implements the approved
capture boundary without introducing a second data store or loading plugin code.

The SQLite file roster now recognizes independently owned artifact versions as
physical files. Messages, pending command bodies and plugin business documents
remain in the native database archive. Shared physical content is copied once
while preserving both resource references. Metadata must name the exact canonical
artifact version; matching only its artifact and digest was insufficient. A
challenge test demonstrated that omission before the version check was corrected.
A missing physical file prevents completion instead of silently omitting it.

Personal queued, function-tool, routing and steering content use their existing
contracts. The real hosted worker rehearsal exposed an inherited queue-only
assumption that rejected a held steering message. The correction uses the current
personal transition validator and steering parser, including the exact target
conversation. The rehearsal now preserves both a completed steering input and a
held later input without replaying either. Initial fixture errors (uninitialized
restore objects directory and the wrong hosted fixture shutdown owner) were fixed
before treating those scenarios as implementation evidence.

Retained review captures unresolved work and content-free deletion facts. The
SQLite exclusion projection has native foreign keys and append-only triggers;
canonical publication, idempotent readback and later capture preserve its exact
history. Missing projection rows are rejected. This tests the adapter's continuity
primitive, not a completed personal restore or restored-runtime read path.

Focused evidence, using only disposable homes:

- `python -B -m unittest -v tests.integration.substrate.restore.sqlite.test_personal_backup tests.integration.substrate.restore.sqlite.test_steering_backup tests.integration.substrate.restore.sqlite.test_archive tests.architecture.application.test_backup_storage_boundary tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_data_layer_does_not_import_app_bootstrap_or_surfaces`
  passed **31 tests in 21.659 seconds**: 10 personal capture scenarios, one real
  hosted worker/steering scenario, 13 native archive scenarios and seven architecture
  checks. The physical-file scenario round-tripped 4 MiB + 256 bytes, with two
  owners and one archived object. It is not a new multi-gigabyte scale rehearsal.
- Scoped `ruff format --no-cache` and `ruff check --no-cache` passed for the nine
  affected Python files. The skill's read-only structure checker passed separately
  for SQLite runtime (14 source files), domain records (9), governance migrations
  (12), and SQLite restore tests (4), with interpreter caches excluded by its
  existing default policy. `git diff --check` passed.

The public personal backup/recovery CLI and UI, explicit restore composition and
update integration remain unfinished. Oracle and SQL Server still need their
personal capture wrappers. Windows archive custody and broad scale qualification
remain open. The inherited 10,000-reference/retention, 256-table and 300-second
bounds are still R&D limitations. The ordinary artifact import path also retains
its separate 16 MiB limit; a streaming backup does not by itself remove that
upstream ingestion limit. No live dev data, main-checkout files, release artifacts,
compatibility locks or canonical release evidence were changed.

### R&D checkpoint — personal Oracle and SQL Server capture (2026-10-18)

Oracle and SQL Server now expose the existing `PersonalCoreStorageBackup` port.
They reuse Data Pump and native BCP archives respectively, with no SQL or native
connections exposed to the host coordinator. The adapters retain the ordinary
writer gate and schema-maintenance exclusion until database, configuration and
physical-file capture exit. Exact selected revision, enrolled history, runtime
privileges and personal ownership remain required; managed namespaces keep their
separate lifecycle. A lost lock or failed export cannot retain a completed backup.

Personal queued and steering command bodies use their existing relational content
and transition contracts. The native object rosters now distinguish canonical local
ownership from managed capture lineage, preserving edited pending commands without
replay and rejecting conflicting managed origins. Physical artifact graph coverage
in these two adapters is still a separate unfinished slice.

The SQL Server rehearsal reproduced two lock interactions. Table-form BCP export
blocked behind the held writer gate; snapshot-isolated `queryout` now reads the
committed table version. A real uncommitted change produces the same exported bytes
as the committed baseline. Admission also used an ineffective `NOWAIT` table hint;
explicit `SET LOCK_TIMEOUT 0` now makes gate acquisition nonblocking and restores
the previous session timeout before the transaction body or after rejection. This
follows [SQL Server's table-lock guidance](https://learn.microsoft.com/en-us/sql/t-sql/queries/hints-transact-sql-table?view=sql-server-ver17#nowait).

Focused disposable evidence:

- `/private/tmp/brane-run-native-sqlserver-bcp.py` ran
  `tests.integration.substrate.restore.sqlserver.test_personal_backup`,
  `tests.integration.substrate.restore.sqlserver.test_native_tools.NativeSQLServerProcessTests`
  and `tests.integration.substrate.restore.sqlserver.test_native_tools.SQLServerNativeToolRecoveryTests.test_native_rows_preserve_computed_values_unicode_nulls_and_large_binary`:
  **13 passed, one admission error, 122.063 seconds**. After the admission correction,
  the exact capture/exclusion, snapshot-export and writer-custody-loss scenarios
  passed **3/3 in 57.490 seconds**. These runs cover 14 distinct scenarios, including
  native Unicode, NULL, computed-value and 2 MiB binary round-trip behavior.
- `/private/tmp/brane-run-oracle-personal-backup.py` ran
  `tests.integration.substrate.restore.oracle.test_personal_backup`:
  **3 passed, three fixture errors, 478.670 seconds**. Native capture completed;
  the fixture incorrectly tried to close a history wrapper instead of its concrete
  pooled adapter. After correcting that cleanup helper, only the interrupted
  failure-recovery, edited-command and successful-capture checks were rerun:
  **3/3 passed in 282.463 seconds**. All six distinct personal scenarios now pass
  across those runs, including history/revision mismatch, managed-namespace
  refusal, conflicting command lineage and lost-writer completion rejection.
- `python -B -m unittest -q tests.architecture.application.test_backup_storage_boundary tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_data_layer_does_not_import_app_bootstrap_or_surfaces`:
  **7 passed in 1.078 seconds**. Scoped Ruff, formatting, six directory/source-line
  structure checks, changed-file credential-pattern scan and `git diff --check`
  passed. The Oracle fixture-only correction also passed Ruff and formatting.

SQL Server 17.0.5005.3 ran with strict TLS in a network-isolated fixture; Oracle
23.26.3.0.0 used explicit loopback TCP in its own container. The runners removed
only their generated containers and users. The user's `oracle-free`, real dev home
and main checkout were untouched. No qualification, canonical repinning, release
artifacts or public deployment ran.

All five adapters now have a personal native-capture entry point. This does not
complete personal restoration or the public backup/recovery CLI/UI. Non-SQLite
physical artifact coverage, broad scale/deadline treatment, Windows archive custody
and normal-update integration remain open. The inherited 10,000-reference,
256-table and 300-second bounds remain R&D limitations; the streamed physical-file
archive has no 1 MiB per-file limit. Native restoration was not rerun in this slice,
except for the SQL Server native utility round trip listed above.

### R&D checkpoint — physical files with native personal backups (2026-10-18)

PostgreSQL, MySQL, Oracle and SQL Server now include physical artifact references
in their personal native-backup inventories, using the same canonical ownership
and exact artifact-version checks as SQLite. The native database archive contains
messages, pending command bodies and plugin business records. Physical bytes go
to the existing streamed ZIP64 archive; two independently owned artifacts with
identical content retain two references and one physical copy. No schema, storage
port or archive format changed.

The closest-interface scenario imports two real synthetic artifacts, saves an
inert queued message with an attachment through the ordinary pending-input store,
creates the native database backup plus file archive, reopens the selected storage,
and restores the physical file into a disposable home. It checks exact bytes and
that the command remains pending. A separate challenge inserts captured attachment
metadata naming another version; the adapter must reject it before completing a
backup. This does not submit or replay a message.

The first PostgreSQL run rejected the artifact graph with an unsupported-reference
error. After adding the artifact inventory, the queued-attachment scenario exposed
a separate inherited text-only command restriction. PostgreSQL and MySQL now use
the same existing personal command parsers and transition validators as the other
adapters, including steering target ownership. This permits legitimate attachment
commands while preserving canonical command and revision validation.

Focused evidence, with real native database tools and disposable fixtures only:

- `/private/tmp/brane-run-native-postgresql.py tests.integration.substrate.restore.custody.test_personal_backup.PostgreSQLPersonalBackupTests`:
  **3 passed in 5.172 seconds**, after reproducing the unsupported-reference and
  text-only failures in separate initial runs.
- `/private/tmp/brane-run-mysql-native-tools.py` ran the exact-version challenge,
  physical-file round trip and edited pending-command cases in
  `tests.integration.substrate.restore.mysql.test_personal_backup.MySQLPersonalBackupTests`:
  **3 passed in 23.977 seconds**.
- `/private/tmp/brane-run-oracle-personal-backup.py` ran
  `tests.integration.substrate.restore.oracle.test_personal_backup.OraclePersonalBackupTests.test_attachment_metadata_must_match_the_exact_artifact_version`
  and `tests.integration.substrate.restore.oracle.test_personal_backup.OraclePersonalBackupTests.test_physical_artifacts_are_archived_once_and_restored_exactly`:
  **2 passed in 173.403 seconds**, using Oracle 23.26.3.0.0.
- `/private/tmp/brane-run-native-sqlserver-bcp.py` ran the corresponding two cases
  in `tests.integration.substrate.restore.sqlserver.test_personal_backup.SQLServerPersonalBackupTests`:
  **2 passed in 40.955 seconds**, using SQL Server 17.0.5005.3 with strict TLS.
  Two earlier disposable server starts exited before tests began; the second
  reported exit code 1 and `OOMKilled: false`. The initial diagnostic reader
  omitted stderr and was corrected. Available disk space and certificate timing
  were checked; the subsequent start succeeded without changing product code or
  TLS settings. The prior vendor startup failures remain unexplained and are not
  recorded as fixed. These are amd64 container checks on this Mac, not native
  Windows or release qualification.
- `python -B -m unittest -q tests.integration.substrate.restore.custody.test_personal_backup.PersonalBackupTests tests.architecture.application.test_backup_storage_boundary tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_data_layer_does_not_import_app_bootstrap_or_surfaces`:
  **18 passed in 0.967 seconds**. Scoped Ruff, formatting, eight affected-directory
  structure checks, changed-file credential-pattern scan and `git diff --check`
  passed. The final scope review checked physical-file ownership, exact version
  references, deduplication, relational command storage and the absence of replay.

The file round trip uses **4 MiB + 256 bytes**, not a new multi-gigabyte scale test.
The archive streams bytes without a 1 MiB per-file cap; 1 MiB is its copy buffer.
Artifact ingestion still has its separate 16 MiB bound. The inherited
10,000-reference, 256-table and 300-second capture bounds remain R&D limitations.
All five selected adapters now have physical artifact capture, but personal native
database restoration, the public backup/recovery CLI/UI, normal-update integration,
Windows archive custody and broad scale treatment remain unfinished. This slice
restored physical files, not the entire personal database. Each runner removed
only its owned fixture. The user's `oracle-free`, live dev home and main checkout
were untouched; no release artifacts, compatibility locks, canonical evidence or
public deployment were produced.


### R&D checkpoint — explicit personal SQLite native restoration (2026-10-18)

The selected-storage infrastructure now has a separate personal restoration port,
with an initial SQLite implementation. Personal ownership remains separate from
managed enrollment. The host coordinates the existing independent history anchor,
retained native database archive, streamed ZIP64 physical files and non-secret
configuration. The adapter alone owns native database replacement and canonical
history publication. No public CLI/UI or normal-update caller uses this new path yet.

The host prepares a complete safety capture of the current database/files and the
newer work/deletion review, closes runtime admission, and requires acknowledgment
of that exact review before replacement. SQLite validates the exact current
fingerprint again under its native exclusive lock, then uses its native backup API
to restore the database once. A canonical new-history receipt and deletion exclusions
precede file restoration and matching external/boot admission. A later observation
can settle a lost acknowledgment; it never dispatches replacement again. Preparing
or verifying an archive does not authorize restoration.

The concrete challenge found that existing SQLite private-conversation readers did
not consult retained restoration exclusions: a deleted conversation appeared after
restoring an older backup. Ownership, private metadata, pagination and message-relation
queries now apply the canonical exclusion set. A second restoration preserves that
set too. Initial native-target validation also incorrectly reused the archive-only
0600 rule; it now validates the existing database's custody in its private 0700
directory without changing the database file mode. Exclusive SQLite locking was
observed before and after the native backup commit with a competing native connection.

Focused evidence (the Python executable was the main checkout's `.venv/bin/python -B`;
all databases and physical files were disposable):

- `python -B -m unittest -v tests.integration.conversations.test_private_metadata.SQLiteMetadataTests tests.integration.conversations.test_personal_conversation_ownership tests.integration.substrate.restore.sqlite.test_personal_backup`:
  **24 passed in 16.810 seconds**. This covers the shared capture helper and existing
  private metadata/ownership paths.
- `python -B -m unittest -v tests.integration.substrate.restore.sqlite.test_personal_restore`:
  the initial expanded run was **15 passed, 4 errors in 19.952 seconds**. Ten of those
  were unintentionally rediscovered imported backup tests; the fixture import was
  corrected. The four synthetic fault checks needed an explicit event actor and the
  adapter's documented `CoreStorageUnavailable` result for injected I/O faults.
  The exact `test_intervening_database_write_requires_fresh_review`,
  `test_lost_history_ack_finishes_physical_files_without_replacement`,
  `test_lost_replacement_ack_is_observed_without_dispatching_twice` and
  `test_unconfirmed_replacement_stays_closed_and_is_never_retried` methods were rerun
  with the new object-verification challenge and
  `tests.architecture.application.test_backup_storage_boundary`: **11 passed in
  6.510 seconds**. The earlier five personal restore scenarios had passed, including
  the exact database/file round trip, deletion exclusion, bad review/corrupt ZIP,
  active-runtime refusal and final-acknowledgment reconciliation.
- `python -B -m unittest -v tests.integration.substrate.restore.sqlite.test_personal_restore.SQLitePersonalRestoreTests.test_native_exclusion_holds_across_database_replacement_commit tests.integration.substrate.restore.sqlite.test_personal_restore.SQLitePersonalRestoreTests.test_corrupted_native_archive_is_refused_before_database_replacement tests.integration.substrate.restore.custody.test_backup_objects`:
  **13 passed in 5.873 seconds**. The physical-file check captures, verifies and
  restores **1 GiB** with whole-file APIs disabled and measured Python allocation
  below **16 MiB**; it verifies the exact final hash and ZIP64 metadata. The archive
  verifier writes no home files and rejects changed content even with a valid ZIP CRC.
- `python -B -m unittest -v tests.integration.substrate.restore.sqlite.test_personal_restore.SQLitePersonalRestoreTests.test_second_restore_preserves_deletions_captured_by_the_first_restore`:
  **1 passed in 2.728 seconds**, including exclusion before private pagination.
- `python -B -m unittest -q tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_data_layer_does_not_import_app_bootstrap_or_surfaces tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_kernel_does_not_import_concrete_layers tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_sqlite_code_lives_only_in_data_layer`:
  **3 passed in 7.129 seconds**. Scoped Ruff, formatting, ten affected-directory
  structure checks and `git diff --check` passed. The combined runs establish
  **56 distinct passing focused cases**, not an exhaustive suite or qualification.

The final challenge also identified remaining runtime work: personal queue/turn and
browser-binding adapters still explicitly refuse restored history, and historical
SQLite deletion-cleanup candidates need the existing history cutoff treatment.
These deferrals prevent a complete restored-instance experience. They must be
resolved with current-history versus historical-work tests before the public
personal restore command or native UI is connected. The new service is an R&D
storage-level route, not a claim of an integrated usable restored desktop.

PostgreSQL, MySQL, Oracle and SQL Server personal restoration ports, Windows archive
custody, normal-update integration, the public backup/recovery experience and broad
scale/deadline treatment remain open. Existing 10,000-reference, 256-table and
300-second capture bounds and the separate 16 MiB artifact-ingestion bound remain;
the physical backup archive has no 1 MiB file-size cap. No other-provider native
restore, real dev home, main checkout, release qualification, repinning, public
deployment or user prompt replay was performed in this slice.


### R&D checkpoint — browser pairing after personal SQLite restoration (2026-10-18)

The selected SQLite binding adapter now admits fresh native-owner pairing after a
recognized personal restore. Canonically verified registration sequence determines
current-history eligibility within the same transaction as selection/history checks.
Historical registrations keep their original lifecycle facts but cannot renew,
approve pairing, consume the current active quota, enter current inventory or receive
last-use updates. Retained registration identities cannot be replayed as new grants.
Projection rebuilding retains all canonical history without making old keys current.
No wire contract, key algorithm, permission grant or new recovery authority was added.
The register, ADR-162/175 reciprocal clarification, existing exact companion and
security guidance record this consequence of the approved personal recovery boundary.

The initial disposable native-restore reproduction failed at the old blanket
`Restored browser authority is not admitted` guard. It now passes. A real coordinator
scenario performs ECDSA/HMAC pairing and signed renewal, captures the native SQLite
backup, revokes the binding, restores the older database, rejects the old key, pairs
a fresh key, and renews it again after coordinator restart. The other challenges
cover stale storage selections, collisions with historical registration identifiers,
current quota after rebuild, unchanged historical lifecycle and a forged current
projection pointing at an older event. The latter still fails before a new binding
can evade quota. All homes, keys and data were disposable; this was protocol-level
integration, not an interactive installed-desktop rehearsal.

Focused commands and outcomes (Python was the main checkout's `.venv/bin/python -B`):

- `python -B -m unittest -v tests.integration.substrate.restore.sqlite.test_personal_browser_recovery`:
  six scenarios pass across the focused runs. The first expanded run had four passes
  and two fixture errors: a missing constant import and a corruption fixture that
  violated native constraints before reaching the intended challenge. The exact
  `test_real_pairing_and_renewal_after_native_restore_and_normal_restart` and
  `test_current_projection_cannot_hide_from_quota_by_using_historical_event` methods
  were rerun after correcting the fixtures; each passed. Constraints were not disabled.
- `python -B -m unittest -v tests.integration.governance.authority.test_local_shell_browser_binding_store.LocalShellBrowserBindingStoreTests tests.integration.governance.authority.test_local_shell_browser_binding_store.SQLiteNativeBrowserBindingTests tests.integration.governance.authority.test_local_shell_browser_binding_coordinator.LocalShellBrowserBindingCoordinatorTests tests.architecture.application.test_backup_storage_boundary`:
  **44 passed in 22.868 seconds**.
- `tests.architecture.repository.test_project_metadata`: the six structural checks
  `test_adrs_have_valid_dates_core_sections_and_statuses`, `test_adr_references_resolve`,
  `test_current_decision_spine_contains_only_accepted_adrs`,
  `test_current_decision_spine_is_the_complete_accepted_corpus`,
  `test_cross_adr_amendments_have_reciprocal_metadata` and
  `test_normative_companions_are_exact_single_layer_and_status_bound`, plus the eight
  `AcceptedBrowserShellBindingAdrTests` checks and the identity/storage ADR check
  `test_restoration_keeps_external_admission_and_canonical_lineage_distinct`, passed.
  The first run exposed ADR-162's 300-line bound; consolidating its obsolete SQLite-only
  recovery paragraph kept the decision within that bound, and its exact check passed.
- In `shell/web`, `./node_modules/.bin/vitest run --environment jsdom src/bootstrap/trustedShellBootstrap.test.ts -t 'fresh explicit pairing replaces|bare renewal of a revoked binding|explicit pairing retains a valid sibling'`:
  **6 passed, 21 unselected**, 765 ms. Existing active-key recovery uses a new key only
  on an explicit trusted launch; a bare renewal cannot mint pairing authority.
- Scoped Ruff, formatting, three affected Python-directory structural checks and
  `git diff --check` passed. There are **65 distinct passing Python/architecture
  checks and 6 selected Shell checks**, not exhaustive or release qualification.

This closes the selected SQLite adapter's blanket browser-access refusal. The public
personal recovery command/native UI, queue/turn history separation, historical deletion
cleanup, other providers' personal restoration ports, Windows custody and normal-update
integration remain open. The final workflow review also identified an untested case:
a browser left with a pending registration whose commit was captured before restoration.
The active-key scenario above does not qualify that interrupted-pairing recovery path.
No real dev home, main checkout, other-provider native restore, public deployment,
release artifact or user prompt was changed or replayed.


### R&D checkpoint — personal SQLite turn history after restoration (2026-10-18)

Native backup/restore retains prior turns, including queued or running work. The
selected SQLite adapter now keeps those facts inspectable while selecting only
current-history work for mutation, worker claims, active-turn exclusion and session
active metadata. A derived, foreign-keyed history-transition column is checked
against canonical acceptance; native constraints prevent relabeling a historical
turn or mutating it into current work. One current active turn per conversation
remains enforced. No prior state is rewritten as cancelled, held or completed.
The existing idle proof includes the derived history column in its candidate
fingerprint. Canonical validation still detects missing or contradictory historical
projections before excluding them from worker selection.

The first native-restore reproduction reached the former `Personal turns require
initial Core history` refusal. It now passes: a queued turn survives native capture
and restoration unchanged, cannot be claimed, and a fresh turn in the same retained
conversation can be accepted and claimed. Tests also cover a second restore, native
mutation/relabeling attempts, duplicate current active turns and missing historical
projections. ADR-134/175, the decision spine, security guidance and reciprocal
structural assertions record the already approved personal recovery consequence.

Focused commands and outcomes (Python was the main checkout's `.venv/bin/python -B`):

- `python -B -m unittest -q tests.integration.substrate.restore.sqlite.test_personal_turn_recovery`:
  **5 passed in 9.227 seconds** against real disposable SQLite native backups.
- `python -B -m unittest -v tests.integration.substrate.restore.sqlite.test_personal_turn_recovery.PersonalTurnRecoveryTests.test_second_restore_keeps_each_prior_history_inert tests.integration.substrate.restore.sqlite.test_personal_turn_recovery.PersonalTurnRecoveryTests.test_missing_historical_projection_cannot_be_silently_omitted tests.integration.substrate.persistence.test_personal_turn_storage.SQLitePersonalTurnTests`:
  **31 passed in 19.955 seconds**, including 29 existing custody regression checks.
- `python -B -m unittest -q tests.integration.agents.pending_inputs.test_selected_queue.SQLiteSelectedQueueTests tests.integration.agents.session_workers.test_native_idle_proof.SQLiteIdleProofTests`:
  the 16 idle-proof checks passed; all eight selected-worker cases initially stopped
  at the missing external Engine fixture. Rerunning the selected-queue class with
  `BRANESPACE_TEST_ENGINE_ROOT=/Users/ivansivak/dev/projects/branespace_plugins`
  gave **8 passed in 27.455 seconds**. These use deterministic test model handlers.
- `tests.architecture.application.test_backup_storage_boundary` and the six
  `ProjectMetadataTests` ADR status/reference/spine/reciprocal/companion checks,
  together with the identity/storage ADR tests
  `test_decisions_pass_admission_and_reciprocal_spine` and
  `test_restored_queue_cohorts_preserve_historical_state_without_new_authority`:
  **16 passed in 0.080 seconds** after adding ADR-134 to the reciprocal target set.
- `python -B -m unittest -q tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_data_layer_does_not_import_app_bootstrap_or_surfaces tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_kernel_does_not_import_concrete_layers tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_sqlite_code_lives_only_in_data_layer`:
  **3 passed in 7.437 seconds**. Scoped Ruff, formatting, six directory-structure
  checks and `git diff --check` passed. This is **77 distinct focused passing checks**,
  not an exhaustive suite or release qualification.

This is a turn-storage and worker-custody slice. Personal pending-input controls,
routing/intake selection, scheduling and historical deletion cleanup still need their
restored-history treatment before a complete restored chat workflow can pass. Public
personal recovery controls, other providers' personal restoration ports, Windows
archive custody and normal-update integration remain open. No real dev home, main
checkout, release artifact, external model request or user prompt was changed or
replayed. The database backup and streamed ZIP64 physical-file archive remain separate.


### R&D checkpoint — personal SQLite queue after restoration (2026-10-18)

The selected SQLite personal queue now reads retained inputs through their verified
history while reserving capacity, mutation, steering and handoff authority for current
work. Historical input identities and content remain inspectable. Recovery does not
rewrite an uncertain handoff as held, cancelled or completed. Historical queue controls
are validated before supplying the approved ordinary defaults for new history; new
control events carry the current history ID. The existing single mutable control row
continues to project its latest canonical fact, with all prior facts retained.

Current intake excludes historical personal input owners only after validating the
canonical lifecycle and exact native projection. Orphan rows, missing projections,
changed conversation membership and cross-history mutations are not hidden by a
history filter. Terminal omission also verifies lineage. Current cancellation/review,
queue limits and ordinary process-restart behavior remain in force. SQL and native
history lookup stay in the SQLite adapter; no new kernel port, datastore or schema was
introduced. These are consequences of ADR-134/175's approved personal recovery boundary.

The first disposable native reproduction failed at `Personal queue requires initial
Core history`. The subsequent uncertain-handoff reproduction failed at `Conversation
has an active intake owner`. Both pass after the correction. A real native backup and
restore followed by authenticated HTTP queue submission now runs one fresh request
through the registered Engine and deterministic local model exactly once, retains the
old dispatching input verbatim and does not replay either request after restart. The
fixture explicitly grants fresh model authority after restoration; restoration itself
does not create that grant. No external model was called.

Focused commands and outcomes (Python was the main checkout's `.venv/bin/python -B`):

- `python -B -m unittest -v tests.integration.substrate.restore.sqlite.test_personal_queue_recovery`:
  **7 passed in 12.576 seconds**, covering native restore, repeated restore, old queue
  capacity, ordinary restart, historical cancellation, missing projections and forged
  cross-history mutation. After adding terminal-omission validation, the exact
  `test_cross_history_input_change_is_rejected_before_dispatch` passed in 2.023 seconds;
  the expanded direct/current intake challenge
  `test_interrupted_old_handoff_does_not_block_new_admission` passed in 1.977 seconds.
- `python -B -m unittest -q tests.integration.agents.pending_inputs.test_queue.SQLitePersonalPendingTests tests.integration.agents.pending_inputs.test_queue.PendingInputTests`:
  **34 passed in 20.086 seconds**. The 20 native checks were rerun after the final
  lineage change and passed in 11.149 seconds.
- With `BRANESPACE_TEST_ENGINE_ROOT=/Users/ivansivak/dev/projects/branespace_plugins`,
  the eight `tests.integration.agents.pending_inputs.test_selected_queue.SQLiteSelectedQueueTests`
  and five `tests.integration.agents.pending_inputs.test_routing_queue` checks passed.
  Three steering checks initially could not bind their disposable loopback server in
  the sandbox. Outside that sandbox, one background-worker case reported a storage
  availability failure; its exact diagnostic rerun passed in 6.966 seconds without a
  source change. Its cause is unconfirmed, so this is not concurrency qualification.
- With that same fixture environment, `python -B -m unittest -q tests.integration.agents.pending_inputs.test_steering tests.integration.substrate.restore.sqlite.test_personal_queue_worker_recovery`:
  **4 passed in 28.588 seconds**, including the native-restore HTTP worker rehearsal.
- `python -B -m unittest -q tests.architecture.application.test_backup_storage_boundary tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_data_layer_does_not_import_app_bootstrap_or_surfaces tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_kernel_does_not_import_concrete_layers tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_sqlite_code_lives_only_in_data_layer`:
  **11 passed in 7.551 seconds**. Scoped Ruff, formatting, three affected-directory
  structural checks and `git diff --check` passed. There are **69 distinct passing
  focused checks**, not an exhaustive run or release qualification.

Historical routing attempts and scheduled occurrences still need current-history
selection and mutation treatment in their own owners and native admission constraints;
this queue correction does not qualify those backgrounds. Historical deletion cleanup,
public personal recovery controls, other providers' personal restoration, Windows
archive custody, normal-update integration and the complete installed-desktop rehearsal
also remain open. The main checkout, real dev home and release artifacts were untouched.


### R&D checkpoint — personal SQLite routing after restoration (2026-10-18)

A native personal restore reproduced an interrupted routing receipt still owning
its conversation. The initial disposable regression failed because
`active_for_conversation` returned the retained `dispatching` attempt. Startup
recovery could also rewrite that historical receipt as a new unknown outcome.

The approved personal no-replay boundary is now explicit in ADR-171/175 and the
spine. SQLite derives each reservation's history from its canonical first event,
checks the full event interval against the selected history reader, and enforces
history-scoped active uniqueness and mutation guards in native constraints.
Historical receipts remain readable by exact key and preserve their state. They
cannot be advanced, handed to a destination or selected for current recovery.
Current reservations retain ordinary restart settlement. Current intake excludes
historical routes only after validating their provenance and projection. Candidate
validation precedes current-work limits, so retained histories cannot exhaust the
recovery batch or hide missing projections.

A disposable native backup/restore followed by authenticated HTTP queue submission
now executes a fresh request through the registered Engine and deterministic local
model exactly once while retaining an old dispatching route. Another reopen and
routing/queue recovery does not replay either request. The fixture explicitly grants
fresh model authority; restoration grants none. This proves new ordinary execution
beside historical routing, not an external classifier call or a complete desktop.

Focused commands used the main checkout's `.venv/bin/python -B` from this worktree:

- `-m unittest -v tests.integration.substrate.restore.sqlite.test_personal_routing_recovery tests.integration.agents.routing.test_selected_attempts.SQLiteRoutingAttemptStorageTests`:
  **13 passed in 14.700 seconds**. Cases include native restore, duplicate keys,
  target refusal, two successive restores, 65 old reservations, native mutation and
  relabeling guards, missing historical projections and current transaction custody.
  The selected-attempt fixture initially failed before its scenarios because its
  borrowed setup lacked `prepare_target`; the shared contract now supplies it.
- `-m unittest -v tests.integration.agents.routing.test_attempts tests.integration.agents.routing.test_selected_attempts.SQLiteRoutingAttemptStorageTests tests.architecture.conversations.test_accepted_profile_routing_adr`:
  the eight ordinary routing and nine ADR checks passed in the initial combined
  8.440-second run; the seven fixture errors were corrected and rerun above.
- With `BRANESPACE_TEST_ENGINE_ROOT=/Users/ivansivak/dev/projects/branespace_plugins`,
  `-m unittest -v tests.integration.substrate.restore.sqlite.test_personal_queue_worker_recovery tests.integration.agents.pending_inputs.test_routing_queue`:
  **7 passed in 17.111 seconds**. The first worker invocation omitted that required
  fixture root and failed its setup assertion before execution; the explicit-root
  rerun exercises both restore scenarios and the existing routing/queue handoff cases.
- `-m unittest -q tests.architecture.governance.test_accepted_identity_storage_adrs.AcceptedIdentityStorageAdrTests.test_decisions_pass_admission_and_reciprocal_spine tests.architecture.application.test_backup_storage_boundary`:
  **9 passed in 0.157 seconds**. The same ADR check and the three persistence/kernel
  import checks then passed in **7.188 seconds** after final formatting.

There are **49 distinct passing focused checks**. Scoped Ruff, format, source/test
structure and diff checks pass. No exhaustive suite, new release evidence or
multi-engine personal-restore qualification was run. Native SQL and driver work
remain inside the SQLite adapter; the selected storage interfaces are unchanged.

Scheduled task/occurrence recovery, historical deletion cleanup, other providers'
personal restoration, public recovery controls, Windows archive custody, normal
update integration and the full installed rehearsal remain open. The real dev home,
main checkout, official plugin sources and release pins were untouched.


## R&D checkpoint: scheduled instructions in native backups (2026-10-18)

The next personal-restoration rehearsal found that a saved schedule made capture
fail with “Backup contains an unsupported object-reference contract.” Its
`core.scheduled.content` relation identifies database-owned instructions, not a
physical file. The backup roster now recognizes that contract in all five selected
adapters. Native readers validate retained definition facts, private ownership,
relations, normalized fields and the exact retained database encoding, including
edited and deleted schedules. These instructions stay in the database archive and
are excluded from the physical-file roster. Unknown object contracts still fail
closed. No schema, plugin interface, runtime permission or restoration authority
changed; this is implementation of the existing ADR-175 backup boundary.

Focused verification in the isolated worktree:

```sh
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tests.integration.substrate.restore.schedules.test_sqlite \
  tests.integration.substrate.restore.sqlite.test_personal_backup.SQLitePersonalBackupTests.test_selected_personal_capture_preserves_database_and_configuration \
  tests.integration.substrate.restore.sqlite.test_personal_backup.SQLitePersonalBackupTests.test_physical_artifacts_are_archived_once_and_restore_exactly \
  tests.architecture.application.test_backup_storage_boundary \
  tests.architecture.repository.test_import_and_core_boundaries
```

**62 passed in 41.200 seconds**: eight SQLite schedule cases, two existing native
archive cases, eight backup-boundary checks and 44 import-boundary checks. With a
new disposable PostgreSQL 17 container and private synthetic fixture environment:

```sh
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tests.integration.substrate.restore.schedules.test_native.PostgreSQLScheduleBackupTests \
  tests.integration.substrate.restore.native.test_object_roster.PostgreSQLObjectRosterTests.test_message_and_input_content_are_verified_without_physical_file_roster \
  tests.integration.substrate.restore.native.test_record_objects.PostgreSQLRecordObjectBackupTests.test_database_documents_do_not_enter_the_physical_file_archive
```

**9 passed in 11.842 seconds**. The schedule scenarios prove retained historical
content, missing old definition/relationship rejection, normalized-field tampering
rejection, private ownership and rejection of unsupported object references. Ruff,
formatting, diff whitespace and six scoped structure checks passed. This is R&D
conformance evidence, not release qualification. The new Oracle, MySQL and SQL
Server scenarios have not yet run against live fixtures in this slice; their
adapter changes must not be described as live-qualified.

The original SQLite personal-recovery reproduction now passes capture and restore,
then demonstrates the next open defect: a prior-history claimed occurrence remains
in `occurrences(active=True)`. Recovery must preserve that receipt without giving
it current dispatch or capacity. The reproduction and observed result are retained
at `/private/tmp/branespace-schedule-recovery-rnd-20261018/`; restore its
`test_personal_scheduled_recovery.py` to the SQLite restore test package when
implementing the next slice. No scheduling-history eligibility or UI fix is claimed
here. The main checkout, development home and existing Oracle container were not
modified. Representative cold/warm Oracle performance measurement remains pending.

### R&D checkpoint: schedules after personal restoration (2026-10-18)

The preceding native SQLite restore reproduction now passes. Restored definitions
remain inspectable but require explicit review before future scheduling. The typed
schedule port identifies current definitions from canonical history transitions;
all five native adapters keep that query inside the participating database session.
Historical claims retain their recorded outcomes, do not occupy current capacity,
cannot authorize new scheduled intake, and do not block an ordinary fresh message.
Historical provenance is validated before exclusion, including canonical/projected
inventory consistency. Projection rebuild does not revive dispatch authority.

Explicit Resume captures a new definition and future due time using the existing
exact-revision control. Old runs are not repeated. Expired one-time tasks need an
edited future date; pausing and deleting remain possible without resuming. The Web
Shell shows "Review after restore" and historical run labels, permits editing despite
old claims, and exposes "Resume future runs". Existing profile and permission checks
remain binding. ADR-172/175, their reciprocal spine and executable checks now state
this consequence of the already approved personal no-replay policy.

Focused commands used `/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B`
from this worktree, with only synthetic data and a disposable PostgreSQL container:

- `-m unittest -v tests.integration.substrate.restore.sqlite.test_personal_scheduled_recovery tests.integration.agents.pending_inputs.test_scheduled_tasks.SelectedSQLiteScheduledTasks tests.architecture.conversations.test_accepted_scheduling_adr`:
  **28 passed in 21.389 seconds**. Includes native personal restore, old receipt
  mutation refusal, new/manual intake, capacity, rebuild and expired one-time tasks.
- `-m unittest -v tests.integration.substrate.restore.schedules.test_history.PostgreSQLScheduleHistoryTests tests.integration.substrate.restore.native.test_record_objects.PostgreSQLScheduledHistoryRestoreTests tests.integration.agents.pending_inputs.test_scheduled_tasks.SelectedPostgreSQLScheduledTasks`:
  **22 passed in 39.105 seconds**. Includes actual `pg_dump`/`pg_restore`, retained
  deleted-conversation history, current-history selection and ordinary scheduling.
- `-m unittest -v tests.architecture.governance.test_accepted_identity_storage_adrs.AcceptedIdentityStorageAdrTests.test_decisions_pass_admission_and_reciprocal_spine tests.architecture.governance.test_accepted_identity_storage_adrs.AcceptedIdentityStorageAdrTests.test_restoration_preserves_old_work_and_permanent_deletion_without_replay tests.integration.agents.pending_inputs.test_scheduler_lifecycle`:
  the two ADR and seven update/pause checks passed. The plugin case initially used
  a missing worktree-relative external catalog, and PostgreSQL was initially skipped.
  With the explicit local plugin root and PostgreSQL fixture environment,
  `-m unittest -v tests.integration.agents.pending_inputs.test_scheduler_lifecycle.SchedulerPluginTests tests.integration.agents.pending_inputs.test_scheduler_lifecycle.PostgreSQLSchedulerPluginTests`
  then passed both real-plugin cases in **2.249 seconds**.
- `-m unittest -q tests.architecture.repository.test_import_and_core_boundaries`:
  **44 passed in 33.782 seconds**.
- In `shell/web`, `npm run test:interaction -- src/modules/scheduled/SchedulerView.interaction.test.tsx`:
  **7 passed**; `npm run typecheck` passed. The UI test proves no resumption on
  rendering and one exact control request on the owner's explicit button click.

There are **112 distinct passing focused checks**. Changed Python files pass Ruff
and formatting; affected code/test directories pass structure checks. All five
schedule/intake module pairs import. Review confirmed SQL stays in native adapters,
the application consumes a typed port, and no new credentials or DDL are introduced.
The new Oracle, MySQL and SQL Server history tests remain unrun against live engines;
the implementation is not a five-engine recovery qualification.

Historical deletion cleanup, the other providers' personal restoration, public
backup/recovery controls, Windows archive custody and normal-update integration
remain open before the complete installed rehearsal. Main/dev state, the user's
Oracle container, release pins and public deployments remain untouched. No exhaustive
suite or release qualification ran. Oracle cold/warm performance measurement is
still pending; this recovery slice makes no performance claim.

### R&D checkpoint: historical SQLite deletion cleanup (2026-10-18)

A native personal restore reproduced one call to physical-object deletion from a
retained old-history cleanup row. SQLite had not applied ADR-143/175's existing
history cutoff, although the four server adapters already do. SQLite now checks
that cutoff in exact owner lookup, both cleanup inventories/counts, candidate
admission and completion. Old queue rows remain unchanged and cannot consume the
current cleanup batch. A fresh authorized deletion after restoration still cleans
up normally. This implements the accepted boundary; no new authority or schema
was introduced, and known permanent-deletion exclusions remain enforced.

Focused commands used the main checkout's `.venv/bin/python -B` in this worktree:

- The initial single native-restore regression in
  `tests.integration.substrate.restore.sqlite.test_personal_deletion_recovery`
  failed in **2.125 seconds** because `LocalObjectStore.delete` was called.
- `-m unittest -v tests.integration.substrate.restore.sqlite.test_personal_deletion_recovery tests.integration.conversations.test_private_deletions.SQLitePrivateDeletionTests tests.integration.conversations.test_private_deletions.LocalDeletionOutcomeTests`:
  **19 passed**, with one pre-scenario fixture error in **15.968 seconds**. The
  old intake fixture referenced nonexistent command content; the unified schema
  correctly rejected it with a foreign-key violation. It now creates real native
  command content. The exact failing owner-substitution challenge then passed in
  **1.012 seconds**, without weakening its assertion or the database constraint.
- `-m unittest -v tests.integration.substrate.persistence.test_direct_turn_storage.SQLiteDirectTurnTests.test_intake_revision_history_uses_constant_binds_and_only_latest_facts tests.integration.substrate.persistence.test_direct_turn_storage.SQLiteDirectTurnTests.test_terminal_projection_cannot_hide_active_canonical_intake tests.integration.substrate.persistence.test_direct_turn_storage.SQLiteDirectTurnTests.test_guard_rejects_missing_projection_reserved_key_and_foreign_scope tests.integration.substrate.restore.sqlite.test_personal_restore.SQLitePersonalRestoreTests.test_later_permanent_deletion_remains_hidden_after_restoration tests.integration.substrate.restore.sqlite.test_personal_restore.SQLitePersonalRestoreTests.test_second_restore_preserves_deletions_captured_by_the_first_restore tests.architecture.application.test_backup_storage_boundary tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_data_layer_does_not_import_app_bootstrap_or_surfaces`:
  **14 passed in 7.043 seconds**.
- With the explicit local plugin catalog, `-m unittest -v tests.integration.substrate.restore.sqlite.test_personal_queue_worker_recovery`:
  **2 passed in 12.367 seconds**. Fresh HTTP queue/worker execution still runs
  once after native restoration without replaying an old input or routing attempt.

There are **36 distinct passing focused checks**. Scoped Ruff, formatting,
structure and diff-whitespace checks passed. The substantive review checked current
cleanup beside retained rows, direct native guards, unchanged receipts and continued
deletion exclusions. Other adapters were inspected for parity, not live-tested in
this SQLite-only correction. Personal restoration for the four server adapters,
public recovery controls, Windows custody, normal updates and the full installed
rehearsal remain open. No main checkout, dev data or live database was changed.

### R&D checkpoint: personal PostgreSQL native restoration (2026-10-18)

The actual selected-provider/host workflow reproduced `Selected storage has no
personal recovery route yet` in **2.117 seconds**. PostgreSQL now supplies that
existing typed restoration port. It verifies the retained archive, exact target,
current fingerprint and fixed restore intent before native replacement, publishes
the new canonical history and permanent-deletion exclusions, and restores the
ordinary runtime grants without granting schema maintenance. Physical-file recovery
continues through the existing separate streamed archive path. No managed namespace
is created. This implements ADR-175's approved personal recovery boundary.

PostgreSQL ordinary write transactions now take a shared transaction advisory lock
on the existing initialization/maintenance key before the writer row. The personal
restore owner holds its exclusive session counterpart throughout `pg_restore` and
history publication: replacing the writer table cannot release this exclusion.
Commit/rollback release ordinary shared custody. The native archive helper retains
the existing managed default and accepts the explicit personal catalog profile;
database connections, SQL, credentials and native tools remain inside the adapter.

Focused commands used `/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B`
from this isolated worktree with `BRANESPACE_TEST_POSTGRES_ENV`,
`BRANESPACE_TEST_POSTGRES_PORT` and `BRANESPACE_TEST_POSTGRES_CONTAINER` pointing only
to a fresh loopback disposable container. Its PostgreSQL 17.11 / pgvector 0.8.7 tools
ran through the existing test-only `VectorContainerTools` launcher. These are R&D
checks, not admission of host executables or a production deployment profile.

- `-m unittest -v tests.integration.substrate.restore.postgresql.test_personal_restore.PostgreSQLPersonalRestoreTests`:
  the initial **8 tests passed in 40.465 seconds**. Coverage includes database and
  physical-file recovery, fresh writes, runtime privilege limits, native exclusion
  before/after replacement, active-writer exclusion, corruption, wrong review,
  intervening writes, lost native acknowledgement, no replay and permanent deletion.
  The normal restore scenario was also rerun after its explicit privilege assertions.
- The four tests in `tests.integration.substrate.restore.native.test_native_tools.PostgreSQLNativeToolsTests`,
  eight in `tests.integration.substrate.restore.custody.test_personal_database_backup.PersonalPostgreSQLBackupTests`,
  and the repeated normal personal restore scenario all passed in a **26.190-second**
  run. The test launcher replaced only `test_native_tools.DockerPostgreSQLTools` with
  `VectorContainerTools`, then used `unittest.defaultTestLoader.loadTestsFromNames`
  and `unittest.TextTestRunner(verbosity=2)`. The additional native vector recovery
  case initially refused the fixture because its pgvector extension was missing.
- After installing the extension only in that disposable database,
  `tests.integration.substrate.restore.native_vectors.test_postgresql.PostgreSQLVectorRecoveryTests.test_native_memory_values_receipts_and_catalog_survive_actual_replacement`
  passed. The separate readback fixture required its existing owner-controlled
  `public` extension schema; aligning the disposable setup resolved that fixture
  mismatch without a product-code change.
- `-m unittest -v tests.integration.substrate.restore.postgresql.test_personal_restore.PostgreSQLPersonalRestoreTests.test_native_vector_search_survives_personal_database_restore tests.integration.substrate.restore.custody.test_personal_database_backup.PersonalPostgreSQLVectorBackupTests`:
  **2 passed in 9.292 seconds**. Native vector search works before and after the
  actual personal recovery workflow, and native float bytes survive separate readback.
- `-m unittest -v tests.architecture.application.test_backup_storage_boundary tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_data_layer_does_not_import_app_bootstrap_or_surfaces`:
  **9 passed in 1.099 seconds**.
- `-m unittest -v tests.integration.substrate.runtime.test_runtime_adapters.PostgreSQLRuntimeAdapterTests.test_independent_writers_allocate_one_ordered_move_and_event_each tests.integration.substrate.runtime.test_runtime_adapters.PostgreSQLRuntimeAdapterTests.test_event_failure_rolls_back_runtime_graph_and_all_prior_facts tests.integration.substrate.runtime.test_runtime_adapters.PostgreSQLRuntimeAdapterTests.test_lost_commit_acknowledgement_retains_one_canonical_job_without_replay tests.integration.substrate.persistence.test_authority_storage.PostgreSQLAuthorityStorageTests.test_mutations_require_exact_live_transaction_owner`:
  **4 passed in 1.106 seconds**.

There are **36 distinct passing focused checks**, including nine new personal
restoration scenarios. Scoped Ruff, formatting, structure and diff checks passed.
Archive copying remains streamed; no file-size or database-row limit was added.
Review checked exact native archive custody, runtime grants, exclusion lifetime,
uncertain outcomes and the unchanged application/storage boundary.

Oracle, MySQL and SQL Server personal restoration, remaining historical-work
guards across server adapters, public recovery controls, Windows custody and the
complete installed-update rehearsal remain open. The existing bounded archive
profiles/deadlines remain R&D limits. No exhaustive suite, canonical qualification,
release repin, public deployment or Oracle performance benchmark ran. The user's
Oracle instance and dev home were not touched.

### R&D checkpoint: personal MySQL native restoration (2026-10-18)

The selected-provider/host workflow first reproduced `Selected storage has no
personal recovery route yet` in **9.681 seconds**. MySQL now supplies the existing
typed personal restoration port. It verifies the native archive, current selected
database, fingerprint and fixed restore intent before replacement, then publishes
the new history and permanent-deletion exclusions. Physical files use the separate
streamed archive path. This implements ADR-175's approved personal recovery boundary;
it creates neither a managed enrollment nor a new application/storage contract.

The restore owner holds MySQL's existing initialization session lock through native
DDL and history publication. It first drains or refuses the ordinary writer row;
subsequent ordinary writers check the session-lock owner after acquiring that row.
Replacing the writer table therefore cannot release exclusion. The same owner can
publish the new history. The native SQL archive restores exact runtime procedure
and dynamic-record grants, without granting ordinary runtime schema maintenance.
Archive verification and replacement share the existing private streamed copy/hash
checks. SQL, connections, credentials and native utilities stay inside the adapter.

Focused checks used `/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B`
in this worktree. `BRANESPACE_TEST_MYSQL_FIXTURE`,
`BRANESPACE_TEST_MYSQL_CONTAINER` and `BRANESPACE_TEST_DOCKER_HOST` identified only
an owned loopback MySQL 8.4.11 container with verified TLS and native `mysql`/
`mysqldump`. The test-only `ContainerMySQLTools` and disposable catalog profile
were used; no canonical profile was regenerated. The launcher loaded the named
tests through `unittest.defaultTestLoader.loadTestsFromNames` and ran
`unittest.TextTestRunner(verbosity=2, failfast=True)`.

- All **8** scenarios in
  `tests.integration.substrate.restore.mysql.test_personal_restore.MySQLPersonalRestoreTests`
  passed across focused runs. Normal database/file restoration and fresh writes
  passed in **20.585 seconds**. Intervening writes and retained permanent deletion
  passed before the original fixture failed. The completed-restore/lost-acknowledgement
  case passed in **22.660 seconds** on the corrected fixture. Writer exclusion
  before/after native replacement passed; the active-writer assertion initially
  expected a generic storage error instead of the actual pre-entry
  `TransactionAdmissionBusy`. After tightening that assertion, active-writer
  refusal/release, unconfirmed replacement and wrong-review/corrupt-archive cases
  all passed in **62.172 seconds**. Replacement remains unentered on contention;
  an entered uncertain outcome cannot be retried.
- The following **8 existing regressions passed in 110.214 seconds**: the three
  `MySQLNativeToolRecoveryTests` methods
  `test_native_restore_preserves_unrelated_database`,
  `test_corrupt_archive_fails_before_replacement_and_correct_archive_is_held_once`,
  `test_completed_native_restore_with_lost_ack_is_inspected_without_replay`;
  the two `MySQLPersonalBackupTests` methods
  `test_capture_excludes_writers_and_schema_changes_and_retains_native_archive`,
  `test_writer_custody_loss_after_capture_cannot_publish_completion`;
  the two `MySQLNativeToolRecordTests` methods
  `test_completed_restore_with_lost_ack_preserves_record_permissions`,
  `test_backup_restore_preserves_native_fields_without_plugin_sources`; and
  `MySQLNativeRecordFieldTests.test_child_failure_rolls_back_graph_encoding_and_native_rows`.
  The native classes are in `tests.integration.substrate.restore.mysql.test_native_tools`;
  backup and record-field classes are in the adjacent `test_personal_backup` and
  `test_record_fields` modules.
- `-m unittest -v tests.integration.substrate.restore.mysql.test_native_tools.NativeMySQLProcessTests tests.integration.substrate.restore.mysql.test_native_tools.NativeMySQLCatalogTests tests.architecture.application.test_backup_storage_boundary tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_data_layer_does_not_import_app_bootstrap_or_surfaces`:
  **16 passed in 1.603 seconds**.

The initial full new-test run had **2 passes** before fixture failures prevented
completion. Docker confirmed an out-of-memory kill (exit 137) at its 1.5 GiB limit;
the first interruption was during read-only archive verification, before replacement.
Recreating only that disposable server with smaller table caches and disabled
performance instrumentation resolved the resource failure. Its required TLS
certificate extensions and documented trigger-creation setting were also corrected
during setup; verification and runtime permissions were not relaxed.

There are **32 distinct passing focused checks**. Scoped Ruff, formatting,
structure and diff checks passed. Review covered exact destination/archive custody,
writer ordering across implicit commits, restored grants, uncertain outcomes and
the unchanged typed boundary. No new file-size limit was introduced. The existing
bounded native archive profiles/deadlines remain R&D limits. Oracle and SQL Server
personal restoration, remaining server history guards, public recovery controls,
Windows custody and integrated normal updates remain open. No exhaustive suite,
release qualification, repin, public deployment or Oracle performance benchmark ran.
The main checkout, dev home and user's Oracle instance were not changed.

### R&D checkpoint: personal Oracle native restoration (2026-10-19)

Oracle now supplies the existing typed personal restoration port. The host keeps
the independent admission anchor, review and physical-file archive; the adapter
owns selected-database validation, Data Pump, native exclusion and history
publication. This implements the accepted ADR-175 personal recovery boundary
without managed enrollment, a new storage interface or ordinary-runtime DDL.
Native archives reuse the existing private streamed copy, hash and catalog checks.

Ordinary Oracle writers now acquire a shared native initialization lock for their
transaction, after the existing writer row. Commit and rollback release it. The
maintenance owner's exclusive session lock remains held across table replacement
and its own publication transaction. A writer cannot enter simply because Data
Pump replaced the writer table. Recovery verifies exact current and restored
fingerprints, preserves permanent-deletion exclusions, and publishes a new history
before the host reopens admission. An entered uncertain replacement cannot be
dispatched again.

The real lost-acknowledgement scenario exposed an ordering defect: imported views
can remain invalid until native readback recompiles their existing definitions.
Personal recovery now performs that existing exact-job inspection before the full
catalog check. This does not start or resume an import. A separate deterministic
check exposed a five-second settling window expiring during a slow first
fingerprint. An `ORA-01466` may now receive its first fresh read within the original
overall deadline; other errors and exhausted deadlines still refuse recovery.
The previous read scope must close first. This follows Oracle's documented
[stale-snapshot error handling](https://docs.oracle.com/en/error-help/db/ora-01466/)
without retrying replacement. Native replacement errors now retain sanitized
Oracle codes as their cause, without raw SQL or record text.

Focused checks used
`/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B` in this worktree.
The real-server launcher was
`/private/tmp/branespace-personal-restore-oracle-oopsm0gn/run_tests.py`, followed by
the fully qualified unittest names listed below. It loaded those names through
`unittest.defaultTestLoader.loadTestsFromNames`, with fail-fast verbose results.
`BRANESPACE_TEST_ORACLE_FIXTURE` and `BRANESPACE_TEST_ORACLE_PUMP_DIRECTORY`
selected only the owned loopback Oracle Free fixture, native version
**23.26.3.0.0**. Generated credentials remained private. The disposable catalog
profile was used; no canonical profile or release coordinate was repinned.

- All seven scenarios in
  `tests.integration.substrate.restore.oracle.test_personal_backup.OraclePersonalRestoreTests`
  have passing focused results: native database/file restoration and fresh writes;
  writer commit/rollback and owner-lock survival; exclusion across actual table
  replacement; completed replacement with lost acknowledgement; wrong review,
  corrupt archive and unconfirmed replacement; an intervening native write; and
  retention of a later permanent deletion. The normal round trip passed in
  **143.141 seconds**, including a physical file larger than 1 MiB. The corrected
  lost-acknowledgement scenario passed in **140.087 seconds**. Its injected failure
  must now be observed before reconciliation, preventing an earlier native failure
  from masquerading as the intended scenario.
- The strengthened `test_writer_commit_rollback_and_same_owner_maintenance_custody`,
  `test_review_archive_guards_and_unconfirmed_replacement_stay_closed` and
  `test_intervening_native_write_keeps_replacement_unentered`, followed by
  `OraclePersonalBackupTests.test_writer_custody_loss_after_capture_cannot_publish_completion`
  from that same module: **4 passed in 301.503 seconds**. The lock-release checks
  keep the writer connection open, so connection closure cannot hide a leaked lock.
- `OraclePersonalRestoreTests.test_later_permanent_deletion_remains_hidden_after_native_restore`,
  then `tests.integration.substrate.restore.oracle.test_native_data_pump.OracleNativeDataPumpTests`
  methods `test_exact_archive_custody_and_once_only_replacement` and
  `test_completed_replacement_is_inspected_without_replay`:
  **3 passed in 330.652 seconds**.
- `tests.integration.substrate.runtime.test_runtime_adapters.OracleRuntimeAdapterTests`
  methods `test_independent_writers_allocate_one_ordered_move_and_event_each`,
  `test_event_failure_rolls_back_runtime_graph_and_all_prior_facts` and
  `test_lost_commit_ack_retains_one_job_without_replay`, followed by two bounded
  repetitions of
  `tests.integration.substrate.restore.oracle.test_record_archive.OracleRecordArchiveTests.test_backup_restore_preserves_native_fields_without_plugin_sources`:
  **5 executions passed in 284.942 seconds**. The record case also passed alone in
  **124.794 seconds**. Repetition investigated an observed intermittent failure;
  these are not five distinct cases or release qualification.
- `-m unittest -v tests.unit.substrate.storage.test_oracle_native_archive`:
  **13 passed in 0.423 seconds**, including late stale-snapshot readback, unchanged
  overall deadline, unrelated/repeated error refusal, sanitized diagnostics,
  non-replay, and bounded streaming without a total archive-size cap.
- `-m unittest -v tests.architecture.application.test_backup_storage_boundary tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_data_layer_does_not_import_app_bootstrap_or_surfaces`:
  **9 passed in 1.170 seconds**.

Early attempts were affected by fixture resource failures: the initial 2 GiB
container killed Oracle workers; reducing the SGA too far then caused `ORA-04031`.
Only the disposable fixture was adjusted, to a 2.5 GiB container with a 768 MiB
SGA, 128 MiB PGA target and 64 MiB vector area. The ordinary round trip and writer
checks had already passed, but these failed runs were not used as conformance proof.
The first implementation attempt had correctly reproduced the missing personal
recovery route after a real backup in **116.439 seconds**.

The original vector-then-record regression batch passed its vector case but failed
record readback in **226.194 seconds**, before safe native codes were retained.
Replaying that order later captured `ORA-01466` during fingerprint row retrieval.
The temporary diagnostic logger then incorrectly tried to relativize an external
driver path, masking it with `ValueError`; that test-only logger was corrected.
The deterministic slow-read check failed before the timing correction and passes
afterward. The final original-order sequence,
`tests.integration.substrate.restore.native_vectors.test_oracle.OracleIndexedArchiveTests.test_native_ivf_vectors_and_catalog_survive_actual_replacement`
then the native record-archive case named above, passed **2 tests in 241.050 seconds**.
The vector case observed a real `ORA-01466` after a 4.413-second fingerprint read,
closed that snapshot, and then succeeded. Its 16 vectors at 768 dimensions prove
exact vector/index preservation, not ANN accuracy or search performance. The record
case preserved native fields, empty CLOB distinctions and runtime access without
plugin sources. Personal restoration entry now shares the same readback helper as
confirmation. The strengthened
`OraclePersonalRestoreTests.test_completed_replacement_lost_ack_reconciles_without_replay`
then passed in **162.989 seconds**, injecting both lost native acknowledgement and
a stale first reconciliation snapshot while forbidding any import dispatch.

The final combined unit/architecture command
`-m unittest -v tests.unit.substrate.storage.test_oracle_native_archive tests.architecture.application.test_backup_storage_boundary tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_data_layer_does_not_import_app_bootstrap_or_surfaces`
passed **22 tests in 1.416 seconds**. Across the focused runs there are **37 distinct
passing checks**: seven personal-restore cases, eight existing native/runtime
regressions, thirteen archive unit cases and nine architecture checks. Scoped Ruff,
formatting, structure and diff checks passed. Review covered native lock ordering,
selected identity/history, archive custody, view validation, read-only retries,
restored runtime grants, deletion exclusions and preservation of uncertain outcomes.

This is focused R&D evidence. SQL Server personal restoration, remaining server
history guards, public recovery controls, Windows archive custody and integrated
normal updates remain open. The existing bounded native archive profiles remain
R&D limits. No exhaustive suite, release qualification, compatibility-lock rebuild,
public deployment or end-to-end Oracle performance benchmark ran.
The owned Oracle container and its private generated credentials were removed
after the checks. The main checkout, dev home and user's Oracle instance were
not changed.

### R&D checkpoint: personal SQL Server native restoration (2026-10-19)

SQL Server now supplies the existing personal restoration port. The selected
adapter verifies the exact archive, schema, selection, store and history; native
BCP restores only the admitted Core schema. Physical files and required non-secret
configuration retain the host's separate archives and independent recovery anchor.
No managed enrollment, new storage interface, runtime DDL permission or whole-database
restore privilege is introduced. This implements ADR-175's accepted personal recovery
boundary; a cohosted ID schema must remain unchanged.

Ordinary writers acquire a transaction-owned shared application lock after their
existing writer gate. Commit and rollback release that lock. Recovery owns the
matching exclusive session lock across BCP's separate connections and commits;
its own publication transaction does not replace that session ownership. This uses
[SQL Server's native application-lock lifetimes](https://learn.microsoft.com/en-us/sql/relational-databases/system-stored-procedures/sp-getapplock-transact-sql?view=sql-server-ver17).
An existing writer postpones replacement. Exact fingerprints are checked again
under exclusion; an intervening write cannot be silently discarded. Publication
retains known permanent deletions and creates a new history. Entered uncertain
replacement remains closed and cannot be replayed.

The first real personal round trip reproduced the missing restoration route after
a successful native backup: **1 error in 23.411 seconds**. After implementation,
`tests.integration.substrate.restore.sqlserver.test_personal_restore.SQLServerPersonalRestoreTests.test_native_database_and_files_restore_with_new_history_and_fresh_writes`
passed in **46.259 seconds**. It restores a physical file larger than 1 MiB, removes
the later message from the restored database, preserves immutable store identity,
publishes a new history, retains limited runtime privileges and admits fresh writes.
Repeated reconciliation returns the settled record without replaying restoration.

Real-server commands use
`/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B /private/tmp/brane-run-native-sqlserver-bcp.py`
followed by fully qualified unittest names. That disposable runner uses SQL Server
**17.0.5005.3**, Microsoft BCP 18 and the native ODBC driver in Linux amd64 containers
under emulation. TLS is verified against a freshly generated fixture CA. No ports
are published and the fixture has no external network. Tests use a disposable
current-source catalog profile, without repinning canonical release evidence.

The local command
`/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v tests.integration.substrate.restore.sqlserver.test_native_tools.NativeSQLServerProcessTests tests.architecture.application.test_backup_storage_boundary tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_data_layer_does_not_import_app_bootstrap_or_surfaces`
passed **15 tests in 1.532 seconds**: native process/credential/timeout behavior and
the existing recovery interface and package-boundary checks.

The four-case native batch passed in **143.135 seconds**, using these methods of
`SQLServerPersonalRestoreTests`: `test_writer_commit_rollback_and_same_owner_maintenance_custody`,
`test_writer_exclusion_survives_native_table_replacement`,
`test_preexisting_writer_prevents_replacement_and_releases_cleanly`, and
`test_lost_native_ack_reconciles_without_replacement_replay`. The first retains the
writer connection across commit/rollback checks. The second checks exclusion before
replacement, between actual BCP imports after the writer table is restored, and after
replacement. The last asserts that real replacement completed before injecting the
lost acknowledgement, then forbids every native transfer during reconciliation.

The next five-case batch had **four passes and one error in 173.317 seconds**.
Passing methods were `test_partial_native_import_stays_closed_without_replay`,
`test_unconfirmed_native_replacement_stays_closed_without_retry`,
`test_wrong_review_or_damaged_native_archive_cannot_enter_replacement`, and
`test_intervening_native_write_keeps_replacement_unentered`. Partial replacement
imports one real table before the injected interruption; both apply and reconcile
then refuse native replay and admission remains closed.

The permanent-deletion case failed before restoration in an existing scheduling
inventory query. A sanitized diagnostic rerun reproduced SQL Server error **156**
at `SQLServerScheduleStore._inventory` in **28.354 seconds**. The query used the
reserved word `identity` as an unquoted alias. Delimiting that alias fixes the
same issue in scheduling, authorization inventory and remote-source paging, while
preserving returned column names and all authorization checks. The corrected
deletion/restore case passed in the following **58.906-second** diagnostic batch;
its next scheduling-history case stopped because it used the obsolete canonical
catalog profile. The SQL Server history fixture now uses the existing disposable
current-catalog helper; canonical qualification data remains unchanged.

The diagnostic runner is `/private/tmp/brane-run-sqlserver-personal-diagnostic.py`,
with the same native fixture and named-test interface. It adds exception family,
numeric native code and repository source locations without SQL values or secret
output. One subsequent batch stopped during test loading because the minimal native
client has no optional `authlib` dependency. The new inventory-read regression was
then placed on the self-contained personal database fixture instead of importing
unrelated HTTP tests. That loading failure is not product conformance evidence.
The first invocation of that self-contained check also rejected the synthetic
digest before querying (**13.723 seconds**); the test now supplies the contract's
required `sha256:` prefix. No production validation was relaxed.

The final diagnostic native batch passed **8 tests in 178.869 seconds**:

- `tests.integration.substrate.restore.sqlserver.test_personal_restore.SQLServerPersonalRestoreTests.test_absent_binding_and_source_inventory_are_read_only`;
- all three methods in
  `tests.integration.substrate.restore.schedules.test_history.SQLServerScheduleHistoryTests`:
  `test_historical_claim_neither_blocks_manual_nor_authorizes_scheduled_intake`,
  `test_historical_claims_do_not_consume_current_capacity`, and
  `test_history_transition_requires_new_intent_and_retains_old_receipts`;
- `tests.integration.substrate.restore.sqlserver.test_native_tools.SQLServerNativeToolRecoveryTests`
  methods `test_native_restore_preserves_an_unrelated_schema` and
  `test_native_plugin_fields_restore_without_plugin_sources`;
- `tests.integration.substrate.restore.sqlserver.test_personal_backup.SQLServerPersonalBackupTests`
  methods `test_capture_excludes_writers_and_schema_changes_and_retains_native_archive`
  and `test_writer_custody_loss_after_capture_cannot_publish_completion`.

The local 15-case process/architecture command above passed again on the final
source in **1.527 seconds**. Across the runs there are **33 distinct passing checks**:
eleven new personal-recovery/inventory cases, three existing scheduling-history
cases, four existing native recovery/capture regressions, six native process cases
and nine architecture checks. Repeated executions are not counted as new cases.
Scoped Ruff, formatting, structure and diff checks passed. Review covered selected
identity/history, native lock lifetimes, immutable archive custody, restored grants,
permanent deletions, partial replacement and lost acknowledgements. Fixture cleanup
completed and a final Docker inventory showed no remaining test containers.

This is focused R&D evidence. SQL Server recovery still requires the exact current
catalog; restoration across later plugin layout additions remains open. The native
archive profiles retain their existing bounded deadlines. Other server history-guard
checks, public backup/recovery controls, Windows archive custody and integrated
normal updates remain before the complete installed rehearsal. No exhaustive suite,
release qualification, compatibility-lock rebuild, public deployment or Semantic
Space performance benchmark ran. The main checkout, dev home and user's databases
were not changed.

### R&D checkpoint: SQL Server recovery after later plugin preparation (2026-10-19)

Personal recovery now accepts an earlier backup when later plugin preparation has
added native record layouts. The adapter verifies that every archived layout is an
exact authenticated subset of the current catalog, including table definitions,
guards, constraints and runtime ownership. Fixed Core schema facts must still match.
Replacement removes only the later admitted record tables under existing native
exclusion, then restores the earlier rows and verifies the exact backup fingerprint
before publishing history. It does not interpret archived SQL or admit objects by a
name prefix. The host recovery contract and ADR-175/150 authority are unchanged.

The removal uses SQL Server's transactional DDL. Only foreign keys attached to the
exact tables being removed are dropped first; foreign schemas are untouched.
[SQL Server's table removal semantics](https://learn.microsoft.com/en-us/sql/t-sql/statements/drop-table-transact-sql?view=sql-server-ver17)
also remove those tables' triggers, indexes and object grants. A failure during
removal rolls back that transaction and retains entered/closed host custody; it
does not authorize another replacement attempt.

The initial disposable container exited during startup with native reason
`0x00000002`, before tests began, without an OOM indication. Cleanup completed;
the next fixture started with SQL Server **17.0.5005.3** and verified TLS. The real
scenario then reproduced the original catalog rejection in **27.423 seconds**,
before any replacement. After the fix, the same runner used in the preceding
checkpoint passed these batches:

- **3 passed in 117.755 seconds**: personal
  `test_restore_removes_only_later_plugin_tables_and_their_grants`, plus native
  `test_native_plugin_fields_restore_without_plugin_sources` and
  `test_native_restore_preserves_an_unrelated_schema`.
- **4 passed in 138.734 seconds**: personal
  `test_archive_subset_rejects_changed_schema_or_forged_layout_ownership`,
  `test_failed_table_removal_rolls_back_and_cannot_be_replayed`,
  `test_lost_native_ack_reconciles_without_replacement_replay`, and
  `test_writer_exclusion_survives_native_table_replacement`.

The personal methods are in
`tests.integration.substrate.restore.sqlserver.test_personal_restore.SQLServerPersonalRestoreTests`;
the native methods are in
`tests.integration.substrate.restore.sqlserver.test_native_tools.SQLServerNativeToolRecoveryTests`.
Each runner invocation used the previous checkpoint's disposable command with
those fully qualified method names. The first scenario also verifies restored
preparation receipts, retained foreign-key layouts, removed grants and fresh writes.
The interrupted-removal case verifies the original catalog and message survived
rollback, and forbids replacement during both repeated apply and reconciliation.

The focused local command passed **15 tests in 1.509 seconds**:

```text
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v
  tests.integration.substrate.restore.sqlserver.test_native_tools.NativeSQLServerProcessTests
  tests.architecture.application.test_backup_storage_boundary
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_data_layer_does_not_import_app_bootstrap_or_surfaces
```

Scoped Ruff, formatting, repository structure and diff checks passed. The challenge
review checked exact catalog membership, DDL rollback, ownership, current-writer
exclusion and uncertain-effect handling. This remains R&D: rebuilding a historical
SQL Server layout that is absent from the current schema is still refused before
replacement and needs its own demonstrated reconstruction route. Other remaining
server history checks, public recovery controls, Windows archive custody and normal
update integration remain before the installed rehearsal. No release qualification,
compatibility repin, public deployment or user database modification was performed.

The owner will evaluate performance during subsequent product testing. Agent-run
database/Semantic Space benchmarking is no longer a completion gate; remaining work
prioritizes database correctness and recovery, then the approved lifecycle goal.

### R&D checkpoint: SQL Server native record reconstruction (2026-10-19)

The missing-layout restriction in the preceding checkpoint is now removed. An
authenticated retained backup can reconstruct native plugin record tables after
an earlier restore removed them. The selected adapter validates the fixed Core
catalog, original layout ownership, native definition digests and selected runtime
principal before replacement. Matching layouts remain exact; later layouts are
removed and missing layouts are rebuilt inside the existing excluded transaction.
The finite recipe covers the record compiler's columns, keys, checks, references
and captured native guards. Original plugin source is unnecessary and does not
provide recovery SQL authority. The complete native catalog and exact runtime
grants are rechecked before bulk import; existing final fingerprint and history
publication checks still apply. This completes the accepted ADR-175/150 recovery
boundary without changing the host interface or adding architecture authority.

The disposable SQL Server runner from the preceding checkpoint reproduced the
second-restore rejection before the fix (**1 error in 57.754 seconds**). With the
fix, the same native fixture (SQL Server **17.0.5005.3**, verified TLS, no published
port or external network) passed these fully qualified method selections:

- **2 passed in 100.962 seconds**: personal
  `test_later_backup_reconstructs_missing_plugin_tables_and_native_values` and
  `test_archive_subset_rejects_changed_schema_or_forged_layout_ownership`.
- **5 passed in 237.029 seconds**: personal
  `test_interrupted_table_reconstruction_rolls_back_without_import_or_replay`,
  `test_restore_removes_only_later_plugin_tables_and_their_grants`,
  `test_wrong_review_or_damaged_native_archive_cannot_enter_replacement`,
  `test_lost_native_ack_reconciles_without_replacement_replay`, and native
  `test_native_restore_preserves_an_unrelated_schema`.
- **2 passed in 100.744 seconds**, on the final test version: personal
  `test_interrupted_table_reconstruction_rolls_back_without_import_or_replay` and
  native `test_native_plugin_fields_restore_without_plugin_sources`.

Class prefixes are the same personal/native classes named in the preceding
checkpoint. Commands use `/private/tmp/brane-run-sqlserver-personal-diagnostic.py`
with those exact fully qualified test names. The two-restore scenario checks
native nested values, NUL/Unicode, large integers, nulls, empty collections,
foreign references, preparation receipts, grants and fresh record/message writes.
Reading structured documents is forbidden during its restored native-value check.

Review found that the first interruption test could mistake failure of its writer
probe for the intended injected interruption. An independent completion assertion
then failed (**1 failure in 67.424 seconds**). The final test opens and validates
the competing connection before uncommitted DDL, proves its write transaction is
denied during creation, and separately checks transaction rollback, no bulk import,
closed admission and refusal to replay replacement. The earlier five-case run is
not independent evidence of writer exclusion; the final two-case run is.

The preceding checkpoint's local process/architecture command passed **15 tests
in 1.543 seconds**. Altogether this slice has **23 distinct passing checks** (eight
native and fifteen local), with repeated executions counted once. Scoped Ruff,
formatting, structure and diff checks passed. Final review covered exact catalog
membership, ownership, reconstruction order, grants, interruption and uncertainty.
All disposable SQL Server containers were removed.

This is focused R&D, not release qualification. Remaining work includes the other
server history checks, public backup/recovery controls, Windows archive custody,
normal update integration and the installed rehearsal. No performance benchmark,
exhaustive suite, compatibility repin, public deployment or user database change
was performed; the main checkout and development home remain untouched.

### R&D checkpoint: remaining server schedule history and public backup commands (2026-10-19)

The remaining Oracle and MySQL scheduled-history checks now use the same disposable
current-catalog technique as the SQL Server check. Canonical compatibility profiles
were not changed. The three existing contract methods on each engine passed:
historical claims cannot dispatch or block fresh manual input, do not consume current
capacity, and remain inspectable while explicit resumption captures new intent.

```text
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B
  /private/tmp/brane-run-mysql-record-2g.py
  tests.integration.substrate.restore.schedules.test_history.MySQLScheduleHistoryTests
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B
  /private/tmp/brane-run-oracle-personal-backup.py
  tests.integration.substrate.restore.schedules.test_history.OracleScheduleHistoryTests
```

Results: MySQL **3 passed in 23.516 seconds**; Oracle **3 passed in 66.853 seconds**
on **23.26.3.0.0**. Both disposable fixtures were removed. The user's existing
Oracle container was neither selected nor modified. These are correctness checks,
not performance measurements.

The ordinary `backup create` and `backup verify` commands now use the selected
personal database and separate physical-file archive. `backup restore` exposes the
existing prepare, paginated inspect, explicit apply and observation-only reconcile
services. Verification checks retained manifest custody, configuration, native
archive, physical files and retained review parts without replacement. A damaged
review fails before preparation captures a safety backup or closes admission.
Errors do not print provider exceptions, and command results identify domains with
separate custody. The CLI imports no concrete database adapter or driver. This is
surface exposure of the accepted ADR-175/162 service semantics, not a new decision.

The obsolete whole-home snapshot CLI was replaced, without an import or compatibility
branch. Its internal service regression cases still check that service directly.
README examples now describe the current workflow; the earlier release runbook is
explicitly marked historical. The first backup still requires an independent private
admission directory, and a personal instance must be stopped for these commands.

The public process-entrypoint round trip first passed in **14.327 seconds**. The
four negative CLI cases, nine internal snapshot-service regressions and eight
architecture checks passed together: **21 passed in 22.073 seconds**. After review
added verification of retained review parts, the final command passed **6 tests in
33.782 seconds**:

```text
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v
  tests.integration.substrate.restore.sqlite.test_personal_cli.PersonalBackupCLITests
```

Those six cases cover independent command processes for backup/verify/review/apply/
reconcile, exact same-instance identity and file restoration, wrong review refusal,
no replacement replay, active-runtime exclusion, foreign-instance rejection,
damaged database/review archives and suppression of private provider error text.
The earlier local batch selected the four corresponding negative methods plus
`tests.integration.substrate.restore.custody.test_application.PersonalSnapshotAdmissionTests`
and `tests.architecture.application.test_backup_storage_boundary`. There are
**23 distinct local checks** and **6 native server history checks** in this slice.
Scoped Ruff, formatting, structure and diff checks passed; final review checked
authority delegation, verification coverage, exception output and documentation.

The public CLI workflow was exercised on disposable SQLite; server adapters have
their separate native service evidence, not a new five-engine CLI qualification.
Windows archive custody, native/UI backup controls, normal-update integration and
the complete installed rehearsal remain. No performance benchmark, exhaustive
suite, release repin, qualification, public deployment or dev-home modification ran.

### R&D checkpoint: native Windows recovery files (2026-10-19)

Windows recovery anchors now use retained private NTFS handles and native shared/
exclusive locks. Recovery-intent enumeration uses that retained directory rather
than reopening a pathname. Private backup directories are created exclusively;
existing directories and destinations inside the home or admission directory are
refused. ZIP64 creation, verification and extraction stream physical files without
a per-file byte cap. Native object storage uses the existing `LocalObjectStore`
interface, rejects links/alternate streams/nonprivate files, verifies content
addresses and preserves already-published bytes after a lost acknowledgement.
No relational data moves out of the selected database.

Under the dedicated non-administrator Windows test account, the final command was:

```text
python.exe -B -m unittest discover
  -s tests/integration/substrate/restore/windows -t . -v
```

Result: **24 passed in 3.590 seconds**. This includes real cross-process lock
contention, paged directory enumeration, closed recovery intents, private archive
creation, streamed physical-file round trips, duplicate/corrupt imports and lost
publication acknowledgement. The disposable source bundle SHA-256 was
`7f051108f087d2cf47e426bb80eaac9015b25ef10b73f16880aef4382740475f`;
`attempt4.stderr.log` remains under the test account's
`branespace-rnd/recovery-native-20261019` directory. Earlier successful runs covered
15 anchor/archive cases and seven object cases; they are not counted again.
The history-test file subsequently received formatting only.

The focused local command passed **55 tests in 34.849 seconds**:

```text
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -q
  tests.integration.substrate.objects.test_object_store.LocalObjectStoreTests
  tests.integration.substrate.objects.test_object_transfer
  tests.integration.substrate.restore.custody.test_backup_objects
  tests.integration.substrate.restore.sqlite.test_personal_cli.PersonalBackupCLITests
  tests.architecture.application.test_backup_storage_boundary
```

The architecture module's `ImportReferenceTests` passed **21 tests** after rerunning
with access to write its own disposable worktree fixtures; the initial sandbox
denials were not product failures. An earlier broader object test selection exposed
five obsolete migration-prefix digest checks. They required preserving the old
split-storage schema, contrary to the owner-approved pre-release reset recorded in
ADR-175 and the ownership audit, so those checks were removed. Current migration
validation and fresh-database behavior checks remain. Scoped lint, formatting,
structure and diff checks passed; review covered handle ownership, retained path
identity, exclusive publication and uncertain outcomes.

This completes the Windows physical-file/anchor slice, not Windows database backup.
The public personal-backup service still refuses Windows until each selected
adapter's native database archive and replacement path has corresponding evidence.
Native/UI controls, idle schema preparation, update integration and the complete
installed rehearsal remain. No performance benchmark, qualification, release
repin, public deployment or modification of the owner's development database ran.

### R&D checkpoint: Windows SQLite personal backup and recovery (2026-10-19)

The selected SQLite adapter now retains private native NTFS database-file handles
for archive creation, reading and replacement. Creation applies the exact private
DACL before SQLite opens the file; SQLite's token-default permissions were not
sufficient. Existing files with other permissions are refused. Handle custody
preserves parent/file identity, rejects reparse points, hard links and alternate
streams, and prevents renaming while SQLite retains database write exclusion.
These routines remain inside the data layer and do not import bootstrap or app.

The public personal services now admit Windows; the actual selected adapter still
decides whether its native archive implementation supports that host. This slice
implements and exercises SQLite only. Server-database archive custody on Windows
remains separate work, with no fallback to SQLite.

Under the non-administrator CodexBuddy account on Windows Server 2025, Python 3.14
ran these focused checks:

```text
python.exe -B -m unittest -v
  tests.integration.substrate.restore.windows.test_database_files
python.exe -B -m unittest -v
  tests.integration.substrate.restore.sqlite.test_personal_cli.PersonalBackupCLITests.test_public_round_trip_preserves_files_and_identity_with_explicit_review
```

Results: **3 passed in 0.303 seconds** and **1 passed in 116.857 seconds**. The
first checks real SQLite backup/replacement, cross-process writer exclusion,
private exclusive creation, retained partial output, and unsuitable file refusal.
The second runs the public commands in separate processes: capture, verify,
prepare, inspect, explicit apply and reconciliation. It restores a physical file
larger than 1 MiB and database history, preserves store identity, changes history
identity, refuses the wrong review digest and prevents replacement replay.
The retained logs are `attempt5.stderr` and `attempt6.stderr` under the test account's
`branespace-rnd/recovery-native-20261019` directory. The full disposable source
archive was verified before extraction with SHA-256
`24b7896809af23c8c0a1c4d8bfe211b34813435018565c5cdc901d06c5d217d4`.

The same `python.exe -B -m unittest -v` command then selected these five methods
under `tests.integration.substrate.restore.sqlite.test_personal_cli.PersonalBackupCLITests`:

- `test_active_instance_blocks_capture_before_publication`
- `test_verification_rejects_damaged_archive_without_replacement`
- `test_verification_refuses_another_instance_without_creating_recovery_custody`
- `test_damaged_retained_review_blocks_verification_and_prepare`
- `test_provider_errors_do_not_expose_private_details`

Result: **5 passed in 108.181 seconds**, retained in `attempt7.stderr`. Together
this slice has **9 distinct native Windows checks**; the prior 24 anchor/object
checks are not counted again.

Local commands used `/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B
-m unittest -q` with these selections:

- `tests.integration.substrate.restore.sqlite.test_archive`, `test_personal_backup`
  and `test_personal_restore` under that same package: **35 passed in 37.823 seconds**.
- `tests.architecture.application.test_backup_storage_boundary` and the six-case
  `PersonalBackupCLITests` class above: **14 passed in 34.357 seconds**.
- `tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_data_layer_does_not_import_app_bootstrap_or_surfaces`:
  **1 passed in 0.872 seconds**.

Scoped Ruff, formatting, structure and diff checks passed. Final review checked
file/parent handle lifetime, SQLite lock compatibility, initialization permissions,
descriptor inheritance, boundary imports and the limit of the Windows claim.

This is focused R&D, not release qualification or a performance benchmark.
Native/UI backup controls, automatic idle schema preparation, update integration
and the complete installed workflow remain. The owner's development home and
Windows IIS/MSSQL application were not changed.

### R&D checkpoint: server-adapter archive files on Windows (2026-10-19)

A native Windows probe reproduced an `AttributeError` before PostgreSQL could
create an archive: its file opener required POSIX `os.O_NOFOLLOW`. Oracle, MySQL
and SQL Server duplicated that opener. All four now use one data-layer private
archive primitive. Windows retains the existing private NTFS file and parent
handles; POSIX retains exclusive, no-follow, private regular-file admission and
now consistently rejects hard links. The primitive streams bytes without a size
cap and keeps incomplete output after interruption. Unbuffered streams preserve
the shared offset when a native tool consumes or produces archive bytes.

PostgreSQL and MySQL native children now receive Windows' required `SYSTEMROOT`
alongside their explicit environment; unrelated ambient values remain excluded.
PostgreSQL timeout cleanup terminates and reaps the exact Windows child instead
of calling POSIX process-group APIs. Exact tool-version checks accept either one
LF or one CRLF line ending. No database schema, runtime credential authority or
selected-provider behavior changes.

Under the dedicated non-administrator CodexBuddy account, Python 3.14 ran:

```text
python.exe -B -m unittest -v
  tests.unit.substrate.storage.test_native_archive_files
  tests.integration.substrate.restore.native.test_native_process
```

Result: **10 passed, 1 POSIX-only case skipped in 2.543 seconds**. The archive
cases use each of the four actual adapter imports and exercise child/parent
descriptor offsets, binary payloads over 8 MiB, exclusive creation, retained
partial output, private permissions, hard-link and alternate-stream rejection,
and Windows replacement exclusion. Process cases check environment isolation,
timeout cleanup and exact version matching. Logs remain in `attempt13.stdout`
and `attempt13.stderr` under `branespace-rnd/recovery-native-20261019`.
The transferred patch archive was hash-verified before extraction:
`8ef8d6b206023474f888da6aa4f3e98c9d5ceda0564fe9488fce66376d1a9c37`.

The local focused command was:

```text
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -q
  tests.unit.substrate.storage.test_native_archive_files
  tests.integration.substrate.restore.native.test_native_process
  tests.integration.substrate.restore.mysql.test_native_tools.NativeMySQLProcessTests
  tests.integration.substrate.restore.sqlserver.test_native_tools.NativeSQLServerProcessTests
  tests.unit.substrate.storage.test_oracle_native_archive
  tests.architecture.application.test_backup_storage_boundary
  tests.architecture.repository.test_import_and_core_boundaries
```

Result: **87 passed, 1 Windows-only case skipped in 38.960 seconds**. Scoped Ruff,
formatting, structure and diff checks passed. Review covered descriptor ownership,
native child lifetime, private error output, data-layer imports and uncertain
archive outcomes.

This is native file/process evidence, not a full Windows server-database
backup/recovery rehearsal: real `pg_dump`, `mysqldump`, BCP and Data Pump execution
remain untested on that host. Native/UI controls, browser-coordinated schema
preparation, update integration and the complete installed workflow remain.
No performance benchmark, release qualification, repin or public deployment ran;
the owner's development home and Windows IIS/MSSQL application were untouched.

## Restore a pre-update backup into the selected version — proposed 2026-10-19

**Status: proposed; not implementation authority.** This bounded amendment would
extend ADR-175's personal recovery/admission contract. ADR-162's installation
owner and ADR-175's separate explicit restoration authority remain unchanged.

### Observed problem and intended experience

The current recovery implementation requires the backup's entire storage
revision to equal the selected revision. A disposable SQLite reproduction created
a revision-1 backup, performed a code-only update with **zero schema migrations**,
and then failed verification at revision 2 with `Restore requires the exact
selected provider and schema.` The backup was unchanged and its selected database
identity remained the same. Evidence:
`/private/tmp/brane-backup-after-update-before.log`.

A user must be able to explicitly restore a supported pre-update backup without
downgrading the installed application or database schema. Normal updates may
capture that recovery point automatically; they still cannot restore it. This is
future application-update recovery, not an importer for the discarded development
environment or a promise to support every historical version indefinitely.

### Recommended bounded behavior

1. Keep the currently selected provider, destination, namespace, immutable store
   identity and admitted application/storage revision. The restore source may
   have an earlier revision only when the trusted selected adapter declares and
   validates an exact forward recovery route from its artifact/schema to the
   current artifact/schema. Code-only changes need this same provenance check.
   Unknown, incompatible or destructive transformations remain unsupported.
2. Keep the original backup immutable. Bind its independently retained manifest,
   original schema/catalog, artifact, history, event boundary and all archive
   digests. Validate that source using trusted adapter-owned historical catalog
   declarations; archive contents cannot supply executable migration code.
3. Prepare the candidate through the adapter's native recovery machinery under
   the existing explicit owner's maintenance authority. Apply only the route's
   exact forward schema transformations. Any scratch files or disposable database
   namespace are recovery workspace, never a second instance database or an
   ordinary feature-plugin datastore. The adapter reports source and prepared
   fingerprints and transformation identity through typed infrastructure ports;
   no database handle, SQL, credentials or native utility command escapes it.
4. Before touching the selected target, preserve the complete current tail and
   permanent-deletion exclusions as today. Retain current provider-admission
   provenance explicitly. Preparing an archive must not fabricate events as if
   they had occurred in the live instance. The restoration's canonical receipt
   must bind the original backup, forward transformations, prepared state and
   retained current admission; it must not silently replay an old admission or
   renumber historical events to make the receipt chain appear current.
5. Keep runtime closed throughout replacement. Verify the restored database at
   the already selected current schema, its canonical admission/history receipt,
   files, configuration and deletion exclusions before reopening. Publish a new
   history through the existing independent anchor. Restored work remains
   historical, uncertain effects are not replayed, and browser access still needs
   the ordinary fresh native pairing. There is no schema/application downgrade.
6. Preserve the exact interrupted intent and uncertain outcome. Readback may
   reconcile a proven completion; it never retries an unknown replacement or
   invents a new history. A partial forward transformation remains in explicit
   recovery. A normal update can count its backup as a prerequisite only after
   this exact adapter/schema/artifact route has passed a disposable rehearsal.

### Alternatives and tradeoff

Keeping same-revision-only restoration would leave even a code-only update
unable to use its previous recovery point. Reinstalling the old app and restoring
the old schema would introduce the excluded downgrade/rollback behavior. Forward
recovery preserves the selected version but requires explicit adapter support and
tests for each supported transition. An unavailable route postpones that update
before file replacement; it does not silently choose another provider.

### Implementation and evidence after approval

Record the bounded ADR-175 amendment and coordinated register/security/invariant
updates first. Start with an actual code-only SQLite update, then one exact
compatible additive schema change, using the same typed contracts later exercised
by PostgreSQL, Oracle, MySQL and SQL Server adapters. Prove unchanged source
archives, selected destination and current revision; correct new history and
admission provenance; preserved physical files; deletion and pending-work behavior;
and interruption/readback without replacement replay. An adapter remains
ineligible for an update transition until its native rehearsal passes. Broader
release qualification and public distribution remain separate owner decisions.

## Linux native application entry custody — R&D 2026-10-19

This implements ADR-162's accepted native-entry requirement. It does not add
package replacement authority or qualify APT/DNF updates. The previous shell
launchers entered replaceable Python without retaining an application-file lock.
The Linux command and desktop entries are now separately copied ELF executables
compiled from one source. They retain a shared lock on their actual mapped image
before entering the paired interpreter, reject a pending-update entry of any
file type, and refuse a changed, hard-linked or publicly writable image.
Explicit Core children retain the descriptor through the existing application
custody interface. This is cooperative installation exclusion, not an
administrator or hostile same-user isolation boundary.

The packaged systemd unit and desktop window's commands now enter that same
native command. Source/venv fixtures remain distinct. Missing packaged entries
cannot fall back to Python; startup registration can still be retired after
application files go missing. The macOS native-input reader is shared with this
second concrete consumer without changing its ownership or format checks.
Preparation records the native commands' library requirements and applies the
existing architecture/glibc checks to them as well as the Python runtime.

The relevant operating-system mechanics are documented in Linux's
[mapped-executable interface](https://man7.org/linux/man-pages/man5/proc_pid_exe.5.html)
and [open-file-description locks](https://man7.org/linux/man-pages/man2/flock.2.html).
A paused old-image fixture was replaced before acquiring its lock: it refused
entry, while a new invocation used the replacement. Another real child retained
exclusion after its parent closed its descriptor. Desktop actions were also
checked through the real native binary with a pending-update marker.

Focused native testing used the disposable arm64 image
`sha256:73c755bc9e5e242a869a2e1690c5c6dbb7c89bfd78987af94fbf1b150060f3e4`,
UID/GID 65534, no network/capabilities, a read-only root/source tree, and an
executable temporary build filesystem. GCC/libc development files were added
only to this test image. No host package or prepared application was replaced.
The runner was `/private/tmp/brane-linux-entry-builder-20261019/run_tests.py`;
it invoked Python 3.14 with `-I -B`, the read-only `/core` source path, and:

```text
unittest -v
  tests.unit.release.linux_runtime.test_launcher
  tests.unit.release.linux_runtime.test_desktop_entry
  tests.unit.release.linux_runtime.test_desktop_protocol
  tests.unit.release.linux_runtime.test_application_runtime
```

Result: **43 passed, 1 skipped in 0.462 seconds**. The skipped case requires GIO
and `desktop-file-validate`, absent from this compiler image. Log:
`/private/tmp/brane-linux-native-entry-final.log`. Separate local checks passed:

```text
python -B -m unittest -v
  tests.unit.app.desktop.test_systemd
  tests.unit.app.desktop.test_selection.DesktopSelectionTests
  tests.unit.app.desktop.test_inputs.SharedApplicationInputsTests
  tests.architecture.application.test_desktop_service_boundary
  tests.unit.release.web_shell_distribution.test_desktop_app.DesktopCommandLauncherTests.test_child_allowlist_retains_lease_after_native_parent_is_killed
  tests.unit.release.web_shell_distribution.test_desktop_app.DesktopCommandLauncherTests.test_inherited_descriptor_identity_cannot_be_rebound_or_forged_by_child_environment
```

That command passed **51 checks**; after moving Linux's image check to startup
instead of cleanup, all **15 systemd checks** passed again, including stale
registration removal. Logs: `/private/tmp/brane-native-entry-services-final.log`
and `/private/tmp/brane-linux-service-entry-final.log`. The existing Windows
desktop command/environment regression also passed separately; it is a logic
check on macOS, not native Windows evidence. Scoped Ruff, formatting, diff and
seven affected structure checks passed.

The Windows server still closed the CodexBuddy connection during sign-in; the
pending native checks remain unclaimed. Shared package-manager coordination,
native installed systemd restart with these new entries, full backup/update
integration, ABI/OS-range qualification and final distribution remain unfinished.
No performance benchmark, release build/repin, qualification or public deployment
ran. The owner's development home and Windows IIS/MSSQL application were untouched.

## Linux application replacement guard — R&D 2026-10-19

The existing native application guard now also handles Linux's paired command
and desktop ELF entries. It acquires exclusive locks before publishing the
protected pending record. A running entry postpones replacement; an interrupted
guard leaves startup blocked even if package files are temporarily absent.
Only the exact retained intent can resume, and completion publishes its matching
receipt before removing the pending record. Changed records and unsafe paths
fail closed. Linux uses file and parent-directory `fsync`; macOS retains its
additional `F_FULLFSYNC` barrier. These follow the documented
[Linux persistence primitives](https://man7.org/linux/man-pages/man2/fsync.2.html).

This is the operational exclusion primitive required by accepted ADR-162, not a
package-manager update implementation. The owning installer must still establish
candidate authenticity, installation ownership and complete consumer inventory.
No privileged helper, package hook, resident service or new authority was added.

The disposable offline compiler image and restricted runner described above ran:

```text
python -B /private/tmp/brane-linux-entry-builder-20261019/run_tests.py
  tests.unit.release.linux_runtime.test_application_guard
```

Result: **8 passed in 0.265 seconds**. Cases cover both active entry points,
interruption and exact resumption, incomplete unpack, changed/partial records,
unsafe program inputs, conflicting completion and injected persistence failures.
The fixture uses the real native entries and guard with a disposable interpreter;
it is not a complete Core or installed-service rehearsal. Log:
`/private/tmp/brane-linux-guard-final.log`.

The unchanged macOS guard suite also passed: **34 checks in 24.228 seconds** via
`python -B -m unittest -v tests.unit.release.web_shell_delivery.test_native_application_guard`.
Log: `/private/tmp/brane-guard-macos-regression.log`. These are focused conformance
checks, not power-loss or release qualification. Shared package coordination,
authenticated candidate acquisition and full update/recovery integration remain.

## Consistent instance-home spelling — R&D 2026-10-19

The native Windows rehearsal exposed inconsistent use of the existing home
resolver. Windows startup preserves the selected path components for native
no-reparse inspection, while runtime publication and some consumers independently
called `Path.resolve()`. A long directory name and its DOS short-name alias name
the same directory, but those two normalization rules produced unequal paths.
The comparison stopped startup; the observed failure did not select another
database or create another home. POSIX startup already resolves the home, so
repeating that resolution did not expose this mismatch there.

Runtime publication, pending inputs, Agent preparation, plugin record/tool-result
services, embeddings, Memory, relevance, channels, setup authority and background
work now use the existing `resolve_home` rule consistently. Exact storage,
history, runtime and permission checks remain. Plugin source-root normalization
is separate and unchanged. The native acquisition implementation's deliberate
normalization after retained-handle verification is also unchanged.

Update coordination had the same assumption. Its Windows inventory now uses
existing private-directory custody to compare native directory identities while
retaining each supplied spelling for control requests. Two aliases cannot count
the same instance twice. Storage-update inspection uses the same existing native
directory validation. POSIX retains its canonical-path requirement. These are
corrections within the accepted native custody boundary, not new update authority.

The Windows Server 2025 run used the non-administrator CodexBuddy PowerShell and
the disposable `recovery-native-20261019/source` fixture. Before correction,
`attempt21.stderr` records tool-result home mismatch; `attempt22.stderr` records
Semantic Space's storage-binding mismatch. After correction, `attempt23.stderr`
records **three passing startup cases**, including a real `GetShortPathNameW`
alias. Its fourth case exposed the update-inventory assumption, now corrected
locally. After the Mac was unlocked, `attempt24b.stderr` records **14 passing
native cases in 67.990 seconds**: the short-home startup/duplicate-alias case,
`InstalledRecordPreparationTests` and `ServerUpdatePreparationTests` from
`tests.integration.onboarding.test_server_update_preparation`. The run used
`python -B -m unittest -v` with direct Python subprocess output capture. An
earlier PowerShell stderr-redirection attempt produced no usable test report
and is not counted as evidence.

The native checks cover idle preparation, busy-work postponement, cancelled
preparation, lost acknowledgements, exact native-control requests, stopped
registrations, changed declarations and failed restart without replay. The OS
service-manager start/stop calls remain explicit test seams; this is not a Task
Scheduler, login/reboot or package replacement rehearsal. This fixture is the
earlier disposable source archive with verified selective patches, not a
qualification of the current complete checkout.

The added native regression
`tests.integration.substrate.restore.windows.test_update_inspection.WindowsUpdateInspectionTests.test_short_home_inspection_preserves_database_and_selection`
also passed in **48.111 seconds** (`attempt25-after.stderr`). It first reproduced
the canonical-path rejection against the older fixture (`attempt25-before.stderr`),
then passed after the exact same Windows directory-validation correction was
applied there. A fresh disposable CLI-initialized database and changed code-only
candidate prove successful inspection through the real short name, unchanged
database bytes/bindings and no maintenance intent. No update or restoration is
performed. The fixture's storage module is an older inspection-only version;
this does not qualify the newer update-admission/recovery methods on Windows.

Focused local checks used Python 3.14 with `-B -m unittest -v`, disposable state,
synthetic effects, and explicitly supplied local official plugin sources:

- Runtime consumers: **30 passed, 1 Windows-only skip**, after rerunning five
  cases with the required Engine source. Logs:
  `/private/tmp/brane-runtime-home-consumers.log` and
  `/private/tmp/brane-runtime-home-external-consumers.log`.
- Extended consumers: **36 passed, 1 Windows-only skip**, combining the original
  run, four explicit Memory/relevance source runs and the corrected channel
  fixture. Targets: `/private/tmp/brane-home-extended-tests.txt`; logs:
  `/private/tmp/brane-home-extended.log` and
  `/private/tmp/brane-home-extended-plugins.log`. The channel fixture previously
  ran DDL without initializing the required Core storage identity; it now uses
  normal selected-store initialization.
- `tests.integration.governance.channels.test_setup_service.SetupServiceTests`,
  `tests.unit.app.server.test_native_update_control.InstanceUpdateCoordinationTests`,
  and `tests.integration.substrate.restore.custody.test_update_inspection.SQLiteUpdateInspectionTests.test_candidate_inspects_forward_scope_without_mutating_live_store`:
  **35 passed in 6.782 seconds**. Log:
  `/private/tmp/brane-home-coordination-regression.log`.
- `tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests`
  methods `test_spatial_candidates_require_supplied_storage_without_engine_imports`,
  `test_runtime_observation_requires_storage_and_history_without_engine_imports`
  and `test_core_consumers_receive_ports_instead_of_native_storage`:
  **3 passed in 2.696 seconds**. Log: `/private/tmp/brane-home-boundaries.log`.

Across these overlapping selections, **99 distinct local cases passed** and the
one native-Windows case skipped locally. Scoped Ruff/format checks, diff checks
and all 25 affected-directory structure checks passed. No full qualification,
release rebuild, repin, performance benchmark or user-development-home change ran.

For the new native regression, the local command selecting its module plus
`tests.integration.substrate.restore.custody.test_update_inspection.SQLiteUpdateInspectionTests.test_candidate_inspects_forward_scope_without_mutating_live_store`
passed the existing inspection case and skipped the Windows case in **5.379
seconds**. Scoped Ruff, formatting, affected-directory structure and diff checks
passed. The new test and its exact native before/after outcome were reviewed;
the remaining complete installed/package workflow is still unverified.

### Linux native updater protocol R&D (2026-10-19)

The Linux native command now exposes the existing application-guard protocol
before loading Python. The same-user updater stages an authenticated copy as
`BranespacePackageGuard` outside the installed application, in a private
directory. Native entry checks its mapped image, exact mode/owner, lack of hard
links, and staging path independently of the Python client. This implements the
Accepted ADR-162 normal-update boundary; it adds no architecture decision.

The helper consumes a closed, bounded request and retains the existing native
exclusive file/pending-intent custody. It compares the previous tree on begin,
the candidate on verification, and the candidate again before completion.
The native tree digest matches `desktop.bundles`' canonical file bytes, modes,
relative links and Unicode path encoding. Its private streaming SHA-256 code
avoids loading a crypto library from the application being replaced; it is
byte comparison, not a new signing or acquisition mechanism. Application-tree
bounds remain separate from instance uploads and backup file sizes.

Loss of the controller leaves the pending record. Exact resume works even in
the gap where application files are absent. A completion receipt is read back
only with the same intent, matching candidate bytes and no intervening pending
update. An incorrect candidate, changed consumer selection, malformed command
or unknown outcome cannot clear the hold. No helper path executes Python or
reads a private home/database. The current helper deliberately rejects root;
privileged package hooks and cross-user coordination are still separate work.

Focused commands used Python 3.14 and the existing disposable offline Linux
compiler image, with the checkout mounted read-only, UID 65534, no capabilities
or network, and temporary executable output only:

```text
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-linux-entry-builder-20261019/run_tests.py \
  tests.unit.release.linux_runtime.test_application_guard
# 8 passed, 0.333 seconds

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-linux-entry-builder-20261019/run_tests.py \
  tests.unit.release.linux_runtime.test_native_guard_client
# 11 passed, 0.449 seconds

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-linux-entry-builder-20261019/run_tests.py \
  tests.unit.release.linux_runtime.test_launcher \
  tests.unit.release.linux_runtime.test_desktop_entry \
  tests.unit.release.linux_runtime.test_application_runtime
# 32 passed, 1 native Desktop Entry tools skip; 0.621 seconds

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tests.unit.release.web_shell_delivery.test_native_application_guard.NativeApplicationGuardClientTests
# 8 passed on macOS, 3.765 seconds
```

Thus **59 distinct cases passed and one case skipped**. The eleven new native
protocol cases also passed in **0.653 seconds** with address/undefined-behavior
sanitizers through the disposable `run_sanitized_tests.py` variant (leak checking
disabled; undefined behavior/address errors terminate the test process). SHA-256
known-answer and block-boundary inputs were compared with Python `hashlib`.
Tree coverage includes Unicode/escaped names, contained links, invalid UTF-8,
escaping links, hard links, special files and writable files. Review added the
native ancestor-permission check and rejection coverage. Scoped Ruff/format,
diff and all three affected source-directory structure checks passed.

This is native helper/client evidence, not a complete Linux updater. No APT/DNF
hooks, shared consumer registry, service-manager update/reboot rehearsal, signed
release build, compatibility repin or qualification ran. Those remain required
before claiming ordinary package-manager updates work.

### Linux retained update resources R&D (2026-10-19)

The existing native `update_custody` implementation now has Linux branches for
retained directory identity, listening sockets, connected peer identity,
process birth/departure, descriptor transfer and descriptor cleanup. The Linux
application guard uses its private-image and cleanup routines, removing the
duplicated implementation. macOS retains its existing native APIs.

Linux checks `SO_PEERCRED` on the connected Unix socket and records the kernel's
process start ticks. A lost connection, closed completion reader or live peer
alone does not authorize recovery. The exact peer must have departed and every
completion reader must be gone; unknown process observations keep the hold.
The underlying Linux mechanisms are described in
[Unix sockets](https://man7.org/linux/man-pages/man7/unix.7.html) and
[process birth records](https://man7.org/linux/man-pages/man5/proc_pid_stat.5.html).
The identity remains transient and local to the native holder, not a durable
instance identity or new authority source.

The native checks preserve existing open-file descriptions across `SCM_RIGHTS`:
runtime/storage locks are never reopened or upgraded to obtain custody. The
directory and named locks must still match; the private control socket and two
distinct listening loopback ports must be valid. Core/Shell aliases of the same
listener are now rejected. Descriptor cleanup inspects the actual table even
when the process's descriptor limit has been reduced below an existing handle.

Focused Linux command in the same disposable offline compiler environment:

```text
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-linux-entry-builder-20261019/run_tests.py \
  tests.unit.release.linux_runtime.test_update_custody \
  tests.unit.release.linux_runtime.test_native_guard_client \
  tests.unit.release.linux_runtime.test_launcher
# 31 passed, 1.108 seconds
```

The new eight cases use actual Linux locks, listening sockets, descriptor
transfer and separate receiver processes. They verify live-peer refusal,
departed-peer refusal while another reader survives, no lock-upgrade side
effect, replaced lock names, listener aliases, private images and descriptor
cleanup beyond the lowered limit. The Linux PID-namespace fixture also exposed
an unnecessary PID > 1 restriction on ordinary peer-credential validation; it
now accepts a valid positive peer PID, while the separate receiver-departure
identity retains its existing PID > 1 boundary.

The local command `python -B -m unittest -v` selecting
`tests.unit.release.web_shell_delivery.test_native_custody_receiver`,
`tests.unit.release.web_shell_delivery.test_native_custody_restart.NativeServiceResumeTests`
and
`tests.unit.release.web_shell_delivery.test_native_application_guard.NativeApplicationGuardClientTests`
passed eleven cases; sixteen initially could not create their disposable Unix
sockets under the tool sandbox. Re-running only
`test_native_custody_receiver.NativeCustodyReceiverTests` and
`test_native_custody_restart.NativeServiceResumeTests` with local socket access
passed all **16 in 34.575 seconds**, including real Core/Shell same-PID resume
on macOS. Combined, **58 distinct cases passed**. Scoped Ruff/format, diff and
affected-directory structure checks passed.

This completes the Linux native resource-validation/transfer dependency. The
Linux holder request loop, same-PID service continuation and systemd integration
still need implementation and their own rehearsal, followed by shared package
coordination. This is not evidence of a working complete Linux update, an
APT/DNF hook, a release build or qualification.

The final Linux image-path clarification keeps macOS's `Contents/MacOS`
exclusion platform-specific. Its focused
`test_update_custody.LinuxUpdateCustodyTests.test_native_image_requires_private_exact_copy_and_descriptor_cleanup_uses_real_table`
case passed again in **0.171 seconds**, including that literal Linux path.

### Linux native holder and same-process resume R&D (2026-10-19)

The Linux native command now implements the existing stopped-holder protocol and
same-PID service continuation. The holder retains the six already-owned instance
resources outside the application tree while Python is unloaded. Its bounded,
closed request parser permits inspection, one receiver grant, proven-departure
recovery, explicit takeover and exact completed-application resume. Malformed
requests and lost replies do not authorize another grant or release the hold.
No plugin, database routine or arbitrary controller-supplied command runs here.

Resume verifies the completed application intent and candidate tree, retains the
new image lease, and execs the fixed native command and Python resume module in
the same process. The replacement independently rechecks its mapped image,
resources, selected registration/database and service definition. Only ready
Core/Shell processes complete the registration. Previously stopped registrations,
changed database bindings and changed candidate bytes remain refused. The
application-lease implementation is now shared by macOS and Linux rather than
duplicated in the Linux entry.

The existing native transfer/resume fixtures now also run on Linux. They use real
native executables, locks, Unix sockets, process identities, descriptor transfers,
selected SQLite, Core and Shell. Release authentication, installed-package source
coordinates and user-home lookup are explicit synthetic seams. The offline Linux
fixture also supplies systemd's loaded-unit/non-lingering-login readbacks, while
checking the actual unit bytes. It does not exercise a running systemd manager.

Focused checks used Python 3.14 with `-B`, actual C compilation with warnings as
errors, disposable homes and the offline non-root container runner
`/private/tmp/brane-linux-holder-builder-20261019/run_tests.py`:

- Linux targets: `tests.unit.release.linux_runtime.test_launcher`,
  `test_native_guard_client`, `test_update_custody`, plus
  `tests.unit.release.web_shell_delivery.test_native_custody_receiver.NativeCustodyReceiverTests`
  and `test_native_custody_restart.NativeServiceResumeTests`.
  The grouped run passed 49 cases; one ordinary CLI fixture initially could not
  import the checkout. Its corrected source wrapper passed that exact case in
  **5.541 seconds**. The additional real running-service → settled native-holder
  cycle passed in **12.901 seconds**. The seven newly enabled Linux
  `test_native_custody_restart.NativeCustodyRestartTests` adoption/cleanup cases
  passed in **10.952 seconds**: **58 distinct Linux cases passed** overall.
- macOS `python -B -m unittest -v` selecting `test_native_application_guard`,
  `test_native_custody_receiver.NativeCustodyReceiverTests` and
  `test_native_custody_restart.NativeServiceResumeTests` passed **53 cases in
  76.921 seconds**. The eight resume cases passed again after shared diagnostic
  fixture changes (**34.554 seconds**); the corrected CLI fixture passed in
  **5.650 seconds**. The added service-to-holder cycle passed in **9.731 seconds**:
  **54 distinct macOS cases passed** overall.
- Five Linux malformed-frame, departed-receiver, takeover, same-PID Core/Shell
  resume and changed-candidate cases passed under AddressSanitizer and
  UndefinedBehaviorSanitizer in **16.983 seconds**. The runner confirmed two
  instrumented native entry builds; this was not an uninstrumented Python-only
  run. No sanitizer finding occurred.

Logs are retained under `/private/tmp/brane-linux-holder-{focused,cli-final,cycle,adoption,sanitized}-20261019.log`
and `/private/tmp/brane-holder-macos-{regression,resume-final,cli-final,cycle}-20261019.log`.
The older disposable compiler image lacked Git, current declared server/identity
dependencies and several read-only fixture inputs; these were supplied in its
successor image before the integrated checks. A temporary diagnostic ready-pipe
reference used to identify the missing dependency was removed before passing
verification. No product timeout or authority rule was weakened. Focused Ruff,
format, diff and affected-directory structure checks passed.

This completes the Linux native holder/resume slice, including the next update's
real Python-to-native handover. Actual systemd service-manager activation,
login/reboot, Linux update-owner coordination, APT/DNF hooks and shared-package
update/uninstall still require implementation or integrated rehearsal. No release
artifact, compatibility repin, exhaustive qualification or public publication ran.

### Real systemd native handover R&D (2026-10-19)

Source `206484cd5` passed the next focused rehearsal under Debian 13/systemd 257
in a new offline container, with a private cgroup namespace, no host mounts and
a temporary non-root login account. The actual user manager enabled and started
the native command, retained its MainPID while Core/Shell settled into the native
holder, and observed the same PID after verified candidate completion and resume.
The control socket, selected instance and browser origin remained unchanged;
Core/Shell answered successfully. An ordinary systemd stop/start then ran the
updated command with a new PID and the same instance. The owned service was
removed and the disposable container deleted afterward.

The runner supplies synthetic release authentication, source-package coordinates
and the exact private registration-completion record; it does not exercise a
finished installation-owner updater. Systemd, logind, service definitions, native
commands, file replacement exclusion, selected SQLite and Core/Shell were real.
The first fixture attempt rejected noncanonical Git file modes; the second
inspected before native handover had finished. The corrected runner uses the
fixture's required source modes and bounded read-only polling, without replaying
the stop request. No product change or timeout increase was needed.

`/private/tmp/brane-linux-systemd-update-20261019/attempt-3.json` records all four
checks and cleanup as passed; `attempt-3.log`, `manager.log`, both earlier failure
records and the two runner sources are retained alongside it. Linux owner
coordination, APT/DNF/shared-package hooks, real login/reboot and release
qualification remain open.

### Linux saved-registration updates R&D (2026-10-19)

The private same-user inventory and exact registration publication now accept
Linux systemd unit files alongside macOS LaunchAgent files. Stopped consumers are
included; orphan or changed startup entries, retargeted homes and concurrent
registration operations remain refused. Completed Linux updates can retire the
registration hold for an originally stopped instance without starting it or
clearing its prior attention state. This supplies existing ADR-162/175 semantics
on Linux; it is not a shared package inventory or a privileged home inspector.

The initial Linux inventory case reproduced `registration_inventory_unavailable`.
After the change, focused Python 3.14 checks passed:

- `python -B -m unittest -v` selecting `RegisteredConsumerInventoryTests`,
  `NormalUpdateRegistrationTests`, `LinuxRegisteredConsumerInventoryTests` and
  `LinuxNormalUpdateRegistrationTests` in `tests.unit.app.desktop.test_selection`:
  **63 cases, 0.795 seconds** on macOS.
- `/private/tmp/brane-linux-holder-builder-20261019/run_tests.py` selecting the two
  Linux classes above and
  `tests.unit.release.web_shell_delivery.test_native_custody_restart.NativeStoppedRegistrationTests`:
  **42 cases, 7.911 seconds**, using the offline Linux image.
- The same `NativeStoppedRegistrationTests` class through native macOS
  `python -B -m unittest -v`: **10 cases, 12.693 seconds**.

The real systemd scenario above then passed again with the actual private
inventory and `publish_registration_update`, replacing its manually supplied
completion record. The selected SQLite binding, instance, control socket and
origin were preserved; native resume completed the exact published journal, and
an ordinary subsequent systemd restart succeeded. Candidate release/source
authentication remains explicitly synthetic. The service and new disposable
container were removed. Results are in
`/private/tmp/brane-linux-systemd-update-20261019/attempt-4-registration.json` and
its log; focused test logs are `/private/tmp/brane-posix-registration-20261019.log`,
`/private/tmp/brane-linux-registration-20261019.log` and
`/private/tmp/brane-macos-stopped-registration-20261019.log`.

The final diff, focused Ruff/format and all three affected-directory structure
checks passed. Linux direct/package-owner orchestration, multi-user package
accounting and APT/DNF hooks remain open; this does not qualify a normal update
command or a release. No exhaustive suite, repin or release build was run.

### Linux composed direct-update R&D (2026-10-19)

The existing normal-update coordinator and interrupted-update continuation now
support the Linux per-user application at
`~/.local/share/branespace/application`. The candidate's native command can inspect
and apply an exact update, including all saved consumers, compatible selected-DB
admission, stopped-registration completion and running-service continuation.
Linux application files use their native layout; macOS retains its existing
bundle layout and fixed target. Shared/root-owned installations still require
their package owner and are not admitted by this same-user path.

Linux stages separate files beside the installed application and publishes them
with `renameat2(RENAME_EXCHANGE)`. There is no remove/rename fallback or automatic
reverse exchange. Interrupted or uncertain publication is inspected through the
existing exact two-sided repair record. A changed systemd loaded definition,
including a drop-in or pending daemon reload, now refuses during inspection before
any stop or replacement; saved unit bytes remain independently checked. This is
implementation of accepted ADR-162/175 normal-update semantics, not a new update
authority or release policy.

Focused checks used Python 3.14 with `-B`, disposable instances and the offline
non-root Linux runner
`/private/tmp/brane-linux-holder-builder-20261019/run_tests.py`:

- `tests.unit.app.desktop.test_replacement.NormalDirectUpdateTests` plus
  `tests.unit.app.desktop.test_bundles.LocalBundleTests.test_linux_copy_and_exchange_preserve_both_exact_trees`
  ran **27 cases in 288.493 seconds: 26 passed, one macOS-only launchd case
  skipped**. This includes live Core/Shell, multiple consumers, controller exits,
  uncertain exchange/publication, compatible DB admission and exact continuation.
- After the loaded-definition precheck was added, selecting
  `test_loaded_dropin_refuses_before_preparation_or_replacement`,
  `test_native_installer_commands_run_the_composed_update` and
  `test_running_and_stopped_consumers_complete_in_one_operation` passed
  **3 cases in 27.796 seconds**. There are **27 distinct passing Linux cases**
  across these runs. Unit fixtures supply systemd's loaded-state readback, with
  actual saved unit bytes; they do not claim real manager activation.
- macOS `python -B -m unittest -v` selecting the stopped-update, native-command,
  live Core/Shell, lost-exchange-acknowledgement and native copy/exchange cases
  passed all **five distinct cases**. The live case initially could not bind its
  loopback listener under the tool sandbox; its permitted rerun passed in
  **14.034 seconds**. The stopped/live pair passed again after the definition
  precheck, **2 cases in 16.127 seconds**.

The complete command then passed under an actual Debian 13/systemd 257 user
manager in a disposable offline container. Its native candidate executable ran
`shell desktop normal-update-plan` and `normal-update` with real service readback,
private inventory, SQLite binding, file custody and atomic exchange. Both private
registrations completed. The running instance retained its MainPID, control
socket, instance identity and browser origin; its Core/Shell status endpoint
returned 200. The second instance remained stopped. Reinspection reported
`already_installed` without another restart, and an ordinary systemd stop/start
launched the updated command successfully. Both units and the container were
removed. No host directories were mounted.

Release authentication and source-package coordinates remain explicit synthetic
fixture seams. The first setup attempt tried to rename a fixture across the
container's temporary/home filesystems and failed before service registration;
copying the initial fixture corrected that setup without a product change. The
successful result is
`/private/tmp/brane-linux-composed-update-20261019/attempt-2.json`, with its log,
manager log, earlier failure and runner sources alongside it. Focused logs are
`/private/tmp/brane-linux-direct-update-20261019.log`,
`/private/tmp/brane-linux-direct-update-definition-20261019.log` and
`/private/tmp/brane-macos-direct-update-{regression,loopback,definition}-20261019.log`.

Scoped Ruff/format, final diff and all four affected-directory structure checks
passed. This completes Linux's composed direct-update mechanism, not authenticated
installer acquisition, desktop update presentation, shared package coordination,
APT/DNF hooks, login/reboot qualification or release qualification. No exhaustive
suite, dependent repin, release build or public publication ran.

## Linux signed-repository bootstrap — 2026-10-19 R&D

The owner approved the Linux repository trust proposal. ADR-162 now records the
bounded acquisition rule, with the register spine, security policy and focused
architecture checks updated together. Its existing acquisition section shares
common trust/authority rules without changing macOS verification or adding an ADR
identity or normative companion. This is implementation authority, not qualification.

`tools/web_shell/delivery/linux_installer.py` renders an inert, explicit-release
Bash installer from owner-selected channel, fingerprint, architecture and native
package coordinates. It never discovers a latest version or replacement key from
the feed. Canonical HTTPS URLs, full fingerprints and bounded package/version
syntax are checked before rendering. Staging/production URLs are separate; R&D
package names cannot render a production bootstrap. Distinct real channel keys
still need owner provisioning; this renderer does not create them.

The complete function is parsed before execution when piped to Bash. Installation
requires the exact `--version`, Linux/CPU/native-manager agreement and normal root
package authority. The script requires existing OS `curl`, GnuPG and standard
utilities; automatic prerequisite setup is not yet implemented. It accepts one
pinned public identity, refuses redirects, serializes bootstrap configuration and
preserves differing operator-owned configuration for explicit review.
An unreadable/damaged native package database stops preflight; it cannot be
interpreted as an absent package and accidentally enter an installation path.

APT uses a separate initial source/cache with scoped `Signed-By`, mandatory refresh,
native signature/hash/date/expiry checks, and an explicit check that the authenticated
cached `InRelease` contains `Valid-Until`. The publisher controls that signed expiry;
the installer imposes no additional seven-day publication cadence. It downloads and
checks the exact native package coordinates before adding persistent configuration.
An origin preference admits only the Branespace package name from the repository
host. Normal OS repositories remain available for dependency resolution. DNF5 uses
both repository and package verification, disables unavailable-repository fallback,
and restricts the explicit package to the selected repository while allowing ordinary
OS dependencies. Neither path executes application onboarding or chooses storage.

Initial installation is the current executable slice. Existing/partially installed
packages are refused so this helper cannot bypass the accepted coordinated-update
boundary. Package hooks, multi-user coordination, DNF4 support, automatic prerequisite
installation and update presentation remain work. No public install endpoint is live
from this change. Release-selection validation before signing, immutable feed publication,
real channel-key custody and Site/R2 staging integration are separate remaining steps.

### Focused checks and real native rehearsal

Local verification command:

```sh
python -B -m unittest \
  tests.unit.release.web_shell_delivery.test_linux_package \
  tests.architecture.application.test_desktop_service_boundary \
  tests.architecture.repository.test_project_metadata.AcceptedBrowserShellBindingAdrTests \
  tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_adr_numbers_are_unique_and_match_titles \
  tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_adrs_have_valid_dates_core_sections_and_statuses \
  tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_adr_references_resolve \
  tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_current_decision_spine_contains_only_accepted_adrs \
  tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_current_decision_spine_is_the_complete_accepted_corpus \
  tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_accepted_status_metadata_does_not_reference_proposed_adrs \
  tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_cross_adr_amendments_have_reciprocal_metadata
```

The command ran 46 checks: 45 passed on macOS, with the native Linux set-ID case
skipped there. The existing offline unprivileged Linux runner then passed that case
and all five installer preparation tests (six passed). No exhaustive product suite
or dependency repin ran. Bash syntax, scoped Ruff/format, ADR structure, final diff
and all three affected source-directory structure checks passed.

The generated script itself ran against actual APT 3.0.3 on Debian 13 and DNF5
5.4.6 on Fedora 44, both arm64/aarch64. The existing full R&D application packages
were reused; only disposable repository metadata/signatures were prepared. A fresh
one-day OpenPGP fixture key stayed in the separate signer container. Client tests
used loopback HTTPS with a disposable CA, no external network and no host mounts.
The unrelated Oracle container and live development home were untouched.

APT passed 13 scenarios: wrong key, extra public identity, unsigned metadata,
changed metadata, changed package bytes, expired signed metadata, missing signed
expiry, exact successful install/payload verification, refusal to replace an existing
installation, failed refresh with a warm cache, redirected key, and preservation of
changed operator configuration, and damaged native package database. The repository's
unrelated package had no eligible candidate. DNF passed the 12 corresponding applicable scenarios, including rejection
of an unsigned RPM under otherwise valid signed metadata; it makes no signed-expiry
claim. Native configuration readback confirmed both signature controls and package
name scoping. Both positive installations passed native payload verification and were
removed before cache-failure checks. No instance or startup entry was created.

The first harness setup encountered overlay-filesystem cross-device directory moves;
copying the disposable OS-source configuration fixed that setup. APT then exposed
the test server's HTTP/1.0 TLS-close behavior, before successful repository verification;
using persistent HTTP/1.1 fixed the harness. Those failed APT results were preserved
and are not counted as security-check passes. URL parsing silently stripped embedded
newlines; canonical-input validation now rejects it, with a regression case. Final
review also found that a failed package query could appear to mean "not installed."
Native database faults now stop explicitly before key fetch, with real fault checks
in both clients followed by successful intact-database workflows. Review removed an
unnecessary client expiry cap and reran APT with publisher-controlled expiry.

Commands inside the disposable clients were:

```text
python3 -B /var/tmp/bootstrap/probe_client.py apt
python3 -B /var/tmp/bootstrap/probe_client.py dnf
python3 -B /var/tmp/bootstrap/probe_client.py apt --case changed-configuration
python3 -B /var/tmp/bootstrap/probe_client.py apt --case redirect
python3 -B /var/tmp/bootstrap/probe_client.py dnf --case changed-configuration
python3 -B /var/tmp/bootstrap/probe_client.py dnf --case redirect
python3 -B /var/tmp/bootstrap/fault_database.py apt
python3 -B /var/tmp/bootstrap/fault_database.py dnf
```

Reports, generated bootstrap, fixture/harness sources and input digests are retained
under `/private/tmp/branespace-linux-bootstrap-20261019`, including `apt-attempt-1`,
`apt-passed` and `dnf-passed`. Disposable containers were removed after inspection;
no production keys, Cloudflare publication, release artifacts or qualification were
created. Native behavior follows [APT's scoped signature chain](https://manpages.debian.org/trixie/apt/apt-secure.8.en.html)
and [DNF5's repository-scoped install with ordinary dependency resolution](https://dnf5.readthedocs.io/en/latest/commands/install.8.html).

## Linux package inspection and local repository signing — 2026-10-19 R&D

The approved Linux acquisition policy now has a local repository preparation
command, `tools.web_shell.delivery.linux_repository`. This remains an explicit
`branespace-rd` staging rehearsal: it cannot prepare production coordinates,
upload files, provision a real channel key or declare release qualification.
It reuses existing application and native package bytes; no application rebuild,
compatibility-lock generation or dependent-repository repin occurred.

Before any signing command, `linux_package_inspection` captures the exact selected
package and compares its native archive with the selected application's complete
inventory. TAR and newc CPIO records are read without extraction or execution,
with bounded chunk reads and native decompression into a size-limited private
file. Paths, file bytes, types, owners, modes, symlinks and entry completeness must
match. Traversal, hard links, special files, elevated modes, extra/missing entries,
unbounded extended metadata and trailing archives are refused. SHA-256 binds
application/package contents; MD5 is used only for Debian's installed-file list.

DEB control files must match the initial-install fixture exactly. RPM headers must
match coordinates, dependency declarations, file authority and permitted package
identities, without maintainer scripts, triggers, file capabilities, relocation,
replacement declarations or extra weak dependencies. These are checks for the
current script-free initial-install package, not a decision to exclude the approved
future coordinated-update hooks. Archive inspection by itself records that release
admission has not run and publication is ineligible.

The repository command then invokes the explicitly selected trusted application's
existing `shell desktop verify` command, unprivileged, with an unused instance path.
It requires the exact verified result, no instance creation, and unchanged input
inventory. It never executes an application extracted from the package. This is
trusted local build input, not a sandbox against malicious same-user application
code. Failed archive or release admission stops before key export or signing.

Only then does it use an existing private signing home and the selected full public
fingerprint. The command creates no keys and exports only the selected public key.
APT output has signed expiry, SHA-256 package coordinates, compressed/uncompressed
indexes and `by-hash` aliases. RPM output is signed, checked against an isolated
key database, inspected again after signing, and indexed with digest-named metadata.
DNF's catalog receives its separate detached signature. Both catalog signatures
are verified against an isolated keyring. An unsigned RPM's successful digest-only
check is explicitly insufficient.

`repository.json` records exact public object hashes/sizes and an upload order that
puts immutable packages/indexes before aliases and catalogs. This is a local plan,
not proof of an upload or atomic publication. Cloudflare/R2 immutable-object checks,
Site routing/catalog publication, real channel-key provisioning, non-R&D package
coordinates and qualification remain unfinished. Native package updates and the
other lifecycle work listed above remain part of the active goal.

### Focused and native checks

```sh
python -B -m unittest \
  tests.unit.release.web_shell_delivery.test_linux_package \
  tests.architecture.application.test_desktop_service_boundary
ruff check --no-cache tools/web_shell/delivery/linux_package_inspection.py \
  tools/web_shell/delivery/linux_repository.py \
  tests/unit/release/web_shell_delivery/test_linux_package.py
```

The focused command ran 47 checks: 46 passed on macOS, with the native Linux set-ID
case skipped. The package/repository module's 36 tests also passed on Linux,
including that case. Coverage includes archive tampering and allocation bounds,
native checksum ordering, large streamed RPM metadata, signing-gate ordering,
key identity/custody, expiry, signature-versus-digest evidence, no-instance release
verification, and catalog publication order. Ruff, formatting, affected-directory
structure checks and diff checks passed. No exhaustive product suite ran.

The original full arm64 application (13,830 inventory entries) and approximately
256 MB DEB/257 MB RPM passed the actual native archive checks. Full application
release verification returned `verified` without creating a home. Repository
preparation then completed for both formats using a new one-day disposable key
inside the offline Debian 13 test container. The signed RPM passed the same complete
payload comparison again. APT 3.0.3 consumed the generated signed catalog, downloaded
the exact DEB and rejected a modified index with `Hash Sum mismatch`. Fedora 44's
DNF5 5.4.6 consumed the generated catalog, downloaded the exact signed RPM, verified
its signature, and rejected a modified catalog with `Bad PGP signature`. These
consumer checks used local file transport and isolated native state; the preceding
bootstrap rehearsal separately covered HTTPS and initial installation. This slice
did not install Branespace, create an instance or register startup.

The native loop corrected Debian path-component checksum ordering and streamed RPM
metadata beyond the command logger's 1 MiB output limit. RPM imports require the
armored public export, while `gpgv` uses the binary keyring; both formats are now
supplied explicitly. Failed attempts were retained. Container-copy ownership and
hard-link restrictions also caused harness failures before corrected consumer runs;
those failures are not counted as verification passes.

Reports, public outputs, harnesses and source digests are retained under
`/private/tmp/branespace-package-inspection-20261019`. Native CLI inputs and outcomes
are recorded alongside `debian-reports.tar`, `rpm-inspection-reports.tar` and the
DNF consumer logs. Only public/test records were exported. Disposable signing keys
were removed, the temporary Fedora consumer was removed, and the two reused fixture
containers were returned to their stopped state. The live development home and
database services were untouched. No production key, public endpoint, Cloudflare
upload or canonical release evidence was created.

## R&D checkpoint: Linux delivery through the staging Site (2026-10-19)

The companion `branespace_web` change `1d61ad7` on
`codex/linux-application-staging` adds the Linux application-repository URL space
to the existing read-only Site download handler. It uses the separate staging
application R2 bucket and an explicit staging channel. Package and index digest
paths must match their mapped object hashes. Immutable objects retain long-lived
caching; public keys, signed catalogs and APT index aliases use `no-store` so a
native refresh receives current catalog bytes. Signing keys remain outside the
Worker. These are delivery rules under the accepted acquisition amendment, not
new application or repository signing authority.

The 23 focused Site tests, strict Worker typecheck and disposable local R2 checks
passed. A Worker-only staging deployment retained existing site assets. Fourteen
paths backed by twelve unique R2 objects were rehearsed with freshly signed inert
DEB/RPM fixtures, containing only test text and no Branespace application. Uploads
used SHA-256 and absent-key conditions, followed by stored checksum/size checks.
All fourteen HTTP GET/HEAD probes matched exact bytes and cache behavior. Native
APT 3.0.3 and DNF5 5.4.6 authenticated the staging HTTPS metadata and downloaded
the exact packages; the RPM signature also passed independent native verification.
Neither client installed the fixture. This supplements the previous full-package
local repository rehearsal; it does not qualify or publish those application bytes.

The final staging version is `77f0f54b-8361-447f-8c7a-fb403ea7f24c`, with an empty
download map. All fixture mappings and owned objects were removed and checked.
Staging homepage/OAuth metadata and production homepage hashes stayed identical;
production's deployment did not change. The temporary signing key and Fedora
consumer were removed, and the Debian fixture was disconnected and stopped again.
The current development home, database containers and private application packages
were untouched. Reports and one-use harnesses are retained privately under
`/private/tmp/branespace-linux-delivery-20261019`; detailed commands and limitations
are in the companion repository's `docs/CLOUDFLARE_DEPLOYMENT.md`.

Scoped source/test/script structure checks and diff review passed. The web
repository's existing parent layout violations remain documented and unchanged.
No exhaustive suite, dependency repin, application rebuild or release qualification
ran. Full-size upload transport, reusable publication tooling, real channel-key
custody, native coordinated updates and the remaining five-part lifecycle work
remain open. The active goal is not complete.

### Full-size staging transport R&D (2026-10-19)

The previous small R2 probes did not establish a usable full-size upload path.
Wrangler's direct binding proxy rejected a stream without known length. An
explicit-length bridge passed a 1 MiB remote roundtrip, but both RPC and loopback
variants failed on generated 300 MiB uploads after about 50 MiB was supplied.
This establishes a development-proxy problem, not an R2 storage-size limit. The
four remote experiment keys were subsequently reconciled and confirmed absent.
No application bytes or new download mappings were exposed.

Companion web commit `5e88642` adds an operator-only direct S3 transport, using the
official AWS SDK pinned as a development dependency. It streams one selected
regular file, verifies expected source bytes/custody, uses a native SHA-256 and
absent-key PUT, and checks remote metadata. It cannot select production, create
public mappings, sign or admit a release. Durable private receipts distinguish an
acknowledged write from an unknown outcome; inspection observes the exact object
without retrying, deleting or claiming an absent in-flight write has failed.

All 11 focused checks passed against a loopback S3 protocol fixture using the
actual SDK. They cover source mutation, checksum/custody failures, conditional
conflict, interruption after storage, receipt preservation and narrowly scoped
static credentials. A separate 300 MiB-plus-17-byte stream passed exact length
and digest checks. Stream cleanup was corrected to follow the final file identity
check. Scoped structure/diff checks passed; existing locked dependency versions
and integrities were unchanged (25 new dependency records).

Real direct-S3 verification, including checksum visibility through the Workers
R2 binding, is pending the owner's bucket-scoped credential profile. The owner
was asked to store it locally, without sending secrets in chat. This does not
block the remaining native package-update implementation. Detailed commands and
the credential profile are in the companion deployment runbook; remote failure
and reconciliation records are under
`/private/tmp/branespace-large-delivery-20261019`. No public release, new hosted
upload service, application rebuild, repin, exhaustive suite or qualification ran.

### Direct R2 transport and Linux consumer inventory R&D (2026-10-19)

The owner supplied the staging access keys locally. The scoped private profile
was configured without displaying its values. The direct SDK uploader then
passed real remote checks with separate 1 MiB-plus-17-byte and
300 MiB-plus-17-byte synthetic inputs: acknowledged conditional PUT, stored
SHA-256/length, full streamed GET and rejection of changed bytes at the same key.
The larger upload completed in 112.6 seconds; its full check completed in 130.0
seconds. These are fixture observations, not a performance guarantee.

Workers' native R2 binding independently observed the exact checksums and byte
ranges required by Site delivery. Native `BadDigest` rejection created no object;
already-present input was reused without another PUT and the receipt inspection
remained read-only. Both uploaded objects were deleted and independently checked
absent through S3, together with the rejected key. This second check reconciled
Wrangler's cleanup connection-loss diagnostics. The local generated payloads
were removed and reports/scripts retained under
`/private/tmp/branespace-large-delivery-20261019`. The staging Site map remained
empty at version `77f0f54b-8361-447f-8c7a-fb403ea7f24c`; asset hashes and production
deployment were unchanged. No application or catalog was published. Reusable
publication composition and real release-key custody remain separate work.

The next Linux package-update slice adds a native content-free consumer inventory
under `tools/web_shell/package_linux`. This implements ADR-162's accepted shared
consumer boundary without a privileged resident service or a kernel abstraction.
The package owner initializes one root-owned sticky directory beside its fixed
application. Ordinary users publish private records under their actual OS UID;
file ownership, canonical closed records and sticky-directory protection prevent
one ordinary user from altering or retiring another's entry. Records carry only
UID, registration/installation identity, exact selection/startup-definition hashes
and preparation/active/retirement state. They survive process exit and logout.

An exact compare-and-set transition retains interrupted publication for explicit
owner inspection. A root-only snapshot holds the directory's exclusive lease,
checks bounded records and returns a deterministic digest. Incomplete records,
unsettled registration/retirement, changed custody or an existing native update
marker postpone. The owner can hand that lease into the existing native
application guard; the durable marker then excludes registration changes and
new application leases across hook gaps. Snapshot currentness is rechecked before
acting. This inventory does not authenticate candidate bytes, prove work
settlement, inspect homes, or authorize private storage maintenance. The normal
coordinator must still compose those owners.

The registry is cooperative same-user operational state. Host-native code can
ignore advisory locks or damage its own records; other-user spoofed/malformed
entries cause postponement, never silently disappearing from an inventory.
The separate application lease prevents active code from being replaced. Host
administrators and hostile same-user code retain the existing trust exclusions;
this is not a denial-of-service containment claim.

The exact focused commands were:

```text
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/branespace-linux-consumers-20261019/run_tests.py \
  tests.system.package_lifecycle.test_consumer_registry

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/branespace-linux-consumers-20261019/run_sanitized_tests.py \
  tests.system.package_lifecycle.test_consumer_registry
```

The first passed **15 cases in 0.371 seconds** in a disposable offline Linux
container, with root and two distinct ordinary UIDs. Checks cover actual native
file ownership, competing writers, dormant records, bounded parsing, stale
compare-and-set, link/special-file rejection, partial writes, namespace-flush
failure, the 4,096-record bound and native application-guard handoff. Two active
users each independently prevented the guard; after both exited, its persisted
marker continued to reject starts and registration changes after the guard
process exited. These are composed native primitives with inert fixture images,
not an installed systemd/apt/dnf workflow. The same 15 cases passed with address
and undefined-behavior sanitizers (leak checking disabled; address
or undefined-behavior findings terminate the test process). The checks now reside
under system/package_lifecycle, matching their actual UID/native scope and keeping
the release-test directory within its existing structural limit.

Review checked the snapshot/marker handoff, same-user advisory-lock limitation,
record parsing and failure durability. It added the snapshot namespace flush and
the composed two-user guard scenario. Scoped Ruff, final diff checks and the
complete affected `tools/web_shell`, `tests/system` and `tests/unit/release`
structure checks passed. The final sanitized invocation passed in 0.964 seconds.

The product startup/registration integration, per-user package coordinator,
explicit interrupted-record repair and APT/DNF hook wiring remain unfinished.
No privileged helper was installed, private home or database was opened, native
package was changed, release artifact rebuilt or compatibility repository repinned.
Full integrated rehearsal and release qualification remain open.

## R&D checkpoint: Linux package registration in service workflows (2026-10-19)

The native inventory now has a closed command in the actual Linux launcher,
before Python or the desktop UI loads. Root can initialize its fixed adjacent
store; ordinary users can observe or compare-and-set only their own bounded
records. The command derives the application from its mapped executable, retains
the native application lease, bounds its input frame and wait, and never accepts
a home, command, application override or credential. The desktop launcher does
not expose this administrative command.

Root-owned packaged Linux installations now use this command from the existing
same-user service owner. Installation records `preparing` before saving a private
selection or publishing the systemd unit, then records `active` after publication
and enablement are verified. Start, status and quiet login require exact active
selection and startup-definition hashes. Removal records `retiring` before
removing the OS registration, removes its shared record only after that operation
succeeds, and retains private selection/state until afterward. Direct user-owned
applications keep their existing private inventory; no instance data has moved
into this operational store.

An explicit service install can finish an identical interrupted preparation;
an unconfirmed disable retains both the startup definition and the retiring
record for an explicit removal retry. A failure after deleting the unit but
before confirming its retirement remains visible and preserves the selection.
That latter reconciliation, partial native record repair and acknowledgment-loss
recovery are still required work, not claimed complete by these checks.

The R&D DEB `postinst configure` and RPM `%post` now call only the fixed native
initializer. Reconfiguration is idempotent and retains existing user records;
Debian abort actions do not initialize or repair anything. Archive inspection
admits this exact hook/interpreter and rejects additional script content or
triggers. The previous preparation-report assertion that all runtime scripts
were absent is replaced by `package_consumer_initialization_only`. Native
package-manager update/removal coordination is still not wired: these remain
initial-install R&D packages, not qualified distribution artifacts. The hook
semantics follow [Debian's maintainer-script contract](https://www.debian.org/doc/debian-policy/ch-maintainerscripts.html)
and [RPM's scriptlet contract](https://rpm.org/docs/latest/manual/scriptlet_expansion).

Focused verification:

```text
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest \
  tests.unit.app.desktop.test_management tests.unit.app.desktop.test_runner \
  tests.unit.app.desktop.test_systemd \
  tests.unit.release.web_shell_delivery.test_linux_package \
  tests.architecture.application.test_desktop_service_boundary

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/branespace-linux-consumers-20261019/run_sanitized_tests.py \
  tests.system.package_lifecycle.test_consumer_registry \
  tests.system.package_lifecycle.test_consumer_command \
  tests.system.package_lifecycle.test_initial_package

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/branespace-linux-consumers-20261019/run_tests.py \
  tests.system.package_lifecycle.test_registration_workflow

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-linux-entry-builder-20261019/run_tests.py \
  tests.unit.release.linux_runtime.test_launcher \
  tests.unit.release.linux_runtime.test_desktop_protocol \
  tests.unit.app.desktop.test_systemd
```

The macOS command passed 82 checks, with one native Linux set-ID check skipped.
The native inventory/command/hooks passed 25 ASan/UBSan checks; the composed
same-user workflows passed eight more checks against actual native records and
private service files. Their systemd bus and release/runtime admission are
fixtures, not a claim of a real package-manager/service rehearsal. The additional
38 Linux checks had one fixture link failure: the paused launcher needed the new
native source files. After adding those sources, its exact replacement-race case
passed; the other 37 had already passed. The initial lease-observation test also
had a harness race; observing pipe consumption now establishes custody without
racing an exclusive lock against entry.

Actual native tools built and inspected a 2,682-byte inert DEB and 9,344-byte inert
RPM. Both matched their exact payload and hook, and both rejected an added hook
command. These tiny fixtures contain no runnable Branespace release and were not
installed. Container-only Python traversal and missing compiler/cpio issues were
diagnosed before completing that check. Native execution stayed in the separate
compiler fixture; the archive fixture reused the cached cpio tool temporarily.
The reused container's permissions/tool changes were restored and it was stopped.
Reports, source snapshot and probe remain under
`/private/tmp/branespace-linux-consumers-20261019`.

Review covered registration ordering, exact-coordinate admission, malformed
frames, other-user mutation, application leases, failure visibility and native
hook admission. Scoped Ruff, formatting, diff and affected structure checks
passed without adding exclusions. No live home/database, public endpoint,
compatibility pin, qualified release artifact or production deployment changed.
The same-user package coordinator, interrupted-operation reconciliation, complete
APT/DNF update/uninstall integration and full integrated rehearsal remain open.

## R&D checkpoint: ordinary controls finish Linux registration retries (2026-10-19)

Interrupted setup and removal now project actionable native controls. An exact
shared `preparing` registration offers **Finish enabling background startup**;
the explicit action verifies the release and settles any foreground runtime
before retrying publication. A `retiring` registration offers **Finish disabling
background startup**, including when the previous attempt already deleted the
systemd unit. Open, ordinary start and quiet login cannot revive that retirement.
The CLI uses the same service owner and reports the corresponding closed reason.

A native systemd 257.13 experiment in an offline, mount-free disposable container
confirmed that `is-enabled` can return `not-found`/4 while a dangling startup link
still exists. Repeating native `disable --no-reload` returned success and removed
that link. Removal therefore repeats native disable, reloads the manager and
requires an absent definition, no loaded fragment or drop-ins, no PID/cgroup and
an inactive/failed unit before deleting the shared record. A missing file alone
is insufficient. The query-only missing-file path rejects active and foreign jobs
before any cleanup command. Systemd's [v257 property-query implementation](https://github.com/systemd/systemd/blob/v257/src/systemctl/systemctl-show.c#L2030-L2067)
also confirms that `show` returns properties for an absent unit; its return-code
semantics differ from `is-enabled`.

A private removal latch survives loss of the shared-record deletion acknowledgment.
An explicit retry temporarily restores its exact shared retirement record while
re-verifying native removal. No private home or command enters the shared record.
If private selection deletion has already committed but final status-file cleanup
fails, a new explicit install may clear that stale status only after acquiring
custody and preparing its exact shared registration. The review reproduced that
case failing before the correction; its failure output is retained at
`/private/tmp/branespace-linux-consumers-20261019/interrupted-private-cleanup-failure.log`.
Instance files remain intact throughout these scenarios.

Focused verification:

```text
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest \
  tests.unit.app.desktop.test_management tests.unit.app.desktop.test_runner \
  tests.unit.app.desktop.test_systemd tests.unit.app.desktop.test_application \
  tests.unit.release.linux_runtime.test_desktop_protocol \
  tests.architecture.application.test_desktop_service_boundary

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/branespace-linux-consumers-20261019/run_tests.py \
  tests.system.package_lifecycle.test_registration_workflow

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-linux-entry-builder-20261019/run_tests.py \
  tests.unit.release.linux_runtime.test_desktop_protocol \
  tests.unit.app.desktop.test_systemd
```

These passed **80**, **10** and **31** checks respectively. The composed workflow
uses the actual native inventory, distinct Linux UIDs and private service files;
its systemd bus and release admission remain fixtures. Native UI action projection
uses widget doubles, not a displayed Tk session. The native dangling-link
experiment did not run a user service manager or start an application. Its dedicated
account was removed and its container stopped afterward. Full installed-desktop
and package-manager rehearsal is not established by these focused checks.

Review covered lost acknowledgments, cleanup ordering, exact selections, removal
intent and native state verification. Scoped Ruff, formatting, diff and affected
structure checks passed without new exclusions. Partial native `.next` record repair,
the same-user package coordinator and complete APT/DNF update/uninstall hook wiring
remain open. No release artifact, compatibility pin, live instance, database,
production deployment or public distribution changed. This remains R&D.

## R&D checkpoint: explicit retry of partial Linux registration writes (2026-10-19)

The ordinary controls now handle recognized partial native registration writes.
Status only observes the interruption. Finish enabling and Finish disabling use
an explicit native `discard-pending` operation before re-observing the committed
record and performing the requested workflow. The operation discards an unpublished
staging prefix; it neither publishes those bytes nor treats the failed attempt as
successful. Ordinary start, quiet login, status and package initialization never
perform this repair.

The native owner requires the actual non-root UID, exact instance/registration/
selection/definition coordinates, private single-link regular-file custody, a
bounded prefix of a permitted transition from the unchanged committed phase,
and retained application/inventory leases. It rechecks the committed record and
staging identity before unlinking, then flushes the directory. A root caller,
other UID, changed selection, unknown bytes, unsafe mode, symlink, hardlink,
special file, retired base or pending application update cannot use the operation.
A flush failure reports uncertainty even if the staging entry has already gone;
it does not publish or automatically repeat anything. Same-user native compromise
remains outside the advisory custody model.

Removal intent is recorded privately before its first shared retirement write.
Consequently a partial retirement still projects Finish disabling and cannot be
mistaken for unfinished setup. The selected private service definition is settled
before this operation. Partial preparation before any private selection exists
can be retried by the ordinary explicit install; partial activation uses Finish
enabling. Unrecognized corruption remains held for owner investigation rather
than being erased. This repair does not clear the application-update marker or
reconcile a change between different release selections.

Focused verification:

```text
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/branespace-linux-consumers-20261019/run_sanitized_tests.py \
  tests.system.package_lifecycle.test_consumer_registry \
  tests.system.package_lifecycle.test_consumer_command

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/branespace-linux-consumers-20261019/run_tests.py \
  tests.system.package_lifecycle.test_registration_workflow

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest \
  tests.unit.app.desktop.test_management tests.unit.app.desktop.test_runner \
  tests.unit.app.desktop.test_systemd tests.unit.app.desktop.test_application \
  tests.unit.release.linux_runtime.test_desktop_protocol \
  tests.architecture.application.test_desktop_service_boundary
```

All **25** native ASan/UBSan checks, **13** composed registration scenarios and
**80** focused local checks passed. Native checks use actual Linux UIDs, files,
launcher commands and fault-injected flush failure. The composed scenarios retain
the earlier explicit systemd-bus/release-admission fixtures; these results are not
a full installed-desktop or package-manager rehearsal. Review examined incomplete
prefix ambiguity, unchanged-base checks, removal intent, absent acknowledgment,
other-user custody and the retained update hold. Ruff, formatting, diff and
affected structure checks passed without adding exclusions.

The same-user package coordinator and complete APT/DNF update/uninstall hook wiring
remain the next implementation work, followed by disposable integrated rehearsal.
No qualified artifacts, compatibility pins, live homes or public deployments changed.

## R&D checkpoint: Linux package owner inspection (2026-10-19)

The native package command can now match one registered UID's public coordinates
against its actual private startup inventory. Root retains the application and
shared-inventory leases, drops a bounded child to the account's native UID and
groups, clears capabilities, and starts the fixed installed inspection entrypoint
with a clean environment. Only that ordinary-user process opens private selections
and takes their existing registration/operator locks. No private home, credentials,
service command or diagnostic crosses back to the package owner: its response
contains only the digest of the already-public input records. The account home
comes from native account data, never installer input.

Inspection rejects changed or omitted private consumers, unknown owners, unsafe
native custody, unexpected output and an unavailable interpreter. It neither stops
an instance nor proves update readiness. Existing content-free private custody
lockfiles may be created; no domain or lifecycle state is changed. The native
parent owns and bounds this inspection child only, not a live Core. It checks the
signal capability before spawning, handles inherited ignored SIGCHLD, preserves
the child application lease and bounds cleanup if the child does not settle.

The timeout experiment initially exposed an unbounded cleanup wait when the
restricted container lacked permission to signal its dropped-UID child. That
failure is preserved in
`/private/tmp/branespace-linux-consumers-20261019/owner-timeout-failure.log`.
The corrected fixture proves both denial before spawning without that capability
and timeout cleanup with it. Root's ability to signal a helper is not a claim
that a conversation or external effect has settled.

Focused verification:

```text
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/branespace-linux-consumers-20261019/run_owner_sanitized_tests.py \
  tests.system.package_lifecycle.test_owner_inspection

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-linux-entry-builder-20261019/run_tests.py \
  tests.unit.release.linux_runtime.test_launcher

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest \
  tests.unit.app.desktop.test_application tests.unit.app.desktop.test_management \
  tests.architecture.application.test_desktop_service_boundary
```

All **8** owner ASan/UBSan checks, **12** launcher checks and **38** focused local
checks passed. The preceding combined native command/owner run also passed **17**
ASan/UBSan checks. Actual Linux UIDs, pipes, native leases and private service files
are exercised; release/home admission is an explicit inert fixture, with no live
Core, database or systemd service manager. Final review covered privilege dropping,
closed output, process ownership, bounds, private inventory matching and custody.
Scoped Ruff, formatting, diff and affected structure checks passed.

Candidate preflight, held same-user preparation and settlement, dormant-consumer
reconciliation, complete APT/DNF hooks and a disposable integrated package update
remain unfinished. This inspection is a prerequisite, not a successful update or
release qualification. No live instance, release pin or public deployment changed.

## R&D checkpoint: APT candidate and removal hook (2026-10-19)

The next integration point has been exercised with actual APT 3.0.3 in a fresh,
offline container. Its version-3 `DPkg::Pre-Install-Pkgs` protocol exposes the
candidate's local file before `preinst` and unpack, and exposes a removal before
`prerm` and deletion. This matches the documented
[APT hook interface](https://manpages.debian.org/trixie/apt/apt.conf.5.en.html).
The application can therefore inspect the already-downloaded package without
adding a user-visible preparation command or depending on an archive path being
available inside a package's later maintainer script.

The committed native-manager experiment builds two tiny inert DEBs, installs
version 1, observes the exact version-2 archive and its digest while version 1 is
still installed, then rejects the transaction. Both the old file and package
database version remain unchanged, and `preinst` has not run. A subsequent allowed
transaction reaches version 2. The same hook rejects removal before `prerm`, then
permits removal on a separate explicit invocation. Nothing starts a Branespace
instance or inspects private data.

```text
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/branespace-linux-consumers-20261019/run_apt_candidate.py
```

The grouped scenario passed in under one second; Ruff, formatting, diff and test
directory structure checks passed. The container had no networking or writable
host mounts and was removed afterward. This is an unsigned local-package
experiment, not repository authentication, installed Branespace coordination or
release qualification. The hook is not shipped/enabled in a package yet. Its
native coordinator must still bind candidate verification, per-user preparation,
the application hold and exact completion. DNF's corresponding interface and
the complete update/uninstall workflow remain to be exercised.

## R&D checkpoint: DNF5 candidate and removal hook (2026-10-19)

Actual DNF5/libdnf5 5.4.6 on the disposable Fedora 44 arm64 fixture now passes the
corresponding native-manager experiment. A small test-only C++ plugin uses
libdnf5's `pre_transaction` callback and the package's `get_package_path()` API.
The callback obtains the actual local archive path, including the downloaded
cache path for a repository package; it does not reconstruct a path from repository
metadata. The documented [DNF5 workflow](https://dnf5.readthedocs.io/en/latest/dnf5_workflow.html)
places this callback after download/signature checking and the RPM transaction
test, before the RPM transaction. The native
[plugin interface](https://dnf5.readthedocs.io/en/latest/tutorial/plugins/libdnf5-plugins.html)
provides the integration point without loading application Python as root.

Both local-file and loopback-repository cases build tiny inert RPMs, install
version 1 and read the exact version-2 archive while version 1 remains installed.
The bytes captured inside the callback match the candidate hash. A native stop
request prevents the upgrade before its scriptlet or payload change; a separate
allowed invocation reaches version 2 and reports completion afterward. Rejected
removal preserves both files and the RPM database entry, before its removal
scriptlet. A separate allowed removal retires the inert package and reaches the
completion callback. APT's focused scenario now also explicitly checks its
database entry after rejected removal.

```text
/usr/local/bin/docker exec -e BRANESPACE_DISPOSABLE_PACKAGE_TEST=1 \
  branespace-rpm-fedora-rd-20261016 /usr/bin/python3 -I -B -c \
  'import sys,unittest;sys.path.insert(0,"/var/tmp/branespace-dnf-hook-20261019");unittest.main(module=None,argv=["unittest","-v","test_dnf_candidate"])'
```

The **2** native DNF scenarios passed in 2.7 seconds, and the final APT scenario
passed in 0.7 seconds. The native fixture compiles with `-Wall -Wextra -Werror`;
Ruff, formatting, diff and affected directory structure checks passed. Native logs
are retained in `/private/tmp/branespace-linux-consumers-20261019/`. Standard
Fedora build tools were installed only in this disposable container. It had no
network connection or host mounts during the scenarios; its inert package was
removed and the container stopped afterward. The hook is loaded only by the
explicit test command's temporary configuration, never globally.

These are deliberately unsigned, synthetic manager-interface tests. Signature
checks are disabled only for these test packages; they do not change the admitted
signed-feed bootstrap or establish authentication evidence. No Branespace runtime,
user database, qualified artifact, compatibility pin or public feed was changed.
DNF4 and complete Branespace update/uninstall coordination remain unverified. The
next implementation can use these demonstrated native hooks to stage the exact
candidate, prepare same-user consumers, retain the application hold and finish
registration/restart; a hook's return code alone does not prove that workflow.

## R&D checkpoint: same-user package candidate preflight (2026-10-19)

The native package inspection command can now run a staged candidate's fixed
preflight entrypoint under a registered ordinary account. Root holds the installed
application lease, candidate lease and shared registration inventory. Before
execution it validates the candidate's complete inert tree as root-owned and
not writable by ordinary users; after inspection it requires the same tree
fingerprint and public inventory. Candidate and installed paths must be distinct,
canonical and non-overlapping. Archive authentication remains the owning
installer's prerequisite, not a consequence of root ownership or this command.

After the native UID/group/capability drop, the candidate derives private homes
from the account's existing selections. Its release/runtime admission, exact
service definitions, running-state observation and selected-storage compatibility
use the same preflight implementation as direct updates. SQL and provider-specific
behavior remain behind the selected storage composition. Root receives only an
integer result bound internally to the already-public request digest. No private
home, storage coordinate, credential, diagnostic or service command is returned.

The new disposable test uses an actual initialized SQLite database, paired
installation metadata, private selections and native public registrations. It
checks successful read-only inspection, rejected release verification, unavailable
storage without fallback initialization, uncertain service state, unsafe candidate
ownership/modes, aliases/overlap, ordinary-user invocation, both application leases
and a candidate modified during inspection. Portable runtime/release verification
and loaded systemd readback are explicit fixture substitutions. No Branespace
service or package transaction runs in that fixture. Existing empty custody
lockfiles may be created; database and registration bytes remain unchanged.

Focused commands:

```text
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/branespace-linux-consumers-20261019/run_owner_sanitized_tests.py \
  tests.system.package_lifecycle.test_candidate_preflight \
  tests.system.package_lifecycle.test_owner_inspection

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-linux-entry-builder-20261019/run_tests.py \
  tests.unit.app.desktop.test_replacement.NormalDirectUpdateTests.test_stopped_update_replaces_and_registers_without_start_or_pairing \
  tests.unit.app.desktop.test_replacement.NormalDirectUpdateTests.test_exact_installed_candidate_is_a_noop_without_database_access \
  tests.unit.app.desktop.test_replacement.NormalDirectUpdateTests.test_required_schema_recovery_blocks_before_staging_or_stop \
  tests.unit.app.desktop.test_replacement.NormalDirectUpdateTests.test_two_consumers_include_code_only_database_admission_and_stopped_state \
  tests.unit.app.desktop.test_replacement.NormalDirectUpdateTests.test_running_and_stopped_consumers_complete_in_one_operation \
  tests.unit.app.desktop.test_replacement.NormalDirectUpdateTests.test_loaded_dropin_refuses_before_preparation_or_replacement

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tests.unit.app.desktop.test_replacement.NormalDirectUpdateTests.test_running_and_stopped_consumers_complete_in_one_operation

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tests.unit.app.desktop.test_replacement.NormalDirectUpdateTests.test_exact_installed_candidate_is_a_noop_without_database_access

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest \
  tests.architecture.application.test_desktop_service_boundary
```

All **15** native account/candidate checks passed with ASan/UBSan in 45 seconds;
the preceding unsanitized candidate run passed **7** checks. Five selected Linux
direct-update checks passed. The sixth could not construct its synthetic release
because that minimal image lacks `/usr/bin/git`; the same running/stopped scenario
passed locally on macOS with a disposable home in 20 seconds. The no-op check was
rerun after final review preserved its last registration revalidation. All **11**
architecture checks, scoped Ruff/formatting, diff and affected directory structure
checks passed. Native results are retained in
`/private/tmp/branespace-linux-consumers-20261019/candidate-owner-sanitized.log`.

This is a read-only observation, not a transferable readiness receipt. It does
not settle work, stop instances, replace files, admit storage or restart services.
Held same-user coordination, dormant-consumer reconciliation, complete APT/DNF
update/uninstall hooks and integrated rehearsal remain unfinished. No qualified
artifact, compatibility pin, live instance, public deployment or release claim
changed.

## R&D checkpoint: native shared-package file completion (2026-10-19)

Linux's existing native file guard now supports root-owned APT/DNF application
replacement. It runs only from the fixed protected helper outside the replaced
tree, and never loads candidate Python or opens private homes. The pending guard
remains root-private and survives installer exit. Exact root resume can verify
the installed candidate and finish completion without repeating file replacement.
Root cannot use this entrypoint as a personal direct-update owner; an ordinary
account cannot begin, resume or complete an APT/DNF file hold.

The guard's existing content-free completion intent becomes a root-owned `0444`
receipt for Linux package installations. Same-user instance coordinators and
native service holders can independently validate the exact receipt in its
protected root namespace, absence of a pending marker and the candidate bytes.
Readback uses the existing ordinary-account client and grants no privileges or
private storage authority. Personal direct-update receipts retain their private
`0600` custody. This implements the accepted shared-owner update boundary; the
receipt does not replace per-user preparation, admission or restart confirmation.

Focused verification:

```text
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/branespace-linux-consumers-20261019/run_owner_sanitized_tests.py \
  tests.system.package_lifecycle.test_package_guard

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-linux-entry-builder-20261019/run_tests.py \
  tests.unit.release.linux_runtime.test_application_guard \
  tests.unit.release.linux_runtime.test_native_guard_client

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tests.unit.release.web_shell_delivery.test_native_application_guard.NativeApplicationGuardTests.test_published_receipt_with_pending_intent_is_still_held_until_completion \
  tests.unit.release.web_shell_delivery.test_native_application_guard.NativeApplicationGuardClientTests.test_exact_replacement_and_completion_then_independent_readback
```

All **7** shared-package checks passed under ASan/UBSan, **19** unprivileged Linux
guard/client checks passed, and **2** selected macOS regressions passed. The root
fixture exercises actual native binaries, root/non-root UIDs, protected records
and ordinary-client readback with inert application files. It verifies installer
loss, retained startup exclusion, explicit exact resume, rejected ordinary-user
mutation, read-only completion, changed/foreign/aliased receipts, later pending
holds and partial completion. A fully published receipt with its pending marker
still present is observed as unfinished until the root owner completes it; that
completion does not rewrite the receipt. Ruff, formatting, diff and affected
directory structure checks passed.

No private instance, live service, real package transaction, release artifact or
public feed was changed by these tests. The remaining integration must retain
same-user runtime/storage custody and exact private plans, reconcile the shared
registration records, and release/restart consumers only after all package and
private phases complete. This is not a complete package update or qualification.

## R&D checkpoint: private completion of a shared-package update (2026-10-19)

An ordinary instance owner can now finish its private registration after the
native APT/DNF file owner completes the exact replacement. Its held private
snapshot must reproduce the current UID's original public records and the full
native inventory digest, including other owners' inert records. The selected
private journal, admitted database identity, unchanged service definition and
exact root completion receipt remain separate requirements. No cross-user home,
database or credential is returned to the installer.

The existing native active-to-active compare-and-swap advances only the release
selection hash. A lost reply leaves the private journal selected; a later explicit
continuation recognizes the exact already-published record without repeating the
mutation. Another release, incomplete `.next` file, pending application hold or
busy public inventory cannot clear private completion. A stopped consumer retains
its stopped/attention state, retry history, database and pairing metadata. A
running native continuation now requires the advanced public registration before
it can proceed to Core/Shell readiness and clear its private journal.

The disposable test uses actual native root/non-root file custody and SQLite
with separate instance/runtime/storage locks. Root replaces inert application
files and observes only public records; the ordinary account owns all private
publication. It also verifies that another UID's registration is unchanged and
that the root inventory lease must end before ordinary-account publication.
Release authentication is explicitly substituted. The running case checks the
native continuation's private admission; it does not start a package-managed
service or exercise systemd in this fixture.

Focused commands:

```text
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/branespace-linux-consumers-20261019/run_owner_sanitized_tests.py \
  tests.system.package_lifecycle.test_package_completion

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/branespace-linux-consumers-20261019/run_owner_sanitized_tests.py \
  tests.system.package_lifecycle.test_package_completion.PackageInstanceCompletionTests.test_partial_publication_is_retained_for_explicit_repair

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tests.unit.release.web_shell_delivery.test_native_custody_restart.NativeStoppedRegistrationTests \
  tests.unit.app.desktop.test_replacement.NormalDirectUpdateTests.test_running_and_stopped_consumers_complete_in_one_operation \
  tests.architecture.application.test_desktop_service_boundary
```

The first sanitizer run passed nine scenarios; the partial-write fault fixture
incorrectly used the private-file writer in the shared sticky registry and was
rejected by that writer's ownership checks. The fixture now creates only its own
partial public file directly, and the corrected scenario passed with ASan/UBSan.
All ten package scenarios therefore passed across those runs. The original
fixture failure and corrected result are retained under
`/private/tmp/branespace-linux-consumers-20261019/` in
`package-completion-fixture-failure.log` and
`package-completion-partial-sanitized.log`.
All **22** macOS completion/restart and architecture regressions passed. Scoped
Ruff, formatting, diff and the affected directory structure checks passed. Final
review retained the distinction between root file completion, same-user public
publication and private service completion; none substitutes for the others.

The complete per-user coordinator, durable interrupted-package continuation,
partial-publication repair, dormant-instance reconciliation and native APT/DNF
transaction wiring remain unfinished. No actual package-managed service update,
release qualification, public publication or compatibility repin is claimed.

## R&D checkpoint: retained package-owner coordination (2026-10-19)

`package_owner_update` now retains one ordinary account's exact private inventory,
plans and custody through preparation, shutdown, selected-storage admission,
registration publication and completion. It uses the existing native instance
controls and same-PID restart composition. The native installer still owns the
authenticated candidate, cross-user coordination, shared inventory, application
replacement and file-completion receipt. This participant cannot replace shared
files or complete the root guard.

Before preparation, a private operational record saves the bound application
intent, original private inventory digest, prior running states and exact
storage/release evidence. The fixed guard helper is copied outside the replaced
application. A separate read-only fingerprint accepts only an entirely root-owned
Linux tree; personal fingerprint, copy and exchange retain current-user custody.
The participant holds stopped-instance runner/runtime/storage gates and retains
native custody from running instances. After publication, only the exact native
completion receipt permits public registration advancement and service completion.
Cancellation is limited to preparation; repeated or out-of-order mutating phases
are refused. Interrupted phases keep their private coordinates and existing holds.

The focused Linux fixture coordinates one or two actual SQLite instances around
native root file replacement, verifies the retained locks, preserves attention
state and pairing metadata, checks cancellation and busy runtime admission, and
rejects a changed or ordinary-user-owned candidate. A lost registration-publication
reply keeps the private journal selected and the coordinator at `completing`,
without issuing the mutation again. Another case admits a new Core artifact to
the selected SQLite database once, preserving store/history identity and checking
its canonical admission event. Only that fixture's prior code digest is synthetic;
database initialization, compatibility inspection and admission are real.

Focused commands:

```text
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/branespace-linux-consumers-20261019/run_owner_sanitized_tests.py \
  tests.system.package_lifecycle.test_package_update \
  tests.system.package_lifecycle.test_package_completion.PackageInstanceCompletionTests.test_stopped_owner_completes_real_storage_and_registration_after_apt_replacement

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/branespace-linux-consumers-20261019/run_owner_sanitized_tests.py \
  tests.system.package_lifecycle.test_package_update.PackageOwnerUpdateTests.test_selected_database_admission_is_part_of_the_same_retained_update

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tests.unit.app.desktop.test_bundles \
  tests.unit.app.desktop.test_replacement.NormalDirectUpdateTests.test_stopped_update_replaces_and_registers_without_start_or_pairing \
  tests.unit.app.desktop.test_replacement.NormalDirectUpdateTests.test_running_and_stopped_consumers_complete_in_one_operation \
  tests.unit.app.desktop.test_replacement.NormalDirectUpdateTests.test_partial_publication_repair_does_not_repeat_database_admission \
  tests.architecture.application.test_desktop_service_boundary

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tests.architecture.application.test_desktop_service_boundary.DesktopServiceBoundaryTests.test_shared_application_reads_preserve_private_service_and_replacement_custody
```

The initial sanitizer command passed **9** checks (eight new participant scenarios
and one existing completion regression); the subsequently added storage-admission
scenario passed separately. Results are retained in `package-owner-sanitized.log`
and `package-owner-admission-sanitized.log` under
`/private/tmp/branespace-linux-consumers-20261019/`.

The macOS regression command passed eighteen checks, skipped the Linux-only native
copy/exchange case, and exposed the shared-input architecture test's old consumer
allowlist. That invariant now includes `bundles.py` while restricting its shared
input call to `shared_fingerprint`; the corrected check passed separately. Thus
all **19** applicable macOS/architecture checks passed across those runs. Scoped
Ruff, formatting, diff and all four affected directory structure checks passed.

Portable release verification and loaded-systemd state are explicit substitutions
in the package fixture. The running package participant, real package-manager
hooks, native cross-user transport and durable interrupted-package continuation
still need integration/rehearsal. The journal is retained recovery input, not an
implemented retry path or proof that private handles survived. No live instance,
qualified artifact, compatibility pin, public feed or release claim changed.

## R&D checkpoint: native package participant transport (2026-10-19)

The ordinary-account updater now has a bounded native installer connection. A
single-threaded root coordinator retains the original public inventory and exact
application leases, forks the registered account, drops groups/capabilities and
all unrelated descriptors, then executes the staged native candidate. Before
Python starts, the candidate requires stdin/stdout to be the same local stream
socket with its actual root parent as the peer. Python repeats that check.

The initial frame contains only the canonical application intent and complete
public inventory. The account derives its home from OS account data, verifies
its private subset, and retains the existing private update context. Commands
are limited to prepare, stop, publish, finish and cancel. Every reply binds the
full initial frame; private paths, storage coordinates and exception messages
never become root responses. Terminal success requires private context cleanup
and actual child exit. A lost, malformed or mismatched response invalidates the
native session; the command is not dispatched again. Closing the channel permits
pre-stop cancellation but does not undo or replay a completed/uncertain stop.

The root coordinator keeps both application leases during inspection and
preparation, releasing its installed-image lease only after acknowledged stop.
The staged candidate remains retained throughout. The installer executes outside
both trees, so these parent leases inspect inert application bytes rather than
claiming that its own mapped image is the installed launcher. The ordinary child
still acquires the candidate's normal mapped-image lease before Python entry.

The first disposable full scenario exposed that distinction: the parent initially
used the mapped-image lease for the installed tree and was rejected before private
coordination. The corrected native scenario passes through actual UID drop,
framed commands, selected SQLite custody, root file replacement/completion and
same-user registration completion. Portable release/runtime authentication and
loaded systemd readback remain explicit fixture substitutions. No service starts.

The challenge review also found that dropping UID alone left an explicitly
inherited root file descriptor usable by the ordinary child. A fixture reproduces
that condition with an inert root-only file and a high-numbered descriptor. The
shared native handoff now closes all non-protocol descriptors before exec using
the existing descriptor-table enumerator. The regression passes for the updater;
the existing inspection workflow uses the same correction.

Focused commands actually run:

```text
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/branespace-linux-consumers-20261019/run_owner_sanitized_tests.py \
  tests.system.package_lifecycle.test_candidate_preflight

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/branespace-linux-consumers-20261019/run_owner_sanitized_tests.py \
  tests.system.package_lifecycle.test_candidate_preflight.PackageOwnerTransportTests.test_installer_descriptors_do_not_survive_the_native_privilege_drop \
  tests.system.package_lifecycle.test_candidate_preflight.PackageOwnerTransportTests.test_native_session_completes_selected_database_and_private_registration \
  tests.system.package_lifecycle.test_owner_inspection

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/branespace-linux-consumers-20261019/run_owner_sanitized_tests.py \
  tests.system.package_lifecycle.test_candidate_preflight.PackageOwnerTransportTests.test_native_disconnect_cancels_preparation_but_does_not_undo_a_stop

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-linux-entry-builder-20261019/run_tests.py \
  tests.unit.release.linux_runtime.test_launcher

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tests.architecture.application.test_desktop_service_boundary
```

The first grouped sanitizer run passed **17** checks before the descriptor and
disconnect cases were added. After the descriptor correction, the second command
passed **10** checks, including the full update and eight inspection regressions.
The disconnect case passed separately for both prepared and stopped states.
Across these runs, **27 distinct** native candidate/participant/inspection checks
passed. All **12** ordinary Linux launcher checks and **11** architecture checks
also passed: **50 distinct** focused checks in total. Ruff, formatting, diff and
all affected source-directory structure checks passed. No exhaustive verifier
or canonical qualification ran. Future runs should split the expanded candidate
module by class because the original 17 checks nearly filled the disposable
runner's 90-second bound.

Logs, including the original lease and inherited-descriptor failures, are retained
under `/private/tmp/branespace-linux-consumers-20261019/` as
`package-transport-initial-failure.log`,
`package-transport-inherited-descriptor-failure.log`,
`package-transport-first-sanitized.log`,
`package-transport-custody-sanitized.log` and
`package-transport-disconnect-sanitized.log`.

The native session API is connected to the real private participant, but its
all-account transaction driver and APT/DNF hook wiring remain unfinished. Durable
interrupted-update continuation, partial public-publication repair, dormant
registration reconciliation, backup-required updates and real running-service
rehearsal also remain open. This checkpoint is R&D conformance evidence, not a
package-manager release or qualification claim.

## R&D checkpoint: all-account native package transaction (2026-10-19)

The native coordinator now retains all registered account participants through
one application-file transaction. Its fixed native entry requires a root-owned
`BranespacePackageGuard` copy in a private directory outside both the installed
and staged applications. No Python runs as root. The owning manager must still
authenticate/stage the candidate and replace package files itself.

Before contacting accounts, the coordinator freezes the public registry and saves
the complete original public request under a root-owned 0700 directory beside
the application. The 0600 request records the staged application, canonical
application intent and exact original public inventory. Phase writes are flushed
before uncertain operations and atomically advanced afterward. Existing attempt
directories are refused; this entry does not guess whether an interrupted attempt
can be replayed. These are installer operational records, not instance data.

The coordinator first inspects every account, then prepares every participant
before any stop. Once all stop acknowledgements arrive, it acquires the existing
native file guard and verifies the old application under that guard. The owning
installer can then replace the files. All participants must publish their admitted
private selections before native file completion. The coordinator then releases
the frozen public inventory so accounts can advance their own public registrations
and confirm private completion. A file receipt alone is not a completed transaction.
No-account updates take the same native file-custody path without loading Python.

Every accepted phase is single-use within the live transaction. An uncertain
phase invalidates further mutation through that process. Before stopping,
cancellation releases every prepared participant. Disconnect cleanup delivers EOF
to all accounts first and shares a cleanup grace period instead of granting each
account another full window. After replacement, failure retains the pending file
hold or the already-published file receipt plus exact incomplete progress. It does
not silently restore files, roll back storage, replay publication or restart a
previously stopped instance. The retained staged candidate remains required.

The disposable fixture now uses two actual OS UIDs with separate private homes
and real SQLite stores. The native helper performs all coordination and native
file guarding; only the fixture's root process copies inert application bytes
at the permitted replacement point. Private release/runtime authentication and
loaded systemd readback remain substituted. No running OS-managed service is
claimed. Synthetic account files are mounted only inside the networkless container;
no host account, live instance or development database is changed.

Eight scenarios pass through the real native entry: complete two-account update,
unavailable-account postponement, cancellation plus refusal to reopen its attempt,
failure after one private publication, failure after one private completion,
no-account replacement without Python, later-account preparation failure after an
earlier account is prepared, and rejection of ordinary-user/in-application helpers.
The publication failure retains the global hold. The completion failure retains
the original inventory even after one account has advanced its public record.

An initial API-only failure test incorrectly required a registration inspection
to succeed while the global hold was present. That inspection correctly returned
`update_incomplete`; the fixture now asserts that refusal, and the scenario passes
through the real native command. The failure is retained in
`package-transaction-held-fixture-failure.log` under
`/private/tmp/branespace-linux-consumers-20261019/`.

Focused commands for the final native entry were:

```text
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/branespace-linux-consumers-20261019/run_transaction_tests.py \
  tests.system.package_lifecycle.test_package_update.PackageTransactionTests.test_one_transaction_completes_two_ordinary_accounts \
  tests.system.package_lifecycle.test_package_update.PackageTransactionTests.test_incomplete_private_publication_preserves_the_root_file_hold

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/branespace-linux-consumers-20261019/run_transaction_tests.py \
  tests.system.package_lifecycle.test_package_update.PackageTransactionTests.test_one_unavailable_account_postpones_everyone_before_replacement \
  tests.system.package_lifecycle.test_package_update.PackageTransactionTests.test_cancellation_closes_every_prepared_participant \
  tests.system.package_lifecycle.test_package_update.PackageTransactionTests.test_incomplete_private_completion_retains_the_original_public_inventory \
  tests.system.package_lifecycle.test_package_update.PackageTransactionTests.test_package_with_no_registered_accounts_updates_without_loading_python

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/branespace-linux-consumers-20261019/run_transaction_tests.py \
  tests.system.package_lifecycle.test_package_update.PackageTransactionTests.test_later_preparation_failure_cancels_the_already_prepared_account \
  tests.system.package_lifecycle.test_package_update.PackageTransactionTests.test_transaction_entry_requires_a_private_root_helper

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/branespace-linux-consumers-20261019/run_owner_sanitized_tests.py \
  tests.system.package_lifecycle.test_candidate_preflight.PackageOwnerTransportTests.test_native_disconnect_cancels_preparation_but_does_not_undo_a_stop \
  tests.system.package_lifecycle.test_candidate_preflight.PackageOwnerTransportTests.test_lost_stop_acknowledgement_is_never_dispatched_again \
  tests.system.package_lifecycle.test_candidate_preflight.PackageOwnerTransportTests.test_installer_descriptors_do_not_survive_the_native_privilege_drop \
  tests.system.package_lifecycle.test_package_update.PackageOwnerUpdateTests.test_selected_database_admission_is_part_of_the_same_retained_update

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-linux-entry-builder-20261019/run_tests.py \
  tests.unit.release.linux_runtime.test_launcher

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tests.architecture.application.test_desktop_service_boundary
```

All **8** transaction checks and **4** per-account/storage regressions passed with
ASan/UBSan, along with **12** launcher and **11** architecture checks: **35 distinct**
focused checks. Sanitizer results are retained as
`package-transaction-native-command-sanitized.log`,
`package-transaction-native-failures-sanitized.log`,
`package-transaction-native-admission-sanitized.log` and
`package-transaction-owner-regressions-sanitized.log` in the same temporary evidence
directory. Scoped Ruff, formatting, diff and affected directory structure checks
passed. The existing per-account tests remain in their original class; imported
test classes are not exposed for duplicate module discovery.

This is a real native coordinator with a held command connection, not installed
APT/DNF hook wiring. Package acquisition/staging and custody across separate hook
processes, explicit interrupted-transaction recovery, partial public-publication
repair, dormant registration reconciliation, backup-required updates and a real
running-service rehearsal remain open. No release artifact, compatibility pin,
public repository/feed or qualification claim changed.

## R&D checkpoint: DNF drives the native transaction (2026-10-19)

The disposable libdnf5 plugin now drives the real native coordinator through its
held command connection across DNF's pre/post transaction callbacks. DNF/RPM alone
replace the package files; two actual ordinary accounts retain their private
SQLite stores, registrations and update participants. The successful scenario
first proves a busy second account prevents the RPM pre-install script from
running. A fresh attempt after settlement completes both accounts and confirms
version 2 in the RPM database, the installed application and the native journal.

A second scenario fails the RPM pre-install script after native preparation.
The application and RPM database remain at version 1, both private participants
remain stopped, the protected application hold remains, and an ordinary launch
fails before loading Python. DNF still calls its post-transaction callback on
this failure; the native coordinator refuses publication against the old bytes.
It does not claim completion or automatically retry/undo the update.

This exercises the placement described by the upstream
[DNF5 workflow](https://dnf5.readthedocs.io/en/latest/dnf5_workflow.html): its
pre-transaction callback precedes RPM mutation, and its post callback follows
the RPM transaction. The fixture retains bounded native communication and checks
the coordinator's exit after completion. No Branespace private data is loaded by
the privileged DNF plugin; same-user participants retain that authority.

The integration runs inside the existing disposable Fedora container. The
locally built RPMs are unsigned and use explicit test-only verification settings.
Candidate staging is supplied by the fixture; release authentication and loaded
systemd readback remain substituted. This is not an installed distribution hook,
authenticated acquisition, running-service update or release qualification.

Focused commands:

```text
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/branespace-linux-consumers-20261019/run_dnf_transaction.py \
  tests.system.package_lifecycle.test_dnf_candidate.DnfTransactionTests

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/branespace-linux-consumers-20261019/run_dnf_transaction.py \
  tests.system.package_lifecycle.test_dnf_candidate.DnfCandidateTests

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/branespace-linux-consumers-20261019/run_transaction_tests.py \
  tests.system.package_lifecycle.test_package_update.PackageTransactionTests.test_one_transaction_completes_two_ordinary_accounts \
  tests.system.package_lifecycle.test_package_update.PackageTransactionTests.test_cancellation_closes_every_prepared_participant
```

The two integration methods were run individually; both passed. The two existing
DNF candidate/removal checks and two native coordinator regressions also passed,
the latter with ASan/UBSan: **6 distinct focused checks**. The shared test fixture
was extracted without exposing inherited test cases to duplicate discovery.
Scoped Ruff, formatting, diff and affected directory structure checks passed.

Logs remain under `/private/tmp/branespace-linux-consumers-20261019/` as
`dnf-transaction-two-accounts.log`, `dnf-transaction-rpm-failure-hold.log`,
`dnf-transaction-interface-regressions.log` and
`dnf-transaction-native-regressions-sanitized.log`. Initial fixture failures are
retained separately: the minimal Fedora image lacked `ps`, a macOS tar export
introduced metadata sidecars, and the first RPM spec incorrectly used `noarch`
for native binaries. These were corrected in the disposable test setup/spec,
without changing application admission or database semantics.

Next implementation remains authenticated package staging and installation of
the fixed DNF/APT hooks, followed by explicit interrupted-update recovery and
the previously listed dormant-consumer, uninstall, backup and running-service
work. This checkpoint changes test integration evidence, not release artifacts
or public distribution eligibility.

## R&D checkpoint: native RPM candidate staging (2026-10-19)

`tools/web_shell/package_linux/rpm_stage.cpp` stages the application from the
exact RPM selected by the native manager. It retains a streaming copy, compares
the caller's authenticated whole-package SHA-256 and exact package coordinates,
then uses the native RPM library for header and payload verification. Extraction
does not install files, execute RPM scripts or load Python. Only the expected
application tree and fixed command/desktop entry locations are admitted. The
stager rejects hard links, special or privileged files, unrelated paths and
escaping links. Ordinary owners receive read access to the candidate only after
the complete native tree fingerprint succeeds; failed workspaces stay private.

The disposable DNF integration now downloads its candidate from a loopback
repository and stages those exact bytes before starting the existing all-account
coordinator. A busy second owner postpones replacement; a fresh settled attempt
updates both ordinary accounts and the RPM database. A failing RPM pre-install
script retains both private holds and the native startup guard. Staging and
installed application paths are distinct throughout these scenarios.

An initial raw-local-RPM rehearsal found that DNF did not expose its complete
SHA-256 through the repository metadata API. That path remains unimplemented;
the test now exercises the repository path rather than weakening the digest
contract. Another failure was stale synthetic startup records from earlier
failed rehearsals at the fixed `/opt/branespace-rd` location. Test cleanup now
removes each fixture's private registration and unit as well as its disposable
home. The real missing-consumer refusal remains unchanged. Failure logs and
temporary fixture diagnostics were retained before cleanup.

Focused verification (17 distinct methods):

```text
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/branespace-linux-consumers-20261019/run_rpm_stage_sanitized.py

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/branespace-linux-consumers-20261019/run_dnf_transaction.py \
  tests.system.package_lifecycle.test_dnf_candidate.DnfStagedTransactionTests

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-linux-entry-builder-20261019/run_tests.py \
  tests.unit.release.linux_runtime.test_native_guard_client.LinuxNativeGuardClientTests.test_sha256_known_answers_and_stream_boundaries \
  tests.unit.release.linux_runtime.test_native_guard_client.LinuxNativeGuardClientTests.test_fingerprint_matches_python_and_rejects_unsafe_nodes

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/branespace-linux-consumers-20261019/run_transaction_tests.py \
  tests.system.package_lifecycle.test_candidate_preflight.PackageCandidatePreflightTests.test_candidate_checks_real_selected_sqlite_without_mutating_the_instance \
  tests.system.package_lifecycle.test_package_update.PackageTransactionTests.test_one_transaction_completes_two_ordinary_accounts \
  tests.system.package_lifecycle.test_package_update.PackageTransactionTests.test_cancellation_closes_every_prepared_participant
```

All passed. The two staged-DNF methods were run separately. Ten extraction
methods and three native owner regressions ran with ASan/UBSan; extraction also
covered gzip, xz and zstd, corrupted/truncated payloads, unsafe ancestry, ordinary
account rejection, exact fingerprint matching and absence of script effects.
The shared C/C++ SHA/fingerprint headers passed the two existing digest checks.
Scoped Ruff, formatting, structure and diff checks passed. Logs remain under
`/private/tmp/branespace-linux-consumers-20261019/`, including
`rpm-stage-sanitized.log`, `rpm-stage-dnf-two-accounts.log`,
`rpm-stage-dnf-rpm-failure-hold.log` and `rpm-stage-native-regressions-sanitized.log`.

These RPMs and repository metadata are unsigned disposable fixtures; native
release admission and loaded systemd readback are still substituted. This proves
staging/lifecycle composition, not authenticated repository acquisition or
release qualification. Shipping DNF/APT hooks, signed acquisition integration,
raw local RPM admission, interrupted-update repair and the previously recorded
remaining lifecycle work still follow. No release artifacts were rebuilt or
production routes changed.

### Signed DNF staging composition (2026-10-19 R&D)

The same disposable workflow now also runs with package and repository
verification enabled. `DnfSignedTransactionTests` generates a private disposable
OpenPGP key, signs both package versions and repository metadata, and supplies
only its public key to the isolated RPM/DNF databases. No staging or production
signing identity is used. The minimal Fedora fixture has the native RPM signing
library but no `rpmsign` command, so a test-only driver invokes the library's
`rpmPkgSign` API with the same signing macros used by the
[upstream command](https://raw.githubusercontent.com/rpm-software-management/rpm/master/tools/rpmsign.cc).
The private test key stays outside the served repository; its agent is stopped
on fixture cleanup.

Four focused methods passed:

- a signed repository and signed RPM complete the busy-owner postponement and
  subsequent two-account update through native staging;
- a missing metadata signature fails before DNF calls the pre-transaction hook;
- a signed repository containing an unsigned RPM fails at package signature
  verification, also before the hook or any private owner contact; and
- a failing RPM pre-install script after signed acquisition retains the native
  and private startup holds without claiming completion.

The rejection checks assert the specific native signature error and absence of
the hook-entry marker, not merely a nonzero exit. An initial fixture using
`createrepo_c --update` reused size/mtime metadata after replacing signed bytes
with unsigned bytes, producing a checksum failure instead. The fixture now
rebuilds metadata fully, and the corrected package-signature rejection passed.
The earlier signing-helper digest-option failure is preserved separately.

Exact selection (positive and failure methods were run in separate bounded
commands; the corrected two signature-rejection methods were rerun together):

```text
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/branespace-linux-consumers-20261019/run_dnf_transaction.py \
  tests.system.package_lifecycle.test_dnf_candidate.DnfSignedTransactionTests
```

Results remain in `rpm-stage-signed-two-accounts.log`,
`rpm-stage-signed-rejections-and-hold.log` and
`rpm-stage-signed-exact-rejections.log` under the same private temporary evidence
directory. Ruff, formatting, diff and scoped structure checks passed.

This closes the focused signed-acquisition-to-staging composition question.
The fixture still supplies the privileged hook and application coordinates;
application release admission and loaded service-manager readback remain
substituted. It does not establish an installed hook, running-service update,
public repository, cryptographic freshness or release qualification. The next
implementation is the installed native manager integration and its interruption
recovery, within the existing approved update boundary.

## R&D checkpoint: installed DNF5 hook and RPM composition (2026-10-19)

DNF now loads the native Branespace integration from the files owned by the
installed RPM: `/usr/lib64/libdnf5/plugins/branespace-rd.so` and
`/etc/dnf/libdnf5-plugins/branespace-rd.conf`. The test supplies no alternate
plugin path, hook implementation or transaction-coordinate file. The integration
derives the exact package selection from DNF, verifies that the configured
repository and package signature checks are enabled, stages the authenticated
RPM and retains the native coordinator across DNF's transaction callbacks.
Only that coordinator contacts the private ordinary-account participants.

The native manager session copies the installed helper into a new root-private
control directory outside both application trees. It binds the old and staged
fingerprints, uses fixed arguments and a clean environment, and retains ownership
of its bounded child process. Completion checks the native RPM database and
installed integration bytes before publishing the existing application receipt.
No privileged Python reads private instance data. An uncertain phase is not
redispatched, and loss of the manager connection retains applicable holds.

The initial installed-hook run exposed Fedora's default `nodocs` transaction
option. The hook now permits that option while staging rejects optional RPM
documentation entries, so it cannot omit any selected application file. Other
nonordinary flags, including `noscripts`, remain rejected. Failed staging stays
private. Missing integration files or a configuration that disables the hook
also fail before owner preparation.

The ordinary unprivileged R&D RPM builder now compiles and packages the hook,
records `dnf_plugin_sha256`, and includes ELF loader requirements obtained from
the native `rpmdeps` reader. The current R&D package requires DNF/libdnf5
5.4.6.0 or newer and RPM libraries 6.0.2 or newer, plus the actual linked library
and symbol requirements. These are build dependencies, not qualification claims
for untested distributions or future ABI changes. Package inspection and staging
repository preparation require `--expected-dnf-plugin-sha256` for RPMs. Inspection
streams the archive, privately spools only the digest-verified library for native
dependency reading, and compares the complete archive/dependency selection.
It never loads that library. The application payload remains separately pinned.

Composition review also caught the first-install initializer being inappropriate
during a held update. The RPM postinstall script now initializes the public
consumer registry only when RPM reports first install; the update path leaves
existing registrations to the retained coordinator. The actual generated script
is included in the installed-hook update tests.

Focused verification used the existing disposable Fedora 44 aarch64 container
with DNF 5.4.6.0 and RPM 6.0.2. All six installed-hook methods passed: busy-owner
postponement followed by a fresh successful two-account update; failed RPM
replacement retaining both private holds; unsigned repository rejection;
unsigned package rejection; disabled signature checking/unsafe flags rejected
before staging; and changed installed configuration retaining the hold. The
positive, RPM-failure and changed-configuration methods were rerun after the
final native linkage and postinstall changes, together with four initial-hook
tests, and all seven passed in 58.254 seconds.

The final lifecycle group and local commands were:

```text
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/branespace-linux-consumers-20261019/run_dnf_transaction.py \
  tests.system.package_managers.test_dnf_installed.DnfInstalledTransactionTests.test_dnf_postpones_busy_owner_then_completes_both_accounts \
  tests.system.package_managers.test_dnf_installed.DnfInstalledTransactionTests.test_rpm_failure_after_preparation_retains_the_native_and_private_holds \
  tests.system.package_managers.test_dnf_installed.DnfInstalledTransactionTests.test_replaced_dnf_configuration_keeps_the_application_hold \
  tests.system.package_lifecycle.test_initial_package.InitialPackageHookTests

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/branespace-linux-consumers-20261019/run_rpm_stage_sanitized.py \
  tests.system.package_managers.test_dnf_candidate.RpmStageTests.test_dnf_integration_requires_both_fixed_files_and_the_enabled_configuration
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest \
  tests.unit.release.web_shell_delivery.test_linux_package
```

The bounded host runners insert `/core` explicitly under isolated Python, set
`BRANESPACE_DISPOSABLE_PACKAGE_TEST=1`, and retain output. The native lifecycle
and extraction fixtures run as root with synthetic accounts. The separate RPM
preparation command uses `docker exec --user 65534:65534` and the same environment,
with `/usr/bin/timeout --kill-after=5s 160s /usr/bin/python3.14 -I -B`; its `-c`
entry inserts `/core` and selects
`tests.unit.release.web_shell_delivery.test_linux_package.LinuxPackagePreparationTests.test_native_rpm_includes_exact_installed_dnf_hook`
through `unittest.main`. The methods were selected in bounded
groups rather than an exhaustive product suite. Local package tests ran 41
methods: 39 passed and two native-only methods skipped. The new RPM preparation
method passed separately in its native ordinary-user environment, including a
wrong-hook-digest rejection. Native extraction tests used AddressSanitizer and
UndefinedBehaviorSanitizer; eleven methods passed before the final integration
case was added. That final method passed separately and checks valid, incomplete
and disabled hook payloads. Ruff, formatting, diff and affected-directory
structure checks passed.
The two focused architecture methods
`DesktopServiceBoundaryTests.test_linux_repository_trust_keeps_native_and_instance_authorities_separate`
and `DesktopServiceBoundaryTests.test_normal_updates_retain_work_storage_and_package_ownership`
also passed through `python -B -m unittest` in
`tests.architecture.application.test_desktop_service_boundary`.
The native package-manager tests now live in `tests/system/package_managers`;
older checkpoint commands above record their historical paths.

Private temporary evidence is under
`/private/tmp/branespace-linux-consumers-20261019/`: the initial failed run
`dnf-installed-first-failure.log`, the five negative scenarios
`dnf-installed-failure-cases.log`, final lifecycle output
`dnf-installed-final-lifecycle.log`, final package preparation
`dnf-rpm-preparation-final.log`, and extraction sanitizer logs. Native preparation
also retains its private build/inspection workspace inside the disposable
container. No staging or production signing credential was used.
Final readback found no surviving test processes, installed `branespace-rd`,
installed hook/configuration, consumer registry or pending hold at the fixture's
system paths. The disposable container was stopped with retained workspaces intact.

This closes the installed DNF hook and R&D RPM composition slice, not the normal
update feature as a whole. Application release admission and loaded-unit
readback remain substituted in the two-account fixture; its private SQLite
storage, journals, consumer records and native custody are real. Running-service
updates, interrupted-update repair, dormant consumers, required-backup updates,
removal and other manager/OS paths remain separate. The hook intentionally refuses
reinstall/downgrade/removal until their workflows exist. No qualified application
artifact, compatibility lock, public repository or production deployment was
created or repinned.

## R&D checkpoint: private completion after interrupted package updates (2026-10-19)

This bounded slice handles a native package update whose application files,
selected-storage admission and private selections have already completed, but
whose ordinary-account completion was interrupted. The owning account can now
inspect and explicitly complete its remaining registration work in a fresh
process. The Linux desktop offers **Repair interrupted update…** and binds its
confirmation to the exact inspected result. Successful repair does not start a
previously stopped instance or reopen a browser. Ordinary Open, storage review
and background removal remain unavailable while this update needs repair.

Every package participant retains the original content-free public inventory
beside its private update intent. This has the native 4096-record limit and a
dedicated private regular-file reader; the ordinary 64 KiB service JSON limit
is unchanged. The native receipt binds the full inventory digest; the private
snapshot must reconstruct the exact original subset for this OS account.
Inspection also checks the installed root-owned candidate, release admission,
retained helper bytes, storage binding and private journals. An invalid receipt,
pending root hold, changed inventory/helper or incomplete storage cannot be
turned into a completed update by this path.

Apply completes only unfinished private registrations, using the existing native
compare-and-swap and held runtime/storage custody. If a process exits after
publication, the next explicit repair reads that exact publication before
finishing. If all instance journals completed but the account's final status
write was lost, only that status is reconciled. Repeating an already-completed
repair is readback. Running consumers still require their original retained or
recoverable native holders; that package-specific running workflow has not yet
been exercised end to end. No files or records recreate those handles.

Five native scenarios passed in the existing offline two-account Linux fixture:
fresh-process completion while the other account was already complete; changed
inventory/helper/receipt refusal without private writes; refusal while a root
hold remains; process exit after public registration publication; and process
exit before the final private status write. The final group took 87.044 seconds
and used the existing AddressSanitizer/UndefinedBehaviorSanitizer native helper.
Release admission and loaded systemd readback remain substituted; native custody,
SQLite stores, account separation, public records and private journals are real.
The first negative run had an incorrect fixture-home helper; its failure and the
corrected results are retained separately. The production repair did not change
to accommodate that fixture mistake.

The native command was:

```text
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/branespace-linux-consumers-20261019/run_transaction_tests.py \
  tests.system.package_lifecycle.test_package_repair.CompletedPackageRepairTests
```

Host checks discovered 46 tests: 40 passed and six platform-only cases skipped.
These include the inventory's full native size, malformed/private-file checks,
CLI boundaries, native UI protocol and Linux/Windows desktop preparation:

```text
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest \
  tests.system.package_lifecycle.test_package_repair.PublicPackageInventoryTests \
  tests.unit.app.desktop.test_cli \
  tests.unit.release.web_shell_delivery.test_windows_desktop \
  tests.unit.release.linux_runtime.test_desktop_entry \
  tests.unit.release.linux_runtime.test_desktop_protocol
```

The Linux Tk window and protocol modules passed all 31 checks under Xvfb using
the retained prepared runtime. New window cases cover inspection before
confirmation, exact-digest dispatch, refusal, cancellation and stale replies.
These window checks use deterministic command doubles, separately from the
native CLI scenarios. The window's static text now lives in the adjacent
`desktop_text.json`, copied and inventoried by both platform preparation tools,
keeping the window source within the repository's 1000-line limit. It uses the
existing application-input reader, including ownership, alias and size checks.
The focused prepared-window test confirms refusal of public-write permissions
and redirected text. The GUI copy initially retained the Mac's UID 501 and was
correctly refused by that reader; its disposable source tree was made root-owned,
matching the shared-package profile, before repeating the native GUI checks.

```text
docker exec --user bs-test branespace-linux-desktop-manager-rd-20261015 \
  /usr/bin/env -i HOME=/home/bs-test PATH=/usr/bin:/bin \
  /usr/bin/timeout --kill-after=5s 60s /usr/bin/xvfb-run -a \
  /home/bs-test/BranespaceXft/runtime/bin/python3.14 -I -B \
  /var/tmp/branespace-package-repair-gui-gruvz3r6/run_tests.py \
  tests.unit.release.linux_runtime.test_desktop_protocol \
  tests.unit.release.linux_runtime.test_desktop_window
```

The GUI container was network-isolated and has been stopped again. Native logs
are retained as `package-repair-first-positive.log`,
`package-repair-fixture-path-failure.log`, `package-repair-failure-cases.log` and
`package-repair-final-native.log` under
`/private/tmp/branespace-linux-consumers-20261019`. The staging credentials and
the already-completed large R2 upload rehearsal were inspected without exposing
secrets or repeating uploads. No live home, database, production deployment,
application release artifact or compatibility lock changed.

Four existing direct-update regressions passed as well: completed-receipt
readback, partial-publication repair without repeat database admission,
recovery before native handle dispatch, and refusal to misclassify an interrupted
running consumer as stopped. They were selected from
`tests.unit.app.desktop.test_replacement.NormalDirectUpdateTests` using
`python -B -m unittest`; the latter two needed permission for their disposable
loopback listener after the sandbox refused binding before the scenarios began.
The exact method names were
`test_completed_native_and_private_receipts_are_read_without_repeating_completion`,
`test_partial_publication_repair_does_not_repeat_database_admission`,
`test_running_update_recovers_before_any_native_handles_were_dispatched`, and
`test_interrupted_running_consumer_cannot_be_completed_as_previously_stopped`.
The two focused `DesktopServiceBoundaryTests` methods named in the prior
checkpoint also passed. Ruff lint/format, whitespace and all nine affected
directory structure checks passed. Review corrected a stale CLI test that still
treated Linux normal updates as macOS-only; the macOS bundle-replacement refusal
remains covered. `package-repair-gui-final.log` and its preceding fixture-custody
failure are retained with the native logs. Native Windows execution, a full
installed application rehearsal and exhaustive qualification did not run.

This does not implement root coordinator recovery, partially replaced files,
interrupted database maintenance, reboot-lost running holders or the complete
installed DNF running-service workflow. The historical root coordinator journal
remains untouched by ordinary-account repair. APT hooks, dormant consumers,
required-backup updates, removal and other manager/OS paths remain separate.
This is focused R&D evidence, not release qualification; the five-part goal
remains active.

### R&D checkpoint — retained Linux package transaction recovery (2026-10-20)

The native coordinator now has a bounded repair entry for an interrupted update
whose root pending hold remains and whose installed files already equal the
original candidate. It takes the existing public-inventory and journal locks,
compares the complete retained request byte for byte, validates both candidate
copies, and reacquires the exact pending guard before contacting private owners.
The original request is never rewritten. Incomplete or changed application files
remain blocked until the installation owner restores the exact candidate. This
entry performs no file replacement and does not infer completion from a journal
phase alone. Atomic phase writes use unique temporary names so an interrupted
temporary write does not prevent later explicit repair.

The native child channel has a distinct repair operation, with the same root-peer,
privilege-drop, descriptor, framing and request-binding checks as initial updates.
Each ordinary account reconstructs its original private subset and registration
plan, validates its retained helper and candidate release, and acquires actual
runtime/storage custody before replying. Already selected registrations are read
back. Known uncommitted code-only database admission uses the existing controlled
continuation; committed admission uses the canonical receipt to finish publication.
An unavailable proof does not authorize another maintenance operation. Root
releases the file hold only after every private publication succeeds; the existing
private completion and previously-running-instance continuation follow afterward.

Five focused recovery scenarios passed in the disposable Linux two-account
fixture: partially completed private publication; active-coordinator exclusion
and partial-file refusal; changed request/inventory/phase refusal; interruption
after repaired selection with an orphaned temporary state write; and a committed
SQLite admission whose boot publication was lost. In the last case, deliberately
unavailable readback retained the hold; recovery later completed with exactly one
canonical admission event and a trap against repeat maintenance. Native custody,
account separation, database admission and journals are real. Candidate release
admission, loaded systemd readback and the prior release's artifact identity are
fixture substitutions. This is not a schema-migration or running-service test.

The native command prefix was:

```text
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/branespace-linux-consumers-20261019/run_transaction_tests.py
```

It ran these selected methods under AddressSanitizer/UndefinedBehaviorSanitizer
in separate bounded groups:

```text
tests.system.package_lifecycle.test_transaction_repair.HeldPackageRepairTests.test_fresh_native_coordinator_reconciles_partial_private_publication
tests.system.package_lifecycle.test_transaction_repair.HeldPackageRepairTests.test_repair_waits_for_original_coordinator_and_exact_completed_files
tests.system.package_lifecycle.test_transaction_repair.HeldPackageRepairTests.test_changed_root_request_inventory_and_phase_are_not_new_authority
tests.system.package_lifecycle.test_transaction_repair.HeldPackageRepairTests.test_repair_can_rejoin_again_after_private_selection_is_published
tests.system.package_lifecycle.test_transaction_repair.HeldPackageStorageRepairTests.test_committed_admission_survives_lost_publication_and_unavailable_readback
```

Three native regressions also passed together in 42.453 seconds:

```text
tests.system.package_lifecycle.test_package_update.PackageTransactionTests.test_one_transaction_completes_two_ordinary_accounts
tests.system.package_lifecycle.test_package_repair.CompletedPackageRepairTests.test_new_owner_process_completes_only_its_unfinished_private_tail
tests.system.package_lifecycle.test_candidate_preflight.PackageOwnerTransportTests.test_ordinary_peer_and_pipe_invocations_cannot_load_python
```

The peer test covers both initial update and repair. The initial database check
incorrectly tried to use private boot-storage APIs from the fixture's root test
process and was correctly rejected. Readback was moved into the ordinary-account
fixture; product ownership checks were unchanged. Native logs are retained under
`/private/tmp/branespace-linux-consumers-20261019` as
`held-package-repair-first.log`, `held-package-repair-refusals.log`,
`held-storage-repair-fixture-owner-rejection.log`, `held-package-storage-repair.log`
and `held-package-regressions.log`. The final orphaned-write and SQLite receipt
cases passed together in 56.052 seconds; their final output is retained in
`held-package-repair-final.log` in the same directory.

Four host checks passed in 19.113 seconds with this exact command:

```text
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tests.unit.app.desktop.test_replacement.NormalDirectUpdateTests.test_partial_publication_repair_does_not_repeat_database_admission \
  tests.unit.app.desktop.test_replacement.NormalDirectUpdateTests.test_repair_finishes_admitted_database_binding_without_maintenance_replay \
  tests.unit.app.desktop.test_replacement.NormalDirectUpdateTests.test_completed_native_and_private_receipts_are_read_without_repeating_completion \
  tests.architecture.application.test_desktop_service_boundary.DesktopServiceBoundaryTests.test_normal_updates_retain_work_storage_and_package_ownership
```

The native recovery entry is internal; DNF/APT recovery integration remains to be
implemented. It does not restore partially replaced files, recover reboot-lost
running holders, reconcile a root journal after its pending hold has already
completed, or handle required-backup/schema-changing admission. Those cases,
dormant consumers, uninstall retirement and remaining manager/OS workflows stay
open. No live home, database, release artifact, compatibility lock or deployment
changed. Ruff lint and format checks passed on the four changed Python sources;
`git diff --check` passed. The engineering structure checker passed for
`branespace/app/runtime/custody`, `tools/web_shell/package_linux`,
`tools/web_shell/linux` and `tests/system/package_lifecycle`. Final review covered
the native guard/journal locks, peer boundary, private receipt reconstruction and
uncertain database outcomes; the remaining workflow gaps above are explicit.
This is R&D conformance evidence; qualification has not begun.

### R&D checkpoint — DNF5 retry and interrupted package restoration (2026-10-20)

An explicit retry through the installed DNF5 hook can now finish an interrupted
update while its pending package hold remains. If the target version is already
installed, an explicit `dnf reinstall` of that version can restore missing files
and continue the same update. The native manager first verifies the signed
repository selection, stages the selected RPM, and compares its whole-package
digest with the original retained RPM. Its closed, bounded pending-record reader
identifies the original candidate and update; the native coordinator independently
verifies the exact retained request, public inventory and pending guard.

A new restoration phase holds that existing native custody throughout RPM file
replacement without contacting private instance owners. After RPM identity and
the fixed installed DNF integration verify, the coordinator verifies the installed
application bytes and reconnects ordinary-account participants. It then uses the
previous checkpoint's private reconciliation and completion paths. It does not
repeat prepare/stop, issue a new update identity, or infer private/database success
from package installation. Changed original RPM bytes or malformed pending facts
are refused. Fresh staging attempts remain separate from the original journal.

The failure message distinguishes two outcomes. A remaining native pending hold
directs the user to retry the same version, using reinstall if already installed.
If native file completion already occurred, the message directs affected accounts
to the existing desktop **Repair interrupted update** action. Review caught and
corrected an initial message that incorrectly suggested reinstall in both cases;
the final real DNF test also completes the affected account's ordinary repair.
The historical root coordinator journal remains inspectable after that private
tail, as in the prior checkpoint.

The disposable Fedora container used installed `libdnf5` and `dnf5`
`5.4.6.0-1.fc44.aarch64`. Its external networks were disconnected; only the
fixture's loopback signed repository was used. The first invocation found an
older `/core` snapshot and could not discover the new test. Current tracked
source was copied into the container, preserving its previous source directory;
no implementation change was made to hide that setup failure.

These six methods passed, selected in bounded groups with the command prefix:

```text
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/branespace-linux-consumers-20261019/run_dnf_transaction.py

tests.system.package_managers.test_dnf_installed.DnfInstalledTransactionTests.test_explicit_retry_restores_failed_rpm_and_completes_original_update
tests.system.package_managers.test_dnf_installed.DnfInstalledTransactionTests.test_reinstall_restores_missing_files_and_recovers_private_publication
tests.system.package_managers.test_dnf_installed.DnfInstalledTransactionTests.test_changed_retained_rpm_is_refused_before_replacement
tests.system.package_managers.test_dnf_installed.DnfInstalledTransactionTests.test_completed_file_receipt_directs_unfinished_account_to_private_repair
tests.system.package_managers.test_dnf_installed.DnfInstalledTransactionTests.test_dnf_postpones_busy_owner_then_completes_both_accounts
tests.system.package_managers.test_dnf_installed.DnfInstalledTransactionTests.test_signature_bypass_and_unsafe_transaction_are_rejected_before_staging
```

The refusal test also checks empty, foreign-owner and noncanonical pending records
before staging. Reinstall's successful log was inspected for scriptlet failures,
and the test now asserts their absence. DNF, RPM, signatures, the installed hook,
UID separation, native holds, SQLite stores and private journals are real. Release
admission and loaded systemd readback remain fixture substitutions; these scenarios
use previously stopped instances and disposable locally signed packages.

Two standalone native scenarios also passed under ASan/UBSan with
`/private/tmp/branespace-linux-consumers-20261019/run_transaction_tests.py` and the
same Python interpreter: `HeldPackageRepairTests.test_manager_restores_files_under_hold_before_any_private_owner_joins`
and `HeldPackageStorageRepairTests.test_committed_admission_survives_lost_publication_and_unavailable_readback`,
both in `tests.system.package_lifecycle.test_transaction_repair`. The first removes
the installed application tree, proves private owners are not contacted before
restoration, refuses early publication, then finishes after exact restoration.
The second preserves the existing committed-admission/unknown-readback proof.

The two `DesktopServiceBoundaryTests` named
`test_normal_updates_retain_work_storage_and_package_ownership` and
`test_linux_repository_trust_keeps_native_and_instance_authorities_separate`
passed with `python -B -m unittest -v`. Ruff lint/format and `git diff --check`
passed. Structure checks passed for both native source directories and both
package-lifecycle/package-manager test directories. Native sources compiled with
the existing `-Wall -Wextra -Werror` profiles; no dependency was added.

Outputs are retained in `/private/tmp/branespace-linux-consumers-20261019`:
`package-restore-native.log`, `dnf-repair-stale-fixture.log`,
`dnf-repair-first.log`, `dnf-repair-reinstall-and-refusal.log`,
`dnf-repair-normal-and-trust-regressions.log`, `dnf-repair-storage-regression.log`,
`dnf-repair-final-hold-cases.log` and `dnf-repair-private-completion.log`.
The final malformed-record/reinstall group passed in 38.802 seconds; the private
completion case passed in 23.147 seconds. This remains focused R&D evidence.
The disposable DNF container was stopped after these checks.

APT integration, healthy reinstall, downgrade, uninstall retirement, dormant and
running-service workflows, reboot-lost holders, and backup-required updates remain
open. This does not qualify another DNF version or CPU architecture, or recover a
damaged/missing DNF integration library. No live instance, production deployment,
release artifact, compatibility lock or public release changed. Qualification
has not begun; the five-part goal remains active.

## R&D checkpoint: retained custody across APT hooks (2026-10-20)

The internal native APT bridge now joins separate `Pre-Install-Pkgs` and
`Post-Invoke` hooks while retaining the existing all-account coordinator and its
actual private runtime/storage handles. The pre-hook reports readiness only after
both ordinary accounts have prepared and stopped and the native file hold exists.
The post-hook completes that live transaction after its caller verifies the
configured package; candidate/file verification and private publication still
belong to the existing coordinator. Root never opens either private database or
loads the application Python runtime.

Actual APT 3.0.3 exposed two different process paths. The pre-hook runs under its
short-lived shell; the post-hook additionally runs below APT's forked script
dispatcher. The bridge retains the original manager's pidfd, admits only these
bounded native ancestry shapes, and verifies the dispatcher against the original
executable inode. It does not trust a PID supplied by the caller, a generic
ancestor search, or an unrelated root process. A root-private local socket is
addressed through a retained directory descriptor, so long candidate paths do not
require a public temporary socket or changing the process working directory.
The implementation follows APT's [pre-install hook source](https://github.com/Debian/apt/blob/3.0.3/apt-pkg/deb/dpkgpm.cc)
and [post-invoke dispatcher](https://github.com/Debian/apt/blob/3.0.3/apt-pkg/contrib/fileutl.cc).

A read-only `hold` observation keeps the root and same-user sessions alive during
unpack/configure. It does not inspect an intentionally partial installed tree or
write update journals. Candidate or custody failure invalidates that live session;
completion cannot be retried through it. The original pending record survives
manager exit, a failed package script, a missing post-hook or uncertain completion.
Temporary participants close when the manager exits; this adds no daemon service.

Five distinct actual-APT scenarios passed with two ordinary accounts and their
real SQLite stores: successful replacement/completion, a busy owner postponing
before dpkg followed by a fresh successful attempt, failed pre-install script,
missing post-hook after successful unpack, and a 22-second pre-install pause.
During the pause the pre-hook had exited, both accounts' actual runtime and
storage locks remained unavailable to competing acquisitions, and an unrelated
root completion peer was refused. The pause crossed the bridge's real inspection
interval. Neither stopped instance was started. Two native regressions also
passed: observation during partial unpack preserves journals, and changed
candidate evidence invalidates the live transaction permanently.

Focused commands (individual APT methods were selected in three bounded groups):

```text
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/branespace-apt-bridge-20261020/run.py \
  tests.system.package_managers.test_apt_bridge.AptBridgeTests.test_separate_apt_hooks_complete_both_ordinary_accounts \
  tests.system.package_managers.test_apt_bridge.AptBridgeTests.test_failed_dpkg_preserves_pending_and_does_not_publish_or_restart

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/branespace-apt-bridge-20261020/run.py \
  tests.system.package_managers.test_apt_bridge.AptBridgeTests.test_busy_account_postpones_before_dpkg_then_fresh_attempt_completes \
  tests.system.package_managers.test_apt_bridge.AptBridgeTests.test_custody_survives_hook_exit_and_unrelated_root_peer_cannot_complete

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/branespace-apt-bridge-20261020/run.py \
  tests.system.package_managers.test_apt_bridge.AptBridgeTests.test_failed_dpkg_preserves_pending_and_does_not_publish_or_restart \
  tests.system.package_managers.test_apt_bridge.AptBridgeTests.test_missing_post_hook_keeps_successfully_unpacked_files_under_hold

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/branespace-linux-consumers-20261019/run_transaction_tests.py \
  tests.system.package_lifecycle.test_package_update.PackageTransactionTests.test_hold_observes_custody_during_partial_unpack_without_mutating_journals \
  tests.system.package_lifecycle.test_package_update.PackageTransactionTests.test_failed_hold_observation_cannot_later_complete_the_transaction

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tests.architecture.application.test_desktop_service_boundary.DesktopServiceBoundaryTests.test_normal_updates_retain_work_storage_and_package_ownership \
  tests.architecture.application.test_desktop_service_boundary.DesktopServiceBoundaryTests.test_linux_repository_trust_keeps_native_and_instance_authorities_separate
```

The APT groups passed in 26.910, 56.363 and 26.766 seconds; the two native checks
passed in 23.276 seconds; both architecture checks passed. Native test builds use
`-Wall -Wextra -Werror`, ASan and UBSan. Scoped Ruff, formatting, structure and diff
checks passed. Logs remain in `/private/tmp/branespace-apt-bridge-20261020`:
`native-hold-checks.log`, `apt-success-and-dpkg-failure.log`,
`apt-busy-and-hook-custody.log` and `apt-missing-hook-and-failure-cleanup.log`.
Earlier fixture/account, hook-protocol, short-lived-shell and restricted-process
inspection failures were retained before correction. A separate disposable Debian
image adds only the C++ compiler for the test; it is not an application dependency.
The test container grants native process inspection only inside its own PID
namespace, has no network and mounts repository inputs read-only; containers are
removed after each group.

These are unsigned local DEBs with a test-supplied candidate, substituted release
admission and substituted systemd loaded-state readback. This is not yet the
installed APT integration: native authenticated DEB staging, fixed package-owned
hooks/configuration, exact installed integration inspection and APT retry recovery
remain next. The existing builder was not changed or used to rebuild a release.
Running/dormant-service workflows, reboot-lost holders, backup-required updates,
healthy reinstall, downgrade and consumer-retiring uninstall remain open. No live
instance, production deployment, compatibility lock or release qualification
changed. The overall five-part goal remains active.

## R&D checkpoint: inert native DEB staging (2026-10-20)

The separate native DEB stager now captures the selected package under protected
installation-owner ancestry, verifies its complete SHA-256 and exact
name/version/architecture, and streams the application into a new private
workspace. It validates the existing native application fingerprint before
exposing the staged tree. Neither package scripts nor candidate code execute.
Control scripts remain inert private files. Only the application, fixed command
link, desktop entry and optional paired APT hook/configuration paths are admitted.
This is preparation for the installed APT integration, not an authenticated
package-selection path on its own.

The native RPM and DEB consumers share only their existing bounded byte-capture
and protected-ancestry helper. Repository authentication and each package format's
identity/integrity rules remain separate. The package limits concern application
distribution bytes, not instance uploads, artifacts or backup file sizes.

The real-interface experiment exposed a reason not to use APT's tar reader for
this inspection: it ignores PAX metadata and omits ustar prefixes. A crafted
ustar path was visible to actual `dpkg-deb --contents` but absent from APT's
decoded pathname. The replacement uses libarchive's native streaming AR/tar
readers, retains full ustar paths and rejects formats outside dpkg's supported
profile. APT's native control-record parser still validates package coordinates.
This is a concrete need for the native libarchive dependency; no archive parser,
cryptography, Python dependency or Core abstraction was introduced. The eventual
DEB hook builder must declare its exact native loader dependencies before shipping
it. See [APT's reader](https://github.com/Debian/apt/blob/3.0.3/apt-pkg/contrib/extracttar.cc)
and [libarchive's streaming reader](https://github.com/libarchive/libarchive/blob/master/libarchive/archive_read_open.3).

Fifteen distinct DEB checks passed: gzip/xz/zstd decoding, chunked file writes,
valid long GNU names and ustar prefixes, wrong digest/coordinates, duplicate
control fields, extra/duplicate/reordered AR members, truncation, hard/escaping
links, privileged modes, unsafe input/ancestry, incomplete or changed hook
configuration, unsupported control files, duplicate/unrelated paths, PAX path
redirection, ustar prefix redirection and ordinary-account refusal. The positive
cases compare the staged application fingerprint with the original source tree;
scripts and launchers leave no execution marker. Two existing RPM regressions
passed after extraction of the shared capture helper.

Focused commands:

```text
python3 /private/tmp/branespace-apt-staging-20261020/run.py \
  tests.system.package_managers.test_deb_stage

python3 /private/tmp/branespace-apt-staging-20261020/run.py \
  tests.system.package_managers.test_deb_stage.DebStageTests.test_long_gnu_names_and_supported_ustar_prefixes_preserve_paths \
  tests.system.package_managers.test_deb_stage.DebStageTests.test_extra_and_duplicate_ar_members_are_refused

python3 /private/tmp/branespace-linux-consumers-20261019/run_dnf_transaction.py \
  tests.system.package_managers.test_dnf_candidate.RpmStageTests.test_verified_payload_is_streamed_without_installation_or_scripts \
  tests.system.package_managers.test_dnf_candidate.RpmStageTests.test_wrong_bytes_and_identity_are_rejected_before_extraction
```

The complete DEB module then contained 14 checks and passed in 1.546 seconds;
the later long-name case plus expanded AR-order regression passed in 1.044
seconds. The two RPM checks passed in 0.734 seconds. Native DEB test builds use
`-Wall -Wextra -Werror`, ASan and UBSan. The isolated Debian image adds
`libapt-pkg-dev` and `libarchive-dev`; runs have no network and mount source
read-only. Logs and the earlier reader failures remain under
`/private/tmp/branespace-apt-staging-20261020`. The separate RPM fixture was stopped
after testing. Both existing architecture checks for normal-update ownership and
Linux repository/instance authority separation also passed (the exact commands
are listed in the preceding checkpoint). Scoped lint, formatting, structure and
diff checks passed.

The caller still must obtain the expected digest through APT's configured signed
metadata and expiry checks. No adjacent checksum or arbitrary local DEB becomes
authenticated through staging. Fixed package-owned hook installation, exact dpkg
and integration-file inspection, APT retry recovery and the remaining lifecycle
rehearsals are still open. This change does not repin dependent repositories, rebuild an
application/release artifact, deploy production, alter a live home or enter release
qualification. The overall goal remains active.

## R&D checkpoint: authenticated APT candidate inputs (2026-10-20)

The native acquisition component now authenticates the exact DEB selected by
APT before inert staging. It consumes APT's actual version-3 hook configuration
and matching install/configure actions, including explicit package version and
architecture. The configuration remains in memory because it may contain proxy
credentials; diagnostics do not echo it. Removal, ambiguous actions, architecture
changes and downgrade are refused by this bounded incoming-package reader.

APT cache records locate the configured repository and index; they are not proof
of authentication. The component captures its explicit, owner-protected Signed-By
key files and InRelease and uses APT's native `sqv`/`gpgv` acquisition method to
verify the signature. It checks the signed validity interval and native expiry
policy, the signed hash of the decompressed Packages index, and the exact
name/version/architecture/size/SHA-256 package record. It refuses implicit trust,
global-key fallback, altered inputs, duplicate fields and disabled verification.
This uses APT's public native interfaces, with no custom cryptography or new Core
boundary. See the upstream [hook protocol](https://github.com/Debian/apt/blob/3.0.3/apt-pkg/deb/dpkgpm.cc)
and [native signature method](https://github.com/Debian/apt/blob/3.0.3/methods/sqv.cc).

The challenge review identified a separate handoff condition: dpkg opens APT's
original package pathname after the hook, rather than the retained staging copy.
That original path and file must therefore remain protected by root. The reader
rejects ordinary-user-owned or writable inputs instead of changing their ownership
in place. A native repository download and a protected local package both passed;
neither staged application launcher ran. The limits concern public distribution
metadata/application bytes, not instance files or backup contents.

Eighteen focused tests passed in 4.561 seconds under ASan and UBSan, with native
sources compiled using `-Wall -Wextra -Werror`. They cover the complete signed
chain; changed signature, key, pin, index and package bytes; expired, future-dated
and unbounded metadata; stricter native expiry and disabled checks; implicit trust;
duplicate package fields; canonical hook protocol; protected original input;
actual APT pre-hook success and refusal before dpkg; and ordinary native download
from a loopback repository. Keys are generated only inside the disposable test
container. Container networking is disabled except its own loopback, source mounts
are read-only, and dpkg scripts write only disposable fixture markers. The
container is removed after each run. No instance owner was contacted in these
acquisition tests.

```text
python3 /private/tmp/branespace-apt-authentication-20261020/run.py \
  tests.system.package_managers.test_apt_authentication

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tests.architecture.application.test_desktop_service_boundary.DesktopServiceBoundaryTests.test_normal_updates_retain_work_storage_and_package_ownership \
  tests.architecture.application.test_desktop_service_boundary.DesktopServiceBoundaryTests.test_linux_repository_trust_keeps_native_and_instance_authorities_separate
```

Both architecture checks passed. Focused Ruff, formatting, source/test structure
and diff checks passed. The final log is retained as
`/private/tmp/branespace-apt-authentication-20261020/authentication-18-checks.log`.
The earlier attempted use of a hidden APT helper failed at native linking and was
replaced with its public string-encoding interface; its failure log is retained.
The fixture image adds GnuPG only to generate disposable signing identities; the
application verifier uses the platform's native APT method.

This slice does not refresh repositories or authorize stale-cache success after a
required refresh failure. It does not yet install the package-owned hook, connect
the authenticated selection to the retained all-account bridge, verify final dpkg
and integration bytes, or recover an interrupted APT update. Those remain the
next integration work, followed by the remaining lifecycle rehearsals. No live
home, release artifact, compatibility lock, production deployment or qualification
state changed. The five-part goal remains active in R&D.

## R&D checkpoint: installed APT updates and explicit retry (2026-10-20)

The fixed package-owned APT hooks now connect authenticated candidate selection
to inert staging and the existing all-account native coordinator. An ordinary
`apt-get install` of the next explicit version prepares the registered owners,
holds file replacement, observes dpkg's exact configured package identity, checks
the installed hook/configuration bytes, and completes the existing private update
workflow. Busy owners stop replacement before dpkg. The root hook neither reads
private instance data nor executes candidate Python. Initial postinstall only
initializes native registration; upgrades leave the held registry with its
coordinator. APT's native trust and the bootstrap remain responsible for first
installation before a package-owned hook exists.

Explicit retry/reinstall of an unfinished update authenticates the newly selected
DEB and requires the retained original whole package and application digests. It
restores the original journal and private participants without repeating their
prepare/stop. A failed dpkg preinstall and a partially completed private publication
both recovered through immediate ordinary APT retries; deleted application bytes
were restored from the same selected package. Changed retained package bytes were
refused before another dpkg replacement. The existing native and private holds
remain authoritative on uncertain outcomes.

The real retry exposed asynchronous cleanup: APT had exited while its temporary
bridge was still closing the native coordinator. Fixed phase-only diagnostics
separated rendezvous and restoration failures without exposing private errors or
APT configuration. A read-only observation of the previous peer's actual pidfd
showed it exiting 0.148 seconds later; waiting for that exit made the same recovery
pass. The installed bridge now performs that bounded observation itself, without
sending a phase command or signal. The test-side diagnostic wait was removed and
both immediate retries passed. A separate stale-socket fixture also recovered:
after exclusive native restoration, only the same protected, unserved socket can
be removed. A live unrelated post-hook cannot complete another manager's update.

The R&D DEB builder now packages the native hook and fixed APT configuration.
Independent inspection pins the hook digest, verifies its ELF architecture,
derives its native library requirements without execution, and verifies exact
control metadata and maintainer scripts. Repository construction carries those
same inspected dependencies into Packages. The dependency derivation uses native
[dpkg-shlibdeps](https://manpages.debian.org/trixie/dpkg-dev/dpkg-shlibdeps.1.en.html),
with missing metadata treated as failure. The bounded current profile requires
APT 3.0.3 or later and its actual native library dependencies; this is not evidence
for older distribution versions.

Eight distinct installed-hook scenarios passed against actual APT/dpkg and two
real ordinary-account SQLite stores: successful upgrade, busy-owner postponement,
failed-dpkg retry, missing-file/private-publication recovery, altered installed
configuration, foreign post-hook, altered retained DEB and stale unserved socket.
The existing retained-bridge/foreign-peer regression also passed. Release admission
and loaded systemd state remain explicit fixture substitutions: this does not
establish running-service restart or a full application release workflow.

Focused commands, executed in bounded groups:

```text
python3 /private/tmp/branespace-apt-authentication-20261020/run.py \
  tests.system.package_managers.test_apt_installed.AptInstalledTransactionTests.test_installed_apt_hooks_complete_both_ordinary_accounts

python3 /private/tmp/branespace-apt-authentication-20261020/run.py \
  tests.system.package_managers.test_apt_installed.AptInstalledTransactionTests.test_explicit_retry_recovers_failed_dpkg_without_repeating_private_preparation \
  tests.system.package_managers.test_apt_installed.AptInstalledTransactionTests.test_reinstall_restores_missing_files_and_recovers_private_publication

python3 /private/tmp/branespace-apt-authentication-20261020/run.py \
  tests.system.package_managers.test_apt_installed.AptInstalledTransactionTests.test_busy_owner_postpones_before_dpkg_then_fresh_attempt_completes \
  tests.system.package_managers.test_apt_installed.AptInstalledTransactionTests.test_changed_installed_configuration_keeps_the_native_and_private_holds \
  tests.system.package_managers.test_apt_bridge.AptBridgeTests.test_custody_survives_hook_exit_and_unrelated_root_peer_cannot_complete

python3 /private/tmp/branespace-apt-authentication-20261020/run.py \
  tests.system.package_managers.test_apt_installed.AptInstalledTransactionTests.test_foreign_post_hook_cannot_finish_another_live_transaction \
  tests.system.package_managers.test_apt_installed.AptInstalledTransactionTests.test_changed_retained_deb_refuses_retry_before_replacement \
  tests.system.package_managers.test_apt_installed.AptInstalledTransactionTests.test_retry_replaces_only_the_unserved_root_socket_after_restoration

python3 /private/tmp/branespace-apt-authentication-20261020/run-unprivileged.py \
  tests.unit.release.web_shell_delivery.test_linux_package.LinuxPackagePreparationTests.test_native_deb_includes_exact_hook_and_dependencies

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tests.unit.release.web_shell_delivery.test_linux_package

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tests.architecture.application.test_desktop_service_boundary.DesktopServiceBoundaryTests.test_normal_updates_retain_work_storage_and_package_ownership \
  tests.architecture.application.test_desktop_service_boundary.DesktopServiceBoundaryTests.test_linux_repository_trust_keeps_native_and_instance_authorities_separate
```

The successful installed groups took 17.634, 36.445, 80.039 and 44.578 seconds.
The unprivileged real DEB build/independent inspection passed in 5.661 seconds;
it included refusal of a wrong hook digest and never installed or executed the
synthetic application. Initially it skipped because the disposable image lacked
dpkg-dev; the derived image added that build tool and the rerun executed the test.
The resulting image is
`sha256:eb550a9c18ef92130d098adc8f4558be542e50b3d57c30e99425915b75cb47de`.
The native installed hook is built with `-Wall -Wextra -Werror`, PIE and linker
hardening, without sanitizer instrumentation. The separate bridge regression
uses ASan/UBSan. Test containers have no external network and read-only source
mounts, and are removed after each run. The package test uses an ordinary UID;
only the disposable image preparation downloads Debian build tools.

The local delivery module passed 41 checks with three explicit platform skips;
the native DEB skip was covered by the separate Linux run. Both architecture
checks passed. Scoped Ruff, formatting, structure and diff checks passed.
Failure diagnostics and the final native-build log remain under
`/private/tmp/branespace-apt-authentication-20261020`. These are disposable R&D
diagnostics, not canonical qualification evidence.

Healthy reinstall, downgrade/removal retirement, damaged or missing installed
hooks, real running services, reboot workflows and the remaining cross-platform
integrated rehearsals are still open. A missing post-hook grants no completion:
pending native/private state still requires explicit recovery. No release
artifact, compatibility lock, live home or production deployment changed. No
release qualification was entered; the five-part goal remains active.

## R&D checkpoint: ordinary APT/DNF reinstall (2026-10-20)

An explicit native reinstall now uses a fresh update identity even when the old
and candidate application digests match. It still authenticates and stages the
package, settles every registered owner, retains native file custody, and verifies
private completion. Private selections and public release registrations are read
back without redundant writes when unchanged. Direct bundle exchange retains its
distinct-digest requirement and its existing already-installed no-op.

The real failure scenarios exposed a completion defect: both package managers
invoke their ordinary post hook after a failed native transaction. With identical
reinstall bytes, the old installation could pass the previous version/byte checks
and incorrectly release the hold. The failing APT and DNF logs are retained as
`identical-reinstall-failure-before-fix.log` in their temporary runner directories.

APT completion now uses `APT::Install::Post-Invoke-Success`, whose native
[success path](https://raw.githubusercontent.com/Debian/apt/3.0.3/apt-private/private-install.cc)
follows the package-manager result. Both the packaged configuration and independent
DEB staging enforce that hook. The original manager identity, installed dpkg state,
application bytes and integration bytes are still independently required.

DNF's [native transaction flow](https://raw.githubusercontent.com/rpm-software-management/dnf5/5.4.6.0/libdnf5/base/transaction.cpp)
holds its transaction lock across preparation, RPM execution, history completion
and the post hook. The adapter snapshots the preceding native history ID and
requires exactly one fresh successful history record with the current transaction's
exact package coordinates and actions. It uses libdnf5's public history interface;
no SQL or extra Branespace database is introduced. Disabled history or unprotected
history paths are refused before contacting private owners. Empty native history
is supported. Missing, failed or mismatched evidence preserves the existing hold.

Actual signed package-manager checks used two ordinary-account SQLite homes.
Healthy reinstall retained both selections; busy owners prevented native unpack;
an injected native failure retained both private stopped states and the package
hold. A subsequent explicit reinstall recovered the original update identity and
completed both accounts. APT also refused a foreign post-hook, retained custody
when its success hook was absent, and rejected nonconforming staged integration.
DNF also refused disabled/mutable history and completed from a fresh empty history.

The focused commands included:

```text
python3 /private/tmp/branespace-apt-authentication-20261020/run.py \
  tests.system.package_managers.test_apt_installed.AptInstalledTransactionTests.test_interrupted_identical_reinstall_recovers_its_original_hold \
  tests.system.package_managers.test_apt_installed.AptInstalledTransactionTests.test_healthy_reinstall_keeps_the_same_release_and_both_private_instances

python3 /private/tmp/branespace-apt-authentication-20261020/run.py \
  tests.system.package_managers.test_apt_installed.AptInstalledTransactionTests.test_busy_owner_postpones_identical_reinstall_before_dpkg \
  tests.system.package_managers.test_apt_installed.AptInstalledTransactionTests.test_foreign_post_hook_cannot_finish_another_live_transaction \
  tests.system.package_managers.test_deb_stage.DebStageTests.test_native_hook_requires_the_complete_fixed_configuration

python3 /private/tmp/branespace-apt-authentication-20261020/run.py \
  tests.system.package_managers.test_apt_installed.AptInstalledTransactionTests.test_interrupted_identical_reinstall_recovers_its_original_hold \
  tests.system.package_managers.test_apt_bridge.AptBridgeTests.test_missing_post_hook_keeps_successfully_unpacked_files_under_hold

python3 /private/tmp/branespace-linux-consumers-20261019/run_dnf_transaction.py \
  tests.system.package_managers.test_dnf_installed.DnfInstalledTransactionTests.test_interrupted_identical_reinstall_recovers_its_original_hold \
  tests.system.package_managers.test_dnf_installed.DnfInstalledTransactionTests.test_busy_owner_postpones_identical_reinstall_before_rpm \
  tests.system.package_managers.test_dnf_installed.DnfInstalledTransactionTests.test_disabled_or_mutable_history_is_refused_before_owner_contact \
  tests.system.package_managers.test_dnf_installed.DnfInstalledTransactionTests.test_empty_native_history_confirms_only_the_current_transaction

python3 /private/tmp/branespace-apt-authentication-20261020/run-unprivileged.py \
  tests.unit.release.web_shell_delivery.test_linux_package.LinuxPackagePreparationTests.test_native_deb_includes_exact_hook_and_dependencies

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest \
  tests.unit.app.desktop.test_selection.NormalUpdateRegistrationTests \
  tests.unit.app.desktop.test_selection.LinuxNormalUpdateRegistrationTests

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tests.unit.app.desktop.test_replacement.NormalDirectUpdateTests.test_exact_installed_candidate_is_a_noop_without_database_access \
  tests.architecture.application.test_desktop_service_boundary.DesktopServiceBoundaryTests.test_normal_updates_retain_work_storage_and_package_ownership \
  tests.architecture.application.test_desktop_service_boundary.DesktopServiceBoundaryTests.test_linux_repository_trust_keeps_native_and_instance_authorities_separate
```

The three APT groups passed in 45.944, 41.199 and 41.466 seconds; the four DNF
checks passed in 80.448 seconds. The real unprivileged DEB build and independent
inspection passed in 6.887 seconds. All 38 private-registration checks and the
three direct-update/architecture checks passed. The two ordinary-user Linux
guard checks also passed: identical digests are accepted only for native package
owners, and malformed/direct identical-digest requests remain refused. Focused
Ruff, formatting, structure and diff checks passed. A test fixture's old assumption
that every stopped update must still select release 1 was corrected to assert the
explicit expected release; the rerun verified both actual private stopped states.

These are disposable R&D results on APT 3.0.3 and libdnf5 5.4.6.0, not release
qualification. Release admission and loaded systemd state remain fixture
substitutions; real running-service and reboot rehearsals remain open. The DNF
fixture container was stopped after use. Native package removal, damaged-hook
recovery and the remaining cross-platform integrated workflows are still pending.
No live home, release artifact, compatibility lock or production deployment changed.
The five-part goal remains active.

### R&D checkpoint: DNF terminal file removal, 2026-10-20

This implements the final file-removal phase of ADR-162's accepted uninstall
boundary. It does not yet coordinate automatic retirement of registered owners.
DNF can now remove an installation whose native consumer registry is already
empty. The native hook freezes that inventory and acquires exclusive executable
leases before RPM starts. Live files, registered consumers and partial retirement
records postpone before removal; root does not inspect private homes or load
application Python.

A separate `branespace.package_removal.v1` intent binds the operation identity,
manager, application, installed RPM coordinates and inventory. It uses the existing
durable native application guard, with a distinct schema so an interrupted update
cannot become removal authority. After a failed RPM removal, an explicit repeat
of the same removal resumes its original intent. Changed coordinates, malformed
evidence or a different operation cannot release that hold.

Completion requires the current DNF transaction's successful native history,
fresh absence from the RPM database, absent fixed integration files, absent
application directory and the unchanged empty inventory. The mapped DNF plugin
retains native custody through its post callback even after RPM removes its file.
Unrecognized application files remain untouched and prevent a completion claim.
The same protected, read-only native receipt mechanism records removal before
the durable startup block is cleared; its removal schema grants no update,
private-service or storage authority.

The initial native reproduction failed at the former unconditional removal
rejection. The corrected terminal-phase scenario passed in 4.177 seconds. All
six focused removal cases subsequently passed: empty-inventory success, live
executable postponement, active/retiring consumer rejection, failed RPM removal
and exact retry, changed pending coordinates, and leftover application files.
That run also discovered four imported pre-existing candidate/update cases;
all ten passed in 44.619 seconds. Imports were then scoped to modules, and
discovery confirmed exactly six removal cases without changing their behavior.
Two installed-hook reinstall regressions with ordinary-account SQLite homes
passed in 49.366 seconds. A native RPM build and independent byte/dependency
inspection under UID 10001 passed in 3.768 seconds.

Focused commands:

```text
python3 /private/tmp/branespace-linux-consumers-20261019/run_dnf_transaction.py \
  tests.system.package_managers.test_dnf_removal

python3 /private/tmp/branespace-linux-consumers-20261019/run_dnf_transaction.py \
  tests.system.package_managers.test_dnf_installed.DnfInstalledTransactionTests.test_healthy_reinstall_keeps_the_same_release_and_both_private_instances \
  tests.system.package_managers.test_dnf_installed.DnfInstalledTransactionTests.test_interrupted_identical_reinstall_recovers_its_original_hold

docker exec --user 10001:10001 -e BRANESPACE_DISPOSABLE_PACKAGE_TEST=1 \
  branespace-rpm-fedora-rd-20261016 /usr/bin/timeout --kill-after=5s 90s \
  /usr/bin/python3.14 -I -B -c 'import sys,unittest;sys.path.insert(0,"/core");unittest.main(module=None,argv=["unittest","-v","tests.unit.release.web_shell_delivery.test_linux_package.LinuxPackagePreparationTests.test_native_rpm_includes_exact_installed_dnf_hook"])'

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tests.architecture.application.test_desktop_service_boundary.DesktopServiceBoundaryTests.test_normal_updates_retain_work_storage_and_package_ownership \
  tests.architecture.application.test_desktop_service_boundary.DesktopServiceBoundaryTests.test_linux_repository_trust_keeps_native_and_instance_authorities_separate
```

Both architecture checks passed. Focused Ruff, formatting, structure and diff
checks passed. The review checked that failure does not clear custody, update
and removal intents cannot be interchanged, and native removal cannot delete
leftover files or private data to manufacture success. This is disposable R&D
on libdnf5 5.4.6.0, not release qualification or full uninstall completion.
Automatic same-user/cross-user registration retirement, APT removal, recovery
after the hook itself is missing, and the remaining platform rehearsals are
still pending. No release bytes, compatibility locks or live homes changed.

### R&D checkpoint: DNF ordinary-account retirement, 2026-10-20

Normal DNF removal now composes registration retirement with the terminal file
guard above. A native root coordinator freezes the public inventory, starts one
verified ordinary-account participant per UID and prepares every account before
any retirement. Each participant holds its private inventory and operator locks.
Stopped instances require an exact inactive native definition plus runner/runtime
locks. Running instances use the existing intake fence, settlement protocol and
native handle transfer; no service signal stands in for readiness.

After all preparations succeed, the parent releases the public inventory lease.
This is necessary because each ordinary account's existing registration CAS must
take that lease to retire its own record. Private custody remains held. Each owner
disables and removes only its exact startup definitions and registration records,
then returns a bounded completion response and exits. The terminal file guard
subsequently freezes a fresh empty inventory and acquires exclusive application
leases. A registration appearing during the intervening phase postpones deletion.
Root does not read private homes, open databases or run application Python.

Private removal intent/progress remains inspectable on failure. A lost response
is not retried, a failed native disable leaves the public record retiring, and no
such outcome reaches RPM removal. A lost final acknowledgement after actual
retirement still fails that DNF attempt; a later explicit removal can proceed only
from newly verified empty inventory. Automatic repair of partial private retirement
remains separate work. This implements ADR-162's existing uninstall decision and
introduces no new architecture authority.

Focused real-interface results:

- Actual DNF removal retired both ordinary accounts and removed the package in
  22.679 seconds. Each account's SQLite files and physical sentinel matched their
  pre-removal hashes; private startup selection, unit and status were absent.
- A busy second account postponed before the first account retired. That case
  and the six existing terminal-removal checks passed together in 28.171 seconds.
- Partial private retirement and lost completion response checks passed in
  35.326 seconds, retaining the appropriate failure state without replay.
- The existing two-account healthy-reinstall regression passed in 26.168 seconds.
- The ordinary-user native RPM build and independent hook/dependency inspection
  passed in 4.416 seconds.
- Native-entry rejection passed in 4.088 seconds: root or pipe invocation and a
  socket created by an ordinary peer cannot load Python through the new removal
  entry, just as with update and repair.
- A separate offline ordinary-user scenario started actual Core and Web Shell
  processes, prepared and settled them, received their native custody and retired
  the startup registration. The service exited successfully without a stop signal;
  installation identity and a physical sentinel remained. It passed in 10.113
  seconds. Release authentication and systemd loaded-state are synthetic in this
  fixture; this does not establish an integrated live-systemd/DNF removal result.

The running fixture initially lacked Git, Web Shell fixture sources and the
declared TUF server dependency. These were supplied only to its disposable image
or read-only inputs. A fixture-only diagnostic now preserves a Core startup cause
before the supervisor can settle the child; no production diagnostic disclosure
changed. An overlapping fixture mock was corrected before the successful run.

Focused commands used the existing isolated runners:

```text
python3 /private/tmp/branespace-linux-consumers-20261019/run_dnf_transaction.py \
  tests.system.package_managers.test_dnf_installed.DnfInstalledTransactionTests.test_remove_retires_both_ordinary_accounts_and_preserves_their_data

python3 /private/tmp/branespace-linux-consumers-20261019/run_dnf_transaction.py \
  tests.system.package_managers.test_dnf_installed.DnfInstalledTransactionTests.test_removal_prepares_every_owner_before_any_retirement \
  tests.system.package_managers.test_dnf_removal

python3 /private/tmp/branespace-linux-consumers-20261019/run_dnf_transaction.py \
  tests.system.package_managers.test_dnf_installed.DnfInstalledTransactionTests.test_uncertain_private_retirement_never_reaches_package_removal \
  tests.system.package_managers.test_dnf_installed.DnfInstalledTransactionTests.test_lost_retirement_reply_requires_a_new_explicit_removal_attempt

python3 /private/tmp/branespace-linux-consumers-20261019/run_dnf_transaction.py \
  tests.system.package_managers.test_dnf_installed.DnfInstalledTransactionTests.test_healthy_reinstall_keeps_the_same_release_and_both_private_instances

python3 /private/tmp/branespace-retirement-test-git-20261020/run_tests.py \
  tests.unit.app.desktop.test_systemd.RunningRetirementTests.test_running_core_and_shell_retire_without_signal_or_data_removal

python3 /private/tmp/branespace-linux-consumers-20261019/run_dnf_transaction.py \
  tests.system.package_lifecycle.test_candidate_preflight.PackageOwnerTransportTests.test_ordinary_peer_and_pipe_invocations_cannot_load_python

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest \
  tests.unit.app.server.test_native_update_control \
  tests.unit.app.desktop.test_systemd.SystemdUserServiceTests

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tests.architecture.application.test_desktop_service_boundary.DesktopServiceBoundaryTests.test_normal_updates_retain_work_storage_and_package_ownership \
  tests.architecture.application.test_desktop_service_boundary.DesktopServiceBoundaryTests.test_linux_repository_trust_keeps_native_and_instance_authorities_separate
```

The 52 focused native-control/systemd checks and two architecture checks passed.
The RPM inspection command is the same UID-10001 command recorded in the prior
checkpoint. Focused Ruff, formatting, structure and diff checks passed. Review
challenged the public/private lock order, fresh-inventory requirement, partial
retirement and lost-reply behavior. APT removal, guided partial-retirement and
missing-hook recovery, and the remaining integrated platform workflows remain
open. No live home, database, compatibility lock or final release artifact changed.
This is disposable R&D; the five-part goal remains active.

### R&D checkpoint: APT ordinary-account removal, 2026-10-20

An ordinary `apt-get remove branespace-rd` now composes the same all-account
retirement and terminal native guard exercised with DNF. The v3 hook parser
accepts one exact removal action; mixed installation/removal, duplicate removal,
unsupported architecture and ambiguous package coordinates are refused. All
accounts prepare before any startup registration is retired. Private databases
and physical files remain with their owners; root runs only native coordination.

APT's package-owned hook disappears during dpkg removal. The existing transient
bridge therefore captures its current native executable in a fixed root-private
`/run/branespace-rd-apt-retirement/control/post` before contacting instance owners.
The callback is streamed, made non-writable, retained by descriptor and removed
only if its identity is unchanged. The original APT process remains bound by its
pidfd; an unrelated root callback cannot complete the removal. The success-only
post hook invokes this retained executable after dpkg removes the installed hook.
It verifies native dpkg removal, absence of the fixed hook/configuration and
application, unchanged empty consumer inventory and the original native file hold
before publishing completion. Native query errors do not prove package absence.

The first real two-account reproduction hit the former unconditional removal
rejection. An initial implementation also exposed an overstrict shared-directory
ancestry check on the new private callback directory; the corrected private
ancestry check preserves root ownership and canonical-path checks. Two-account
removal then passed in 19.119 seconds, preserving each account's SQLite and file
hashes and removing its startup records.

Adversarial review found a separate crash-cleanup problem: a stale retained
callback could shadow the next update's installed handler. The regression
reproduced a native APT success with the Branespace journal still held. The fixed
dispatcher prefers the installed handler while it exists and uses the retained
callback only after removal. The exact regression then passed along with normal
removal, healthy reinstall and both protocol checks (five tests, 51.161 seconds).

Other focused results:

- Busy-second-account postponement, failed dpkg removal with explicit exact-intent
  retry, and unrelated-root callback rejection: three tests, 39.697 seconds.
- Partial private retirement, symlink/writable callback rejection before any
  retirement, and preservation of unknown leftover application files: three
  tests, 31.197 seconds. No failure manufactured a completion receipt.
- Existing bridge custody and unrelated-peer regression: one test, 38.046 seconds.
- DNF success and exact failed-removal retry after the shared guard change:
  two tests, 4.977 seconds.
- Ordinary-user native DEB construction and independent hook/dependency
  inspection: one test, 6.541 seconds. Both existing update-ownership and Linux
  repository-trust architecture checks also passed.

Focused commands (each invocation uses the existing disposable offline runner):

```text
python3 /private/tmp/branespace-apt-authentication-20261020/run.py \
  tests.system.package_managers.test_apt_installed.AptInstalledTransactionTests.test_removal_prepares_every_account_before_any_retirement \
  tests.system.package_managers.test_apt_installed.AptInstalledTransactionTests.test_failed_dpkg_removal_retries_only_the_exact_original_hold \
  tests.system.package_managers.test_apt_installed.AptInstalledTransactionTests.test_foreign_removal_callback_cannot_release_the_live_hold

python3 /private/tmp/branespace-apt-authentication-20261020/run.py \
  tests.system.package_managers.test_apt_installed.AptInstalledTransactionTests.test_partial_private_retirement_prevents_dpkg_removal \
  tests.system.package_managers.test_apt_installed.AptInstalledTransactionTests.test_unsafe_retained_callback_is_refused_before_any_retirement \
  tests.system.package_managers.test_apt_installed.AptInstalledTransactionTests.test_unowned_application_files_prevent_a_removal_completion_claim

python3 /private/tmp/branespace-apt-authentication-20261020/run.py \
  tests.system.package_managers.test_apt_installed.AptInstalledTransactionTests.test_stale_removal_callback_does_not_hide_successful_update \
  tests.system.package_managers.test_apt_installed.AptInstalledTransactionTests.test_remove_retires_both_accounts_and_preserves_their_data \
  tests.system.package_managers.test_apt_installed.AptInstalledTransactionTests.test_healthy_reinstall_keeps_the_same_release_and_both_private_instances \
  tests.system.package_managers.test_apt_authentication.AptAuthenticationTests.test_protocol_requires_exact_matching_actions_and_canonical_configuration \
  tests.system.package_managers.test_apt_authentication.AptAuthenticationTests.test_protocol_removal_requires_one_exact_installed_package

python3 /private/tmp/branespace-apt-authentication-20261020/run.py \
  tests.system.package_managers.test_apt_bridge.AptBridgeTests.test_custody_survives_hook_exit_and_unrelated_root_peer_cannot_complete

python3 /private/tmp/branespace-linux-consumers-20261019/run_dnf_transaction.py \
  tests.system.package_managers.test_dnf_removal.DnfRemovalTests.test_empty_inventory_removal_completes_after_native_rpm_success \
  tests.system.package_managers.test_dnf_removal.DnfRemovalTests.test_failed_rpm_removal_retries_the_exact_original_hold

python3 /private/tmp/branespace-apt-authentication-20261020/run-unprivileged.py \
  tests.unit.release.web_shell_delivery.test_linux_package.LinuxPackagePreparationTests.test_native_deb_includes_exact_hook_and_dependencies

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tests.architecture.application.test_desktop_service_boundary.DesktopServiceBoundaryTests.test_normal_updates_retain_work_storage_and_package_ownership \
  tests.architecture.application.test_desktop_service_boundary.DesktopServiceBoundaryTests.test_linux_repository_trust_keeps_native_and_instance_authorities_separate
```

Focused Ruff, formatting, structure and diff checks passed. Review covered stale
callback dispatch, exact original removal retries, callback identity and lifetime,
protected native status readback and preservation of uncertain completion.

These tests use real native package managers and ordinary-account SQLite stores;
release admission and loaded systemd state remain fixture substitutions. They do
not qualify running-service package removal, reboot behavior or releases. Guided
partial-retirement and missing-hook recovery remain open, alongside the remaining
integrated platform workflows. No live home, compatibility lock or final release
artifact changed. The five-part goal remains active in R&D.

### R&D checkpoint: guided interrupted startup retirement, 2026-10-20

The existing desktop **Finish disabling background startup** action now has a
demonstrated recovery route from interrupted package removal. No new retirement
state machine or privileged recovery endpoint was needed. In the affected
ordinary account it invokes the existing closed desktop `disable` action,
rechecks the selected instance and native service, removes its exact remaining
startup records and preserves the database and physical files. The native package
manager then performs a fresh explicit removal using its existing inventory and
file guards. An owner's recovery cannot remove the shared application by itself.

The APT and DNF failure messages now point to this action when instance-owner
preparation/retirement cannot finish. The user route is:

1. Let active work finish. In each account reporting interrupted background
   startup removal, open the installed Branespace app and select that instance.
2. Choose **Finish disabling background startup**. If the OS service operation
   still fails, retain the reported state and correct that failure first.
3. After those accounts complete retirement, repeat the explicit package removal.
   This retains their instance data. A missing application/hook or a pending file
   removal hold is a different recovery case and is not cleared by this action.

The disposable fixture now exercises the actual desktop CLI dispatcher under the
ordinary UID after a package-triggered failure. It observes the retiring state,
performs `disable`, checks the resulting unregistered state, repeats native package
removal and verifies both accounts' original database/file hashes. Portable
runtime admission and systemd's bus remain fixture substitutions; package
managers, native UID/peer checks, registration stores and SQLite are real.

APT recovery passed both before unit-file deletion and after a failed native
daemon reload (two tests, 38.386 seconds). DNF's interrupted owner recovery passed
in 31.904 seconds. Three existing focused desktop/native tests also passed: the
retiring state presents its removal action, an absent unit requires disable and
reload confirmation, and an active or foreign job cannot be cleaned up under an
absent unit pathname. The final APT recovery rerun passed in 22.477 seconds after
tightening the fixture to permit a stop command only during the owner's explicit
Finish action; automatic package retirement still forbids service-stop commands.
Focused Ruff, formatting, structural and diff checks passed.

```text
python3 /private/tmp/branespace-apt-authentication-20261020/run.py \
  tests.system.package_managers.test_apt_installed.AptInstalledTransactionTests.test_partial_private_retirement_prevents_dpkg_removal \
  tests.system.package_managers.test_apt_installed.AptInstalledTransactionTests.test_owner_finishes_removal_after_native_reload_was_unconfirmed

python3 /private/tmp/branespace-linux-consumers-20261019/run_dnf_transaction.py \
  tests.system.package_managers.test_dnf_installed.DnfInstalledTransactionTests.test_uncertain_private_retirement_never_reaches_package_removal

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tests.unit.release.linux_runtime.test_desktop_protocol.DesktopProtocolTests.test_retiring_registration_projects_only_its_removal_action \
  tests.unit.app.desktop.test_systemd.SystemdUserServiceTests.test_absent_unit_retirement_retries_disable_and_requires_loaded_state_to_clear \
  tests.unit.app.desktop.test_systemd.SystemdUserServiceTests.test_missing_unit_does_not_allow_cleanup_of_an_active_or_foreign_job
```

This closes guided recovery for interrupted private startup retirement. Missing
package-hook/file-completion recovery and the integrated platform rehearsals
remain open. These are focused R&D results, not release qualification.

### R&D checkpoint: completing removal after the package hook is gone, 2026-10-20

APT and DNF now retain a small native repair command before retiring instance
owners or deleting application files. It lives outside the removed package at
`/var/lib/<package>/package-removal-recovery/BranespacePackageGuard`, in a
root-owned `0700` directory with executable mode `0500`. The exact existing
removal intent is retained there as a `0400` record. These are bounded native
package-custody files; no instance data, credentials or interpreter are copied.
This implements ADR-162's accepted explicit-repair boundary without changing
package authority, retirement semantics or private storage ownership.

If removal deletes the application and its hook but completion remains pending,
the package error now names the retained administrator command:

```text
sudo /var/lib/branespace-rd/package-removal-recovery/BranespacePackageGuard --branespace-finish-package-removal
```

The production package uses the same fixed path with `branespace` in place of
`branespace-rd`; this does not authorize production publication. The command
verifies the exact pending intent and original empty consumer inventory, then
uses native package-database readback to establish removal. It holds both
APT/dpkg transaction locks, or modern RPM's transaction lock, through completion.
Native package status, integration files and application absence must all agree.
Only then does the existing guard publish the exact immutable completion receipt
and clear its pending marker. It does not replay a package operation, open a
private home, run Python, retire another account or delete leftover files.
If files remain, their owner must inspect and resolve them separately.

The native checks retain the hold for an installed package, an application
leftover, either busy dpkg lock, a busy RPM lock, a missing native database,
changed intent, an unsettled registry or a helper copied to another location.
An ordinary UID cannot invoke administrator repair. A missing package database
is checked before querying it; inspection cannot manufacture an empty replacement
and call that success. Readback is bounded and failed native queries never mean
absence. The RPM path currently supports the existing modern SQLite rpmdb.

Four focused DNF tests passed in 7.583 seconds; three APT tests passed in 40.226
seconds with AddressSanitizer and UndefinedBehaviorSanitizer. They cover retained
repair, the refusals above, exact retry of a failed native removal and normal
removal. APT also verified both ordinary accounts' original database/file hashes
after repair. Two existing architecture checks passed, along with Ruff,
formatting, affected structural and diff checks. Initial fixture failures
(a protected `0755` parent on Fedora and a cross-filesystem test file move) were
preserved before their focused corrections and reruns.

```text
python3 /private/tmp/branespace-linux-consumers-20261019/run_dnf_transaction.py \
  tests.system.package_managers.test_dnf_removal.DnfRemovalTests.test_remaining_application_files_cannot_be_reported_as_complete \
  tests.system.package_managers.test_dnf_removal.DnfRemovalTests.test_retained_repair_cannot_complete_an_installed_package \
  tests.system.package_managers.test_dnf_removal.DnfRemovalTests.test_failed_rpm_removal_retries_the_exact_original_hold \
  tests.system.package_managers.test_dnf_removal.DnfRemovalTests.test_empty_inventory_removal_completes_after_native_rpm_success

python3 /private/tmp/branespace-apt-authentication-20261020/run.py \
  tests.system.package_managers.test_apt_installed.AptInstalledTransactionTests.test_unowned_application_files_prevent_a_removal_completion_claim \
  tests.system.package_managers.test_apt_installed.AptInstalledTransactionTests.test_failed_dpkg_removal_retries_only_the_exact_original_hold \
  tests.system.package_managers.test_apt_installed.AptInstalledTransactionTests.test_remove_retires_both_accounts_and_preserves_their_data

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tests.architecture.application.test_desktop_service_boundary.DesktopServiceBoundaryTests.test_normal_updates_retain_work_storage_and_package_ownership \
  tests.architecture.application.test_desktop_service_boundary.DesktopServiceBoundaryTests.test_linux_repository_trust_keeps_native_and_instance_authorities_separate
```

Review covered protected retention, native lock lifetime, query-error handling,
exact intent/inventory reconciliation and the absence of private-home or package
replay authority. These focused results close terminal removal completion after
the application/hook is gone. Repair of partially installed or damaged packages,
running-service/reboot workflows and the remaining integrated platform rehearsals
are not qualified by them. No compatibility lock, release artifact, live home or
public deployment changed. The five-part goal remains active in R&D.

### R&D checkpoint: live systemd service through APT update and removal, 2026-10-20

The integrated Debian rehearsal now uses an actual systemd user manager, one
ordinary account, the native launcher, live Core/Shell processes, selected SQLite
and installed APT hooks. A disposable signed local repository supplies version 2.
The update replaces package files, settles the original Core/Shell children and
starts new children while retaining the supervisor, control socket, browser
origin and installation identity. HTTP status returns 200 afterward. A subsequent
ordinary systemd stop/start launches the updated installation at that same origin.
Native APT removal of the running idle installation then retires startup and
settles every observed process. The original database identity, a seeded canonical
event and a physical file remain readable under the ordinary account. There is no
remaining package-removal hold.

This found and corrected a real integration defect: the removal callback was
retained under `/run`, which this systemd container mounts `noexec`. Dpkg removed
the application successfully, but APT could not execute the final callback. Its
exact native bytes now remain in the root-private
`/usr/libexec/<package>-apt-retirement/post` instead; the transient socket stays
under `/run`. The callback must be executable before any owner retirement begins.
Existing identity, permissions, live-manager and exact-completion checks remain.
The native stager and package configuration agree on the new fixed path.

The repeatable source scenario is
`tests/system/package_managers/rehearse_package_service.py apt` (originally
`rehearse_apt_service.py`), with its explicit
release/source probe alongside it. It refuses execution outside an explicitly
enabled disposable Linux container. The runner uses Debian 13, Python 3.14,
systemd as PID 1, UID 10001's actual user manager, an isolated writable cgroup
namespace, native proc inspection, no external network and no host mounts or
credentials. It asserts `noexec` on `/run`. In that prepared environment:

```text
BRANESPACE_DISPOSABLE_PACKAGE_TEST=1 \
BRANESPACE_DISPOSABLE_SYSTEMD_PACKAGE_TEST=1 \
/usr/local/bin/python3.14 -I -B /core/tests/system/package_managers/rehearse_package_service.py apt
```

The exact host invocation was
`python3 /private/tmp/brane-apt-running-service-20261020/run.py 14`.
Its passing report is `14-result.json` in that directory; the earlier removal
failure remains in `13-result.json` and `attempt-13.log`. All owned containers
and services were removed afterward. Three focused native APT regressions also
passed with AddressSanitizer and UndefinedBehaviorSanitizer: a foreign callback
cannot complete the live hold, unsafe retained callback files prevent retirement,
and a stale callback cannot hide update completion. Their exact invocation was:

```text
python3 /private/tmp/branespace-apt-authentication-20261020/run.py \
  tests.system.package_managers.test_apt_installed.AptInstalledTransactionTests.test_foreign_removal_callback_cannot_release_the_live_hold \
  tests.system.package_managers.test_apt_installed.AptInstalledTransactionTests.test_unsafe_retained_callback_is_refused_before_any_retirement \
  tests.system.package_managers.test_apt_installed.AptInstalledTransactionTests.test_stale_removal_callback_does_not_hide_successful_update
```

Those three checks passed in 34.955 seconds. The two focused architecture checks
from the preceding checkpoint passed again, as did Ruff, formatting, affected
structural checks and diff validation. No exhaustive suite ran.

Application release admission, initial-pairing completion and the source runtime
remain explicit fixture seams. This demonstrates the composed service/package
lifecycle; it does not qualify a distributed release, browser pairing, actual
login/reboot, multi-account live-service operation or the other package managers.
Those integrated workflows and release qualification remain open. No live home,
compatibility lock, canonical release artifact or public deployment changed.

### R&D checkpoint: live DNF lifecycle and Fedora startup, 2026-10-20

The same source rehearsal now accepts `apt` or `dnf`. Fedora 44's actual systemd
user manager, libdnf5 plugin and signed repository/RPM completed the running
instance workflow: update, HTTP readiness, explicit stop/start, then package
removal. Update retained the supervisor, control socket, installation identity
and browser origin while replacing both Core and Shell children. Restart used
the updated installation at that same origin. Removal retired startup and every
observed process, removed the application and left no pending package hold; the
selected SQLite identity, seeded canonical event and physical file survived.
Debian's APT path passed again with the same final source.

The first running Fedora attempt exposed a real startup defect. Its global
`service.d/10-timeout-abort.conf` changes the stop-timeout action to `abort`, and
our exact unit inspection rejected that inherited override. Registration now
owns an empty private file of the same name in the instance unit's drop-in
directory, masking that one inherited file. The primary unit states
`TimeoutStopFailureMode=terminate` explicitly and retains `SendSIGKILL=no`.
No global systemd setting changes. Both real managers reported `terminate` at
initial startup, after update and after restart. This uses systemd's documented
[per-unit drop-in precedence](https://www.freedesktop.org/software/systemd/man/latest/systemd.unit.html).

Only the exact owned empty mask is admitted by native readback. Nonempty,
foreign, duplicate or malformed drop-in listings, symlinks, mutable files and
extra directory entries remain refused. Removal deletes only that verified mask
and its directory, including a retry after the primary unit has already gone.
The existing current-user service boundary remains unchanged. The shared source
probe still substitutes release admission, source execution and initial pairing;
it does not mock systemd, package signatures/hooks, process settlement or storage.

Exact host commands:

```text
python3 /private/tmp/brane-dnf-running-service-20261020/run.py 6
python3 /private/tmp/brane-apt-running-service-20261020/run.py 15

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tests.unit.app.desktop.test_systemd.SystemdUserServiceTests \
  tests.architecture.application.test_desktop_service_boundary.DesktopServiceBoundaryTests.test_normal_updates_retain_work_storage_and_package_ownership \
  tests.architecture.application.test_desktop_service_boundary.DesktopServiceBoundaryTests.test_linux_repository_trust_keeps_native_and_instance_authorities_separate
```

The passing reports are `6-result.json` and `15-result.json` in their respective
temporary directories. Fedora's startup failure remains in `4-result.json` and
`attempt-4.log`; the earlier PAM failure was a disposable fixture account problem,
corrected by native account creation before the product check. Both runners used
isolated containers with no host mounts, credentials or external network, actual
ordinary-user managers and `noexec` `/run`; both removed their owned containers.
The focused service class passed 23 tests and the two architecture checks passed.
Ruff, formatting, affected structural checks and diff validation passed. Review
covered mask ownership, exact loaded paths, interrupted removal and preservation
of foreign files. No exhaustive suite ran.

This closes the idle single-account APT and DNF service/package composition
rehearsal. Actual login/reboot, multi-account live-service and busy-work workflows,
distributed release inputs and the other platform rehearsals remain unqualified.
No live home, compatibility lock, canonical release artifact or public deployment
changed. The overall installation/lifecycle goal remains active in R&D.

### R&D checkpoint: active HTTP intake and automatic next-login startup, 2026-10-20

The shared native APT/DNF rehearsal now holds a real Core HTTP request open while
requesting a package update. `Expect: 100-continue` confirms that Core is reading
the body before the update starts; no readiness result or service operation is
mocked. Both managers postpone before their file-replacement script runs. The
application version, supervisor, children, control socket, origin and installation
remain unchanged. Completing the original request still reaches ordinary body
validation, and a fresh request through the Shell proxy is accepted for validation
too. No pairing code is sent, no authority is issued and no operation is replayed.
A new explicit update then completes normally.

After update and an ordinary service restart, the test ends the disposable
account's actual PAM session and user manager, waits for all observed processes
to exit, then opens a new PAM session. The enabled unit must start automatically;
the test issues no service-start operation. This uncovered a product defect on
both Debian and Fedora: successful stops retained timestamps in the outer crash
budget, so several normal transitions within one minute could prevent the next
login from starting Branespace.

The runner now clears that budget only after a successful session exit and child
settlement. An operator interruption during the wait goes through the same
settlement first. Abrupt process loss, failed startup/cleanup and exhausted child
recovery retain the existing history or attention latch. The focused regression
failed for both clean-exit and interrupted-wait cases before the correction;
afterward repeated clean stops/logins pass while uncertain cleanup still prevents
the next automatic launch. No recovery limit was increased.

Both complete native rehearsals now pass through automatic next-login startup at
the same origin and installation identity, followed by package removal with
canonical event, selected-database identity and physical-file retention. Exact
commands and disposable reports:

```text
python3 /private/tmp/brane-dnf-running-service-20261020/run.py 9
python3 /private/tmp/brane-apt-running-service-20261020/run.py 17

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tests.unit.app.desktop.test_runner.DesktopRunnerTests \
  tests.architecture.application.test_desktop_service_boundary.DesktopServiceBoundaryTests.test_normal_updates_retain_work_storage_and_package_ownership
```

`9-result.json` and `17-result.json` record six passing workflow observations each.
The earlier login failures remain in Fedora `8-result.json` and Debian
`16-result.json`. All owned containers were removed. The 13 runner tests and one
architecture check passed in 0.093 seconds; Ruff, formatting, the three affected
structural scopes and diff validation passed. The Windows native-file expectation
was aligned with clean-stop accounting but was not rerun on Windows in this slice.
Review covered settlement before clearing history, failure latching, native
automatic startup and the test's explicit release/pairing seams.

This is actual PAM/user-manager login evidence inside disposable containers, not
a graphical desktop or whole-host reboot qualification. The active-work case is
finite HTTP intake, not a model/tool workload. Those broader workflows, multiple
live user accounts and remaining platform/distribution work stay open. No live
instance, source pins, canonical release artifacts or public deployment changed.

### R&D checkpoint: Homebrew vendor lifecycle and receipt failures, 2026-10-20

The reproducible observer in
[the Homebrew lifecycle observer](../../../tools/web_shell/homebrew/rehearse.py)
uses a copied Homebrew checkout, a private local tap and inert shell fixtures.
It changes no installed application, service or instance. Source was Homebrew
`cdc1ca503231b9a96da64526774915d913c3ec9f`, with its installed portable Ruby
`4.0.7`; the Git archive SHA-256 was
`f6ed4752c93a5816a116d579fc8b009d0ad5800a26468ad08ac4965e9830bc58`.
The nonstandard prefix makes this manager-ordering evidence, not supported-prefix
or release qualification. Busy work and uncertain replacement are simulated by
the fixture; no Core runtime, storage adapter or native update guard is exercised.

The experiment establishes the following constraints for the remaining macOS
vendor installer and Homebrew integration:

| Path | Observed result |
| --- | --- |
| Stock `installer script` plus `uninstall script` | Upgrade runs the old removal script before the new installer. The new installer sees the old synthetic application already removed. |
| Custom Installer artifact with its own removal method | Installation and upgrade run, but JSON receipt reconstruction loses the custom removal method. Uninstall reports success and removes the cask receipt while vendor files remain. This approach is rejected. |
| Cask-local lifecycle adapter retained through a legacy Ruby flight | Explicit successor/upgrade context distinguishes upgrade/reinstall from removal. An idle upgrade and same-version reinstall avoid premature removal. Busy upgrade returns failure with old bytes unchanged; Homebrew reruns the old installer. |
| Failed removal with default individual-cask trust | The first removal refusal preserves the application and installed recipe. Homebrew nevertheless removes its trust entry; the next uninstall skips the vendor handler and reports success while vendor files remain. |
| Explicit trust of the disposable tap | The removal handler remains available after refusal, including `--force`; a later idle uninstall removes the synthetic application and recipe. This is a separate observation, not a cure for the default-trust result. |
| New installer changes vendor files, then fails | Homebrew reruns the old installer. The fixture's independent pending marker refuses that invocation; rollback then loses the installed recipe. Later upgrade/uninstall commands fail as not installed without reaching the vendor. A fresh install reaches the vendor but the marker still refuses replacement. |

The last case demonstrates why manager receipt state cannot substitute for the
approved native update intent and explicit repair. The experiment does not prove
that real application, database, startup or cross-account recovery is complete.
It also does not authorize adding a new permanent authority or changing ADR-162.

Homebrew's [Cask Cookbook](https://docs.brew.sh/Cask-Cookbook) documents that
structured flights deny outbound Unix control sockets, while vendor installer
scripts run without that sandbox. Legacy Ruby flights remain temporarily
available for third-party taps and produce a deprecation warning; official taps
reject them. The experimental adapter additionally uses an internal artifact
method. It is **not adopted as a product cask**. A maintained integration choice,
real native macOS coordination, interrupted repair and installed workflows still
need completion before a Homebrew path can be offered to users. No global
Homebrew class, sandbox setting or installed tap was patched.

Actual commands and retained local outputs:

```text
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m tools.web_shell.homebrew.rehearse --workspace /private/tmp/branespace-homebrew-lifecycle-20261020-b
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m tools.web_shell.homebrew.rehearse --workspace /private/tmp/branespace-homebrew-lifecycle-20261020-c --case uncertain
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v tools.web_shell.homebrew.test_rehearse
```

The full observer completed ten recorded observations. Review of its last case
found that the first report attributed a refusal to the fixture even though the
manager had stopped before invoking it. The focused `-c` run refines that case
into three observations, checks the lost recipe explicitly, and adds a fresh
install that actually reaches the vendor. The original `-b` result is retained;
its last interpretation is superseded by `-c/observations.json`, not silently
counted as independent vendor-guard evidence. Earlier loader and retry failures
remain under `/private/tmp/branespace-homebrew-owner-20261020` and
`/private/tmp/branespace-homebrew-lifecycle-20261020`.

Three observer fault tests passed: command failures retain logs/results, an
expired budget starts no command, and timeout terminates an owned process group
whose child ignores TERM. The first sandboxed test invocation could not execute
read-only `ps`; the rerun with process inspection passed in 0.611 seconds.
Scoped Ruff, formatting, structural and diff checks passed. The copied manager
prefixes and caches were removed after preserving logs, recipes and receipts.
There was no product-suite run, source repin, release build or public deployment.
Windows/Chocolatey execution remains pending a visible Jump Desktop test shell.

## R&D checkpoint: macOS native package consumer inventory (2026-10-20)

The native inventory now compiles into the macOS command launcher as well as
Linux. It retains the existing closed registration protocol and minimal public
coordinates: OS UID, registration/installation identities, selection/definition
digests and preparation/active/retirement state. The macOS client binds the
launchd definition and the bundle's actual command entry. Direct user-owned apps
continue to use their private registration inventory. This implements the
existing ADR-162 normal-update boundary; it does not add a new architecture
decision or finish Homebrew integration.

The shared native implementation uses macOS file timestamps, exclusive rename
and full filesystem flushes while retaining exact compare-and-set, interrupted
publication handling, owner-only records, pending-update refusal and application
leases. Root-owned administrator-writable package ancestry follows the existing
native application-guard trust boundary. The Python reader had a separate
mismatch: it rejected the standard root:admin `/Applications` container. Its
bounded correction admits that OS ancestor while continuing to reject writable
bundle inputs, foreign ownership and world-write permissions. The ownership
tests reproduce the rejection before the fix and exercise those refusals after
it; their ownership metadata is supplied by the unit fixture, not a substitute
for actual macOS multi-UID execution.

Focused commands from this worktree:

```sh
BRANESPACE_TEST_LAUNCHD=1 \
  /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tests.unit.app.desktop.test_replacement.NormalDirectUpdateTests.test_launchd_keeps_its_job_and_pid_through_the_normal_update \
  tests.unit.app.desktop.test_application

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tests.unit.release.web_shell_delivery.test_native_application_guard.NativeApplicationGuardClientTests.test_consumer_inventory_refuses_user_owned_namespace_before_loading_python

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tests.unit.app.desktop.test_inputs.SharedApplicationInputsTests \
  tests.architecture.application.test_desktop_service_boundary.DesktopServiceBoundaryTests.test_shared_application_reads_preserve_private_service_and_replacement_custody \
  tests.architecture.application.test_desktop_service_boundary.DesktopServiceBoundaryTests.test_normal_updates_retain_work_storage_and_package_ownership

/usr/local/bin/docker run --rm --user 0 \
  --name brane-posix-inventory-20261020 --network none \
  --mount type=bind,source=/Users/ivansivak/.codex/worktrees/unified-instance-storage/branespace,target=/core,readonly \
  -w /core branespace-retirement-test-git-rd:20261020 \
  /usr/bin/timeout --kill-after=5s 180s /usr/local/bin/python3.14 -I -B \
  -c 'import sys,unittest;sys.path.insert(0,"/core");unittest.main(module=None,argv=["unittest","-v","tests.system.package_lifecycle.test_consumer_registry","tests.system.package_lifecycle.test_consumer_command"])'
```

The actual launchd update passed before the extension (32.053 seconds), then
the updated native command passed it with 17 desktop lifecycle tests (18 total,
34.698 seconds). The real job retained its PID, stable browser origin and native
control socket through replacement; exact installed identity stayed unchanged,
HTTP status remained available, and cleanup removed the unique disposable job.
Release authentication and source-runtime composition are explicit fixture seams.
The native inventory refusal check passed in 2.045 seconds without entering the
stub Python runtime. The 14 input checks and two architecture checks passed in
0.030 seconds. The Linux container passed 26 native inventory/command checks in
1.789 seconds, with only the macOS administrator-parent case skipped. The initial
container invocation inherited the image's ordinary UID and skipped all 27;
that invocation is not counted as execution evidence. The corrected root run
remained confined to the disposable container, which was removed afterward.

The same 27 native tests are now prepared for explicit disposable macOS root/UID
execution with `BRANESPACE_TEST_MACOS_PACKAGE=1`. That check remains pending:
this Mac requires interactive sudo authentication, and the owner was given the
exact command. It creates no accounts and writes only disposable temporary
directories; it does not touch `/Applications` or a live instance. Native
macOS cross-user inspection/update commands still refuse admission; their
verified handoff, the complete Mac package coordinator and a maintainable
Homebrew integration remain unfinished. No release artifact was rebuilt, no
compatibility source was repinned, and no staging/public deployment changed.
The overall installation/lifecycle goal remains active in R&D.

## R&D checkpoint: macOS read-only package owner inspection (2026-10-20)

The native package command now admits read-only macOS owner inspection. It
retains the public inventory while a bounded native child permanently drops to
that account, removes inherited descriptors/environment, and starts the fixed
private inspection module. The module derives the account home from native
metadata and uses the platform's existing registration directory. Root receives
only success bound to the public request digest, never private selections or
diagnostics. macOS candidate preflight and update coordination still refuse
admission. This is implementation of the accepted normal-update boundary, not
new release authority or a completed Homebrew integration.

macOS uses native UID/GID operations and refuses to fork a multithreaded parent.
It has no Linux parent-death signal; bounded observation and cleanup apply only
to this read-only child, which retains its application lease until actual exit.
These checks never establish that a live Core has settled. The common byte
fingerprint now compiles with macOS timestamps; its digest matches the existing
Python representation, including Unicode names and contained symbolic links.

Focused commands from this worktree:

```sh
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tests.unit.app.desktop.test_selection \
  tests.architecture.application.test_desktop_service_boundary.DesktopServiceBoundaryTests.test_shared_application_reads_preserve_private_service_and_replacement_custody \
  tests.architecture.application.test_desktop_service_boundary.DesktopServiceBoundaryTests.test_normal_updates_retain_work_storage_and_package_ownership

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tests.unit.app.desktop.test_selection.DesktopSelectionTests.test_package_owner_uses_native_account_home_and_platform_registration_path \
  tests.unit.release.web_shell_delivery.test_native_application_guard.NativeApplicationGuardClientTests.test_owner_inspection_uses_the_fixed_read_only_module_and_bundle \
  tests.unit.release.web_shell_delivery.test_native_application_guard.NativeApplicationGuardClientTests.test_native_posix_fingerprint_matches_the_macos_bundle

docker run --rm --user 0 --name brane-owner-inspection-20261020 --network none \
  --tmpfs /nonexistent:rw,mode=700,uid=65534,gid=65534 \
  --mount type=bind,source=/Users/ivansivak/.codex/worktrees/unified-instance-storage/branespace,target=/core,readonly \
  -w /core branespace-retirement-test-git-rd:20261020 \
  /usr/bin/timeout --kill-after=5s 120s /usr/local/bin/python3.14 -I -B \
  -c 'import sys,unittest;sys.path.insert(0,"/core");unittest.main(module=None,argv=["unittest","-v","tests.system.package_lifecycle.test_owner_inspection","tests.system.package_lifecycle.test_consumer_command"])'
```

The selection and architecture group passed 81 checks in 1.058 seconds. The
three focused native/path checks passed in 2.528 seconds; the path test is also
included in that 81-test group. The earlier native command refusal check passed
in 2.389 seconds. The actual Linux UID-handoff run initially passed 16 of 17
checks in 14.740 seconds: its capability-removal fixture cleared effective and
permitted CAP_KILL but allowed root to regain it from the bounding set on exec.
Removing that source in the fixture made the isolated refusal check pass in
1.340 seconds. The corrected complete native group passed all 17 checks in
14.843 seconds. The product capability check was unchanged. Scoped Ruff,
formatting, structural checks and `git diff --check` passed.

The macOS system fixture is ready to test the actual native UID drop under the
invoking sudo user while substituting only a disposable account-home lookup,
runtime wrapper and release/home admission. It creates no account and does not
open a real instance or database. That privileged macOS execution remains
pending the owner's Terminal run; compilation and ordinary-account launcher
tests do not prove it. No final artifact, source pin or deployment changed.

## R&D checkpoint: two simultaneous Linux package users (2026-10-20)

The existing native service rehearsal now accepts `--two-users`. It creates a
second ordinary account and PAM/user-manager session only inside the explicitly
disposable container. Both accounts run real installed supervisors, Core/Shell
children, private selected SQLite stores and systemd user units against one
shared package. Their origins, installation identities and public UID records
must remain distinct. Release admission, source-runtime composition and initial
pairing retain the documented fixture seams; native managers, package signatures,
hooks, process settlement and storage operations are not mocked.

Both Debian/APT and Fedora/DNF passed all seven workflow observations:

- Both ordinary accounts run concurrently with independently enabled startup.
- An issued HTTP request in the later UID postpones the shared update, preserves
  both process sets and releases any earlier account's preparation. The original
  request completes normally and both accounts accept subsequent intake.
- A later idle update replaces the shared package, restarts both Core/Shell child
  pairs and preserves each supervisor PID, origin, installation and control socket.
- Explicit service restart retains each account's origin and identity.
- Ending and recreating each actual PAM session starts its enabled updated
  service without a service-start call; the other account remains unchanged.
- An issued HTTP request also postpones shared removal for both accounts without
  disrupting either runtime or losing subsequent intake.
- Idle removal settles both accounts, removes their startup/public registrations
  and application files, and retains each selected database identity, canonical
  fixture event and physical file.

The exact host commands were:

```sh
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-apt-two-users-20261020/run.py 1
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B \
  /private/tmp/brane-dnf-two-users-20261020/run.py 1
```

Each command created its own isolated container with no external network or host
mounts and a 360-second rehearsal bound. Both returned success and removed their
containers. Reports are `1-result.json` in those same directories, alongside
native logs and each account's service/Core logs. Both consumed the same source
snapshot (`86dbc625e7a1e0444624a433e639f3520a97a7cb872982f67f6ab0e255ff0a38`);
the archived rehearsal/probe bytes were compared with the current worktree.
The source patch only extends the rehearsal: no product correction was needed.
Scoped Ruff, formatting, structural checks and `git diff --check` passed.

This closes the two-running-account native update/removal and PAM relogin R&D
case. It does not qualify whole-host reboot, a graphical desktop, model/tool
workload settlement, every storage adapter or distributed release inputs. The
privileged macOS run still needs interactive sudo authentication; Jump Desktop
still reports no accessible window. Remaining macOS/Homebrew, Windows/Chocolatey
implementation and integrated release work remain open. No release qualification,
final artifact rebuild, source repin or public deployment was performed.

## R&D checkpoint: macOS package candidate inspection (2026-10-20)

The native macOS package command now admits the existing read-only candidate
preflight. Root retains both application leases and the public consumer inventory,
checks root-owned candidate bytes before and after observation, and executes the
candidate only after dropping to its registered ordinary UID. The private endpoint
checks the exact release/runtime, startup definitions and selected storage. It
does not prepare, stop, replace, migrate or restart an instance. Package archive
authentication remains the installation owner's responsibility; the digest-only
response is not a transferable update-readiness receipt.

macOS preflight resolves `Contents/Resources` before constructing its launch spec;
Linux retains its application-root layout. Both private entry paths reject root
and mismatched real/effective IDs. The native launcher fixes the read-only module,
operation and application argument, refusing another executable name or extra
arguments. The seven existing native candidate scenarios now also support the
opt-in macOS fixture: it substitutes only the invoking account's temporary home,
portable interpreter/release admission and, on Linux, loaded systemd readback.
Native UID drop, leases, private registrations and selected SQLite are real.

Focused local commands:

```sh
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tests.unit.app.desktop.test_app_update.DesktopAppUpdateTests.test_package_candidate_preflight_uses_platform_resources_and_retains_exact_inventory \
  tests.unit.release.web_shell_delivery.test_native_application_guard.NativeApplicationGuardClientTests.test_owner_inspection_uses_the_fixed_read_only_module_and_bundle \
  tests.unit.release.web_shell_delivery.test_native_application_guard.NativeApplicationGuardClientTests.test_consumer_inventory_refuses_user_owned_namespace_before_loading_python

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tests.unit.app.desktop.test_app_update \
  tests.unit.app.desktop.test_selection.DesktopSelectionTests.test_package_owner_uses_native_account_home_and_platform_registration_path \
  tests.architecture.application.test_desktop_service_boundary.DesktopServiceBoundaryTests.test_shared_application_reads_preserve_private_service_and_replacement_custody \
  tests.architecture.application.test_desktop_service_boundary.DesktopServiceBoundaryTests.test_normal_updates_retain_work_storage_and_package_ownership
```

These passed three checks in 2.210 seconds and 24 in 0.216 seconds respectively;
the new resource-path check appears in both groups. Actual native Linux candidate
and owner-transport tests ran in `branespace-retirement-test-git-rd:20261020`, with
no network, source mounted read-only at `/core`, UID 0 and a disposable
`/nonexistent` tmpfs owned by UID/GID 65534. The command prefix was:

```sh
docker run --rm --user 0 --name brane-candidate-preflight-20261020 --network none \
  --tmpfs /nonexistent:rw,exec,mode=700,uid=65534,gid=65534 \
  --mount type=bind,source=/Users/ivansivak/.codex/worktrees/unified-instance-storage/branespace,target=/core,readonly \
  -w /core branespace-retirement-test-git-rd:20261020 \
  /usr/bin/timeout --kill-after=5s 150s /usr/local/bin/python3.14 -I -B \
  -c 'import sys,unittest;sys.path.insert(0,"/core");unittest.main(module=None,argv=["unittest","-v","tests.system.package_lifecycle.test_candidate_preflight"])'
```

The first module run omitted `exec`: seven candidate checks passed, while twelve
transport setups exposed a fixture regression that assumed every Linux test UID
had an account entry. Preserving the deliberately absent numeric UID fixed that
fixture. Rerunning `PackageOwnerTransportTests` passed eleven checks and failed
the completion case: its private native helper could not execute on Docker's
default `noexec` tmpfs. A one-case diagnostic captured that `PermissionError` in
synthetic fixture state. Rerunning only
`PackageOwnerTransportTests.test_native_session_completes_selected_database_and_private_registration`
with `exec` and a 45-second bound passed in 7.344 seconds. All nineteen affected
native scenarios therefore have passing focused results; this was not a complete
integrated rehearsal or an exhaustive product run. The diagnostic script is
`/private/tmp/brane-candidate-debug-20261020.py`; its container was removed.

The real privileged macOS fixture remains pending an owner Terminal run:
`sudo -n true` still requires a password. Ordinary-account native compilation and
argument/refusal checks do not prove the root-to-user handoff on macOS. Package
update coordination and Homebrew integration remain unfinished. Inspection of
Homebrew `cdc1ca503231b9a96da64526774915d913c3ec9f` additionally confirms that
`uninstall_pkgutil` ignores upgrade context, so merely replacing a vendor script
with a `.pkg` does not resolve the earlier uninstall-before-install observation.
No deprecated flight adapter was adopted, release artifact rebuilt or source
coordinate repinned. Scoped Ruff, formatting, all six affected structural scopes
and diff checks passed. The disposable containers were confirmed absent afterward.

### R&D checkpoint — macOS package-owner update transport (2026-10-20)

The existing native package-owner protocol now compiles for macOS. Its root
parent exchanges public coordinates and closed protocol states with an ordinary
UID child, retains candidate leases, and refuses multithreaded coordination or
unowned child-exit handling. The fixed `BranespaceCLI` update/repair entry proves
that stdin/stdout are the same Unix stream endpoint and that its kernel-reported
root peer is its actual parent before loading Python. The Python entry separately
validates Darwin's versioned peer credentials and parent PID. Linux update and
retirement share that peer validator without enabling macOS retirement.

The ordinary participant resolves the bundle's `Contents/Resources`, retains
private registrations/runtime/storage custody, and uses the existing update and
repair journals. Package file completion is a root-owned `0444` public receipt;
ordinary accounts may observe exact completion but cannot mutate the root file
hold. The native guard rejects root-owned direct operations and ordinary-account
package mutations. Homebrew reinstall admits equal old/new package digests in
both the file guard and service-resume parser; direct exchange still requires
distinct bundles. This implements the already Accepted normal-update boundary,
not a new package-manager authority or an integrated Homebrew path.

The direct macOS service-resume scenario passed with real Core/Shell children,
the same supervisor PID, retained listeners/control socket, unchanged instance
identity and completed private registration. Release admission remains a fixture
substitution. Privileged macOS package handoff, repair, root receipt and service
manager integration remain unproved locally: `sudo -n true` requires the owner's
password. The portable root fixtures are prepared for an explicit Terminal run
using only disposable `/private/tmp` trees and the invoking account's UID. They
do not create accounts, alter `/Applications` or use the development instance.

Focused verification from this worktree (Python executable abbreviated as
`$PY`, meaning `/Users/ivansivak/dev/projects/branespace/.venv/bin/python`):

```sh
$PY -B -m unittest -v \
  tests.unit.app.desktop.test_app_update \
  tests.unit.app.desktop.test_bundles.LocalBundleTests.test_reinstall_intent_requires_the_platform_package_owner \
  tests.architecture.application.test_desktop_service_boundary.DesktopServiceBoundaryTests.test_shared_application_reads_preserve_private_service_and_replacement_custody \
  tests.architecture.application.test_desktop_service_boundary.DesktopServiceBoundaryTests.test_normal_updates_retain_work_storage_and_package_ownership
$PY -B -m unittest -v \
  tests.unit.app.desktop.test_bundles.PackageOwnerPeerTests \
  tests.unit.release.web_shell_delivery.test_native_application_guard.NativeApplicationGuardClientTests.test_owner_inspection_uses_the_fixed_read_only_module_and_bundle \
  tests.unit.release.web_shell_delivery.test_native_application_guard.NativeApplicationGuardTests.test_completed_receipt_does_not_admit_changed_intent_or_candidate
$PY -B -m unittest -v \
  tests.unit.release.web_shell_delivery.test_native_custody_restart.NativeServiceResumeTests.test_same_pid_resumes_real_core_shell_and_completes_exact_registration
```

These groups passed 26 checks in 0.218 seconds, five in 7.498 seconds and one in
8.546 seconds. An initial new resource-path test used the fixture's keyword-only
platform argument positionally; that fixture error was corrected and the exact
case plus its module passed. Native C compiled with `-Wall -Wextra -Werror`.

Using the preceding checkpoint's offline, read-only `/core` Docker mount and
executable UID-65534 `/nonexistent` tmpfs, the following Linux targets passed:

- `tests.system.package_lifecycle.test_candidate_preflight`: 19 checks in
  94.782 seconds under a 150-second timeout, image
  `branespace-retirement-test-git-rd:20261020`.
- `tests.system.package_lifecycle.test_package_guard`: seven then-existing checks
  in 1.340 seconds under a 90-second timeout in that same image.
- `tests.system.package_managers.test_dnf_installed.DnfInstalledTransactionTests.test_remove_retires_both_ordinary_accounts_and_preserves_their_data`
  and `tests.system.package_lifecycle.test_package_guard.NativeSharedPackageGuardTests.test_native_package_reinstall_can_replace_identical_release_bytes`:
  two checks in 18.367 seconds, image `branespace-fedora-lifecycle-rd:20261020`.
  This run additionally supplied an executable UID-10001 `/brane-second-user`
  tmpfs and `BRANESPACE_DISPOSABLE_PACKAGE_TEST=1`. It used Python's
  `subprocess.run(..., timeout=180)` supervisor after the image's GNU timeout
  invocation twice exited 125 without starting tests or producing diagnostics.
  No product change was made for that runner failure.

All 60 distinct focused checks passed. Scoped Ruff/format, diff and seven affected
directory-structure checks passed. No exhaustive product run, benchmark,
compatibility repin, release rebuild, qualification or public publication was
performed. The Homebrew lifecycle-hook problem, macOS shared-package retirement,
Windows execution/qualification and final integrated workflows remain open.

### R&D checkpoint — native macOS package transaction coordinator (2026-10-20)

The native macOS command now dispatches the existing all-account transaction,
repair and interrupted-file restoration entries before loading Python. The
coordinator must run as the private root-owned `BranespacePackageGuard` helper
outside both application trees. Root retains public consumer records, immutable
request coordinates and the replacement hold; each ordinary participant retains
its private registration and selected-database operations. This is the approved
normal-update protocol, not an integrated Homebrew installer.

The portable coordinator uses Darwin's native executable-path lookup and entropy
API. Its journal duplicates the inventory's retained, validated parent descriptor
rather than reopening a pathname with different ancestor rules. macOS publication
requests `F_FULLFSYNC` after the file and directory flushes. The local native
journal probe confirms publication and preservation of the prior state when a
subsequent write is refused; it does not simulate power loss. Linux retains its
existing entropy and flush behavior.

Work is isolated in `codex/macos-package-coordinator-rnd`; the previously supplied
owner sudo command still targets the unchanged `ef0d435bb` checkout. Four opt-in
Mac root scenarios are prepared in
`tests.system.package_lifecycle.test_package_update.MacPackageTransactionTests`:
completion, cancellation, a missing registered owner and explicit recovery of the
same interrupted update. They use temporary files and the invoking sudo UID;
they remain **unrun**. No native root handoff, Homebrew update or macOS package
retirement qualification is claimed.

Focused verification from this checkout, using `$PY` as defined above:

```sh
$PY -B -m unittest -v \
  tests.unit.app.desktop.test_bundles.PackageOwnerPeerTests \
  tests.architecture.application.test_desktop_service_boundary.DesktopServiceBoundaryTests.test_normal_updates_retain_work_storage_and_package_ownership
```

All six checks passed in 4.976 seconds. The native fixture builds the actual C
objects with `-Wall -Wextra -Werror` and links the Swift launcher. Initial C
compilation exposed the Linux-only entropy call; Darwin's declaration is supplied
by `sys/random.h`. No release artifact was built.

Five Linux regressions passed in 98.088 seconds in
`branespace-fedora-lifecycle-rd:20261020`. The runner used `--user 0 --network none`,
this checkout read-only at `/core`, executable temporary homes owned by UIDs 65534
and 10001, and a Python `subprocess.run(..., timeout=180)` supervisor. Its test
command was Python 3.14 `-I -B -c` with `/core` explicitly added to `sys.path` and
the following `unittest -v` targets:

- `tests.system.package_lifecycle.test_package_update.PackageTransactionTests.test_one_transaction_completes_two_ordinary_accounts`
- `tests.system.package_lifecycle.test_package_update.PackageTransactionTests.test_hold_observes_custody_during_partial_unpack_without_mutating_journals`
- `tests.system.package_lifecycle.test_package_update.PackageTransactionTests.test_one_unavailable_account_postpones_everyone_before_replacement`
- `tests.system.package_lifecycle.test_package_update.PackageTransactionTests.test_cancellation_closes_every_prepared_participant`
- `tests.system.package_lifecycle.test_transaction_repair.HeldPackageRepairTests.test_fresh_native_coordinator_reconciles_partial_private_publication`

An initial Linux image lacked the second fixture account and skipped both classes;
that run is not passing evidence. The completed two-account run's output was lost
across context recovery, so it was repeated only after confirming its process and
container were absent. The counts above are the observed replacement run, not an
inference about the lost result. Scoped Ruff, formatting, six structural scopes
and diff checks passed. Release qualification, exhaustive suites, source repins,
release rebuilds and public publication remain outside this R&D slice.

### R&D checkpoint — macOS package registration retirement (2026-10-20)

The native Mac CLI now exposes the existing ordinary-owner retirement protocol
with the same root-peer and parent-PID checks as update/repair. A private native
`BranespacePackageGuard` copy can coordinate all public owners without loading
Python as root. It prepares every owner before retiring any registration, and
returns only the retirement outcome. The caller must still take a fresh empty
inventory and exclusive file-removal guard before removing package files; the
new entry performs no file replacement or deletion.

The private coordinator now uses explicit service-manager retirement operations.
For launchd, preparation is read-only while the caller retains stopped-runtime
custody. After active work has settled, the adapter unloads its saved job and
observes its removal before deleting the plist. A dormant launchd job does not
mean its Core is still running. Systemd keeps its existing read-only stopped-state
checks and native disable/reload sequence. A changed definition or uncertain
settlement prevents registration deletion; physical files and the selected
database remain.

The real disposable macOS launchd check started an inert sleep process, proved
that preparation left it running, unloaded the job, removed only its saved
definition and retained a physical-file sentinel. A separate real Core/Shell
scenario settled the runtime through its existing native protocol, observed a
normal native-holder exit, removed the private registration and retained instance
identity/data. That second scenario substitutes the final launchd readback, while
release admission remains the existing fixture substitution; neither test is a
full root-to-user package installation rehearsal.

Focused verification, with `$PY` as defined above:

```sh
$PY -B -m unittest -v \
  tests.unit.app.desktop.test_management \
  tests.unit.app.desktop.test_bundles.PackageOwnerPeerTests.test_unprivileged_requests_cannot_load_package_update_python \
  tests.unit.app.desktop.test_bundles.PackageOwnerPeerTests.test_python_entry_independently_refuses_an_ordinary_socket_parent
$PY -B -m unittest -v \
  tests.unit.app.desktop.test_management.DesktopManagementTests.test_native_launchd_retirement_unloads_its_disposable_job \
  tests.unit.app.desktop.test_bundles.PackageOwnerPeerTests.test_unprivileged_requests_cannot_load_package_update_python \
  tests.unit.app.desktop.test_bundles.PackageOwnerPeerTests.test_python_entry_independently_refuses_an_ordinary_socket_parent
$PY -B -m unittest -v \
  tests.unit.app.desktop.test_bundles.PackageOwnerPeerTests \
  tests.unit.app.desktop.test_systemd.SystemdUserServiceTests.test_retirement_readiness_never_signals_active_or_foreign_services \
  tests.architecture.application.test_desktop_service_boundary.DesktopServiceBoundaryTests.test_normal_updates_retain_work_storage_and_package_ownership
BRANESPACE_DISPOSABLE_PACKAGE_TEST=1 $PY -B -m unittest -v \
  tests.unit.app.desktop.test_systemd.RunningRetirementTests.test_running_core_and_shell_retire_without_signal_or_data_removal
```

The first group passed 15 checks and exposed a fixture setup error before any
launchd job was created: the test tried to overwrite its initial saved selection.
The corrected three-case rerun passed in 6.341 seconds. The eight-case native,
service-manager and architecture group passed in 7.454 seconds. The running
Core/Shell scenario initially assumed the native holder had already been reaped
when it acknowledged handoff. Both native implementations send completion just
before exit. The corrected assertion checks actual stopped observations and
requires a normal exit without fixture signals; that one-case rerun passed in
11.543 seconds. No runtime timeout was increased or settlement barrier removed.

Four actual DNF removal regressions passed in 92.007 seconds using the previous
checkpoint's offline two-account container configuration, additionally setting
`BRANESPACE_DISPOSABLE_PACKAGE_TEST=1`. The exact targets under
`tests.system.package_managers.test_dnf_installed.DnfInstalledTransactionTests`
were `test_remove_retires_both_ordinary_accounts_and_preserves_their_data`,
`test_removal_prepares_every_owner_before_any_retirement`,
`test_uncertain_private_retirement_never_reaches_package_removal` and
`test_lost_retirement_reply_requires_a_new_explicit_removal_attempt`.

All 27 distinct focused checks have passing results. The four new opt-in root
Mac cases in `MacPackageRetirementTests` remain unrun, as do the earlier privileged
Mac transaction cases. Homebrew's lifecycle-hook integration and final Mac file
removal remain unfinished. The earlier owner sudo checkout is unchanged. Scoped
Ruff, formatting, structural and diff checks passed; no exhaustive suite, release
qualification, source repin, final artifact build or public deployment was run.

### R&D checkpoint — bounded Homebrew compatibility proposal (2026-10-20)

Current upstream Homebrew was inspected at
`41f40decfa0789cff312806606757300bb8bd1c3` in a separate disposable checkout.
The installed `/opt/homebrew` was not changed. Actual commands with inert vendor
scripts confirmed that an ordinary cask still invokes the old uninstall script
before the replacement installer. That ordering prevents the approved vendor
installer from checking and settling the old installation itself.

The retained experiment is
`tools/web_shell/homebrew/lifecycle-proposal.patch`. It adds only a proposed
boolean `run_on_upgrade:` option for `script:` and `early_script:`. Default
behavior remains unchanged; `false` skips that script during upgrade/reinstall,
without changing explicit removal, `must_succeed` or other uninstall directives.
The patch includes focused Ruby tests and a cookbook update. It is **not** an
adopted Branespace dependency, a modification of installed Homebrew, an upstream
submission or a supported distribution path. A public feature-request draft is
retained in `tools/web_shell/homebrew/upstream-request.md`; posting outside the
owner's private organization requires separate permission.

The current ordinary JSON-receipt path differs from the earlier deprecated Ruby
flight experiment. It preserves the vendor removal handler after a refused
uninstall even when individual-cask trust is removed. A tentative trust change
was therefore removed from the proposal. JSON rollback also retains the old
receipt without replaying the old installer. The earlier legacy-flight failure
observations remain historical evidence, not claims about this JSON path.

With the narrowed patch, the real Homebrew command rehearsal observed:

- a busy upgrade refused before changing the old application;
- idle upgrade and same-version reinstall preserved the old installation until
  the vendor installer ran;
- repeated refused removal, including `--force`, retained the vendor handler and
  left the application intact; the later explicit retry completed removal;
- an installer that changed its inert payload then reported an uncertain outcome
  retained the old receipt; subsequent upgrade/removal reached its pending guard
  and produced no further effects;
- after an explicit **simulated** owner repair, reinstall recorded the already
  current version without repeating the fixture replacement, and removal worked.

This is package-manager ordering and receipt evidence using synthetic files.
It does not exercise native Core settlement, selected-database maintenance,
root-to-user handoff or real recovery. Those implementations require their own
remaining integrated checks.

Focused commands, with `$PY` as above:

```sh
$PY -B -m tools.web_shell.homebrew.proposal \
  --workspace /private/tmp/branespace-homebrew-proposal-20261020-c \
  --homebrew-source /private/tmp/branespace-brew-baseline-20261020 \
  --patch tools/web_shell/homebrew/lifecycle-proposal.patch
$PY -B -m unittest -v tools.web_shell.homebrew.test_rehearse
```

The final rehearsal captured eight observations and removed its private manager
copy/cache after preserving logs and receipts. Its patch SHA-256 was
`2cb01ded5dc98a889dd32cfdaed2d59b952df061b65df8832b7f9d9ad6e1f1f0`.
An initial assertion expected the legacy Ruby rollback to rerun the old installer;
the actual JSON trace disproved that expectation. The revised assertions preserve
that difference rather than changing product behavior to match the old test.
The three process-supervision checks passed in 0.612 seconds with native process
controls available. An earlier sandboxed run timed out before its inert shell
printed readiness; no production timeout or guard was changed for that result.

In the disposable Homebrew development checkout, the exact new failing examples
were observed before the change. `./bin/brew lgtm` then passed global type checking,
style and the two affected RSpec files, including twelve new lifecycle-option
cases. The Homebrew documentation site's full build/link checks and online test
gate were not run; its separately installed Ruby/xz/Vale toolchain is absent.
This prototype is not an upstream-ready PR. Scoped Branespace Ruff, format,
structure and diff checks cover the added observer. No release qualification,
benchmark, repin, final artifact build or public publication was performed.
The retained patch is checked with `git apply --check --whitespace=error` against
the clean upstream checkout. The outer diff whitespace check excludes this one
patch artifact because unified diff uses a single space for blank context lines.

### R&D checkpoint — native macOS application removal (2026-10-20)

The native macOS launcher now implements the file-removal half of the approved
uninstall workflow. A private root-owned helper outside the application retains
its own recovery copy before invoking existing ordinary-account registration
retirement. It then freezes a fresh empty consumer inventory, records the exact
removal and acquires exclusive application-file custody. Only the admitted
`Branespace.app` or disposable `Branespace-rd.app` tree is removed. Physical files,
private homes and selected databases are not read or deleted by this native entry.

The read-only tree walk rejects foreign-owned, writable, special, hardlinked and
cross-device entries before invoking `/bin/rm` with a fixed argument vector. It
does not follow symlinks. Removal runs under a bounded child observation window;
failure leaves the durable hold for an explicit owner retry. The retained
`--branespace-finish-package-removal` entry only confirms absence and exact
completion: it cannot delete leftovers or settle another owner. Successful
application completion does not claim that Homebrew removed its own receipt.
The retained helper can read back the same completion after the app is gone.

Shared removal-record publication now precedes creation of a new pending hold.
The real DNF regression confirms that an unavailable/aliased recovery record
refuses before package removal or a new startup hold. Linux retains its additional
native package-database and hook-absence checks; the macOS vendor does not own
Homebrew's database transaction.

Review found and corrected two macOS-specific details: Darwin lacks the attempted
`closefrom` call, so the existing descriptor-table cleanup is used; a retained root
package helper beside an application must admit the standard root:admin
`/Applications` ancestor. That exception is limited to the root package helper.
The command also independently refuses an executing helper inside the application
being removed. A disposable APFS directory probe confirmed both `fsync` and
`F_FULLFSYNC` work on the tested host. This is implementation evidence, not a
power-loss or filesystem portability qualification.

Focused commands and outcomes (using this checkout and Python 3.14):

```sh
$PY -B -m unittest -v tests.unit.app.desktop.test_bundles.PackageOwnerPeerTests
$PY -B -m unittest -v \
  tests.unit.app.desktop.test_bundles.PackageOwnerPeerTests.test_native_removal_refuses_ordinary_authority_before_loading_python \
  tests.architecture.application.test_desktop_service_boundary.DesktopServiceBoundaryTests.test_shared_application_reads_preserve_private_service_and_replacement_custody \
  tests.architecture.application.test_desktop_service_boundary.DesktopServiceBoundaryTests.test_app_update_reregistration_retains_independent_storage_and_startup_authority
```

The seven native-entry/journal checks passed in 7.021 seconds. The second command
passed all three checks in 2.587 seconds, recompiling the final reviewed native
entry and checking the two affected architecture boundaries. The eight
`tests.system.package_managers.test_dnf_removal.DnfRemovalTests`
passed in 7.018 seconds inside the existing offline, root-only disposable
`branespace-fedora-lifecycle-rd:20261020` container, with this checkout mounted
read-only at `/core`. Its Python invocation was `python3.14 -I -B -c
"import sys,unittest;sys.path.insert(0,'/core');unittest.main(module=None,argv=['tests','-v','tests.system.package_managers.test_dnf_removal.DnfRemovalTests'])`.
The supervisor retained `/private/tmp/branespace-removal-linux-20261020.log` and
bounded the container at 180 seconds; the disposable container was removed.

Five opt-in `MacosApplicationRemovalTests` now cover real removal and preserved
data, invalid/in-bundle entry, refused tree entries and exact retry, partial
deletion/changed inventory, and a busy native image. **They have not run:**
`sudo -n true` still requires an administrator password. The earlier frozen sudo
rehearsal checkout is unchanged and does not contain these new tests. Positive
privileged macOS execution, all-owner integration, Homebrew lifecycle support and
the vendor installer remain outstanding. Compilation and ordinary-account
refusals do not establish those results. No release qualification, repin, benchmark,
final artifact build or public publication was performed.

### R&D checkpoint — macOS installer-side update connection (2026-10-20)

The existing APT/DNF `ManagerSession` now also builds natively for macOS. Its
Darwin path selects the Homebrew owner protocol, retains the installed bundle's
native CLI outside the app, uses close-on-exec Unix sockets with peer-departure
handling, and checks single-threaded root authority before filesystem work and
again immediately before coordinator creation. Native file timestamps and full
flushes use Darwin APIs. The standard root:admin `/Applications` ancestor is
admitted without relaxing application/control-file custody. The coordinator,
private UID participants and uncertain-outcome behavior are reused unchanged.
The vendor still owns candidate authentication and file replacement.

The initial Clang syntax check reproduced nine Linux-only compile errors. Two
real macOS checks now compile the client, refuse ordinary-account preparation and
pending inspection before effects, and confirm close-on-exec/broken-peer socket
behavior. The final focused command also passed the normal-update architecture
check:

```sh
$PY -B -m unittest -v \
  tests.unit.app.desktop.test_bundles.PackageOwnerPeerTests.test_installer_client_refuses_ordinary_authority_before_path_or_child_effects \
  tests.unit.app.desktop.test_bundles.PackageOwnerPeerTests.test_macos_installer_channel_closes_on_exec_and_handles_peer_departure \
  tests.architecture.application.test_desktop_service_boundary.DesktopServiceBoundaryTests.test_normal_updates_retain_work_storage_and_package_ownership
```

Both real DNF regressions passed in 59.896 seconds in the existing offline
`branespace-fedora-lifecycle-rd:20261020` image, with this checkout mounted
read-only and the same two disposable account homes used above. The exact targets
were `DnfInstalledTransactionTests.test_dnf_postpones_busy_owner_then_completes_both_accounts`
and `DnfInstalledTransactionTests.test_explicit_retry_restores_failed_rpm_and_completes_original_update`
under `tests.system.package_managers.test_dnf_installed`. A 240-second supervisor
retained `/private/tmp/branespace-manager-client-linux-20261020.log`; the disposable
container was removed and its absence checked. The later fork recheck is Darwin
only and does not change this tested Linux path.

The new opt-in
`MacPackageTransactionTests.test_native_installer_client_retains_connection_across_replacement`
uses this actual client and native coordinator, with the test driver standing in
for vendor file replacement. **It remains unrun** because privileged Mac access
is unavailable. The earlier frozen sudo checkout remains unchanged. This is not
working Homebrew distribution or an integrated vendor installer: authenticated
staging, actual vendor file replacement, privileged handoff and upstream lifecycle
support remain outstanding. Scoped structure, Ruff/format and diff checks pass;
no release qualification, repin, artifact rebuild or public publication ran.

### R&D checkpoint — macOS native package file replacement (2026-10-20)

The Homebrew-owner native entry now connects the retained `ManagerSession` to
macOS file replacement. An installer must first authenticate and retain its
root-owned candidate at `candidates/<update UUID>/application`. The entry verifies
the current application digest, refuses overlapping or cross-filesystem staging,
and prepares a separate `replacement.app` before coordinating any instance stop.
Native copying retains quarantine/extended attributes and contained symlinks;
its source and output are fingerprinted and flushed. It rejects writable,
privileged, ACL-bearing, hardlinked and unsupported entries, existing output,
and an environment that disables metadata copying. The original candidate stays
unchanged for the existing coordinator's entire transaction.

With every participant settled and the native file hold inspected, atomic
directory exchange retains the previous application at `replacement.app`.
Verified publication and private completion still use the existing transaction.
There is no remove/copy fallback or automatic reverse exchange. Explicit repair
reads the pending intent and both trees: an exact already-exchanged pair is
completed without exchanging again; an exact unswapped pair is exchanged under
the restored hold. Any other pair remains pending. Old and incomplete staging
outputs are retained; this entry does not implement their cleanup.

The ordinary-account checks exercised real copy/exchange, quarantine and extended
attributes, symlinks, changed-byte and ACL refusals, disjoint staging, immutable
copy destinations and root-entry rejection. The native CLI is compiled with its
C++ connection and file operations; the separate launcher test now reuses that
complete fixture instead of an obsolete three-object link. The focused command
passed **16 checks in 10.519 seconds**:

```sh
$PY -B -m unittest -v \
  tests.unit.app.desktop.test_bundles.PackageOwnerPeerTests \
  tests.architecture.application.test_desktop_service_boundary.DesktopServiceBoundaryTests.test_normal_updates_retain_work_storage_and_package_ownership
```

After source placement in the existing Homebrew directory, the real native copy
scenario and these two packaging/launch checks passed in **8.124 seconds**:

```sh
$PY -B -m unittest -v \
  tests.unit.release.web_shell_distribution.test_desktop_app.DesktopAppPackagingTests.test_complete_assembly_preserves_both_launchers_on_case_insensitive_volumes \
  tests.unit.release.web_shell_distribution.test_desktop_app.DesktopCommandLauncherTests.test_arguments_io_working_directory_and_exit_status_are_preserved \
  tests.unit.app.desktop.test_bundles.PackageOwnerPeerTests.test_native_package_copy_and_exchange_retain_candidate_previous_and_metadata
```

That invocation also collected **five skipped** `MacPackageTransactionTests`
scenarios: native replacement preserving private files, an unsettled owner,
repair on both sides of exchange, and refusal of changed retained bytes. These
are **unrun privileged integration checks**, not passing evidence.
`sudo -n true` still requires a password; the previously frozen sudo checkout is
unchanged. The current worktree contains the new scenarios. Review caught and
closed the pre-stop staging-overlap gap and verified Darwin's absent-ACL behavior.
Homebrew's upstream lifecycle support, authenticated vendor acquisition/initial
installation, privileged integration and the complete disposable workflow remain
outstanding. No qualification, repin, release artifact build or public publication
was performed.

### R&D checkpoint — native macOS staging authentication (2026-10-20)

`--branespace-macos-package-stage` now accepts an already captured, root-owned
application and explicit installation-owner pins. Before copying, it checks the
host architecture and legacy exact OS or approved numeric OS interval, the app's
Developer ID chain/team/identifier and sealed resources, exact release/build
labels and compatibility-record digest, and Gatekeeper's uncached notarization
verdict. It then copies into a new `candidates/<update UUID>/application` path,
verifies the retained copy again, and returns its native tree digest for the
existing update transaction. It does not execute candidate code, select storage,
stop instances, fetch/mount an image, or create an installation. The owning
installer must still authenticate the exact archive and capture its read-only
application input before invoking this entry. Homebrew integration is incomplete.

The native verifier uses only fixed macOS tools with closed arguments, a clean
environment and close-on-exec descriptors. It bounds output and waiting, rejects
unavailable host facts, and reaps its owned verifier after timeout. Typed property
list checks reject a string-valued approval and acceptance that does not name a
notarized Developer ID. Read-only host sysctl calls are denied by the Codex
workspace sandbox; checks passed with normal host-inspection access, without sudo
or weakened product admission. Exact focused verification: **25 checks passed in
21.149 seconds**:

```sh
$PY -B -m unittest -v \
  tests.unit.app.desktop.test_bundles.PackageAuthenticationTests \
  tests.unit.app.desktop.test_bundles.PackageOwnerPeerTests \
  tests.architecture.application.test_desktop_service_boundary.DesktopServiceBoundaryTests.test_normal_updates_retain_work_storage_and_package_ownership \
  tests.architecture.application.test_desktop_service_boundary.DesktopServiceBoundaryTests.test_application_acquisition_cannot_borrow_plugin_or_installation_authority \
  tests.unit.release.web_shell_distribution.test_desktop_app.DesktopAppPackagingTests.test_complete_assembly_preserves_both_launchers_on_case_insensitive_volumes \
  tests.unit.release.web_shell_distribution.test_desktop_app.DesktopCommandLauncherTests.test_arguments_io_working_directory_and_exit_status_are_preserved
```

A separate 11,933-byte, data-free native fixture was signed using the configured
Developer ID. It contains no Branespace runtime and cannot pass installed-release
admission. The exact pinned Developer ID check passed; the native verifier refused
it, and Gatekeeper returned false with `Unnotarized Developer ID`. This proves the
notarization refusal, **not successful notarized staging**. The older retained
`branespace-signing-20261014/payload/Branespace.app` currently fails code-signature
verification and was not reused as positive evidence.

The new fixture's source, pinned coordinates, archive hash, native verifier and
command output are retained at
`/private/tmp/branespace-native-auth-20261020-uk0y4fyh/`; its preparation script is
`/private/tmp/branespace-native-auth-fixture-20261020.py`. The submission attempt
ended before upload because `notarytool` reported no Keychain entry for
`branespace-notary`; no job ID was created. The owner was asked to restore that
profile without sharing its password. Do not describe this as a live Apple job
or resubmit an uncertain outcome. Notarized success, root staging and the earlier
privileged update/repair rehearsals remain unrun. No release qualification, repin,
Branespace release artifact rebuild, installation or public publication occurred.

The final challenge check added an explicitly inherited descriptor to
`PackageAuthenticationTests.test_native_verifier_clears_environment_and_rejects_failed_or_excessive_output`.
That exact target passed again in **4.349 seconds**, confirming the verifier child
cannot use the caller's unrelated descriptor while the caller retains it.
Both native launchers also linked successfully with the complete native object
set, including a separate `swiftc -O -framework AppKit -lc++` GUI build; neither
the GUI nor the signed fixture was executed.
Ruff/format, diff and scoped structure checks pass. The Homebrew source directory
contains 12 entries and the desktop unit-test directory remains at 15; no new
repository-wide layout exemption was introduced.


### R&D checkpoint — native macOS first-install publication (2026-10-20)

This implementation continues ADR-162's approved installation-owner boundary;
no new authority or release eligibility is introduced. The native installer
now accepts `--branespace-macos-package-install APP CANDIDATE SHA256` after its
separate authenticated staging step. It requires a retained root helper outside
the application trees, an absent application, a separate candidate on the same
filesystem, and no prior consumer, update or removal state. It copies and flushes
the complete candidate before creating and freezing the empty public inventory,
then uses Darwin's exclusive rename to publish the complete application. The
original candidate remains available. Publication never overwrites an existing
entry, including a concurrently created directory or dangling symlink.

This is first installation only. Interrupted publication is not rolled back or
silently retried. An absent app with retained package state requires inspection;
reinstallation after removal is not yet composed into this entry. The installer
still needs archive acquisition/capture and elevation integration. No instance,
selected database, startup entry or browser binding is created, and candidate
Python is not run under root. The root-entry tests use an inert native candidate
as an already-staged input; they do not stand in for notarized acquisition.

The first five focused native-file/ordinary-authority checks passed in 6.184
seconds; three privileged integration cases were discovered but skipped. The
final focused command was:

```sh
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tests.unit.app.desktop.test_bundles.PackageOwnerPeerTests \
  tests.architecture.application.test_desktop_service_boundary.DesktopServiceBoundaryTests.test_normal_updates_retain_work_storage_and_package_ownership \
  tests.architecture.application.test_desktop_service_boundary.DesktopServiceBoundaryTests.test_application_acquisition_cannot_borrow_plugin_or_installation_authority \
  tests.unit.release.web_shell_distribution.test_desktop_app.DesktopAppPackagingTests.test_complete_assembly_preserves_both_launchers_on_case_insensitive_volumes \
  tests.unit.release.web_shell_distribution.test_desktop_app.DesktopCommandLauncherTests.test_arguments_io_working_directory_and_exit_status_are_preserved \
  tests.system.package_lifecycle.test_initial_package.MacInitialPackageTests
```

Result: **23 passed, 3 skipped**, 16.251 seconds. Actual macOS native file calls
preserved quarantine metadata and source bytes; two concurrent publications
produced one winner without overwriting it or discarding the losing tree.
Existing-directory/file/dangling-link and changed-digest refusal checks passed.
The new three root-only cases remain unrun until an opt-in sudo rehearsal is
available. This is not privileged-installation, Gatekeeper-acceptance or working
Homebrew evidence. The older frozen sudo checkout is unchanged.

Ruff `check --no-cache` and `format --check --no-cache` passed for both changed
Python files. `git diff --check` passed. The skill's read-only structure checker
passed for `tools/web_shell/homebrew`, `tools/web_shell/distribution`,
`tests/unit/app/desktop` and `tests/system/package_lifecycle`. The substantive
challenge pass checked concurrent publication, pre-existing package state,
interrupted outcomes and private-data separation; it found no reason to weaken
the current exclusions. The sudo/Gatekeeper and installer-composition gaps stay
explicit. No real installation, dependency repin, release rebuild, public
publication or qualification was performed.


### R&D checkpoint — installed macOS window in shared Applications (2026-10-20)

Tracing the package installer exposed a native-window integration defect:
`DesktopApp` recognized only the current user's `~/Applications/Branespace.app`
as installed. A shared `/Applications/Branespace.app` would display the copy/
install window instead of the ordinary instance controls. The presentation now
recognizes both exact locations. Downloaded/mounted candidates, another user's
personal installation and lookalike names remain installer windows. This path
classification grants no authority; native entry, release verification and the
existing same-user instance/registration workflows still validate every action.
Personal installation and replacement continue to target the personal location;
the window does not overwrite or elevate into the package-owned application.

The challenge pass also reproduced Foundation URL equality returning false for
both intended locations when the current bundle URL carried a directory flag
and the comparison URL did not. The presentation compares normalized paths so
that representation detail cannot change the controls. Final regression cases
exercise actual compiled Swift with directory and non-directory URLs, multiple
OS-user home locations (including spaces and Unicode), downloaded candidates and
unrelated personal installs. The whole production AppKit window and its native
entries compile; no GUI, service, database or browser was launched by the tests.

```sh
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tests.unit.release.web_shell_distribution.test_desktop_app.DesktopWindowLocationTests \
  tests.architecture.application.test_desktop_service_boundary.DesktopServiceBoundaryTests.test_shared_application_reads_preserve_private_service_and_replacement_custody \
  tests.architecture.application.test_desktop_service_boundary.DesktopServiceBoundaryTests.test_normal_updates_retain_work_storage_and_package_ownership
```

Result: **5 passed**, 10.206 seconds. The initial location cases passed before
the directory-URL challenge; an intermediate generated-probe quoting mistake was
corrected before this final run. Ruff check/format, diff and scoped structure
checks passed. This is compiled presentation and boundary evidence, not a live
Homebrew installation or complete GUI onboarding rehearsal.

Read-only access checks still found the `branespace-notary` Keychain profile
missing and noninteractive sudo unavailable. Existing owner requests remain
pending; no notary submission or privileged install was retried. The installer
acquisition/capture bridge, Homebrew lifecycle integration and privileged
rehearsals remain open. No release qualification or publication occurred.


### R&D checkpoint — native macOS disk-image capture (2026-10-20)

The native installation owner now accepts
`--branespace-macos-package-image SOURCE DESTINATION TEAM SHA256 SIZE` for an
already downloaded local image. `DESTINATION` must be a new `release.dmg` under
a protected UUID coordinate. This fills the exact-image capture/authentication
part of the Homebrew handoff; downloading, mounting, elevation and the full
installer composition remain open. It does not create an instance, choose a
database, execute candidate code, stop a service or replace an application.

The caller's mutable file is never parsed as a disk image. Native code captures
its selected size and SHA-256 in 128 KiB chunks into an exclusively created file,
checks the source descriptor/path identity, flushes the file and parent, and
makes the completed capture read-only to its owner. It then verifies the pinned
Developer ID chain/team and `ai.branespace.desktop.diskimage` identifier,
requires Gatekeeper's typed notarized verdict with platform checks enabled, and
rechecks the captured bytes. The existing application-delivery bound remains
2 GiB. The byte loop has a cooperative 120-second budget; it does not promise to
interrupt an indefinitely blocked filesystem syscall. System verifier children
retain their existing bounded waits and owned-process cleanup.

A failed capture remains protected for inspection and cannot be silently reused
or overwritten. No source tree, caller metadata or private instance data is
copied beyond the explicitly selected image bytes. Output-parent validation is
shared with the existing native application-copy routine rather than giving the
image path different write/ACL admission rules. No new kernel API, datastore,
release manifest, signer or architecture decision is introduced.

Focused checks:

```sh
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tools.web_shell.homebrew.test_image_capture.ImageCaptureTests \
  tests.unit.app.desktop.test_bundles.PackageAuthenticationTests \
  tests.unit.app.desktop.test_bundles.PackageOwnerPeerTests \
  tests.unit.release.web_shell_distribution.test_desktop_app.DesktopWindowLocationTests \
  tests.architecture.application.test_desktop_service_boundary.DesktopServiceBoundaryTests.test_normal_updates_retain_work_storage_and_package_ownership \
  tests.architecture.application.test_desktop_service_boundary.DesktopServiceBoundaryTests.test_application_acquisition_cannot_borrow_plugin_or_installation_authority
```

Result: **39 passed**, 32.705 seconds, using normal macOS host inspection without
sudo. The new nine image cases exercise a 16 MiB plus 17 byte stream, exact hashes
and size, retained digest-failure output, two competing captures, refusal of
existing entries/links/special inputs/writable or ACL-bearing parents, changed
captured permissions/bytes and unsigned-image rejection. The complete native CLI
and AppKit window compile. Existing application-copy and authentication cases
passed after their shared helper changes.

A separate data-free image rehearsal is retained at
`/private/tmp/branespace-image-capture-20261020-m8cbm21n/`. The source was the
previously signed native dummy app (`0.0.0a0`, build 9999, no Branespace runtime or
private data). The 37,662-byte DMG was signed with the approved Developer ID.
The exact Developer ID image requirement returned **0**; native capture returned
**75** and Gatekeeper **3**, with typed verdict `false` and authority
`Unnotarized Developer ID`. Original/captured hashes match. `intent.json`,
`result.json`, source/probe hashes and protected per-step logs preserve this
ordinary-account refusal evidence. No app was executed, image mounted, or
notarization job submitted. This fixture is not an installable Branespace release
and must not be published; it can serve the next positive notarization check
once the existing Keychain-profile request is resolved.

The substantive challenge pass checked caller-file mutability, output overwrite
races, source type and ownership boundaries, post-verification bytes, failure
retention, and the separation between image authentication and application or
private-instance authority. The concurrent and signed-refusal scenarios passed;
positive notarization and privileged capture remain unproven. Ruff check/format,
diff and affected-directory structure checks passed. No release qualification,
dependency repin, Branespace release rebuild or public publication occurred.


### R&D checkpoint — native read-only image preparation (2026-10-20)

The retained native installer now exposes
`--branespace-macos-package-prepare-image IMAGE CANDIDATE TEAM VERSION BUILD ARCH MIN_OS MAX_OS COMPAT_SHA IMAGE_SHA IMAGE_SIZE`.
This connects the prior exact-image capture to application staging. It keeps the
existing root-only entry, protected UUID coordinates and explicit release pins;
no candidate code runs and no application, service or private instance is changed.

Before mounting, it repeats the exact image size/hash, Developer ID and Gatekeeper
checks. Native `hdiutil` mounts read-only at a newly created private directory,
with on-disk owners ignored, checksum verification required and Finder opening
disabled. The typed plist must identify exactly the selected mounted volume.
Native filesystem observations must independently confirm that mount point,
device, current-user ownership, read-only flag and ignored-ownership flag.
Application identity, release/runtime pins, signature, notarization and tree bytes
are checked before copying and again on the retained copy. A successful result
requires detachment to restore the original empty directory identity and mode.

There is no forced detach or automatic retry of an uncertain OS operation.
Unconfirmed attach/detach outcomes retain the coordinate for inspection. A later
validation/copy failure attempts one detach only while the exact mount is still
confirmed. Native command children retain bounded waits/output, a clean
environment and closed inherited descriptors. These are the existing approved
application-input and acquisition boundaries, not a new persistence or authority
choice.

The initial OS probe at
`/private/tmp/branespace-readonly-mount-20261020-dj74hs2k/` observed a read-only HFS+
fixture mount under the calling user, an actual write refused with `EROFS`, and
restoration of the original mount-point inode/device after detachment. The
installed macOS `hdiutil(1)` documentation supplied the supported mount options;
this is neither a claim of offline Gatekeeper acceptance nor privileged testing.

Focused checks:

```sh
BRANESPACE_TEST_MACOS_IMAGE=1 /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tools.web_shell.homebrew.test_image_capture.ImageCaptureTests

/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v \
  tests.unit.app.desktop.test_bundles.PackageAuthenticationTests \
  tests.unit.app.desktop.test_bundles.PackageOwnerPeerTests.test_native_package_replacement_entries_refuse_ordinary_authority \
  tests.unit.release.web_shell_distribution.test_desktop_app.DesktopWindowLocationTests \
  tests.architecture.application.test_desktop_service_boundary.DesktopServiceBoundaryTests.test_normal_updates_retain_work_storage_and_package_ownership \
  tests.architecture.application.test_desktop_service_boundary.DesktopServiceBoundaryTests.test_application_acquisition_cannot_borrow_plugin_or_installation_authority
```

Results: **13 passed in 26.604 seconds** and **12 passed in 21.166 seconds**.
The opt-in data-only mounts exercise read-only enforcement, exact copying,
confirmed detachment after success and refused copying, existing-directory
preservation and failed-attach retention. Typed-result challenges cover other or
multiple mount points, malformed types, missing devices, excessive entities and
invalid/device-path strings. Unauthenticated public preparation creates neither
a mount nor a candidate. The actual native CLI/window compile and existing
application-authentication and architecture checks pass.

The owner restored the `branespace-notary` Keychain profile during this check.
Apple accepted the previously signed data-free DMG as submission
`a68cd54e-4a49-4db3-b5c6-527fe1c26d2c`. The protected submission intent, response and
accepted outcome remain under
`/private/tmp/branespace-image-capture-20261020-m8cbm21n/notarization-20261020/`.
No credentials were copied into source or evidence, and no submission was repeated.

The complete ordinary-account native image/candidate rehearsal is retained at
`/private/tmp/branespace-notarized-mount-20261020-r6xklfcf/`. Stapling and ticket
validation passed. Actual native capture and preparation returned **0** for the
accepted fixture, verified the copied app signature, and confirmed detachment.
An existing candidate was refused (**75**). A deliberately wrong compatibility
pin was refused (**75**) after image authentication, leaving no candidate and a
confirmed detached mount. The fixture contains only a native no-op executable
and synthetic metadata; it was never executed, installed or published and is
not an installable Branespace release. Intent, source/probe hashes, per-step
outputs and results distinguish it from canonical release evidence.

The substantive challenge pass covered mutable image paths, typed mount-result
validation, ownership/mount flags, output overwrite, cleanup after copy or app
validation failure, and uncertain attach/detach retention. Ruff check/format,
diff and affected-directory structure checks passed. Privileged preparation and
the complete acquisition/elevation/Homebrew workflow remain open. No release
qualification, dependency repin or Branespace release rebuild occurred.


### R&D checkpoint — privileged macOS install/update rehearsal (2026-10-20)

The owner ran the disposable administrator workflow against fixed source. The
first run at `945850939461b8c3dcea160266f8e59ccf121357` passed three initial-install
checks and the unsettled-owner refusal, but nine update/repair checks failed
before inspection completed. No application replacement occurred in those
failures. An inspection-only native/Python diagnostic preserved closed failure
sites at `/private/tmp/brane-macos-handoff-diagnostic-r2lm8dnk/result.json`.
The owner handoff succeeded; the ordinary participant then rejected its app
because `shared_fingerprint` still admitted Linux only. A separate fixture
assertion also rejected correctly nested vendor candidates.

The package fingerprint reader now admits both already-approved POSIX package
platforms, retaining root ownership, protected paths, bounded regular files and
contained links. The test-only account-home substitution remains confined to
its disposable tree while allowing the vendor's nested candidate directory.
A focused regression failed on Darwin before the correction and passes after it.
An ordinary-account read of the diagnostic's real root-owned native source tree
also matches the native C fingerprint exactly.

The root-only `--branespace-macos-package-apply APP CANDIDATE SHA` entry now selects
first installation only after `lstat` establishes absence, or captures the old
tree digest and enters the existing all-owner update transaction. Existing
non-directory entries, including dangling links, are preserved and refused.
It does not repair a pending update automatically or add acquisition authority.

Administrator command, run by the owner in the separate fixed R&D checkout:

```sh
cd /Users/ivansivak/.codex/worktrees/macos-package-root-check-fixed/branespace
sudo env BRANESPACE_TEST_MACOS_PACKAGE=1 /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v tests.system.package_lifecycle.test_initial_package.MacInitialPackageTests tests.system.package_lifecycle.test_package_update.MacPackageTransactionTests
```

Result: **15 passed in 107.114 seconds**. The checkout is the earlier commit plus
patch SHA-256 `23371f741b195ad94a9031ab4442132523d763c731459cb7185c2c4738d00a83`;
subsequent editable-checkout changes to that patch are unit-test formatting only.
The cases cover first publication, changed input and existing-state refusal,
automatic initial/update selection, owner coordination and selected-storage
admission, cancellation, missing/unsettled-owner refusal, retained installer
connection, and exact repair before/after exchange. They preserve private
physical-file bytes and ownership. Portable release/readiness and OS-service
observations remain synthetic fixture inputs; native root-to-user handoff,
application custody, file exchange and same-user selected SQLite state are real.

Additional focused checks:

```sh
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v tests.unit.app.desktop.test_bundles.LocalBundleTests tests.unit.app.desktop.test_app_update.DesktopAppUpdateTests.test_package_update_session_uses_the_platform_resources tests.unit.app.desktop.test_app_update.DesktopAppUpdateTests.test_darwin_owner_peer_requires_exact_kernel_credentials_and_parent
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v tests.architecture.application.test_desktop_service_boundary.DesktopServiceBoundaryTests.test_normal_updates_retain_work_storage_and_package_ownership tests.architecture.application.test_desktop_service_boundary.DesktopServiceBoundaryTests.test_application_acquisition_cannot_borrow_plugin_or_installation_authority
```

Results: **9 passed, 1 Linux-only case skipped**, and **2 passed**. The native
ordinary-authority refusal (including the new entry) passed separately. Ruff,
diff and the five affected directories' structural checks passed. Review covered
platform admission, unchanged ownership fences, fixture isolation, and preserving
uncertain/pending state during automatic initial/update selection.

This closes the disposable privileged file-transaction gap. Authenticated
acquisition/elevation integration, actual Homebrew lifecycle support and complete
installed-product rehearsals remain open. No qualification, public publication,
dependency repin or release rebuild was performed.


### R&D checkpoint — authenticated macOS package bootstrap (2026-10-20)

The package bootstrap now renders the existing exact-release download verifier
with a separately pinned native CLI digest and size. The ordinary account checks
the DMG, sealed app, release coordinates and retained helper before elevation.
The trusted bootstrap text starts a clean root environment, captures the complete
app in a private directory, repeats Developer ID, coordinate and typed Gatekeeper
checks, and verifies the exact helper before dispatching native image capture,
preparation and initial/update selection. It does not execute a script supplied
by the DMG. The interactive personal installer remains the renderer's default;
this vendor bootstrap is not yet a published or complete Homebrew integration.

A bare copied CLI is not an app target for Gatekeeper. The first disposable
fixture established that distinction; the implementation assesses the complete
sealed app and separately verifies the copied helper's signature and pinned bytes.
The first privileged bootstrap then refused before application publication:
`/private/tmp/brane-bootstrap-root-check-1wygurur/result.json`. Its confirmed mount
was read-only and owned by root, but the mounted files retained recorded UID 501.
Darwin's documented root view through `-owners off` exposed an incorrect UID
assumption that ordinary-account mount tests could not detect.

Mount custody now checks the kernel's mount owner, exact device/path and read-only
flags. Only the authenticated-image path may capture files with other recorded
owners: it checks entry types, modes, ACLs, counts and byte limits, copies beneath
a fresh private 0700 directory, adopts the installation owner's UID/GID without
following links, and applies the unchanged native fingerprint/ownership checks
before exposing the candidate. Full app authentication follows that data-only
capture. General tree inspection, installed-app ownership and update authority
remain unchanged. Mutable local trees cannot enter this capture path. The minimum
OS label is also required consistently in both script modes and the native check.

Focused commands in the editable R&D checkout:

```sh
env BRANESPACE_TEST_MACOS_IMAGE=1 /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v tools.web_shell.homebrew.test_image_capture
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v tools.web_shell.homebrew.test_bootstrap
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v tests.unit.release.web_shell_delivery.test_macos_delivery.MacOSInstallerTests
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest -v tests.architecture.application.test_desktop_service_boundary.DesktopServiceBoundaryTests.test_normal_updates_retain_work_storage_and_package_ownership tests.architecture.application.test_desktop_service_boundary.DesktopServiceBoundaryTests.test_application_acquisition_cannot_borrow_plugin_or_installation_authority
```

Results: **14 passed in 16.763 seconds**, **9 passed in 18.101 seconds**,
**13 passed in 30.359 seconds**, and **2 passed**. Bootstrap tests substitute
Apple commands, sudo and the native effect entry only in generated test copies;
they challenge helper changes before/after elevation, missing metadata, failed
signature/notary checks, malformed typed verdicts, retained preparation failure
and no retry after an uncertain apply. The opt-in native tests use real disposable
read-only mounts and verify copying, refusal and detachment.

Apple accepted corrected data-free fixture submission
`ecb808c9-8e03-477a-8e48-34af4e936c3b`. Its workspace is
`/private/tmp/brane-package-bootstrap-fixed-20261020-r9iephqo/`, with source intent,
submission response, signature/ticket results and ordinary bootstrap/native
preparation outputs. Actual ordinary-account verification, native image capture,
app preparation and confirmed detachment all passed. The fixture contains a no-op
window executable, the real native package helper and synthetic compatibility
metadata; it is not a Branespace release or a runtime qualification input.

The owner then ran the frozen root payload through this disposable driver:

```sh
sudo /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B /private/tmp/branespace-bootstrap-root-check-fixed.py
```

Result at `/private/tmp/brane-bootstrap-root-fixed-evlvps6c/result.json`:
**exit 0**, installed message, exact installed helper digest, root-owned app and
empty consumer inventory all passed. Subsequent inspection confirmed all eleven
app entries belong to root and the candidate image is detached. Only the test
copy of the payload rewrites `/Applications` to a fresh temporary directory; the
real application directory, instance homes and startup registrations were not
changed. The earlier failed test's exact read-only mount was detached separately;
its files and diagnostics remain. Root payload SHA-256:
`8899d3ddd44585564023f04d4d1163c7d26afab4b5a551ab496ab1f3c25ea46a`.
Helper SHA-256:
`021b4788a86d1002a0d8be10fde33775b0477e0c72ef5d5069a8962fd90d9e48`.

This closes the disposable authenticated bootstrap-to-native-installation gap.
The substantive review covered elevated trust inputs, private capture before
ownership adoption, immutable read-only source custody, refusal of local mutable
sources, metadata agreement, no overwrite and uncertain-outcome retention. Ruff,
diff and affected-directory structure checks passed. Actual Homebrew lifecycle
support, complete installed-product rehearsals, Windows/Chocolatey closeout and
release qualification remain separate. No public publication, dependency repin,
compatibility-lock regeneration or final release build occurred.

### Owner's completion and launch sequence — 2026-10-20

The owner confirmed the following order. This is execution planning, not new
architecture authority or permission to publish now.

1. Finish the current installation/lifecycle goal in private repositories and
   staging. Homebrew, Chocolatey, APT and DNF must have working install and update
   paths. Updates and the CI/CD path must support frequent fixes without manual
   reconstruction of packages. Completion requires disposable end-to-end checks,
   including busy-work postponement, restart and interrupted-update recovery;
   source implementation alone is insufficient. Separate routine feedback from
   the required release gates, reuse verified outputs, and keep signing and
   publication credentials out of ordinary configuration and logs. Any final
   release qualification still follows AGENTS.md's explicit scope/duration gate.
2. The owner will test a completely fresh instance after the database changes.
   Do not spend effort preserving the old development environment or measuring
   its database performance on the owner's behalf.
3. Update documentation and READMEs across `branespace`, `branespace_plugins`
   and `branespace_web` after that testing. Use accurate, plain prose, easy Get
   Started instructions and cross-links, especially from the main Core README.
4. In the later launch stage, prepare production Workers for `branespace.ai`,
   `registry.branespace.ai`, `docs.branespace.ai` and `id.branespace.ai`; make the
   three repositories public; and publish the four package-manager channels.
   Reconcile and verify any final CI/CD changes at that point. This stage is
   deferred, not authorized for immediate execution by the current checkpoint.

The owner wants stages 2–4 in a new Codex chat. At the end of stage 1, provide
comprehensive copy/paste handoff instructions with exact repository branches and
commits, environment and staging coordinates, implemented and verified scope,
remaining gates, credential references (never values), clean-instance setup,
known limitations, test evidence and the ordered launch/rollback procedure.
Do not create that new chat or claim stage 1 complete prematurely.

The Homebrew compatibility request remains private at the owner's direction.
The tested upstream prototype is not an adopted dependency and cannot establish
Homebrew readiness. A supported, verified lifecycle integration remains a stage-1
blocker. The current Core CI definition supplies broad regression checks but not
a finished release-delivery workflow; fast feedback and staged release automation
remain explicit work items, not completed capabilities.

A read-only GitHub check on this date confirmed that Actions is disabled for
`branespaceai/branespace` (`actions/permissions`: `enabled: false`) and its run
list is empty. The existing workflow has Shell and macOS regression jobs, with
no completed release-delivery pipeline. Enabling and exercising the prepared
workflows remains necessary; the presence of YAML is not execution evidence.
No Actions settings were changed by this inspection.

### Windows short-home update recovery checkpoint — 2026-10-20

R&D scope: exercise selected SQLite update admission through a real Windows
short-path alias under the non-administrator `CodexBuddy` account on Windows
Server 2025, using CPython 3.14.8 x64. This extends the earlier inspection test;
it does not change runtime behavior or database-provider selection.

The disposable copy at
`C:\Users\CodexBuddy\branespace-rnd\update-native-20261020\source` retains the
earlier native fixture and replaces three relevant runtime files with this
checkout's exact bytes: `app/runtime/custody/storage.py`,
`bootstrap/storage/maintenance.py`, and `bootstrap/storage/runtime.py`, all under
`branespace/`, plus the expanded test module. The adjacent
`selected-source-digests.json` records those transferred inputs;
`attempt2-source-correction.json` records the later test-only assertion change.
This is a focused native probe over that fixture, not a complete current-source
installation or qualification result.

The initial native command was:

```powershell
& $testPython -B -m unittest -v tests.integration.substrate.restore.windows.test_update_inspection
```

It ran three cases in **169.680 seconds**. Inspection and unknown-outcome/released-
custody refusal passed. The committed-admission case completed recovery without
replaying database admission, but its final assertion incorrectly expected the
completed maintenance intent to be deleted. The implementation retains that
intent with the now-current binding; the test was corrected to require that exact
settled record. No runtime correction was necessary. The focused rerun was:

```powershell
& $testPython -B -m unittest -v tests.integration.substrate.restore.windows.test_update_inspection.WindowsUpdateInspectionTests.test_short_home_committed_admission_is_published_without_database_replay
```

Result: **1 passed in 65.641 seconds**, including fresh CLI initialization after
recovery. Thus all three scenarios have passed across the initial run and the
corrected rerun. `attempt1.stdout`/`.stderr` preserve the initial failure;
`attempt2.stdout`/`.stderr` preserve the passing rerun. The final test-file SHA-256
is `aa40546fdda7c393073cfbc8ff817a5b4e55167a50b55648b7adf154d960d24e`.
The tests verify unchanged database bytes for inspection and refusal, stable
committed bytes across publication recovery, exact selected binding, and rejection
of released maintenance custody before provider resolution.

Corresponding local regressions also passed (**2 in 15.020 seconds**):

```sh
python -B -m unittest -v tests.integration.substrate.restore.sqlite.test_registration_update.SelectedDatabasePublicationRepairTests.test_exact_canonical_admission_finishes_without_database_maintenance tests.integration.substrate.restore.sqlite.test_registration_update.SelectedDatabasePublicationRepairTests.test_unknown_outcome_does_not_infer_an_uncommitted_admission
```

Ruff check/format, affected-directory structure checks and `git diff --check`
passed. Review covered fault injection after actual database admission, the
retained exact intent, no database replay, fail-closed unknown outcomes, real
native alias identity and disposable fixture cleanup. Other database adapters,
complete installed Windows/Chocolatey updates, reboot/startup behavior and release
qualification were not exercised by this checkpoint. No release artifacts,
compatibility lock, dependent-repository pins or public publication changed.


### Private CI bring-up and test discovery — 2026-10-20

R&D scope: activate bounded feedback on the private Core branch, repair test
collection left behind by prior refactors, and inspect actual CI failures. This
is neither release qualification nor a finished release-delivery pipeline.

Core Actions is now enabled. Readback confirmed selected actions only, full-SHA
pinning, the three exact checkout/setup-node/setup-python revisions used by the
workflow, read-only default workflow permissions, and no approving PR reviews.
No production deployment, signing credential, public publication, dependent pin
or compatibility lock was changed. The broad macOS regression/artifact job now
requires an explicit dispatch with `extended_regression=true`; push/PR checks do
not run it. The current workflow is on `codex/macos-package-coordinator-rnd`, not
merged into the default branch.

The first hosted run, [39419327815](https://github.com/branespaceai/branespace/actions/runs/39419327815),
used commit `03887a364e378e42678c22e02acdb71b1021c217`. Lint, formatting, guard
unit tests and Shell typechecking passed. The repository guard reported eight
existing structure violations. Shell interaction tests completed in 443.40
seconds: **4,039 passed, 23 failed, one skipped**. The broad macOS job was skipped.
The failure log is retained locally at
`/private/tmp/branespace-ci-39419327815-failures.log`. The Shell job has subsequently
been split into four complete Vitest shards, each bounded at ten minutes, with
fail-fast disabled so all failures remain visible. Hosted execution of those
shards is recorded separately below when complete.

The ordinary test manifest now discovers **21,930 unique tests in 1,784 modules**,
including 125 previously missing module assignments. Existing categories and the
single live-test override were preserved. Six import/ownership errors were
corrected: Memory fixtures now use the selected corpus and current binding;
reused test classes are accessed through module namespaces to avoid duplicate
unittest discovery; the obsolete MySQL JSON archive-codec test now checks the
binary fingerprint used by native recovery. No retired private database or
archive compatibility API was restored.

Focused checks:

- `python -B tools/repository/test_tiers.py validate`: passed. This collects and
  validates IDs; it does not execute all 21,930 tests.
- Thirteen focused Memory, binary-fingerprint and public SQLite backup/restore
  scenarios passed across the initial run and one corrected fixture rerun. The
  initial run passed twelve and exposed the retired generic Memory fixture;
  its corrected exact case passed in 1.371 seconds.
- `npm run test:interaction -- --maxWorkers=2 src/bootstrap/trustedShellBootstrap.test.ts src/bridge/authority/trustedShellSession.test.ts src/host/app/ShellRoot.routing.test.ts`:
  **85 passed**. Exact surface lists include the already implemented fixed
  Registry/restart operations. Recovery tests cover the existing 75-second
  window and require explicit restart confirmation while ordinary commands stay
  unavailable.
- `npm run test:interaction -- --maxWorkers=2 src/styles/foundation/theme-contract.test.ts src/bridge/connections/staticMcpRecipientClient.test.ts`:
  **14 passed**. Kobalte's pinned runtime owns its popper-height CSS property;
  Vitest is allowed only in UIKit test modules. The MCP test verifies the extra
  public status probe carries no bearer and no uncertain command is retried.
- Shell typechecking, focused Ruff checks and `git diff --check`: passed.

The first formatting commit preserved every affected production Python AST; its
moved HTTP authorization class was also AST-identical. The associated focused
HTTP/guard run passed 42 tests. Review of this checkpoint retained exact command
allowlists, the uncertainty boundary, and all test categories. Native Oracle,
PostgreSQL, MySQL and SQL Server recovery were not rerun for the test-import
corrections. Full Python regression and artifact construction were not run.

Remaining source-policy failures are the kernel services, Shell bridge/contracts,
Agentic artifacts/semantic directory limits and three oversized test files.
Twelve other Shell assertion failures reproduce locally in contextual reader,
conversation restore/synchronization, and spatial tests. Three additional hosted
failures (two timeouts and one focus assertion) did not reproduce in the focused local run; they remain
unresolved until the hosted sharded run is inspected. No limits or assertions
were waived. Homebrew lifecycle integration, the complete Windows/Chocolatey
workflow, full disposable installation/update rehearsals and release-delivery
CI remain open stage-1 work.


### Sharded CI findings and Shell remount correction — 2026-10-20

The second private run,
[39422069430](https://github.com/branespaceai/branespace/actions/runs/39422069430),
used `d417b5e16f7b26b836e2644130af7fc165279ed0`. All four Shell shards completed;
the test steps took 107.25–125.45 seconds. Their combined result was **4,047
passed, 15 failed, one skipped**. Typechecking, Python lint/format and guard unit
tests passed. The source guard still reported the same eight structure errors;
the broad macOS job remained skipped. Logs are retained at
`/private/tmp/branespace-ci-39422069430-failures.log`.

Focused investigation found a real conversation-restoration defect: Kobalte
emitted a fallback tab selection during disposal before the owning workspace's
cleanup ran. That callback rewrote the conversation URL to another tab. Tab
selection now settles in a microtask owned by the surviving tab list, rejects
superseded requests, and preserves an intervening owner selection. Disposed
navigation owners also reject activation. The remount regression now asserts
URL preservation during disposal, the restored selected tab, conversation text,
and no creation, archival or cancellation of a conversation.

Other corrections bring fixtures through their current interfaces. Conversation
refresh tests use view deactivation/reactivation. The pending function-tool
receipt fixture models the bridge's existing refusal to borrow queue custody
before its exact receipt is adopted. Reader-layout fixtures now publish their
status before layout, as the real presentation owner does. Spatial assertions
cover the particle toggle, pending tooltip and quiet details dialog. No product
request deadline, approval rule or uncertain-effect retry behavior changed.

The two large DOM boundary fixtures completed in 9.216 and 5.393 seconds on the
hosted runner, exceeding Vitest's five-second limit. Only those two fixtures now
have a 15-second test budget. The profile focus test waits for the closing menu's
focus scope to leave before testing the dialog trap. Hosted confirmation remains
necessary; passing locally does not settle the three hosted-only failures.

The editor's standalone selection tests moved to its existing selection module;
activated connection-catalog tests moved alongside plugin settings tests. Two
OAuth contract cases moved out of the oversized agent-tools ADR test, with
identical method ASTs and the same architecture tier. This resolves the three
oversized test files without deleting assertions or changing limits.

Focused validation at this checkpoint:

- Conversation submission/receipt files: **22 passed**.
- Contextual reader, record filtering and spatial navigation: **25 passed**.
- History, navigation and exact-message navigation: **27 passed**.
- Normal workspace composition, keyboard tabs and local tab scrolling: **26
  passed**, yielding one microtask between synthetic user events to match the
  new render boundary. All selection, scroll and close-handoff assertions remain.
- Artifact composition, profile editor/wizard and history/navigation: **80 passed**.
- Relocated editor and selection files: **52 passed**.
- Plugin runtime inventory and settings files: **72 passed**.
- Shell typechecking and `git diff --check`: passed.
- Ordinary test inventory validation: **21,930 tests in 1,785 modules**, with
  unchanged category counts after the two OAuth test relocations.
- The two Python ADR modules ran **35 tests**. Their relocated cases pass; one
  existing case reports two failures because ADR-159/160 have grown to 454/307
  lines against its 450/300 limits. No limit was relaxed. This remains open.

These are overlapping focused runs, not an aggregate test count or release
qualification. The five directory-size violations and the previously listed
package-manager, integrated rehearsal and release-delivery work remain open.

### Cohesive source layout and bounded CI corrections — 2026-10-20

R&D scope: close the remaining default-CI source-layout violations and the last
hosted Shell failure. Run `39425788421` at `1e003332af1ad2c61fa1745d1c07d70b0bfa336c`
completed with **4,061 Shell tests passed, one failed and one skipped**. Three
shards passed; the fourth retained only the profile-dialog focus assertion.
Source policy still rejected the five oversized directories; the explicitly
opt-in broad macOS job was skipped. This was ordinary private CI, not release
qualification or publication.

The closing Kobalte menu leaves its focus scope on the next zero-delay timer
task, after its DOM and expanded flag disappear. The test now yields that task
before focusing the dialog and attempting focus outside it. The immediate
containment assertion remains. This changes no runtime timeout or dialog code.

Existing services and Shell modules now have cohesive subdirectories: canonical
events/settings under kernel services' `substrate`, authority/permissions under
Shell `governance`, and artifact/semantic code under composition, projection,
media and presentation owners. All 65 moves stay within their existing layers.
A mechanical comparison of the 152 affected files against HEAD confirmed only
path rebasing (Python AST comparison after import normalization; exact text for
Shell files). No old Python service imports remain in the official plugins/web
checkouts. No compatibility aliases, runtime dependencies or contracts were added.

Focused checks exposed stale architecture assertions for the existing Kobalte
dependency, credential rendering moved into `ModuleSettingsDialog`, ADR-175's
separate setup transport, and ADR-159/171's exact mutation clients. Those checks
now name their actual owners. Exact explanatory text and the relevance action's
danger style are distinguished from generic permission controls. Mutation tests
still reject altered grant promises, generic grant calls and forbidden routes.
The instruction-selection test now reads its existing level-two companion
heading; the SDK test reads the current amendment table. Neither companion changed.

ADR-159/160 prose was shortened without changing accepted decisions, reciprocal
metadata or companion bytes. Their existing limits remain; the documents are now
449/298 lines. This is editorial maintenance, not an architecture amendment.

Validation (overlapping focused runs; do not sum these counts):

- `python -B tools/repository/architecture_guard.py --check`: passed, 7,333 source
  files and 1,347 Git-owned directories; 477 existing size warnings remain.
- Import/core boundary module: **44 passed** after allowing its disposable files.
  The first sandboxed attempt could not create eight temporary repository fixtures.
- Events/settings plus five Shell boundary modules and the two accepted-tools
  ADR modules: **109 tests**, initially one stale idempotency-client inventory
  failure. That assertion is corrected; the final invocation/model-input ADR
  rerun passed **22 tests**. The three acquisition ADR cases also passed.
- Relocated artifact/semantic/governance modules and profile wizard: **263 passed**.
- Existing storage-setup, routing and declared-module clients: **75 passed**.
  Computer-artifact approval client: **23 passed** in its exact test file.
- Shell typecheck, Ruff check/format (5,983 Python files) and `git diff --check`:
  passed. Ordinary test inventory remains **21,930 tests in 1,785 modules** with
  unchanged IDs and lane hashes; no manifest rewrite was needed.

Hosted confirmation of these changes is still pending at this checkpoint.
Homebrew's supported lifecycle integration, full Windows/Chocolatey installation
and update rehearsal, cross-platform integrated lifecycle checks and release
signing/delivery automation remain open. Nothing here qualifies a release,
repins another repository or publishes a production endpoint.
