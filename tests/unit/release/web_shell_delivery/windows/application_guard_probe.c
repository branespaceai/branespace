/* Inert caller of the installer-only guard; no Core, database or replacement. */
#define _WIN32_WINNT 0x0A00
#include <windows.h>
#include <stdio.h>
#include <wchar.h>
#include "application_guard.h"

int wmain(int argc, wchar_t **argv) {
    if (argc != 5 || (wcscmp(argv[1], L"begin") && wcscmp(argv[1], L"resume"))) return 91;
    char request[1024];
    int length = WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, argv[3], -1,
                                   request, sizeof(request), NULL, NULL);
    if (length < 2) return 91;
    BranespaceWindowsUpdateGuard *guard = NULL;
    int result = branespace_windows_update_guard(argv[2], request, (DWORD)(length - 1),
                                                !wcscmp(argv[1], L"resume"), &guard);
    if (result != BRANESPACE_GUARD_OK) return result;
    HANDLE event = OpenEventW(SYNCHRONIZE, FALSE, argv[4]);
    if (!event) { branespace_windows_update_guard_close(guard); return 92; }
    puts("held"); fflush(stdout);
    DWORD waited = WaitForSingleObject(event, 30000);
    CloseHandle(event);
    result = branespace_windows_update_guard_close(guard);
    return waited == WAIT_OBJECT_0 ? result : 93;
}
