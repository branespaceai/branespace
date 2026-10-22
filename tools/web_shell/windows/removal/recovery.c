/* Native recovery material is retained before destructive application removal.
 * The currently executing installer is an already trusted installation entry.
 * Its exact held bytes are copied, hashed and flushed; no downloaded code, shell,
 * interpreter, instance path or external service participates in repair. */
#define _WIN32_WINNT 0x0A00
#include "recovery.h"
#include <bcrypt.h>
#include <sddl.h>
#include <strsafe.h>
#include <wchar.h>
#include <string.h>

static const char schema[] = "branespace.windows_removal_files.v2";
static const char prefix[] = "branespace.windows_package_reservation.v1\n";
struct bw_removal_recovery {
    struct bw_principals principals;
    struct bw_namespace space;
    struct bw_removal_record record;
    HANDLE directory, helper, request;
    wchar_t location[PATH_CAPACITY], path[PATH_CAPACITY], module[PATH_CAPACITY];
};

int bw_removal_operation(const struct branespace_windows_removal_facts *facts, char id[37]) {
    size_t head = sizeof(prefix)-1;
    if (!facts || facts->intent_size != head+36+1+64+1 ||
        memcmp(facts->intent, prefix, head) || facts->intent[head+36] != '\n' ||
        facts->intent[facts->intent_size-1] != '\n' ||
        !wmemchr(facts->application, 0, 32768)) return 0;
    for (unsigned i = 0; i < 36; ++i) {
        char c = facts->intent[head+i];
        if (i == 8 || i == 13 || i == 18 || i == 23) { if (c != '-') return 0; }
        else if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'))) return 0;
    }
    for (unsigned i = 0; i < 64; ++i) {
        char c = facts->intent[head+37+i];
        if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'))) return 0;
    }
    for (size_t i = facts->intent_size; i < sizeof(facts->intent); ++i)
        if (facts->intent[i]) return 0;
    memcpy(id, facts->intent+head, 36); id[36] = '\0';
    return 1;
}

void bw_removal_recovery_close(BwRemovalRecovery *r) {
    if (!r) return;
    if (r->request && r->request != INVALID_HANDLE_VALUE) CloseHandle(r->request);
    if (r->helper && r->helper != INVALID_HANDLE_VALUE) CloseHandle(r->helper);
    if (r->directory && r->directory != INVALID_HANDLE_VALUE) CloseHandle(r->directory);
    bw_namespace_close(&r->space);
    bw_free_principals(&r->principals);
    HeapFree(GetProcessHeap(), 0, r);
}
const struct bw_removal_record *bw_removal_record(const BwRemovalRecovery *r) { return r ? &r->record : NULL; }

static int file_same(const BY_HANDLE_FILE_INFORMATION *a, const BY_HANDLE_FILE_INFORMATION *b) {
    return a->dwVolumeSerialNumber == b->dwVolumeSerialNumber &&
        a->nFileIndexHigh == b->nFileIndexHigh && a->nFileIndexLow == b->nFileIndexLow &&
        a->nFileSizeHigh == b->nFileSizeHigh && a->nFileSizeLow == b->nFileSizeLow &&
        !CompareFileTime(&a->ftLastWriteTime, &b->ftLastWriteTime);
}

static int digest(HANDLE source, HANDLE copy, BYTE result[32]) {
    BCRYPT_ALG_HANDLE algorithm = NULL; BCRYPT_HASH_HANDLE hash = NULL;
    BYTE *buffer = HeapAlloc(GetProcessHeap(), 0, 65536);
    BY_HANDLE_FILE_INFORMATION before, after;
    LARGE_INTEGER zero = {0};
    int ok = 0;
    if (!buffer || !bw_facts(source, 0) || !GetFileInformationByHandle(source, &before) ||
        !SetFilePointerEx(source, zero, NULL, FILE_BEGIN) ||
        BCryptOpenAlgorithmProvider(&algorithm, BCRYPT_SHA256_ALGORITHM, NULL, 0) ||
        BCryptCreateHash(algorithm, &hash, NULL, 0, NULL, 0, 0)) goto done;
    ULONGLONG total = 0;
    for (;;) {
        DWORD count = 0, written = 0;
        if (!ReadFile(source, buffer, 65536, &count, NULL)) goto done;
        if (!count) break;
        if (BCryptHashData(hash, buffer, count, 0)) goto done;
        if (copy != INVALID_HANDLE_VALUE &&
            (!WriteFile(copy, buffer, count, &written, NULL) || written != count)) goto done;
        total += count;
    }
    if (total != (((ULONGLONG)before.nFileSizeHigh << 32) | before.nFileSizeLow) ||
        !GetFileInformationByHandle(source, &after) || !file_same(&before, &after) ||
        BCryptFinishHash(hash, result, 32, 0)) goto done;
    ok = copy == INVALID_HANDLE_VALUE || FlushFileBuffers(copy);
done:
    if (hash) BCryptDestroyHash(hash);
    if (algorithm) BCryptCloseAlgorithmProvider(algorithm, 0);
    if (buffer) HeapFree(GetProcessHeap(), 0, buffer);
    return ok;
}

