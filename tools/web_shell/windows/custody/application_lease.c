/* Pre-Python Windows application custody. This does not authorize replacement.
 * The installer must acquire write custody over all entry images before moving
 * them; a mapped old image therefore cannot adopt a replacement's identity. */
#ifndef UNICODE
#define UNICODE
#endif
#ifndef _UNICODE
#define _UNICODE
#endif
#define _WIN32_WINNT 0x0A00
#include "application_lease.h"
#include <aclapi.h>
#include <sddl.h>
#include <wchar.h>
#include <stddef.h>
#include <string.h>
#include <strsafe.h>

#include "application_files.h"

static int pending(const wchar_t *marker) {
    DWORD attributes = GetFileAttributesW(marker);
    if (attributes != INVALID_FILE_ATTRIBUTES) return BRANESPACE_LEASE_PENDING;
    return GetLastError() == ERROR_FILE_NOT_FOUND ? BRANESPACE_LEASE_OK : BRANESPACE_LEASE_INVALID;
}

int branespace_windows_application_lease(const wchar_t *application, HANDLE *lease) {
    wchar_t path[PATH_CAPACITY], module[PATH_CAPACITY], marker[PATH_CAPACITY];
    HANDLE ancestors[MAX_COMPONENTS] = {0};
    struct bw_principals identities = {0};
    size_t count = 0, root_count = 0;
    int result = BRANESPACE_LEASE_INVALID, profile = 0;
    HANDLE image = INVALID_HANDLE_VALUE;
    if (!lease) return result;
    *lease = INVALID_HANDLE_VALUE;
    if (!bw_normal_path(application, path) || !bw_principals(&identities)) REJECT();
    size_t length = wcslen(path);
    DWORD module_size = GetModuleFileNameW(NULL, module, PATH_CAPACITY);
    if (!module_size || module_size >= PATH_CAPACITY) REJECT();
    if (!bw_normal_path(module, marker)) REJECT();
    image = bw_open_path(marker, 0);
    if (image == INVALID_HANDLE_VALUE) REJECT();
    module_size = GetFinalPathNameByHandleW(image, module, PATH_CAPACITY,
                                          FILE_NAME_NORMALIZED | VOLUME_NAME_DOS);
    if (!module_size || module_size >= PATH_CAPACITY) REJECT();
    const wchar_t *mapped = !wcsncmp(module, L"\\\\?\\", 4) ? module + 4 : module;
    /* Retain each path component while inspecting the next, without admitting
     * reparse traversal or permitting an opened ancestor to be renamed. */
    for (size_t index = 3; index <= length; ++index) {
        if (index != 3 && index != length && path[index] != L'\\') continue;
        if (count >= MAX_COMPONENTS - 2) REJECT();
        wchar_t saved = path[index];
        path[index] = L'\0';
        HANDLE handle = bw_open_path(path, 1);
        path[index] = saved;
        if (handle == INVALID_HANDLE_VALUE) REJECT();
        ancestors[count++] = handle;
        if (index == 3) {
            wchar_t drive[] = {path[0], L':', L'\\', L'\0'};
            if (!bw_local_ntfs(handle, drive)) REJECT();
        }
    }
    root_count = count;
    /* A DOS short alias must resolve to the same pending name as the installer.
     * Only the retained, non-reparse root supplies its canonical spelling. */
    DWORD canonical_size = GetFinalPathNameByHandleW(ancestors[count - 1], marker, PATH_CAPACITY,
                                                   FILE_NAME_NORMALIZED | VOLUME_NAME_DOS);
    if (!canonical_size || canonical_size >= PATH_CAPACITY || !bw_normal_path(marker, path)) REJECT();
    /* Compare native canonical names: both the parent and image may have been
     * launched through DOS short aliases, but still name the same objects. */
    length = wcslen(path);
    if (_wcsnicmp(mapped, path, length) ||
        (_wcsicmp(mapped + length, L"\\bin\\Branespace.exe") &&
         _wcsicmp(mapped + length, L"\\bin\\BranespaceService.exe"))) REJECT();
    wchar_t *name = wcsrchr(path, L'\\');
    if (!name) REJECT();
    size_t parent_length = (size_t)(name - path);
    if (FAILED(StringCchCopyW(marker, PATH_CAPACITY, L"\\\\?\\")) ||
        FAILED(StringCchCatNW(marker, PATH_CAPACITY, path, parent_length)) ||
        FAILED(StringCchCatW(marker, PATH_CAPACITY, L"\\.")) ||
        FAILED(StringCchCatW(marker, PATH_CAPACITY, name + 1)) ||
        FAILED(StringCchCatW(marker, PATH_CAPACITY, L".branespace-update-pending"))) REJECT();
    profile = bw_access_profile(ancestors[count - 1], &identities, 0, 1);
    if (!profile) REJECT();
    if (profile == 2)
        for (size_t index = 0; index + 1 < count; ++index)
            if (!bw_access_profile(ancestors[index], &identities, 3, 1)) REJECT();
    result = pending(marker);
    if (result != BRANESPACE_LEASE_OK) REJECT();
    result = BRANESPACE_LEASE_INVALID;
    if (FAILED(StringCchCatW(path, PATH_CAPACITY, L"\\bin"))) REJECT();
    ancestors[count] = bw_open_path(path, 1);
    if (ancestors[count] == INVALID_HANDLE_VALUE) REJECT();
    ++count;
    if (!bw_access_profile(ancestors[count - 1], &identities, profile, 1)) REJECT();
    if (!bw_access_profile(image, &identities, profile, 0)) REJECT();
    /* The retained read handle excludes write/delete through descendants; the
     * OS loader independently rejects an installer write gate on a mapped image. */
    result = pending(marker);
    if (result != BRANESPACE_LEASE_OK) REJECT();
    if (bw_access_profile(ancestors[root_count - 1], &identities, profile, 1) != profile) {
        result = BRANESPACE_LEASE_INVALID;
        REJECT();
    }
    *lease = image;
    image = INVALID_HANDLE_VALUE;
done:
    if (image != INVALID_HANDLE_VALUE) CloseHandle(image);
    while (count) CloseHandle(ancestors[--count]);
    bw_free_principals(&identities);
    return result;
}


int branespace_windows_application_environment(HANDLE lease) {
    BY_HANDLE_FILE_INFORMATION info;
    wchar_t identity[128];
    if (!GetFileInformationByHandle(lease, &info)) return 0;
    unsigned long long index = ((unsigned long long)info.nFileIndexHigh << 32) | info.nFileIndexLow;
    if (FAILED(StringCchPrintfW(identity, 128, L"%llu:%lu:%llu",
        (unsigned long long)(ULONG_PTR)lease, (unsigned long)info.dwVolumeSerialNumber, index))) return 0;
    return SetEnvironmentVariableW(L"BRANESPACE_WINDOWS_APPLICATION_LEASE", identity) != 0;
}


