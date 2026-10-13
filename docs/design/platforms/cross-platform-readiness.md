# Cross-platform readiness — 2026-09-30

Status: R&D findings and implementation plan, not architecture authority or
release qualification. Core, Web Shell, the local plugin repositories and
Registry development tooling were inspected. Focused native Linux tests ran in
an isolated LinuxKit/aarch64 container; Windows and Linux desktop workflows were
not tested. Existing unrelated working-tree changes were preserved.

## Initial bounded pass completed

- Onboarding selects the computer foundation from the **Core host**:
  `darwin` → `local_macos`, `win32` → `local_windows`, `linux` → `local_linux`,
  under `ai.branespace.provider.computer`. Browser OS is not an input.
- Planning, readiness, runtime admission and managed-profile reconciliation use
  that selection. An absent selected plugin blocks setup; another OS's plugin
  cannot substitute. Unknown platforms are explicitly unsupported. Saved
  selections and historical macOS profile identities are not retargeted.
- Shared channel setup uses “host computer”; actual provider-specific platform
  facts remain visible. This wording does not confer native readiness.
- CLI metadata no longer imports `fcntl` or requires `WNOHANG` on every host.
  Unsupported locking and child custody still reject before effects.
- Optional plugin description loading omits unavailable prose when secure
  filesystem primitives are missing, rather than crashing catalog inspection.
- Registry development tooling selects `.venv/Scripts/python.exe` on Windows
  and `.venv/bin/python` on POSIX; explicit `--python` still takes precedence.
- The initial computer-provider README correction removed unproved platform claims.

The closed host mapping is recorded in the bounded ADR-146 amendment and its
reciprocal ADR-133 metadata. It reserves target identities, not native support.

## Remaining implementation gaps

| Area | Linux | Windows | Inspected owner |
| --- | --- | --- | --- |
| Local computer provider | Separate provider tested on the exact LinuxKit/CPython container envelope; ordinary desktop envelopes remain unavailable | Source and signed-package installation, activation, approved execution and remount passed on the exact Server 2025 R&D envelope; not published | Companion `agentic_computer_resource_local` |
| Core computer binding | Independent host/principal probe passed actual kernel and worker-thread checks | Independent native host/token probe passed on the tested Server 2025 envelope | `app/runtime/computer/host.py`, `windows_host.py`; `services/extensions/runtime/computer/` |
| Plugin artifact installation | Discovery/install/activation/remount and disposable full onboarding passed in the exact container envelope | Native source and authenticated package lifecycles passed, including private NTFS custody and offline receipt reconciliation | `app/runtime/plugins/artifact_filesystem.py`, `artifact_windows.py`; `app/runtime/registry_acquisition/windows_custody.py` |
| Agent and computer workers | Approved computer action, default Memory-bound Agent, retention, restart and subsequent recall passed in the exact container envelope | Computer worker native handle/IPC/cancellation tests passed; Agent worker and complete onboarding remain open | `app/runtime/agent_worker/session.py`; `app/runtime/computer/` |
| Writable OS credentials | Direct Secret Service adapter passed synthetic native keyring tests; requires existing service and unlocked collection | Default unavailable | `bootstrap/adapters/secrets/registry.py` |
| Model and search transport | OpenAI, Ollama, Gemini, Anthropic and Brave child/loopback tests passed | All five have handle adapters; native Windows remains unverified | Respective companion HTTP transport modules |
| Workspaces, packaged skills, Shell supervision | POSIX implementation; native rehearsal still needed | Requires native filesystem custody and IPC | `function_tool_context.py`; `extensions/management/skills/workspace.py`; `app/runtime/web_shell/` |

Additional integration work: Core's default computer predicates and four Google
skills use `/usr/bin/env`. Windows invocation must come from an admitted native
resource/skill contract, not an arbitrary shell substitution. Legacy stopped-owner
OAuth recovery also uses a macOS-only process witness. The Engine plugin itself
consumes the bound computer plan without macOS-specific prompts or dispatch.

