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

struct branespace_windows_update_guard {
    struct bw_namespace space;
    HANDLE images[2], record;
    BYTE intent[4096];
    DWORD length;
    LONG claimable;
};

static int guard_close_handles(BranespaceWindowsUpdateGuard *guard) {
    int result = 1;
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

static HANDLE guard_open(const wchar_t *path, DWORD access, DWORD sharing,
                         DWORD disposition, SECURITY_ATTRIBUTES *security) {
    wchar_t native[PATH_CAPACITY];
    if (FAILED(StringCchCopyW(native, PATH_CAPACITY, L"\\\\?\\")) ||
        FAILED(StringCchCatW(native, PATH_CAPACITY, path))) return INVALID_HANDLE_VALUE;
    return CreateFileW(native, access, sharing, security, disposition,
                      FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_WRITE_THROUGH, NULL);
}

static int guard_record(HANDLE handle, const struct bw_principals *identities,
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
        guard->images[index] = guard_open(path, GENERIC_READ | GENERIC_WRITE | DELETE,
            FILE_SHARE_READ | FILE_SHARE_DELETE, OPEN_EXISTING, NULL);
        if (guard->images[index] == INVALID_HANDLE_VALUE) {
            DWORD error = GetLastError();
            if (error == ERROR_SHARING_VIOLATION || error == ERROR_LOCK_VIOLATION) result = BRANESPACE_GUARD_BUSY;
            else if (resume && error == ERROR_FILE_NOT_FOUND) continue;
            goto done;
        }
        if (!bw_facts(guard->images[index], 0) || bw_access_profile(guard->images[index], identities, 2, 0) != 2) goto done;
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
    if (!bw_principals(&identities)) goto done;
    result = BRANESPACE_GUARD_REVIEW;
    if (!guard_record(guard->record, &identities, guard->intent, guard->length) ||
        guard->space.app == INVALID_HANDLE_VALUE ||
        bw_access_profile(guard->space.app, &identities, 2, 1) != 2) goto done;
    result = guard_images(guard, &identities, guard->space.app, 0);
    if (result != BRANESPACE_GUARD_OK) goto done;
    result = BRANESPACE_GUARD_REVIEW;
    if (!guard_record(guard->record, &identities, guard->intent, guard->length) ||
        !FlushFileBuffers(guard->record) || !CloseHandle(guard->space.app)) goto done;
    guard->space.app = INVALID_HANDLE_VALUE;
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
        guard->record = guard_open(guard->space.marker, GENERIC_READ | GENERIC_WRITE,
                                  FILE_SHARE_READ, OPEN_EXISTING, NULL);
        if (guard->record == INVALID_HANDLE_VALUE) {
            DWORD error = GetLastError();
            result = error == ERROR_SHARING_VIOLATION || error == ERROR_LOCK_VIOLATION
                ? BRANESPACE_GUARD_BUSY : BRANESPACE_GUARD_REVIEW;
            goto done;
        }
        if (!guard_record(guard->record, &identities, captured, length)) {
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
        guard->record = guard_open(guard->space.marker, GENERIC_READ | GENERIC_WRITE,
                                  FILE_SHARE_READ, CREATE_NEW, &security);
        if (guard->record == INVALID_HANDLE_VALUE) goto done;
        /* Every failure after creation retains the hold, including empty or
         * partial writes. No delete-on-close or implicit retry is permitted. */
        DWORD written = 0;
        if (!WriteFile(guard->record, captured, length, &written, NULL) || written != length) goto done;
    }
    phase = 6;
    if (!guard_record(guard->record, &identities, captured, length) ||
        !FlushFileBuffers(guard->record)) goto done;
    if (reserve) {
        memcpy(guard->intent, captured, length);
        guard->length = length;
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
#endif
