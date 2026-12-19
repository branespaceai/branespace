# Windows native launcher candidates

## Download verification and shared application files

These are R&D components. The [PowerShell bootstrap](../delivery/README.md)
composes acquisition and the native command; the complete Chocolatey path remains
unfinished.
[Download verification](../../delivery/verify_windows.ps1) accepts an explicit
version, architecture, compatibility digest, archive digest/size and allowed
certificate fingerprints supplied by the trusted caller. Its four inputs are
`payload.json`, `payload.cat`, `application.zip` and `BranespaceInstaller.exe`.
Windows must validate the catalog and installer signatures. The catalog binds a
closed manifest, which binds the complete archive and installer hashes. A valid
signature alone cannot authorize different payload bytes or ambiguous metadata.
The verifier executes no payload. Its default result is an observation, not a
reusable permission to install files later reopened by name. The trusted
bootstrap uses `-RetainInputs` to keep native input handles live through dispatch
and must dispose that returned custody explicitly.

The application reader now also accepts a protected Administrators/SYSTEM-owned
tree with read/execute access for Users. It checks parent ownership and access,
file identities, reparse paths, hard links and alternate streams. Standard OS
parents may allow creation of unrelated siblings; they must not let ordinary
users replace existing path components or change their permissions. The Windows
servicing owner is admitted for OS parents only. Application contents use the
separate, exact protected application ACL. Private instances, credentials and
service records still require their existing current-user permissions.

The private workflow's `focused_check` input selects `windows-download` for
native signature checks and the bounded image-custody experiment, or
`windows-storage` for application files, private storage and lifecycle tests.
`linux-dnf` selects the Fedora package rehearsal; the default `all` runs normal
regression jobs. These options do not authorize release qualification. Tests use
disposable hosted VMs; the signing probe generates and removes its own test key.
Do not run those hosted-only probes on a personal or production Windows server.

Both native entrypoints now acquire an application-file handle before loading
Python. They reject unsafe private/shared input paths and a pending update,
including a pending name reached through a DOS short alias. The runtime never
clears that marker. The explicit child handle list retains the read lease in the
launcher and its direct interpreter child. Core/Shell, computer-worker and
isolated HTTPS child launches retain that same file identity through explicit
handle lists. Each spawn reasserts read-only sharing on the inherited object;
it does not reopen an application by pathname. Closing the parent's temporary
handle leaves the child's copy in force. Failed launch cleanup retains the
existing exact process receipt. The HTTPS child's Windows system directory
comes from the OS rather than copying the ambient environment. The complete
native command is described below; package-manager integration and interrupted
repair remain open.

The installer-only [native guard](../custody/application_guard.h) now acquires exclusive
write custody of both entry images before creating a protected pending record.
Initial installation reserves an absent application path before publication.
Explicit recovery can rejoin only the exact retained request, including the gap
where application files are absent. Normal close or controller loss leaves the
record in place. Separate admitted initial/update completion operations archive
that exact record only after their file and owner requirements are met.
Malformed records, additional streams, reparse paths and ordinary-user-owned
application paths are rejected. This code is excluded from ordinary runtime builds.

