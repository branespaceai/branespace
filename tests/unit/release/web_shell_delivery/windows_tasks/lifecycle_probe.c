/* Inert fixture for the real native scheduler adapter. No Core, Python,
 * database, durable update state or application replacement is exercised. */
#define _WIN32_WINNT 0x0A00
#include <windows.h>
#include <sddl.h>
#include <strsafe.h>
#include <stdio.h>
#include <string.h>
#include "owner_launch.h"
#include "owner_channel.h"

static int event_name(const wchar_t *id, wchar_t name[96]) {
    if (!id || wcslen(id) != 36) return 0;
    for (size_t i = 0; i < 36; ++i) {
        wchar_t c = id[i];
        if (i == 8 || i == 13 || i == 18 || i == 23) { if (c != L'-') return 0; }
        else if (!((c >= L'0' && c <= L'9') || (c >= L'a' && c <= L'f'))) return 0;
    }
    return SUCCEEDED(StringCchPrintfW(name, 96, L"Global\\BranespaceTaskRnD.%s", id));
}

static HANDLE release_event(const wchar_t *id, const wchar_t *owner) {
    wchar_t name[96], text[512];
    PSECURITY_DESCRIPTOR descriptor = NULL;
    HANDLE event = NULL;
    if (!event_name(id, name) || FAILED(StringCchPrintfW(text, 512,
        L"O:BAG:BAD:P(A;;GA;;;BA)(A;;GA;;;SY)(A;;0x100000;;;%s)S:(ML;;NW;;;ME)", owner)) ||
        !ConvertStringSecurityDescriptorToSecurityDescriptorW(text, 1, &descriptor, NULL)) return NULL;
    SECURITY_ATTRIBUTES security = {sizeof(security), descriptor, FALSE};
    SetLastError(ERROR_SUCCESS);
    event = CreateEventW(&security, TRUE, FALSE, name);
    DWORD error = GetLastError();
    LocalFree(descriptor);
    if (event && error == ERROR_ALREADY_EXISTS) { CloseHandle(event); return NULL; }
    return event;
}

static int peer(const wchar_t *id) {
    wchar_t name[96]; char request_id[37];
    if (!event_name(id, name) || !WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS,
        id, -1, request_id, sizeof(request_id), NULL, NULL)) return 2;
    BwOwnerChannel *channel = bw_owner_connect(request_id, 10000);
    HANDLE event = NULL;
    int code = 3;
    if (!channel || !(event = OpenEventW(SYNCHRONIZE, FALSE, name)) ||
        !bw_owner_send(channel, "fixture-ready\n", 14, 1000)) goto done;
    /* Only this inert test process has a bounded escape. A product participant
     * must instead reconcile its durable update state and private custody. */
    if (WaitForSingleObject(event, 120000) != WAIT_OBJECT_0) goto done;
    bw_owner_send(channel, "fixture-cancelled\n", 18, 1000);
    code = 0;
done:
    if (event) CloseHandle(event);
    bw_owner_close(channel);
    return code;
}

static int instruction(const char *expected) {
    char value[32];
    return fgets(value, sizeof(value), stdin) && !strcmp(value, expected);
}

static int matches(BwOwnerChannel *channel, const char *expected) {
    char value[64]; size_t size = 0;
    return bw_owner_receive(channel, value, sizeof(value), &size, 10000) &&
        size == strlen(expected) && !memcmp(value, expected, size);
}

static int controller(int argc, wchar_t **argv) {
    if (argc != 6) return 2;
    int live = !wcscmp(argv[1], L"live");
    if (!live && wcscmp(argv[1], L"definition")) return 2;
    int abandon = !wcscmp(argv[5], L"abandon");
    int changed = !wcscmp(argv[5], L"changed");
    if (!abandon && !changed && wcscmp(argv[5], L"cancel")) return 2;
    char sid[184], id[37];
    if (!WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, argv[3], -1, sid, sizeof(sid), NULL, NULL) ||
        !WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, argv[4], -1, id, sizeof(id), NULL, NULL)) return 2;
    BwOwnerLaunch *launch = bw_owner_launch_update(argv[2], argv[3], argv[4]);
    BwOwnerChannel *channel = live ? bw_owner_listen(sid, id) : NULL;
    HANDLE event = live && channel ? release_event(argv[4], argv[3]) : NULL;
    int code = 3; const char *stage = "register";
    /* Neither public cleanup entry may treat an unstarted participant as done. */
    ULONGLONG until = GetTickCount64() + 10000;
    if (!launch || (live && (!channel || !event)) || bw_owner_launch_finish(launch, 100) ||
        bw_owner_launch_complete_update(launch, BW_OWNER_UPDATE_CANCELLED, 100) ||
        !bw_owner_launch_start(launch, until) || bw_owner_launch_start(launch, until)) goto done;
    puts("task-registered"); fflush(stdout);
    if (!live) {
        if (!instruction("release\n") || bw_owner_launch_finish(launch, 100) ||
            bw_owner_launch_complete_update(launch, (enum bw_owner_update_terminal)0, 100)) goto done;
        puts("unconfirmed-task-retained"); code = 0; goto done;
    }
    stage = "receive-ready";
    if (!bw_owner_accept(channel, 10000) || !matches(channel, "fixture-ready\n")) goto done;
    /* An intentionally premature terminal claim must not stop a running peer.
     * Real callers may supply a terminal value only after the verified reply. */
    if (bw_owner_launch_finish(launch, 100) ||
        bw_owner_launch_complete_update(launch, BW_OWNER_UPDATE_CANCELLED, 100)) goto done;
    puts("live-owner-retained"); fflush(stdout);
    if (abandon) {
        if (!instruction("abandon\n")) goto done;
        /* The ordinary fixture retains its event handle; a separate test owner
         * releases it after proving the real installer process has disappeared. */
        puts("unconfirmed-task-retained"); code = 0; goto done;
    }
    stage = "read-cancel";
    if (!instruction("cancel\n")) goto done;
    stage = "signal-cancel";
    if (!SetEvent(event)) goto done;
    stage = "receive-terminal";
    if (!matches(channel, "fixture-cancelled\n")) goto done;
    stage = "settle-task";
    int complete = bw_owner_launch_complete_update(launch, BW_OWNER_UPDATE_CANCELLED, 5000);
    if (complete != !changed) goto done;
    puts(changed ? "altered-task-retained" : "cooperative-terminal-cleanup");
    code = 0;
done:
    if (code) fprintf(stderr, "fixture-stage=%s error=%lu\n", stage, (unsigned long)GetLastError());
    if (event) { if (code && !abandon) SetEvent(event); CloseHandle(event); }
    bw_owner_close(channel); bw_owner_launch_release(launch);
    return code;
}

int wmain(int argc, wchar_t **argv) {
    if (argc == 3 && !wcscmp(argv[1], L"--branespace-package-update")) return peer(argv[2]);
    return controller(argc, argv);
}
