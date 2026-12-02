/* Native owner of a fixed, data-only Windows ZIP extraction worker. */
#ifndef UNICODE
#define UNICODE
#endif
#ifndef _UNICODE
#define _UNICODE
#endif
#define _WIN32_WINNT 0x0A00
#include "extract.h"
#include "application_files.h"
#include "arguments.h"
#include <aclapi.h>
#include <sddl.h>
#include <strsafe.h>
#include <string.h>
#ifndef BRANESPACE_WINDOWS_INSTALLER
#error Application materialization belongs only to the native installer.
#endif
#ifdef BRANESPACE_EXTRACT_TRACE
#include <stdio.h>
#define CHECK(test) do { if (!(test)) { fprintf(stderr, "extract-line=%d error=%lu\n", __LINE__, (unsigned long)GetLastError()); goto done; } } while (0)
#else
#define CHECK(test) do { if (!(test)) goto done; } while (0)
#endif

static const wchar_t private_acl[] = L"O:BAG:BAD:P(A;;FA;;;SY)(A;;FA;;;BA)";
static const wchar_t shared_acl[] = L"O:BAG:BAD:P(A;;FA;;;SY)(A;;FA;;;BA)(A;;0x1200a9;;;BU)";
static const char completed[] = "extraction-inputs\nextraction-library\nextraction-inventory\nextraction-materialization\nextraction-access\nbranespace-extracted-v1\n";

static int worker_command(wchar_t *image, wchar_t *command) {
    HMODULE module = GetModuleHandleW(NULL);
    HRSRC resource = FindResourceW(module, MAKEINTRESOURCEW(BW_EXTRACTION_RESOURCE), RT_RCDATA);
    DWORD bytes = resource ? SizeofResource(module, resource) : 0;
    HGLOBAL loaded = resource ? LoadResource(module, resource) : NULL;
    const char *raw = loaded ? LockResource(loaded) : NULL;
    wchar_t script[8192], encoded[23000];
    if (!raw || !bytes || bytes > 8191 || memchr(raw, '\0', bytes)) return 0;
    int units = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, raw, (int)bytes, script, 8192);
    DWORD size = 23000;
    if (units <= 0 || !CryptBinaryToStringW((const BYTE *)script, (DWORD)units * 2,
        CRYPT_STRING_BASE64 | CRYPT_STRING_NOCRLF, encoded, &size)) return 0;
    UINT count = GetSystemDirectoryW(image, COMMAND_LIMIT);
    if (!count || count >= COMMAND_LIMIT || FAILED(StringCchCatW(image, COMMAND_LIMIT,
        L"\\WindowsPowerShell\\v1.0\\powershell.exe"))) return 0;
    const wchar_t *parts[] = {image, L"-NoLogo", L"-NoProfile", L"-NonInteractive", L"-EncodedCommand", encoded};
    size_t used = 0;
    command[0] = L'\0';
    for (unsigned i = 0; i < sizeof(parts)/sizeof(*parts); ++i)
        if (!append_argument(command, &used, parts[i])) return 0;
    return 1;
}

static int environment(wchar_t *out, size_t capacity, HANDLE archive, const wchar_t *destination) {
    wchar_t system[PATH_CAPACITY], windows[PATH_CAPACITY], modules[PATH_CAPACITY], number[32];
    UINT a = GetSystemDirectoryW(system, PATH_CAPACITY), b = GetSystemWindowsDirectoryW(windows, PATH_CAPACITY);
    if (!a || a >= PATH_CAPACITY || !b || b >= PATH_CAPACITY ||
        FAILED(StringCchPrintfW(number, 32, L"%llu", (unsigned long long)(ULONG_PTR)archive)) ||
        FAILED(StringCchPrintfW(modules, PATH_CAPACITY, L"%s\\WindowsPowerShell\\v1.0\\Modules", system))) return 0;
    const wchar_t *names[] = {L"BRANESPACE_ARCHIVE_HANDLE", L"BRANESPACE_EXTRACT_ROOT", L"PATH", L"PSModulePath",
        L"SYSTEMROOT", L"TEMP", L"TMP", L"WINDIR"};
    const wchar_t *values[] = {number, destination, system, modules, windows, destination, destination, windows};
    size_t used = 0;
    for (unsigned i = 0; i < sizeof(names)/sizeof(*names); ++i) {
        size_t need = wcslen(names[i]) + wcslen(values[i]) + 2;
        if (need >= capacity - used || FAILED(StringCchPrintfW(out + used, capacity - used,
            L"%s=%s", names[i], values[i]))) return 0;
        used += need;
    }
    out[used] = L'\0';
    return 1;
}

static int shared_root(HANDLE directory, const struct bw_principals *principals) {
    PSECURITY_DESCRIPTOR descriptor = NULL;
    PACL acl = NULL; BOOL present = FALSE, defaults = FALSE;
    int ok = ConvertStringSecurityDescriptorToSecurityDescriptorW(shared_acl, SDDL_REVISION_1, &descriptor, NULL) &&
        GetSecurityDescriptorDacl(descriptor, &present, &acl, &defaults) && present && acl && !defaults &&
        SetSecurityInfo(directory, SE_FILE_OBJECT, DACL_SECURITY_INFORMATION | PROTECTED_DACL_SECURITY_INFORMATION,
            NULL, NULL, acl, NULL) == ERROR_SUCCESS && bw_access_profile(directory, principals, 2, 1) == 2;
    if (descriptor) LocalFree(descriptor);
    return ok;
}