The [focused Windows run](https://github.com/branespaceai/branespace/actions/runs/39509552719)
passed these guard scenarios and the existing acquisition, relocation and
launcher checks. It exercised disposable hosted fixtures, not a complete signed
application update. The shared consumer inventory below is now implemented. The native installer
still needs complete Chocolatey integration, interrupted repair, uninstall and
application assembly/signing. The running-instance workflow must also pass its
integrated rehearsal before qualification.

## Native installation command

`BranespaceInstaller.exe` composes the existing native first-install and normal
update owners. Build its unsigned x64 image on a Windows machine with Visual C:

```powershell
& ./tools/web_shell/windows/preparation/installer.ps1 -OutputDirectory C:\absolute\fresh-build
```

The build records its source hashes and executable digest, requests administrator
execution and embeds the fixed extraction worker. It downloads, signs and installs
nothing. Signing and the adjacent authenticated payload must be prepared before
this command can install an application. This remains R&D tooling.

The trusted bootstrap calls the following closed interface after verifying the
installer. The interface accepts up to eight separate certificate-pin arguments:

```text
BranespaceInstaller.exe install|update APPLICATION REQUEST_ID VERSION ARCHITECTURE COMPATIBILITY_SHA256 ARCHIVE_SHA256 ARCHIVE_BYTES SIGNER_SHA256 [SIGNER_SHA256 ...]
```

The installer derives its payload directory from its own executable; callers
cannot substitute another payload path or supply a command to execute. It verifies
and retains the adjacent signed catalog, manifest and complete payload using the
explicit selection and pins. The application must have the appropriate protected
absent/installed state and be separate from that payload directory. `install`
creates application files and an empty public startup inventory only. `update`
derives a fresh worker tree from the application path and request ID, then runs
the existing all-account preparation, settled stop, file publication, selected
storage admission, registration and completion sequence. Ordinary participants
retain authority over their own instances and databases.

Exit zero follows `installation-complete` or `update-complete`. Invalid arguments
return 64; rejected input locations or authentication return 65; an incomplete
operation returns 75 with its request ID and fixed phase name. Pre-reservation
preparation can request cooperative cancellation. Later uncertainty retains the
existing native/private evidence and never automatically replays, reverses or
kills the operation. Worker and previous application trees remain available for
inspection; this command does not implement interrupted repair or uninstall.
The [PowerShell bootstrap](../delivery/README.md) calls this command with retained
verified inputs. Chocolatey orchestration and final release assembly remain separate.

## Shared startup registrations

The [native inventory](../custody/consumer_registry.h) records each ordinary
Windows account's startup registration without exposing its home, commands or
instance data. Records bind the native account SID, registration and installation
identities, exact selection/task-definition digests, and an explicit
`preparing`, `active` or `retiring` state. The installer creates the protected
registry; an ordinary account can publish or retire only its own records.
Incomplete records prevent coordination, and an installer snapshot holds the
inventory lock until its caller releases it. A snapshot proves neither runtime
settlement nor permission to replace application files.

The actual `Branespace.exe` exposes a closed `--branespace-package-consumers`
pipe interface before loading Python. It retains native application custody,
checks the process SID, bounds the request and requires exact EOF before a
mutation. Installer-only initialization and enumeration are absent from this
runtime build. Python's `SharedPackageRegistration` uses that interface; ordinary
startup requires the exact active record. Task Scheduler still verifies its own
XML and security descriptor independently of the public record's digest.

The [native client rehearsal](https://github.com/branespaceai/branespace/actions/runs/39515030665)
passed with two disposable ordinary accounts. It exercised the actual launcher
and Python adapter, owner isolation, exact transitions, malformed/truncated/extra
pipe bytes, pending-update refusal and retained partial records. It created no
instance or database. This covers the registration component; the native command
composes its subsequent update phases. Full Windows delivery remains open.

Private inspection now checks saved selections against native Task Scheduler
XML/security and includes hidden and disabled registrations when finding orphans.
The same-user package matcher derives its SID directly from the Windows process
token and matches exact public records without launching an application entry or
reopening the shared registry. It retains the private registration/operator locks;
this is inspection only, not an update or storage-admission endpoint.

The [held-inventory rehearsal](https://github.com/branespaceai/branespace/actions/runs/39518633683)
passed under both fresh ordinary accounts while the elevated fixture held the
registry and both application entry images. Changed owner/selection/state and
duplicate or missing records were refused; private drift, orphan and missing-task
checks passed too. Explicit loading of the OS PowerShell utility module avoids a
cold-account command-discovery stall seen before Task Scheduler was contacted.
The complete Windows workflow still needs its running-task update rehearsal and
explicit interrupted repair.

## Personal-service entry

This is an **unqualified R&D candidate**. The Windows task adapter derives
this launcher from the selected application's `runtime/python.exe` and passes
only `--home`.

On 2026-10-20 the owner completed a disposable rehearsal in CodexBuddy's own
non-administrator Windows Server 2025 desktop. Task Scheduler demand start and
an actual sign-out/sign-in both started a console-free runner with real Core and
Shell children. Both starts stopped cooperatively; the final check removed the
exact test task and retained the instance data. Six native task regressions also
passed, including hidden-task counting and rejection of a duplicate start or
removal while running.

The [login rehearsal checkpoint](../../../../docs/design/platforms/personal-desktop-lifecycle.md#rd-checkpoint-ordinary-windows-sign-in-starts-core-and-shell-2026-10-20)
records the evidence and limits. The fixture used the corrected task script in
its driver and retained synthetic application-admission and HTML inputs. It did
not qualify a signed Windows package or exercise a server reboot. The older
preparation checkpoints below describe their original scope; signed shared
installation, Chocolatey updates and release qualification remain separate.

The intended application layout is:

```text
application/
  bin/BranespaceService.exe
  runtime/python.exe
```

The launcher accepts only `--home <instance path>`. It resolves the interpreter
relative to its own fixed application position and launches precisely:

```text
runtime/python.exe -I -B -m branespace shell service run --home <instance path>
```

There is no shell, PATH lookup, arbitrary command, browser action, task
registration or database initialization in the launcher. The existing runner
still owns exact release/installation admission, runtime exclusion, known-failure
holds and shutdown. The wrapper waits for that process and propagates its exit
status. The task adapter compares this fixed action with the selected
application/interpreter without a new executable setting or selection schema.
Publish/start read both images through the Windows application reader;
its ACL, reparse, hard-link and stream checks remain in force. The bounded image
header check is not publisher authentication. Inspect/stop/remove retain exact
task-definition verification but need no application-file read, so a damaged
entrypoint does not prevent retirement of its registration.

A GUI-subsystem entry plus `CREATE_NO_WINDOW` avoids relying on Task Scheduler's
`Hidden` preference or treating `pythonw.exe` as the already selected interpreter.
The explicit handle list passes a NUL standard-stream handle and the read-only
application lease. An unnamed,
non-inheritable kill-on-close job is assigned at process creation, before the
child runs. Its purpose is parent-loss cleanup, not sandboxing. Abrupt termination
cannot establish effect settlement or authorize retry. Normal Stop must continue
through the existing cooperative Core controls.

The current launcher was cross-compiled with Debian's MinGW-w64 GCC 14.2.0
and headers 12.0.0 in an offline disposable container. A separate private build
directory contained the captured source, resource and manifest inputs. The
service build commands are:

```sh
x86_64-w64-mingw32-windres BranespaceService.rc -O coff -o manifest.o
x86_64-w64-mingw32-gcc -std=c11 -Wall -Wextra -Werror -Wconversion -O2 -static-libgcc -municode -mwindows BranespaceService.c application_lease.c application_files.c manifest.o -lshell32 -ladvapi32 -Wl,--dynamicbase,--nxcompat,--high-entropy-va,--no-insert-timestamp -o BranespaceService.exe
x86_64-w64-mingw32-objdump -p BranespaceService.exe
```

The inspected x64 image has GUI subsystem 2, NX, dynamic-base and high-entropy
address flags. The original image imported `KERNEL32.dll`, `msvcrt.dll` and
`SHELL32.dll`.
Its embedded manifest requests `asInvoker`, without UIAccess. The current
application-custody build also imports `ADVAPI32.dll` for token and ACL checks.
These facts are build evidence, not proof of Windows behavior or publisher authentication.
The current-user task rehearsal is recorded above. Complete shared installation,
GUI onboarding qualification, Windows signing, legal notices, other architectures
and release qualification remain open. No system compiler is needed by the
eventual end user; the build toolchain and its redistribution obligations remain
packaging inputs to review.

The portable C encoder test runs via:

```sh
python -B -m unittest tests.unit.release.web_shell_delivery.windows.test_windows_quiet_launcher -v
```

Five additional tests require Windows and an explicitly supplied fixture bundle
through `BRANESPACE_QUIET_LAUNCHER_FIXTURES`. The bundle contains the launcher,
`quiet_probe.c` compiled as `QuietProbe.exe`, `quiet_arguments.c` compiled as
`QuietArguments.exe`, and a manifest with their exact hashes plus the Python
test-source hash. The test copies the synthetic probe to `runtime/python.exe` in
a disposable directory; it never imports Core. Cases cover native argv decoding,
a positive console-attached control, a console-free child, waiting/exit status,
launcher-loss cleanup of child and grandchild, and rejected arguments/layouts.
All five passed on Windows Server 2025 on 2026-10-16 under the dedicated
CodexBuddy account (six tests discovered, portable compiler case skipped, exit 0).
The verified fixture ZIP SHA-256 was
`996e51b6a863d137d557ff895765f3720a51b2cad401d41770eb85975be84266`.
The first PowerShell harness aborted on unittest stderr; the successful run used
`Start-Process` with separate output/error files. Results and the native stderr
log hash were read back through Jump Desktop; the log remains on the VM:
`328f53f8de6e6920e719f758d834ca83bc7064fb956340bd2a5003dc899fd289`.
No fixture launcher/probe processes remained after the tests. This does not
establish installed service behavior, normal Core settlement or login/reboot
recovery. The account's shell was inside an Administrator desktop, so its own
interactive-login task test still requires a full CodexBuddy desktop session.

The successful Windows invocation used the prepared private runtime:

```powershell
$probeDir = Join-Path $env:USERPROFILE 'branespace-rnd\quiet-launcher-native-20261016'
$probePython = Join-Path $env:USERPROFILE 'branespace-rnd\application-build-20261016\relocated payload with spaces\runtime\python.exe'
$probeScript = Join-Path $probeDir 'tests\unit\release\web_shell_delivery\test_windows_quiet_launcher.py'
$env:BRANESPACE_QUIET_LAUNCHER_FIXTURES = $probeDir
$probeProcess = Start-Process -FilePath $probePython -ArgumentList @('-I','-B',('"' + $probeScript + '"'),'-v') -NoNewWindow -Wait -PassThru -RedirectStandardOutput (Join-Path $probeDir 'attempt2.stdout.log') -RedirectStandardError (Join-Path $probeDir 'attempt2.stderr.log')
Get-Content (Join-Path $probeDir 'attempt2.stderr.log')
Write-Output ('BRANESPACE_QUIET_PROBE_EXIT=' + $probeProcess.ExitCode)
```

Primary API references: [process creation flags](https://learn.microsoft.com/en-us/windows/win32/procthread/process-creation-flags),
[explicit handles and atomic job assignment](https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-updateprocthreadattribute),
and [job lifetime semantics](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects).


## Automated preparation

The R&D preparation command captures the native sources, resources and manifest,
plus its own Python source, compiles in a new private workspace, inspects the actual image
and publishes `BranespaceService.exe` with `preparation.json` into a separate new
directory. Run from the repository root on the Linux builder with the distribution's
`/usr/bin/x86_64-w64-mingw32-{gcc,windres,objdump}` installed:

```sh
mkdir -m 700 /tmp/branespace-launcher-rnd
python -B -m tools.web_shell.windows.preparation.launcher \
  --workspace /tmp/branespace-launcher-rnd/build \
  --output /tmp/branespace-launcher-rnd/prepared
```

The command downloads nothing and runs no Windows executable. It records source
hashes, compiler version observations, the executable hash and inspected image
facts. The record expressly remains unsigned, ineligible for publication and
unqualified; it is not a complete toolchain lock or an application release.
Each compiler/inspection step has a deadline of at most 120 seconds. Progress,
logs and source copies stay in the workspace. An existing output is never replaced;
failed or unconfirmed publication preserves evidence for inspection rather than
retrying or reporting success.

Checks require the x64 GUI image, the expected address/protection flags, exactly
the declared system imports and one embedded type-24, ID-1 manifest matching
the captured input. Its manifest must request `asInvoker` without UI access.
These are checks of a locally built image under the
[PE format](https://learn.microsoft.com/en-us/windows/win32/debug/pe-format) and
[application manifest](https://learn.microsoft.com/en-us/windows/win32/sbscs/application-manifests)
formats, not publisher authentication or proof of Windows execution.

On 2026-10-16 the actual offline preparation command produced 129,597 bytes with
SHA-256 `dbd21a940d9d70cd6bc80af65c034d59aacc8f56c439f1af6cd5ce794d3a1f37`,
byte-for-byte identical to the previously native-tested launcher above. The final
preparation-record digest was
`bc3f1f9ee53140edacec3dceb55cbdf1c7c3547ce7c74c1a5c4b7c0bacb39fdd`.
The ten new preparation tests passed on macOS and the actual Linux builder. The
combined local command also passed the existing portable encoder case, with five
Windows-only cases skipped:

```sh
python -B -m unittest tests.unit.release.web_shell_delivery.windows.test_windows_launcher_build tests.unit.release.web_shell_delivery.windows.test_windows_quiet_launcher -q
```

Two real CLI failure probes passed: a destination conflict preserved every output
byte, and an injected compiler failure retained its diagnostic log and failed
progress record while publishing no output. The copied source was restored after
that disposable failure. A review correction also rejects an invalid manifest root
or version. Evidence remains under
`/private/tmp/branespace-windows-launcher-command-20261016/native`; the owned
builder was stopped. This step did not exercise a new Windows process, Task
Scheduler, complete application assembly, signing, login or reboot.


## Native window preparation

The Windows R&D window now shares its presentation with Linux. It uses the
prepared `runtime/pythonw.exe` only for Tk; every Core lifecycle command still
selects `runtime/python.exe -I -B -m branespace shell desktop ...`. Commands
receive a closed environment derived from the current Windows user and system
folders, with `CREATE_NO_WINDOW` and no inherited standard input. The existing
exact release, storage, service and browser checks remain authoritative.

In a Windows source checkout, prepare a fresh `desktop` directory inside the
already prepared **private, disposable** application:

```powershell
python -B -m tools.web_shell.windows.preparation.desktop_entry --application C:\path\to\disposable-app
& 'C:\path\to\disposable-app\runtime\pythonw.exe' -I -B 'C:\path\to\disposable-app\desktop\desktop_ui.py' --resources 'C:\path\to\disposable-app'
```

The preparation command copies the shared UI and records source/interpreter
hashes. It checks existing private Windows file custody and refuses an existing
`desktop` directory; partial preparation is preserved for inspection. These
hashes and image-header checks do not authenticate a publisher. The command
does not assemble the remaining application, create shortcuts, register startup
or launch anything. The explicit second command needs the complete application,
including its existing release files and starter catalog.

The window stores only the explicitly chosen instance path, through the
existing protected Windows operational-file reader/writer. A missing preference
is different from invalid or inaccessible custody; the latter asks for an
explicit choice. It never chooses a database or reads conversation credentials.
Windows Stop/Close use the existing cooperative control command, because
`Popen.terminate()` there would force termination. Close waits for both a stopped
reply and the owned launcher to exit; an unconfirmed shutdown keeps the window
open and is not retried. A running registered service survives closing the window.

The bounded command reader uses Python 3.14's
[nonblocking pipe support](https://docs.python.org/3.14/library/os.html#os.set_blocking),
retaining the 8 KiB reply bound and finite deadline. Local adaptation tests and
Linux Tk regression tests pass. Native Windows pipe, window, complete app,
onboarding, task handoff and login/reboot checks are still pending; this is not
an operational or qualified Windows distribution.


## Graphical application entry

`Branespace.exe` is the separate R&D entry for the existing native window. It
belongs at `application/bin/Branespace.exe` beside the service launcher. It
resolves `runtime/pythonw.exe` and `desktop/desktop_ui.py` from that fixed layout,
then invokes only:

```text
runtime/pythonw.exe -I -B desktop/desktop_ui.py --resources application [--home instance]
```

The actual arguments are absolute paths. The window entry accepts no arguments or
one `--home` value; the separate inventory interface is described above. Neither
accepts another executable, script, resource root or shell command. Drive-local application paths, Unicode, spaces and trailing
backslashes are handled by the bounded argument encoder. Unsupported layouts,
extra options and overlong commands fail without truncation. Core commands from
the window continue to use `python.exe`; startup/task selection is unchanged.

Prepare this separate executable on the same Linux MinGW builder:

```sh
python -B -m tools.web_shell.windows.preparation.launcher \
  --entrypoint desktop \
  --workspace /tmp/branespace-launcher-rnd/desktop-build \
  --output /tmp/branespace-launcher-rnd/desktop-prepared
```

The builder captures the launcher, inventory and custody sources, resource and
manifest inputs, and preparation source. It requires the desktop manifest
identity plus the original system imports and `USER32.dll`. The native entry
requests `asInvoker` and uses the same explicit NUL handle list and atomic
kill-on-close job assignment as the separate service entry. A failed launch
presents a fixed Windows message box without exposing paths or process output.
Parent-loss cleanup is not graceful Core settlement or sandboxing. Native tests
must still prove normal window exit, foreground shutdown and background task
handoff with this wrapper.

On 2026-10-16 the actual offline build produced an unsigned 130,797-byte image:
`f292e438d9a3b67fc6d53b45caaaceef2f025a44d743aeb4f2cdc44fc967ad97`.
Its preparation-record SHA-256 was
`10fd16acb8b85372a95dbeb3f061b5289bf552b12236bfd27681b51fe74707b9`.
The service executable rebuilt through the updated command remained byte-for-byte
identical to the previously native-tested service image. Its new record digest
is `2db175ce26f8ae3c2527f7bea2bac14c27ece99a4e0b2c804001cd6f285d6aba`;
the changed builder source and explicit entrypoint field explain the record change.

The focused launcher command above discovers 19 tests: 14 passed with 5 Windows
cases skipped on macOS; 12 passed with 7 skipped on the offline Linux builder,
which lacks a host `cc`. The macOS run compiled and executed the actual desktop
argument header, including layout, Unicode, quoting and capacity failures. The
MinGW build compiled the actual Win32 entry but did not execute it. Disposable
sources, images, compiler logs and records remain under
`/private/tmp/branespace-windows-desktop-launcher-20261016/native`.

The native window preparer above still copies only the shared UI; it does not
copy this executable or install a Start menu shortcut. Complete application
assembly must place both launchers in `bin` before a native integrated rehearsal.
No Windows GUI execution, signing, installation, task/login or reboot result is
claimed for this new entry. This remains R&D, not a released Windows download.


## Native preparation commands

`commands.run_step` runs the native Windows dependency installer with protected
staging and explicit process custody. The complete Windows runtime preparer now
composes that installer, the Python base, starter catalog, TLS trust, native
launchers and desktop window. Existing macOS/Linux preparation is unchanged.

The runner selects an absolute local `.exe`, uses a closed environment derived
from Windows system folders, and assigns its child to a private kill-on-close job
at process creation. The inherited handle list contains only NUL input and the
two output pipes. Process and job handles stay owned through exit and cleanup;
PIDs are not used to reopen or kill processes. The runner checks the child exit,
pipe completion and zero active job members before reporting success. Output
limits, a deadline, nonzero exit, remaining descendants or native errors leave a
failed result. Cleanup uncertainty remains explicit. This is process cleanup,
not containment or evidence that an arbitrary external effect was undone.

Every phase reserves a new protected `workspace/<label>` directory. A repeated
label fails before starting another process. It records `progress.json` there
and at the workspace root, retains each nonempty output stream up to 1 MiB, and
keeps empty-stream byte counts at zero without manufacturing a log file. Temporary
files belong inside that attempt. The command deadline is at most 600 seconds;
it is checked around native process observation and bounded pipe capture, not
claimed as preemption of an unresponsive OS filesystem or process-creation call.
Normal failure cleanup has its own bounded wait. Inputs are selected by the
preparer; this runner does not authenticate executable publishers or isolate
network access.

The implementation reuses the existing Windows process declarations and protected
file operations. Review found that desktop service records reject empty bytes and
cap records at 64 KiB; build logs therefore use the native writer's explicit
capture bound instead of widening service-record limits. Accounting uses
[QueryInformationJobObject](https://learn.microsoft.com/en-us/windows/win32/api/jobapi2/nf-jobapi2-queryinformationjobobject)
and its [active-process count](https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-jobobject_basic_accounting_information).

Run focused checks with:

```sh
python -B -m unittest tests.unit.release.web_shell_delivery.windows.test_windows_commands -q
```

On 2026-10-23, **14 portable cases passed on macOS and all five native cases
passed as CodexBuddy over SSH**. Portable cases use real local pipes with inert
Win32 results. The native cases cover closed-environment capture, failed exit,
timeout with a child process, output overflow, and an extended local interpreter
path. They verify process behavior, not release qualification.

A source-only native probe bundle is ready at
`/private/tmp/branespace-windows-build-commands-20261016/probe.zip` (38,979 bytes,
SHA-256 `1f0a207f42adfbd2cca6bdaec215541e599fd29526431cee3303d4675a0a1762`).
It checks its captured source hashes and requires the unelevated CodexBuddy
account. It runs disposable tests without installing packages, writing startup
hooks, opening a Core home or registering a task. The bundle's portable import
and test path passed from an isolated Python invocation. The later native
execution and complete runtime preparation below supersede its unrun status.


## Complete Windows runtime preparation

`tools.web_shell.windows.preparation.application_runtime` accepts the pinned
Windows Python ZIP, explicit wheelhouse and dependency lock, portable starter
archive and hash, and the exact bytes/hashes of both native launchers. It installs
offline, verifies the dependency payloads, prepares bundled TLS trust and the
shared desktop window, then checks imports, a small in-memory vector search and
relocation before publishing a new output directory. It creates no instance or
startup registration and does not attach release inputs or authenticate a public
release.

The 2026-10-23 native rehearsal passed with Python 3.14.8, 39 packages and all
19 Windows starter plugins. Its fresh build and relocation completed as ordinary
CodexBuddy without changing Windows long-path policy. Build failures and useful
intermediate trees remain separate. The corrected checks use the interpreter's
build platform rather than environment-dependent machine reporting; pip's target
and internal temporary tree use Windows verbatim paths. Windows USearch is tested
by a real search, without imposing a Linux-specific optional dependency.

Local evidence is retained in `/private/tmp/brane-windows-application-20261023/`,
including `complete.stdout` and the successful packaged CLI entry check in
`cli_check.stdout`. The prepared runtime remains on the test VM at
`C:\Users\CodexBuddy\brane-app-rd-1023b\prepared app`. Complete installation,
first-run setup and authenticated distribution remain separate integration work.


## Complete Windows application assembly

After runtime preparation, `tools.web_shell.windows.preparation.application_bundle`
attaches the selected Core/Shell release tuple. It first verifies the prepared
runtime, both launchers, shared desktop entry and all starter-plugin bytes against
the exact release input record. Unexpected files and existing release inputs are
refused. Only then does the bundled Core verify the complete application, before
and after relocation. Verification must leave the unused instance path absent.
The assembly pipeline requires the selected distribution record to prepare the updater.

The 2026-10-23 native rehearsal used Core and Shell source
`2b9b35b046e47dea80046e7e5d3892374d0d7bda`, the prepared Windows Server runtime,
and the real compiled Shell. Both installed verification passes succeeded; the
application bytes remained unchanged and no instance was created. The result is
retained under `/private/tmp/brane-desktop-inputs-fixed-20261023/assembly-result.json`;
the disposable application is at
`C:\Users\CodexBuddy\brane-assembly-fixed-1023\complete application`.
This verifies assembly and relocation. First-run setup, native window launch and
authenticated delivery of this complete application remain separate rehearsals.
