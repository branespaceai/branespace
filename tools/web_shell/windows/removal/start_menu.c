/* Machine-wide Start Menu shortcut custody for Program Files\Branespace.
 * Launches bin\Branespace.exe as the interactive user (asInvoker), preserves
 * existing pins when unchanged, and never overwrites or removes unrelated links.
 */
#ifndef UNICODE
#define UNICODE
#endif
#ifndef _UNICODE
#define _UNICODE
#endif
#define _WIN32_WINNT 0x0A00
#define COBJMACROS
#ifndef BRANESPACE_WINDOWS_INSTALLER
#error Start menu publication belongs only to the native installation owner.
#endif

#include "start_menu.h"
#include "application_files.h"
#include <aclapi.h>
#include <bcrypt.h>
#include <objbase.h>
#include <sddl.h>
#include <shlobj.h>
#include <shobjidl.h>
#include <stddef.h>
#include <stdio.h>
#include <string.h>
#include <strsafe.h>

#define SHORTCUT_NAME L"Branespace.lnk"

static int equal_path(const wchar_t *a, const wchar_t *b) {
    return a && b && CompareStringOrdinal(a, -1, b, -1, TRUE) == CSTR_EQUAL;
}

static int com_enter(int *uninit) {
    *uninit = 0;
    HRESULT hr = CoInitializeEx(NULL, COINIT_APARTMENTTHREADED | COINIT_DISABLE_OLE1DDE);
    if (hr == S_OK || hr == S_FALSE) {
        *uninit = 1;
        return 1;
    }
    return hr == RPC_E_CHANGED_MODE;
}

static void com_leave(int uninit) {
    if (uninit) CoUninitialize();
}

static int trusted_start_menu_sid(PSID sid, const struct bw_principals *p) {
    if (EqualSid(sid, p->administrators) || EqualSid(sid, p->system) || EqualSid(sid, p->servicing)) {
        return 1;
    }
    /* Windows Start Menu\Programs includes an inherited ACE for LA (RID 500). */
    SID_IDENTIFIER_AUTHORITY nt = SECURITY_NT_AUTHORITY;
    if (!IsValidSid(sid) || memcmp(GetSidIdentifierAuthority(sid), &nt, sizeof(nt)) != 0) return 0;
    PUCHAR count = GetSidSubAuthorityCount(sid);
    return count && *count == 5 &&
        *GetSidSubAuthority(sid, 0) == SECURITY_NT_NON_UNIQUE &&
        *GetSidSubAuthority(sid, 4) == DOMAIN_USER_RID_ADMIN;
}

/* Windows Client OOBE and Explorer stamp (A;OICIIO;DTSD;;;<AdminUserSID>) on
 * Common Start Menu, which inherits onto Start Menu\Programs as 0x00010040
 * (DELETE | FILE_DELETE_CHILD) for individual local/domain/Entra admin accounts,
 * never broad unprivileged groups such as Users, Everyone, or Authenticated Users. */
static int start_menu_account_delete_sid(PSID sid) {
    if (!IsValidSid(sid)) return 0;
    PUCHAR count = GetSidSubAuthorityCount(sid);
    if (!count || *count != 5) return 0;
    SID_IDENTIFIER_AUTHORITY nt = SECURITY_NT_AUTHORITY;
    if (memcmp(GetSidIdentifierAuthority(sid), &nt, sizeof(nt)) == 0 &&
        *GetSidSubAuthority(sid, 0) == SECURITY_NT_NON_UNIQUE) {
        DWORD rid = *GetSidSubAuthority(sid, 4);
        return rid == DOMAIN_USER_RID_ADMIN || rid == DOMAIN_GROUP_RID_ADMINS || rid >= 1000UL;
    }
    static const SID_IDENTIFIER_AUTHORITY aad = {{0, 0, 0, 0, 0, 12}};
    return memcmp(GetSidIdentifierAuthority(sid), &aad, sizeof(aad)) == 0 &&
        *GetSidSubAuthority(sid, 0) == 1UL;
}

