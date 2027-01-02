/* Closed installer entry: authenticated first installation or normal update.
 * The trusted bootstrap verifies this executable before invoking it. This owner
 * re-verifies and retains its adjacent payload; no candidate runs as administrator. */
#define _WIN32_WINNT 0x0A00
#include "owner_preparation.h"
#include "extract.h"
#include "application_files.h"
#include "application_guard.h"
#include "../removal/files.h"
#include <bcrypt.h>
#include <stdio.h>
#include <strsafe.h>
#include <string.h>
#include <winver.h>

#pragma comment(lib, "version.lib")

struct request {
    int update, repair;
    char id[37], version[24], architecture[16], compatibility[65], archive[65];
    char pins[8][65];
    const char *signers[8];
    struct bw_payload_selection selection;
};

static int ascii(const wchar_t *input, char *output, size_t capacity) {
    size_t length = 0;
    if (!input || FAILED(StringCchLengthW(input, capacity, &length)) || !length) return 0;
    for (size_t i = 0; i < length; ++i) {
        if (input[i] < 33 || input[i] > 126) return 0;
        output[i] = (char)input[i];
    }
    output[length] = '\0';
    return 1;
}

static int hex(char value) {
    return (value >= '0' && value <= '9') || (value >= 'a' && value <= 'f');
}

static int parse(int count, wchar_t **args, struct request *r) {
    if (count < 10 || count > 17 ||
        (wcscmp(args[1], L"install") && wcscmp(args[1], L"update") && wcscmp(args[1], L"repair"))) return 0;
    r->repair = !wcscmp(args[1], L"repair");
    r->update = r->repair || !wcscmp(args[1], L"update");
    if (!ascii(args[3], r->id, sizeof(r->id)) || strlen(r->id) != 36 ||
        !ascii(args[4], r->version, sizeof(r->version)) ||
        !ascii(args[5], r->architecture, sizeof(r->architecture)) ||
        !ascii(args[6], r->compatibility, sizeof(r->compatibility)) ||
        !ascii(args[7], r->archive, sizeof(r->archive))) return 0;
    for (unsigned i = 0; i < 36; ++i) {
        if (i == 8 || i == 13 || i == 18 || i == 23) { if (r->id[i] != '-') return 0; }
        else if (!hex(r->id[i])) return 0;
    }
    if (args[8][0] < L'1' || args[8][0] > L'9') return 0;
    ULONGLONG bytes = 0;
    for (const wchar_t *at = args[8]; *at; ++at) {
        if (*at < L'0' || *at > L'9') return 0;
        ULONGLONG digit = (ULONGLONG)(*at - L'0');
        if (bytes > (0x7fffffffffffffffULL - digit) / 10) return 0;
        bytes = bytes * 10 + digit;
    }
    r->selection.version = r->version; r->selection.architecture = r->architecture;
    r->selection.compatibility_sha256 = r->compatibility;
    r->selection.archive_sha256 = r->archive; r->selection.archive_bytes = bytes;
    r->selection.signer_sha256 = r->signers; r->selection.signer_count = (size_t)(count - 9);
    for (size_t i = 0; i < r->selection.signer_count; ++i) {
        if (!ascii(args[i + 9], r->pins[i], sizeof(r->pins[i])) || strlen(r->pins[i]) != 64) return 0;
        for (unsigned j = 0; j < 64; ++j) if (!hex(r->pins[i][j])) return 0;
        for (size_t j = 0; j < i; ++j) if (!strcmp(r->pins[i], r->pins[j])) return 0;
        r->signers[i] = r->pins[i];
    }
    return 1;
}