Public preview documentation already limits support to macOS. Channel plugin
Windows code and accepted Windows contracts do not establish an end-to-end
Windows product. Current CI runs Shell on Ubuntu and Core on macOS; it provides
no native Windows or Linux Core lane.

## Windows R&D follow-up — 2026-10-13

An ordinary-user Windows Server 2025 Standard/NTFS, build 26100, x86-64 test
environment is available. Python 3.14.8's official Windows ZIP was verified
against its published SHA-256 and extracted under the test user's profile.
The MSI installer returned policy error 1625; no server policy was changed.
The full official runtime runs in an isolated profile directory. This is a
source R&D rehearsal, not an installed distribution or supported-platform claim.

The independent Core host adapter reads the native OS and bounded process-token
facts. It rejects elevation, administrator/service identities, impersonation,
restricted/AppContainer tokens, extra privileges, malformed native buffers and
observed authority drift. Provider registration independently verifies its own
principal and admits only the exact exercised CPython 3.14.8/Server 2025 build
26100/x86-64 envelope. Principal revisions disclose no SID or privilege content.

Core's private Windows supervisor now retains the exact CreateProcessW process
handle and an atomically attached kill-on-close Job. Its two private inherited
sockets carry the existing handshake and parent-liveness/cancellation protocol.
The worker still binds one exact verified artifact snapshot and one operation;
failed or uncertain dispatch never authorizes replay. The provider separately
owns native executable launch, literal MSVCRT argument encoding, EOF stdin,
bounded binary pipes, cancellation/deadline and exact process/Job cleanup.
Neither Job object is a hostile-process containment claim.

Native checks observed on the test VM:

- 14 Core host/token tests passed.
- Five native artifact cases passed: stage/snapshot/import and new revisions,
  concurrent publication, hardlinks, named streams, and seal/ACL tampering.
  Twelve portable artifact protocol cases also passed there. A native rename
  error (87) was fixed by retaining the parent handle at NtSetInformationFile.
- 15 Core process/supervisor tests passed, including exact socket inheritance,
  DWORD exit status, readiness restart, cancellation, callback faults, close
  failures and owner death.
- 19 provider tests passed: 11 native execution mechanics, five real staged
  provider/Core supervisor integrations, and three registration checks.
- Ten bootstrap directory/publication/locking tests passed. They cover private
  home creation, exact bounded records, concurrent initialization identity,
  runtime/maintenance exclusion, hardlinks/ADS and process-exit lock release.
- Ten console protocol cases and the actual source lifecycle passed. A separate
  interactive run used two fresh real console approvals, with durable terminal
  results and a remount between commands. A manual custody run rejected redirected
  stdin/stdout/stderr, handled cancellation and denial, and restored console modes.
- Nine native Registry custody cases plus the actual provider's signed-download
  lifecycle passed (10 tests, 8.297 seconds). They cover exact binary metadata,
  inventory/readback, concurrent publication, hardlinks/ADS, junctions, inherited
  ACLs, filename aliases, resolved home identity and uncertain publication.
  An inert signed-package integration also passed independently.

The real `initialize_selected_core` path first failed before database selection
with “Private storage bootstrap custody requires a POSIX host.” The new private
`bootstrap/windows` implementation supplies native retained no-reparse handles,
protected owner/administrator DACLs, shared/exclusive byte-range locks, flushed
atomic records and readback. It preserves ADR-175's same-user trust boundary and
storage selection semantics; it does not put native behavior in the kernel or
change database authority. A native directory-flush experiment succeeded with
write access and failed with read-only access (error 5); this observation is not
a power-loss durability qualification. Real selected-storage initialization now
passes using the bundled SQLite adapter in the disposable test home. This test
does not qualify another database adapter or touch an existing server database.

