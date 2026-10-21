/* Inert caller of the installer-only guard; no Core, database or replacement. */
#define _WIN32_WINNT 0x0A00
#include <windows.h>
#include <stdio.h>
#include <wchar.h>
#include <string.h>
#include "application_guard.h"

int wmain(int argc, wchar_t **argv) {
    if (argc != 5) return 91;
    enum branespace_windows_guard_mode mode;
    if (!wcscmp(argv[1], L"begin")) mode = BRANESPACE_GUARD_BEGIN;
    else if (!wcscmp(argv[1], L"resume")) mode = BRANESPACE_GUARD_RESUME;
    else if (!wcscmp(argv[1], L"initial")) mode = BRANESPACE_GUARD_INITIAL;
    else if (!wcscmp(argv[1], L"reserve")) mode = BRANESPACE_GUARD_RESERVE;
    else return 91;
    char request[1024];
    int length = WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, argv[3], -1,
                                   request, sizeof(request), NULL, NULL);
    if (length < 2) return 91;
    BranespaceWindowsUpdateGuard *guard = NULL;
    int result = branespace_windows_update_guard(argv[2], request, (DWORD)(length - 1),
                                                mode, &guard);
    if (result != BRANESPACE_GUARD_OK) return result;
    if (mode == BRANESPACE_GUARD_RESERVE) {
        puts("held"); fflush(stdout);
        for (;;) {
            char command[16];
            if (!fgets(command, sizeof(command), stdin)) {
                branespace_windows_update_guard_close(guard); return 92;
            }
            if (!strcmp(command, "close\n")) return branespace_windows_update_guard_close(guard);
            if (strcmp(command, "claim\n")) {
                branespace_windows_update_guard_close(guard); return 91;
            }
            printf("claim=%d\n", branespace_windows_update_guard_claim(guard)); fflush(stdout);
        }
    }
    HANDLE event = OpenEventW(SYNCHRONIZE, FALSE, argv[4]);
    if (!event) { branespace_windows_update_guard_close(guard); return 92; }
    puts("held"); fflush(stdout);
    DWORD waited = WaitForSingleObject(event, 30000);
    CloseHandle(event);
    result = branespace_windows_update_guard_close(guard);
    return waited == WAIT_OBJECT_0 ? result : 93;
}
