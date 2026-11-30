/* Ordinary-user inspection and pre-stop preparation behind the verified native
 * installer channel. Read-only and mutating children have separate lifetimes;
 * neither entry admits storage changes, file replacement or elevation. */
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
#ifdef BRANESPACE_OWNER_CHANNEL_TRACE
#include <stdio.h>
#endif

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
        if (!bw_namespace_open(path, p, installed, preflight == 2) || wcscmp(path, installed->application) ||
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

struct writer { HANDLE pipe; const char *body; DWORD length; int complete, keep_open; };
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
    if (!w->keep_open) CloseHandle(w->pipe); /* Read-only requests end with EOF. */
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
    if (!extended_interpreter_path(python)) goto done;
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


static int preparation_hash(const char *body, size_t length, char text[65]) {
    BCRYPT_ALG_HANDLE algorithm = NULL;
    BCRYPT_HASH_HANDLE hash = NULL;
    BYTE digest[32]; int ok = 0;
    if (!length || length > BW_OWNER_PREPARATION_LIMIT ||
        BCryptOpenAlgorithmProvider(&algorithm, BCRYPT_SHA256_ALGORITHM, NULL, 0) < 0 ||
        BCryptCreateHash(algorithm, &hash, NULL, 0, NULL, 0, 0) < 0 ||
        BCryptHashData(hash, (PUCHAR)body, (ULONG)length, 0) < 0 ||
        BCryptFinishHash(hash, digest, sizeof(digest), 0) < 0) goto done;
    const char digits[] = "0123456789abcdef";
    for (unsigned i = 0; i < 32; ++i) {
        text[2*i] = digits[digest[i] >> 4]; text[2*i+1] = digits[digest[i] & 15];
    }
    text[64] = '\0'; ok = 1;
done:
    if (hash) BCryptDestroyHash(hash);
    if (algorithm) BCryptCloseAlgorithmProvider(algorithm, 0);
    return ok;
}

static int preparation_request(const char *body, size_t length, const char *id,
    const struct bw_principals *p, const wchar_t *application, struct bw_namespace *installed, int recovery) {
    size_t offset = strlen(BW_OWNER_PREPARATION_SCHEMA);
    char *preflight = NULL; int ok = 0;
    if (length > BW_OWNER_PREPARATION_LIMIT || length <= offset + 37 + 3*65 ||
        memcmp(body, BW_OWNER_PREPARATION_SCHEMA, offset) ||
        memcmp(body + offset, id, 36) || body[offset + 36] != '\n') return 0;
    offset += 37;
    for (unsigned field = 0; field < 3; ++field) {
        for (unsigned i = 0; i < 64; ++i) {
            char c = body[offset+i];
            if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'))) return 0;
        }
        if (body[offset+64] != '\n') return 0;
        offset += 65;
    }
    size_t prefix = strlen(BW_OWNER_PREFLIGHT_SCHEMA), bytes = prefix + length - offset;
    preflight = HeapAlloc(GetProcessHeap(), 0, bytes);
    if (!preflight) return 0;
    memcpy(preflight, BW_OWNER_PREFLIGHT_SCHEMA, prefix);
    memcpy(preflight + prefix, body + offset, length - offset);
    ok = request_ok(preflight, bytes, p, application, recovery ? 2 : 1, installed);
    HeapFree(GetProcessHeap(), 0, preflight);
    return ok;
}

/* Removal has no candidate path or private coordinates. Its common prefix
 * binds purpose, request, original inventory and this native application's path. */
static int removal_request(const char *body, size_t length, const char *id,
    const struct bw_principals *p, const wchar_t *application) {
    size_t offset = strlen(BW_CONSUMER_RETIREMENT_SCHEMA), lines = 0;
    char path[BW_OWNER_APPLICATION_LIMIT+1], *inspection = NULL;
    struct bw_namespace unused = {0};
    int ok = 0;
    if (length > BW_OWNER_PREPARATION_LIMIT || length <= offset+37+65 ||
        memcmp(body, BW_CONSUMER_RETIREMENT_SCHEMA, offset) ||
        memcmp(body+offset, id, 36) || body[offset+36] != '\n') return 0;
    offset += 37;
    for (unsigned i = 0; i < 64; ++i) {
        char c = body[offset+i];
        if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'))) return 0;
    }
    if (body[offset+64] != '\n') return 0;
    offset += 65;
    const char *end = memchr(body+offset, '\n', length-offset);
    int bytes = WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, application, -1,
        path, sizeof(path), NULL, NULL);
    if (!end || bytes <= 1 || (size_t)(end-(body+offset)) != (size_t)bytes-1 ||
        memcmp(body+offset, path, (size_t)bytes-1)) return 0;
    offset = (size_t)(end-body)+1;
    for (size_t i = offset; i < length; ++i) if (body[i] == '\n') ++lines;
    if (!lines || lines % 7 || lines > 64*7) return 0;
    size_t header = strlen(BW_OWNER_INSPECTION_SCHEMA), total = header+length-offset;
    inspection = HeapAlloc(GetProcessHeap(), 0, total);
    if (!inspection) return 0;
    memcpy(inspection, BW_OWNER_INSPECTION_SCHEMA, header);
    memcpy(inspection+header, body+offset, length-offset);
    ok = request_ok(inspection, total, p, application, 0, &unused);
    HeapFree(GetProcessHeap(), 0, inspection);
    return ok;
}

