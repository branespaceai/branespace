#ifndef BRANESPACE_WINDOWS_APPLICATION_GUARD_H
#define BRANESPACE_WINDOWS_APPLICATION_GUARD_H
#include <windows.h>

/* Installer-only operational custody. The owning installer must authenticate
 * the candidate and settle all consumers before claiming replacement custody.
 * Initial mode requires an absent application and creates its hold before any
 * candidate is published. Existing applications require ordinary update mode.
 * Closing this object never removes the pending record. Resume only rejoins an
 * exact retained request; it neither repeats replacement nor proves completion.
 * Reserve mode publishes the durable startup hold while old images remain
 * mapped; it grants no image-write custody. The coordinator must retain private
 * resources and confirm ordinary supervisor retirement before claim. A failed
 * claim is one-shot and keeps the record and any partial custody until close.
 * No mode clears a hold or proves owner settlement/replacement completion.
 * No instance, database or user process is opened by these operations. */
typedef struct branespace_windows_update_guard BranespaceWindowsUpdateGuard;
#define BRANESPACE_GUARD_OK 0
#define BRANESPACE_GUARD_INVALID 71
#define BRANESPACE_GUARD_BUSY 75
#define BRANESPACE_GUARD_REVIEW 76
enum branespace_windows_guard_mode {
    BRANESPACE_GUARD_BEGIN, BRANESPACE_GUARD_RESUME, BRANESPACE_GUARD_INITIAL,
    BRANESPACE_GUARD_RESERVE
};
int branespace_windows_update_guard(const wchar_t *application,
    const void *intent, DWORD length, enum branespace_windows_guard_mode mode, BranespaceWindowsUpdateGuard **guard);
int branespace_windows_update_guard_claim(BranespaceWindowsUpdateGuard *guard);
int branespace_windows_update_guard_close(BranespaceWindowsUpdateGuard *guard);
#endif