static int locations(const wchar_t *requested, int update, wchar_t *application, wchar_t *payload) {
    wchar_t module[PATH_CAPACITY];
    DWORD length = GetModuleFileNameW(NULL, module, PATH_CAPACITY);
    if (!length || length >= PATH_CAPACITY) return 0;
    HANDLE image = bw_open_path(module, 0);
    if (image == INVALID_HANDLE_VALUE) return 0;
    int ok = bw_canonical(image, payload);
    if (!CloseHandle(image) || !ok) return 0;
    wchar_t *name = wcsrchr(payload, L'\\');
    if (!name || wcscmp(name + 1, L"BranespaceInstaller.exe")) return 0;
    *name = L'\0';
    struct bw_principals identities = {0};
    struct bw_namespace space = {0};
    ok = bw_principals(&identities) && bw_namespace_open(requested, &identities, &space, update != 1);
    if (ok) ok = (update == 2 || (update ? space.app != INVALID_HANDLE_VALUE : space.app == INVALID_HANDLE_VALUE)) &&
        bw_disjoint_applications(space.application, payload) &&
        SUCCEEDED(StringCchCopyW(application, PATH_CAPACITY, space.application));
    if (!bw_namespace_close(&space)) ok = 0;
    bw_free_principals(&identities);
    return ok;
}

/* Fresh transport only: never overwrite the worker or task of a prior attempt. */
static int fresh_attempt(char id[37]) {
    BYTE bytes[16];
    if (BCryptGenRandom(NULL, bytes, sizeof(bytes), BCRYPT_USE_SYSTEM_PREFERRED_RNG) < 0) return 0;
    bytes[6] = (BYTE)((bytes[6] & 15) | 64); bytes[8] = (BYTE)((bytes[8] & 63) | 128);
    const char digits[] = "0123456789abcdef";
    unsigned at = 0;
    for (unsigned i = 0; i < 16; ++i) {
        if (i == 4 || i == 6 || i == 8 || i == 10) id[at++] = '-';
        id[at++] = digits[bytes[i] >> 4]; id[at++] = digits[bytes[i] & 15];
    }
    id[at] = '\0';
    return at == 36;
}

static void notice(const char *text) { puts(text); fflush(stdout); }

static const char *inventory_failure(int status) {
    switch (status) {
        case BW_CONSUMERS_BUSY: return "Another operation holds the workspace registration lock.";
        case BW_CONSUMERS_UPDATE_PENDING: return "An earlier package operation has a pending record.";
        case BW_CONSUMERS_UNSETTLED: return "A workspace registration is still being set up or removed.";
        case BW_CONSUMERS_CHANGED: return "The installer could not confirm the expected pending-update state.";
        default: return "The installer could not open or verify the workspace registration inventory.";
    }
}

/* The launcher is interactive. Unlike the service, it has no coordinated stop.
 * Probe for its read lease without write/delete access or a durable reservation.
 * A later start is still caught by the normal one-shot image claim after stop. */
static int check_launcher(const wchar_t *application) {
    struct bw_principals identities = {0};
    struct bw_namespace space = {0};
    wchar_t path[PATH_CAPACITY];
    HANDLE bin = INVALID_HANDLE_VALUE, image = INVALID_HANDLE_VALUE;
    int result = BRANESPACE_GUARD_INVALID;
    if (!bw_principals(&identities) || !bw_namespace_open(application, &identities, &space, 0) ||
        FAILED(StringCchPrintfW(path, PATH_CAPACITY, L"%s\\bin", space.application))) goto done;
    bin = bw_open_path(path, 1);
    if (bin == INVALID_HANDLE_VALUE || bw_access_profile(bin, &identities, 2, 1) != 2 ||
        FAILED(StringCchCatW(path, PATH_CAPACITY, L"\\Branespace.exe"))) goto done;
    image = bw_guard_open(path, GENERIC_READ, 0, OPEN_EXISTING, NULL);
    if (image == INVALID_HANDLE_VALUE) {
        DWORD error = GetLastError();
        if (error == ERROR_SHARING_VIOLATION || error == ERROR_LOCK_VIOLATION) result = BRANESPACE_GUARD_BUSY;
    } else {
        LARGE_INTEGER size;
        if (bw_facts(image, 0) && bw_access_profile(image, &identities, 2, 0) == 2 &&
            GetFileSizeEx(image, &size) && size.QuadPart > 0) result = BRANESPACE_GUARD_OK;
    }
done:
    if (image != INVALID_HANDLE_VALUE && !CloseHandle(image)) result = BRANESPACE_GUARD_INVALID;
    if (bin != INVALID_HANDLE_VALUE && !CloseHandle(bin)) result = BRANESPACE_GUARD_INVALID;
    if (!bw_namespace_close(&space)) result = BRANESPACE_GUARD_INVALID;
    bw_free_principals(&identities);
    return result;
}