static HANDLE child(BwRemovalRecovery *r, const wchar_t *name, DWORD access, DWORD disposition,
    SECURITY_ATTRIBUTES *security) {
    if (FAILED(StringCchPrintfW(r->path, PATH_CAPACITY, L"\\\\?\\%s\\%s", r->location, name))) return INVALID_HANDLE_VALUE;
    HANDLE file = CreateFileW(r->path, access, FILE_SHARE_READ, security, disposition,
        FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_WRITE_THROUGH, NULL);
    if (file != INVALID_HANDLE_VALUE && (!bw_facts(file, 0) ||
        bw_access_profile(file, &r->principals, 4, 0) != 4)) {
        CloseHandle(file); file = INVALID_HANDLE_VALUE;
    }
    return file;
}

static int locate(BwRemovalRecovery *r) {
    char id[37];
    if (!bw_removal_operation(&r->record.facts, id) ||
        !bw_namespace_open(r->record.facts.application, &r->principals, &r->space, 1) ||
        wcscmp(r->space.application, r->record.facts.application) ||
        FAILED(StringCchPrintfW(r->location, PATH_CAPACITY, L"%s.branespace-removal.%hs",
            r->space.application, id))) return 0;
    if (r->space.app != INVALID_HANDLE_VALUE) {
        HANDLE app = r->space.app; r->space.app = INVALID_HANDLE_VALUE;
        if (!CloseHandle(app)) return 0; /* Keep only the protected parent namespace. */
    }
    return 1;
}

BwRemovalRecovery *bw_removal_retain(const struct branespace_windows_removal_facts *facts,
    const struct bw_consumer_identity *inventory) {
    BwRemovalRecovery *r = HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, sizeof(*r));
    PSECURITY_DESCRIPTOR descriptor = NULL;
    HANDLE source = INVALID_HANDLE_VALUE;
    int valid = 0;
    if (!r || !facts || !inventory) goto done;
    r->record.facts = *facts;
    r->record.inventory = *inventory;
    if (FAILED(StringCchCopyA(r->record.schema, sizeof(r->record.schema), schema)) ||
        !bw_principals(&r->principals) || !locate(r) ||
        !ConvertStringSecurityDescriptorToSecurityDescriptorW(
            L"O:BAG:BAD:P(A;;FA;;;BA)(A;;FA;;;SY)", SDDL_REVISION_1, &descriptor, NULL)) goto done;
    SECURITY_ATTRIBUTES security = {sizeof(security), descriptor, FALSE};
    if (!CreateDirectoryW(r->location, &security)) goto done;
    r->directory = bw_open_path(r->location, 1);
    if (r->directory == INVALID_HANDLE_VALUE || bw_access_profile(r->directory, &r->principals, 4, 1) != 4) goto done;
    DWORD count = GetModuleFileNameW(NULL, r->module, PATH_CAPACITY);
    if (!count || count >= PATH_CAPACITY ||
        (source = bw_open_path(r->module, 0)) == INVALID_HANDLE_VALUE ||
        !bw_canonical(source, r->module) || !bw_disjoint_applications(r->module, facts->application)) goto done;
    r->helper = child(r, L"BranespaceInstaller.exe", GENERIC_READ | GENERIC_WRITE, CREATE_NEW, &security);
    BYTE copied[32];
    if (r->helper == INVALID_HANDLE_VALUE || !digest(source, r->helper, r->record.helper_sha256) ||
        !digest(r->helper, INVALID_HANDLE_VALUE, copied) || memcmp(copied, r->record.helper_sha256, 32)) goto done;
    HANDLE written_helper = r->helper; r->helper = INVALID_HANDLE_VALUE;
    if (!CloseHandle(written_helper)) goto done;
    r->helper = child(r, L"BranespaceInstaller.exe", GENERIC_READ, OPEN_EXISTING, NULL);
    if (r->helper == INVALID_HANDLE_VALUE || !digest(r->helper, INVALID_HANDLE_VALUE, copied) ||
        memcmp(copied, r->record.helper_sha256, 32)) goto done;
    r->request = child(r, L"request.bin", GENERIC_READ | GENERIC_WRITE, CREATE_NEW, &security);
    DWORD written = 0;
    if (r->request == INVALID_HANDLE_VALUE ||
        !WriteFile(r->request, &r->record, sizeof(r->record), &written, NULL) || written != sizeof(r->record) ||
        !FlushFileBuffers(r->request)) goto done;
    HANDLE written_request = r->request; r->request = INVALID_HANDLE_VALUE;
    if (!CloseHandle(written_request)) goto done;
    r->request = child(r, L"request.bin", GENERIC_READ, OPEN_EXISTING, NULL);
    struct bw_removal_record *check = HeapAlloc(GetProcessHeap(), 0, sizeof(*check));
    DWORD received = 0;
    valid = check && r->request != INVALID_HANDLE_VALUE &&
        ReadFile(r->request, check, sizeof(*check), &received, NULL) && received == sizeof(*check) &&
        !memcmp(check, &r->record, sizeof(*check));
    if (check) HeapFree(GetProcessHeap(), 0, check);
