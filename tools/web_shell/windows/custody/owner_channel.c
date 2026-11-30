/* Local temporary package-owner channel; no file, command or database effects. */
#ifndef UNICODE
#define UNICODE
#endif
#ifndef _UNICODE
#define _UNICODE
#endif
#define _WIN32_WINNT 0x0A00
#include "owner_channel.h"
#include "application_files.h"
#include <aclapi.h>
#include <sddl.h>
#include <string.h>
#include <strsafe.h>

/* Win32 CreateFile also requires FILE_READ_ATTRIBUTES when opening this pipe.
 * The native access-mask probe demonstrates that data/control rights alone fail.
 * Attributes are read-only; never grant FILE_CREATE_PIPE_INSTANCE or WRITE_DAC. */
#define OWNER_ACCESS (READ_CONTROL | SYNCHRONIZE | FILE_READ_DATA | FILE_WRITE_DATA | FILE_READ_ATTRIBUTES)
#define CHANNEL_CAPACITY 384

#ifdef BRANESPACE_OWNER_CHANNEL_TRACE
#include <stdio.h>
#define CHANNEL_TRACE(stage, error) fprintf(stderr, "owner-channel %s native=%lu\n", stage, (unsigned long)(error))
#else
#define CHANNEL_TRACE(stage, error) ((void)0)
#endif

struct bw_owner_channel {
    HANDLE pipe;
    PSID owner;
    int server, ready, failed;
};

static int unimpersonated(void) {
    HANDLE token = NULL;
    if (OpenThreadToken(GetCurrentThread(), TOKEN_QUERY, TRUE, &token)) {
        CloseHandle(token); return 0;
    }
    return GetLastError() == ERROR_NO_TOKEN;
}

static int administrator(const struct bw_principals *p) {
    BOOL member = FALSE;
    if (!CheckTokenMembership(NULL, p->administrators, &member)) return -1;
    return member || EqualSid(p->user, p->system);
}

static int canonical_owner(const char *value, PSID *owner) {
    LPSTR canonical = NULL;
    int valid = value && strlen(value) < 184 && ConvertStringSidToSidA(value, owner) &&
        IsValidSid(*owner) && ConvertSidToStringSidA(*owner, &canonical) && !strcmp(value, canonical);
    if (canonical) LocalFree(canonical);
    if (!valid && *owner) { LocalFree(*owner); *owner = NULL; }
    return valid;
}

static int name_for(const char *sid, const char *id, wchar_t name[CHANNEL_CAPACITY]) {
    if (!id || strlen(id) != 36) return 0;
    for (size_t i = 0; i < 36; ++i) {
        char c = id[i];
        if (i == 8 || i == 13 || i == 18 || i == 23) { if (c != '-') return 0; }
        else if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'))) return 0;
    }
    return SUCCEEDED(StringCchPrintfW(name, CHANNEL_CAPACITY,
        L"\\\\.\\pipe\\Branespace.PackageOwner.%hs.%hs", sid, id));
}

/* The endpoint intentionally crosses high-to-medium integrity, but never allows
 * a low-integrity process to write. This label changes no application-file ACL. */
static int integrity_ok(PACL sacl) {
    SYSTEM_MANDATORY_LABEL_ACE *ace = NULL;
    BYTE medium[SECURITY_MAX_SID_SIZE];
    DWORD size = sizeof(medium);
    if (!sacl || !IsValidAcl(sacl) || sacl->AceCount != 1 ||
        !GetAce(sacl, 0, (void **)&ace) || !ace ||
        ace->Header.AceType != SYSTEM_MANDATORY_LABEL_ACE_TYPE || ace->Header.AceFlags ||
        ace->Header.AceSize < offsetof(SYSTEM_MANDATORY_LABEL_ACE, SidStart) + 8 ||
        ace->Mask != SYSTEM_MANDATORY_LABEL_NO_WRITE_UP) return 0;
    PSID sid = &ace->SidStart;
    return IsValidSid(sid) &&
        GetLengthSid(sid) + offsetof(SYSTEM_MANDATORY_LABEL_ACE, SidStart) == ace->Header.AceSize &&
        CreateWellKnownSid(WinMediumLabelSid, NULL, medium, &size) && EqualSid(sid, medium);
}

