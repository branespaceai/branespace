/* Shared operational inventory. No instance data, account impersonation, task
 * execution or installation authority lives in these records. */
#ifndef UNICODE
#define UNICODE
#endif
#ifndef _UNICODE
#define _UNICODE
#endif
#define _WIN32_WINNT 0x0A00
#define NTDDI_VERSION 0x0A000002 /* FileRenameInfoEx: Windows 10 RS1 or later. */
#include "consumer_registry.h"
#include "application_files.h"
#include <aclapi.h>
#include <bcrypt.h>
#include <sddl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>
#include <strsafe.h>

struct bw_consumer_snapshot {
    struct bw_namespace space;
    struct bw_principals principals;
    HANDLE directory, lock, *records_held;
    struct bw_consumer *records;
    size_t count;
    wchar_t root[PATH_CAPACITY];
    char sha256[65];
    int locked, thaw_state;
};

#ifdef BRANESPACE_WINDOWS_INSTALLER
static int administrator(const struct bw_principals *p) {
    BOOL member = FALSE;
    return CheckTokenMembership(NULL, p->administrators, &member) && member;
}
#endif
static int file_exists(const wchar_t *path) {
    DWORD flags = GetFileAttributesW(path);
    if (flags != INVALID_FILE_ATTRIBUTES) return 1;
    return GetLastError() == ERROR_FILE_NOT_FOUND ? 0 : -1;
}
static int child_path(const BwConsumerSnapshot *s, const wchar_t *name, wchar_t path[PATH_CAPACITY]) {
    return SUCCEEDED(StringCchPrintfW(path, PATH_CAPACITY, L"%s\\%s", s->root, name));
}
static HANDLE open_file(const wchar_t *path, DWORD access, DWORD share, DWORD creation,
                        SECURITY_ATTRIBUTES *security) {
    wchar_t native[PATH_CAPACITY];
    if (FAILED(StringCchPrintfW(native, PATH_CAPACITY, L"\\\\?\\%s", path))) return INVALID_HANDLE_VALUE;
    return CreateFileW(native, access, share, security, creation,
        FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_WRITE_THROUGH, NULL);
}
/* Registry directories admit creation of files, not child deletion. Each record
 * is private to its actual owner and host administrators; no inherited ACEs. */
static int registry_acl(HANDLE handle, const struct bw_principals *p, PSID user) {
    PSECURITY_DESCRIPTOR sd = NULL;
    PSID owner = NULL;
    PACL acl = NULL;
    SECURITY_DESCRIPTOR_CONTROL control = 0;
    DWORD revision = 0;
    int result = 0;
    unsigned seen = 0;
    if (user && (EqualSid(user, p->administrators) || EqualSid(user, p->system) || EqualSid(user, p->users))) return 0;
    if (GetSecurityInfo(handle, SE_FILE_OBJECT, OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION,
                        &owner, NULL, &acl, NULL, &sd) != ERROR_SUCCESS) goto done;
    if (!sd || !IsValidSecurityDescriptor(sd) || !owner || !IsValidSid(owner) ||
        !acl || !IsValidAcl(acl) || acl->AclRevision != ACL_REVISION || acl->AceCount != 3 ||
        !GetSecurityDescriptorControl(sd, &control, &revision) ||
        !(control & SE_DACL_PRESENT) || !(control & SE_DACL_PROTECTED) ||
        (user ? !EqualSid(owner, user) : !EqualSid(owner, p->administrators) && !EqualSid(owner, p->system))) goto done;
    for (DWORD i = 0; i < acl->AceCount; ++i) {
        void *raw = NULL;
        if (!GetAce(acl, i, &raw) || !raw) goto done;
        ACCESS_ALLOWED_ACE *ace = raw;
        if (ace->Header.AceType != ACCESS_ALLOWED_ACE_TYPE || ace->Header.AceFlags ||
            ace->Header.AceSize < offsetof(ACCESS_ALLOWED_ACE, SidStart) + 8) goto done;
        PSID sid = &ace->SidStart;
        if (!IsValidSid(sid) || GetLengthSid(sid) + offsetof(ACCESS_ALLOWED_ACE, SidStart) != ace->Header.AceSize) goto done;
        unsigned bit = EqualSid(sid, p->administrators) ? 1U : EqualSid(sid, p->system) ? 2U :
            EqualSid(sid, user ? user : p->users) ? 4U : 0U;
        DWORD expected = bit == 4 && !user ? FILE_EXECUTE_PROFILE | FILE_ADD_FILE : FILE_FULL_PROFILE;
        if (!bit || seen & bit || ace->Mask != expected) goto done;
        seen |= bit;
    }
    result = seen == 7;
done:
    if (sd) LocalFree(sd);
    return result;
}
static int namespace_open(const wchar_t *application, BwConsumerSnapshot *s, int absent) {
    s->directory = s->lock = INVALID_HANDLE_VALUE;
    if (!bw_principals(&s->principals) || !bw_namespace_open(application, &s->principals, &s->space, absent)) return 0;
    const wchar_t *name = wcsrchr(s->space.application, L'\\');
    if (!name || FAILED(StringCchCopyNW(s->root, PATH_CAPACITY, s->space.application,
                                      (size_t)(name - s->space.application))) ||
        FAILED(StringCchCatW(s->root, PATH_CAPACITY, L"\\.")) ||
        FAILED(StringCchCatW(s->root, PATH_CAPACITY, name + 1)) ||
        FAILED(StringCchCatW(s->root, PATH_CAPACITY, L".branespace-consumers"))) return 0;
    if (s->space.app != INVALID_HANDLE_VALUE) {
        if (!CloseHandle(s->space.app)) return 0;
        s->space.app = INVALID_HANDLE_VALUE;
    }
    return 1;
}
void bw_consumers_release(BwConsumerSnapshot *s) {
    if (!s) return;
    if (s->records_held) {
        for (size_t i = 0; i < s->count; ++i)
            if (s->records_held[i] != INVALID_HANDLE_VALUE) CloseHandle(s->records_held[i]);
        HeapFree(GetProcessHeap(), 0, s->records_held);
    }
    if (s->records) HeapFree(GetProcessHeap(), 0, s->records);
    if (s->lock && s->lock != INVALID_HANDLE_VALUE) {
        if (s->locked) { OVERLAPPED offset = {0}; UnlockFileEx(s->lock, 0, 1, 0, &offset); }
        CloseHandle(s->lock);
    }
    if (s->directory && s->directory != INVALID_HANDLE_VALUE) CloseHandle(s->directory);
    bw_namespace_close(&s->space);
    bw_free_principals(&s->principals);
    HeapFree(GetProcessHeap(), 0, s);
}
static int acquire(const wchar_t *application, int resume, int absent, BwConsumerSnapshot **out) {
    *out = NULL;
    BwConsumerSnapshot *s = HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, sizeof(*s));
    int result = BW_CONSUMERS_UNAVAILABLE;
    if (!s || !namespace_open(application, s, absent)) goto done;
    s->directory = bw_open_path(s->root, 1);
    if (s->directory == INVALID_HANDLE_VALUE || !registry_acl(s->directory, &s->principals, NULL)) goto done;
    wchar_t path[PATH_CAPACITY];
    if (!child_path(s, L"registry.lock", path)) goto done;
    s->lock = open_file(path, GENERIC_READ, FILE_SHARE_READ, OPEN_EXISTING, NULL);
    if (s->lock == INVALID_HANDLE_VALUE || !bw_facts(s->lock, 0) ||
        bw_access_profile(s->lock, &s->principals, 2, 0) != 2) goto done;
    OVERLAPPED offset = {0};
    if (!LockFileEx(s->lock, LOCKFILE_EXCLUSIVE_LOCK | LOCKFILE_FAIL_IMMEDIATELY, 0, 1, 0, &offset)) {
        if (GetLastError() == ERROR_LOCK_VIOLATION) result = BW_CONSUMERS_BUSY;
        goto done;
    }
    s->locked = 1;
    BY_HANDLE_FILE_INFORMATION info;
    char byte = 0;
    DWORD count = 0;
    if (!GetFileInformationByHandle(s->lock, &info) || info.nFileSizeHigh || info.nFileSizeLow != 1 ||
        !ReadFile(s->lock, &byte, 1, &count, NULL) || count != 1 || byte != '1') goto done;
    int pending = file_exists(s->space.marker);
    if (pending != (resume ? 1 : 0)) {
        result = pending == 1 ? BW_CONSUMERS_UPDATE_PENDING : BW_CONSUMERS_CHANGED;
        goto done;
    }
    *out = s; s = NULL; result = BW_CONSUMERS_OK;
