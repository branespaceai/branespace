/* Ordinary-user inspection behind the verified temporary installer channel.
 * Preflight may inspect selected storage under this account; no update phase,
 * storage admission, registration mutation or elevation is admitted. */
#ifndef UNICODE
#define UNICODE
#endif
#ifndef _UNICODE
#define _UNICODE
#endif
#define _WIN32_WINNT 0x0A00
#include "owner_command.h"
#include "owner_channel.h"
#include "application_lease.h"
#include "application_files.h"
#include "arguments.h"
#include <bcrypt.h>
#include <sddl.h>
#include <string.h>
#include <strsafe.h>

#define INSPECT_LIMIT BW_OWNER_INSPECTION_LIMIT
#define INSPECT_TIMEOUT 120000UL

/* Only canonical, active records for this exact process owner reach Python. */
static int request_ok(const char *raw, size_t length, const struct bw_principals *p,
                      const wchar_t *application, int preflight, struct bw_namespace *installed) {
    const char *header = preflight ? BW_OWNER_PREFLIGHT_SCHEMA : BW_OWNER_INSPECTION_SCHEMA;
    LPSTR sid = NULL;
    size_t offset = strlen(header), count = 0;
    int ok = 0;
    if (length <= offset || memcmp(raw, header, offset) ||
        !ConvertSidToStringSidA(p->user, &sid)) goto done;
    if (preflight) {
        const char *end = memchr(raw + offset, '\n', length - offset);
        wchar_t path[BW_OWNER_APPLICATION_LIMIT + 1];
        if (!end || end == raw + offset || (size_t)(end - (raw + offset)) > BW_OWNER_APPLICATION_LIMIT) goto done;
        int bytes = (int)(end - (raw + offset));
        for (int i = 0; i < bytes; ++i)
            if ((unsigned char)raw[offset + (size_t)i] < 32 || raw[offset + (size_t)i] == 127) goto done;
        int characters = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS,
            raw + offset, bytes, path, BW_OWNER_APPLICATION_LIMIT);
        if (!characters) goto done;
        path[characters] = L'\0';
        if (!bw_namespace_open(path, p, installed, 0) || wcscmp(path, installed->application) ||
            !bw_disjoint_applications(application, installed->application)) goto done;
        offset += (size_t)bytes + 1;
    }
    while (offset < length) {
        size_t start = offset;
        for (unsigned line = 0; line < 7; ++line) {
            const char *end = memchr(raw + offset, '\n', length - offset);
            if (!end) goto done;
            offset = (size_t)(end - raw) + 1;
        }
        struct bw_consumer record = {0};
        if (offset - start >= BW_CONSUMER_RECORD_LIMIT ||
            !bw_consumer_decode(raw + start, offset - start, &record) ||
            strcmp(record.sid, sid) || strcmp(record.state, "active") || ++count > BW_OWNER_INSPECTION_RECORDS) goto done;
    }
    ok = count != 0;
done:
    if (sid) LocalFree(sid);
    return ok;
}

static int expected_reply(const char *raw, size_t length, int preflight, char reply[67]) {
    BCRYPT_ALG_HANDLE algorithm = NULL;
    BCRYPT_HASH_HANDLE hash = NULL;
    BYTE digest[32];
    int ok = 0;
    size_t prefix = strlen(preflight ? BW_OWNER_PREFLIGHT_SCHEMA : BW_OWNER_INSPECTION_SCHEMA);
    if (length <= prefix || length > INSPECT_LIMIT ||
        BCryptOpenAlgorithmProvider(&algorithm, BCRYPT_SHA256_ALGORITHM, NULL, 0) < 0 ||
        BCryptCreateHash(algorithm, &hash, NULL, 0, NULL, 0, 0) < 0 ||
        BCryptHashData(hash, (PUCHAR)(raw + prefix), (ULONG)(length - prefix), 0) < 0 ||
        BCryptFinishHash(hash, digest, sizeof(digest), 0) < 0) goto done;
    memcpy(reply, "1\n", 2);
    const char digits[] = "0123456789abcdef";
    for (unsigned i = 0; i < 32; ++i) {
        reply[2 + i * 2] = digits[digest[i] >> 4];
        reply[3 + i * 2] = digits[digest[i] & 15];
    }
    reply[66] = '\n'; ok = 1;
done:
    if (hash) BCryptDestroyHash(hash);
    if (algorithm) BCryptCloseAlgorithmProvider(algorithm, 0);
    return ok;
}