The provider now has a source manifest with seven exact runtime artifacts. Real
install/enable/activate/mount/execute/remount passed against this source. Two
native integration defects were reproduced and fixed: CPython 3.14 Windows
`stat(path)` and `fstat(fd)` disagree about ctime semantics, and DOS short-name
home aliases disagreed with discovery's resolved paths. Manifest reads compare
birth time across the two APIs while retaining same-descriptor change checks.
Registry custody expands home aliases only after no-reparse/private-ACL admission
and exact handle-identity readback.

The complete disposable Registry rehearsal creates ephemeral signing keys,
downloads the actual provider over loopback HTTP, verifies TUF/package bytes,
records the receipt and installed state in the selected database, reconciles
offline, then activates and executes solely from the acquired source catalog.
Installation grants no execution authority; unapproved execution and replay are
refused. Resource selection survives remount while its transient reference changes.
The same rehearsal with the real foreground Windows console passed in 65.552
seconds, including two separately typed approvals. An earlier attempt returned
`unavailable` after console focus changed; the focus requirement was retained.
Long package paths also exposed a test-cleanup limitation; cleanup now uses
extended Windows paths without changing machine policy. No official signing key,
published source coordinate, Registry entry or release artifact was used.

On macOS, the affected home/runtime admission tests passed (24), as did the
existing computer custody/protocol/worker checks (38) and the affected lifecycle,
launch/publication and wire checks (65). Windows custody fault tests also passed
locally (7). These are focused conformance checks, not exhaustive qualification.
Native commands use `python -I -B run_components.py` with the exact named modules
below in the disposable source directory:

```text
tests.system.computer.supervision.test_computer_windows_host
tests.integration.extensions.runtime_core.test_plugin_windows_artifacts.WindowsArtifactProtocolTests
tests.system.computer.windows.test_native_process
tests.system.computer.windows.test_custody
tests.system.computer.windows.test_supervisor
tests.integration.substrate.local_access.test_home_paths.WindowsBootstrapNamesTests
tests.integration.substrate.local_access.test_home_paths.NativeWindowsBootstrapTests
tests.integration.extensions.registry_sources.test_windows_custody
tests.integration.extensions.registry_sources.test_registry_acquisition.RegistryAcquisitionTests.test_real_download_install_restart_and_no_implicit_activation
tests.system.computer.windows.test_console
tests.system.computer.windows.test_manifest_io
tests.system.computer.windows.test_lifecycle
tests.system.computer.windows.test_registry_lifecycle
test_windows_mechanics
test_windows_core_supervisor
test_windows_runtime
```

Interactive checks run directly, without stream redirection:

```text
python -I -B -m tests.system.computer.windows.rehearse_console --interactive
python -I -B -m tests.system.computer.windows.rehearse_console --interactive --registry
python -I -B -m tests.system.computer.windows.rehearse_console_custody --interactive
```

Focused macOS Registry verification passed (8 verifier tests and the real signed
download/restart integration). Four affected host/supervisor/presenter architecture
checks passed, including the closed private Windows console import boundary.
Ruff and test-inventory validation are separate from execution qualification.

The global architecture guard had eight existing failures outside this change
(five directory counts and three oversized source files). The broader mounted
computer architecture class also had two unchanged snapshot-importer/mount
expectation failures. The unchanged broader host-reference guard also reports
18 references in existing application services. No release
qualification, compatibility repin, production publication or Windows support
declaration has run.

## Proposed implementation order

The user authorized this implementation sequence after the initial audit.
OpenAI and Ollama formed the first model-provider pass. The next pass implemented
Gemini, Anthropic and Brave and audited the remaining providers below.
Authorization to implement does
not qualify an OS or permit weakening an accepted custody boundary.

1. **Establish native R&D hosts and disposable smoke tests.** One ordinary-user
   Linux environment and Windows 11/NTFS environment with Python 3.14. Exercise
   initialize → install/activate → credentials → onboarding → approved Agent
   operation. Run bounded component tests before the complete rehearsal.
