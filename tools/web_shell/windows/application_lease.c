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

#ifdef BRANESPACE_LEASE_TEST_TRACE
#include <stdio.h>
#define REJECT() do { fprintf(stderr, "lease_probe_failure_line=%d\n", __LINE__); goto done; } while (0)
#else
#define REJECT() do { goto done; } while (0)
#endif

#define PATH_CAPACITY 32768
#define MAX_COMPONENTS 256
#define FILE_READ_PROFILE 0x120089UL
#define FILE_EXECUTE_PROFILE 0x1200A9UL
#define FILE_FULL_PROFILE 0x1F01FFUL

struct principals { PSID user, administrators, system, users, servicing; void *token_user; };

static void free_principals(struct principals *p) {
    if (p->administrators) LocalFree(p->administrators);
    if (p->system) LocalFree(p->system);
    if (p->users) LocalFree(p->users);
    if (p->servicing) LocalFree(p->servicing);
    if (p->token_user) HeapFree(GetProcessHeap(), 0, p->token_user);
}

static int principals(struct principals *p) {
    HANDLE token = NULL;
    DWORD size = 0;
    int result = 0;
    if (OpenThreadToken(GetCurrentThread(), TOKEN_QUERY, TRUE, &token)) {
        CloseHandle(token);
        return 0; /* No impersonated entry. */
    }
    if (GetLastError() != ERROR_NO_TOKEN ||
        !OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, &token)) return 0;
    if (GetTokenInformation(token, TokenUser, NULL, 0, &size) ||
        GetLastError() != ERROR_INSUFFICIENT_BUFFER || size < sizeof(TOKEN_USER) || size > 65536) REJECT();
    p->token_user = HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, size);
    if (!p->token_user || !GetTokenInformation(token, TokenUser, p->token_user, size, &size)) REJECT();
    p->user = ((TOKEN_USER *)p->token_user)->User.Sid;
    if (!IsValidSid(p->user) ||
        !ConvertStringSidToSidW(L"S-1-5-32-544", &p->administrators) ||
        !ConvertStringSidToSidW(L"S-1-5-18", &p->system) ||
        !ConvertStringSidToSidW(L"S-1-5-32-545", &p->users) ||
        !ConvertStringSidToSidW(L"S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464", &p->servicing)) REJECT();
    result = !EqualSid(p->user, p->administrators);
done:
    CloseHandle(token);
    return result;
}

static int trusted(PSID sid, const struct principals *p, int ancestor) {
    return EqualSid(sid, p->administrators) || EqualSid(sid, p->system) ||
           (ancestor && EqualSid(sid, p->servicing));
}

/* Match the separate private/shared application reader policies. OS ancestors
 * may permit creating siblings, never replacing existing protected components. */