done:
    bw_consumers_release(s);
    return result;
}
#ifdef BRANESPACE_WINDOWS_INSTALLER
static int initialize(const wchar_t *application, BranespaceWindowsUpdateGuard *guard) {
    BwConsumerSnapshot *s = HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, sizeof(*s));
    PSECURITY_DESCRIPTOR descriptor = NULL;
    HANDLE file = INVALID_HANDLE_VALUE;
    int result = BW_CONSUMERS_UNAVAILABLE;
    if (!s || !namespace_open(application, s, 1) || !administrator(&s->principals)) goto done;
    if (file_exists(s->space.marker) != (guard ? 1 : 0)) { result = BW_CONSUMERS_UPDATE_PENDING; goto done; }
    if (guard) {
        const wchar_t *reserved = branespace_windows_update_stage_path(guard);
        if (!reserved || wcscmp(reserved, s->space.application)) goto done;
    }
    if (!ConvertStringSecurityDescriptorToSecurityDescriptorW(
        L"O:BAG:BAD:P(A;;FA;;;BA)(A;;FA;;;SY)(A;;0x1200ab;;;BU)", SDDL_REVISION_1, &descriptor, NULL)) goto done;
    SECURITY_ATTRIBUTES security = {sizeof(security), descriptor, FALSE};
    int created = CreateDirectoryW(s->root, &security) != 0;
    if (!created && (guard || GetLastError() != ERROR_ALREADY_EXISTS)) goto done;
    s->directory = bw_open_path(s->root, 1);
    if (s->directory == INVALID_HANDLE_VALUE || !registry_acl(s->directory, &s->principals, NULL)) goto done;
    if (!created) {
        BwConsumerSnapshot *check = NULL;
        result = acquire(application, 0, 1, &check);
        bw_consumers_release(check);
        goto done;
    }
    LocalFree(descriptor); descriptor = NULL;
    if (!ConvertStringSecurityDescriptorToSecurityDescriptorW(
        L"O:BAG:BAD:P(A;;FA;;;BA)(A;;FA;;;SY)(A;;FR;;;BU)", SDDL_REVISION_1, &descriptor, NULL)) goto done;
    security.lpSecurityDescriptor = descriptor;
    wchar_t path[PATH_CAPACITY];
    if (!child_path(s, L"registry.lock", path)) goto done;
    file = open_file(path, GENERIC_READ | GENERIC_WRITE, FILE_SHARE_READ, CREATE_NEW, &security);
    DWORD written = 0;
    if (file == INVALID_HANDLE_VALUE || !WriteFile(file, "1", 1, &written, NULL) || written != 1 ||
        !FlushFileBuffers(file) || !bw_facts(file, 0) || bw_access_profile(file, &s->principals, 2, 0) != 2) goto done;
    result = BW_CONSUMERS_OK;