static int start_menu_directory_acl(HANDLE handle, const struct bw_principals *p,
    int allow_programdata_child_create, int allow_account_delete) {
    PSECURITY_DESCRIPTOR descriptor = NULL;
    PSID owner = NULL;
    PACL acl = NULL;
    SECURITY_DESCRIPTOR_CONTROL control = 0;
    DWORD revision = 0;
    int ok = 0;
    if (GetSecurityInfo(handle, SE_FILE_OBJECT, OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION,
                        &owner, NULL, &acl, NULL, &descriptor) != ERROR_SUCCESS) goto done;
    if (!descriptor || !IsValidSecurityDescriptor(descriptor) || !owner || !IsValidSid(owner) ||
        !trusted_start_menu_sid(owner, p) || !acl || !IsValidAcl(acl) ||
        acl->AclRevision != ACL_REVISION || !acl->AceCount || acl->AceCount > 64 ||
        !GetSecurityDescriptorControl(descriptor, &control, &revision) ||
        !(control & SE_DACL_PRESENT)) goto done;
    DWORD allowed_untrusted = FILE_EXECUTE_PROFILE | 0x6UL | GENERIC_READ | GENERIC_EXECUTE;
    /* C:\ProgramData's stock Windows DACL includes (A;CI;DCLCRPCR;;;BU) = 0x0116UL
     * so applications can create subdirectories, while Microsoft\... is D:PAI. */
    if (allow_programdata_child_create) allowed_untrusted |= 0x0116UL;
    for (DWORD i = 0; i < acl->AceCount; ++i) {
        void *raw = NULL;
        if (!GetAce(acl, i, &raw) || !raw) goto done;
        ACCESS_ALLOWED_ACE *ace = raw;
        if (ace->Header.AceSize < offsetof(ACCESS_ALLOWED_ACE, SidStart) + 8 ||
            (ace->Header.AceType != ACCESS_ALLOWED_ACE_TYPE && ace->Header.AceType != ACCESS_DENIED_ACE_TYPE) ||
            (ace->Header.AceFlags & ~0x1f)) goto done;
        PSID sid = &ace->SidStart;
        if (!IsValidSid(sid) || GetLengthSid(sid) + offsetof(ACCESS_ALLOWED_ACE, SidStart) != ace->Header.AceSize) goto done;
        if (ace->Header.AceType == ACCESS_DENIED_ACE_TYPE || (ace->Header.AceFlags & INHERIT_ONLY_ACE) ||
            trusted_start_menu_sid(sid, p)) continue;
        DWORD allowed_for_sid = allowed_untrusted;
        if (allow_account_delete && start_menu_account_delete_sid(sid)) {
            allowed_for_sid |= (DWORD)(DELETE | FILE_DELETE_CHILD);
        }
        if (ace->Mask & ~allowed_for_sid) goto done;
    }
    ok = 1;
done:
    if (descriptor) LocalFree(descriptor);
    return ok;
}

/* Verify every ancestor from the local NTFS root to programs_directory:
 * trusted owner, no reparse point, and no untrusted write on Programs. */
static int open_programs_directory(const wchar_t *programs_directory,
    const struct bw_principals *principals, wchar_t *canonical_out) {
    wchar_t path[PATH_CAPACITY];
    if (!bw_normal_path(programs_directory, path)) return 0;
    size_t length = wcslen(path);
    HANDLE last = INVALID_HANDLE_VALUE;
    unsigned depth = 0;
    for (size_t index = 3; index <= length; ++index) {
        if (index != 3 && index != length && path[index] != L'\\') continue;
        wchar_t saved = path[index];
        path[index] = L'\0';
        HANDLE current = bw_open_path(path, 1);
        path[index] = saved;
        if (current == INVALID_HANDLE_VALUE) {
            if (last != INVALID_HANDLE_VALUE) CloseHandle(last);
            return 0;
        }
        int allow_pd = (depth == 1 && index < length);
        int allow_sm_delete = (depth >= 4);
        int valid = start_menu_directory_acl(current, principals, allow_pd, allow_sm_delete);
        if (valid && index == 3) {
            wchar_t drive[] = {path[0], L':', L'\\', L'\0'};
            valid = bw_local_ntfs(current, drive);
        }
        if (last != INVALID_HANDLE_VALUE && !CloseHandle(last)) valid = 0;
        if (!valid) {
            CloseHandle(current);
            return 0;
        }
        last = current;
        ++depth;
    }
    int ok = last != INVALID_HANDLE_VALUE && bw_canonical(last, canonical_out);
    if (last != INVALID_HANDLE_VALUE && !CloseHandle(last)) ok = 0;
    return ok;
}