static int access_profile(HANDLE handle, const struct principals *p, int profile, int directory) {
    PSECURITY_DESCRIPTOR descriptor = NULL;
    PSID owner = NULL;
    PACL acl = NULL;
    SECURITY_DESCRIPTOR_CONTROL control = 0;
    DWORD revision = 0;
    unsigned seen = 0;
    DWORD private_mask = 0;
    int result = 0;
    if (GetSecurityInfo(handle, SE_FILE_OBJECT, OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION,
                        &owner, NULL, &acl, NULL, &descriptor) != ERROR_SUCCESS) REJECT();
    if (!descriptor || !IsValidSecurityDescriptor(descriptor) || !owner || !IsValidSid(owner) ||
        !acl || !IsValidAcl(acl) || acl->AclRevision != ACL_REVISION ||
        !acl->AceCount || acl->AceCount > 64 ||
        !GetSecurityDescriptorControl(descriptor, &control, &revision) ||
        !(control & SE_DACL_PRESENT)) REJECT();
    if (profile == 0) {
        if (!(control & SE_DACL_PROTECTED)) REJECT();
        profile = trusted(owner, p, 0) ? 2 : 1;
    }
    if (profile == 3) {
        if (!trusted(owner, p, 1)) REJECT();
    } else if (!(control & SE_DACL_PROTECTED) ||
               (profile == 1 ? !EqualSid(owner, p->user) || acl->AceCount != 2
                             : !trusted(owner, p, 0) || acl->AceCount != 3)) REJECT();
    for (DWORD index = 0; index < acl->AceCount; ++index) {
        void *raw = NULL;
        if (!GetAce(acl, index, &raw) || !raw) REJECT();
        ACCESS_ALLOWED_ACE *ace = raw;
        if (ace->Header.AceSize < offsetof(ACCESS_ALLOWED_ACE, SidStart) + 8 ||
            (ace->Header.AceType != ACCESS_ALLOWED_ACE_TYPE && ace->Header.AceType != ACCESS_DENIED_ACE_TYPE) ||
            (ace->Header.AceFlags & ~0x1f)) REJECT();
        PSID sid = &ace->SidStart;
        if (!IsValidSid(sid) || GetLengthSid(sid) + offsetof(ACCESS_ALLOWED_ACE, SidStart) != ace->Header.AceSize) REJECT();
        if (profile == 3) {
            if (ace->Header.AceType == ACCESS_DENIED_ACE_TYPE || ace->Header.AceFlags & INHERIT_ONLY_ACE ||
                trusted(sid, p, 1)) continue;
            if (ace->Mask & ~(FILE_EXECUTE_PROFILE | 0x6UL | GENERIC_READ | GENERIC_EXECUTE)) REJECT();
            continue;
        }
        if (ace->Header.AceType != ACCESS_ALLOWED_ACE_TYPE || ace->Header.AceFlags) REJECT();
        unsigned bit = 0;
        if (profile == 1) {
            bit = EqualSid(sid, p->user) ? 1U : EqualSid(sid, p->administrators) ? 2U : 0U;
            if (!index) private_mask = ace->Mask;
            if (ace->Mask != private_mask ||
                (private_mask != FILE_FULL_PROFILE && private_mask != FILE_READ_PROFILE &&
                 private_mask != FILE_EXECUTE_PROFILE)) REJECT();
        } else {
            if (EqualSid(sid, p->administrators)) bit = 1;
            else if (EqualSid(sid, p->system)) bit = 2;
            else if (EqualSid(sid, p->users)) bit = 4;
            if (bit == 4) {
                if (ace->Mask != FILE_EXECUTE_PROFILE && (directory || ace->Mask != FILE_READ_PROFILE)) REJECT();
            } else if (ace->Mask != FILE_FULL_PROFILE) REJECT();
        }
        if (!bit || seen & bit) REJECT();
        seen |= bit;
    }
    if (profile != 3 && seen != (profile == 1 ? 3U : 7U)) REJECT();
    result = profile;
done:
    if (descriptor) LocalFree(descriptor);
    return result;
}

static int facts(HANDLE handle, int directory) {
    BY_HANDLE_FILE_INFORMATION value = {0};
    /* FILE_STREAM_INFO has variable length; request enough to detect any second
     * stream. Overflow is rejection, never evidence of an unnamed-only file. */
    union { FILE_STREAM_INFO aligned; BYTE bytes[4096]; } streams;
    if (GetFileType(handle) != FILE_TYPE_DISK || !GetFileInformationByHandle(handle, &value) ||
        !!(value.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) != !!directory ||
        value.dwFileAttributes & (FILE_ATTRIBUTE_REPARSE_POINT | FILE_ATTRIBUTE_DEVICE) ||
        (!directory && value.nNumberOfLinks != 1)) return 0;
    if (!GetFileInformationByHandleEx(handle, FileStreamInfo, &streams, sizeof(streams)))
        return directory && GetLastError() == ERROR_HANDLE_EOF;
    FILE_STREAM_INFO *stream = &streams.aligned;
    return !directory && !stream->NextEntryOffset && stream->StreamNameLength == 14 &&
        !memcmp(stream->StreamName, L"::$DATA", 14) &&
        (ULONGLONG)stream->StreamSize.QuadPart == (((ULONGLONG)value.nFileSizeHigh << 32) | value.nFileSizeLow);
}