done:
    if (file != INVALID_HANDLE_VALUE) CloseHandle(file);
    if (descriptor) LocalFree(descriptor);
    bw_consumers_release(s);
    return result;
}
int bw_consumer_initialize(const wchar_t *application) {
    return initialize(application, NULL);
}
int bw_consumers_initialize_guarded(BranespaceWindowsUpdateGuard *guard, BwConsumerSnapshot **out) {
    if (!out) return BW_CONSUMERS_UNAVAILABLE;
    *out = NULL;
    const wchar_t *path = branespace_windows_update_stage_path(guard);
    if (!path) return BW_CONSUMERS_UNAVAILABLE;
    int result = initialize(path, guard);
    if (result != BW_CONSUMERS_OK) return result;
    BwConsumerSnapshot *s = NULL;
    result = bw_consumers_freeze(path, 1, &s);
    if (result == BW_CONSUMERS_OK && (!branespace_windows_update_stage_path(guard) || s->count ||
        !bw_consumers_current(s))) result = BW_CONSUMERS_CHANGED;
    if (result == BW_CONSUMERS_OK) *out = s;
    else bw_consumers_release(s);
    return result;
}
#endif
static HANDLE read_record(const BwConsumerSnapshot *s, const wchar_t *name, struct bw_consumer *record,
                          int changing) {
    wchar_t path[PATH_CAPACITY], expected[256];
    if (!child_path(s, name, path)) return INVALID_HANDLE_VALUE;
    HANDLE h = open_file(path, GENERIC_READ | (changing ? DELETE : 0),
        FILE_SHARE_READ | (changing ? FILE_SHARE_DELETE : 0), OPEN_EXISTING, NULL);
    if (h == INVALID_HANDLE_VALUE) return h;
    BY_HANDLE_FILE_INFORMATION info;
    char raw[BW_CONSUMER_RECORD_LIMIT];
    DWORD count = 0;
    PSID sid = NULL;
    int valid = bw_facts(h, 0) && GetFileInformationByHandle(h, &info) && !info.nFileSizeHigh &&
        info.nFileSizeLow > 0 && info.nFileSizeLow < sizeof(raw) &&
        ReadFile(h, raw, info.nFileSizeLow, &count, NULL) && count == info.nFileSizeLow &&
        bw_consumer_decode(raw, count, record) && bw_consumer_name(record, expected) && !wcscmp(name, expected) &&
        ConvertStringSidToSidA(record->sid, &sid) && registry_acl(h, &s->principals, sid);
    if (sid) LocalFree(sid);
    if (!valid) { CloseHandle(h); SetLastError(ERROR_INVALID_DATA); return INVALID_HANDLE_VALUE; }
    return h;
}
static int equal(const struct bw_consumer *a, const struct bw_consumer *b) {
    char left[BW_CONSUMER_RECORD_LIMIT], right[BW_CONSUMER_RECORD_LIMIT];
    int size = bw_consumer_encode(a, left);
    return size && bw_consumer_encode(b, right) == size && !memcmp(left, right, (size_t)size);
}
static int owner_record(const struct bw_principals *p, const struct bw_consumer *record) {
    char raw[BW_CONSUMER_RECORD_LIMIT];
    PSID sid = NULL;
    int result = bw_consumer_encode(record, raw) && ConvertStringSidToSidA(record->sid, &sid) &&
        EqualSid(sid, p->user) && !EqualSid(sid, p->system);
    if (sid) LocalFree(sid);
    return result;
}
static int staged(const BwConsumerSnapshot *s, const wchar_t *name, wchar_t path[PATH_CAPACITY]) {
    return child_path(s, name, path) && SUCCEEDED(StringCchCatW(path, PATH_CAPACITY, L".next"));
}
int bw_consumer_observe(const wchar_t *application, const char *registration, struct bw_consumer *record) {
    BwConsumerSnapshot *s = NULL;
    int result = acquire(application, 0, 0, &s);
    HANDLE h = INVALID_HANDLE_VALUE;
    LPSTR sid = NULL;
    if (result != BW_CONSUMERS_OK) return result;
    result = BW_CONSUMERS_UNAVAILABLE;
    struct bw_consumer facts = {0};
    wchar_t name[256], path[PATH_CAPACITY];
    if (!record || !registration || !ConvertSidToStringSidA(s->principals.user, &sid) ||
        FAILED(StringCchCopyA(facts.sid, sizeof(facts.sid), sid)) ||
        FAILED(StringCchCopyA(facts.registration, sizeof(facts.registration), registration))) goto done;
    /* Only SID and exact registration name select observation. Other fields
     * are canonical fillers used by the closed filename codec. */
    memcpy(facts.installation, "00000000-0000-0000-0000-000000000000", 37);
    memset(facts.selection_sha256, '0', 64); memset(facts.definition_sha256, '0', 64);
    memcpy(facts.state, "active", 7);
    if (!bw_consumer_name(&facts, name) || !staged(s, name, path)) goto done;
    if (file_exists(path) != 0) { result = BW_CONSUMERS_UNSETTLED; goto done; }
    h = read_record(s, name, record, 0);
    result = h != INVALID_HANDLE_VALUE ? BW_CONSUMERS_OK :
        GetLastError() == ERROR_FILE_NOT_FOUND ? BW_CONSUMERS_ABSENT : BW_CONSUMERS_CHANGED;
done:
    if (h != INVALID_HANDLE_VALUE) CloseHandle(h);
    if (sid) LocalFree(sid);
    bw_consumers_release(s); return result;
}
static int transition(const struct bw_principals *p, const struct bw_consumer *before,
                      const struct bw_consumer *after) {
    if ((!before && !after) || (before && !owner_record(p, before)) || (after && !owner_record(p, after))) return 0;
    if (!before) return !strcmp(after->state, "preparing");
    if (!after) return !strcmp(before->state, "retiring");
    if (strcmp(before->registration, after->registration) || strcmp(before->installation, after->installation)) return 0;
    if (!strcmp(before->state, "preparing")) return !strcmp(after->state, "active") || !strcmp(after->state, "retiring");
    return !strcmp(before->state, "active") && (!strcmp(after->state, "active") || !strcmp(after->state, "retiring"));
}
static int rename_record(HANDLE file, const wchar_t *path, int replace) {
    size_t bytes = wcslen(path) * sizeof(wchar_t), size = sizeof(FILE_RENAME_INFO) + bytes;
    FILE_RENAME_INFO *rename = HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, size);
    if (!rename) return 0;
    /* Keep the checked old record open until publication and readback. The
     * legacy rename class refuses an open target even with share-delete. */
    rename->Flags = replace ? FILE_RENAME_FLAG_REPLACE_IF_EXISTS | FILE_RENAME_FLAG_POSIX_SEMANTICS : 0;
    rename->FileNameLength = (DWORD)bytes;
    memcpy(rename->FileName, path, bytes);
    int result = SetFileInformationByHandle(file, FileRenameInfoEx, rename, (DWORD)size) != 0;