/* Resolve whether application is the standard machine-wide Program Files\Branespace
 * installation, and if so populate FOLDERID_CommonPrograms. Disposable custom
 * -ApplicationDirectory test paths do not mutate the host's global Start menu. */
static int machine_programs_for(const wchar_t *application, int *applies, wchar_t *programs_out) {
    *applies = 0;
    PWSTR raw_pf = NULL, raw_programs = NULL;
    HANDLE pf_handle = INVALID_HANDLE_VALUE;
    wchar_t canonical_app[PATH_CAPACITY], canonical_pf[PATH_CAPACITY], expected_app[PATH_CAPACITY];
    int ok = 0;
    if (!bw_normal_path(application, canonical_app)) return 0;
    if (FAILED(SHGetKnownFolderPath(&FOLDERID_ProgramFiles, KF_FLAG_DONT_VERIFY, NULL, &raw_pf)) ||
        !raw_pf) goto done;
    pf_handle = bw_open_path(raw_pf, 1);
    if (pf_handle == INVALID_HANDLE_VALUE || !bw_canonical(pf_handle, canonical_pf) ||
        FAILED(StringCchPrintfW(expected_app, PATH_CAPACITY, L"%s\\Branespace", canonical_pf))) goto done;
    if (!equal_path(canonical_app, expected_app)) {
        ok = 1;
        goto done;
    }
    if (FAILED(SHGetKnownFolderPath(&FOLDERID_CommonPrograms, KF_FLAG_DONT_VERIFY, NULL, &raw_programs)) ||
        !raw_programs || !bw_normal_path(raw_programs, programs_out)) goto done;
    *applies = 1;
    ok = 1;
done:
    if (pf_handle != INVALID_HANDLE_VALUE) CloseHandle(pf_handle);
    if (raw_programs) CoTaskMemFree(raw_programs);
    if (raw_pf) CoTaskMemFree(raw_pf);
    return ok;
}

/* Read link metadata without calling Resolve (never triggers link-tracking search).
 * Returns:
 *   0 = shortcut file does not exist (ERROR_FILE_NOT_FOUND)
 *   1 = regular trusted shortcut matching expected_exe, branded icon, normal user
 *   2 = regular trusted shortcut pointing to a DIFFERENT target (unrelated link)
 *  -1 = reparse point, directory, untrusted ACL, corrupt link, or I/O error
 */