static int descriptor_ok(HANDLE pipe, PSID expected, const struct bw_principals *p) {
    PSECURITY_DESCRIPTOR descriptor = NULL;
    PSID owner = NULL;
    PACL acl = NULL, sacl = NULL;
    SECURITY_DESCRIPTOR_CONTROL control = 0;
    DWORD revision = 0;
    unsigned seen = 0;
    int result = 0;
    if (GetFileType(pipe) != FILE_TYPE_PIPE) { CHANNEL_TRACE("descriptor-type", GetLastError()); goto done; }
    DWORD error = GetSecurityInfo(pipe, SE_FILE_OBJECT,
        OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION | LABEL_SECURITY_INFORMATION,
        &owner, NULL, &acl, &sacl, &descriptor);
    if (error != ERROR_SUCCESS) { CHANNEL_TRACE("descriptor-read", error); goto done; }
    if (!descriptor || !IsValidSecurityDescriptor(descriptor) || !owner || !IsValidSid(owner) ||
        (!EqualSid(owner, p->administrators) && !EqualSid(owner, p->system)) ||
        !acl || !IsValidAcl(acl) || acl->AclRevision != ACL_REVISION || acl->AceCount != 3 ||
        !integrity_ok(sacl) ||
        !GetSecurityDescriptorControl(descriptor, &control, &revision) ||
        (control & (SE_DACL_PRESENT | SE_DACL_PROTECTED)) != (SE_DACL_PRESENT | SE_DACL_PROTECTED)) {
        CHANNEL_TRACE("descriptor-profile", 0); goto done;
    }
    for (DWORD i = 0; i < acl->AceCount; ++i) {
        ACCESS_ALLOWED_ACE *ace = NULL;
        if (!GetAce(acl, i, (void **)&ace) || !ace ||
            ace->Header.AceType != ACCESS_ALLOWED_ACE_TYPE || ace->Header.AceFlags ||
            ace->Header.AceSize < offsetof(ACCESS_ALLOWED_ACE, SidStart) + 8) goto done;
        PSID sid = &ace->SidStart;
        if (!IsValidSid(sid) || GetLengthSid(sid) + offsetof(ACCESS_ALLOWED_ACE, SidStart) != ace->Header.AceSize) goto done;
        unsigned bit = EqualSid(sid, expected) ? 1U : EqualSid(sid, p->administrators) ? 2U :
            EqualSid(sid, p->system) ? 4U : 0U;
        DWORD expected_access = bit == 1 ? (DWORD)OWNER_ACCESS : (DWORD)FILE_ALL_ACCESS;
        if (!bit || seen & bit || ace->Mask != expected_access) goto done;
        seen |= bit;
    }
    result = seen == 7;
done:
    if (descriptor) LocalFree(descriptor);
    return result;
}

static void poison(BwOwnerChannel *c) {
    c->failed = 1; c->ready = 0;
    if (c->pipe != INVALID_HANDLE_VALUE) {
        CancelIoEx(c->pipe, NULL);
        CloseHandle(c->pipe);
        c->pipe = INVALID_HANDLE_VALUE;
    }
}

void bw_owner_close(BwOwnerChannel *c) {
    if (!c) return;
    poison(c);
    if (c->owner) LocalFree(c->owner);
    HeapFree(GetProcessHeap(), 0, c);
}

static BwOwnerChannel *allocate(const char *sid) {
    BwOwnerChannel *c = HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, sizeof(*c));
    if (!c) return NULL;
    c->pipe = INVALID_HANDLE_VALUE;
    if (!canonical_owner(sid, &c->owner)) { bw_owner_close(c); return NULL; }
    return c;
}

static int deadline(DWORD timeout, ULONGLONG *until) {
    if (!timeout || timeout > 120000 || !unimpersonated()) return 0;
    *until = GetTickCount64() + timeout;
    return 1;
}

/* An overlapped operation owns its event and storage until Windows has completed
 * or cancelled it. No pending OVERLAPPED references escape this stack frame. */
static int finish(BwOwnerChannel *c, OVERLAPPED *o, ULONGLONG until, DWORD *count) {
    ULONGLONG now = GetTickCount64();
    DWORD wait = now < until ? (DWORD)(until - now) : 0;
    if (WaitForSingleObject(o->hEvent, wait) == WAIT_OBJECT_0 &&
        GetOverlappedResult(c->pipe, o, count, FALSE)) return 1;
    CancelIoEx(c->pipe, o);
    GetOverlappedResult(c->pipe, o, count, TRUE);
    return 0;
}

