/* Disposable native account-channel conformance. No application command runs. */
#define _WIN32_WINNT 0x0A00
#include <windows.h>
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include <sddl.h>
#include <strsafe.h>
#include "owner_channel.h"

static int name_for(const char *sid, const char *id, wchar_t name[384]) {
    return SUCCEEDED(StringCchPrintfW(name, 384, L"\\\\.\\pipe\\Branespace.PackageOwner.%hs.%hs", sid, id));
}
static void ready(void) { puts("ready"); fflush(stdout); }
static void sleep_ms(DWORD ms) { Sleep(ms); }

static int server(const char *sid, const char *id, const char *scenario) {
    BwOwnerChannel *channel = bw_owner_listen(sid, id);
    if (!channel) { printf("listen-failed %lu\n", GetLastError()); return 10; }
    BwOwnerChannel *duplicate = bw_owner_listen(sid, id);
    if (duplicate) { bw_owner_close(duplicate); bw_owner_close(channel); return 11; }
    ready();
    /* Time the silent handshake only after the parent observes a connected
     * client. Account creation/process startup is not a protocol deadline. */
    int silent = !strcmp(scenario, "silent");
    if (silent) {
        char command[16];
        if (!fgets(command, sizeof(command), stdin) || strcmp(command, "accept\n")) {
            bw_owner_close(channel); return 18;
        }
    }
    ULONGLONG started = GetTickCount64();
    int accepted = bw_owner_accept(channel, silent ? 250 : 5000);
    ULONGLONG handshake_elapsed = GetTickCount64() - started;
    if (!strcmp(scenario, "silent") || !strcmp(scenario, "impersonation") || !strcmp(scenario, "elevated")) {
        int again = bw_owner_accept(channel, 100);
        bw_owner_close(channel);
        return !accepted && !again && (!silent || handshake_elapsed < 1500) ? 0 : 12;
    }
    if (!accepted) { bw_owner_close(channel); return 13; }
    if (!strcmp(scenario, "partial") || !strcmp(scenario, "oversized") || !strcmp(scenario, "empty")) {
        char data[64]; size_t count = 999;
        int received = bw_owner_receive(channel, data, sizeof(data), &count, 1000);
        int replay = bw_owner_send(channel, "again", 5, 100);
        bw_owner_close(channel);
        return !received && !count && !replay ? 0 : 14;
    }
    if (!strcmp(scenario, "deadline")) {
        char data[64]; size_t count;
        ULONGLONG before = GetTickCount64();
        int received = bw_owner_receive(channel, data, sizeof(data), &count, 100);
        ULONGLONG elapsed = GetTickCount64() - before;
        int replay = bw_owner_send(channel, "again", 5, 100);
        bw_owner_close(channel);
        return !received && !count && !replay && elapsed < 1500 ? 0 : 15;
    }
    BYTE *body = HeapAlloc(GetProcessHeap(), 0, BW_OWNER_FRAME_LIMIT);
    if (!body) { bw_owner_close(channel); return 16; }
    for (DWORD i = 0; i < BW_OWNER_FRAME_LIMIT; ++i) body[i] = (BYTE)(i % 251);
    int sent = bw_owner_send(channel, body, BW_OWNER_FRAME_LIMIT, 5000);
    char reply[64]; size_t length = 0;
    int received = sent && bw_owner_receive(channel, reply, sizeof(reply), &length, 5000);
    int valid = received && length == 8 && !memcmp(reply, "verified", 8);
    HeapFree(GetProcessHeap(), 0, body); bw_owner_close(channel);
    return valid ? 0 : 17;
}

static int client(const char *id, const char *scenario) {
    BwOwnerChannel *channel = bw_owner_connect(id, 5000);
    if (!strcmp(scenario, "reject")) {
        if (channel) { bw_owner_close(channel); return 20; }
        return 0;
    }
    if (!channel) { printf("connect-failed %lu\n", GetLastError()); return 21; }
    if (!strcmp(scenario, "deadline")) { sleep_ms(500); bw_owner_close(channel); return 0; }
    BYTE *body = HeapAlloc(GetProcessHeap(), 0, BW_OWNER_FRAME_LIMIT);
    size_t length = 0;
    int valid = body && bw_owner_receive(channel, body, BW_OWNER_FRAME_LIMIT, &length, 5000) &&
        length == BW_OWNER_FRAME_LIMIT;
    if (valid) for (DWORD i = 0; i < BW_OWNER_FRAME_LIMIT; ++i) {
        if (body[i] != (BYTE)(i % 251)) { valid = 0; break; }
    }
    int sent = valid && bw_owner_send(channel, "verified", 8, 5000);
    if (body) HeapFree(GetProcessHeap(), 0, body);
    bw_owner_close(channel);
    return sent ? 0 : 22;
}