static size_t preparation_reply(char out[96], const char *state, const char *digest) {
    size_t size = strlen(state);
    if (size > 28) return 0;
    memcpy(out, state, size); out[size++] = '\n';
    memcpy(out + size, digest, 64); size += 64; out[size++] = '\n';
    return size;
}

/* Only one bounded frame is consumed. Extra/oversized output is not a public
 * diagnostic and never crosses into the installer. */
static int preparation_read(HANDLE output, char out[96], size_t *length) {
    BYTE packet[100]; size_t used = 0, wanted = 4;
    ULONGLONG until = GetTickCount64() + INSPECT_TIMEOUT;
    while (used < wanted && GetTickCount64() < until) {
        DWORD available = 0, count = 0;
        if (!PeekNamedPipe(output, NULL, 0, NULL, &available, NULL)) return 0;
        if (!available) { Sleep(5); continue; }
        DWORD size = (DWORD)(wanted - used);
        if (size > available) size = available;
        if (!ReadFile(output, packet + used, size, &count, NULL) || !count || count > size) return 0;
        used += count;
        if (used == 4 && wanted == 4) {
            DWORD payload_size = ((DWORD)packet[0] << 24) | ((DWORD)packet[1] << 16) |
                ((DWORD)packet[2] << 8) | packet[3];
            if (!payload_size || payload_size > 96) return 0;
            wanted += payload_size;
        }
    }
    if (used != wanted) return 0;
    *length = wanted - 4; memcpy(out, packet + 4, *length);
    return 1;
}

static int preparation_write(HANDLE input, const char *body, size_t length) {
    BYTE packet[100]; struct writer w = {0};
    if (!length || length > 96) return 0;
    packet[0] = packet[1] = packet[2] = 0; packet[3] = (BYTE)length;
    memcpy(packet + 4, body, length);
    w.pipe = input; w.body = (const char *)packet; w.length = (DWORD)length + 4; w.keep_open = 1;
    HANDLE thread = CreateThread(NULL, 0, write_request, &w, 0, NULL);
    if (!thread) return 0;
    DWORD settled = WaitForSingleObject(thread, 10000);
    if (settled != WAIT_OBJECT_0) {
        CancelSynchronousIo(thread);
        if (WaitForSingleObject(thread, 5000) != WAIT_OBJECT_0) {
            /* This native bridge has no kill-on-close child job. Do not free
             * buffers still referenced by Windows or terminate its participant. */
            TerminateProcess(GetCurrentProcess(), 75); ExitProcess(75);
        }
    }
    CloseHandle(thread);
    return settled == WAIT_OBJECT_0 && w.complete;
}