2. **Linux computer and credentials.** Add a separately identified provider and
   independent Core host/principal facts. Choose an explicit supported Linux
   envelope and shell identity policy; `/bin/sh` is commonly a symlink. Supply a
   writable native vault through the existing port. Prove process ownership,
   cancellation, parent death and saved-selection stability on the native host.
3. **Windows artifact custody.** Implement retained no-reparse file/directory
   handles, private ACL creation/sealing, exact filename admission, bounded
   capture and atomic publication without replacement. Reject ADS, device names,
   drive paths and case aliases without rewriting canonical names. ADR-118's
   amended companion fixes native executable identity, ACL verification and
   publication durability. Readonly attributes are not an ACL equivalent.
4. **Windows runtime and providers.** Add exact process-handle ownership, bounded
   pipes, parent-liveness/IPC and cancellation; adapt OpenAI and Ollama HTTP
   workers first, then the remaining provider coverage below, while preserving
   parent-death guarantees. Implement the accepted
   Windows computer contract, native vault, workspace/skill custody and Shell
   supervision. ADR-162 currently defers Windows IPC; review that boundary before
   implementing it. No `pass_fds` deletion or POSIX guard removal is a substitute.
5. **Native integration, then qualification separately.** Verify concurrent
   installation, tampering and reparse races, binary/Unicode arguments, deadline
   and cancellation, parent death, restart, OAuth and platform-specific channel
   setup. Preserve uncertain outcomes without retries. Update support claims only
   for the native envelopes actually verified.

ADR-122 already distinguishes POSIX and Windows computer execution contracts;
ADR-163 requires exact saved computer identity. Neither needs replacement merely
to add an OS implementation. The owner-approved ADR-118 amendment now records
step 3's local-NTFS relative handles, exact protected DACLs, native executable
suffix rule and no-replace publication. It preserves revision v1 and explicitly
claims no Windows directory-fsync/power-loss durability. Native conformance still
needs Windows evidence; acceptance is not a support declaration.

## Required provider coverage

This inventory is a work queue over discovered first-party source manifests,
not a new compatibility register. Each row needs native dependencies, process
and secret custody, bounded failure, restart and actual feature-path checks on
each claimed platform. Missing implementations or native hosts remain visible
blockers. Python import success or shared transport code does not close a row.

| Provider or family | Implementation pass | Remaining native verification |
| --- | --- | --- |
| `provider.openai` | First; Windows HTTP child handle adapter implemented, native Windows unverified | Model catalog, inference, embeddings and explicitly reviewed native image/search; parent death, deadline and credentials |
| `provider.ollama` | First; Windows HTTP child handle adapter implemented, native Windows unverified | Daemon metadata, inference and embeddings; parent death/deadline and configured endpoint; no automatic daemon install/model pull |
| `provider.gemini`, `provider.anthropic` | Implemented 0.1.1 catalog, text and structured Memory inference; Anthropic contextual raster input; macOS/Linux component tests pass | Native Windows and live API interoperability; native function tools require exact compatibility evidence and continuation custody in the public contract |
| `search.brave` | Implemented 0.1.2 Windows child custody; macOS/Linux child and synthetic search tests pass | Native Windows and live account search |
| `provider.mcp`, `integration.mcp` | HTTPS-only transport, OAuth and tool gateway inspected/tested; valid empty-root endpoint rejection fixed | Native Windows OAuth writer; legacy stopped-owner recovery lacks Linux proof; no stdio transport exists in this provider |
| `provider.public_text_link_filter` | Standard-library runtime inspected; filtered-response tests pass on Linux | Native Windows and live composed provider path |
| `channel.googlechat`, `channel.imessage`, `channel.signal`, `channel.slack`, `channel.teams`, `channel.telegram`, `channel.whatsapp` | All inspected; Linux synthetic transport/helper tests pass, including explicit iMessage rejection | Actual accounts/helpers, pairing and native Windows custody; iMessage remains deliberately macOS |
| `integration.hubspot`, `integration.salesforce`, `crm.simple`, `erp.simple` | Metadata adapters inspected; CRM/ERP operation fixtures pass on Linux | Actual remote accounts and native Windows behavior |
| `skill.gmail`, `skill.google_calendar`, `skill.google_contacts`, `skill.google_drive` | Inspected; POSIX launchers remain explicit | Windows requires exact admitted native skill/computer contracts |
| `agentic_engine`, `memory`, `relevance.local_vector`, retained `spatial.local_lexical` | Linux Memory/ANN component tests and composed Ollama Agent retention/restart/recall pass | Ordinary desktop Linux, native Windows and live model interoperation; legacy providers receive no new current eligibility |
| `provider.computer.local_macos`, `local_linux`, `local_windows` | Platform foundation work | Exact host/principal binding, approved operation, cancellation, parent death and saved-selection restart; Linux/Windows source work is not conformance |

