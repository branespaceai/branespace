/* Reconcile one retained native publication; never infer owner settlement. */
#ifndef UNICODE
#define UNICODE
#endif
#ifndef _UNICODE
#define _UNICODE
#endif
#define _WIN32_WINNT 0x0A00
#ifndef BRANESPACE_WINDOWS_INSTALLER
#error Application recovery belongs only in the trusted installer.
#endif
#include "application_files.h"
#include <sddl.h>
#include <strsafe.h>
#include <string.h>
#include <wchar.h>

static const char *steps[] = {
    "reserve-retained-tree\n", "workspace\n",
    "retain-old-entry-0\n", "retain-old-entry-1\n",
    "retain-new-entry-0\n", "retain-new-entry-1\n",
    "retain-old-tree\n", "place-new-tree\n",
    "place-old-entry-0\n", "place-old-entry-1\n",
    "place-new-entry-0\n", "place-new-entry-1\n",
    "files-published\n", "complete-files\n"
};
static const wchar_t *names[] = {L"Branespace.exe", L"BranespaceService.exe"};

struct recovery {
    struct bw_principals principals;
    BranespaceWindowsUpdateGuard *old, *next;
    HANDLE objects[6], workspace;
    BY_HANDLE_FILE_INFORMATION facts[6];
    wchar_t roots[3][PATH_CAPACITY], work[PATH_CAPACITY], marker[PATH_CAPACITY];
    wchar_t journal[PATH_CAPACITY], archived[PATH_CAPACITY], receipt[PATH_CAPACITY];
    wchar_t path[PATH_CAPACITY], actual[PATH_CAPACITY];
    unsigned root_at[2], entry_at[4], phases;
};

/* Canonical bounded decimal fields prevent overflow and ambiguous identities. */
static int number(const char **cursor, const char *end, DWORD *value, char delimiter) {
    const char *p = *cursor, *start = p;
    DWORD n = 0;
    while (p < end && *p >= '0' && *p <= '9') {
        DWORD digit = (DWORD)(*p - '0');
        if (n > (MAXDWORD - digit) / 10) return 0;
        n = n * 10 + digit; ++p;
    }
    if (p == start || p == end || *p != delimiter || (p - start > 1 && *start == '0')) return 0;
    *cursor = p + 1; *value = n; return 1;
}

static int journal_read(struct recovery *r) {
    char bytes[4096]; DWORD count = 0; BY_HANDLE_FILE_INFORMATION info;
    HANDLE file = r->old->journal;
    if (!bw_facts(file, 0) || bw_access_profile(file, &r->principals, 2, 0) != 2 ||
        !GetFileInformationByHandle(file, &info) || info.nFileSizeHigh ||
        !info.nFileSizeLow || info.nFileSizeLow > sizeof(bytes) ||
        !ReadFile(file, bytes, info.nFileSizeLow, &count, NULL) || count != info.nFileSizeLow) return 0;
    const char header[] = "branespace.windows_application_publication.v1\n";
    const char *cursor = bytes, *end = bytes + count;
    size_t prefix = sizeof(header) - 1;
    if ((size_t)(end - cursor) < prefix + r->old->length || memcmp(cursor, header, prefix) ||
        memcmp(cursor + prefix, r->old->intent, r->old->length)) return 0;
    cursor += prefix + r->old->length;
    const unsigned order[] = {0, 1, 2, 4, 3, 5};
    for (unsigned row = 0; row < 6; ++row) {
        DWORD values[8]; unsigned id = order[row];
        for (unsigned field = 0; field < 8; ++field)
            if (!number(&cursor, end, &values[field], field == 7 ? '\n' : ' ')) return 0;
        if (values[0] != id) return 0;
        BY_HANDLE_FILE_INFORMATION *fact = &r->facts[id];
        fact->dwVolumeSerialNumber = values[1];
        fact->nFileIndexHigh = values[2]; fact->nFileIndexLow = values[3];
        fact->nFileSizeHigh = values[4]; fact->nFileSizeLow = values[5];
        fact->ftLastWriteTime.dwHighDateTime = values[6];
        fact->ftLastWriteTime.dwLowDateTime = values[7];
    }
    for (unsigned i = 0; i < 6; ++i) {
        if (r->facts[i].dwVolumeSerialNumber != r->facts[0].dwVolumeSerialNumber) return 0;
        for (unsigned j = 0; j < i; ++j)
            if (bw_same_object(&r->facts[i], &r->facts[j])) return 0;
    }
    while (cursor < end) {
        if (r->phases >= sizeof(steps)/sizeof(steps[0])) return 0;
        size_t length = strlen(steps[r->phases]);
        if ((size_t)(end - cursor) < length || memcmp(cursor, steps[r->phases], length)) return 0;
        cursor += length; ++r->phases;
    }
    return !r->old->journal_archived || r->phases == 14;
}

