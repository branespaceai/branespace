# Hosted Windows application preparation

## Preparing an observed Windows client for production

The release operator supplies `--production-target-path` and
`--production-target-sha256` to both `pipeline.release_inputs` and
`pipeline.assemble`. The selected JSON records the Windows client measurement
and the independent publisher policy. The producer leaves `qualified` false.
The separate release gate determines eligibility.

The `branespace.windows_client_release_target.v1` record contains the exact
Core and Plugins commits in `core_commit` and `plugins_commit`, the stable
`version`, positive packaging `revision`, publisher `signer_sha256`, the
selected support `profile`, exact `browser_observation`, and the production distribution
with origin `https://branespace.ai`, channel `production` and track `stable`.
The selected native Windows client and a fresh matching Edge profile provide the observations.
The OS and Edge support intervals include the measured versions and can cover
adjacent supported builds. The desktop input and Shell archive record the exact
observed client OS and Edge identity. Native assembly checks that OS against
the current host and verifies the selected browser evidence and publisher.
Both stages retain the digest of the target supplied by the operator.

Prepare separate source archives for `--installation-owner direct` and
`--installation-owner chocolatey`. To use the same observed desktop runtime,
run both captures at the same private path because the dependency lock records
the wheel's local file URI. Move a completed capture to its own output before
starting the next one. Compare each shared input byte. The Chocolatey source
archive adds the fixed NuGet verifier. Each owner gets its own sealed application
and payload manifest. The direct download directory is
`/downloads/windows/production/<version>/x86_64/<revision>/`. Chocolatey uses
its `chocolatey/` subdirectory. Native catalog signing and the installed
desktop check follow assembly.

The private `windows-application` CI selection prepares the complete Windows
application payload from exact Core and starter-plugin commits. It composes the
existing runtime, Shell, application and payload builders. This is R&D: it
creates no instance, installs no application and publishes no release. The
default dispatch requests no signatures. An explicitly selected catalog-signing
stage can authenticate the completed payload for a later installation rehearsal.

The complete four-job hosted build and subsequent signing/staging delivery now
pass. See the final checkpoint below; earlier failure records remain for context.

## Native Windows ARM64 direct preparation

Select `--architecture arm64 --installation-owner direct` throughout source capture,
Windows runtime preparation, release binding and assembly. The four stages carry the
same architecture. An ordinary Windows 11 ARM64 client supplies the real OS,
CPython, Edge and matching driver observations for the v2 profile. A staging
rehearsal supplies `--staging-target-path` and `--staging-target-sha256` to release
binding and assembly. Each production or staging target has one selected origin.

The native-source preparation command reads the selected Git blobs and stages the
ARM64 MSVC target in a fresh directory. Its compiler script builds each unsigned
entrypoint from those sources. For example, from a checkout on the builder:

```powershell
python -m tools.web_shell.windows.arm64.native_sources --repository $PWD --commit $commit --output $sources
foreach ($entry in 'desktop','service','installer') {
    & "$sources\preparation\installer.ps1" -EntryPoint $entry -OutputDirectory (Join-Path $build $entry)
}
```

`pipeline.sources` additionally takes `--arm-dependency-lock`, its independently
selected `--arm-dependency-lock-sha256`, and `--arm-wheelhouse`. The ARM64 lock
must preserve all 37 desktop dependency names and versions. It retains the portable
wheels, selects eight published Windows ARM64 wheels and requires genuine native
`cryptography` and `psycopg-binary` wheels. All platform-wheel PE members are checked
before the normal offline install and runtime probes. The full PSF ARM64 Python
3.14.8 archive is pinned independently.

A signed application build needs three new authenticated ARM64 entrypoints, an
architecture-bound signing receipt, and a reviewed `pipeline/native-inputs-arm64.json`
selection for those exact bytes and source inputs. For an unsigned local runtime
rehearsal, the `preparation.application_runtime` command accepts the two locally
selected launcher images and their hashes. The direct installer coordinate is
`/downloads/windows/<channel>/<version>/arm64/<revision>/install.ps1`.

## Build stages

1. **Capture sources on Ubuntu.** Build Core from its selected Git archive,
   capture all selected starter catalogs, and download only the exact public
   wheel and Python hashes. Chocolatey builds also capture the fixed NuGet
   package selected by `chocolatey/verifier.py`. `dependencies.toml` retains
   the versions already tested on Windows. The resulting dependency lock includes the observed Core
   wheel hash.
2. **Prepare the runtime on Windows.** Verify the selected native signatures,
   then use the offline runtime preparer to check dependency closure, installed
   file ownership, imports, TLS, SQLite, ANN and relocation. Capture the desktop
   input record with the prepared interpreter.
3. **Build Shell on Ubuntu.** Fill a fresh cache from the locked public npm
   graph with lifecycle scripts disabled. The existing offline builder then
   verifies dependencies, type-checks, builds and captures license inputs. Bind
   those outputs to the exact native desktop record and Core wheel.
