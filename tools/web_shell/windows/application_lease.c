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
        GetLastError() != ERROR_INSUFFICIENT_BUFFER || size < sizeof(TOKEN_USER) || size > 65536) goto done;
    p->token_user = HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, size);
    if (!p->token_user || !GetTokenInformation(token, TokenUser, p->token_user, size, &size)) goto done;
    p->user = ((TOKEN_USER *)p->token_user)->User.Sid;
    if (!IsValidSid(p->user) ||
        !ConvertStringSidToSidW(L"S-1-5-32-544", &p->administrators) ||
        !ConvertStringSidToSidW(L"S-1-5-18", &p->system) ||
        !ConvertStringSidToSidW(L"S-1-5-32-545", &p->users) ||
        !ConvertStringSidToSidW(L"S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464", &p->servicing)) goto done;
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
                        &owner, NULL, &acl, NULL, &descriptor) != ERROR_SUCCESS) goto done;
    if (!descriptor || !IsValidSecurityDescriptor(descriptor) || !owner || !IsValidSid(owner) ||
        !acl || !IsValidAcl(acl) || acl->AclRevision != ACL_REVISION ||
        !acl->AceCount || acl->AceCount > 64 ||
        !GetSecurityDescriptorControl(descriptor, &control, &revision) ||
        !(control & SE_DACL_PRESENT)) goto done;
    if (profile == 0) {
        if (!(control & SE_DACL_PROTECTED)) goto done;
        profile = trusted(owner, p, 0) ? 2 : 1;
    }
    if (profile == 3) {
        if (!trusted(owner, p, 1)) goto done;
    } else if (!(control & SE_DACL_PROTECTED) ||
               (profile == 1 ? !EqualSid(owner, p->user) || acl->AceCount != 2
                             : !trusted(owner, p, 0) || acl->AceCount != 3)) goto done;
    for (DWORD index = 0; index < acl->AceCount; ++index) {
        void *raw = NULL;
        if (!GetAce(acl, index, &raw) || !raw) goto done;
        ACCESS_ALLOWED_ACE *ace = raw;
        if (ace->Header.AceSize < offsetof(ACCESS_ALLOWED_ACE, SidStart) + 8 ||
            (ace->Header.AceType != ACCESS_ALLOWED_ACE_TYPE && ace->Header.AceType != ACCESS_DENIED_ACE_TYPE) ||
            (ace->Header.AceFlags & ~0x1f)) goto done;
        PSID sid = &ace->SidStart;
        if (!IsValidSid(sid) || GetLengthSid(sid) + offsetof(ACCESS_ALLOWED_ACE, SidStart) != ace->Header.AceSize) goto done;
        if (profile == 3) {
            if (ace->Header.AceType == ACCESS_DENIED_ACE_TYPE || ace->Header.AceFlags & INHERIT_ONLY_ACE ||
                trusted(sid, p, 1)) continue;
            if (ace->Mask & ~(FILE_EXECUTE_PROFILE | 0x6UL | GENERIC_READ | GENERIC_EXECUTE)) goto done;
            continue;
        }
        if (ace->Header.AceType != ACCESS_ALLOWED_ACE_TYPE || ace->Header.AceFlags) goto done;
        unsigned bit = 0;
        if (profile == 1) {
            bit = EqualSid(sid, p->user) ? 1U : EqualSid(sid, p->administrators) ? 2U : 0U;
            if (!index) private_mask = ace->Mask;
            if (ace->Mask != private_mask ||
                (private_mask != FILE_FULL_PROFILE && private_mask != FILE_READ_PROFILE &&
                 private_mask != FILE_EXECUTE_PROFILE)) goto done;
        } else {
            if (EqualSid(sid, p->administrators)) bit = 1;
            else if (EqualSid(sid, p->system)) bit = 2;
            else if (EqualSid(sid, p->users)) bit = 4;
            if (bit == 4) {
                if (ace->Mask != FILE_EXECUTE_PROFILE && (directory || ace->Mask != FILE_READ_PROFILE)) goto done;
            } else if (ace->Mask != FILE_FULL_PROFILE) goto done;
        }
        if (!bit || seen & bit) goto done;
        seen |= bit;
    }
    if (profile != 3 && seen != (profile == 1 ? 3U : 7U)) goto done;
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
    wcscpy(native, L"\\\\?\\");
    wcscat(native, path);
    HANDLE handle = CreateFileW(native, directory ? READ_CONTROL | FILE_READ_ATTRIBUTES : GENERIC_READ,
        FILE_SHARE_READ | (directory ? FILE_SHARE_WRITE : 0), NULL, OPEN_EXISTING,
        FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_BACKUP_SEMANTICS, NULL);
    if (handle != INVALID_HANDLE_VALUE && !facts(handle, directory)) {
        CloseHandle(handle);
        handle = INVALID_HANDLE_VALUE;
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
    wcscpy(output, input);
    return 1;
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
    if (!normal_path(application, path) || !principals(&identities)) goto done;
    size_t length = wcslen(path);
    DWORD module_size = GetModuleFileNameW(NULL, module, PATH_CAPACITY);
    if (!module_size || module_size >= PATH_CAPACITY) goto done;
    if (!normal_path(module, marker)) goto done;
    image = open_path(marker, 0);
    if (image == INVALID_HANDLE_VALUE) goto done;
    module_size = GetFinalPathNameByHandleW(image, module, PATH_CAPACITY,
                                          FILE_NAME_NORMALIZED | VOLUME_NAME_DOS);
    if (!module_size || module_size >= PATH_CAPACITY) goto done;
    const wchar_t *mapped = !wcsncmp(module, L"\\\\?\\", 4) ? module + 4 : module;
    /* Retain each path component while inspecting the next, without admitting
     * reparse traversal or permitting an opened ancestor to be renamed. */
    for (size_t index = 3; index <= length; ++index) {
        if (index != 3 && index != length && path[index] != L'\\') continue;
        if (count >= MAX_COMPONENTS - 2) goto done;
        wchar_t saved = path[index];
        path[index] = L'\0';
        HANDLE handle = open_path(path, 1);
        path[index] = saved;
        if (handle == INVALID_HANDLE_VALUE) goto done;
        ancestors[count++] = handle;
        if (index == 3) {
            wchar_t drive[] = {path[0], L':', L'\\', L'\0'};
            if (!local_ntfs(handle, drive)) goto done;
        }
    }
    root_count = count;
    /* A DOS short alias must resolve to the same pending name as the installer.
     * Only the retained, non-reparse root supplies its canonical spelling. */
    DWORD canonical_size = GetFinalPathNameByHandleW(ancestors[count - 1], marker, PATH_CAPACITY,
                                                   FILE_NAME_NORMALIZED | VOLUME_NAME_DOS);
    if (!canonical_size || canonical_size >= PATH_CAPACITY || !normal_path(marker, path)) goto done;
    /* Compare native canonical names: both the parent and image may have been
     * launched through DOS short aliases, but still name the same objects. */
    length = wcslen(path);
    if (_wcsnicmp(mapped, path, length) ||
        (_wcsicmp(mapped + length, L"\\bin\\Branespace.exe") &&
         _wcsicmp(mapped + length, L"\\bin\\BranespaceService.exe"))) goto done;
    wchar_t *name = wcsrchr(path, L'\\');
    if (!name) goto done;
    size_t parent_length = (size_t)(name - path);
    wcscpy(marker, L"\\\\?\\");
    wcsncat(marker, path, parent_length);
    wcscat(marker, L"\\.");
    wcscat(marker, name + 1);
    wcscat(marker, L".branespace-update-pending");
    profile = access_profile(ancestors[count - 1], &identities, 0, 1);
    if (!profile) goto done;
    if (profile == 2)
        for (size_t index = 0; index + 1 < count; ++index)
            if (!access_profile(ancestors[index], &identities, 3, 1)) goto done;
    result = pending(marker);
    if (result != BRANESPACE_LEASE_OK) goto done;
    result = BRANESPACE_LEASE_INVALID;
    wcscat(path, L"\\bin");
    ancestors[count] = open_path(path, 1);
    if (ancestors[count] == INVALID_HANDLE_VALUE) goto done;
    ++count;
    if (!access_profile(ancestors[count - 1], &identities, profile, 1)) goto done;
    if (!access_profile(image, &identities, profile, 0)) goto done;
    /* The retained read handle excludes write/delete through descendants; the
     * OS loader independently rejects an installer write gate on a mapped image. */
    result = pending(marker);
    if (result != BRANESPACE_LEASE_OK) goto done;
    if (access_profile(ancestors[root_count - 1], &identities, profile, 1) != profile) {
        result = BRANESPACE_LEASE_INVALID;
        goto done;
    }
    *lease = image;
    image = INVALID_HANDLE_VALUE;
done:
    if (image != INVALID_HANDLE_VALUE) CloseHandle(image);
    while (count) CloseHandle(ancestors[--count]);
    free_principals(&identities);
    return result;
}
