/* Native NTFS path, identity and access checks; no application/private data IO. */
#ifndef UNICODE
#define UNICODE
#endif
#ifndef _UNICODE
#define _UNICODE
#endif
#define _WIN32_WINNT 0x0A00
#include "application_files.h"
#include <aclapi.h>
#include <sddl.h>
#include <wchar.h>
#include <string.h>
#include <strsafe.h>

void bw_free_principals(struct bw_principals *p) {
    if (p->administrators) LocalFree(p->administrators);
    if (p->system) LocalFree(p->system);
    if (p->users) LocalFree(p->users);
    if (p->servicing) LocalFree(p->servicing);
    if (p->token_user) HeapFree(GetProcessHeap(), 0, p->token_user);
}

int bw_principals(struct bw_principals *p) {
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

static int trusted(PSID sid, const struct bw_principals *p, int ancestor) {
    return EqualSid(sid, p->administrators) || EqualSid(sid, p->system) ||
           (ancestor && EqualSid(sid, p->servicing));
}

/* Match the separate private/shared application reader policies. OS ancestors
 * may permit creating siblings, never replacing existing protected components.
 * Profile 4 is explicit installer-only private staging (Administrators/SYSTEM).
 * Auto-detection and application readers never admit that staging profile. */
int bw_access_profile(HANDLE handle, const struct bw_principals *p, int profile, int directory) {
    if (profile < 0 || profile > 4) return 0;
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
                             : !trusted(owner, p, 0) || acl->AceCount != (profile == 4 ? 2 : 3))) REJECT();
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
            else if (profile != 4 && EqualSid(sid, p->users)) bit = 4;
            if (bit == 4) {
                if (ace->Mask != FILE_EXECUTE_PROFILE && (directory || ace->Mask != FILE_READ_PROFILE)) REJECT();
            } else if (ace->Mask != FILE_FULL_PROFILE) REJECT();
        }
        if (!bit || seen & bit) REJECT();
        seen |= bit;
    }
    if (profile != 3 && seen != (profile == 1 || profile == 4 ? 3U : 7U)) REJECT();
    result = profile;
done:
    if (descriptor) LocalFree(descriptor);
    return result;
}

