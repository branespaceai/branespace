#ifndef BRANESPACE_WINDOWS_APPLICATION_GUARD_H
#define BRANESPACE_WINDOWS_APPLICATION_GUARD_H
#include <windows.h>

/* Installer-only operational custody. The owning installer must authenticate
 * the candidate and settle all consumers before beginning this phase.
 * Closing this object never removes the pending record. Resume only rejoins an
 * exact retained request; it neither repeats replacement nor proves completion.
 * No instance, database or user process is opened by these operations. */
typedef struct branespace_windows_update_guard BranespaceWindowsUpdateGuard;
#define BRANESPACE_GUARD_OK 0
#define BRANESPACE_GUARD_INVALID 71
#define BRANESPACE_GUARD_BUSY 75
#define BRANESPACE_GUARD_REVIEW 76
int branespace_windows_update_guard(const wchar_t *application,
    const void *intent, DWORD length, int resume, BranespaceWindowsUpdateGuard **guard);
int branespace_windows_update_guard_close(BranespaceWindowsUpdateGuard *guard);
#endif