static int read_output(HANDLE pipe, char *bytes, DWORD capacity, DWORD *used, int *ended) {
    DWORD available = 0, count = 0;
    if (*ended) return 1;
    if (!PeekNamedPipe(pipe, NULL, 0, NULL, &available, NULL)) {
        *ended = GetLastError() == ERROR_BROKEN_PIPE;
        return *ended;
    }
    if (available) {
        if (available > capacity - *used || !ReadFile(pipe, bytes + *used, available, &count, NULL) || !count) return 0;
        *used += count;
    }
    return 1;
}

static int worker(const wchar_t *destination, HANDLE archive, DWORD timeout_ms) {
    HANDLE inherited_archive = NULL, null_input = INVALID_HANDLE_VALUE, job = NULL;
    HANDLE output = NULL, child_output = NULL, error = NULL, child_error = NULL;
    PROCESS_INFORMATION child = {0};
    LPPROC_THREAD_ATTRIBUTE_LIST attributes = NULL;
    BOOL initialized = FALSE;
    wchar_t *env = NULL, *command = NULL, image[COMMAND_LIMIT];
    char response[128] = {0}, diagnostic[1024] = {0};
    DWORD response_size = 0, diagnostic_size = 0, exit_code = 75, active = MAXDWORD;
    int output_end = 0, error_end = 0, ok = 0;
    const size_t env_capacity = PATH_CAPACITY * 8U;
    env = HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, env_capacity * sizeof(wchar_t));
    command = HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, COMMAND_LIMIT * sizeof(wchar_t));
    CHECK(env && command && worker_command(image, command));
    CHECK(DuplicateHandle(GetCurrentProcess(), archive, GetCurrentProcess(), &inherited_archive, 0, TRUE, DUPLICATE_SAME_ACCESS) &&
        environment(env, env_capacity, inherited_archive, destination));
    SECURITY_ATTRIBUTES security = {sizeof(security), NULL, TRUE};
    CHECK(CreatePipe(&output, &child_output, &security, 4096) && CreatePipe(&error, &child_error, &security, 4096) &&
        SetHandleInformation(output, HANDLE_FLAG_INHERIT, 0) && SetHandleInformation(error, HANDLE_FLAG_INHERIT, 0));
    null_input = CreateFileW(L"NUL", GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE, &security, OPEN_EXISTING, 0, NULL);
    job = CreateJobObjectW(NULL, NULL);
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits = {0};
    limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
    CHECK(null_input != INVALID_HANDLE_VALUE && job &&
        SetInformationJobObject(job, JobObjectExtendedLimitInformation, &limits, sizeof(limits)));
    SIZE_T bytes = 0;
    CHECK(!InitializeProcThreadAttributeList(NULL, 2, 0, &bytes) && GetLastError() == ERROR_INSUFFICIENT_BUFFER &&
        bytes && bytes <= 65536);
    attributes = HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, bytes);
    CHECK(attributes && InitializeProcThreadAttributeList(attributes, 2, 0, &bytes));
    initialized = TRUE;
    HANDLE handles[] = {inherited_archive, null_input, child_output, child_error};
    CHECK(UpdateProcThreadAttribute(attributes, 0, PROC_THREAD_ATTRIBUTE_HANDLE_LIST, handles, sizeof(handles), NULL, NULL) &&
        UpdateProcThreadAttribute(attributes, 0, PROC_THREAD_ATTRIBUTE_JOB_LIST, &job, sizeof(job), NULL, NULL));
    STARTUPINFOEXW startup = {0};
    startup.StartupInfo.cb = sizeof(startup); startup.StartupInfo.dwFlags = STARTF_USESTDHANDLES;
    startup.StartupInfo.hStdInput = null_input; startup.StartupInfo.hStdOutput = child_output; startup.StartupInfo.hStdError = child_error;
    startup.lpAttributeList = attributes;
    /* The current directory contains no downloaded code. Normal host PowerShell
     * policy remains in force; no execution-policy override is requested. */
    wchar_t system[PATH_CAPACITY]; UINT system_size = GetSystemDirectoryW(system, PATH_CAPACITY);
    CHECK(system_size && system_size < PATH_CAPACITY &&
        CreateProcessW(image, command, NULL, NULL, TRUE,
            CREATE_NO_WINDOW | CREATE_UNICODE_ENVIRONMENT | EXTENDED_STARTUPINFO_PRESENT,
            env, system, &startup.StartupInfo, &child));
    CloseHandle(child_output); child_output = NULL; CloseHandle(child_error); child_error = NULL;
    CloseHandle(inherited_archive); inherited_archive = NULL;
    ULONGLONG until = GetTickCount64() + timeout_ms;
    for (;;) {
        CHECK(read_output(output, response, sizeof(response), &response_size, &output_end) &&
            read_output(error, diagnostic, sizeof(diagnostic), &diagnostic_size, &error_end));
        JOBOBJECT_BASIC_ACCOUNTING_INFORMATION accounting = {0};
        DWORD observed = 0;
        CHECK(QueryInformationJobObject(job, JobObjectBasicAccountingInformation, &accounting, sizeof(accounting), &observed) &&
            observed == sizeof(accounting));
        active = accounting.ActiveProcesses;
        if (output_end && error_end && !active && WaitForSingleObject(child.hProcess, 0) == WAIT_OBJECT_0) break;
        CHECK(GetTickCount64() < until);
        Sleep(5);
    }
    CHECK(GetExitCodeProcess(child.hProcess, &exit_code) && exit_code == 0 && diagnostic_size == 0 &&
        response_size == sizeof(completed)-1 && !memcmp(response, completed, response_size));
    ok = 1;