#ifdef BRANESPACE_LEASE_TEST_TRACE
    if (!result) fprintf(stderr, "consumer_rename_failure=%lu\n", GetLastError());
#endif
    HeapFree(GetProcessHeap(), 0, rename); return result;
}
static int change_owned(BwConsumerSnapshot *s, const struct bw_consumer *before, const struct bw_consumer *after) {
    int result = BW_CONSUMERS_UNAVAILABLE;
    HANDLE original = INVALID_HANDLE_VALUE, next = INVALID_HANDLE_VALUE;
    PSECURITY_DESCRIPTOR descriptor = NULL;
    wchar_t name[256], path[PATH_CAPACITY], pending[PATH_CAPACITY];
    const struct bw_consumer *facts = before ? before : after;
    if (!transition(&s->principals, before, after) || !bw_consumer_name(facts, name) ||
        !child_path(s, name, path) || !staged(s, name, pending)) goto done;
    if (file_exists(pending) != 0) { result = BW_CONSUMERS_UNSETTLED; goto done; }
    struct bw_consumer observed;
    if (before) {
        original = read_record(s, name, &observed, 1);
        if (original == INVALID_HANDLE_VALUE || !equal(before, &observed)) { result = BW_CONSUMERS_CHANGED; goto done; }
    } else if (file_exists(path) != 0) { result = BW_CONSUMERS_CHANGED; goto done; }
    if (!after) {
        FILE_DISPOSITION_INFO deletion = {TRUE};
        if (!SetFileInformationByHandle(original, FileDispositionInfo, &deletion, sizeof(deletion))) goto done;
        if (!CloseHandle(original)) goto done;
        original = INVALID_HANDLE_VALUE;
        if (file_exists(path) != 0) goto done;
    } else {
        wchar_t sddl[1024];
        if (FAILED(StringCchPrintfW(sddl, 1024, L"O:%hsD:P(A;;FA;;;%hs)(A;;FA;;;BA)(A;;FA;;;SY)", after->sid, after->sid)) ||
            !ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, SDDL_REVISION_1, &descriptor, NULL)) goto done;
        SECURITY_ATTRIBUTES security = {sizeof(security), descriptor, FALSE};
        next = open_file(pending, GENERIC_READ | GENERIC_WRITE | DELETE, FILE_SHARE_READ, CREATE_NEW, &security);
        char raw[BW_CONSUMER_RECORD_LIMIT];
        int size = bw_consumer_encode(after, raw);
        DWORD written = 0;
        if (next == INVALID_HANDLE_VALUE || !size || !WriteFile(next, raw, (DWORD)size, &written, NULL) ||
            written != (DWORD)size || !FlushFileBuffers(next) || !bw_facts(next, 0) ||
            !registry_acl(next, &s->principals, s->principals.user) || !rename_record(next, path, before != NULL) ||
            !FlushFileBuffers(next)) goto done;
        if (!CloseHandle(next)) goto done;
        next = INVALID_HANDLE_VALUE;
        HANDLE verified = read_record(s, name, &observed, 0);
        if (verified == INVALID_HANDLE_VALUE) goto done;
        int matches = equal(after, &observed);
        CloseHandle(verified);
        if (!matches) goto done;
    }
    result = BW_CONSUMERS_OK;