/* Keep mutation entrypoints out of both ordinary runtime images. The installer
 * build shares the exact path/ACL facts above without weakening either reader. */
#ifdef BRANESPACE_WINDOWS_INSTALLER
#include "application_guard.h"

static int guard_close_handles(BranespaceWindowsUpdateGuard *guard) {
    int result = 1;
    if (guard->retained && branespace_windows_update_guard_close(guard->retained) != BRANESPACE_GUARD_OK) result = 0;
    guard->retained = NULL;
    if (guard->journal && guard->journal != INVALID_HANDLE_VALUE && !CloseHandle(guard->journal)) result = 0;
    guard->journal = NULL;
    if (guard->record && guard->record != INVALID_HANDLE_VALUE && !CloseHandle(guard->record)) result = 0;
    guard->record = NULL;
    for (size_t i = 0; i < 2; ++i) {
        if (guard->images[i] && guard->images[i] != INVALID_HANDLE_VALUE && !CloseHandle(guard->images[i])) result = 0;
        guard->images[i] = NULL;
    }
    if (!bw_namespace_close(&guard->space)) result = 0;
    return result;
}

int branespace_windows_update_guard_close(BranespaceWindowsUpdateGuard *guard) {
    if (!guard) return BRANESPACE_GUARD_INVALID;
    int result = guard_close_handles(guard);
    HeapFree(GetProcessHeap(), 0, guard);
    return result ? BRANESPACE_GUARD_OK : BRANESPACE_GUARD_REVIEW;
}

HANDLE bw_guard_open(const wchar_t *path, DWORD access, DWORD sharing,
                         DWORD disposition, SECURITY_ATTRIBUTES *security) {
    wchar_t native[PATH_CAPACITY];
    if (FAILED(StringCchCopyW(native, PATH_CAPACITY, L"\\\\?\\")) ||
        FAILED(StringCchCatW(native, PATH_CAPACITY, path))) return INVALID_HANDLE_VALUE;
    return CreateFileW(native, access, sharing, security, disposition,
                      FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_WRITE_THROUGH, NULL);
}

int bw_guard_record(HANDLE handle, const struct bw_principals *identities,
                        const void *intent, DWORD length) {
    BY_HANDLE_FILE_INFORMATION info;
    LARGE_INTEGER zero = {0};
    BYTE bytes[4096];
    DWORD received = 0;
    return bw_facts(handle, 0) && bw_access_profile(handle, identities, 2, 0) == 2 &&
        GetFileInformationByHandle(handle, &info) && !info.nFileSizeHigh && info.nFileSizeLow == length &&
        SetFilePointerEx(handle, zero, NULL, FILE_BEGIN) &&
        ReadFile(handle, bytes, length, &received, NULL) && received == length &&
        !memcmp(bytes, intent, length);
}

/* Retain the trusted parent namespace. Application/bin directories are needed
 * only during validation; keeping them open would prevent the later move after
 * the individually gated entry images have been moved out. */
static int guard_images(BranespaceWindowsUpdateGuard *guard,
                         const struct bw_principals *identities, HANDLE app, int resume) {
    if (app == INVALID_HANDLE_VALUE) return resume ? BRANESPACE_GUARD_OK : BRANESPACE_GUARD_INVALID;
    wchar_t path[PATH_CAPACITY];
    if (FAILED(StringCchCopyW(path, PATH_CAPACITY, guard->space.application)) ||
        FAILED(StringCchCatW(path, PATH_CAPACITY, L"\\bin"))) return BRANESPACE_GUARD_INVALID;
    HANDLE bin = bw_open_path(path, 1);
    if (bin == INVALID_HANDLE_VALUE) {
        DWORD error = GetLastError();
        return resume && (error == ERROR_FILE_NOT_FOUND || error == ERROR_PATH_NOT_FOUND)
            ? BRANESPACE_GUARD_OK : BRANESPACE_GUARD_INVALID;
    }
    int result = BRANESPACE_GUARD_INVALID;
    if (bw_access_profile(bin, identities, 2, 1) != 2) goto done;
    const wchar_t *names[] = {L"\\bin\\Branespace.exe", L"\\bin\\BranespaceService.exe"};
    for (size_t index = 0; index < 2; ++index) {
        if (FAILED(StringCchCopyW(path, PATH_CAPACITY, guard->space.application)) ||
            FAILED(StringCchCatW(path, PATH_CAPACITY, names[index]))) goto done;
        guard->images[index] = bw_guard_open(path, GENERIC_READ | GENERIC_WRITE | DELETE,
            FILE_SHARE_READ | FILE_SHARE_DELETE, OPEN_EXISTING, NULL);
        if (guard->images[index] == INVALID_HANDLE_VALUE) {
            DWORD error = GetLastError();
            if (error == ERROR_SHARING_VIOLATION || error == ERROR_LOCK_VIOLATION) result = BRANESPACE_GUARD_BUSY;
            else if (resume && error == ERROR_FILE_NOT_FOUND) continue;
            goto done;
        }
        BY_HANDLE_FILE_INFORMATION observed;
        if (!bw_facts(guard->images[index], 0) || bw_access_profile(guard->images[index], identities, 2, 0) != 2 ||
            !GetFileInformationByHandle(guard->images[index], &observed)) goto done;
        const BY_HANDLE_FILE_INFORMATION *expected = &guard->entries[index];
        if (guard->checkpointed && (!bw_same_object(&observed, expected) ||
            observed.nFileSizeHigh != expected->nFileSizeHigh || observed.nFileSizeLow != expected->nFileSizeLow ||
            CompareFileTime(&observed.ftLastWriteTime, &expected->ftLastWriteTime))) goto done;
        guard->entries[index] = observed;
    }
    result = BRANESPACE_GUARD_OK;
done:
    CloseHandle(bin);
    return result;
}

/* Only the original live reservation may progress, once. The held application
 * directory and marker cannot be replaced between reservation and this claim.
 * Failure preserves the durable hold and any acquired image gates; explicit
 * repair must reconcile the request instead of silently retrying it. */