static int transfer(BwOwnerChannel *c, void *body, DWORD length, int write, ULONGLONG until) {
    DWORD offset = 0;
    while (offset < length) {
        OVERLAPPED o = {0};
        DWORD count = 0;
        if (GetTickCount64() >= until || !(o.hEvent = CreateEventW(NULL, TRUE, FALSE, NULL))) return 0;
        BOOL ok = write ? WriteFile(c->pipe, (BYTE *)body + offset, length - offset, &count, &o) :
            ReadFile(c->pipe, (BYTE *)body + offset, length - offset, &count, &o);
        if (!ok && GetLastError() == ERROR_IO_PENDING) ok = finish(c, &o, until, &count);
        CloseHandle(o.hEvent);
        if (!ok || !count || count > length - offset) return 0;
        offset += count;
    }
    return 1;
}

BwOwnerChannel *bw_owner_listen(const char *owner_sid, const char *update_id) {
    struct bw_principals p = {0};
    BwOwnerChannel *c = NULL;
    PSECURITY_DESCRIPTOR descriptor = NULL;
    wchar_t name[CHANNEL_CAPACITY], sddl[1024];
    if (!bw_principals(&p) || administrator(&p) != 1 || !(c = allocate(owner_sid)) ||
        EqualSid(c->owner, p.administrators) || EqualSid(c->owner, p.system) ||
        !name_for(owner_sid, update_id, name) ||
        FAILED(StringCchPrintfW(sddl, 1024, L"O:BAD:P(A;;FA;;;BA)(A;;FA;;;SY)(A;;0x%x;;;%hs)S:(ML;;NW;;;ME)",
            (unsigned)OWNER_ACCESS, owner_sid)) ||
        !ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, SDDL_REVISION_1, &descriptor, NULL)) goto fail;
    SECURITY_ATTRIBUTES attributes = {sizeof(attributes), descriptor, FALSE};
    c->pipe = CreateNamedPipeW(name,
        PIPE_ACCESS_DUPLEX | FILE_FLAG_FIRST_PIPE_INSTANCE | FILE_FLAG_OVERLAPPED,
        PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT | PIPE_REJECT_REMOTE_CLIENTS,
        1, 4096, 4096, 5000, &attributes);
    if (c->pipe == INVALID_HANDLE_VALUE || !descriptor_ok(c->pipe, c->owner, &p)) goto fail;
    c->server = 1;
    LocalFree(descriptor); bw_free_principals(&p); return c;
fail:
    if (descriptor) LocalFree(descriptor);
    bw_free_principals(&p); bw_owner_close(c); return NULL;
}

/* SECURITY_IDENTIFICATION supplies identity only: this scope cannot act with the
 * client's authority. Restore the administrator before returning to its caller. */
static int identify_owner(BwOwnerChannel *c) {
    HANDLE token = NULL;
    TOKEN_USER *user = NULL;
    SECURITY_IMPERSONATION_LEVEL level;
    TOKEN_ELEVATION elevation;
    DWORD size = 0;
    int ok = 0;
    if (!ImpersonateNamedPipeClient(c->pipe)) return 0;
    if (!OpenThreadToken(GetCurrentThread(), TOKEN_QUERY, TRUE, &token) ||
        !GetTokenInformation(token, TokenImpersonationLevel, &level, sizeof(level), &size) ||
        level != SecurityIdentification ||
        !GetTokenInformation(token, TokenElevation, &elevation, sizeof(elevation), &size) ||
        elevation.TokenIsElevated ||
        GetTokenInformation(token, TokenUser, NULL, 0, &size) ||
        GetLastError() != ERROR_INSUFFICIENT_BUFFER || size < sizeof(TOKEN_USER) || size > 65536) goto done;
    user = HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, size);
    if (!user || !GetTokenInformation(token, TokenUser, user, size, &size) ||
        !IsValidSid(user->User.Sid) || !EqualSid(user->User.Sid, c->owner)) goto done;
    ok = 1;
done:
    if (user) HeapFree(GetProcessHeap(), 0, user);
    if (token) CloseHandle(token);
    /* Continuing with an un-restored thread identity is never admissible. */
    if (!RevertToSelf()) { TerminateProcess(GetCurrentProcess(), 71); ExitProcess(71); }
    return ok;
}

int bw_owner_accept(BwOwnerChannel *c, DWORD timeout_ms) {
    ULONGLONG until;
    OVERLAPPED o = {0};
    DWORD count = 0;
    int ok = 0;
    if (!c || !c->server || c->ready || c->failed || !deadline(timeout_ms, &until)) return 0;
    o.hEvent = CreateEventW(NULL, TRUE, FALSE, NULL);
    if (!o.hEvent) goto done;
    BOOL connected = ConnectNamedPipe(c->pipe, &o);
    if (!connected) {
        DWORD error = GetLastError();
        connected = error == ERROR_PIPE_CONNECTED ||
            (error == ERROR_IO_PENDING && finish(c, &o, until, &count));
    }
    BYTE hello = 0, acknowledged = 0x42;
    if (!connected || !transfer(c, &hello, 1, 0, until) || hello != 0x41 || !identify_owner(c) ||
        !transfer(c, &acknowledged, 1, 1, until)) goto done;
    c->ready = 1; ok = 1;
done:
    if (o.hEvent) CloseHandle(o.hEvent);
    if (!ok) poison(c);
    return ok;
}