static HANDLE open_path(const wchar_t *path, int directory) {
    wchar_t native[PATH_CAPACITY];
    size_t length = wcslen(path);
    if (length + 4 >= PATH_CAPACITY) return INVALID_HANDLE_VALUE;
    if (FAILED(StringCchCopyW(native, PATH_CAPACITY, L"\\\\?\\")) ||
        FAILED(StringCchCatW(native, PATH_CAPACITY, path))) return INVALID_HANDLE_VALUE;
    HANDLE handle = CreateFileW(native, directory ? READ_CONTROL | FILE_READ_ATTRIBUTES : GENERIC_READ,
        FILE_SHARE_READ | (directory ? FILE_SHARE_WRITE : 0), NULL, OPEN_EXISTING,
        FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_BACKUP_SEMANTICS, NULL);
    if (handle != INVALID_HANDLE_VALUE && !facts(handle, directory)) {
        CloseHandle(handle);
        handle = INVALID_HANDLE_VALUE;
        SetLastError(ERROR_INVALID_DATA);
    }
    return handle;
}

static int local_ntfs(HANDLE root, const wchar_t *drive) {
    wchar_t filesystem[32];
    DWORD flags = 0;
    return GetDriveTypeW(drive) == DRIVE_FIXED &&
        GetVolumeInformationByHandleW(root, NULL, 0, NULL, NULL, &flags, filesystem, 32) &&
        !_wcsicmp(filesystem, L"NTFS") && (flags & FILE_PERSISTENT_ACLS);
}

static int normal_path(const wchar_t *input, wchar_t *output) {
    if (!input) return 0;
    if (!wcsncmp(input, L"\\\\?\\", 4)) input += 4;
    size_t length = wcslen(input);
    if (length < 4 || length + 128 >= PATH_CAPACITY || input[1] != L':' || input[2] != L'\\' ||
        !((input[0] >= L'A' && input[0] <= L'Z') || (input[0] >= L'a' && input[0] <= L'z'))) return 0;
    const wchar_t *part = input + 3;
    for (const wchar_t *next = part; ; ++next) {
        wchar_t ch = *next;
        if (!ch || ch == L'\\') {
            if (next == part || next[-1] == L'.' || next[-1] == L' ' || next - part > 255) return 0;
            if (!ch) break;
            part = next + 1;
        } else if (ch < 32 || wcschr(L"/:*?\"<>|", ch)) return 0;
    }
    return SUCCEEDED(StringCchCopyW(output, PATH_CAPACITY, input));
}

static int pending(const wchar_t *marker) {
    DWORD attributes = GetFileAttributesW(marker);
    if (attributes != INVALID_FILE_ATTRIBUTES) return BRANESPACE_LEASE_PENDING;
    return GetLastError() == ERROR_FILE_NOT_FOUND ? BRANESPACE_LEASE_OK : BRANESPACE_LEASE_INVALID;
}

