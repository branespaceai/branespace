/* Same-user inventory protocol before Python. No installer or task commands. */
#ifndef UNICODE
#define UNICODE
#endif
#ifndef _UNICODE
#define _UNICODE
#endif
#define _WIN32_WINNT 0x0A00
#include "consumer_command.h"
#include "consumer_registry.h"
#include "application_files.h"
#include "application_lease.h"
#include <sddl.h>
#include <stdio.h>
#include <string.h>
#include <strsafe.h>

static int reply(int result, const char *body, size_t length) {
    char raw[BW_CONSUMER_RECORD_LIMIT + 16];
    int prefix = snprintf(raw, sizeof(raw), "%d\n", result);
    if (prefix <= 0 || length >= BW_CONSUMER_RECORD_LIMIT ||
        (size_t)prefix + length > sizeof(raw)) return 75;
    if (length) memcpy(raw + prefix, body, length);
    HANDLE output = GetStdHandle(STD_OUTPUT_HANDLE);
    DWORD written = 0, total = (DWORD)((size_t)prefix + length);
    return GetFileType(output) == FILE_TYPE_PIPE &&
        WriteFile(output, raw, total, &written, NULL) && written == total ? 0 : 75;
}
static int length(const wchar_t *text, size_t *value, size_t limit) {
    *value = 0;
    if (!text || !*text || (text[0] == L'0' && text[1])) return 0;
    for (; *text; ++text) {
        if (*text < L'0' || *text > L'9' ||
            *value > (limit - 1 - (unsigned)(*text - L'0')) / 10) return 0;
        *value = *value * 10 + (unsigned)(*text - L'0');
    }
    return *value < limit;
}
/* Anonymous stdin is a local pipe. Check its available bytes before each read;
 * exact EOF is required before any mutation, including for empty requests. */
static int payload(char *raw, size_t size) {
    HANDLE input = GetStdHandle(STD_INPUT_HANDLE);
    if (GetFileType(input) != FILE_TYPE_PIPE) return 0;
    ULONGLONG deadline = GetTickCount64() + 10000;
    size_t offset = 0;
    while (GetTickCount64() < deadline) {
        DWORD available = 0, count = 0;
        if (!PeekNamedPipe(input, NULL, 0, NULL, &available, NULL))
            return GetLastError() == ERROR_BROKEN_PIPE && offset == size;
        if (!available) { Sleep(10); continue; }
        DWORD wanted = (DWORD)(size + 1 - offset);
        if (wanted > available) wanted = available;
        if (!ReadFile(input, raw + offset, wanted, &count, NULL) || !count) return 0;
        offset += count;
        if (offset > size) return 0;
    }
    return 0;
}
/* The native process principal and inspected application profile supply the
 * platform-specific owner. Environment variables never select that identity. */