4. **Assemble on Windows.** Verify each upstream archive hash and the complete
   runtime/release binding before executing the bundled interpreter. Preserve
   empty directories, prepare the staging updater, verify the assembled and
   relocated application, and produce the application ZIP, installer and
   manifest for separate catalog signing.

Each job passes its exact output hashes to its consumers. A partial result
cannot become a complete application. Input archives reject path aliases,
links, traversal, conflicting files/directories and excessive expansion before
materialization. These bounds apply to build inputs, not users' instance files.

`native-inputs.json` selects an already-signed private Actions artifact. Its exact
entry hashes and normalized build-source hashes are checked before reuse. A
native source change requires an explicitly selected new signed build; the
preparer never signs or silently substitutes another artifact. The selected
artifact has seven-day R&D retention, so this is not a permanent production
distribution source.

## Scope and access

`rnd-target.json` retains the Windows Server 2025 / Edge R&D target and its
earlier disposable browser observation. Building a fresh Shell does not rerun
that browser check. This target does not establish Windows client support,
current-browser interoperability or release qualification. Its distribution
configuration selects the existing staging website; the signer comes from the
separately selected native inputs. The caller explicitly selects `direct` or
`chocolatey` and the immutable package revision (1–9999). Every consuming job
checks that selection against the captured source record. Chocolatey assembly
includes the fixed NuGet verifier and its unchanged notices; direct assembly
refuses that input. Build a fresh application for each owner; a previously
assembled direct payload cannot be relabelled as a Chocolatey release.

The `application-build` environment is limited to
`codex/macos-package-coordinator-rnd`. `STARTER_SOURCE_TOKEN` is a fine-grained
GitHub token with Contents read access only to `branespaceai/branespace_plugins`.
The checkout does not persist credentials. The ordinary workflow token has only
Contents and Actions read access. No signing environment secrets are inherited.
Repository deploy keys are disabled, so this path preserves that setting.

Dispatch `ci.yml` on the selected R&D branch with `focused_check` set to
`windows-application`, `windows_installation_owner` set to `direct` or
`chocolatey`, and `windows_package_revision` set to the intended revision.
The defaults are direct, revision 1 and `signing_access_only=true`. Keep that
last input true for an unsigned build. Setting it false explicitly selects one
catalog signature after all four build jobs succeed; the existing signing
environment receives the exact completed manifest and its SHA-256 through job
outputs. The manifest is Base64-encoded only to preserve its bytes and final
newline, then decoded and revalidated before credentials become available.
The default build does not enter that environment. Native entries are reused
from their existing signed selection; this stage does not sign them again.

The local source, native, release-input and assembly CLIs each require
`--installation-owner` and `--revision`.
Source inputs, prepared runtime, release inputs and final payload remain separate
private artifacts for seven days. Failed attempts retain
bounded build logs and native progress records. Inspect a failure before starting
a fresh attempt; the workflow does not replay an uncertain installation or
signature request.

## Current evidence

The local source stage captured Core `1a069ba93f7a82bb71ce7dbc26769b2a1170bde1`
and plugins `d5e3a10e1eb29919e884d53e0f667bdda2a43645`, including the nested
computer-resource catalog. The Windows VM completed all 14 native preparation
stages for 39 packages. Readback independently verified the final runtime and
desktop-record hashes. The long SSH wrapper timed out after those outputs were
created; its process exit is not successful hosted-run evidence.

The real Shell stage passed both with an existing cache and with a fresh public
cache, producing the same disposable build receipt. The exact native record,
Core wheel, Shell output and retained R&D profile also passed release-input
composition. The assembly stage then produced the complete 92,442,383-byte
application ZIP (9,125 files and 1,282 directories). All three bundled-Core
assembly, relocation and payload checks passed. Readback verified the archive,
installer and manifest hashes without replaying the build. Its five-minute SSH
wrapper also lacked a clean completion; the saved native results and independent
readback establish the output, not a successful wrapper exit. No test application
or instance was installed. Evidence is retained locally under
`/private/tmp/brane-hosted-windows-build-20261024`.