BwOwnerChannel *bw_owner_connect(const char *update_id, DWORD timeout_ms) {
    struct bw_principals p = {0};
    BwOwnerChannel *c = NULL;
    LPSTR sid = NULL;
    ULONGLONG until;
    wchar_t name[CHANNEL_CAPACITY];
    if (!deadline(timeout_ms, &until) || !bw_principals(&p) || administrator(&p) != 0 ||
        !ConvertSidToStringSidA(p.user, &sid) || !name_for(sid, update_id, name) || !(c = allocate(sid))) {
        CHANNEL_TRACE("client-principal-or-name", GetLastError()); goto fail;
    }
    /* Exact rights deliberately exclude FILE_CREATE_PIPE_INSTANCE (also named
     * FILE_APPEND_DATA), which GENERIC_WRITE would otherwise confer. */
    c->pipe = CreateFileW(name, OWNER_ACCESS, 0, NULL, OPEN_EXISTING,
        FILE_FLAG_OVERLAPPED | SECURITY_SQOS_PRESENT | SECURITY_IDENTIFICATION | SECURITY_EFFECTIVE_ONLY, NULL);
    if (c->pipe == INVALID_HANDLE_VALUE) { CHANNEL_TRACE("client-open", GetLastError()); goto fail; }
    if (!descriptor_ok(c->pipe, p.user, &p)) { CHANNEL_TRACE("client-descriptor", GetLastError()); goto fail; }
    BYTE hello = 0x41, acknowledged = 0;
    if (!transfer(c, &hello, 1, 1, until)) { CHANNEL_TRACE("client-hello", GetLastError()); goto fail; }
    if (!transfer(c, &acknowledged, 1, 0, until) || acknowledged != 0x42) {
        CHANNEL_TRACE("client-acknowledgement", GetLastError()); goto fail;
    }
    c->ready = 1;
    LocalFree(sid); bw_free_principals(&p); return c;
fail:
    if (sid) LocalFree(sid);
    bw_free_principals(&p); bw_owner_close(c); return NULL;
}

int bw_owner_send(BwOwnerChannel *c, const void *body, size_t length, DWORD timeout_ms) {
    ULONGLONG until;
    if (!c || !c->ready || c->failed) return 0;
    if (!body || !length || length > BW_OWNER_FRAME_LIMIT || !deadline(timeout_ms, &until)) goto fail;
    BYTE header[4];
    DWORD size = (DWORD)length;
    for (unsigned i = 0; i < 4; ++i) header[i] = (BYTE)(size >> ((3U - i) * 8));
    if (!transfer(c, header, 4, 1, until) || !transfer(c, (void *)body, size, 1, until)) goto fail;
    return 1;
fail:
    poison(c); return 0;
}

int bw_owner_receive(BwOwnerChannel *c, void *body, size_t capacity, size_t *length, DWORD timeout_ms) {
    ULONGLONG until;
    if (length) *length = 0;
    if (!c || !c->ready || c->failed) return 0;
    BYTE header[4];
    DWORD size = 0;
    if (!body || !length || !capacity || capacity > BW_OWNER_FRAME_LIMIT || !deadline(timeout_ms, &until) ||
        !transfer(c, header, 4, 0, until)) goto fail;
    for (unsigned i = 0; i < 4; ++i) size |= (DWORD)header[i] << ((3U - i) * 8);
    if (!size || size > capacity || !transfer(c, body, size, 0, until)) goto fail;
    *length = size; return 1;
fail:
    poison(c); return 0;
}

HANDLE bw_owner_peer_exit_handle(BwOwnerChannel *c) {
    ULONG before = 0, after = 0;
    if (!c || !c->server || !c->ready || c->failed ||
        !GetNamedPipeClientProcessId(c->pipe, &before) || !before) return NULL;
    HANDLE process = OpenProcess(SYNCHRONIZE, FALSE, before);
    if (!process) return NULL;
    if (!GetNamedPipeClientProcessId(c->pipe, &after) || before != after ||
        WaitForSingleObject(process, 0) != WAIT_TIMEOUT) {
        CloseHandle(process); return NULL;
    }
    return process;
}