static int preparation_relay(BwOwnerChannel *channel, HANDLE output, HANDLE input,
    HANDLE process, HANDLE initial_writer, const struct writer *initial, const char *digest,
    struct bw_namespace *installed, int purpose) {
    int retirement = purpose == 1, recovery = purpose == 2;
    char expected[96], response[96], command[96]; size_t size, received = 0;
    size = preparation_reply(expected, "inspected", digest);
    if (!preparation_read(output, response, &received) || received != size ||
        memcmp(response, expected, size) || WaitForSingleObject(initial_writer, 5000) != WAIT_OBJECT_0 ||
        !initial->complete || !bw_owner_send(channel, expected, size, 5000)) return 0;
    int state = 0; /* inspected, prepared, stopping, stopped, admitted, selected, cancelled, published, completed, backed up */
    static const struct transition {
        int before, after;
        const char *command, *reply;
    } update_transitions[] = {
        {0, 1, "prepare", "ready"}, {1, 2, "stop", "stopped"},
        {3, 9, "backup", "backed_up"}, {9, 4, "admit", "admitted"},
        {3, 3, "hold", "held"}, {9, 9, "hold", "held"}, {4, 5, "select", "selected"},
        {5, 7, "publish", "published"}, {7, 8, "complete", "completed"},
        {0, 6, "cancel", "cancelled"}, {1, 6, "cancel", "cancelled"}
    };
    static const struct transition removal_transitions[] = {
        {0, 1, "prepare", "ready"}, {1, 8, "retire", "completed"},
        {0, 6, "cancel", "cancelled"}, {1, 6, "cancel", "cancelled"}
    };
    const struct transition *transitions = retirement ? removal_transitions : update_transitions;
    size_t transition_count = retirement ? sizeof(removal_transitions)/sizeof(*removal_transitions) :
        sizeof(update_transitions)/sizeof(*update_transitions);
    for (;;) {
        if (!bw_owner_receive(channel, command, sizeof(command), &received, 120000)) return 0;
        const struct transition *transition = NULL;
        for (size_t i = 0; i < transition_count; ++i) {
            if (transitions[i].before != state) continue;
            size = preparation_reply(expected, transitions[i].command, digest);
            if (received == size && !memcmp(command, expected, size)) {
                transition = &transitions[i]; break;
            }
        }
        if (!transition || (recovery && transition->after == 6)) return 0;
        int backup = !retirement && state == 3 && transition->after == 9;
        state = transition->after; /* No next request is read before the exact reply. */
        int stop = state == 2, terminal = state == 6 || state == 8;
        if (!preparation_write(input, command, received)) return 0;
        size = preparation_reply(expected, transition->reply, digest);
        for (;;) {
            if (!preparation_read(output, response, &received)) return 0;
            if (received == size && !memcmp(response, expected, size)) break;
            char pulse[96]; size_t pulse_size = preparation_reply(pulse, "backing_up", digest);
            if (!backup || received != pulse_size || memcmp(response, pulse, pulse_size) ||
                !bw_owner_send(channel, pulse, pulse_size, 5000)) return 0;
        }
        if (stop) {
            /* The exact private stopped reply proves settlement under the
             * installer's reservation. Keep its protected parent namespace,
             * but release this directory reader before acknowledging stop:
             * retaining it would prohibit the installation owner's later move.
             * No file is renamed and no private custody is released here. */
            if (!installed || (installed->app == INVALID_HANDLE_VALUE && !recovery) ||
                (installed->app != INVALID_HANDLE_VALUE && !CloseHandle(installed->app))) return 0;
            installed->app = INVALID_HANDLE_VALUE;
            state = 3;
        }
        if (terminal) {
            DWORD exit_code = 1;
            /* Child acknowledgement alone is insufficient: its private contexts
             * and process must settle before the native terminal reply. */
            if (WaitForSingleObject(process, INFINITE) != WAIT_OBJECT_0 ||
                !GetExitCodeProcess(process, &exit_code) || exit_code) return 0;
        }
        if (!bw_owner_send(channel, expected, size, 5000)) return 0;
        if (terminal) return 1;
    }
}

