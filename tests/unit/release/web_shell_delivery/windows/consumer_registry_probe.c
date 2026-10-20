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

/* Test-only interrupted publication: create a private .next prefix as the
 * ordinary account. The product API never manufactures a partial record. */
static int partial_fixture(const wchar_t *application, struct bw_consumer *facts, int known) {
    struct bw_principals p = {0};
    struct bw_namespace space = {0};
    PSECURITY_DESCRIPTOR descriptor = NULL;
    HANDLE file = INVALID_HANDLE_VALUE;
    int result = BW_CONSUMERS_UNAVAILABLE;
    wchar_t name[256], path[PATH_CAPACITY], sddl[1024];
    if (!bw_principals(&p) || !bw_namespace_open(application, &p, &space, 0) ||
        !bw_consumer_name(facts, name)) goto done;
    const wchar_t *leaf = wcsrchr(space.application, L'\\');
    if (!leaf || FAILED(StringCchPrintfW(path, PATH_CAPACITY, L"%.*s\\.%s.branespace-consumers\\%s.next",
        (int)(leaf - space.application), space.application, leaf + 1, name)) ||
        FAILED(StringCchPrintfW(sddl, 1024, L"O:%hsD:P(A;;FA;;;%hs)(A;;FA;;;BA)(A;;FA;;;SY)", facts->sid, facts->sid)) ||
        !ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, SDDL_REVISION_1, &descriptor, NULL)) goto done;
    SECURITY_ATTRIBUTES security = {sizeof(security), descriptor, FALSE};
    file = CreateFileW(path, GENERIC_WRITE, FILE_SHARE_READ, &security, CREATE_NEW,
        FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_WRITE_THROUGH, NULL);
    if (file == INVALID_HANDLE_VALUE) goto done;
    char raw[BW_CONSUMER_RECORD_LIMIT];
    memcpy(facts->state, "retiring", 9);
    int size = bw_consumer_encode(facts, raw);
    DWORD written = 0, length = known ? (DWORD)(size / 2) : 7;
    if (size > 0 && WriteFile(file, known ? raw : "invalid", length, &written, NULL) &&
        written == length && FlushFileBuffers(file)) result = BW_CONSUMERS_OK;
done:
    if (file != INVALID_HANDLE_VALUE) CloseHandle(file);
    if (descriptor) LocalFree(descriptor);
    bw_namespace_close(&space); bw_free_principals(&p);
    return result;
}

/* Replacement keeps the exact old object readable until verification ends;
 * subsequent opens must resolve the newly published record. */
static int activate_held(const wchar_t *application, const struct bw_consumer *before,
                         const struct bw_consumer *after) {
    wchar_t name[256], path[PATH_CAPACITY];
    const wchar_t *leaf = wcsrchr(application, L'\\');
    if (!leaf || !bw_consumer_name(before, name) ||
        FAILED(StringCchPrintfW(path, PATH_CAPACITY, L"%.*s\\.%s.branespace-consumers\\%s",
            (int)(leaf - application), application, leaf + 1, name))) return BW_CONSUMERS_UNAVAILABLE;
    HANDLE retained = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_DELETE,
        NULL, OPEN_EXISTING, FILE_FLAG_OPEN_REPARSE_POINT, NULL);
    if (retained == INVALID_HANDLE_VALUE) return BW_CONSUMERS_UNAVAILABLE;
    int result = bw_consumer_change(application, before, after);
    if (result == BW_CONSUMERS_OK) {
        char raw[BW_CONSUMER_RECORD_LIMIT], expected[BW_CONSUMER_RECORD_LIMIT];
        DWORD count = 0;
        int size = bw_consumer_encode(before, expected);
        if (!size || !ReadFile(retained, raw, sizeof(raw), &count, NULL) ||
            count != (DWORD)size || memcmp(raw, expected, count)) result = BW_CONSUMERS_CHANGED;
    }
    CloseHandle(retained); return result;
}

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
        if (!wcscmp(argv[1], L"repair")) result = bw_consumer_discard_pending(argv[2], &before);
        else if (!wcscmp(argv[1], L"partial-known") || !wcscmp(argv[1], L"partial-unknown"))
            result = partial_fixture(argv[2], &after, !wcscmp(argv[1], L"partial-known"));
        else if (!wcscmp(argv[1], L"create")) result = bw_consumer_change(argv[2], NULL, &after);
        else if (!wcscmp(argv[1], L"activate")) {
            memcpy(after.state, "active", 7);
            result = activate_held(argv[2], &before, &after);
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