int branespace_windows_update_guard_claim(BranespaceWindowsUpdateGuard *guard) {
    struct bw_principals identities = {0};
    int result = BRANESPACE_GUARD_INVALID;
    if (!guard || InterlockedCompareExchange(&guard->claimable, 0, 1) != 1) return result;
    if (guard->checkpointed < 0 || !bw_principals(&identities)) goto done;
    result = BRANESPACE_GUARD_REVIEW;
    if (!bw_guard_record(guard->record, &identities, guard->intent, guard->length) ||
        guard->space.app == INVALID_HANDLE_VALUE ||
        bw_access_profile(guard->space.app, &identities, 2, 1) != 2) goto done;
    result = guard_images(guard, &identities, guard->space.app, 0);
    if (result != BRANESPACE_GUARD_OK) goto done;
    result = BRANESPACE_GUARD_REVIEW;
    if (!bw_guard_record(guard->record, &identities, guard->intent, guard->length) ||
        !FlushFileBuffers(guard->record) || !CloseHandle(guard->space.app)) goto done;
    guard->space.app = INVALID_HANDLE_VALUE;
    guard->claimed = 1;
    result = BRANESPACE_GUARD_OK;
done:
    bw_free_principals(&identities);
    return result;
}

int branespace_windows_update_guard(const wchar_t *application,
    const void *intent, DWORD length, enum branespace_windows_guard_mode mode, BranespaceWindowsUpdateGuard **output) {
    struct bw_principals identities = {0};
    PSECURITY_DESCRIPTOR descriptor = NULL;
    BranespaceWindowsUpdateGuard *guard = NULL;
    BYTE captured[4096];
    int result = BRANESPACE_GUARD_INVALID, phase = 0;
    if (!output) return result;
    *output = NULL;
    if (!intent || !length || length > sizeof(captured) ||
        (mode != BRANESPACE_GUARD_BEGIN && mode != BRANESPACE_GUARD_RESUME &&
         mode != BRANESPACE_GUARD_INITIAL && mode != BRANESPACE_GUARD_RESERVE)) return result;
    int resume = mode == BRANESPACE_GUARD_RESUME;
    int reserve = mode == BRANESPACE_GUARD_RESERVE;
    memcpy(captured, intent, length);
    guard = HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, sizeof(*guard));
    phase = 1;
    if (!guard || !bw_principals(&identities)) goto done;
    phase = 2;
    if (!bw_namespace_open(application, &identities, &guard->space,
                           resume || mode == BRANESPACE_GUARD_INITIAL) ||
        (mode == BRANESPACE_GUARD_INITIAL && guard->space.app != INVALID_HANDLE_VALUE)) goto done;
    phase = 3;
    if (resume) {
        guard->record = bw_guard_open(guard->space.marker, GENERIC_READ | GENERIC_WRITE,
                                  FILE_SHARE_READ, OPEN_EXISTING, NULL);
        if (guard->record == INVALID_HANDLE_VALUE) {
            DWORD error = GetLastError();
            result = error == ERROR_SHARING_VIOLATION || error == ERROR_LOCK_VIOLATION
                ? BRANESPACE_GUARD_BUSY : BRANESPACE_GUARD_REVIEW;
            goto done;
        }
        if (!bw_guard_record(guard->record, &identities, captured, length)) {
            result = BRANESPACE_GUARD_REVIEW; goto done;
        }
    }
    phase = 4;
    if (!reserve) {
        result = guard_images(guard, &identities, guard->space.app, mode != BRANESPACE_GUARD_BEGIN);
        if (result != BRANESPACE_GUARD_OK) goto done;
    }
    result = BRANESPACE_GUARD_REVIEW;
    phase = 5;
    if (!resume) {
        if (!ConvertStringSecurityDescriptorToSecurityDescriptorW(
            L"O:BAG:BAD:P(A;;FA;;;BA)(A;;FA;;;SY)(A;;FR;;;BU)",
            SDDL_REVISION_1, &descriptor, NULL)) goto done;
        SECURITY_ATTRIBUTES security = {sizeof(security), descriptor, FALSE};
        guard->record = bw_guard_open(guard->space.marker, GENERIC_READ | GENERIC_WRITE,
                                  FILE_SHARE_READ, CREATE_NEW, &security);
        if (guard->record == INVALID_HANDLE_VALUE) goto done;
        /* Every failure after creation retains the hold, including empty or
         * partial writes. No delete-on-close or implicit retry is permitted. */
        DWORD written = 0;
        if (!WriteFile(guard->record, captured, length, &written, NULL) || written != length) goto done;
    }
    phase = 6;
    if (!bw_guard_record(guard->record, &identities, captured, length) ||
        !FlushFileBuffers(guard->record)) goto done;
    memcpy(guard->intent, captured, length);
    guard->length = length;
    guard->mode = mode;
    if (guard->space.app != INVALID_HANDLE_VALUE &&
        !GetFileInformationByHandle(guard->space.app, &guard->root)) goto done;
    if (reserve) {
        guard->claimable = 1;
    } else if (guard->space.app != INVALID_HANDLE_VALUE) {
        if (!CloseHandle(guard->space.app)) goto done;
        guard->space.app = INVALID_HANDLE_VALUE;
    }
    *output = guard;
    guard = NULL;
    result = BRANESPACE_GUARD_OK;
done:
#ifdef BRANESPACE_LEASE_TEST_TRACE
    if (result) fprintf(stderr, "guard_probe_phase=%d result=%d winerror=%lu\n", phase, result, GetLastError());
#else
    (void)phase;
#endif
    if (descriptor) LocalFree(descriptor);
    bw_free_principals(&identities);
    if (guard) branespace_windows_update_guard_close(guard);
    return result;
}

/* Fresh publication trees have their own pending record before materialization,
 * so ordinary launch never treats an inert staging tree as an installed app. */
static int operation_identity(const void *raw, DWORD length, const char *prefix, char id[37]) {
    const char *body = raw;
    size_t start = strlen(prefix);
    if (!body || length != start + 36 + 1 + 64 + 1 || memcmp(body, prefix, start) ||
        body[start+36] != '\n' || body[length-1] != '\n') return 0;
    for (unsigned i = 0; i < 36; ++i) {
        char c = body[start+i];
        if (i == 8 || i == 13 || i == 18 || i == 23) { if (c != '-') return 0; }
        else if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'))) return 0;
    }
    for (unsigned i = 0; i < 64; ++i) {
        char c = body[start+37+i];
        if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'))) return 0;
    }
    memcpy(id, body+start, 36); id[36] = '\0';
    return 1;
}

int bw_publication_identity(const void *raw, DWORD length, char id[37]) {
    return operation_identity(raw, length, "branespace.windows_package_reservation.v1\n", id);
}

int bw_publication_path(const wchar_t *application, const char *id,
    const wchar_t *role, wchar_t path[PATH_CAPACITY]) {
    wchar_t wide_id[37];
    return MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, id, -1, wide_id, 37) == 37 &&
        SUCCEEDED(StringCchPrintfW(path, PATH_CAPACITY, L"%s.branespace-%s.%s", application, role, wide_id));
}