static int present(const wchar_t *path) {
    if (GetFileAttributesW(path) != INVALID_FILE_ATTRIBUTES) return 1;
    return GetLastError() == ERROR_FILE_NOT_FOUND ? 0 : -1;
}

/* Resume takes marker custody but does not treat its incidental image reads as
 * proof. Only the publication's exact recorded identities admit those objects. */
static int resume(const wchar_t *path, const void *intent, DWORD length,
    BranespaceWindowsUpdateGuard **guard) {
    if (branespace_windows_update_guard(path, intent, length, BRANESPACE_GUARD_RESUME, guard)) return 0;
    for (unsigned i = 0; i < 2; ++i) {
        HANDLE image = (*guard)->images[i]; (*guard)->images[i] = INVALID_HANDLE_VALUE;
        if (image && image != INVALID_HANDLE_VALUE && !CloseHandle(image)) return 0;
    }
    return 1;
}

static int open_journal(struct recovery *r) {
    if (FAILED(StringCchPrintfW(r->journal, PATH_CAPACITY, L"%s.files", r->old->space.marker)) ||
        FAILED(StringCchPrintfW(r->archived, PATH_CAPACITY, L"%s.files", r->receipt)) || present(r->receipt) != 0) return 0;
    int pending = present(r->journal), archived = present(r->archived);
    if (pending < 0 || archived < 0 || pending + archived != 1) return 0;
    r->old->journal_archived = archived;
    r->old->journal = bw_guard_open(archived ? r->archived : r->journal,
        GENERIC_READ | GENERIC_WRITE, FILE_SHARE_READ, OPEN_EXISTING, NULL);
    return r->old->journal != INVALID_HANDLE_VALUE && journal_read(r);
}

static int roots_read(struct recovery *r) {
    r->root_at[0] = r->root_at[1] = 3;
    for (unsigned slot = 0; slot < 3; ++slot) {
        if (FAILED(StringCchPrintfW(r->path, PATH_CAPACITY, L"\\\\?\\%s", r->roots[slot]))) return 0;
        HANDLE file = CreateFileW(r->path, DELETE | READ_CONTROL | FILE_READ_ATTRIBUTES,
            FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, NULL, OPEN_EXISTING,
            FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_BACKUP_SEMANTICS, NULL);
        if (file == INVALID_HANDLE_VALUE) {
            if (GetLastError() == ERROR_FILE_NOT_FOUND) continue;
            return 0;
        }
        BY_HANDLE_FILE_INFORMATION fact;
        unsigned id = 2;
        if (bw_facts(file, 1) && bw_access_profile(file, &r->principals, 2, 1) == 2 &&
            bw_canonical(file, r->actual) && !wcscmp(r->actual, r->roots[slot]) &&
            GetFileInformationByHandle(file, &fact)) {
            if (bw_same_object(&fact, &r->facts[0])) id = 0;
            else if (bw_same_object(&fact, &r->facts[1])) id = 1;
        }
        if (id == 2 || r->root_at[id] != 3) { CloseHandle(file); return 0; }
        r->objects[id] = file; r->root_at[id] = slot;
    }
    return r->root_at[0] != 3 && r->root_at[1] != 3;
}

static int entry_read(struct recovery *r, unsigned id, unsigned location) {
    HANDLE file = bw_guard_open(r->path, GENERIC_READ | GENERIC_WRITE | DELETE,
        FILE_SHARE_READ | FILE_SHARE_DELETE, OPEN_EXISTING, NULL);
    if (file == INVALID_HANDLE_VALUE) return GetLastError() == ERROR_FILE_NOT_FOUND;
    BY_HANDLE_FILE_INFORMATION fact; const BY_HANDLE_FILE_INFORMATION *expected = &r->facts[id];
    if (r->objects[id] != INVALID_HANDLE_VALUE || !bw_facts(file, 0) ||
        bw_access_profile(file, &r->principals, 2, 0) != 2 ||
        !bw_canonical(file, r->actual) || wcscmp(r->path, r->actual) ||
        !GetFileInformationByHandle(file, &fact) || !bw_same_object(&fact, expected) ||
        fact.nFileSizeHigh != expected->nFileSizeHigh || fact.nFileSizeLow != expected->nFileSizeLow ||
        CompareFileTime(&fact.ftLastWriteTime, &expected->ftLastWriteTime)) { CloseHandle(file); return 0; }
    r->objects[id] = file; r->entry_at[id - 2] = location;
    return 1;
}