done:
#ifdef BRANESPACE_EXTRACT_TRACE
    if (!ok) {
        if (child.hProcess) GetExitCodeProcess(child.hProcess, &exit_code);
        fprintf(stderr, "worker-exit=%lu active=%lu output-ended=%d error-ended=%d\n",
            (unsigned long)exit_code, (unsigned long)active, output_end, error_end);
        if (response_size) fwrite(response, 1, response_size, stderr);
        if (diagnostic_size) fwrite(diagnostic, 1, diagnostic_size, stderr);
    }
#endif
    if (job) CloseHandle(job); /* Only the fresh, uncommitted extraction worker. */
    if (child.hProcess) { WaitForSingleObject(child.hProcess, 5000); CloseHandle(child.hProcess); }
    if (child.hThread) CloseHandle(child.hThread);
    if (initialized) DeleteProcThreadAttributeList(attributes);
    if (attributes) HeapFree(GetProcessHeap(), 0, attributes);
    if (env) HeapFree(GetProcessHeap(), 0, env);
    if (command) HeapFree(GetProcessHeap(), 0, command);
    if (inherited_archive) CloseHandle(inherited_archive);
    if (null_input != INVALID_HANDLE_VALUE) CloseHandle(null_input);
    if (output) CloseHandle(output);
    if (child_output) CloseHandle(child_output);
    if (error) CloseHandle(error);
    if (child_error) CloseHandle(child_error);
    return ok;
}

int bw_extract_payload(BwVerifiedPayload *payload, const wchar_t *destination, DWORD timeout_ms) {
    struct bw_principals principals = {0};
    struct bw_namespace space = {0};
    PSECURITY_DESCRIPTOR descriptor = NULL;
    HANDLE root = INVALID_HANDLE_VALUE;
    wchar_t native[PATH_CAPACITY], current[PATH_CAPACITY];
    int result = BW_EXTRACT_INVALID;
    space.app = INVALID_HANDLE_VALUE;
    CHECK(timeout_ms && timeout_ms <= BW_EXTRACT_MAX_MS && bw_payload_current(payload) && bw_principals(&principals) &&
        bw_namespace_open(destination, &principals, &space, 1) && space.app == INVALID_HANDLE_VALUE &&
        SUCCEEDED(StringCchPrintfW(native, PATH_CAPACITY, L"\\\\?\\%s", space.application)) &&
        ConvertStringSecurityDescriptorToSecurityDescriptorW(private_acl, SDDL_REVISION_1, &descriptor, NULL));
    SECURITY_ATTRIBUTES security = {sizeof(security), descriptor, FALSE};
    CHECK(CreateDirectoryW(native, &security));
    result = BW_EXTRACT_RETAINED;
    /* Keep the new root in share-access arbitration while its worker runs;
     * metadata/ACL rights alone do not exclude DELETE opens. */
    root = CreateFileW(native, READ_CONTROL | FILE_READ_ATTRIBUTES | FILE_LIST_DIRECTORY | WRITE_DAC,
        FILE_SHARE_READ | FILE_SHARE_WRITE, NULL, OPEN_EXISTING, FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_BACKUP_SEMANTICS, NULL);
    CHECK(root != INVALID_HANDLE_VALUE && bw_facts(root, 1) && bw_access_profile(root, &principals, 4, 1) == 4 &&
        bw_canonical(root, current) && !wcscmp(current, space.application));
    HANDLE archive = bw_payload_archive(payload);
    CHECK(archive != INVALID_HANDLE_VALUE && worker(space.application, archive, timeout_ms) && bw_payload_current(payload) &&
        bw_facts(root, 1) && bw_access_profile(root, &principals, 4, 1) == 4 &&
        bw_canonical(root, current) && !wcscmp(current, space.application) && shared_root(root, &principals));
    result = BW_EXTRACT_OK;
done:
    if (root != INVALID_HANDLE_VALUE) CloseHandle(root);
    if (descriptor) LocalFree(descriptor);
    bw_namespace_close(&space); bw_free_principals(&principals);
    return result;
}