int branespace_windows_update_stage(const wchar_t *application, const void *intent,
    DWORD length, BranespaceWindowsUpdateGuard **output) {
    wchar_t path[PATH_CAPACITY], normal[PATH_CAPACITY]; char id[37];
    if (!output) return BRANESPACE_GUARD_INVALID;
    *output = NULL;
    if (!bw_publication_identity(intent, length, id) || !bw_normal_path(application, normal) ||
        !bw_publication_path(normal, id, L"next", path)) return BRANESPACE_GUARD_INVALID;
    return branespace_windows_update_guard(path, intent, length, BRANESPACE_GUARD_INITIAL, output);
}

const wchar_t *branespace_windows_update_stage_path(BranespaceWindowsUpdateGuard *g) {
    struct bw_principals p = {0};
    int current = g && g->mode == BRANESPACE_GUARD_INITIAL && !g->materialized &&
        !g->publishing && bw_principals(&p) && bw_guard_record(g->record, &p, g->intent, g->length) &&
        GetFileAttributesW(g->space.application) == INVALID_FILE_ATTRIBUTES && GetLastError() == ERROR_FILE_NOT_FOUND;
    bw_free_principals(&p);
    return current ? g->space.application : NULL;
}

int bw_same_object(const BY_HANDLE_FILE_INFORMATION *a, const BY_HANDLE_FILE_INFORMATION *b) {
    return a->dwVolumeSerialNumber == b->dwVolumeSerialNumber &&
        a->nFileIndexHigh == b->nFileIndexHigh && a->nFileIndexLow == b->nFileIndexLow;
}

int branespace_windows_update_stage_materialized(BranespaceWindowsUpdateGuard *g, HANDLE *directory) {
    struct bw_principals p = {0}; wchar_t actual[PATH_CAPACITY];
    int result = BRANESPACE_GUARD_INVALID;
    if (!g || g->mode != BRANESPACE_GUARD_INITIAL || g->materialized ||
        !directory || *directory == INVALID_HANDLE_VALUE || g->space.app != INVALID_HANDLE_VALUE) return result;
    g->materialized = -1; /* A failed admission is never retried into these bytes. */
    if (!bw_principals(&p)) goto done;
    if (!bw_guard_record(g->record, &p, g->intent, g->length) || !bw_facts(*directory, 1) ||
        bw_access_profile(*directory, &p, 2, 1) != 2 || !bw_canonical(*directory, actual) ||
        wcscmp(actual, g->space.application) || !GetFileInformationByHandle(*directory, &g->root)) goto done;
    g->space.app = *directory; *directory = INVALID_HANDLE_VALUE;
    result = guard_images(g, &p, g->space.app, 0);
    if (result == BRANESPACE_GUARD_OK) g->materialized = 1;
done:
    bw_free_principals(&p);
    return result;
}

static int publication_write(HANDLE journal, const void *bytes, DWORD length) {
    DWORD written = 0;
    return WriteFile(journal, bytes, length, &written, NULL) && written == length && FlushFileBuffers(journal);
}

#ifdef BRANESPACE_PUBLICATION_TEST_FAULTS
int bw_test_publication_step(const char *, int);
#endif

int bw_publication_step(HANDLE journal, const char *phase) {
#ifdef BRANESPACE_PUBLICATION_TEST_FAULTS
    if (!bw_test_publication_step(phase, 0)) return 0;
#endif
    int written = publication_write(journal, phase, (DWORD)strlen(phase));
#ifdef BRANESPACE_PUBLICATION_TEST_FAULTS
    if (written && !bw_test_publication_step(phase, 1)) return 0;
#endif
    return written;
}

static int publication_fact(HANDLE journal, HANDLE object, unsigned number) {
    BY_HANDLE_FILE_INFORMATION fact; char raw[192];
    if (!GetFileInformationByHandle(object, &fact) || FAILED(StringCchPrintfA(raw, sizeof(raw),
        "%u %lu %lu %lu %lu %lu %lu %lu\n", number, (unsigned long)fact.dwVolumeSerialNumber,
        (unsigned long)fact.nFileIndexHigh, (unsigned long)fact.nFileIndexLow,
        (unsigned long)fact.nFileSizeHigh, (unsigned long)fact.nFileSizeLow,
        (unsigned long)fact.ftLastWriteTime.dwHighDateTime, (unsigned long)fact.ftLastWriteTime.dwLowDateTime))) return 0;
    return bw_publication_step(journal, raw);
}

static HANDLE publication_directory(BranespaceWindowsUpdateGuard *g, const struct bw_principals *p) {
    wchar_t native[PATH_CAPACITY];
    if (FAILED(StringCchPrintfW(native, PATH_CAPACITY, L"\\\\?\\%s", g->space.application))) return INVALID_HANDLE_VALUE;
    HANDLE handle = CreateFileW(native, DELETE | READ_CONTROL | FILE_READ_ATTRIBUTES,
        FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, NULL, OPEN_EXISTING,
        FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_BACKUP_SEMANTICS, NULL);
    BY_HANDLE_FILE_INFORMATION fact;
    if (handle != INVALID_HANDLE_VALUE && (!bw_facts(handle, 1) ||
        bw_access_profile(handle, p, 2, 1) != 2 || !GetFileInformationByHandle(handle, &fact) ||
        !bw_same_object(&fact, &g->root))) {
        CloseHandle(handle); handle = INVALID_HANDLE_VALUE;
    }
    return handle;
}

int bw_publication_rename(HANDLE object, const wchar_t *target) {
    size_t bytes = wcslen(target) * sizeof(wchar_t), size = sizeof(FILE_RENAME_INFO) + bytes;
    FILE_RENAME_INFO *rename = HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, size);
    if (!rename) return 0;
    rename->ReplaceIfExists = FALSE;
    rename->FileNameLength = (DWORD)bytes;
    memcpy(rename->FileName, target, bytes);
    int result = SetFileInformationByHandle(object, FileRenameInfo, rename, (DWORD)size) != 0;
    HeapFree(GetProcessHeap(), 0, rename);
    wchar_t actual[PATH_CAPACITY];
    return result && bw_canonical(object, actual) && !wcscmp(actual, target);
}

static int publication_images(BranespaceWindowsUpdateGuard *g, HANDLE journal,
    const wchar_t *directory, const wchar_t *prefix, const char *phase) {
    const wchar_t *names[] = {L"Branespace.exe", L"BranespaceService.exe"};
    wchar_t path[PATH_CAPACITY];
    for (unsigned i = 0; i < 2; ++i) {
        char step[96];
        if (FAILED(StringCchPrintfW(path, PATH_CAPACITY, L"%s\\%s%s", directory, prefix, names[i])) ||
            FAILED(StringCchPrintfA(step, sizeof(step), "%s-%u\n", phase, i)) ||
            !bw_publication_step(journal, step) || !bw_publication_rename(g->images[i], path)) return 0;
    }
    return 1;
}