int branespace_windows_application_lease(const wchar_t *application, HANDLE *lease) {
    wchar_t path[PATH_CAPACITY], module[PATH_CAPACITY], marker[PATH_CAPACITY];
    HANDLE ancestors[MAX_COMPONENTS] = {0};
    struct principals identities = {0};
    size_t count = 0, root_count = 0;
    int result = BRANESPACE_LEASE_INVALID, profile = 0;
    HANDLE image = INVALID_HANDLE_VALUE;
    if (!lease) return result;
    *lease = INVALID_HANDLE_VALUE;
    if (!normal_path(application, path) || !principals(&identities)) REJECT();
    size_t length = wcslen(path);
    DWORD module_size = GetModuleFileNameW(NULL, module, PATH_CAPACITY);
    if (!module_size || module_size >= PATH_CAPACITY) REJECT();
    if (!normal_path(module, marker)) REJECT();
    image = open_path(marker, 0);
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
        HANDLE handle = open_path(path, 1);
        path[index] = saved;
        if (handle == INVALID_HANDLE_VALUE) REJECT();
        ancestors[count++] = handle;
        if (index == 3) {
            wchar_t drive[] = {path[0], L':', L'\\', L'\0'};
            if (!local_ntfs(handle, drive)) REJECT();
        }
    }
    root_count = count;
    /* A DOS short alias must resolve to the same pending name as the installer.
     * Only the retained, non-reparse root supplies its canonical spelling. */
    DWORD canonical_size = GetFinalPathNameByHandleW(ancestors[count - 1], marker, PATH_CAPACITY,
                                                   FILE_NAME_NORMALIZED | VOLUME_NAME_DOS);
    if (!canonical_size || canonical_size >= PATH_CAPACITY || !normal_path(marker, path)) REJECT();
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
    profile = access_profile(ancestors[count - 1], &identities, 0, 1);
    if (!profile) REJECT();
    if (profile == 2)
        for (size_t index = 0; index + 1 < count; ++index)
            if (!access_profile(ancestors[index], &identities, 3, 1)) REJECT();
    result = pending(marker);
    if (result != BRANESPACE_LEASE_OK) REJECT();
    result = BRANESPACE_LEASE_INVALID;
    if (FAILED(StringCchCatW(path, PATH_CAPACITY, L"\\bin"))) REJECT();
    ancestors[count] = open_path(path, 1);
    if (ancestors[count] == INVALID_HANDLE_VALUE) REJECT();
    ++count;
    if (!access_profile(ancestors[count - 1], &identities, profile, 1)) REJECT();
    if (!access_profile(image, &identities, profile, 0)) REJECT();
    /* The retained read handle excludes write/delete through descendants; the
     * OS loader independently rejects an installer write gate on a mapped image. */
    result = pending(marker);
    if (result != BRANESPACE_LEASE_OK) REJECT();
    if (access_profile(ancestors[root_count - 1], &identities, profile, 1) != profile) {
        result = BRANESPACE_LEASE_INVALID;
        REJECT();
    }
    *lease = image;
    image = INVALID_HANDLE_VALUE;
done:
    if (image != INVALID_HANDLE_VALUE) CloseHandle(image);
    while (count) CloseHandle(ancestors[--count]);
    free_principals(&identities);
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
    HANDLE ancestors[MAX_COMPONENTS];
    size_t count;
    HANDLE images[2], record;
    wchar_t application[PATH_CAPACITY], marker[PATH_CAPACITY];
};

static int guard_close_handles(BranespaceWindowsUpdateGuard *guard) {
    int result = 1;
    if (guard->record && guard->record != INVALID_HANDLE_VALUE && !CloseHandle(guard->record)) result = 0;
    guard->record = NULL;
    for (size_t i = 0; i < 2; ++i) {
        if (guard->images[i] && guard->images[i] != INVALID_HANDLE_VALUE && !CloseHandle(guard->images[i])) result = 0;
        guard->images[i] = NULL;
    }
    while (guard->count)
        if (!CloseHandle(guard->ancestors[--guard->count])) result = 0;
    return result;
}

int branespace_windows_update_guard_close(BranespaceWindowsUpdateGuard *guard) {
    if (!guard) return BRANESPACE_GUARD_INVALID;
    int result = guard_close_handles(guard);
    HeapFree(GetProcessHeap(), 0, guard);
    return result ? BRANESPACE_GUARD_OK : BRANESPACE_GUARD_REVIEW;
}

static int guard_canonical(HANDLE handle, wchar_t *path) {
    wchar_t native[PATH_CAPACITY];
    DWORD size = GetFinalPathNameByHandleW(handle, native, PATH_CAPACITY,
                                          FILE_NAME_NORMALIZED | VOLUME_NAME_DOS);
    return size && size < PATH_CAPACITY && normal_path(native, path);
}

static HANDLE guard_open(const wchar_t *path, DWORD access, DWORD sharing,
                         DWORD disposition, SECURITY_ATTRIBUTES *security) {
    wchar_t native[PATH_CAPACITY];
    if (FAILED(StringCchCopyW(native, PATH_CAPACITY, L"\\\\?\\")) ||
        FAILED(StringCchCatW(native, PATH_CAPACITY, path))) return INVALID_HANDLE_VALUE;
    return CreateFileW(native, access, sharing, security, disposition,
                      FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_WRITE_THROUGH, NULL);
}