/* Older installed updaters dispatch this signed installer without checking
 * USearch's prerequisite. Read only the system DLL's numeric version resource. */
static int has_cpp_runtime(void) {
    wchar_t path[PATH_CAPACITY];
    UINT count = GetSystemDirectoryW(path, PATH_CAPACITY);
    if (!count || count >= PATH_CAPACITY ||
        FAILED(StringCchCatW(path, PATH_CAPACITY, L"\\msvcp140.dll"))) return 0;
    DWORD unused = 0, bytes = GetFileVersionInfoSizeW(path, &unused);
    if (!bytes) return 0;
    void *data = HeapAlloc(GetProcessHeap(), 0, bytes);
    if (!data) return 0;
    VS_FIXEDFILEINFO *file = NULL;
    UINT length = 0;
    const DWORD minimum = (14u << 16) | 44u;
    int ok = GetFileVersionInfoW(path, 0, bytes, data) &&
        VerQueryValueW(data, L"\\", (void **)&file, &length) && file &&
        length >= sizeof(*file) && file->dwSignature == VS_FFI_SIGNATURE &&
        (file->dwFileVersionMS > minimum ||
         (file->dwFileVersionMS == minimum && HIWORD(file->dwFileVersionLS) >= 35228));
    HeapFree(GetProcessHeap(), 0, data);
    return ok;
}

static int remove_application(const wchar_t *application, const wchar_t *operation) {
    char id[37];
    BwConsumerSnapshot *inventory = NULL;
    BwRemovalGroup *group = NULL;
    int result = 75;
    const char *failure = "Branespace removal did not complete. Retain the application, pending record and recovery helper for explicit repair.\n";
    if (!ascii(operation, id, sizeof(id)) || strlen(id) != 36) return 64;
    if (bw_consumers_freeze(application, 0, &inventory) != BW_CONSUMERS_OK) goto done;
    group = bw_removal_group_open(inventory, id);
    if (!group) {
        size_t count = 0;
        if (bw_consumers_records(inventory, &count) && count)
            failure = "Branespace removal stopped during workspace registration checks. "
                "Check that each Windows user with a registered workspace is signed in. "
                "Keep the application and installer files for inspection. Do not retry until the cause is known.\n";
        goto done;
    }
    if (!bw_removal_group_prepare(group)) {
        if (bw_removal_group_cancel(group)) notice("removal-preparation-cancelled");
        goto done;
    }
    if (!bw_removal_group_retire(group)) goto done;
    result = bw_removal_files_begin(group);
    if (!result) notice("removal-complete-instance-data-retained");
done:
    bw_removal_group_release(group);
    bw_consumers_release(inventory);
    if (result) fputs(failure, stderr);
    return result;
}