static int inspect_shortcut(const wchar_t *link_path, const wchar_t *expected_app,
    const wchar_t *expected_exe, const struct bw_principals *principals, int require_profile_2) {
    wchar_t native[PATH_CAPACITY];
    if (FAILED(StringCchPrintfW(native, PATH_CAPACITY, L"\\\\?\\%s", link_path))) return -1;
    DWORD attrs = GetFileAttributesW(native);
    if (attrs == INVALID_FILE_ATTRIBUTES) {
        return GetLastError() == ERROR_FILE_NOT_FOUND ? 0 : -1;
    }
    HANDLE file = bw_open_path(link_path, 0);
    if (file == INVALID_HANDLE_VALUE) return -1;
    int acl_ok = require_profile_2
        ? (bw_access_profile(file, principals, 2, 0) == 2)
        : start_menu_directory_acl(file, principals, 0, 1);
    if (!CloseHandle(file) || !acl_ok) return -1;

    int uninit = 0, status = -1;
    IShellLinkW *link = NULL;
    IPersistFile *persist = NULL;
    IShellLinkDataList *datalist = NULL;
    wchar_t target[MAX_PATH] = {0}, workdir[MAX_PATH] = {0}, args[1024] = {0}, icon[MAX_PATH] = {0};
    int icon_index = -1;
    DWORD flags = 0;

    if (!com_enter(&uninit)) return -1;
    if (FAILED(CoCreateInstance(&CLSID_ShellLink, NULL, CLSCTX_INPROC_SERVER,
                                &IID_IShellLinkW, (void **)&link)) ||
        FAILED(IShellLinkW_QueryInterface(link, &IID_IPersistFile, (void **)&persist)) ||
        FAILED(IPersistFile_Load(persist, link_path, STGM_READ | STGM_SHARE_DENY_NONE)) ||
        IShellLinkW_GetPath(link, target, MAX_PATH, NULL, 0) != S_OK || !target[0]) goto done;

    if (!equal_path(target, expected_exe)) {
        status = 2;
        goto done;
    }
    if (FAILED(IShellLinkW_GetWorkingDirectory(link, workdir, MAX_PATH)) ||
        !equal_path(workdir, expected_app) ||
        FAILED(IShellLinkW_GetArguments(link, args, 1024)) || args[0] != L'\0' ||
        FAILED(IShellLinkW_GetIconLocation(link, icon, MAX_PATH, &icon_index)) ||
        !equal_path(icon, expected_exe) || icon_index != 0 ||
        FAILED(IShellLinkW_QueryInterface(link, &IID_IShellLinkDataList, (void **)&datalist)) ||
        FAILED(IShellLinkDataList_GetFlags(datalist, &flags)) ||
        (flags & SLDF_RUNAS_USER) != 0) goto done;
    status = 1;
done:
    if (datalist) IShellLinkDataList_Release(datalist);
    if (persist) IPersistFile_Release(persist);
    if (link) IShellLinkW_Release(link);
    com_leave(uninit);
    return status;
}

static int seal_shortcut_acl(const wchar_t *path, const struct bw_principals *principals) {
    wchar_t native[PATH_CAPACITY];
    PSECURITY_DESCRIPTOR sd = NULL;
    PSID owner = NULL;
    PACL dacl = NULL;
    BOOL owner_defaulted = FALSE, dacl_present = FALSE, dacl_defaulted = FALSE;
    HANDLE handle = INVALID_HANDLE_VALUE;
    int ok = 0;
    if (FAILED(StringCchPrintfW(native, PATH_CAPACITY, L"\\\\?\\%s", path))) return 0;
    if (!ConvertStringSecurityDescriptorToSecurityDescriptorW(
            L"O:BAG:BAD:P(A;;FA;;;SY)(A;;FA;;;BA)(A;;FR;;;BU)", SDDL_REVISION_1, &sd, NULL) ||
        !GetSecurityDescriptorOwner(sd, &owner, &owner_defaulted) || !owner ||
        !GetSecurityDescriptorDacl(sd, &dacl_present, &dacl, &dacl_defaulted) || !dacl_present || !dacl) goto done;
    int is_system = EqualSid(principals->user, principals->system);
    DWORD access = READ_CONTROL | WRITE_DAC | FILE_WRITE_ATTRIBUTES | (is_system ? 0 : WRITE_OWNER);
    SECURITY_INFORMATION info = DACL_SECURITY_INFORMATION | PROTECTED_DACL_SECURITY_INFORMATION |
        (is_system ? 0 : OWNER_SECURITY_INFORMATION);
    handle = CreateFileW(native, access, 0, NULL, OPEN_EXISTING, FILE_FLAG_OPEN_REPARSE_POINT, NULL);
    if (handle == INVALID_HANDLE_VALUE || !bw_facts(handle, 0)) goto done;
    if (SetSecurityInfo(handle, SE_FILE_OBJECT, info, is_system ? NULL : owner, NULL, dacl, NULL) == ERROR_SUCCESS &&
        bw_access_profile(handle, principals, 2, 0) == 2) {
        ok = 1;
    }
done:
    if (handle != INVALID_HANDLE_VALUE && !CloseHandle(handle)) ok = 0;
    if (sd) LocalFree(sd);
    return ok;
}