/* Record exact original objects while their runtime images may still be
 * mapped. The coordinator must finish this before dispatching any owner stop.
 * A later write claim checks these same facts; this checkpoint moves nothing. */
int branespace_windows_update_guard_checkpoint(BranespaceWindowsUpdateGuard *old,
    BranespaceWindowsUpdateGuard *next) {
    struct bw_principals p = {0}; PSECURITY_DESCRIPTOR descriptor = NULL;
    HANDLE images[2] = {INVALID_HANDLE_VALUE, INVALID_HANDLE_VALUE}, bin = INVALID_HANDLE_VALUE;
    wchar_t path[PATH_CAPACITY]; char id[37]; int result = BRANESPACE_GUARD_INVALID;
    if (!old || !next || old == next || old->mode != BRANESPACE_GUARD_RESERVE ||
        old->claimable != 1 || old->claimed || old->checkpointed || old->publishing ||
        next->mode != BRANESPACE_GUARD_INITIAL || next->materialized != 1 || next->publishing ||
        old->length != next->length || memcmp(old->intent, next->intent, old->length) ||
        !bw_publication_identity(old->intent, old->length, id) ||
        !bw_publication_path(old->space.application, id, L"next", path) ||
        wcscmp(path, next->space.application)) return result;
    old->checkpointed = -1;
    result = BRANESPACE_GUARD_REVIEW;
    if (!bw_principals(&p) ||
        !bw_guard_record(old->record, &p, old->intent, old->length) ||
        !bw_guard_record(next->record, &p, next->intent, next->length) ||
        !bw_facts(old->space.app, 1) || bw_access_profile(old->space.app, &p, 2, 1) != 2 ||
        !bw_facts(next->space.app, 1) || bw_access_profile(next->space.app, &p, 2, 1) != 2 ||
        old->root.dwVolumeSerialNumber != next->root.dwVolumeSerialNumber ||
        FAILED(StringCchPrintfW(path, PATH_CAPACITY, L"%s\\bin", old->space.application))) goto done;
    bin = bw_open_path(path, 1);
    if (bin == INVALID_HANDLE_VALUE || bw_access_profile(bin, &p, 2, 1) != 2) goto done;
    const wchar_t *names[] = {L"Branespace.exe", L"BranespaceService.exe"};
    for (unsigned i = 0; i < 2; ++i) {
        if (FAILED(StringCchPrintfW(path, PATH_CAPACITY, L"%s\\bin\\%s", old->space.application, names[i]))) goto done;
        images[i] = bw_guard_open(path, GENERIC_READ, FILE_SHARE_READ, OPEN_EXISTING, NULL);
        if (images[i] == INVALID_HANDLE_VALUE || !bw_facts(images[i], 0) ||
            bw_access_profile(images[i], &p, 2, 0) != 2 ||
            !GetFileInformationByHandle(images[i], &old->entries[i])) goto done;
    }
    if (!ConvertStringSecurityDescriptorToSecurityDescriptorW(
        L"O:BAG:BAD:P(A;;FA;;;BA)(A;;FA;;;SY)(A;;FR;;;BU)", SDDL_REVISION_1, &descriptor, NULL) ||
        FAILED(StringCchPrintfW(path, PATH_CAPACITY, L"%s.files", old->space.marker))) goto done;
    SECURITY_ATTRIBUTES security = {sizeof(security), descriptor, FALSE};
    old->journal = bw_guard_open(path, GENERIC_READ | GENERIC_WRITE, FILE_SHARE_READ, CREATE_NEW, &security);
    if (old->journal == INVALID_HANDLE_VALUE || !bw_facts(old->journal, 0) ||
        bw_access_profile(old->journal, &p, 2, 0) != 2 ||
        !bw_publication_step(old->journal, "branespace.windows_application_publication.v1\n") ||
        !publication_write(old->journal, old->intent, old->length) ||
        !publication_fact(old->journal, old->space.app, 0) || !publication_fact(old->journal, next->space.app, 1)) goto done;
    for (unsigned i = 0; i < 2; ++i)
        if (!publication_fact(old->journal, images[i], 2+i) ||
            !publication_fact(old->journal, next->images[i], 4+i)) goto done;
    old->checkpointed = 1;
    result = BRANESPACE_GUARD_OK;
done:
    for (unsigned i = 0; i < 2; ++i)
        if (images[i] != INVALID_HANDLE_VALUE) CloseHandle(images[i]);
    if (bin != INVALID_HANDLE_VALUE) CloseHandle(bin);
    if (descriptor) LocalFree(descriptor);
    bw_free_principals(&p);
    return result;
}

/* Move exact held objects, never overwrite a destination, and never clear the
 * startup reservation. The journal describes attempted phases, not automatic
 * retry authority. Loss or partial failure requires explicit reconciliation. */
