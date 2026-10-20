/* Inert consumer of the actual native lease. No Python, instance or task. */
#ifndef UNICODE
#define UNICODE
#endif
#ifndef _UNICODE
#define _UNICODE
#endif
#define _WIN32_WINNT 0x0A00
#include <windows.h>
#include <stdio.h>
#include <wchar.h>
#include "application_lease.h"

int wmain(int argc, wchar_t **argv) {
    wchar_t application[32768];
    DWORD length = GetModuleFileNameW(NULL, application, 32768);
    if (!length || length >= 32768) return 90;
    wchar_t *name = wcsrchr(application, L'\\');
    if (!name) return 90;
    *name = L'\0';
    name = wcsrchr(application, L'\\');
    if (!name || _wcsicmp(name + 1, L"bin")) return 90;
    *name = L'\0';
    HANDLE lease = INVALID_HANDLE_VALUE;
    int result = branespace_windows_application_lease(application, &lease);
    if (result != BRANESPACE_LEASE_OK) return result;
    if (argc == 3 && !wcscmp(argv[1], L"--hold")) {
        HANDLE event = OpenEventW(SYNCHRONIZE, FALSE, argv[2]);
        if (!event) result = 90;
        else {
            printf("ready %llu\n", (unsigned long long)(ULONG_PTR)lease);
            fflush(stdout);
            if (WaitForSingleObject(event, 10000) != WAIT_OBJECT_0) result = 91;
            CloseHandle(event);
        }
    } else if (argc != 1) result = 90;
    if (!CloseHandle(lease)) result = 92;
    return result;
}
