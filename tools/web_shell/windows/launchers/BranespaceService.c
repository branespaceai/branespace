/* Console-free entry for the existing exact-interpreter personal runner.
 * Task Scheduler uses this closed native action; distribution remains unqualified.
 * Core owns release admission, instance locks, normal shutdown and retry state.
 */
#ifndef UNICODE
#define UNICODE
#endif
#ifndef _UNICODE
#define _UNICODE
#endif
#define _WIN32_WINNT 0x0A00
#include <windows.h>
#include <shellapi.h>
#include <wchar.h>

#include "arguments.h"
#include "application_lease.h"

#define LAUNCH_FAILED 71

static int interpreter_path(wchar_t *module, wchar_t *python) {
    DWORD size = GetModuleFileNameW(NULL, module, COMMAND_LIMIT);
    if (!size || size >= COMMAND_LIMIT) return 0;
    /* Windows preserves the spelling used at process creation, including 8.3
     * names. Expand those before checking the fixed entrypoint layout. The
     * custody reader still rejects reparse traversal through retained handles. */
    size = GetLongPathNameW(module, module, COMMAND_LIMIT);
    if (!size || size >= COMMAND_LIMIT) return 0;
    wchar_t *name = wcsrchr(module, L'\\');
    if (!name || _wcsicmp(name + 1, L"BranespaceService.exe")) return 0;
    *name = L'\0';
    name = wcsrchr(module, L'\\');
    if (!name || _wcsicmp(name + 1, L"bin")) return 0;
    *name = L'\0';
    const wchar_t suffix[] = L"\\runtime\\python.exe";
    if (wcslen(module) + wcslen(suffix) >= COMMAND_LIMIT) return 0;
    wcscpy(python, module);
    wcscat(python, suffix);
    if (!extended_interpreter_path(python)) return 0;
    DWORD attributes = GetFileAttributesW(python);
    return attributes != INVALID_FILE_ATTRIBUTES && !(attributes & FILE_ATTRIBUTE_DIRECTORY);
}

int WINAPI wWinMain(HINSTANCE instance, HINSTANCE previous, PWSTR tail, int show) {
    (void)instance; (void)previous; (void)tail; (void)show;
    int argc = 0;
    wchar_t **argv = CommandLineToArgvW(GetCommandLineW(), &argc);
    DWORD result = LAUNCH_FAILED;
    HANDLE null_io = INVALID_HANDLE_VALUE, job = NULL, lease = INVALID_HANDLE_VALUE;
    LPPROC_THREAD_ATTRIBUTE_LIST attributes = NULL;
    BOOL attributes_ready = FALSE;
    PROCESS_INFORMATION child = {0};
    wchar_t module[COMMAND_LIMIT] = {0};
    wchar_t python[COMMAND_LIMIT] = {0};
    wchar_t command[COMMAND_LIMIT] = {0};
    size_t used = 0;
    if (!argv || argc != 3 || wcscmp(argv[1], L"--home") ||
        !wcslen(argv[2]) || wcslen(argv[2]) > 4096 || !interpreter_path(module, python)) goto done;
    for (const wchar_t *p = argv[2]; *p; ++p) if (*p < 32) goto done;
    int custody = branespace_windows_application_lease(module, &lease);
    if (custody != BRANESPACE_LEASE_OK) { result = (DWORD)custody; goto done; }
    if (!branespace_windows_application_environment(lease)) goto done;
    const wchar_t *arguments[] = {python, L"-I", L"-B", L"-m", L"branespace", L"shell",
                                 L"service", L"run", L"--home", argv[2]};
    for (size_t i = 0; i < sizeof(arguments) / sizeof(arguments[0]); ++i)
        if (!append_argument(command, &used, arguments[i])) goto done;

    job = CreateJobObjectW(NULL, NULL);
    if (!job) goto done;
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits = {0};
    limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
    if (!SetInformationJobObject(job, JobObjectExtendedLimitInformation, &limits, sizeof(limits))) goto done;
    SECURITY_ATTRIBUTES security = {sizeof(security), NULL, TRUE};
    null_io = CreateFileW(L"NUL", GENERIC_READ | GENERIC_WRITE,
                          FILE_SHARE_READ | FILE_SHARE_WRITE, &security, OPEN_EXISTING, 0, NULL);
    if (null_io == INVALID_HANDLE_VALUE) goto done;
    SIZE_T bytes = 0;
    if (InitializeProcThreadAttributeList(NULL, 2, 0, &bytes) ||
        GetLastError() != ERROR_INSUFFICIENT_BUFFER || !bytes || bytes > 65536) goto done;
    attributes = HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, bytes);
    if (!attributes || !InitializeProcThreadAttributeList(attributes, 2, 0, &bytes)) goto done;
    attributes_ready = TRUE;
    HANDLE inherited[] = {null_io, lease};
    if (!SetHandleInformation(lease, HANDLE_FLAG_INHERIT, HANDLE_FLAG_INHERIT) ||
        !UpdateProcThreadAttribute(attributes, 0, PROC_THREAD_ATTRIBUTE_HANDLE_LIST,
                                   inherited, sizeof(inherited), NULL, NULL) ||
        !UpdateProcThreadAttribute(attributes, 0, PROC_THREAD_ATTRIBUTE_JOB_LIST,
                                   &job, sizeof(job), NULL, NULL)) goto done;
    STARTUPINFOEXW startup = {0};
    startup.StartupInfo.cb = sizeof(startup);
    startup.StartupInfo.dwFlags = STARTF_USESTDHANDLES;
    startup.StartupInfo.hStdInput = null_io;
    startup.StartupInfo.hStdOutput = null_io;
    startup.StartupInfo.hStdError = null_io;
    startup.lpAttributeList = attributes;
    if (!CreateProcessW(python, command, NULL, NULL, TRUE,
                        CREATE_NO_WINDOW | CREATE_UNICODE_ENVIRONMENT | EXTENDED_STARTUPINFO_PRESENT,
                        NULL, module, &startup.StartupInfo, &child)) goto done;
    if (WaitForSingleObject(child.hProcess, INFINITE) != WAIT_OBJECT_0 ||
        !GetExitCodeProcess(child.hProcess, &result)) result = LAUNCH_FAILED;
done:
    /* The job is attached atomically at creation, before child code can run.
     * The OS terminates remaining job members if this launcher disappears;
     * abrupt loss is not graceful effect settlement. Normal Stop remains the
     * existing Core control request, never a PID kill.
     */
    if (child.hThread) CloseHandle(child.hThread);
    if (child.hProcess) CloseHandle(child.hProcess);
    if (job) CloseHandle(job);
    if (lease != INVALID_HANDLE_VALUE) CloseHandle(lease);
    if (attributes_ready) DeleteProcThreadAttributeList(attributes);
    if (attributes) HeapFree(GetProcessHeap(), 0, attributes);
    if (null_io != INVALID_HANDLE_VALUE) CloseHandle(null_io);
    if (argv) LocalFree(argv);
    return (int)result;
}
