/* Disposable native inventory client. Never loads Core or a user's home. */
#define _WIN32_WINNT 0x0A00
#include <windows.h>
#include <stdio.h>
#include <string.h>
#include <wchar.h>
#include <sddl.h>
#include <strsafe.h>
#include "consumer_registry.h"
#include "application_files.h"

int wmain(int argc, wchar_t **argv) {
    if (argc < 3 || argc > 5) return 91;
    int result = BW_CONSUMERS_UNAVAILABLE;
    if (!wcscmp(argv[1], L"init")) result = bw_consumer_initialize(argv[2]);
    else if (!wcscmp(argv[1], L"freeze") || !wcscmp(argv[1], L"resume")) {
        BwConsumerSnapshot *held = NULL;
        result = bw_consumers_freeze(argv[2], !wcscmp(argv[1], L"resume"), &held);
        if (result == BW_CONSUMERS_OK) {
            size_t count = 0;
            if (!bw_consumers_records(held, &count) || !bw_consumers_current(held)) return 92;
            printf("%d %llu %s\n", result, (unsigned long long)count, bw_consumers_digest(held)); fflush(stdout);
            if (argc == 4) {
                HANDLE event = OpenEventW(SYNCHRONIZE, FALSE, argv[3]);
                if (!event || WaitForSingleObject(event, 30000) != WAIT_OBJECT_0) return 93;
                CloseHandle(event);
                if (!bw_consumers_current(held)) return 94;
            }
            bw_consumers_release(held); return 0;
        }
    } else {
        struct bw_principals p = {0};
        LPSTR sid = NULL;
        struct bw_consumer before = {0}, after;
        if (!bw_principals(&p) || !ConvertSidToStringSidA(p.user, &sid)) return 92;
        if (FAILED(StringCchCopyA(before.sid, sizeof(before.sid), sid))) return 92;
        LocalFree(sid); bw_free_principals(&p);
        memcpy(before.registration, "ai.branespace.desktop.000000000000000000000001", 47);
        memcpy(before.installation, "12345678-1234-1234-1234-123456789abc", 37);
        memset(before.selection_sha256, 'a', 64); memset(before.definition_sha256, 'b', 64);
        memcpy(before.state, "preparing", 10);
        after = before;
        if (!wcscmp(argv[1], L"create")) result = bw_consumer_change(argv[2], NULL, &after);
        else if (!wcscmp(argv[1], L"activate")) {
            memcpy(after.state, "active", 7);
            result = bw_consumer_change(argv[2], &before, &after);
        } else if (!wcscmp(argv[1], L"retire")) {
            memcpy(before.state, "active", 7); memcpy(after.state, "retiring", 9);
            result = bw_consumer_change(argv[2], &before, &after);
        } else if (!wcscmp(argv[1], L"remove")) {
            memcpy(before.state, "retiring", 9);
            result = bw_consumer_change(argv[2], &before, NULL);
        } else if (!wcscmp(argv[1], L"wrong-selection")) {
            memcpy(before.state, "active", 7); memcpy(after.state, "retiring", 9);
            memset(before.selection_sha256, 'c', 64);
            result = bw_consumer_change(argv[2], &before, &after);
        } else if (!wcscmp(argv[1], L"wrong-owner") && argc == 4) {
            int size = WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, argv[3], -1,
                after.sid, sizeof(after.sid), NULL, NULL);
            if (!size) return 91;
            result = bw_consumer_change(argv[2], NULL, &after);
        } else if (!wcscmp(argv[1], L"other-denied") && argc == 4) {
            int size = WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, argv[3], -1,
                after.sid, sizeof(after.sid), NULL, NULL);
            wchar_t name[256], path[PATH_CAPACITY];
            const wchar_t *leaf = wcsrchr(argv[2], L'\\');
            if (!size || !leaf || !bw_consumer_name(&after, name) ||
                FAILED(StringCchPrintfW(path, PATH_CAPACITY, L"%.*s\\.%s.branespace-consumers\\%s",
                    (int)(leaf - argv[2]), argv[2], leaf + 1, name))) return 91;
            DWORD rights[] = {GENERIC_READ, GENERIC_WRITE, DELETE};
            for (size_t i = 0; i < 3; ++i) {
                HANDLE attempted = CreateFileW(path, rights[i], FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                    NULL, OPEN_EXISTING, FILE_FLAG_OPEN_REPARSE_POINT, NULL);
                if (attempted != INVALID_HANDLE_VALUE) { CloseHandle(attempted); return 96; }
                if (GetLastError() != ERROR_ACCESS_DENIED) return 97;
            }
            result = BW_CONSUMERS_OK;
        } else if (!wcscmp(argv[1], L"observe")) {
            result = bw_consumer_observe(argv[2], before.registration, &after);
            if (result == BW_CONSUMERS_OK) { printf("%d %s\n", result, after.state); return 0; }
        } else if (!wcscmp(argv[1], L"codec")) {
            char raw[BW_CONSUMER_RECORD_LIMIT];
            int size = bw_consumer_encode(&before, raw);
            if (!size || !bw_consumer_decode(raw, (size_t)size, &after)) return 95;
            raw[size - 1] = '\r';
            if (bw_consumer_decode(raw, (size_t)size, &after)) return 95;
            result = BW_CONSUMERS_OK;
        } else return 91;
    }
    printf("%d\n", result); return 0;
}
