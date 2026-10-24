#ifndef BRANESPACE_WINDOWS_APPLICATION_FILES_H
#define BRANESPACE_WINDOWS_APPLICATION_FILES_H
#include <windows.h>
#include <stddef.h>
#define PATH_CAPACITY 32768
#define MAX_COMPONENTS 256
#define FILE_READ_PROFILE 0x120089UL
#define FILE_EXECUTE_PROFILE 0x1200A9UL
#define FILE_FULL_PROFILE 0x1F01FFUL
#ifdef BRANESPACE_LEASE_TEST_TRACE
#include <stdio.h>
#define REJECT() do { fprintf(stderr, "custody_probe_failure_line=%d\n", __LINE__); goto done; } while (0)
#else
#define REJECT() do { goto done; } while (0)
#endif
/* Internal native custody facts, shared by application and inventory owners. */
struct bw_principals { PSID user, administrators, system, users, servicing; void *token_user; };
void bw_free_principals(struct bw_principals *p);
int bw_principals(struct bw_principals *p);
int bw_access_profile(HANDLE handle, const struct bw_principals *p, int profile, int directory);
int bw_facts(HANDLE handle, int directory);
HANDLE bw_open_path(const wchar_t *path, int directory);
int bw_local_ntfs(HANDLE root, const wchar_t *drive);
int bw_normal_path(const wchar_t *input, wchar_t *output);
int bw_canonical(HANDLE handle, wchar_t *path);
/* Only for already canonical absolute application paths. */
int bw_disjoint_applications(const wchar_t *first, const wchar_t *second);
struct bw_namespace {
    HANDLE ancestors[MAX_COMPONENTS], app;
    size_t count;
    wchar_t application[PATH_CAPACITY], marker[PATH_CAPACITY];
};
int bw_namespace_open(const wchar_t *application, const struct bw_principals *identities,
                      struct bw_namespace *space, int allow_absent);
int bw_namespace_close(struct bw_namespace *space);
/* Private installer custody implementation shared by publication and recovery.
 * Runtime builds retain no mutation declarations or recovery implementation. */
#ifdef BRANESPACE_WINDOWS_INSTALLER
#include "application_guard.h"
struct branespace_windows_update_guard {
    struct bw_namespace space;
    HANDLE images[2], record, journal;
    BranespaceWindowsUpdateGuard *retained;
    BY_HANDLE_FILE_INFORMATION root, entries[2];
    enum branespace_windows_guard_mode mode;
    int claimed, materialized, publishing, checkpointed;
    int completion_started, journal_archived;
    BYTE intent[4096];
    DWORD length;
    LONG claimable;
};
HANDLE bw_guard_open(const wchar_t *, DWORD, DWORD, DWORD, SECURITY_ATTRIBUTES *);
int bw_guard_record(HANDLE, const struct bw_principals *, const void *, DWORD);
int bw_publication_identity(const void *, DWORD, char [37]);
int bw_publication_path(const wchar_t *, const char *, const wchar_t *, wchar_t [PATH_CAPACITY]);
int bw_same_object(const BY_HANDLE_FILE_INFORMATION *, const BY_HANDLE_FILE_INFORMATION *);
int bw_publication_step(HANDLE, const char *);
int bw_publication_rename(HANDLE, const wchar_t *);
#endif
#endif