static int preparation_child(const wchar_t *application, HANDLE lease,
    const char *body, size_t length, BwOwnerChannel *channel, const wchar_t *id, const char *digest,
    struct bw_namespace *installed, int purpose) {
    wchar_t python[COMMAND_LIMIT], command[COMMAND_LIMIT] = {0};
    wchar_t env[PATH_CAPACITY * 2 + 256] = {0};
    struct bw_principals principals = {0};
    HANDLE image = INVALID_HANDLE_VALUE, job = NULL, null_io = INVALID_HANDLE_VALUE;
    HANDLE input = NULL, writer_pipe = NULL, output = NULL, child_output = NULL, thread = NULL;
    LPPROC_THREAD_ATTRIBUTE_LIST attributes = NULL;
    BOOL attributes_ready = FALSE;
    PROCESS_INFORMATION child = {0};
    struct writer writer = {0};
    BYTE *packet = NULL;
    int ok = 0;
    if (!bw_principals(&principals) ||
        FAILED(StringCchPrintfW(python, COMMAND_LIMIT, L"%s\\runtime\\python.exe", application)) ||
        (image = bw_open_path(python, 0)) == INVALID_HANDLE_VALUE ||
        bw_access_profile(image, &principals, 2, 0) != 2 || !environment(env, sizeof(env)/sizeof(*env), lease)) goto done;
    if (!extended_interpreter_path(python)) goto done;
    const wchar_t *arguments[] = {python, L"-I", L"-B", L"-m",
        L"branespace.app.runtime.custody.updates",
        purpose == 1 ? L"--package-owner-retire" : purpose == 2 ? L"--package-owner-repair" :
            L"--package-owner-prepare", application, id};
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
    limits.BasicLimitInformation.LimitFlags = 0; /* Mutating child must survive bridge loss. */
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
    if (!length || length > BW_OWNER_PREPARATION_LIMIT) goto done;
    packet = HeapAlloc(GetProcessHeap(), 0, length + 4);
    if (!packet) goto done;
    DWORD bytes_out = (DWORD)length;
    packet[0] = (BYTE)(bytes_out >> 24); packet[1] = (BYTE)(bytes_out >> 16);
    packet[2] = (BYTE)(bytes_out >> 8); packet[3] = (BYTE)bytes_out;
    memcpy(packet + 4, body, length);
    writer.pipe = writer_pipe; writer.body = (const char *)packet;
    writer.length = bytes_out + 4; writer.keep_open = 1;
    thread = CreateThread(NULL, 0, write_request, &writer, 0, NULL);
    if (!thread) goto done;
    writer_pipe = NULL; /* Writer owns this handle until its confirmed exit. */
    ok = preparation_relay(channel, output, writer.pipe, child.hProcess, thread, &writer, digest, installed, purpose);
done:
    if (thread) {
        CancelSynchronousIo(thread);
        if (WaitForSingleObject(thread, 5000) != WAIT_OBJECT_0) {
            TerminateProcess(GetCurrentProcess(), 75); ExitProcess(75);
        }
        CloseHandle(thread);
        CloseHandle(writer.pipe);
    }
    if (writer_pipe) CloseHandle(writer_pipe);
    if (input) CloseHandle(input);
    if (output) CloseHandle(output);
    if (child_output) CloseHandle(child_output);
    /* EOF cancels only pre-stop preparation; later interruption retains its
     * journal and protected hold. Never kill a settling participant. */
    if (child.hProcess) { WaitForSingleObject(child.hProcess, INFINITE); CloseHandle(child.hProcess); }
    if (child.hThread) CloseHandle(child.hThread);
    if (job) CloseHandle(job); /* No KILL_ON_JOB_CLOSE for this operation. */
    if (packet) HeapFree(GetProcessHeap(), 0, packet);
    if (null_io != INVALID_HANDLE_VALUE) CloseHandle(null_io);
    if (attributes_ready) DeleteProcThreadAttributeList(attributes);
    if (attributes) HeapFree(GetProcessHeap(), 0, attributes);
    if (image != INVALID_HANDLE_VALUE) CloseHandle(image);
    bw_free_principals(&principals);
    return ok;
}