static int write_new_shortcut(const wchar_t *programs_dir, const wchar_t *link_path,
    const wchar_t *canonical_app, const wchar_t *canonical_exe, const struct bw_principals *principals) {
    if (wcslen(canonical_app) >= MAX_PATH || wcslen(canonical_exe) >= MAX_PATH) return 0;
    BYTE random_bytes[8];
    if (BCryptGenRandom(NULL, random_bytes, sizeof(random_bytes), BCRYPT_USE_SYSTEM_PREFERRED_RNG) < 0) return 0;
    wchar_t temp_path[PATH_CAPACITY], native_temp[PATH_CAPACITY], native_link[PATH_CAPACITY];
    if (FAILED(StringCchPrintfW(temp_path, PATH_CAPACITY,
            L"%s\\.Branespace-%02x%02x%02x%02x%02x%02x%02x%02x.tmp", programs_dir,
            random_bytes[0], random_bytes[1], random_bytes[2], random_bytes[3],
            random_bytes[4], random_bytes[5], random_bytes[6], random_bytes[7])) ||
        FAILED(StringCchPrintfW(native_temp, PATH_CAPACITY, L"\\\\?\\%s", temp_path)) ||
        FAILED(StringCchPrintfW(native_link, PATH_CAPACITY, L"\\\\?\\%s", link_path))) return 0;

    int uninit = 0, saved = 0;
    IShellLinkW *link = NULL;
    IPersistFile *persist = NULL;
    IShellLinkDataList *datalist = NULL;
    DWORD flags = 0;

    if (!com_enter(&uninit)) return 0;
    if (SUCCEEDED(CoCreateInstance(&CLSID_ShellLink, NULL, CLSCTX_INPROC_SERVER,
                                   &IID_IShellLinkW, (void **)&link)) &&
        SUCCEEDED(IShellLinkW_SetPath(link, canonical_exe)) &&
        SUCCEEDED(IShellLinkW_SetArguments(link, L"")) &&
        SUCCEEDED(IShellLinkW_SetWorkingDirectory(link, canonical_app)) &&
        SUCCEEDED(IShellLinkW_SetIconLocation(link, canonical_exe, 0)) &&
        SUCCEEDED(IShellLinkW_SetShowCmd(link, SW_SHOWNORMAL)) &&
        SUCCEEDED(IShellLinkW_SetDescription(link, L"Branespace")) &&
        SUCCEEDED(IShellLinkW_QueryInterface(link, &IID_IShellLinkDataList, (void **)&datalist)) &&
        SUCCEEDED(IShellLinkDataList_GetFlags(datalist, &flags)) &&
        (!(flags & SLDF_RUNAS_USER) ||
         SUCCEEDED(IShellLinkDataList_SetFlags(datalist, flags & ~(DWORD)SLDF_RUNAS_USER))) &&
        SUCCEEDED(IShellLinkW_QueryInterface(link, &IID_IPersistFile, (void **)&persist)) &&
        GetFileAttributesW(native_temp) == INVALID_FILE_ATTRIBUTES &&
        GetLastError() == ERROR_FILE_NOT_FOUND &&
        SUCCEEDED(IPersistFile_Save(persist, temp_path, TRUE))) {
        saved = 1;
    }
    if (datalist) IShellLinkDataList_Release(datalist);
    if (persist) IPersistFile_Release(persist);
    if (link) IShellLinkW_Release(link);
    com_leave(uninit);

    if (!saved) {
        DeleteFileW(native_temp);
        return 0;
    }
    if (!seal_shortcut_acl(temp_path, principals) ||
        inspect_shortcut(temp_path, canonical_app, canonical_exe, principals, 1) != 1 ||
        !MoveFileExW(native_temp, native_link, MOVEFILE_WRITE_THROUGH)) {
        DeleteFileW(native_temp);
        return 0;
    }
    if (inspect_shortcut(link_path, canonical_app, canonical_exe, principals, 1) != 1) return 0;
    SHChangeNotify(SHCNE_CREATE, SHCNF_PATHW | SHCNF_FLUSHNOWAIT, link_path, NULL);
    SHChangeNotify(SHCNE_UPDATEDIR, SHCNF_PATHW | SHCNF_FLUSHNOWAIT, programs_dir, NULL);
    return 1;
}

