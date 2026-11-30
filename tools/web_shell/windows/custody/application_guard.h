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
 * No acquisition mode clears a hold or proves owner settlement/completion.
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
/* Fresh, inert publication staging uses a separate pending record. Materialized
 * admission consumes the caller's root handle on success or partial acquisition;
 * the caller closes a handle left valid on failure. Publish is one-shot, requires
 * claimed stopped custody, journals exact-object renames without overwrite and
 * retains both trees. It clears no hold and proves no private storage completion. */
int branespace_windows_update_stage(const wchar_t *application, const void *intent,
    DWORD length, BranespaceWindowsUpdateGuard **guard);
const wchar_t *branespace_windows_update_stage_path(BranespaceWindowsUpdateGuard *guard);
int branespace_windows_update_stage_materialized(BranespaceWindowsUpdateGuard *guard, HANDLE *directory);
/* Fresh installation only: the caller retains its newly created empty consumer
 * inventory and authenticated candidate custody. One successful materialization
 * may archive its exact initial-install hold. An update/resume/staging request
 * cannot use this completion path. Failure retains pending/completion evidence
 * for explicit inspection; no failed or uncertain operation is replayed. */
int branespace_windows_initial_complete(BranespaceWindowsUpdateGuard *guard);
/* Flush the existing six-object publication journal before any owner stop.
 * Old entries remain readable/mapped. This grants no write gate or move; claim
 * must later match their exact identities, sizes and last-write times. Failed
 * checkpointing is one-shot and leaves the reservation and partial journal. */
int branespace_windows_update_guard_checkpoint(BranespaceWindowsUpdateGuard *installed,
    BranespaceWindowsUpdateGuard *staged);
int branespace_windows_update_guard_publish(BranespaceWindowsUpdateGuard *installed,
    BranespaceWindowsUpdateGuard *staged);
/* File completion is separate from participant completion. Call only after all
 * private selections are published under their own startup fences. Revalidate
 * the exact installed/retained objects, then archive the publication journal and
 * rename the installed pending record to an update-specific completion receipt.
 * A failure is one-shot: retained evidence is for explicit repair, never replay.
 * The retained old application stays blocked; no private record/task is changed. */
int branespace_windows_update_guard_complete(BranespaceWindowsUpdateGuard *installed,
    BranespaceWindowsUpdateGuard *staged);
/* Explicit installer recovery only, after the coordinator revalidates and
 * settles every original consumer. Rejoin the exact retained publication and
 * reconcile its recorded NTFS objects before any further move. Unknown layouts
 * are refused. Return publication custody without clearing startup holds or
 * performing private storage/selection work. Complete still requires all owner
 * selections; a completed receipt belongs to the separate readback path. */
int branespace_windows_update_recover_files(const wchar_t *application,
    const void *intent, DWORD length, BranespaceWindowsUpdateGuard **installed,
    BranespaceWindowsUpdateGuard **staged);
/* Installer removal custody. Only the coordinated removal owner may create its
 * durable owners-settled record. Resume requires that retained record separately;
 * a generic update reservation alone is never removal authority. These helpers
 * expose no instance path and never retire a registration. */
struct branespace_windows_removal_facts {
    wchar_t application[32768];
    char intent[192];
    DWORD intent_size;
    BY_HANDLE_FILE_INFORMATION root;
};
int branespace_windows_removal_facts(BranespaceWindowsUpdateGuard *guard,
    struct branespace_windows_removal_facts *facts);
int branespace_windows_removal_images(BranespaceWindowsUpdateGuard *guard);
/* Borrowed destination only after image release and verified app absence.
 * The retained pending record still excludes a new install or registration. */
const wchar_t *branespace_windows_removal_application(BranespaceWindowsUpdateGuard *guard);
int branespace_windows_removal_complete(BranespaceWindowsUpdateGuard *guard);
#endif
