# Chocolatey recipe — R&D

This renderer creates a private, explicit-release recipe for the existing Windows
bootstrap. It does not publish a package or establish release qualification.
The complete signed application install/update/removal rehearsal passed on
2026-10-24; see the final checkpoint below. Public feed publication is deferred.

From the repository root, run:

```powershell
python -B -m tools.web_shell.windows.chocolatey.render --help
```

Supply the selected channel, immutable HTTPS release directory, Core version,
package `--revision`, architecture, compatibility hash, archive hash/size and
owner-selected certificate pins, and `--payload-manifest` pointing to the exact
existing `payload.json`. For production x64, also supply `--production-archive`
with that owner's `application.zip` for the shared Windows host check.
The renderer compares that canonical manifest with the
independently supplied release coordinates and includes its unchanged bytes as
inert package metadata. The output directory must be new. Then use Chocolatey's
normal `choco pack <output>/branespace.nuspec --outputdirectory <private-feed>`
command.

The recipe installs into `Program Files/Branespace`, outside Chocolatey's recipe
directory. Both installation and upgrade call the shared authenticated bootstrap.
An upgrade keeps the installed application until the native coordinator has
prepared every registered instance. Active work or unavailable accounts can
postpone the operation; an uncertain result retains diagnostics for explicit
inspection. There is no automatic force-stop or retry.

Explicit uninstall uses the same bootstrap and native removal owner. It verifies
the selected signed manifest, catalog and installer without downloading the
application archive. Instance data stays with each ordinary account. A network
connection to that immutable release directory is required for this acquisition.

Versions retain their exact Core spelling in the embedded download selection.
Each recipe also requires the package revision from its release selection. Stable
Core `1.2.3`, revision 2 becomes `1.2.3.2`; prerelease `1.2.3rc2`, revision 3
becomes `1.2.3-rc0002r0003`. Alpha and beta use `alpha` and `beta` in the same
single padded label. This keeps revisions distinct without allowing an older
prerelease's larger revision to outrank the next prerelease or stable release.
The advisory reader requires the same mapping before selecting an offer. Scripts
never derive trusted release coordinates from Chocolatey's environment version.

The revision mapping passed Chocolatey 2.7.4's actual NuGet version parser on
2026-10-24: all 16 boundary values retained their spelling and sorted in release,
then revision order. This was an isolated standard-user check without application
installation. The package-manager upgrade rehearsal is recorded separately below.

The package carries scripts, not application binaries. The initial recipe is a
trust input. Neither a release server nor its manifest selects signing trust.
The complete publisher-signed application, running instances and public publication
remain separate from the focused installed-Update implementation described below.

The native CI rehearsal uses real `choco pack/install/upgrade/uninstall` with a
private local feed, loopback HTTPS and disposable certificates. Its applications
are inert fixtures; it does not open a user's database.