static int owner(const wchar_t *application, char sid[184]) {
    struct bw_principals p = {0};
    HANDLE directory = INVALID_HANDLE_VALUE;
    LPSTR text = NULL;
    BOOL elevated = FALSE;
    int result = BW_CONSUMERS_UNAVAILABLE;
    if (!bw_principals(&p) || !CheckTokenMembership(NULL, p.administrators, &elevated) ||
        elevated || EqualSid(p.user, p.system)) goto done;
    directory = bw_open_path(application, 1);
    if (directory == INVALID_HANDLE_VALUE) goto done;
    int profile = bw_access_profile(directory, &p, 0, 1);
    if (profile == 1) { result = BW_CONSUMERS_ABSENT; goto done; }
    if (profile != 2 || !ConvertSidToStringSidA(p.user, &text) ||
        FAILED(StringCchCopyA(sid, 184, text))) goto done;
    result = BW_CONSUMERS_OK;
done:
    if (directory != INVALID_HANDLE_VALUE) CloseHandle(directory);
    if (text) LocalFree(text);
    bw_free_principals(&p); return result;
}
static int execute(const wchar_t *application, int argc, wchar_t **argv) {
    char raw[BW_CONSUMER_RECORD_LIMIT * 2 + 1], sid[184] = {0};
    if (!argv || argc < 3) return reply(BW_CONSUMERS_UNAVAILABLE, NULL, 0);
    int identity = !wcscmp(argv[2], L"owner"), observe = !wcscmp(argv[2], L"observe");
    int discard = !wcscmp(argv[2], L"discard-pending");
    if ((identity && argc != 3) || (observe && argc != 4) || (discard && argc != 4) ||
        (!identity && !observe && !discard && (wcscmp(argv[2], L"change") || argc != 5)))
        return reply(BW_CONSUMERS_UNAVAILABLE, NULL, 0);
    int result = owner(application, sid);
    if (result != BW_CONSUMERS_OK && !(identity && result == BW_CONSUMERS_ABSENT))
        return reply(BW_CONSUMERS_UNAVAILABLE, NULL, 0);
    if (identity || observe) {
        if (!payload(raw, 0)) return reply(BW_CONSUMERS_UNAVAILABLE, NULL, 0);
        if (identity) return reply(result, sid, strlen(sid));
        char registration[47];
        if (!WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, argv[3], -1,
                                registration, sizeof(registration), NULL, NULL))
            return reply(BW_CONSUMERS_UNAVAILABLE, NULL, 0);
        struct bw_consumer record = {0};
        result = bw_consumer_observe(application, registration, &record);
        int size = result == BW_CONSUMERS_OK ? bw_consumer_encode(&record, raw) : 0;
        if (result == BW_CONSUMERS_OK && !size) result = BW_CONSUMERS_UNAVAILABLE;
        return reply(result, raw, (size_t)size);
    }
    size_t before_size = 0, after_size = 0;
    if ((!discard && !length(argv[3], &before_size, BW_CONSUMER_RECORD_LIMIT)) ||
        !length(argv[discard ? 3 : 4], &after_size, BW_CONSUMER_RECORD_LIMIT) || (!before_size && !after_size) ||
        !payload(raw, before_size + after_size)) return reply(BW_CONSUMERS_UNAVAILABLE, NULL, 0);
    struct bw_consumer before = {0}, after = {0};
    if ((before_size && !bw_consumer_decode(raw, before_size, &before)) ||
        (after_size && !bw_consumer_decode(raw + before_size, after_size, &after)))
        return reply(BW_CONSUMERS_UNAVAILABLE, NULL, 0);
    result = discard ? bw_consumer_discard_pending(application, &after) :
        bw_consumer_change(application, before_size ? &before : NULL, after_size ? &after : NULL);
    return reply(result, NULL, 0);
}

static int retire_reserved(const wchar_t *application, int argc, wchar_t **argv) {
    size_t prefix_size = 0, before_size = 0, after_size = 0;
    char sid[184], *raw = NULL;
    int result = BW_CONSUMERS_UNAVAILABLE;
    if (argc != 6 || !length(argv[3], &prefix_size, BW_CONSUMER_RETIREMENT_LIMIT) ||
        !length(argv[4], &before_size, BW_CONSUMER_RECORD_LIMIT) ||
        !length(argv[5], &after_size, BW_CONSUMER_RECORD_LIMIT) || !prefix_size || !before_size ||
        owner(application, sid) != BW_CONSUMERS_OK) return reply(result, NULL, 0);
    size_t size = prefix_size + before_size + after_size;
    raw = HeapAlloc(GetProcessHeap(), 0, size + 1);
    struct bw_consumer before = {0}, after = {0};
    if (raw && payload(raw, size) && bw_consumer_decode(raw + prefix_size, before_size, &before) &&
        (!after_size || bw_consumer_decode(raw + prefix_size + before_size, after_size, &after)))
        result = bw_consumer_retire_reserved(application, raw, prefix_size, &before, after_size ? &after : NULL);
    if (raw) HeapFree(GetProcessHeap(), 0, raw);
    return reply(result, NULL, 0);
}

int bw_consumer_command(const wchar_t *application, int argc, wchar_t **argv) {
    /* The dedicated removal operation proves its exact protected reservation.
     * Every ordinary inventory operation still refuses the pending hold. */
    if (argv && argc >= 3 && argv[2] && !wcscmp(argv[2], L"retire-reserved"))
        return retire_reserved(application, argc, argv);
    HANDLE lease = INVALID_HANDLE_VALUE;
    int custody = branespace_windows_application_lease(application, &lease);
    if (custody != BRANESPACE_LEASE_OK)
        return reply(custody == BRANESPACE_LEASE_PENDING ? BW_CONSUMERS_UPDATE_PENDING :
            BW_CONSUMERS_UNAVAILABLE, NULL, 0);
    int result = execute(application, argc, argv);
    CloseHandle(lease); return result;
}