int bw_start_menu_preflight_in(const wchar_t *programs_directory, const wchar_t *application) {
    struct bw_principals principals = {0};
    wchar_t canonical_programs[PATH_CAPACITY], canonical_app[PATH_CAPACITY];
    wchar_t expected_exe[PATH_CAPACITY], link_path[PATH_CAPACITY];
    int ok = 0;
    if (!bw_principals(&principals) ||
        !open_programs_directory(programs_directory, &principals, canonical_programs) ||
        !bw_normal_path(application, canonical_app) ||
        FAILED(StringCchPrintfW(expected_exe, PATH_CAPACITY, L"%s\\bin\\Branespace.exe", canonical_app)) ||
        FAILED(StringCchPrintfW(link_path, PATH_CAPACITY, L"%s\\%s", canonical_programs, SHORTCUT_NAME))) goto done;
    int state = inspect_shortcut(link_path, canonical_app, expected_exe, &principals, 0);
    if (state == 0 || state == 1) {
        ok = 1;
    } else {
        fputs("Start Menu already contains an unrelated or unverifiable Branespace shortcut; refusing to overwrite it.\n", stderr);
    }
done:
    bw_free_principals(&principals);
    return ok;
}

int bw_start_menu_publish_in(const wchar_t *programs_directory, const wchar_t *application) {
    struct bw_principals principals = {0};
    wchar_t canonical_programs[PATH_CAPACITY], canonical_app[PATH_CAPACITY];
    wchar_t exe_candidate[PATH_CAPACITY], canonical_exe[PATH_CAPACITY], link_path[PATH_CAPACITY];
    HANDLE exe_handle = INVALID_HANDLE_VALUE;
    int ok = 0;
    if (!bw_principals(&principals) ||
        !open_programs_directory(programs_directory, &principals, canonical_programs) ||
        !bw_normal_path(application, canonical_app) ||
        FAILED(StringCchPrintfW(exe_candidate, PATH_CAPACITY, L"%s\\bin\\Branespace.exe", canonical_app)) ||
        (exe_handle = bw_open_path(exe_candidate, 0)) == INVALID_HANDLE_VALUE ||
        bw_access_profile(exe_handle, &principals, 2, 0) != 2 ||
        !bw_canonical(exe_handle, canonical_exe) ||
        !equal_path(exe_candidate, canonical_exe) ||
        !CloseHandle(exe_handle)) goto done;
    exe_handle = INVALID_HANDLE_VALUE;
    if (FAILED(StringCchPrintfW(link_path, PATH_CAPACITY, L"%s\\%s", canonical_programs, SHORTCUT_NAME))) goto done;

    int state = inspect_shortcut(link_path, canonical_app, canonical_exe, &principals, 0);
    if (state == 1) {
        ok = 1; /* Existing valid shortcut preserved in place, keeping user Start pins. */
    } else if (state == 0) {
        ok = write_new_shortcut(canonical_programs, link_path, canonical_app, canonical_exe, &principals);
        if (!ok) fputs("Start Menu shortcut creation could not be verified.\n", stderr);
    } else {
        fputs("Start Menu already contains an unrelated or unverifiable Branespace shortcut; refusing to overwrite it.\n", stderr);
    }
done:
    if (exe_handle != INVALID_HANDLE_VALUE) CloseHandle(exe_handle);
    bw_free_principals(&principals);
    return ok;
}

