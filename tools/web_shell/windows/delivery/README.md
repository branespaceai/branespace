# Windows PowerShell delivery — R&D

The renderer produces a self-contained Windows PowerShell 5.1 script for one
explicit release. Python runs during release preparation; the destination machine
uses PowerShell and the signed native installer. The application carries its own
Python runtime.

Inspect the required release-preparation arguments with:

```text
python -B -m tools.web_shell.windows.delivery.render --help
```

Supply the staging or production channel, canonical HTTPS release directory,
exact version, `x86_64` architecture, compatibility SHA-256, archive SHA-256 and
byte count, and one or more allowed signing-certificate SHA-256 fingerprints.
For production x64, pass `--production-archive` with the selected `application.zip`.
The renderer verifies the archive and compatibility record, then embeds the same
Windows client bounds and optional Server Desktop Experience builds as Setup.
The output path must be new. The renderer does not build, sign, publish or execute
a payload. These coordinates and signing pins come from the release owner;
a downloaded manifest or update index cannot select them.

For a public release, sign the exact direct script with the selected publisher
and a trusted timestamp. Retain the independent original, the signed file, and
the native observation from `../signing/verify_bootstrap.ps1`. It checks both
independently selected SHA-256 digests, the complete original bytes, the appended
signature block, Windows Authenticode, the timestamp and the publisher pin.
The website serves these signed bytes on the versioned route and `/install.ps1`.
The generated Chocolatey script is verified within its separately signed package.