int bw_owner_preparation_command(const wchar_t *application, int argc, wchar_t **argv) {
    char id[37] = {0}, digest[65] = {0};
    struct bw_principals principals = {0};
    struct bw_namespace installed = {0};
    HANDLE directory = INVALID_HANDLE_VALUE, lease = INVALID_HANDLE_VALUE;
    BwOwnerChannel *channel = NULL;
    char *body = NULL; size_t length = 0;
    int result = 75, recovery = 0;
    const char *stage = "preparation-entry";
    if (argc != 3 || !argv || !argv[1] || !argv[2] || wcslen(argv[2]) != 36 ||
        (wcscmp(argv[1], L"--branespace-package-update") &&
         wcscmp(argv[1], L"--branespace-package-retire") &&
         wcscmp(argv[1], L"--branespace-package-repair"))) goto done;
    int retirement = !wcscmp(argv[1], L"--branespace-package-retire");
    recovery = !wcscmp(argv[1], L"--branespace-package-repair");
    for (unsigned i = 0; i < 36; ++i) { if (argv[2][i] > 127) goto done; id[i] = (char)argv[2][i]; }
    stage = "preparation-custody";
    if (!bw_principals(&principals) ||
        (directory = bw_open_path(application, 1)) == INVALID_HANDLE_VALUE ||
        bw_access_profile(directory, &principals, 2, 1) != 2 ||
        branespace_windows_application_lease(application, &lease) != BRANESPACE_LEASE_OK ||
        !(channel = bw_owner_connect(id, 5000))) goto done;
    stage = "preparation-request";
    body = HeapAlloc(GetProcessHeap(), 0, BW_OWNER_PREPARATION_LIMIT);
    if (!body || !bw_owner_receive(channel, body, BW_OWNER_PREPARATION_LIMIT, &length, 10000) ||
        !preparation_hash(body, length, digest)) goto done;
    /* The verified installer chooses the original logical ID in the bound body.
     * argv carries only this fresh transport attempt; it cannot replace that ID. */
    stage = "preparation-binding";
    wchar_t logical[37];
    if (recovery) {
        size_t prefix = strlen(BW_OWNER_PREPARATION_SCHEMA);
        if (length <= prefix + 36 || memcmp(body, BW_OWNER_PREPARATION_SCHEMA, prefix)) goto done;
        for (unsigned i = 0; i < 36; ++i) {
            char c = body[prefix+i];
            if (i == 8 || i == 13 || i == 18 || i == 23) { if (c != '-') goto done; }
            else if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'))) goto done;
            logical[i] = (wchar_t)c; id[i] = c;
        }
        logical[36] = L'\0';
        if (!wcscmp(logical, argv[2])) goto done;
    }
    int valid = retirement ? removal_request(body, length, id, &principals, application) :
        preparation_request(body, length, id, &principals, application, &installed, recovery);
    stage = valid ? "preparation-private" : "preparation-validation";
    if (valid && preparation_child(application, lease, body, length, channel, recovery ? logical : argv[2], digest,
        &installed, retirement ? 1 : recovery ? 2 : 0)) result = 0;
    else {
        char reply[96]; size_t size = preparation_reply(reply, "unavailable", digest);
        bw_owner_send(channel, reply, size, 5000);
    }
done:
#ifdef BRANESPACE_OWNER_CHANNEL_TRACE
    if (result && recovery) fprintf(stderr, "owner-channel %s native=%lu\n", stage, (unsigned long)GetLastError());
#else
    (void)stage;
#endif
    if (body) HeapFree(GetProcessHeap(), 0, body);
    bw_owner_close(channel);
    bw_namespace_close(&installed);
    if (lease != INVALID_HANDLE_VALUE) CloseHandle(lease);
    if (directory != INVALID_HANDLE_VALUE) CloseHandle(directory);
    bw_free_principals(&principals);
    return result;
}