The restricted source credential was saved on 2026-10-24. The first
[hosted attempt](https://github.com/branespaceai/branespace/actions/runs/40087990658)
captured and transferred its exact sources successfully, then refused native
preparation because the builder had reused a desktop-only, unelevated-account
path helper. The builder now resolves PowerShell directly from the Windows
system directory. Its real signature-verification step passes under both the
ordinary and elevated Windows accounts; the desktop account restriction is
unchanged. The four-job hosted workflow still needs a successful complete run.
Catalog signing and staging publication are separate steps. The earlier complete signed
package installation, same-package update and removal rehearsal passed on the
Windows VM through local orchestration; it does not qualify this hosted build.

The Chocolatey-owned build passed all four stages on 2026-10-24 from Core
`69506606268437c13c51ad0a052d3662d5fc79e6` and the same plugin selection.
Both native runtime preparation and final assembly returned clean successful
process exits. The 95,467,332-byte archive contains 9,128 files and 1,282
directories; independent readback checked ownership/revision, native verifier
and notices, source/version binding, and the empty TLS directory. All three
assembly, relocation and payload Core checks passed. The 34 focused pipeline
tests and source checks also passed. This was local orchestration using the
same builder entrypoints, not hosted execution or release qualification.
Evidence is under `/private/tmp/brane-chocolatey-build-20261024`.


The native input selection was refreshed after the early-update recovery checks
passed on 2026-10-24. [Private run 40084818742](https://github.com/branespaceai/branespace/actions/runs/40084818742)
built the three native entries from `249d18b61ee157f4c7580d826f865206230321c6`,
requested three signatures once, and verified the pinned publisher and timestamp
on each result. The signing certificate was unloaded afterward. The selected
artifact's image hashes and all 48 normalized build-source hashes match this
checkout. This updates only the private R&D input selection; it does not rebuild
an application, repin another repository or create release qualification evidence.

The second approved [hosted attempt](https://github.com/branespaceai/branespace/actions/runs/40088756855)
passed source capture and all native runtime preparation. The Shell job then
stopped before compilation because its shared toolchain observer still required
macOS Node. The R&D builder now admits observed Linux/glibc coordinates while
the macOS candidate path keeps its original restriction. A private copy of the
official Node distribution omits only its three unused npm/npx/corepack aliases;
unexpected links and changed alias targets refuse before execution. Offline npm,
TypeScript and Vite retain bounded logs alongside the existing failure record.

The corrected stage passed on local Linux arm64 with Node 24.16.0/npm 11.13.0,
including type checking, build receipt and legal-input capture. Composition with
the exact successful hosted Windows runtime and source artifact also passed.
An initial 2 GiB test-container run exhausted Node's approximately 1 GiB default
heap; the retained diagnostic establishes that cause. The full stage passed
with a 4 GiB container and reused its verified public cache. These local checks
do not establish the final hosted Linux x64 job or whole hosted workflow.
Evidence is under `/private/tmp/brane-build-host-check-20261024`.

Exact encoded and plain manifest admission, malformed/ambiguous input refusal,
unchanged existing files, and catalog construction passed eight native Windows
tests without requesting signatures. The optional build-to-sign job wiring has
not yet run in GitHub. Staging publication remains separate.


The approved [run at `3b7bdc2d`](https://github.com/branespaceai/branespace/actions/runs/40092393339)
passed source capture, Windows runtime preparation, Linux x64 Shell compilation,
all 290 dependency inventories and release composition. Final assembly refused
because its read-only check called the desktop CLI, which requires an ordinary
user. GitHub's Windows runner is elevated. The build now calls the same inert
bundle and release verifiers directly in the bundled isolated interpreter;
desktop account policy remains unchanged. The unused instance path must remain
absent, and changed release inputs still refuse.

Using the exact three successful hosted artifacts and only the corrected build
orchestration, elevated Windows assembly, relocation and payload verification
all passed with a clean process exit. The unsigned archive is 92,451,403 bytes,
with 9,127 files and 1,282 directories. No instance, installation or signature
was created. Of 22 focused assembly/payload tests on macOS, 21 passed and one
Windows-only custody check was skipped. A complete successful hosted run remains
pending. Evidence is retained under
`/private/tmp/brane-admin-assembly-check-20261024` and
`/private/tmp/brane-build-40092393339`.


## Completed hosted path — 2026-10-24

[Private build 40096528681](https://github.com/branespaceai/branespace/actions/runs/40096528681)
completed all four jobs at Core `7793982c634d5bfd6ca005e4349ecde186907551`
in 8 minutes 40 seconds. Source capture, Windows runtime preparation, Linux x64
Shell compilation and Windows application assembly transferred their exact
verified artifacts successfully. The complete archive is 92,452,925 bytes,
with 9,127 files and 1,282 directories.

[Catalog signing 40097288852](https://github.com/branespaceai/branespace/actions/runs/40097288852)
then completed in 2 minutes 5 seconds using the issued publisher identity.
Native verification, staging R2 upload/readback and Site activation passed.
The unchanged hosted bootstrap installed that complete direct application from
staging in 50.777 seconds and removed it in 6.611 seconds with an empty consumer
inventory. The separately assembled full Chocolatey application also passed
running-instance installed Update and normal manager removal; see
[the Chocolatey checkpoint](../chocolatey/README.md#full-application-staging-checkpoint--2026-10-24).

These results close the private build/sign/staging R&D path. They do not qualify
Windows client versions or publish production downloads. Branch restrictions,
explicit signature selection and seven-day artifact retention described above
still apply. The later public-launch task must select durable production inputs
and configure release triggers; no automatic production release is enabled here.