int wmain(int count, wchar_t **args) {
    if (count == 2 && !wcscmp(args[1], L"finish-remove")) {
        int result = bw_removal_files_finish();
        if (!result) notice("removal-complete-instance-data-retained");
        return result;
    }
    if (count == 4 && !wcscmp(args[1], L"remove")) return remove_application(args[2], args[3]);

    struct request request = {0};
    if (!parse(count, args, &request)) {
        fputs("Usage: BranespaceInstaller.exe install|update|repair APPLICATION REQUEST_ID VERSION ARCHITECTURE COMPATIBILITY_SHA256 ARCHIVE_SHA256 ARCHIVE_BYTES SIGNER_SHA256 [SIGNER_SHA256 ...]\n", stderr);
        return 64;
    }
    wchar_t application[PATH_CAPACITY], payload_directory[PATH_CAPACITY], worker[PATH_CAPACITY];
    if (!locations(args[2], request.repair ? 2 : request.update, application, payload_directory)) {
        fputs("Select a protected application destination separate from the installer payload, with the expected installed/absent state.\n", stderr);
        return 65;
    }
    BwVerifiedPayload *payload = bw_payload_verify(payload_directory, &request.selection);
    if (!payload) {
        fputs("The adjacent payload could not be authenticated for the selected release and signer policy.\n", stderr);
        return 65;
    }
    BwVerifiedCandidate *candidate = NULL;
    BwConsumerSnapshot *inventory = NULL;
    BwOwnerGroup *group = NULL;
    int result = 75;
    int inventory_status;
    const char *blocked = NULL;
    const char *phase = "initial-installation";
    const char *detail = NULL;
    char transport[37];
    memcpy(transport, request.id, sizeof(transport));
    if (request.repair && (!fresh_attempt(transport) || !strcmp(transport, request.id))) goto done;
    if (request.update) {
        phase = "inventory";
        inventory_status = bw_consumers_freeze(application, request.repair, &inventory);
        if (inventory_status != BW_CONSUMERS_OK) {
            detail = inventory_failure(inventory_status);
            goto done;
        }
    }
    if (request.update && !request.repair) {
        int launcher = check_launcher(application);
        if (launcher != BRANESPACE_GUARD_OK) {
            phase = launcher == BRANESPACE_GUARD_BUSY ? "launcher-busy" : "launcher-check";
            if (launcher == BRANESPACE_GUARD_BUSY)
                blocked = "Close the Branespace Launcher and open Setup again.";
            goto done;
        }
    }
    if (!request.repair && !has_cpp_runtime()) {
        phase = "cpp-runtime";
        blocked = "Branespace needs MSVCP140.dll version 14.44.35228 or later. "
            "Update the Microsoft Visual C++ v14 Redistributable and restart Windows if prompted.";
        goto done;
    }
    if (!request.update) {
        if (bw_initial_install(payload, application, request.id, BW_EXTRACT_MAX_MS) == BRANESPACE_GUARD_OK) {
            result = 0; notice("installation-complete");
        }
        goto done;
    }
    phase = "candidate";
    if (FAILED(StringCchPrintfW(worker, PATH_CAPACITY, L"%s.branespace-worker.%hs", application, transport)) ||
        !bw_disjoint_applications(worker, payload_directory)) goto done;
    candidate = bw_candidate_prepare(payload, worker, BW_EXTRACT_MAX_MS);
    if (!candidate) goto done;
    notice("candidate-ready");
    if (request.repair) { printf("repair-attempt=%s\n", transport); fflush(stdout); }
    phase = request.repair ? "owner-inspection" : "staging-and-owner-inspection";
    group = request.repair ? bw_owner_group_recover(inventory, candidate, request.id, transport) :
        bw_owner_group_open(inventory, candidate, request.id);
    if (!group) goto done;
    phase = "preparation";
    if (!bw_owner_group_prepare(group)) {
        /* Only this pre-reservation failure can request cooperative cancellation.
         * Failed cancellation remains uncertain; it is never a successful update. */
        if (!request.repair && bw_owner_group_cancel(group)) notice("preparation-cancelled");
        goto done;
    }
    phase = "stop-and-backup";
    if (!bw_owner_group_stop(group)) goto done;
    phase = "publication";
    if (!bw_owner_group_publish(group)) goto done;
    phase = "storage-admission";
    if (!bw_owner_group_admit(group)) goto done;
    phase = "private-selection";
    if (!bw_owner_group_select(group)) goto done;
    phase = "file-completion";
    if (!bw_owner_group_complete_files(group)) goto done;
    phase = "public-registration";
    if (!bw_owner_group_publish_registrations(group)) goto done;
    phase = "restart-and-completion";
    if (!bw_owner_group_complete(group)) goto done;
    result = 0; notice(request.repair ? "update-repair-complete" : "update-complete");
done:
    bw_owner_group_release(group);
    bw_candidate_release(candidate);
    bw_consumers_release(inventory);
    bw_payload_release(payload);
    if (result) {
        fprintf(stderr, "Branespace installation did not complete: request=%s phase=%s.", request.id, phase);
        if (detail) fprintf(stderr, " %s", detail);
        if (blocked)
            fprintf(stderr, " %s No update was reserved.\n", blocked);
        else
            fputs(" Retain the installer payload and application files for inspection; do not retry an uncertain operation.\n", stderr);
    }
    return result;
}