static int guard_record(HANDLE handle, const struct principals *identities,
                        const void *intent, DWORD length) {
    BY_HANDLE_FILE_INFORMATION info;
    LARGE_INTEGER zero = {0};
    BYTE bytes[4096];
    DWORD received = 0;
    return facts(handle, 0) && access_profile(handle, identities, 2, 0) == 2 &&
        GetFileInformationByHandle(handle, &info) && !info.nFileSizeHigh && info.nFileSizeLow == length &&
        SetFilePointerEx(handle, zero, NULL, FILE_BEGIN) &&
        ReadFile(handle, bytes, length, &received, NULL) && received == length &&
        !memcmp(bytes, intent, length);
}

/* Retain the trusted parent namespace. Application/bin directories are needed
 * only during validation; keeping them open would prevent the later move after
 * the individually gated entry images have been moved out. */
static int guard_parent(BranespaceWindowsUpdateGuard *guard, const wchar_t *application,
                         const struct principals *identities, HANDLE *app, int resume) {
    wchar_t path[PATH_CAPACITY], name[256];
    if (!normal_path(application, path)) return 0;
    wchar_t *tail = wcsrchr(path, L'\\');
    if (!tail || tail == path + 2 || FAILED(StringCchCopyW(name, 256, tail + 1))) return 0;
    *tail = L'\0';
    size_t length = wcslen(path);
    for (size_t index = 3; index <= length; ++index) {
        if (index != 3 && index != length && path[index] != L'\\') continue;
        if (guard->count >= MAX_COMPONENTS - 2) return 0;
        wchar_t saved = path[index];
        path[index] = L'\0';
        HANDLE handle = open_path(path, 1);
        path[index] = saved;
        if (handle == INVALID_HANDLE_VALUE) return 0;
        guard->ancestors[guard->count++] = handle;
        if (access_profile(handle, identities, 3, 1) != 3) return 0;
        if (index == 3) {
            wchar_t drive[] = {path[0], L':', L'\\', L'\0'};
            if (!local_ntfs(handle, drive)) return 0;
        }
    }
    if (!guard->count || !guard_canonical(guard->ancestors[guard->count - 1], path) ||
        FAILED(StringCchCopyW(guard->application, PATH_CAPACITY, path)) ||
        FAILED(StringCchCatW(guard->application, PATH_CAPACITY, L"\\")) ||
        FAILED(StringCchCatW(guard->application, PATH_CAPACITY, name))) return 0;
    *app = open_path(guard->application, 1);
    if (*app == INVALID_HANDLE_VALUE) {
        DWORD error = GetLastError();
        if (!resume || (error != ERROR_FILE_NOT_FOUND && error != ERROR_PATH_NOT_FOUND)) return 0;
    } else if (access_profile(*app, identities, 2, 1) != 2 ||
               !guard_canonical(*app, guard->application)) return 0;
    tail = wcsrchr(guard->application, L'\\');
    if (!tail || FAILED(StringCchCopyNW(guard->marker, PATH_CAPACITY, guard->application,
                                       (size_t)(tail - guard->application))) ||
        FAILED(StringCchCatW(guard->marker, PATH_CAPACITY, L"\\.")) ||
        FAILED(StringCchCatW(guard->marker, PATH_CAPACITY, tail + 1)) ||
        FAILED(StringCchCatW(guard->marker, PATH_CAPACITY, L".branespace-update-pending"))) return 0;
    return 1;
}

