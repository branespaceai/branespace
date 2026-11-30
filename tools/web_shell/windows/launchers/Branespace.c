/* Graphical entry for the existing native window in one complete application.
 * R&D candidate: no release authentication, installer or service authority.
 * The service launcher remains separate; both retain native application custody.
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

#include "desktop_arguments.h"
#include "application_lease.h"
#include "consumer_command.h"
#include "owner_command.h"

#define LAUNCH_FAILED 71

static int regular_file(const wchar_t *path) {
    DWORD attributes = GetFileAttributesW(path);
    return attributes != INVALID_FILE_ATTRIBUTES &&
           !(attributes & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT));
}

int WINAPI wWinMain(HINSTANCE instance, HINSTANCE previous, PWSTR tail, int show) {
    (void)instance; (void)previous; (void)tail; (void)show;
    int argc = 0;
    wchar_t **argv = CommandLineToArgvW(GetCommandLineW(), &argc);
    DWORD result = LAUNCH_FAILED;
    int preparation = argv && argc >= 2 && (!wcscmp(argv[1], L"--branespace-package-update") ||
        !wcscmp(argv[1], L"--branespace-package-retire") ||
        !wcscmp(argv[1], L"--branespace-package-repair"));
    int inventory = argv && argc >= 2 && !wcscmp(argv[1], L"--branespace-package-consumers");
    int inspection = argv && argc >= 2 && (!wcscmp(argv[1], L"--branespace-package-inspect") ||
        !wcscmp(argv[1], L"--branespace-package-preflight"));
    HANDLE null_io = INVALID_HANDLE_VALUE, job = NULL, lease = INVALID_HANDLE_VALUE;
    LPPROC_THREAD_ATTRIBUTE_LIST attributes = NULL;
    BOOL attributes_ready = FALSE;
    PROCESS_INFORMATION child = {0};
    wchar_t module[COMMAND_LIMIT] = {0};
    wchar_t application[COMMAND_LIMIT] = {0};
    wchar_t script[COMMAND_LIMIT] = {0};
    wchar_t python[COMMAND_LIMIT] = {0};
    wchar_t command[COMMAND_LIMIT] = {0};
    DWORD size = GetModuleFileNameW(NULL, module, COMMAND_LIMIT);
    if (!size || size >= COMMAND_LIMIT) goto done;
    size = GetLongPathNameW(module, module, COMMAND_LIMIT);
    if (!size || size >= COMMAND_LIMIT) goto done;
    if (preparation) {
        if (!desktop_application(module, application)) goto done;
        result = (DWORD)bw_owner_preparation_command(application, argc, argv);
        goto done;
    }
    if (inspection) {
        if (!desktop_application(module, application)) goto done;
        result = (DWORD)bw_owner_inspection_command(application, argc, argv);
        goto done;
    }
    if (inventory) {
        if (!desktop_application(module, application)) goto done;
        result = (DWORD)bw_consumer_command(application, argc, argv);
        goto done;
    }
    if (!desktop_command(module, argc, (const wchar_t *const *)argv,
                         application, python, script, command) ||
        !regular_file(python) || !regular_file(script)) goto done;
    int custody = branespace_windows_application_lease(application, &lease);
    if (custody != BRANESPACE_LEASE_OK) { result = (DWORD)custody; goto done; }
    if (!branespace_windows_application_environment(lease)) goto done;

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
                        NULL, application, &startup.StartupInfo, &child)) goto done;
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
    if (inventory || inspection || preparation) return (int)result;
    if (result == BRANESPACE_LEASE_PENDING) MessageBoxW(NULL,
        L"A Branespace update is unfinished. Complete or repair it with the installation owner before opening Branespace.",
        L"Branespace", MB_OK | MB_ICONINFORMATION);
    else if (result != 0) MessageBoxW(NULL,
        L"Branespace could not open. Restore or reinstall the complete application, "
        L"then try again. Your instance data has not been removed.",
        L"Branespace", MB_OK | MB_ICONERROR);
    return (int)result;
}