done:
    if (next != INVALID_HANDLE_VALUE) CloseHandle(next);
    if (original != INVALID_HANDLE_VALUE) CloseHandle(original);
    if (descriptor) LocalFree(descriptor);
    return result;
}
int bw_consumer_change(const wchar_t *application, const struct bw_consumer *before, const struct bw_consumer *after) {
    BwConsumerSnapshot *s = NULL;
    int result = acquire(application, 0, 0, &s);
    if (result == BW_CONSUMERS_OK) result = change_owned(s, before, after);
    bw_consumers_release(s); return result;
}

static int lower_hex(char value) {
    return (value >= '0' && value <= '9') || (value >= 'a' && value <= 'f');
}
/* This is a closed removal prefix, not an arbitrary digest supplied by a caller.
 * A normal-update prefix cannot authorize registration retirement under its hold. */
static int removal_intent(const BwConsumerSnapshot *s, const char *prefix, size_t length, char intent[192]) {
    const size_t head = sizeof(BW_CONSUMER_RETIREMENT_SCHEMA) - 1;
    const size_t fixed = head + 37 + 65;
    char application[4097], id[37], digest[65];
    BCRYPT_ALG_HANDLE algorithm = NULL; BCRYPT_HASH_HANDLE hash = NULL;
    BYTE bytes[32]; int ok = 0;
    if (!prefix || length <= fixed + 1 || length >= BW_CONSUMER_RETIREMENT_LIMIT ||
        memchr(prefix, '\0', length) || memcmp(prefix, BW_CONSUMER_RETIREMENT_SCHEMA, head) ||
        prefix[head + 36] != '\n' || prefix[fixed - 1] != '\n' || prefix[length - 1] != '\n') return 0;
    for (size_t i = 0; i < 36; ++i) {
        char c = prefix[head + i];
        if (i == 8 || i == 13 || i == 18 || i == 23) { if (c != '-') return 0; }
        else if (!lower_hex(c)) return 0;
    }
    for (size_t i = head + 37; i < fixed - 1; ++i) if (!lower_hex(prefix[i])) return 0;
    for (size_t i = fixed; i < length - 1; ++i)
        if ((unsigned char)prefix[i] < 32 || prefix[i] == 127) return 0;
    int count = WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, s->space.application, -1,
        application, sizeof(application), NULL, NULL);
    if (count <= 1 || (size_t)count != length - fixed || memcmp(application, prefix + fixed, (size_t)count - 1)) return 0;
    if (BCryptOpenAlgorithmProvider(&algorithm, BCRYPT_SHA256_ALGORITHM, NULL, 0) < 0 ||
        BCryptCreateHash(algorithm, &hash, NULL, 0, NULL, 0, 0) < 0 ||
        BCryptHashData(hash, (PUCHAR)prefix, (ULONG)length, 0) < 0 ||
        BCryptFinishHash(hash, bytes, sizeof(bytes), 0) < 0) goto done;
    const char digits[] = "0123456789abcdef";
    for (size_t i = 0; i < 32; ++i) { digest[i*2] = digits[bytes[i] >> 4]; digest[i*2+1] = digits[bytes[i] & 15]; }
    digest[64] = '\0'; memcpy(id, prefix + head, 36); id[36] = '\0';
    ok = SUCCEEDED(StringCchPrintfA(intent, 192, "branespace.windows_package_reservation.v1\n%s\n%s\n", id, digest));
done:
    if (hash) BCryptDestroyHash(hash);
    if (algorithm) BCryptCloseAlgorithmProvider(algorithm, 0);
    return ok;
}
static int removal_record(HANDLE file, const BwConsumerSnapshot *s, const char *intent) {
    BY_HANDLE_FILE_INFORMATION info;
    LARGE_INTEGER zero = {0};
    char raw[192]; DWORD received = 0;
    size_t length = strlen(intent);
    return length < sizeof(raw) && bw_facts(file, 0) &&
        bw_access_profile(file, &s->principals, 2, 0) == 2 &&
        GetFileInformationByHandle(file, &info) && !info.nFileSizeHigh && info.nFileSizeLow == length &&
        SetFilePointerEx(file, zero, NULL, FILE_BEGIN) &&
        ReadFile(file, raw, (DWORD)length, &received, NULL) && received == length && !memcmp(raw, intent, length);
}
int bw_consumer_retire_reserved(const wchar_t *application, const char *prefix, size_t length,
    const struct bw_consumer *before, const struct bw_consumer *after) {
    BwConsumerSnapshot *s = NULL;
    HANDLE record = INVALID_HANDLE_VALUE;
    int result = acquire(application, 1, 0, &s);
    if (result != BW_CONSUMERS_OK) return result;
    result = BW_CONSUMERS_UNAVAILABLE;
    BOOL elevated = FALSE;
    char intent[192];
    if (!before || !owner_record(&s->principals, before) ||
        !CheckTokenMembership(NULL, s->principals.administrators, &elevated) || elevated ||
        !removal_intent(s, prefix, length, intent)) goto done;
    if (after) {
        struct bw_consumer expected = *before;
        memcpy(expected.state, "retiring", 9);
        if (strcmp(before->state, "active") || !equal(&expected, after)) goto done;
    } else if (strcmp(before->state, "retiring")) goto done;
    /* The installer retains its writable record. This reader shares that
     * access, grants none, and prevents renaming the record during this CAS. */
    record = open_file(s->space.marker, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE, OPEN_EXISTING, NULL);
    if (record == INVALID_HANDLE_VALUE || !removal_record(record, s, intent)) goto done;
    result = change_owned(s, before, after);
    if (!removal_record(record, s, intent)) result = BW_CONSUMERS_UNAVAILABLE;
done:
    if (record != INVALID_HANDLE_VALUE) CloseHandle(record);
    bw_consumers_release(s); return result;
}
/* Explicit same-owner retry may discard a recognized unpublished prefix. It
 * never promotes that prefix, changes a committed record or infers completion. */