static int lower_integrity(void) {
    HANDLE token = NULL;
    BYTE low[SECURITY_MAX_SID_SIZE];
    DWORD size = sizeof(low);
    if (!CreateWellKnownSid(WinLowLabelSid, NULL, low, &size) ||
        !OpenProcessToken(GetCurrentProcess(), TOKEN_ADJUST_DEFAULT | TOKEN_QUERY, &token)) return 0;
    TOKEN_MANDATORY_LABEL label = {{low, SE_GROUP_INTEGRITY}};
    int ok = SetTokenInformation(token, TokenIntegrityLevel, &label,
        (DWORD)sizeof(label) + GetLengthSid(low));
    CloseHandle(token);
    return ok;
}

/* Raw misuse cannot get a successful channel from the product implementation. */
static int raw_client(const char *sid, const char *id, const char *scenario) {
    wchar_t name[384];
    if (!name_for(sid, id, name)) return 30;
    if (!strcmp(scenario, "low") && !lower_integrity()) return 38;
    DWORD flags = SECURITY_SQOS_PRESENT | SECURITY_EFFECTIVE_ONLY |
        (!strcmp(scenario, "impersonation") ? SECURITY_IMPERSONATION : SECURITY_IDENTIFICATION);
    HANDLE pipe = CreateFileW(name, READ_CONTROL | SYNCHRONIZE | FILE_READ_DATA | FILE_WRITE_DATA,
        0, NULL, OPEN_EXISTING, flags, NULL);
    if (!strcmp(scenario, "foreign") || !strcmp(scenario, "low")) {
        if (pipe != INVALID_HANDLE_VALUE) { CloseHandle(pipe); return 31; }
        DWORD failure = GetLastError();
        if (failure != ERROR_ACCESS_DENIED) printf("foreign-open-failure %lu\n", failure);
        return failure == ERROR_ACCESS_DENIED ? 0 : 32;
    }
    if (pipe == INVALID_HANDLE_VALUE) { printf("raw-open-failure %lu\n", GetLastError()); return 33; }
    if (!strcmp(scenario, "silent")) {
        ready();
        char command[16];
        int released = fgets(command, sizeof(command), stdin) && !strcmp(command, "release\n");
        CloseHandle(pipe); return released ? 0 : 39;
    }
    BYTE hello = 0x41, ack = 0; DWORD count = 0;
    if (!WriteFile(pipe, &hello, 1, &count, NULL) || count != 1) { CloseHandle(pipe); return 34; }
    BOOL got = ReadFile(pipe, &ack, 1, &count, NULL);
    if (!strcmp(scenario, "impersonation") || !strcmp(scenario, "elevated")) {
        CloseHandle(pipe); return !got || count == 0 ? 0 : 35;
    }
    if (!got || count != 1 || ack != 0x42) { CloseHandle(pipe); return 36; }
    BYTE header[4] = {0, 0, 0, 8};
    if (!strcmp(scenario, "empty")) memset(header, 0, sizeof(header));
    if (!strcmp(scenario, "oversized")) memset(header, 255, sizeof(header));
    int ok = WriteFile(pipe, header, 4, &count, NULL) && count == 4;
    if (!strcmp(scenario, "partial")) ok = ok && WriteFile(pipe, "two", 3, &count, NULL) && count == 3;
    CloseHandle(pipe); return ok ? 0 : 37;
}