static int guard_images(BranespaceWindowsUpdateGuard *guard,
                         const struct principals *identities, HANDLE app, int resume) {
    if (app == INVALID_HANDLE_VALUE) return resume ? BRANESPACE_GUARD_OK : BRANESPACE_GUARD_INVALID;
    wchar_t path[PATH_CAPACITY];
    if (FAILED(StringCchCopyW(path, PATH_CAPACITY, guard->application)) ||
        FAILED(StringCchCatW(path, PATH_CAPACITY, L"\\bin"))) return BRANESPACE_GUARD_INVALID;
    HANDLE bin = open_path(path, 1);
    if (bin == INVALID_HANDLE_VALUE) {
        DWORD error = GetLastError();
        return resume && (error == ERROR_FILE_NOT_FOUND || error == ERROR_PATH_NOT_FOUND)
            ? BRANESPACE_GUARD_OK : BRANESPACE_GUARD_INVALID;
    }
    int result = BRANESPACE_GUARD_INVALID;
    if (access_profile(bin, identities, 2, 1) != 2) goto done;
    const wchar_t *names[] = {L"\\bin\\Branespace.exe", L"\\bin\\BranespaceService.exe"};
    for (size_t index = 0; index < 2; ++index) {
        if (FAILED(StringCchCopyW(path, PATH_CAPACITY, guard->application)) ||
            FAILED(StringCchCatW(path, PATH_CAPACITY, names[index]))) goto done;
        guard->images[index] = guard_open(path, GENERIC_READ | GENERIC_WRITE | DELETE,
            FILE_SHARE_READ | FILE_SHARE_DELETE, OPEN_EXISTING, NULL);
        if (guard->images[index] == INVALID_HANDLE_VALUE) {
            DWORD error = GetLastError();
            if (error == ERROR_SHARING_VIOLATION || error == ERROR_LOCK_VIOLATION) result = BRANESPACE_GUARD_BUSY;
            else if (resume && error == ERROR_FILE_NOT_FOUND) continue;
            goto done;
        }
        if (!facts(guard->images[index], 0) || access_profile(guard->images[index], identities, 2, 0) != 2) goto done;
    }
    result = BRANESPACE_GUARD_OK;
done:
    CloseHandle(bin);
    return result;
}

int branespace_windows_update_guard(const wchar_t *application,
    const void *intent, DWORD length, enum branespace_windows_guard_mode mode, BranespaceWindowsUpdateGuard **output) {
    struct principals identities = {0};
    PSECURITY_DESCRIPTOR descriptor = NULL;
    HANDLE app = INVALID_HANDLE_VALUE;
    BranespaceWindowsUpdateGuard *guard = NULL;
    BYTE captured[4096];
    int result = BRANESPACE_GUARD_INVALID, phase = 0;
    if (!output) return result;
    *output = NULL;
    if (!intent || !length || length > sizeof(captured) ||
        (mode != BRANESPACE_GUARD_BEGIN && mode != BRANESPACE_GUARD_RESUME &&
         mode != BRANESPACE_GUARD_INITIAL)) return result;
    int resume = mode == BRANESPACE_GUARD_RESUME;
    memcpy(captured, intent, length);
    guard = HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, sizeof(*guard));
    phase = 1;
    if (!guard || !principals(&identities)) goto done;
    phase = 2;
    if (!guard_parent(guard, application, &identities, &app, mode != BRANESPACE_GUARD_BEGIN) ||
        (mode == BRANESPACE_GUARD_INITIAL && app != INVALID_HANDLE_VALUE)) goto done;
    phase = 3;
    if (resume) {
        guard->record = guard_open(guard->marker, GENERIC_READ | GENERIC_WRITE,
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
    result = guard_images(guard, &identities, app, mode != BRANESPACE_GUARD_BEGIN);
    if (result != BRANESPACE_GUARD_OK) goto done;
    result = BRANESPACE_GUARD_REVIEW;
    phase = 5;
    if (!resume) {
        if (!ConvertStringSecurityDescriptorToSecurityDescriptorW(
            L"O:BAG:BAD:P(A;;FA;;;BA)(A;;FA;;;SY)(A;;FR;;;BU)",
            SDDL_REVISION_1, &descriptor, NULL)) goto done;
        SECURITY_ATTRIBUTES security = {sizeof(security), descriptor, FALSE};
        guard->record = guard_open(guard->marker, GENERIC_READ | GENERIC_WRITE,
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
    *output = guard;
    guard = NULL;
    result = BRANESPACE_GUARD_OK;
done:
#ifdef BRANESPACE_LEASE_TEST_TRACE
    if (result) fprintf(stderr, "guard_probe_phase=%d result=%d winerror=%lu\n", phase, result, GetLastError());
#else
    (void)phase;
#endif
    if (app != INVALID_HANDLE_VALUE) CloseHandle(app);
    if (descriptor) LocalFree(descriptor);
    free_principals(&identities);
    if (guard) branespace_windows_update_guard_close(guard);
    return result;
}
#endif