struct writer { HANDLE pipe; const char *body; DWORD length; int complete; };
static DWORD WINAPI write_request(void *argument) {
    struct writer *w = argument;
    DWORD offset = 0;
    while (offset < w->length) {
        DWORD count = 0, wanted = w->length - offset;
        if (wanted > 4096) wanted = 4096;
        if (!WriteFile(w->pipe, w->body + offset, wanted, &count, NULL) || !count || count > wanted) break;
        offset += count;
    }
    w->complete = offset == w->length;
    CloseHandle(w->pipe); /* EOF is part of the read-only request. */
    return 0;
}

static int environment(wchar_t *out, size_t capacity, HANDLE lease) {
    wchar_t system[PATH_CAPACITY], windows[PATH_CAPACITY], identity[128];
    UINT system_size = GetSystemDirectoryW(system, PATH_CAPACITY);
    UINT windows_size = GetSystemWindowsDirectoryW(windows, PATH_CAPACITY);
    if (!system_size || system_size >= PATH_CAPACITY || !windows_size || windows_size >= PATH_CAPACITY ||
        !branespace_windows_application_environment(lease)) return 0;
    DWORD size = GetEnvironmentVariableW(L"BRANESPACE_WINDOWS_APPLICATION_LEASE", identity, 128);
    if (!size || size >= 128) return 0;
    const wchar_t *names[] = {L"BRANESPACE_WINDOWS_APPLICATION_LEASE", L"PATH", L"SYSTEMROOT"};
    const wchar_t *values[] = {identity, system, windows};
    size_t used = 0;
    for (unsigned i = 0; i < 3; ++i) {
        size_t need = wcslen(names[i]) + 1 + wcslen(values[i]) + 1;
        if (need >= capacity - used || FAILED(StringCchPrintfW(out + used, capacity - used,
            L"%s=%s", names[i], values[i]))) return 0;
        used += need;
    }
    out[used] = L'\0';
    return 1;
}

/* The child is assigned to our job before it runs. An anonymous-pipe writer has
 * its own thread because CreatePipe's buffer size is only a suggestion. Output
 * is drained at a fixed bound; child exit and the writer must both settle. */