int bw_consumer_discard_pending(const wchar_t *application, const struct bw_consumer *facts) {
    BwConsumerSnapshot *s = NULL;
    int result = acquire(application, 0, 0, &s);
    HANDLE original = INVALID_HANDLE_VALUE, pending = INVALID_HANDLE_VALUE;
    if (result != BW_CONSUMERS_OK) return result;
    result = BW_CONSUMERS_UNAVAILABLE;
    wchar_t name[256], path[PATH_CAPACITY];
    if (!owner_record(&s->principals, facts) || strcmp(facts->state, "preparing") ||
        !bw_consumer_name(facts, name) || !staged(s, name, path)) goto done;
    pending = open_file(path, GENERIC_READ | DELETE, FILE_SHARE_READ, OPEN_EXISTING, NULL);
    if (pending == INVALID_HANDLE_VALUE) {
        result = GetLastError() == ERROR_FILE_NOT_FOUND ? BW_CONSUMERS_ABSENT : BW_CONSUMERS_CHANGED;
        goto done;
    }
    result = BW_CONSUMERS_CHANGED;
    BY_HANDLE_FILE_INFORMATION info;
    char raw[BW_CONSUMER_RECORD_LIMIT], candidate[BW_CONSUMER_RECORD_LIMIT];
    DWORD received = 0;
    if (!bw_facts(pending, 0) || !registry_acl(pending, &s->principals, s->principals.user) ||
        !GetFileInformationByHandle(pending, &info) || info.nFileSizeHigh || info.nFileSizeLow >= sizeof(raw) ||
        !ReadFile(pending, raw, info.nFileSizeLow, &received, NULL) || received != info.nFileSizeLow) goto done;
    struct bw_consumer base, expected = *facts;
    original = read_record(s, name, &base, 0);
    if (original != INVALID_HANDLE_VALUE) {
        memcpy(expected.state, base.state, sizeof(expected.state));
        if (!equal(&expected, &base)) goto done;
    } else if (GetLastError() != ERROR_FILE_NOT_FOUND) goto done;
    const char *states[] = {"preparing", "active", "retiring"};
    int recognized = 0;
    for (size_t i = 0; i < sizeof(states) / sizeof(states[0]); ++i) {
        expected = *facts;
        if (FAILED(StringCchCopyA(expected.state, sizeof(expected.state), states[i]))) goto done;
        if (!transition(&s->principals, original == INVALID_HANDLE_VALUE ? NULL : &base, &expected)) continue;
        int size = bw_consumer_encode(&expected, candidate);
        if (size > 0 && received <= (DWORD)size && !memcmp(raw, candidate, received)) recognized = 1;
    }
    if (!recognized) goto done;
    result = BW_CONSUMERS_UNAVAILABLE;
    FILE_DISPOSITION_INFO deletion = {TRUE};
    if (!SetFileInformationByHandle(pending, FileDispositionInfo, &deletion, sizeof(deletion)) ||
        !CloseHandle(pending)) goto done;
    pending = INVALID_HANDLE_VALUE;
    if (file_exists(path) == 0) result = BW_CONSUMERS_OK;
done:
    if (pending != INVALID_HANDLE_VALUE) CloseHandle(pending);
    if (original != INVALID_HANDLE_VALUE) CloseHandle(original);
    bw_consumers_release(s); return result;
}
#ifdef BRANESPACE_WINDOWS_INSTALLER
static int compare(const void *a, const void *b) {
    const struct bw_consumer *left = a, *right = b;
    int account = strcmp(left->sid, right->sid);
    return account ? account : strcmp(left->registration, right->registration);
}
static int scan(BwConsumerSnapshot *s) {
    wchar_t pattern[PATH_CAPACITY];
    WIN32_FIND_DATAW data;
    HANDLE found = INVALID_HANDLE_VALUE;
    BCRYPT_ALG_HANDLE algorithm = NULL;
    BCRYPT_HASH_HANDLE hash = NULL;
    int result = BW_CONSUMERS_UNAVAILABLE;
    s->records = HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, BW_CONSUMER_LIMIT * sizeof(*s->records));
    s->records_held = HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, BW_CONSUMER_LIMIT * sizeof(*s->records_held));
    if (!s->records || !s->records_held || !child_path(s, L"*", pattern)) goto done;
    found = FindFirstFileW(pattern, &data);
    if (found == INVALID_HANDLE_VALUE) goto done;
    do {
        if (!wcscmp(data.cFileName, L".") || !wcscmp(data.cFileName, L"..") || !wcscmp(data.cFileName, L"registry.lock")) continue;
        if (s->count == BW_CONSUMER_LIMIT) goto done;
        HANDLE file = read_record(s, data.cFileName, &s->records[s->count], 0);
        if (file == INVALID_HANDLE_VALUE) goto done;
        s->records_held[s->count++] = file;
        if (strcmp(s->records[s->count - 1].state, "active")) { result = BW_CONSUMERS_UNSETTLED; goto done; }
    } while (FindNextFileW(found, &data));
    if (GetLastError() != ERROR_NO_MORE_FILES || !registry_acl(s->directory, &s->principals, NULL)) goto done;
    qsort(s->records, s->count, sizeof(*s->records), compare);
    if (BCryptOpenAlgorithmProvider(&algorithm, BCRYPT_SHA256_ALGORITHM, NULL, 0) < 0 ||
        BCryptCreateHash(algorithm, &hash, NULL, 0, NULL, 0, 0) < 0) goto done;
    static const char schema[] = "branespace.windows_package_consumers.v1\n";
    if (BCryptHashData(hash, (PUCHAR)schema, sizeof(schema) - 1, 0) < 0) goto done;
    for (size_t i = 0; i < s->count; ++i) {
        char raw[BW_CONSUMER_RECORD_LIMIT];
        int size = bw_consumer_encode(&s->records[i], raw);
        if (!size || BCryptHashData(hash, (PUCHAR)raw, (ULONG)size, 0) < 0) goto done;
    }
    BYTE digest[32];
    if (BCryptFinishHash(hash, digest, sizeof(digest), 0) < 0) goto done;
    static const char digits[] = "0123456789abcdef";
    for (size_t i = 0; i < 32; ++i) { s->sha256[i * 2] = digits[digest[i] >> 4]; s->sha256[i * 2 + 1] = digits[digest[i] & 15]; }
    s->sha256[64] = '\0'; result = BW_CONSUMERS_OK;
