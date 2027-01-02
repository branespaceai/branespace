# Windows application preparation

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

For both x64 installers, run `pipeline.sources` once with
`--installation-owner both`. This shares one Core wheel, starter capture and
set of pinned downloads. Each of `direct/` and `chocolatey/` receives its own
`windows-inputs.zip`, `inputs/inputs.json` and `result.json`. Only Chocolatey
gets the NuGet verifier. Use the matching archive and SHA-256 from each result
(`direct_sha256` and `chocolatey_sha256` in Actions) after the command succeeds.

All later stages take one owner and its own revision. For one installer, select
`direct` or `chocolatey` throughout and use the single `sha256` output.
The direct download directory is
`/downloads/windows/production/<version>/x86_64/<revision>/`. Chocolatey uses
its `chocolatey/` subdirectory. Native catalog signing and the installed
desktop check follow assembly.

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

Use independently reviewed native inputs for the selected architecture.
Verify the signed entrypoints and normalized source hashes against
`native-inputs.json` or `native-inputs-arm64.json` before reuse. Stop if the
selection is missing or stale. Source capture cannot sign or substitute
another build.

## Scope and access

For an x64 production target that also supports Windows Server, set
`profile.operating_system.server_desktop_builds` to `[20348, 26100]` in the
selected input before computing its digest. Keep the Windows client range
from `10.0.22631` up to but excluding `11.0`. Keep the actual client and Edge
observations. Omission retains a client-only target. ARM64 stays client-only.

Verify Setup, Direct PowerShell and Chocolatey on Windows Server 2022 and
2025 with Desktop Experience. Run the workspace as a standard interactive
user and check Edge launch, first save, sign-out and reopen, update and
removal. Server Core, Nano Server and domain controllers are excluded.
Publish the x64 client and Server update indexes together for the same
payloads. Keep each index's own previous offers.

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

The [retired private workflow and its results](https://github.com/branespaceai/branespace/blob/8392d9d843e7068c8cb29391ba39e10779a22427/tools/web_shell/windows/pipeline/README.md#scope-and-access)
describe the original staging rehearsal. Use the build stages above for current work.
