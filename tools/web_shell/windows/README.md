# Windows personal-service launcher candidate

This is an **unqualified R&D candidate**. The Windows task adapter now derives
this launcher from the selected application's `runtime/python.exe` and passes
only `--home`. No live task or application has been changed. The focused native
launcher tests below pass; combined runner/task execution and login/reboot remain
unverified and must pass before this integration can be treated as operational.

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
Publish/start read both images through the private Windows application reader;
its ACL, reparse, hard-link and stream checks remain in force. The bounded image
header check is not publisher authentication. Inspect/stop/remove retain exact
task-definition verification but need no application-file read, so a damaged
entrypoint does not prevent retirement of its registration.

A GUI-subsystem entry plus `CREATE_NO_WINDOW` avoids relying on Task Scheduler's
`Hidden` preference or treating `pythonw.exe` as the already selected interpreter.
The explicit handle list passes only a NUL standard-stream handle. An unnamed,
non-inheritable kill-on-close job is assigned at process creation, before the
child runs. Its purpose is parent-loss cleanup, not sandboxing. Abrupt termination
cannot establish effect settlement or authorize retry. Normal Stop must continue
through the existing cooperative Core controls.

The prototype was cross-compiled with Debian's MinGW-w64 GCC 14.2.0 and headers
12.0.0 in an offline disposable container. A separate private build directory
contained copies of the four source/resource inputs. The exact build commands
inside it were:

```sh
x86_64-w64-mingw32-windres BranespaceService.rc -O coff -o manifest.o
x86_64-w64-mingw32-gcc -std=c11 -Wall -Wextra -Werror -Wconversion -O2 -static-libgcc -municode -mwindows BranespaceService.c manifest.o -lshell32 -Wl,--dynamicbase,--nxcompat,--high-entropy-va,--no-insert-timestamp -o BranespaceService.exe
x86_64-w64-mingw32-objdump -p BranespaceService.exe
```

The inspected x64 image has GUI subsystem 2, NX, dynamic-base and high-entropy
address flags, and imports only `KERNEL32.dll`, `msvcrt.dll` and `SHELL32.dll`.
Its embedded manifest requests `asInvoker`, without UIAccess. These facts are
build evidence, not proof of Windows behavior or publisher authentication.
Current-user task integration, the complete app, GUI onboarding,
Windows signing, legal notices, other architectures and qualification remain
open. No system compiler is needed by the eventual end user; the build toolchain
and its redistribution obligations remain packaging inputs to review.

The portable C encoder test runs via:

```sh
python -B -m unittest tests.unit.release.web_shell_delivery.test_windows_quiet_launcher -v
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

The R&D preparation command now captures the four native input files and its
own Python source, compiles in a new private workspace, inspects the actual image
and publishes `BranespaceService.exe` with `preparation.json` into a separate new
directory. Run from the repository root on the Linux builder with the distribution's
`/usr/bin/x86_64-w64-mingw32-{gcc,windres,objdump}` installed:

```sh
mkdir -m 700 /tmp/branespace-launcher-rnd
python -B -m tools.web_shell.windows.launcher \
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
the existing three system imports and one embedded type-24, ID-1 manifest matching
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
python -B -m unittest tests.unit.release.web_shell_delivery.test_windows_launcher_build tests.unit.release.web_shell_delivery.test_windows_quiet_launcher -q
```

Two real CLI failure probes passed: a destination conflict preserved every output
byte, and an injected compiler failure retained its diagnostic log and failed
progress record while publishing no output. The copied source was restored after
that disposable failure. A review correction also rejects an invalid manifest root
or version. Evidence remains under
`/private/tmp/branespace-windows-launcher-command-20261016/native`; the owned
builder was stopped. This step did not exercise a new Windows process, Task
Scheduler, complete application assembly, signing, login or reboot.