Inert `core.*` contract packages and `core.connections` also require install,
activation and contract-import checks through the native artifact path. A group
row covers every named member independently; success for one does not qualify
its siblings. No provider in the follow-up rows is silently excluded from the
requested repository-wide platform pass.

## Next provider pass

Gemini and Anthropic were connection-only stubs. Their 0.1.1 runtimes now fetch
bounded account model catalogs and accept the exact model selected by the user;
there are no maintained model-name lists or implicit model defaults. Both expose
text and structured inference needed by Memory; Anthropic also accepts contextual
raster input. Neither advertises embeddings, native image generation, native web
search or native function tools. Onboarding preserves Google's existing public
key and selects embedding authority independently. Bounded ADR-133/146 amendments
admit only these two exact additional runtime identities.

Native function tools need a separate contract change: dynamically checked exact
model compatibility and custody of provider continuation fields such as signed
thinking. The current closed exchange cannot carry those fields. This pass adds
no guessed model families, dummy signatures, hidden continuation cache or
text-prompt tool emulation.

## Focused evidence

The native component pass used CPython 3.14.7 on Linux 7.0.12-linuxkit/aarch64,
uid/gid 65534, read-only source mounts, no network and disposable storage. Core
host facts passed 10 tests; OpenAI transport passed 31 and Ollama 37, including
actual child/loopback behavior and portable Windows doubles. The Linux provider
passed 22 tests on its exact admitted container envelope: nine source/mock cases,
eight native execution cases and five real Core supervisor cases. Actual sibling
source discovery → install/enable/activate → mount → stable selection on remount
also passed. Secret Service
passed 11 native tests plus 32 vault contracts, including large UTF-8/NUL values,
lock-after-precheck, deleted-item and completed-write cancellation cases. Native
service confirmation may occur; the 30-second cancellation request is not a hard
return deadline. Windows adapter doubles do not establish native Windows behavior.

Windows artifact/security and existing POSIX lifecycle checks passed 64 cases;
five native Windows cases were skipped. Vault onboarding recovery passed two
backend cases and 23 Shell cases plus typechecking: only a definite credential
precondition receives fixed guidance, prior writes retain generic failure, and
raw diagnostics never bypass secret redaction. No automatic retry was added.

The focused onboarding/backend/HTTP set passed (67), along with a disposable
macOS install/apply → restart → ready workflow using a local fake model server.
Real HTTP inspection under simulated Windows/Linux/unknown hosts returned 200
with exact missing-source/unsupported blockers. CLI import/custody and catalog
regressions passed with synthetic missing-platform primitives. One unrelated
managed-profile fixture failed and reproduced against its saved pre-edit baseline.
Shared channel interaction/bridge tests passed
(49), as did Shell typechecking, two focused channel service tests, five Registry
CLI path-selection checks and eleven architecture/register checks. Existing
POSIX artifact/activation tests passed (46); six companion computer gate/docs
tests passed. These results prove the bounded edits and stated Linux components,
not complete Windows/Linux support. The user's live home, activation and servers
were unchanged. Disposable tests install and restart their own fixtures. No
exhaustive release verifier, compatibility lock or published artifact was created.

