# Windows personal-service launcher candidate

This is an **unqualified R&D candidate**. Nothing currently installs this binary
or selects it in the Windows login task. `desktop/windows.py` still registers the
selected Python interpreter directly. Native execution and lifecycle composition
must pass before connecting this launcher to that adapter.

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
status. A future task adapter must compare this fixed action with the selected
application/interpreter; this source alone does not change registration authority.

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
build evidence, not proof of Windows behavior or publisher authentication. Native
execution, current-user task integration, the complete app, GUI onboarding,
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
They are currently unrun. Passing them will still not establish installed service
behavior, normal Core settlement or login/reboot recovery.

Primary API references: [process creation flags](https://learn.microsoft.com/en-us/windows/win32/procthread/process-creation-flags),
[explicit handles and atomic job assignment](https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-updateprocthreadattribute),
and [job lifetime semantics](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects).