int branespace_windows_update_guard_publish(BranespaceWindowsUpdateGuard *old,
    BranespaceWindowsUpdateGuard *next) {
    struct bw_principals p = {0}; PSECURITY_DESCRIPTOR descriptor = NULL;
    HANDLE previous_body = INVALID_HANDLE_VALUE, next_body = INVALID_HANDLE_VALUE, work = INVALID_HANDLE_VALUE;
    wchar_t retained[PATH_CAPACITY], workspace[PATH_CAPACITY], path[PATH_CAPACITY];
    char id[37]; int result = BRANESPACE_GUARD_INVALID;
    if (!old || !next || old == next || old->mode != BRANESPACE_GUARD_RESERVE || !old->claimed ||
        old->checkpointed != 1 || old->publishing || next->mode != BRANESPACE_GUARD_INITIAL || next->materialized != 1 ||
        old->length != next->length || memcmp(old->intent, next->intent, old->length) ||
        !bw_publication_identity(old->intent, old->length, id) ||
        !bw_publication_path(old->space.application, id, L"next", path) || wcscmp(path, next->space.application)) return result;
    old->publishing = 1;
    if (!bw_principals(&p)) goto done;
    result = BRANESPACE_GUARD_REVIEW;
    if (!bw_guard_record(old->record, &p, old->intent, old->length) ||
        !bw_guard_record(next->record, &p, next->intent, next->length) ||
        !bw_publication_path(old->space.application, id, L"previous", retained) ||
        !bw_publication_path(old->space.application, id, L"exchange", workspace)) goto done;
    if (GetFileAttributesW(retained) != INVALID_FILE_ATTRIBUTES || GetLastError() != ERROR_FILE_NOT_FOUND ||
        GetFileAttributesW(workspace) != INVALID_FILE_ATTRIBUTES || GetLastError() != ERROR_FILE_NOT_FOUND) goto done;
    /* Entry-image write gates continue to prevent directory relocation while
     * this final reader is released and exact DELETE handles are acquired. */
    if (!CloseHandle(next->space.app)) goto done;
    next->space.app = INVALID_HANDLE_VALUE;
    previous_body = publication_directory(old, &p); next_body = publication_directory(next, &p);
    if (previous_body == INVALID_HANDLE_VALUE || next_body == INVALID_HANDLE_VALUE ||
        old->root.dwVolumeSerialNumber != next->root.dwVolumeSerialNumber ||
        !bw_facts(old->journal, 0) || bw_access_profile(old->journal, &p, 2, 0) != 2) goto done;
    /* The retained old tree must remain blocked after our image handles close. */
    if (!bw_publication_step(old->journal, "reserve-retained-tree\n") ||
        branespace_windows_update_guard(retained, old->intent, old->length,
            BRANESPACE_GUARD_INITIAL, &old->retained) != BRANESPACE_GUARD_OK) goto done;
    if (!ConvertStringSecurityDescriptorToSecurityDescriptorW(
        L"O:BAG:BAD:P(A;;FA;;;BA)(A;;FA;;;SY)", SDDL_REVISION_1, &descriptor, NULL)) goto done;
    SECURITY_ATTRIBUTES security = {sizeof(security), descriptor, FALSE};
    if (!bw_publication_step(old->journal, "workspace\n") || !CreateDirectoryW(workspace, &security) ||
        (work = bw_open_path(workspace, 1)) == INVALID_HANDLE_VALUE || bw_access_profile(work, &p, 4, 1) != 4) goto done;
    if (!publication_images(old, old->journal, workspace, L"old-", "retain-old-entry") ||
        !publication_images(next, old->journal, workspace, L"new-", "retain-new-entry") ||
        !bw_publication_step(old->journal, "retain-old-tree\n") || !bw_publication_rename(previous_body, retained) ||
        !bw_publication_step(old->journal, "place-new-tree\n") || !bw_publication_rename(next_body, old->space.application) ||
        FAILED(StringCchPrintfW(path, PATH_CAPACITY, L"%s\\bin", retained)) ||
        !publication_images(old, old->journal, path, L"", "place-old-entry") ||
        FAILED(StringCchPrintfW(path, PATH_CAPACITY, L"%s\\bin", old->space.application)) ||
        !publication_images(next, old->journal, path, L"", "place-new-entry")) goto done;
    /* Release only the new image write gates so the ordinary account can verify
     * its new selection. The installed pending marker still blocks startup. */
    for (unsigned i = 0; i < 2; ++i) {
        if (!CloseHandle(next->images[i])) goto done;
        next->images[i] = INVALID_HANDLE_VALUE;
    }
    if (!CloseHandle(next_body)) goto done;
    next_body = INVALID_HANDLE_VALUE;
    old->space.app = bw_open_path(old->space.application, 1);
    BY_HANDLE_FILE_INFORMATION published;
    if (old->space.app == INVALID_HANDLE_VALUE || !GetFileInformationByHandle(old->space.app, &published) ||
        !bw_same_object(&published, &next->root) || bw_access_profile(old->space.app, &p, 2, 1) != 2 ||
        !bw_guard_record(old->record, &p, old->intent, old->length) ||
        !bw_publication_step(old->journal, "files-published\n")) goto done;
    old->publishing = 2;
    result = BRANESPACE_GUARD_OK;
done:
    if (previous_body != INVALID_HANDLE_VALUE) CloseHandle(previous_body);
    if (next_body != INVALID_HANDLE_VALUE) CloseHandle(next_body);
    if (work != INVALID_HANDLE_VALUE) CloseHandle(work);
    if (descriptor) LocalFree(descriptor);
    bw_free_principals(&p);
    return result;
}

/* The pending record deliberately denies rename while an ordinary participant
 * reads it. Only after all selected replies may the installer reopen the exact
 * object with DELETE access. The protected parent remains held, the pending name
 * remains in place, and an identity mismatch leaves completion unavailable. */
static int completion_reopen(HANDLE *file, const wchar_t *path, const struct bw_principals *p, DWORD access) {
    BY_HANDLE_FILE_INFORMATION before, after;
    if (!file || !*file || *file == INVALID_HANDLE_VALUE ||
        !GetFileInformationByHandle(*file, &before) || !FlushFileBuffers(*file)) return 0;
    HANDLE prior = *file; *file = INVALID_HANDLE_VALUE;
    if (!CloseHandle(prior)) return 0;
    *file = bw_guard_open(path, access, FILE_SHARE_READ, OPEN_EXISTING, NULL);
    return *file != INVALID_HANDLE_VALUE && bw_facts(*file, 0) &&
        bw_access_profile(*file, p, 2, 0) == 2 && GetFileInformationByHandle(*file, &after) &&
        bw_same_object(&before, &after) && before.nFileSizeHigh == after.nFileSizeHigh &&
        before.nFileSizeLow == after.nFileSizeLow;
}

/* An initial installation has no old application or participant journal. Its
 * exact pending record is the startup fence until authenticated files and the
 * caller's freshly created empty inventory are complete. Archive, never delete
 * or overwrite, that record while the application and image gates remain held. */