done:
    if (hash) BCryptDestroyHash(hash);
    if (algorithm) BCryptCloseAlgorithmProvider(algorithm, 0);
    if (found != INVALID_HANDLE_VALUE) FindClose(found);
    return result;
}
int bw_consumers_freeze(const wchar_t *application, int resume, BwConsumerSnapshot **out) {
    if (!out || (resume != 0 && resume != 1)) return BW_CONSUMERS_UNAVAILABLE;
    *out = NULL;
    BwConsumerSnapshot *s = NULL;
    int result = acquire(application, resume, 1, &s);
    if (result != BW_CONSUMERS_OK) return result;
    result = administrator(&s->principals) ? scan(s) : BW_CONSUMERS_UNAVAILABLE;
    if (result == BW_CONSUMERS_OK) *out = s;
    else bw_consumers_release(s);
    return result;
}
const struct bw_consumer *bw_consumers_records(const BwConsumerSnapshot *s, size_t *count) {
    if (!s || !count || !s->records) return NULL;
    *count = s->count; return s->records;
}
const char *bw_consumers_digest(const BwConsumerSnapshot *s) { return s ? s->sha256 : NULL; }
const wchar_t *bw_consumers_application(const BwConsumerSnapshot *s) {
    return s && s->locked && s->records ? s->space.application : NULL;
}
int bw_consumers_current(const BwConsumerSnapshot *s) {
    if (!s || !s->locked || !s->records) return 0;
    BwConsumerSnapshot check = *s;
    check.records = NULL; check.records_held = NULL; check.count = 0; check.sha256[0] = '\0';
    int result = scan(&check);
    int same = result == BW_CONSUMERS_OK && check.count == s->count && !strcmp(check.sha256, s->sha256);
    if (check.records_held) {
        for (size_t i = 0; i < check.count; ++i) CloseHandle(check.records_held[i]);
        HeapFree(GetProcessHeap(), 0, check.records_held);
    }
    if (check.records) HeapFree(GetProcessHeap(), 0, check.records);
    return same;
}

int bw_consumers_thaw(BwConsumerSnapshot *s) {
    if (!s || s->thaw_state || !bw_consumers_current(s)) return BW_CONSUMERS_UNAVAILABLE;
    s->thaw_state = 1; /* One attempt. A partial release cannot be replayed. */
    int closed = 1;
    if (s->records_held) {
        for (size_t i = 0; i < s->count; ++i) {
            if (CloseHandle(s->records_held[i])) s->records_held[i] = INVALID_HANDLE_VALUE;
            else closed = 0;
        }
        if (!closed) return BW_CONSUMERS_UNAVAILABLE;
        HeapFree(GetProcessHeap(), 0, s->records_held); s->records_held = NULL;
    }
    OVERLAPPED offset = {0};
    if (!UnlockFileEx(s->lock, 0, 1, 0, &offset)) return BW_CONSUMERS_UNAVAILABLE;
    s->locked = 0; s->thaw_state = 2;
    return BW_CONSUMERS_OK;
}
int bw_consumers_thawed(const BwConsumerSnapshot *s) {
    return s && s->thaw_state == 2 && !s->locked && !s->records_held && s->records;
}

int bw_consumers_retire_snapshot(BwConsumerSnapshot *s) {
    if (!bw_consumers_thawed(s)) return 0;
    s->thaw_state = 3; /* One attempt, no longer usable by participant readback. */
    int ok = 1;
    if (s->lock != INVALID_HANDLE_VALUE) {
        HANDLE held = s->lock; s->lock = INVALID_HANDLE_VALUE;
        if (!CloseHandle(held)) ok = 0;
    }
    if (s->directory != INVALID_HANDLE_VALUE) {
        HANDLE held = s->directory; s->directory = INVALID_HANDLE_VALUE;
        if (!CloseHandle(held)) ok = 0;
    }
    return bw_namespace_close(&s->space) && ok;
}