static int inspect_child(const wchar_t *application, HANDLE lease,
                         const char *body, size_t length, int preflight, const char expected[67]) {
    wchar_t python[COMMAND_LIMIT], command[COMMAND_LIMIT] = {0};
    wchar_t env[PATH_CAPACITY * 2 + 256] = {0};
    struct bw_principals principals = {0};
    HANDLE image = INVALID_HANDLE_VALUE, job = NULL, null_io = INVALID_HANDLE_VALUE;
    HANDLE input = NULL, writer_pipe = NULL, output = NULL, child_output = NULL, thread = NULL;
    LPPROC_THREAD_ATTRIBUTE_LIST attributes = NULL;
    BOOL attributes_ready = FALSE;
    PROCESS_INFORMATION child = {0};
    struct writer writer = {0};
    int ok = 0;
    if (!bw_principals(&principals) ||
        FAILED(StringCchPrintfW(python, COMMAND_LIMIT, L"%s\\runtime\\python.exe", application)) ||
        (image = bw_open_path(python, 0)) == INVALID_HANDLE_VALUE ||
        bw_access_profile(image, &principals, 2, 0) != 2 || !environment(env, sizeof(env)/sizeof(*env), lease)) goto done;
    const wchar_t *arguments[] = {python, L"-I", L"-B", L"-m",
        L"branespace.app.runtime.custody.registrations",
        preflight ? L"--package-owner-preflight" : L"--package-owner-inspect", application};
    size_t used = 0;
    for (unsigned i = 0; i < sizeof(arguments)/sizeof(*arguments); ++i)
        if (!append_argument(command, &used, arguments[i])) goto done;
    SECURITY_ATTRIBUTES security = {sizeof(security), NULL, TRUE};
    if (!CreatePipe(&input, &writer_pipe, &security, 4096) ||
        !CreatePipe(&output, &child_output, &security, 4096) ||
        !SetHandleInformation(writer_pipe, HANDLE_FLAG_INHERIT, 0) ||
        !SetHandleInformation(output, HANDLE_FLAG_INHERIT, 0)) goto done;
    null_io = CreateFileW(L"NUL", GENERIC_READ | GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE,
        &security, OPEN_EXISTING, 0, NULL);
    job = CreateJobObjectW(NULL, NULL);
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits = {0};
    limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
    if (null_io == INVALID_HANDLE_VALUE || !job ||
        !SetInformationJobObject(job, JobObjectExtendedLimitInformation, &limits, sizeof(limits))) goto done;
    SIZE_T bytes = 0;
    if (InitializeProcThreadAttributeList(NULL, 2, 0, &bytes) ||
        GetLastError() != ERROR_INSUFFICIENT_BUFFER || !bytes || bytes > 65536) goto done;
    attributes = HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, bytes);
    if (!attributes || !InitializeProcThreadAttributeList(attributes, 2, 0, &bytes)) goto done;
    attributes_ready = TRUE;
    HANDLE inherited[] = {input, child_output, null_io, lease};
    if (!SetHandleInformation(lease, HANDLE_FLAG_INHERIT, HANDLE_FLAG_INHERIT) ||
        !UpdateProcThreadAttribute(attributes, 0, PROC_THREAD_ATTRIBUTE_HANDLE_LIST, inherited, sizeof(inherited), NULL, NULL) ||
        !UpdateProcThreadAttribute(attributes, 0, PROC_THREAD_ATTRIBUTE_JOB_LIST, &job, sizeof(job), NULL, NULL)) goto done;
    STARTUPINFOEXW startup = {0};
    startup.StartupInfo.cb = sizeof(startup); startup.StartupInfo.dwFlags = STARTF_USESTDHANDLES;
    startup.StartupInfo.hStdInput = input; startup.StartupInfo.hStdOutput = child_output;
    startup.StartupInfo.hStdError = null_io; startup.lpAttributeList = attributes;
    if (!CreateProcessW(python, command, NULL, NULL, TRUE,
        CREATE_NO_WINDOW | CREATE_UNICODE_ENVIRONMENT | EXTENDED_STARTUPINFO_PRESENT,
        env, application, &startup.StartupInfo, &child)) goto done;
    CloseHandle(input); input = NULL; CloseHandle(child_output); child_output = NULL;
    writer.pipe = writer_pipe; writer.body = body; writer.length = (DWORD)length;
    thread = CreateThread(NULL, 0, write_request, &writer, 0, NULL);
    if (!thread) goto done;
    writer_pipe = NULL; /* Writer owns this handle until its confirmed exit. */
    char response[68]; size_t received = 0;
    ULONGLONG until = GetTickCount64() + INSPECT_TIMEOUT;
    while (GetTickCount64() < until) {
        DWORD available = 0, count = 0;
        if (!PeekNamedPipe(output, NULL, 0, NULL, &available, NULL)) {
            if (GetLastError() != ERROR_BROKEN_PIPE) goto done;
            break;
        }
        if (available) {
            if (available > sizeof(response) - received ||
                !ReadFile(output, response + received, available, &count, NULL) || !count) goto done;
            received += count;
            if (received > 67) goto done;
        } else { Sleep(5); }
    }
    DWORD code = 1;
    if (GetTickCount64() >= until || WaitForSingleObject(child.hProcess, 5000) != WAIT_OBJECT_0 ||
        WaitForSingleObject(thread, 5000) != WAIT_OBJECT_0 || !writer.complete ||
        !GetExitCodeProcess(child.hProcess, &code) || code || received != 67 || memcmp(response, expected, 67)) goto done;
    ok = 1;