int branespace_windows_initial_complete(BranespaceWindowsUpdateGuard *g) {
    struct bw_principals p = {0}; BY_HANDLE_FILE_INFORMATION fact;
    struct initial_paths { wchar_t receipt[PATH_CAPACITY], path[PATH_CAPACITY], actual[PATH_CAPACITY]; } *paths = NULL;
    char id[37]; int result = BRANESPACE_GUARD_INVALID;
    if (!g || g->mode != BRANESPACE_GUARD_INITIAL || g->materialized != 1 || g->publishing ||
        !operation_identity(g->intent, g->length, "branespace.windows_initial_install.v1\n", id)) return result;
    g->publishing = 1; /* Failure is terminal for this attempt, including reopen. */
    result = BRANESPACE_GUARD_REVIEW;
    paths = HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, sizeof(*paths));
    if (!paths || !bw_principals(&p) || !bw_facts(g->space.app, 1) ||
        bw_access_profile(g->space.app, &p, 2, 1) != 2 ||
        !bw_canonical(g->space.app, paths->actual) || wcscmp(paths->actual, g->space.application) ||
        !GetFileInformationByHandle(g->space.app, &fact) || !bw_same_object(&fact, &g->root) ||
        !bw_guard_record(g->record, &p, g->intent, g->length) ||
        !bw_publication_path(g->space.application, id, L"installed", paths->receipt)) goto done;
    const wchar_t *names[] = {L"Branespace.exe", L"BranespaceService.exe"};
    for (unsigned i = 0; i < 2; ++i) {
        if (!bw_facts(g->images[i], 0) || bw_access_profile(g->images[i], &p, 2, 0) != 2 ||
            !GetFileInformationByHandle(g->images[i], &fact) || !bw_same_object(&fact, &g->entries[i]) ||
            fact.nFileSizeHigh != g->entries[i].nFileSizeHigh || fact.nFileSizeLow != g->entries[i].nFileSizeLow ||
            CompareFileTime(&fact.ftLastWriteTime, &g->entries[i].ftLastWriteTime) ||
            FAILED(StringCchPrintfW(paths->path, PATH_CAPACITY, L"%s\\bin\\%s", g->space.application, names[i])) ||
            !bw_canonical(g->images[i], paths->actual) || wcscmp(paths->actual, paths->path)) goto done;
    }
    if (GetFileAttributesW(paths->receipt) != INVALID_FILE_ATTRIBUTES || GetLastError() != ERROR_FILE_NOT_FOUND ||
        !completion_reopen(&g->record, g->space.marker, &p, GENERIC_READ | GENERIC_WRITE | DELETE) ||
        !bw_guard_record(g->record, &p, g->intent, g->length) ||
        !bw_publication_rename(g->record, paths->receipt) || !FlushFileBuffers(g->record) ||
        !completion_reopen(&g->record, paths->receipt, &p, GENERIC_READ) ||
        !bw_guard_record(g->record, &p, g->intent, g->length)) goto done;
    g->publishing = 4;
    result = BRANESPACE_GUARD_OK;
done:
    if (paths) HeapFree(GetProcessHeap(), 0, paths);
    bw_free_principals(&p);
    return result;
}

static int completion_entries(BranespaceWindowsUpdateGuard *old,
    BranespaceWindowsUpdateGuard *next, const struct bw_principals *p,
    wchar_t path[PATH_CAPACITY], wchar_t actual[PATH_CAPACITY]) {
    const wchar_t *names[] = {L"Branespace.exe", L"BranespaceService.exe"};
    for (unsigned i = 0; i < 2; ++i) {
        BY_HANDLE_FILE_INFORMATION fact;
        if (next->images[i] != INVALID_HANDLE_VALUE ||
            FAILED(StringCchPrintfW(path, PATH_CAPACITY, L"%s\\bin\\%s", old->space.application, names[i])) ||
            (next->images[i] = bw_open_path(path, 0)) == INVALID_HANDLE_VALUE ||
            !bw_facts(next->images[i], 0) || bw_access_profile(next->images[i], p, 2, 0) != 2 ||
            !GetFileInformationByHandle(next->images[i], &fact) || !bw_same_object(&fact, &next->entries[i]) ||
            fact.nFileSizeHigh != next->entries[i].nFileSizeHigh || fact.nFileSizeLow != next->entries[i].nFileSizeLow ||
            CompareFileTime(&fact.ftLastWriteTime, &next->entries[i].ftLastWriteTime) ||
            !bw_canonical(next->images[i], actual) || wcscmp(actual, path) ||
            FAILED(StringCchPrintfW(path, PATH_CAPACITY, L"%s\\bin\\%s", old->retained->space.application, names[i])) ||
            !bw_facts(old->images[i], 0) || bw_access_profile(old->images[i], p, 2, 0) != 2 ||
            !GetFileInformationByHandle(old->images[i], &fact) || !bw_same_object(&fact, &old->entries[i]) ||
            !bw_canonical(old->images[i], actual) || wcscmp(actual, path)) return 0;
    }
    return 1;
}

int branespace_windows_update_guard_complete(BranespaceWindowsUpdateGuard *old,
    BranespaceWindowsUpdateGuard *next) {
    struct bw_principals p = {0}; BY_HANDLE_FILE_INFORMATION published;
    struct completion_paths {
        wchar_t receipt[PATH_CAPACITY], journal[PATH_CAPACITY], archived[PATH_CAPACITY];
        wchar_t scratch[PATH_CAPACITY], actual[PATH_CAPACITY];
    } *paths = NULL;
    char id[37]; int result = BRANESPACE_GUARD_INVALID;
    if (!old || !next || old == next || old->mode != BRANESPACE_GUARD_RESERVE || !old->claimed ||
        old->publishing != 2 || !old->retained || next->mode != BRANESPACE_GUARD_INITIAL || next->materialized != 1 ||
        old->length != next->length || memcmp(old->intent, next->intent, old->length) ||
        !bw_publication_identity(old->intent, old->length, id)) return result;
    old->publishing = 3; /* A failed or uncertain completion is never repeated. */
    result = BRANESPACE_GUARD_REVIEW;
    /* Full-length Windows paths are bounded scratch data, not call-stack state. */
    paths = HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, sizeof(*paths));
    if (!paths) goto done;
    wchar_t *receipt = paths->receipt, *journal = paths->journal, *archived = paths->archived, *actual = paths->actual;
    if (!bw_principals(&p) || !bw_facts(old->space.app, 1) ||
        bw_access_profile(old->space.app, &p, 2, 1) != 2 ||
        !bw_canonical(old->space.app, actual) || wcscmp(actual, old->space.application) ||
        !GetFileInformationByHandle(old->space.app, &published) || !bw_same_object(&published, &next->root) ||
        !bw_guard_record(old->record, &p, old->intent, old->length) ||
        !bw_guard_record(next->record, &p, old->intent, old->length) ||
        !bw_guard_record(old->retained->record, &p, old->intent, old->length) ||
        !completion_entries(old, next, &p, paths->scratch, actual) ||
        !bw_publication_path(old->space.application, id, L"completed", receipt) ||
        FAILED(StringCchPrintfW(journal, PATH_CAPACITY, L"%s.files", old->space.marker)) ||
        FAILED(StringCchPrintfW(archived, PATH_CAPACITY, L"%s.files", receipt))) goto done;
    if (GetFileAttributesW(receipt) != INVALID_FILE_ATTRIBUTES || GetLastError() != ERROR_FILE_NOT_FOUND ||
        (!old->journal_archived && (GetFileAttributesW(archived) != INVALID_FILE_ATTRIBUTES ||
                                  GetLastError() != ERROR_FILE_NOT_FOUND))) goto done;
    /* Explicit recovery has already reconciled the retained attempt and may
     * have found the journal archived. Never append or rename that step twice. */
    if ((!old->completion_started && !bw_publication_step(old->journal, "complete-files\n")) ||
        !completion_reopen(&old->journal, old->journal_archived ? archived : journal,
                           &p, GENERIC_READ | GENERIC_WRITE | DELETE) ||
        !completion_reopen(&old->record, old->space.marker, &p, GENERIC_READ | GENERIC_WRITE | DELETE) ||
        !bw_guard_record(old->record, &p, old->intent, old->length) ||
        (!old->journal_archived && !bw_publication_rename(old->journal, archived)) ||
        !FlushFileBuffers(old->journal) ||
        !bw_publication_rename(old->record, receipt) || !FlushFileBuffers(old->record) ||
        !completion_reopen(&old->journal, archived, &p, GENERIC_READ) ||
        !completion_reopen(&old->record, receipt, &p, GENERIC_READ) ||
        !bw_guard_record(old->record, &p, old->intent, old->length)) goto done;
    old->publishing = 4;
    result = BRANESPACE_GUARD_OK;