Use the [public Windows instructions](../../../../README.md#install) to download
and check the signed script from an administrator, 64-bit Windows PowerShell
window. After authenticating the local release script, run it under the host's
applicable policy:

```powershell
& .\install.ps1
```

The default application path is the operating system's Program Files directory
plus `Branespace`. `-ApplicationDirectory` selects another absolute application
path, subject to the native installer's protected-path checks. `-PayloadDirectory`
selects an already acquired directory containing `payload.json`, `payload.cat`,
`application.zip` and `BranespaceInstaller.exe`; it copies and verifies those four
inputs through the same path used for downloads. This is the integration point
for offline preparation and the Chocolatey recipe.

Setup and the PowerShell installer (also used by Chocolatey) check the system
copy of `MSVCP140.dll` before a new installation or ordinary update. The
packaged vector index requires a compatible Microsoft Visual C++ v14 runtime.
Branespace checks for version 14.44.35228 or later. If prompted, install,
update or repair Microsoft's redistributable for
[x64](https://aka.ms/vc14/vc_redist.x64.exe) or
[ARM64](https://aka.ms/vc14/vc_redist.arm64.exe), then run the installer again.
Restart Windows if prompted. For an offline PC, transfer Microsoft's installer
separately. Repairing an interrupted update and removing Branespace remain
available. Setup warns if the runtime still needs attention after repair.

The new native installer also checks the runtime before changing application
files, including when an older Direct updater calls it. The build 18 ARM64
updater rejects ARM64 manifests before that step. To upgrade that Direct
installation, use the new signed ARM64 installer from the
[Windows download page](https://branespace.ai/get-started?platform=windows).
Keep the existing installation and workspace.

HTTPS acquisition streams bounded chunks into a fresh protected Program Files
workspace. Redirects, incomplete or oversized inputs fail before installer
execution. The bootstrap sends no application credentials or cookies. It verifies
the signed catalog, installer, complete file hashes and exact release selection,
then retains native read handles while the native installer runs. The existing
native command independently verifies and retains its own payload inputs.
The verifier's observation includes the SHA-256 of its held manifest and signed
catalog, so staging preparation can compare the final files with that exact
observation. The JSON observation is preparation metadata, not independent proof
of a signature or authorization to execute reopened files.

An absent application selects first installation; an existing application selects
the normal update coordinator. The native command remains responsible for the
actual application state, pending operations, account participants and database
admission. First installation creates application files and an empty startup
inventory. It creates no instance, database or startup task.

`-Action Uninstall` explicitly invokes the native removal coordinator. It acquires
and authenticates the same manifest, catalog and installer, retaining those inputs
while removal runs. It does not download or claim to verify the application
archive. Only the native removal owner can settle accounts and remove application
files; instance data is retained.

If PowerShell reports `phase=inventory`, the current request stopped before
replacing application files. A pending package record can belong to an update
or a removal. The lock file normally exists while the installer is idle.
Run `.\install.ps1 -Action Status` with a bootstrap that offers Status. This
works from ordinary 64-bit Windows PowerShell, including while offline. For
earlier bootstraps the same read-only report is available from the source
checkout as `.\tools\web_shell\windows\delivery\inspect_pending.ps1`.
Pass the original `-ApplicationDirectory` for a custom installation.

Run the direct installer in an administrator PowerShell window. If it finds a
recognized interrupted update, it shows the build involved. Press **Y** to
finish it. If you downloaded a newer build, the prompt names both builds and
the installer continues to the new one in the same window. For unattended use,
make that choice on the command line.

```powershell
.\install.ps1 -Resume
```

To finish only the interrupted update, use `-Action Repair`. The installer
finds the request ID. For an earlier official Intel/AMD release it reads the
archive hash and size from that release's signed installer and verifies the
original package. For offline use, place the original signed `install.ps1`
beside its package files and pass that directory with `-PayloadDirectory`.
Private distributions can use their original installer and request ID.

The native installer checks the original protected update record. A newer
update starts only after the original request reports completion and the
installed distribution still matches. Each update has its own receipt.
A missing or contradictory journal and recovery after file completion still
require the native owner's separate inspection or repair.

Confirmed success removes the bootstrap's acquired files and empty
workspace. Failures preserve that attempt's files and request ID. A timed-out
native process may still be running: observation does not kill it, repeat the
operation or undo its effects. Inspect that attempt before deciding what to do
next. Native worker and previous-application trees have their own lifecycle and
are not removed by this bootstrap.

During private application preparation, the optional `--distribution` argument
to `tools.web_shell.windows.preparation.desktop_entry` selects a local JSON file
with exactly `origin`, `channel`, `track`, `installation_owner`, `revision` and
`signer_sha256`. Use the installation owner's HTTPS origin, `staging` or
`production`, `stable` or `preview`, `direct` or `chocolatey`, a positive revision
up to 9999, and one to eight unique lowercase certificate SHA-256 fingerprints.
These public certificate fingerprints are not private signing keys. They must
come from the owner's trust policy, never from a downloaded index.

Preparation derives the version, architecture and compatibility hash from the
already prepared Windows x64 release and writes protected `distribution.json`
before the application is sealed. Missing configuration leaves update discovery
unconfigured. Missing, malformed or repeated signer pins make a configured
Windows installation fail its check before network access. Changing any protected
distribution input, including signer pins, invalidates an earlier update proposal.
Preparation never overwrites a different existing selection.

The direct Windows advisory offer selects the exact bounded `payload.json` bytes;
that manifest binds the complete archive and native installer. Chocolatey offers
select the signed recipe instead; its embedded manifest selects a separate payload
whose authenticated installation owner is `chocolatey`. See the
[Chocolatey update path](../chocolatey/README.md) for acquisition and manager handoff. Site preparation checks
those file hashes and requires all five immutable download routes before it can
prepare an index. This does not replace Authenticode.

Configured preparation also writes `desktop/update.ps1` before sealing the app.
The Windows desktop offers an explicit Update after a successful check. It
rechecks the proposal and requires an administrator-owned protected application
before invoking the installed updater through Windows' elevation broker. Only
closed release coordinates cross that handoff; the script and publisher policy
come from the installed application. No instance path or downloaded command is
passed to the administrator. A foreground workspace must first be stopped or
handed over to background startup. Cancelling approval keeps the window open.

The updater waits for the exact old desktop process to exit before acquisition.
It verifies the reviewed manifest bytes, native signatures and complete payload,
then checks that the candidate preserves the installed origin, track, owner and
signer policy and carries the reviewed version/revision/compatibility. Only then
does the existing native installer coordinate backup, replacement and restart.
The installer console displays the result and retains failed-attempt files.
Launching the updater is not a completion acknowledgement and never authorizes
an automatic retry. A changed signer requires an owner-controlled trust update.

The [focused Windows rehearsal](https://github.com/branespaceai/branespace/actions/runs/39911752942)
completed the installed updater against a disposable HTTPS release and the real
native installer. It also rejected changed settings, a changed desktop identity,
a changed manifest, and a signed candidate that changed the update policy.
It used an empty consumer inventory and did not exercise UAC or open an instance.

This remains R&D. A full desktop/UAC handoff rehearsal, the complete
Chocolatey running-instance workflow, full running-instance installer repair and
production release assembly/signing remain separate work. Focused Windows checks
use disposable certificates and inert application entries. The generated script
passes explicit repair after interrupted native publication with no registered
consumers, including refusal of a different original request. These checks are
not a qualified distribution or a running-instance recovery rehearsal.

`python -B -m tools.web_shell.windows.delivery.payload --help` describes the
native offline package-preparation step. It accepts a freshly assembled
application, its explicit compatibility digest, and the selected signed
installer's exact SHA-256. The bundled Core verifies the application first;
preparation then captures and validates the runtime/release binding, preserves
all ZIP directories, and reads back every archived file. The manifest is
written only after the archive and installer are complete. Existing output paths
are refused, and partial files remain available after failure.

Check `payload.json` against its independently approved SHA-256. Create a
version 2 Windows catalog over that one file and submit `payload.cat` for
[batch signing](../signing/README.md#preparing-the-files-for-one-batch).
Verify the returned publisher, timestamp and sole member's name and digest.
Recheck all four files with the native verifier before installation.
Package preparation creates no instance, performs no signing request and
supplies no release qualification.

The complete signed-application rehearsal at Core/Shell
`8d20b3fdc4365abc995615dde4a08098c27970f5` passed the offline payload route on
Windows Server 2025. It used the issued signing identity, all 9,125 application
files and 1,282 directories, the generated installer, and the real native
installation owner. Installation, ordinary-account verification, same-package
update, verification of the replacement, and explicit uninstall all passed.
The fixture had no registered consumers and created no instance. This check
does not claim an HTTPS download, running-instance update or release qualification.
The [signing run](https://github.com/branespaceai/branespace/actions/runs/40043113368)
and the [lifecycle checkpoint](../../../../docs/design/platforms/personal-desktop-lifecycle.md)
record the exact scope and retained diagnostics.