int bw_start_menu_remove_in(const wchar_t *programs_directory, const wchar_t *application) {
    struct bw_principals principals = {0};
    wchar_t canonical_programs[PATH_CAPACITY], canonical_app[PATH_CAPACITY];
    wchar_t expected_exe[PATH_CAPACITY], link_path[PATH_CAPACITY], native_link[PATH_CAPACITY];
    int ok = 0;
    if (!bw_principals(&principals) ||
        !open_programs_directory(programs_directory, &principals, canonical_programs) ||
        !bw_normal_path(application, canonical_app) ||
        FAILED(StringCchPrintfW(expected_exe, PATH_CAPACITY, L"%s\\bin\\Branespace.exe", canonical_app)) ||
        FAILED(StringCchPrintfW(link_path, PATH_CAPACITY, L"%s\\%s", canonical_programs, SHORTCUT_NAME)) ||
        FAILED(StringCchPrintfW(native_link, PATH_CAPACITY, L"\\\\?\\%s", link_path))) goto done;

    DWORD attrs = GetFileAttributesW(native_link);
    if (attrs == INVALID_FILE_ATTRIBUTES) {
        ok = GetLastError() == ERROR_FILE_NOT_FOUND;
        goto done;
    }
    if (attrs & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT | FILE_ATTRIBUTE_DEVICE)) {
        ok = 1; /* Not owned by this installation; leave untouched. */
        goto done;
    }
    HANDLE file = bw_open_path(link_path, 0);
    if (file == INVALID_HANDLE_VALUE) {
        DWORD err = GetLastError();
        ok = (err == ERROR_FILE_NOT_FOUND || err == ERROR_INVALID_DATA);
        goto done;
    }
    int trusted_acl = start_menu_directory_acl(file, &principals, 0, 1);
    if (!CloseHandle(file)) goto done;
    if (!trusted_acl) {
        ok = 1; /* Untrusted owner/ACL: not created by this installation; leave untouched. */
        goto done;
    }
    int state = inspect_shortcut(link_path, canonical_app, expected_exe, &principals, 0);
    if (state == 0 || state == 2) {
        ok = 1; /* Absent or points to a different target: preserve unrelated link. */
        goto done;
    }
    if (state != 1) {
        /* Trusted regular file whose link properties do not match our exact shortcut: preserve. */
        ok = 1;
        goto done;
    }
    if ((attrs & FILE_ATTRIBUTE_READONLY) && !SetFileAttributesW(native_link, FILE_ATTRIBUTE_NORMAL)) goto done;
    if (!DeleteFileW(native_link) && GetLastError() != ERROR_FILE_NOT_FOUND) goto done;
    if (GetFileAttributesW(native_link) != INVALID_FILE_ATTRIBUTES || GetLastError() != ERROR_FILE_NOT_FOUND) goto done;
    SHChangeNotify(SHCNE_DELETE, SHCNF_PATHW | SHCNF_FLUSHNOWAIT, link_path, NULL);
    SHChangeNotify(SHCNE_UPDATEDIR, SHCNF_PATHW | SHCNF_FLUSHNOWAIT, canonical_programs, NULL);
    ok = 1;
done:
    bw_free_principals(&principals);
    return ok;
}

int bw_start_menu_preflight(const wchar_t *application) {
    int applies = 0;
    wchar_t programs[PATH_CAPACITY];
    if (!machine_programs_for(application, &applies, programs)) return 0;
    return !applies || bw_start_menu_preflight_in(programs, application);
}

int bw_start_menu_publish(const wchar_t *application) {
    int applies = 0;
    wchar_t programs[PATH_CAPACITY];
    if (!machine_programs_for(application, &applies, programs)) return 0;
    return !applies || bw_start_menu_publish_in(programs, application);
}

int bw_start_menu_remove(const wchar_t *application) {
    int applies = 0;
    wchar_t programs[PATH_CAPACITY];
    if (!machine_programs_for(application, &applies, programs)) return 0;
    return !applies || bw_start_menu_remove_in(programs, application);
}