done:
    if (paths) HeapFree(GetProcessHeap(), 0, paths);
    bw_free_principals(&p);
    return result;
}

/* Reading these facts grants no removal authority. The removal coordinator must
 * retain all-owner settlement before calling the destructive image transition. */
int branespace_windows_removal_facts(BranespaceWindowsUpdateGuard *g,
    struct branespace_windows_removal_facts *facts) {
    struct bw_principals p = {0}; char id[37];
    int valid = g && facts && !g->publishing &&
        ((g->mode == BRANESPACE_GUARD_RESERVE && g->claimed) || g->mode == BRANESPACE_GUARD_RESUME) &&
        g->length < sizeof(facts->intent) && bw_publication_identity(g->intent, g->length, id) &&
        bw_principals(&p) && bw_guard_record(g->record, &p, g->intent, g->length);
    if (valid) {
        memset(facts, 0, sizeof(*facts));
        valid = SUCCEEDED(StringCchCopyW(facts->application, 32768, g->space.application));
        memcpy(facts->intent, g->intent, g->length);
        facts->intent_size = g->length; facts->root = g->root;
    }
    bw_free_principals(&p);
    return valid;
}

int branespace_windows_removal_images(BranespaceWindowsUpdateGuard *g) {
    struct bw_principals p = {0};
    int result = BRANESPACE_GUARD_INVALID;
    if (!g || g->publishing ||
        !((g->mode == BRANESPACE_GUARD_RESERVE && g->claimed) || g->mode == BRANESPACE_GUARD_RESUME)) return result;
    g->publishing = 5; /* One attempt; partial deletion retains the pending hold. */
    result = BRANESPACE_GUARD_REVIEW;
    if (!bw_principals(&p) || !bw_guard_record(g->record, &p, g->intent, g->length)) goto done;
    for (unsigned i = 0; i < 2; ++i) {
        HANDLE image = g->images[i];
        if (!image || image == INVALID_HANDLE_VALUE) {
            if (g->mode != BRANESPACE_GUARD_RESUME) goto done;
            continue;
        }
        BY_HANDLE_FILE_INFORMATION fact;
        FILE_BASIC_INFO basic;
        FILE_DISPOSITION_INFO disposition = {TRUE};
        if (!bw_facts(image, 0) || bw_access_profile(image, &p, 2, 0) != 2 ||
            !GetFileInformationByHandle(image, &fact) || !bw_same_object(&fact, &g->entries[i]) ||
            !GetFileInformationByHandleEx(image, FileBasicInfo, &basic, sizeof(basic))) goto done;
        if (basic.FileAttributes & FILE_ATTRIBUTE_READONLY) {
            basic.FileAttributes &= ~(DWORD)FILE_ATTRIBUTE_READONLY;
            if (!basic.FileAttributes) basic.FileAttributes = FILE_ATTRIBUTE_NORMAL;
            if (!SetFileInformationByHandle(image, FileBasicInfo, &basic, sizeof(basic))) goto done;
        }
        if (!SetFileInformationByHandle(image, FileDispositionInfo, &disposition, sizeof(disposition))) goto done;
        g->images[i] = INVALID_HANDLE_VALUE;
        if (!CloseHandle(image)) goto done;
    }
    g->publishing = 6;
    result = BRANESPACE_GUARD_OK;
done:
    bw_free_principals(&p);
    return result;
}

const wchar_t *branespace_windows_removal_application(BranespaceWindowsUpdateGuard *g) {
    struct bw_principals p = {0};
    int valid = g && g->publishing == 6 &&
        GetFileAttributesW(g->space.application) == INVALID_FILE_ATTRIBUTES && GetLastError() == ERROR_FILE_NOT_FOUND &&
        bw_principals(&p) && bw_guard_record(g->record, &p, g->intent, g->length);
    bw_free_principals(&p);
    return valid ? g->space.application : NULL;
}

int branespace_windows_removal_complete(BranespaceWindowsUpdateGuard *g) {
    struct bw_principals p = {0}; char id[37];
    wchar_t *receipt = NULL;
    int result = BRANESPACE_GUARD_INVALID;
    if (!g || g->publishing != 6 || !bw_publication_identity(g->intent, g->length, id)) return result;
    g->publishing = 7;
    result = BRANESPACE_GUARD_REVIEW;
    receipt = HeapAlloc(GetProcessHeap(), 0, PATH_CAPACITY*sizeof(wchar_t));
    if (!receipt || !bw_principals(&p) ||
        GetFileAttributesW(g->space.application) != INVALID_FILE_ATTRIBUTES || GetLastError() != ERROR_FILE_NOT_FOUND ||
        !bw_guard_record(g->record, &p, g->intent, g->length) ||
        !bw_publication_path(g->space.application, id, L"removed", receipt)) goto done;
    if (GetFileAttributesW(receipt) != INVALID_FILE_ATTRIBUTES || GetLastError() != ERROR_FILE_NOT_FOUND ||
        !completion_reopen(&g->record, g->space.marker, &p, GENERIC_READ | GENERIC_WRITE | DELETE) ||
        !bw_guard_record(g->record, &p, g->intent, g->length) || !bw_publication_rename(g->record, receipt) ||
        !FlushFileBuffers(g->record) || !completion_reopen(&g->record, receipt, &p, GENERIC_READ) ||
        !bw_guard_record(g->record, &p, g->intent, g->length)) goto done;
    g->publishing = 8;
    result = BRANESPACE_GUARD_OK;
done:
    if (receipt) HeapFree(GetProcessHeap(), 0, receipt);
    bw_free_principals(&p);
    return result;
}
#endif