static int entries_read(struct recovery *r) {
    for (unsigned tree = 0; tree < 2; ++tree) {
        const wchar_t *root = r->roots[r->root_at[tree]];
        if (FAILED(StringCchPrintfW(r->path, PATH_CAPACITY, L"%s\\bin", root))) return 0;
        HANDLE bin = bw_open_path(r->path, 1);
        int valid = bin != INVALID_HANDLE_VALUE && bw_facts(bin, 1) &&
            bw_access_profile(bin, &r->principals, 2, 1) == 2 &&
            bw_canonical(bin, r->actual) && !wcscmp(r->path, r->actual);
        for (unsigned i = 0; valid && i < 2; ++i)
            valid = SUCCEEDED(StringCchPrintfW(r->path, PATH_CAPACITY, L"%s\\bin\\%s", root, names[i])) &&
                entry_read(r, 2 + tree * 2 + i, 0);
        if (bin != INVALID_HANDLE_VALUE) CloseHandle(bin);
        if (!valid) return 0;
        for (unsigned i = 0; i < 2; ++i) {
            unsigned id = 2 + tree * 2 + i;
            if (r->workspace != INVALID_HANDLE_VALUE &&
                (FAILED(StringCchPrintfW(r->path, PATH_CAPACITY, L"%s\\%s%s", r->work,
                    tree ? L"new-" : L"old-", names[i])) || !entry_read(r, id, 1))) return 0;
            if (r->objects[id] == INVALID_HANDLE_VALUE) return 0;
        }
    }
    return 1;
}

/* Only the two states adjacent to the last flushed attempt are reachable.
 * An arbitrary mixture of individually plausible locations is not authority. */
static int matches(const struct recovery *r, unsigned completed) {
    if (r->root_at[0] != (completed >= 7 ? 2U : 0U) ||
        r->root_at[1] != (completed >= 8 ? 0U : 1U) ||
        (r->old->retained != NULL) != (completed >= 1) ||
        (r->workspace != INVALID_HANDLE_VALUE) != (completed >= 2)) return 0;
    for (unsigned i = 0; i < 2; ++i) {
        if (r->entry_at[i] != (unsigned)(completed >= 3+i && completed < 9+i) ||
            r->entry_at[2+i] != (unsigned)(completed >= 5+i && completed < 11+i)) return 0;
    }
    return 1;
}

static int workspace_open(struct recovery *r) {
    r->workspace = bw_open_path(r->work, 1);
    return r->workspace != INVALID_HANDLE_VALUE && bw_facts(r->workspace, 1) &&
        bw_access_profile(r->workspace, &r->principals, 4, 1) == 4 &&
        bw_canonical(r->workspace, r->actual) && !wcscmp(r->actual, r->work);
}

static int step_apply(struct recovery *r, unsigned step) {
    if (step == 0) return branespace_windows_update_guard(r->roots[2], r->old->intent,
        r->old->length, BRANESPACE_GUARD_INITIAL, &r->old->retained) == BRANESPACE_GUARD_OK;
    if (step == 1) {
        PSECURITY_DESCRIPTOR descriptor = NULL;
        if (!ConvertStringSecurityDescriptorToSecurityDescriptorW(
            L"O:BAG:BAD:P(A;;FA;;;BA)(A;;FA;;;SY)", SDDL_REVISION_1, &descriptor, NULL)) return 0;
        SECURITY_ATTRIBUTES security = {sizeof(security), descriptor, FALSE};
        int created = CreateDirectoryW(r->work, &security) != 0;
        LocalFree(descriptor);
        return created && workspace_open(r);
    }
    if (step == 6 || step == 7)
        return bw_publication_rename(r->objects[step - 6], r->roots[step == 6 ? 2 : 0]);
    unsigned id = step < 6 ? step : step - 6;
    if (step < 6) {
        if (FAILED(StringCchPrintfW(r->path, PATH_CAPACITY, L"%s\\%s%s", r->work,
            id < 4 ? L"old-" : L"new-", names[(id - 2) % 2]))) return 0;
    } else if (FAILED(StringCchPrintfW(r->path, PATH_CAPACITY, L"%s\\bin\\%s",
        r->roots[id < 4 ? 2 : 0], names[(id - 2) % 2]))) return 0;
    return bw_publication_rename(r->objects[id], r->path);
}