int bw_facts(HANDLE handle, int directory) {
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

HANDLE bw_open_path(const wchar_t *path, int directory) {
    wchar_t native[PATH_CAPACITY];
    size_t length = wcslen(path);
    if (length + 4 >= PATH_CAPACITY) return INVALID_HANDLE_VALUE;
    if (FAILED(StringCchCopyW(native, PATH_CAPACITY, L"\\\\?\\")) ||
        FAILED(StringCchCatW(native, PATH_CAPACITY, path))) return INVALID_HANDLE_VALUE;
    /* Metadata-only opens do not participate in normal read/write/delete share
     * checks. LIST_DIRECTORY makes the no-SHARE_DELETE ancestor hold effective;
     * the existing read/execute application profile already includes this right. */
    HANDLE handle = CreateFileW(native,
        directory ? READ_CONTROL | FILE_READ_ATTRIBUTES | FILE_LIST_DIRECTORY : GENERIC_READ,
        FILE_SHARE_READ | (directory ? FILE_SHARE_WRITE : 0), NULL, OPEN_EXISTING,
        FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_BACKUP_SEMANTICS, NULL);
    if (handle != INVALID_HANDLE_VALUE && !bw_facts(handle, directory)) {
        CloseHandle(handle);
        handle = INVALID_HANDLE_VALUE;
        SetLastError(ERROR_INVALID_DATA);
    }
    return handle;
}

int bw_local_ntfs(HANDLE root, const wchar_t *drive) {
    wchar_t filesystem[32];
    DWORD flags = 0;
    return GetDriveTypeW(drive) == DRIVE_FIXED &&
        GetVolumeInformationByHandleW(root, NULL, 0, NULL, NULL, &flags, filesystem, 32) &&
        !_wcsicmp(filesystem, L"NTFS") && (flags & FILE_PERSISTENT_ACLS);
}

int bw_normal_path(const wchar_t *input, wchar_t *output) {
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

int bw_disjoint_applications(const wchar_t *first, const wchar_t *second) {
    if (!first || !second || !first[0] || !second[0]) return 0;
    size_t a = wcslen(first), b = wcslen(second), shorter = a < b ? a : b;
    return _wcsnicmp(first, second, shorter) ||
        (a != b && (a < b ? second[a] : first[b]) != L'\\');
}

int bw_canonical(HANDLE handle, wchar_t *path) {
    wchar_t native[PATH_CAPACITY];
    DWORD size = GetFinalPathNameByHandleW(handle, native, PATH_CAPACITY,
                                          FILE_NAME_NORMALIZED | VOLUME_NAME_DOS);
    return size && size < PATH_CAPACITY && bw_normal_path(native, path);
}

int bw_namespace_open(const wchar_t *application, const struct bw_principals *identities,
                      struct bw_namespace *space, int allow_absent) {
    space->app = INVALID_HANDLE_VALUE;
    wchar_t path[PATH_CAPACITY], name[256];
    if (!bw_normal_path(application, path)) return 0;
    wchar_t *tail = wcsrchr(path, L'\\');
    if (!tail || tail == path + 2 || FAILED(StringCchCopyW(name, 256, tail + 1))) return 0;
    *tail = L'\0';
    size_t length = wcslen(path);
    for (size_t index = 3; index <= length; ++index) {
        if (index != 3 && index != length && path[index] != L'\\') continue;
        if (space->count >= MAX_COMPONENTS - 2) return 0;
        wchar_t saved = path[index];
        path[index] = L'\0';
        HANDLE handle = bw_open_path(path, 1);
        path[index] = saved;
        if (handle == INVALID_HANDLE_VALUE) return 0;
        space->ancestors[space->count++] = handle;
        if (bw_access_profile(handle, identities, 3, 1) != 3) return 0;
        if (index == 3) {
            wchar_t drive[] = {path[0], L':', L'\\', L'\0'};
            if (!bw_local_ntfs(handle, drive)) return 0;
        }
    }
    if (!space->count || !bw_canonical(space->ancestors[space->count - 1], path) ||
        FAILED(StringCchCopyW(space->application, PATH_CAPACITY, path)) ||
        FAILED(StringCchCatW(space->application, PATH_CAPACITY, L"\\")) ||
        FAILED(StringCchCatW(space->application, PATH_CAPACITY, name))) return 0;
    space->app = bw_open_path(space->application, 1);
    if (space->app == INVALID_HANDLE_VALUE) {
        DWORD error = GetLastError();
        if (!allow_absent || (error != ERROR_FILE_NOT_FOUND && error != ERROR_PATH_NOT_FOUND)) return 0;
    } else if (bw_access_profile(space->app, identities, 2, 1) != 2 ||
               !bw_canonical(space->app, space->application)) return 0;
    tail = wcsrchr(space->application, L'\\');
    if (!tail || FAILED(StringCchCopyNW(space->marker, PATH_CAPACITY, space->application,
                                       (size_t)(tail - space->application))) ||
        FAILED(StringCchCatW(space->marker, PATH_CAPACITY, L"\\.")) ||
        FAILED(StringCchCatW(space->marker, PATH_CAPACITY, tail + 1)) ||
        FAILED(StringCchCatW(space->marker, PATH_CAPACITY, L".branespace-update-pending"))) return 0;
    return 1;
}

int bw_namespace_close(struct bw_namespace *space) {
    int result = 1;
    if (space->app && space->app != INVALID_HANDLE_VALUE && !CloseHandle(space->app)) result = 0;
    space->app = INVALID_HANDLE_VALUE;
    while (space->count)
        if (!CloseHandle(space->ancestors[--space->count])) result = 0;
    return result;
}
