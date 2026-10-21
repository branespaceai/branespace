/* Data-only R&D verifier driver. It never executes the signed payload. */
#define _WIN32_WINNT 0x0A00
#include "payload.h"
#include <stdio.h>
#include <string.h>

static int text(const wchar_t *source, char *target, int capacity) {
    int written = WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, source, -1, target, capacity, NULL, NULL);
    return written > 0;
}

int wmain(int argc, wchar_t **argv) {
    char version[24], architecture[16], compatibility[65], archive[65], pin[65];
    ULONGLONG length = 0;
    if (argc != 9 || !text(argv[2], version, sizeof(version)) ||
        !text(argv[3], architecture, sizeof(architecture)) ||
        !text(argv[4], compatibility, sizeof(compatibility)) ||
        !text(argv[5], archive, sizeof(archive)) || !text(argv[7], pin, sizeof(pin))) return 2;
    if (!argv[6][0] || argv[6][0] == L'0') return 2;
    for (const wchar_t *p = argv[6]; *p; ++p) {
        if (*p < L'0' || *p > L'9' || length > (0x7fffffffffffffffULL - (unsigned)(*p - L'0')) / 10) return 2;
        length = length * 10 + (unsigned)(*p - L'0');
    }
    if (wcscmp(argv[8], L"check") && wcscmp(argv[8], L"hold") && wcscmp(argv[8], L"duplicate-pins")) return 2;
    const char *pins[] = {pin, pin};
    struct bw_payload_selection selected = {
        version, architecture, compatibility, archive, length, pins,
        wcscmp(argv[8], L"duplicate-pins") ? 1U : 2U
    };
    BwVerifiedPayload *payload = bw_payload_verify(argv[1], &selected);
    if (!payload) { puts("refused"); return 75; }
    HANDLE file = bw_payload_archive(payload);
    LARGE_INTEGER size;
    int ok = file != INVALID_HANDLE_VALUE && GetFileSizeEx(file, &size) && (ULONGLONG)size.QuadPart == length;
    if (ok && !wcscmp(argv[8], L"hold")) {
        char command[32];
        puts("verified-held-payload"); fflush(stdout);
        ok = fgets(command, sizeof(command), stdin) && !strcmp(command, "release\n");
        if (!ok) fputs("fixture-release-command-refused\n", stderr);
    }
    if (ok && !bw_payload_current(payload)) {
        fputs("held-payload-no-longer-current\n", stderr); ok = 0;
    }
    bw_payload_release(payload);
    if (ok) puts("verified-released-payload");
    return ok ? 0 : 75;
}