The next pass added native Linux provider suites: Gemini 55, Anthropic 54 and
Brave 39 selected tests passed without skips; corrected OpenAI child tests passed
13. macOS Anthropic passed 54 and Brave 40. The onboarding/backend set passed 34,
real mounted cloud catalog/onboarding passed 3, and Shell interactions passed 31
plus typechecking. Both new providers also passed actual Core/Memory structured
retention and subsequent recall (2 cases), with only transport and embedding
responses synthetic. The native runner's seven unit tests passed. MCP's six endpoint
policy regressions passed on both hosts, alongside Linux HTTPS/OAuth gateway and
public text filter cases. Across the other inspected companion repositories, 313
selected Linux channel, CRM/ERP, Memory and local-vector cases passed; channel
accounts and external services were synthetic. These groups overlap and must not
be summed into a unique-suite total.

A disposable Linux full workflow passed in 22.577 seconds: blank-node onboarding,
explicit model grants, a one-use approved computer action, the default saved
Memory-bound Agent, document retention/embedding, Core restart with unchanged
profile and grants, then recall into a second turn. Restart performed no repeated
model or embedding call. The exact container uses the declared NumPy/usearch
dependencies and does not establish ordinary desktop Linux readiness.

Test-isolation review caught copied transport fixtures using production endpoints
with dummy credentials and synthetic content; initial runs may have attempted an
external connection. Nested Memory composition exposed a second fixture-isolation
mistake of the same kind. No real credentials or user content were involved.
Affected fixtures were replaced with deterministic local transport stubs
and guarded against external networking; final reruns passed. Linux container
runs additionally disable external networking. Initial runs are not evidence of
strictly local execution or live API interoperability.

Known unrelated failures remain visible: four computer-catalog fixture assertions
reproduced against the prior source (three UUID-order expectations and one resolver
call count), existing test-tier inventory drift, and the global structure gate's
oversized Shell `artifacts`/`semantic` directories (16/17 owned entries).
No incidental fixes or exclusions were used to hide them.

Principal reproducible checks (from Core; Shell command from `shell/web`):

```sh
.venv/bin/python -m unittest tests.unit.app.services.onboarding.test_host_platform tests.unit.app.services.onboarding.test_commands tests.unit.app.services.plugin_runtime.test_onboarding_expansion tests.unit.app.services.onboarding.test_runtime_reconciliation tests.integration.onboarding.test_onboarding_status tests.integration.onboarding.test_http_onboarding
.venv/bin/python -m unittest tests.integration.onboarding.test_first_run_runtime_expansion.FirstRunRuntimeExpansionTests.test_stopped_cli_apply_completes_standard_configuration_before_restart
npm run test:interaction -- src/host/system/channels/ChannelSetupPanel.interaction.test.tsx src/bridge/plugins/channelSetupClient.test.ts
```

Next-pass focused checks (no release qualification):

```sh
.venv/bin/python -m unittest tests.unit.app.services.onboarding.test_commands tests.integration.onboarding.test_onboarding_status tests.unit.app.services.plugin_runtime.test_onboarding_expansion -q
.venv/bin/python -m unittest tests.integration.onboarding.test_multiple_inference_providers -q
.venv/bin/python -m unittest tests.integration.memory.observation.test_cloud_provider_retention -v
.venv/bin/python -m unittest tests.unit.app.development.test_linux_native_rehearsal tests.unit.connections.test_remote_network_policy -q
npm run test:interaction -- src/host/onboarding/OnboardingInference.interaction.test.tsx
```

The cloud composition tests explicitly stage companion sources; they substitute
synthetic transport before activation and prohibit child/network escape. Provider
transport suites separately exercise real subprocesses against local HTTP fixtures.
The Linux system test `tests.system.agents.runs.runtime.test_linux_lifecycle` needs
the explicit five-plugin staged catalog and immutable R&D image; it is not a
claim that the default developer host satisfies the admitted Linux envelope.