static int published(struct recovery *r) {
    for (unsigned i = 0; i < 2; ++i) {
        r->old->entries[i] = r->facts[2+i]; r->next->entries[i] = r->facts[4+i];
        r->old->images[i] = r->objects[2+i]; r->objects[2+i] = INVALID_HANDLE_VALUE;
        if (!CloseHandle(r->objects[4+i])) return 0;
        r->objects[4+i] = INVALID_HANDLE_VALUE;
    }
    if (!CloseHandle(r->objects[1])) return 0;
    r->objects[1] = INVALID_HANDLE_VALUE;
    r->old->space.app = bw_open_path(r->roots[0], 1);
    BY_HANDLE_FILE_INFORMATION fact;
    if (r->old->space.app == INVALID_HANDLE_VALUE ||
        !GetFileInformationByHandle(r->old->space.app, &fact) || !bw_same_object(&fact, &r->facts[1]) ||
        bw_access_profile(r->old->space.app, &r->principals, 2, 1) != 2 ||
        !bw_guard_record(r->old->record, &r->principals, r->old->intent, r->old->length) ||
        (r->phases == 12 && !bw_publication_step(r->old->journal, steps[12]))) return 0;
    r->old->root = r->facts[0]; r->next->root = r->facts[1];
    r->old->mode = BRANESPACE_GUARD_RESERVE; r->old->claimed = 1; r->old->publishing = 2;
    r->old->completion_started = r->phases == 14;
    r->next->mode = BRANESPACE_GUARD_INITIAL; r->next->materialized = 1;
    return 1;
}

int branespace_windows_update_recover_files(const wchar_t *application,
    const void *intent, DWORD length, BranespaceWindowsUpdateGuard **installed,
    BranespaceWindowsUpdateGuard **staged) {
    char id[37]; int result = BRANESPACE_GUARD_INVALID;
    if (!installed || !staged || installed == staged) return result;
    *installed = NULL; *staged = NULL;
    if (!bw_publication_identity(intent, length, id)) return result;
    struct recovery *r = HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, sizeof(*r));
    if (!r) return result;
    for (unsigned i = 0; i < 6; ++i) r->objects[i] = INVALID_HANDLE_VALUE;
    r->workspace = INVALID_HANDLE_VALUE;
    result = BRANESPACE_GUARD_REVIEW;
    if (!bw_principals(&r->principals) || !resume(application, intent, length, &r->old) ||
        FAILED(StringCchCopyW(r->roots[0], PATH_CAPACITY, r->old->space.application)) ||
        !bw_publication_path(r->roots[0], id, L"next", r->roots[1]) ||
        !bw_publication_path(r->roots[0], id, L"previous", r->roots[2]) ||
        !bw_publication_path(r->roots[0], id, L"exchange", r->work) ||
        !bw_publication_path(r->roots[0], id, L"completed", r->receipt) ||
        !resume(r->roots[1], intent, length, &r->next) || !open_journal(r)) goto done;
    const wchar_t *leaf = wcsrchr(r->roots[2], L'\\');
    if (!leaf || FAILED(StringCchPrintfW(r->marker, PATH_CAPACITY, L"%.*s\\.%s.branespace-update-pending",
        (int)(leaf - r->roots[2]), r->roots[2], leaf + 1))) goto done;
    int retained = present(r->marker), work = present(r->work);
    if (retained < 0 || work < 0 ||
        (retained && !resume(r->roots[2], intent, length, &r->old->retained)) ||
        (work && !workspace_open(r)) || !roots_read(r) || !entries_read(r)) goto done;
    unsigned completed = r->phases < 12 ? r->phases : 12;
    if (!matches(r, completed)) {
        if (!completed || r->phases > 12 || !matches(r, --completed)) goto done;
    }
    for (unsigned step = completed; step < 12; ++step) {
        if (r->phases == step) {
            if (!bw_publication_step(r->old->journal, steps[step])) goto done;
            ++r->phases;
        } else if (r->phases != step + 1) goto done;
        if (!step_apply(r, step)) goto done;
    }
    if (!published(r)) goto done;
    *installed = r->old; r->old = NULL; *staged = r->next; r->next = NULL;
    result = BRANESPACE_GUARD_OK;
done:
    for (unsigned i = 0; i < 6; ++i)
        if (r->objects[i] != INVALID_HANDLE_VALUE) CloseHandle(r->objects[i]);
    if (r->workspace != INVALID_HANDLE_VALUE) CloseHandle(r->workspace);
    if (r->old) branespace_windows_update_guard_close(r->old);
    if (r->next) branespace_windows_update_guard_close(r->next);
    bw_free_principals(&r->principals); HeapFree(GetProcessHeap(), 0, r);
    return result;
}