static int rogue_server(const char *sid, const char *id) {
    wchar_t name[384], sddl[1024];
    PSECURITY_DESCRIPTOR descriptor = NULL;
    if (!name_for(sid, id, name) ||
        FAILED(StringCchPrintfW(sddl, 1024, L"O:%hsD:P(A;;FA;;;%hs)(A;;FA;;;BA)(A;;FA;;;SY)", sid, sid)) ||
        !ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, 1, &descriptor, NULL)) return 40;
    SECURITY_ATTRIBUTES attributes = {sizeof(attributes), descriptor, FALSE};
    HANDLE pipe = CreateNamedPipeW(name, PIPE_ACCESS_DUPLEX | FILE_FLAG_FIRST_PIPE_INSTANCE,
        PIPE_TYPE_BYTE | PIPE_REJECT_REMOTE_CLIENTS, 1, 4096, 4096, 5000, &attributes);
    LocalFree(descriptor);
    if (pipe == INVALID_HANDLE_VALUE) return 41;
    ready();
    BOOL connected = ConnectNamedPipe(pipe, NULL);
    if (!connected && GetLastError() != ERROR_PIPE_CONNECTED) { CloseHandle(pipe); return 42; }
    BYTE hello; DWORD count = 0;
    BOOL read = ReadFile(pipe, &hello, 1, &count, NULL);
    CloseHandle(pipe);
    return !read || count == 0 ? 0 : 43; /* Client sends nothing to a forged owner. */
}

/* Bounded access-mask experiment: no application or update protocol payload. */
static int access_server(const char *sid, const char *id, const char *mask) {
    wchar_t name[384], sddl[1024];
    DWORD access = strtoul(mask, NULL, 16);
    PSECURITY_DESCRIPTOR descriptor = NULL;
    if (!name_for(sid, id, name) ||
        FAILED(StringCchPrintfW(sddl, 1024,
            L"O:BAD:P(A;;FA;;;BA)(A;;FA;;;SY)(A;;0x%x;;;%hs)S:(ML;;NW;;;ME)",
            (unsigned)access, sid)) ||
        !ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, 1, &descriptor, NULL)) return 45;
    SECURITY_ATTRIBUTES attributes = {sizeof(attributes), descriptor, FALSE};
    HANDLE pipe = CreateNamedPipeW(name, PIPE_ACCESS_DUPLEX | FILE_FLAG_FIRST_PIPE_INSTANCE,
        PIPE_TYPE_BYTE | PIPE_REJECT_REMOTE_CLIENTS, 1, 4096, 4096, 5000, &attributes);
    LocalFree(descriptor);
    if (pipe == INVALID_HANDLE_VALUE) return 46;
    /* The parent must observe the client result before retiring this inert
     * pipe. A timed sleep races slower account/process startup on hosted VMs.
     * Parent process deadlines and fixture cleanup bound a failed exchange. */
    ready();
    char instruction[16];
    int released = fgets(instruction, sizeof(instruction), stdin) &&
        !strcmp(instruction, "release\n");
    CloseHandle(pipe);
    return released ? 0 : 49;
}

static int access_client(const char *sid, const char *id, const char *mask) {
    wchar_t name[384];
    if (!name_for(sid, id, name)) return 47;
    HANDLE pipe = CreateFileW(name, 0x120003, 0, NULL, OPEN_EXISTING,
        FILE_FLAG_OVERLAPPED | SECURITY_SQOS_PRESENT | SECURITY_IDENTIFICATION | SECURITY_EFFECTIVE_ONLY, NULL);
    DWORD error = pipe == INVALID_HANDLE_VALUE ? GetLastError() : 0;
    if (pipe != INVALID_HANDLE_VALUE) CloseHandle(pipe);
    printf("access-mask=%s open-result=%lu\n", mask, error);
    fflush(stdout);
    DWORD expected = !strcmp(mask, "120083") || !strcmp(mask, "120183") ||
        !strcmp(mask, "1f01ff") ? ERROR_SUCCESS : ERROR_ACCESS_DENIED;
    return error == expected ? 0 : 48;
}

int main(int argc, char **argv) {
    if (argc != 5) return 90;
    if (!strcmp(argv[1], "access-server")) return access_server(argv[2], argv[3], argv[4]);
    if (!strcmp(argv[1], "access-client")) return access_client(argv[2], argv[3], argv[4]);
    if (!strcmp(argv[1], "server")) return server(argv[2], argv[3], argv[4]);
    if (!strcmp(argv[1], "client")) return client(argv[3], argv[4]);
    if (!strcmp(argv[1], "raw")) return raw_client(argv[2], argv[3], argv[4]);
    if (!strcmp(argv[1], "rogue")) return rogue_server(argv[2], argv[3]);
    if (!strcmp(argv[1], "cannot-listen")) {
        BwOwnerChannel *c = bw_owner_listen(argv[2], argv[3]);
        if (c) { bw_owner_close(c); return 44; }
        return 0;
    }
    return 91;
}