done:
    if (job) CloseHandle(job); /* Only this read-only child's process tree. */
    if (thread) {
        CancelSynchronousIo(thread);
        if (WaitForSingleObject(thread, 5000) != WAIT_OBJECT_0) {
            /* Do not release storage still referenced by an unsettled OS call. */
            TerminateProcess(GetCurrentProcess(), 75); ExitProcess(75);
        }
        CloseHandle(thread);
    }
    if (child.hProcess) { WaitForSingleObject(child.hProcess, 5000); CloseHandle(child.hProcess); }
    if (child.hThread) CloseHandle(child.hThread);
    if (input) CloseHandle(input);
    if (writer_pipe) CloseHandle(writer_pipe);
    if (output) CloseHandle(output);
    if (child_output) CloseHandle(child_output);
    if (null_io != INVALID_HANDLE_VALUE) CloseHandle(null_io);
    if (attributes_ready) DeleteProcThreadAttributeList(attributes);
    if (attributes) HeapFree(GetProcessHeap(), 0, attributes);
    if (image != INVALID_HANDLE_VALUE) CloseHandle(image);
    bw_free_principals(&principals);
    return ok;
}

int bw_owner_inspection_command(const wchar_t *application, int argc, wchar_t **argv) {
    char id[37] = {0}, expected[67];
    struct bw_principals principals = {0};
    struct bw_namespace installed = {0};
    HANDLE directory = INVALID_HANDLE_VALUE, lease = INVALID_HANDLE_VALUE;
    BwOwnerChannel *channel = NULL;
    char *body = NULL; size_t length = 0;
    int result = 75;
    if (argc != 3 || !argv || !argv[1] || !argv[2] || wcslen(argv[2]) != 36 ||
        (wcscmp(argv[1], L"--branespace-package-inspect") &&
         wcscmp(argv[1], L"--branespace-package-preflight"))) goto done;
    int preflight = !wcscmp(argv[1], L"--branespace-package-preflight");
    for (unsigned i = 0; i < 36; ++i) { if (argv[2][i] > 127) goto done; id[i] = (char)argv[2][i]; }
    if (!bw_principals(&principals) ||
        (directory = bw_open_path(application, 1)) == INVALID_HANDLE_VALUE ||
        bw_access_profile(directory, &principals, 2, 1) != 2 ||
        branespace_windows_application_lease(application, &lease) != BRANESPACE_LEASE_OK ||
        !(channel = bw_owner_connect(id, 5000))) goto done;
    body = HeapAlloc(GetProcessHeap(), 0, INSPECT_LIMIT);
    if (!body || !bw_owner_receive(channel, body, INSPECT_LIMIT, &length, 10000)) goto done;
    int verified = request_ok(body, length, &principals, application, preflight, &installed) &&
        expected_reply(body, length, preflight, expected) &&
        inspect_child(application, lease, body, length, preflight, expected);
    /* Never forward child text, even on failure. Success can return only our
     * independently computed digest of the already-public request. */
    if (bw_owner_send(channel, verified ? expected : "-1\n", verified ? 67 : 3, 5000) && verified) result = 0;
done:
    if (body) HeapFree(GetProcessHeap(), 0, body);
    bw_owner_close(channel);
    bw_namespace_close(&installed);
    if (lease != INVALID_HANDLE_VALUE) CloseHandle(lease);
    if (directory != INVALID_HANDLE_VALUE) CloseHandle(directory);
    bw_free_principals(&principals);
    return result;
}