int bw_consumers_empty_identity(const BwConsumerSnapshot *s, struct bw_consumer_identity *identity) {
    return identity && s && !s->count && bw_consumers_current(s) &&
        GetFileInformationByHandle(s->directory, &identity->directory) &&
        GetFileInformationByHandle(s->lock, &identity->lock);
}
static int identity_matches(HANDLE file, const BY_HANDLE_FILE_INFORMATION *expected) {
    BY_HANDLE_FILE_INFORMATION actual;
    return GetFileInformationByHandle(file, &actual) &&
        actual.dwVolumeSerialNumber == expected->dwVolumeSerialNumber &&
        actual.nFileIndexHigh == expected->nFileIndexHigh && actual.nFileIndexLow == expected->nFileIndexLow &&
        !CompareFileTime(&actual.ftCreationTime, &expected->ftCreationTime);
}
static int empty_names(const BwConsumerSnapshot *s, int allow_lock) {
    wchar_t pattern[PATH_CAPACITY];
    WIN32_FIND_DATAW data;
    if (!child_path(s, L"*", pattern)) return 0;
    HANDLE found = FindFirstFileW(pattern, &data);
    if (found == INVALID_HANDLE_VALUE) return 0;
    int ok = 1;
    do {
        if (!wcscmp(data.cFileName, L".") || !wcscmp(data.cFileName, L"..")) continue;
        if (!allow_lock || wcscmp(data.cFileName, L"registry.lock")) { ok = 0; break; }
    } while (FindNextFileW(found, &data));
    ok = ok && GetLastError() == ERROR_NO_MORE_FILES;
    FindClose(found);
    return ok;
}

int bw_consumers_absent(const wchar_t *application) {
    BwConsumerSnapshot *s = HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, sizeof(*s));
    int absent = s && namespace_open(application, s, 1) && file_exists(s->root) == 0;
    bw_consumers_release(s);
    return absent;
}

int bw_consumers_remove_empty(BranespaceWindowsUpdateGuard *guard, const struct bw_consumer_identity *identity) {
    const wchar_t *application = branespace_windows_removal_application(guard);
    BwConsumerSnapshot *s = HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, sizeof(*s));
    struct paths { wchar_t native[PATH_CAPACITY], actual[PATH_CAPACITY], lock[PATH_CAPACITY]; } *paths =
        HeapAlloc(GetProcessHeap(), 0, sizeof(*paths));
    int result = BW_CONSUMERS_UNAVAILABLE;
    if (!application || !identity || !s || !paths || !namespace_open(application, s, 1) ||
        !administrator(&s->principals)) goto done;
    if (file_exists(s->root) == 0) { result = BW_CONSUMERS_OK; goto done; }
    if (FAILED(StringCchPrintfW(paths->native, PATH_CAPACITY, L"\\\\?\\%s", s->root))) goto done;
    s->directory = CreateFileW(paths->native, READ_CONTROL | FILE_READ_ATTRIBUTES | FILE_LIST_DIRECTORY | DELETE,
        FILE_SHARE_READ | FILE_SHARE_WRITE, NULL, OPEN_EXISTING,
        FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_BACKUP_SEMANTICS, NULL);
    if (s->directory == INVALID_HANDLE_VALUE || !bw_facts(s->directory, 1) ||
        !registry_acl(s->directory, &s->principals, NULL) || !identity_matches(s->directory, &identity->directory) ||
        !bw_canonical(s->directory, paths->actual) || wcscmp(paths->actual, s->root) ||
        !empty_names(s, 1) || !child_path(s, L"registry.lock", paths->lock)) goto done;
    s->lock = open_file(paths->lock, GENERIC_READ | DELETE, FILE_SHARE_READ | FILE_SHARE_DELETE, OPEN_EXISTING, NULL);
    if (s->lock == INVALID_HANDLE_VALUE) {
        if (GetLastError() != ERROR_FILE_NOT_FOUND) goto done;
    } else {
        BY_HANDLE_FILE_INFORMATION info;
        char byte = 0; DWORD received = 0;
        OVERLAPPED offset = {0};
        if (!bw_facts(s->lock, 0) || bw_access_profile(s->lock, &s->principals, 2, 0) != 2 ||
            !identity_matches(s->lock, &identity->lock) || !GetFileInformationByHandle(s->lock, &info) ||
            info.nFileSizeHigh || info.nFileSizeLow != 1 ||
            !ReadFile(s->lock, &byte, 1, &received, NULL) || received != 1 || byte != '1' ||
            !LockFileEx(s->lock, LOCKFILE_EXCLUSIVE_LOCK | LOCKFILE_FAIL_IMMEDIATELY, 0, 1, 0, &offset)) goto done;
        s->locked = 1;
        FILE_DISPOSITION_INFO deletion = {TRUE};
        if (!empty_names(s, 1) || !SetFileInformationByHandle(s->lock, FileDispositionInfo, &deletion, sizeof(deletion))) goto done;
        HANDLE held = s->lock; s->lock = INVALID_HANDLE_VALUE; s->locked = 0;
        if (!CloseHandle(held) || file_exists(paths->lock) != 0) goto done;
    }
    FILE_DISPOSITION_INFO deletion = {TRUE};
    if (!branespace_windows_removal_application(guard) || !empty_names(s, 0) ||
        !SetFileInformationByHandle(s->directory, FileDispositionInfo, &deletion, sizeof(deletion))) goto done;
    HANDLE held = s->directory; s->directory = INVALID_HANDLE_VALUE;
    if (!CloseHandle(held) || file_exists(s->root) != 0) goto done;
    result = BW_CONSUMERS_OK;
done:
    if (paths) HeapFree(GetProcessHeap(), 0, paths);
    bw_consumers_release(s);
    return result;
}

#endif /* Installer-only all-account inventory. */