done:
    if (source != INVALID_HANDLE_VALUE) CloseHandle(source);
    if (descriptor) LocalFree(descriptor);
    if (!valid) { bw_removal_recovery_close(r); r = NULL; }
    return r; /* Partial material is retained on failure, never adopted implicitly. */
}

BwRemovalRecovery *bw_removal_load(void) {
    BwRemovalRecovery *r = HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, sizeof(*r));
    int valid = 0;
    if (!r || !bw_principals(&r->principals)) goto done;
    DWORD count = GetModuleFileNameW(NULL, r->module, PATH_CAPACITY);
    if (!count || count >= PATH_CAPACITY) goto done;
    r->helper = bw_open_path(r->module, 0);
    if (r->helper == INVALID_HANDLE_VALUE || bw_access_profile(r->helper, &r->principals, 4, 0) != 4 ||
        !bw_canonical(r->helper, r->module) ||
        FAILED(StringCchCopyW(r->location, PATH_CAPACITY, r->module))) goto done;
    wchar_t *name = wcsrchr(r->location, L'\\');
    if (!name || wcscmp(name+1, L"BranespaceInstaller.exe")) goto done;
    *name = L'\0';
    r->directory = bw_open_path(r->location, 1);
    if (r->directory == INVALID_HANDLE_VALUE || bw_access_profile(r->directory, &r->principals, 4, 1) != 4) goto done;
    r->request = child(r, L"request.bin", GENERIC_READ, OPEN_EXISTING, NULL);
    BY_HANDLE_FILE_INFORMATION info; DWORD received = 0;
    if (r->request == INVALID_HANDLE_VALUE || !GetFileInformationByHandle(r->request, &info) ||
        info.nFileSizeHigh || info.nFileSizeLow != sizeof(r->record) ||
        !ReadFile(r->request, &r->record, sizeof(r->record), &received, NULL) || received != sizeof(r->record)) goto done;
    char expected[48] = {0};
    if (FAILED(StringCchCopyA(expected, sizeof(expected), schema)) ||
        memcmp(expected, r->record.schema, sizeof(expected)) || !locate(r) ||
        FAILED(StringCchPrintfW(r->path, PATH_CAPACITY, L"%s\\BranespaceInstaller.exe", r->location)) ||
        wcscmp(r->path, r->module)) goto done;
    BYTE observed[32];
    valid = digest(r->helper, INVALID_HANDLE_VALUE, observed) &&
        !memcmp(observed, r->record.helper_sha256, 32);
done:
    if (!valid) { bw_removal_recovery_close(r); r = NULL; }
    return r;
}