References: [script packages](https://docs.chocolatey.org/en-us/guides/create/create-script-package/),
[version normalization](https://docs.chocolatey.org/en-us/choco/features/version-number-normalization/).

The focused rehearsal passed on 2026-10-22 with Chocolatey 2.7.4: two locally
packed versions, installation, rejected truncated upgrade with the old package
preserved, successful upgrade, uninstall, reinstall and another uninstall.
See [the lifecycle checkpoint](../../../../docs/design/platforms/personal-desktop-lifecycle.md)
for exact source/run coordinates and the remaining running-Core checks.

The revision-aware lifecycle passed on 2026-10-24 at Core source
`15fd6b312cc71a873f26d85635c5c69b017e8ddb` in
[private Actions run 40052980235](https://github.com/branespaceai/branespace/actions/runs/40052980235).
The Windows job took 3 minutes 15 seconds. Three packed versions covered initial
installation, a refused truncated download preserving the installed version,
a Core-version upgrade, an upgrade of only the package revision, explicit removal,
reinstall and another removal. The native owner published the exact revised inert
application, while Chocolatey recorded the matching package version. The job used
disposable signing identities and opened no instance. The 24 focused Python
recipe/update-selection tests and repository structure checks also passed.


A separate issued-identity feasibility check on 2026-10-24 proved the standard
NuGet package-signing route: CodeSignTool signed one inert file-only package;
Microsoft's native verifier checked the pinned author and timestamp; Chocolatey
2.7.4 installed and removed it in an isolated standard-user directory. The
native verifier also rejected a different signer, changed contents and unsigned
input. See [the signing record](https://github.com/branespaceai/branespace/blob/8392d9d843e7068c8cb29391ba39e10779a22427/tools/web_shell/windows/signing/README.md#native-nuget-feasibility).
This does not establish automatic Chocolatey verification of signer pins or
complete the application Update path. That feasibility check preceded bundling
the verifier in Chocolatey-owned applications.

The package-admission helper reads no recipe code. It requires the reviewed
package digest/size, a native NuGet author signature with an allowed certificate
and timestamp, the exact package version, and the existing payload manifest's
Core version and compatibility selection. It rejects additional scripts,
dependencies, ambiguous ZIP names/JSON/XML and changed contents. It retains a
read-only file handle for the caller through subsequent package use. The caller
must protect the verifier, its configuration and staging directory; this helper
is not a filesystem or administrator isolation boundary. The fixed verifier runs
with an explicit environment so inherited CLR startup hooks and credentials do
not reach it.

Chocolatey-owned application assembly requires `--nuget-package` pointing to the
fixed NuGet.CommandLine 7.9.0 package. Assembly checks its exact digest and captures
only the verifier and unchanged upstream notices. Payload validation binds those
files too. Direct installations do not include this verifier.

The installed Update command derives the package path from the reviewed release:
`/downloads/windows/<channel>/<version>/x86_64/<revision>/chocolatey/branespace.<package-version>.nupkg`.
The selected digest covers that signed recipe. Its embedded `payload.json` then
selects the adjacent native payload files. Before invoking Chocolatey, the updater
authenticates the recipe, catalog, installer and archive, and checks the candidate's
unchanged distribution policy. It uses the machine-selected Chocolatey installation
only if its local NTFS tree is administrator-controlled, without reparse paths,
hard-linked files, named streams or ordinary-user write grants to code/configuration.
Chocolatey's native writable-log permission is admitted only for log data with
protected directory names. Native `ProgramData` write rights on ancestor
directories are permitted while retained child handles keep the selected chain
nonempty and prevent relocation; the manager directory and its code retain the
stricter rule. The updater never repairs manager permissions or falls back to a command found on the user's PATH.

The manager receives one exact local package source and version, with dependencies
and remembered arguments disabled. A process-only `BRANESPACE_UPDATE_INPUTS`
handoff carries the two verified local paths into the recipe. Both sides require
the fixed `Program Files/Branespace` application path; a moved copy cannot change
the manager inventory. The handoff contains no command or signing authority and is not saved as a package parameter. The recipe
copies and authenticates those payload bytes again through the existing bootstrap,
avoiding a second network download. Success requires both the exact manager
inventory and the selected installed distribution. An uncertain transaction is
retained for inspection, without killing or repeating it.

This remains R&D. The later checkpoint below records the full signed application
and hosted running-instance cycle. Public Chocolatey publication and final release
qualification remain separate owner decisions.

The combined admission and existing Chocolatey lifecycle passed on 2026-10-24 at
`80a6a74c0745f4adcf78d43409d5fbe6c6916f47` in
[private Actions run 40057463127](https://github.com/branespaceai/branespace/actions/runs/40057463127).
The Windows job took 3 minutes 24 seconds. One recipe signed with the existing
disposable CI identity passed native author/timestamp verification and exact
release admission while its input handle prevented writes. Wrong digest, signer,
unsigned input, revision and compatibility were refused. The actual Chocolatey
lifecycle then passed installation, download refusal, both version/revision
upgrades, removal and reinstallation with inert application fixtures.

The local Python run completed 35 focused tests with one expected PowerShell-dependent
skip. Native metadata checks independently rejected dependencies, extra scripts,
case aliases, mismatched release fields, duplicate JSON keys and XML DTDs. The
fixed public Microsoft package also confirmed that its repository and timestamp
certificates cannot satisfy the author pin. No production signature was requested
by these checks. These results establish this admission slice, not the remaining
installed Update handoff or full publisher-signed application rehearsal.

All seven standalone native NuGet regression cases passed on the standard-user
Windows VM, including the author allowlist, timestamp/repository substitutions,
unsigned bytes and modified package contents. The fixture explicitly loads the
framework compression assemblies so it also works in a fresh PowerShell process.

The installed Update connection passed on 2026-10-24 at
`5e2fd400bf6fd1491c3e66e19427d1a9b5c980c2` in
[private Actions run 40062597198](https://github.com/branespaceai/branespace/actions/runs/40062597198).
The Windows job took 3 minutes 27 seconds. It installed the first inert application,
refused a truncated manual upgrade while retaining the old version, refused a
changed reviewed recipe before manager dispatch, then completed both Core-version
and package-revision updates through the installed updater. The fixture confirmed
that each update downloaded the native payload only once. Exact manager inventory,
installed distribution, previous-release retention, removal and reinstallation
all passed. Nine native manager permission/path checks passed as well.

Two focused probes resolved the integration refusals before that successful run:
normal `ProgramData` ancestor permissions are compatible with the retained
nonempty directory chain, and the cleared child environment needs a native-derived
`SystemDrive` so Windows can resolve the shared application-data directory. The
hosted preflight now compares the fixed child inventory query with Chocolatey's
normal query and refuses a mismatch. No inherited credentials or startup hooks
were restored. Local checks ran 52 focused Python tests with two expected native
platform skips; Ruff and repository structure checks passed. No production
signature, user instance, database, public upload or release qualification was
part of this rehearsal. Hosted owner-specific delivery, the full signed application
and running-instance repair across the native installer and Chocolatey inventory
remain separate work.


## Preparing hosted package bytes

`observe.ps1` supplies a bounded native observation for the website's offline
release preparer. Run it in an operator-controlled Windows release workspace:

```powershell
./tools/web_shell/windows/chocolatey/observe.ps1 `
  -Package $SignedPackage -ExpectedSha256 $SelectedPackageSha256 `
  -ExpectedBytes $SelectedPackageBytes -ExpectedVersion $CoreVersion `
  -ExpectedRevision $Revision -ExpectedCompatibilitySha256 $CompatibilitySha256 `
  -AllowedSignerSha256 $AllowedPins -Verifier $PinnedNugetExe -Config $EmptyNugetConfig
```

The verifier must be the fixed NuGet.CommandLine 7.9.0 executable already used
by package admission. The configuration is the exact UTF-8, no-BOM text used by
the updater: `<?xml version="1.0" encoding="utf-8"?><configuration><packageSources><clear /></packageSources></configuration>`.
The caller protects these paths throughout the check. The tool holds the verifier,
configuration and package read-only, checks native author/timestamp admission, and
returns the hashes of the embedded manifest and bootstrap while retaining the
package handle. It never runs a recipe or installs an application.

Save its result as UTF-8 JSON without a BOM. The web preparer requires that result
and the full payload observation from `tools/web_shell/delivery/verify_windows.ps1`,
with the same owner-selected certificate pins. It matches final bytes and checks
that the embedded bootstrap points to the exact staging `/chocolatey` directory.
It publishes no standalone bootstrap for that owner. JSON observations do not
replace native verification when an installer later acquires the package.

The CI observation probe uses a disposable signed recipe and inert application
payload, then retains only those inputs and non-secret observations as a private
seven-day artifact. It requests no publisher signature or public upload. The
POSIX publisher can use those bytes to rehearse its actual CLI independently of
native application execution.


The native publishing-observation rehearsal passed at Core
`db31d98dac39d6decba669ecea09365400f2fdeb` in
[private Actions run 40064427758](https://github.com/branespaceai/branespace/actions/runs/40064427758).
The Windows job took 5 minutes 34 seconds, including the existing Chocolatey
installation/update/removal rehearsal. The observation check verified the signed
recipe and embedded inputs and refused changed package digest/size, another
verifier and changed configuration. It used disposable CI identities, with no
publisher signatures requested.

Web source `8b6665b7aeb955e8717ebcb2b6f7826a72d49620` consumed those actual
native observations and signed files through its preparation CLI. Its resulting
five-file plan passed the batch planner and local R2 GET/HEAD delivery, with no
standalone Chocolatey bootstrap route. All 76 focused preparation/advisory tests,
Site typecheck, three native PowerShell parses and Core repository structure
checks passed. A separate Web-producer/Core-selector check preserved owner
selection and signing policy, rejected the wrong Windows host kind, and offered
no update for an equal release.

The first observation fixture incorrectly used Microsoft's NuGet packer for a
Chocolatey nuspec. The native refusal was retained; Chocolatey's own packer
succeeded on the same retained recipe before the corrected integrated run.
This correction affects the fixture only. Evidence is retained under
`/private/tmp/brane-chocolatey-update-20261024`, including
`native-hosting-composition.json`, `native-hosting-r2-result.json` and
`index-composition-result.json`. No Worker was deployed, and no release map or payload was uploaded to
Cloudflare. The full publisher-signed application, running-instance recovery
and release qualification remain separate.

## Full application rehearsal

On 2026-10-24, the issued-identity catalog and complete recipe passed independent
native verification on the Windows Server 2025 VM. Chocolatey 2.7.4 installed the
95,467,332-byte full application from an exact private local feed and authenticated
payload handoff. Both native completion and manager inventory confirmed
`0.1.0-rc0001r0001`; the installed distribution retained the Chocolatey owner,
staging origin, revision 1 and owner-selected signer. No instance was created by
installation.

CodexBuddy then initialized a fresh disposable SQLite instance and registered it
through the installed application's ordinary-user service management. Its actual
Core answered the runtime control request, Task Scheduler reported one running
instance, and the stable loopback origin served the real built Web Shell HTML.
The application files were unchanged; no fixture module or replacement Shell was
injected. This checks startup of a prepared test instance, not interactive browser
pairing or client-Windows qualification.

Evidence is retained under `/private/tmp/brane-chocolatey-build-20261024`, including
`install-application.stdout`, `start-owner.stdout`, the signed artifacts and native
observations. The Web offline preparer accepted these exact bytes, and the private
staging R2 upload verified all five objects. The Site's exact source regression and
[staging deployment](https://github.com/branespaceai/branespace_web/actions/runs/40069795578)
passed at `534f1109fe7c77a64589b90e31ef50eeee14c4ef`, preserving the empty download
catalog. The upload did not activate download routes.

The separately authenticated revision-2 catalog and recipe passed native
verification, but its first running-instance upgrade stopped at the native
`stop-and-backup` phase. Chocolatey retained revision 1, the original application
remained installed, and the private storage binding was unchanged. The owner
record remained `stopping`; its task subsequently became idle. The protected
update hold and original attempt were retained for diagnosis, without replaying
the operation. This is a failed integrated rehearsal, not upgrade conformance.
The failure logs and read-only state/timing observations are in the evidence
directory above. Running-instance upgrade, explicit recovery, complete package
removal and release qualification remain open.

## Full application staging checkpoint — 2026-10-24

The complete revision-2 payload and signed `0.1.0-rc0001r0002` recipe passed
independent native verification and are active at the staging Site's Chocolatey
prefix. Recipe signing run `40100643507` reused the existing payload/catalog;
no application rebuild or native re-signing was needed. The five direct-download
paths remain active alongside the five Chocolatey paths.

A fresh real Chocolatey revision-1 install and ordinary-account Core/Shell
startup passed. The installed updater selected and downloaded the exact signed
revision-2 offer. Its first attempt cancelled during native preparation when the
VM had about 82 MB free for a roughly 290 MB second candidate tree. The original
service, package, task, origin and storage binding remained unchanged. Read-only
candidate preflight passed; no installed-application hold remained.

A completed inactive fixture was archived to the Mac with verified file hashes
before its VM copy was removed. A fresh attempt started with 1.28 GB free. NetBird
lost login during observation; after reauthentication, the saved receipt confirmed
successful completion in 239.278 seconds, without replaying either attempt.

Update `be0ed834-165e-4a93-8e6b-1225e2ff6c90` published revision 2 and restarted
the real Core/Shell. Ordinary-account verification confirmed the original task
definition, installation identity, origin and selected storage identity, plus a
new runtime generation and completed private/registration records.

Normal Chocolatey uninstall then used the vendor uninstaller while the instance
was running. It completed in 36.985 seconds, leaving no installed package,
application, task, public consumer registry or application hold. A final check as
the ordinary owner confirmed that private instance metadata, storage binding and
the nonempty database remained. The administrator did not open that private data.

This completes the scoped full application install, hosted installed Update and
normal manager-removal cycle. Receipts and diagnostics are under
`/private/tmp/brane-choco-complete-20261024`. This remains R&D; final release
qualification and public package-feed publication are outside this goal.
