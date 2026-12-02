#ifndef BRANESPACE_WINDOWS_OWNER_PREPARATION_H
#define BRANESPACE_WINDOWS_OWNER_PREPARATION_H
#include "candidate.h"
#include "consumer_registry.h"

/* The installer retains candidate and full inventory for this object's lifetime.
 * Prepare every account before reserving the application or requesting stop.
 * Reservation bytes are common across those owners; they grant no mutation.
 * Stopped readiness retains private custody, never file replacement authority.
 * Releasing handles never stops or removes an unconfirmed participant task. */
/* Inert common reservation derived from the live candidate and inventory,
 * including an empty inventory. Returned bytes grant no operational custody. */
int bw_owner_preparation_intent(const BwConsumerSnapshot *snapshot, BwVerifiedCandidate *candidate,
    const char *update_id, char body[192], DWORD *length);
typedef struct bw_owner_preparation BwOwnerPreparation;
BwOwnerPreparation *bw_owner_preparation_open(const BwConsumerSnapshot *snapshot,
    BwVerifiedCandidate *candidate, const char *owner_sid, const char *update_id, DWORD timeout_ms);
/* Original update request with a fresh authenticated temporary participant.
 * The ordinary owner must prove its retained intent and acquire new custody. */
BwOwnerPreparation *bw_owner_recovery_open(const BwConsumerSnapshot *snapshot,
    BwVerifiedCandidate *candidate, const char *owner_sid, const char *update_id,
    const char *attempt_id, DWORD timeout_ms);
int bw_owner_preparation_prepare(BwOwnerPreparation *owner, DWORD timeout_ms);
int bw_owner_preparation_reservation(BwOwnerPreparation *owner, char body[192], DWORD *length);
int bw_owner_preparation_stop(BwOwnerPreparation *owner, DWORD timeout_ms);
/* Backup waits accept only bound liveness frames. The callback keeps the other
 * stopped accounts alive; it grants no backup, admission or replacement proof. */
int bw_owner_preparation_hold(BwOwnerPreparation *owner, DWORD timeout_ms);
int bw_owner_preparation_backup(BwOwnerPreparation *owner,
    int (*keep_peers)(void *, BwOwnerPreparation *), void *context);
int bw_owner_preparation_admit(BwOwnerPreparation *owner, DWORD timeout_ms);
int bw_owner_preparation_select(BwOwnerPreparation *owner, DWORD timeout_ms);
int bw_owner_preparation_publish(BwOwnerPreparation *owner, DWORD timeout_ms);
int bw_owner_preparation_complete(BwOwnerPreparation *owner, DWORD timeout_ms);
int bw_owner_preparation_cancel(BwOwnerPreparation *owner, DWORD timeout_ms);
void bw_owner_preparation_release(BwOwnerPreparation *owner);

/* One installer transaction retains all account participants and their common
 * reservation. The caller retains the borrowed candidate and inventory. Every
 * account is inspected/prepared before a reservation or stop. Stop succeeds
 * only after all accounts confirm, both native image gates are claimed, and
 * every required private backup is captured and verified before publication.
 * Normal open stages the second inert candidate under the archive's time limit
 * before starting any account. Recovery uses its original staged files.
 * Channel waits during open/prepare/stop then share two minutes; synchronous native
 * calls, including COM, are not preemptible. Backup has a separate two-minute
 * idle wait renewed only by exact liveness frames, not a total archive-size limit.
 * Publish moves the held new files into place and retains the old tree. Failure
 * retains both pending holds and its rename journal for explicit repair.
 * After publication, Admit asks every ordinary participant to admit only its
 * inspected selected-storage scope. Select then publishes private release
 * selections only after every account admitted storage. Failure retains all
 * holds; these calls never update public records, restart or clear the hold.
 * Cancellation is possible only before the reservation attempt. Release never
 * reports completion or removes an unconfirmed participant task. */
typedef struct bw_owner_group BwOwnerGroup;
BwOwnerGroup *bw_owner_group_open(BwConsumerSnapshot *snapshot,
    BwVerifiedCandidate *candidate, const char *update_id);
/* Explicit pre-receipt repair: keep the original update/selection, use a new
 * transport attempt, acquire every private owner before continuing file moves.
 * It verifies retained backups and cannot cancel the existing reservation. */
BwOwnerGroup *bw_owner_group_recover(BwConsumerSnapshot *snapshot,
    BwVerifiedCandidate *candidate, const char *update_id, const char *attempt_id);
int bw_owner_group_prepare(BwOwnerGroup *group);
int bw_owner_group_stop(BwOwnerGroup *group);
int bw_owner_group_publish(BwOwnerGroup *group);
int bw_owner_group_admit(BwOwnerGroup *group);
int bw_owner_group_select(BwOwnerGroup *group);
/* Separate file completion after every selected reply. Private startup journals
 * and the public inventory lease remain held; no instance is started/completed. */
int bw_owner_group_complete_files(BwOwnerGroup *group);
/* Release public inventory custody and ask each retained account for exact CAS.
 * Private journals still exclude startup; no task/instance is completed here. */
int bw_owner_group_publish_registrations(BwOwnerGroup *group);
/* Complete private registrations and settle/remove exact participant tasks.
 * Unconfirmed completion is never replayed or converted to cancellation. */
int bw_owner_group_complete(BwOwnerGroup *group);
int bw_owner_group_cancel(BwOwnerGroup *group);
int bw_owner_group_ready(BwOwnerGroup *group);
void bw_owner_group_release(BwOwnerGroup *group);
/* One ordinary account's removal, using the installed native entry. All
 * accounts must prepare before the caller reserves removal and thaws inventory.
 * Retire requires thawed records so exact ordinary-account CAS can proceed;
 * the child independently requires the protected intent. It removes only that
 * account's startup records, never application or instance files. Terminal
 * confirmation includes private-child exit and exact temporary-task cleanup. */
typedef struct bw_owner_removal BwOwnerRemoval;
int bw_owner_removal_intent(const BwConsumerSnapshot *snapshot, const char *operation,
    char body[192], DWORD *length);
BwOwnerRemoval *bw_owner_removal_open(const BwConsumerSnapshot *snapshot,
    const char *owner_sid, const char *operation, DWORD timeout_ms);
int bw_owner_removal_prepare(BwOwnerRemoval *owner, DWORD timeout_ms);
int bw_owner_removal_reservation(BwOwnerRemoval *owner, char body[192], DWORD *length);
int bw_owner_removal_retire(BwOwnerRemoval *owner, DWORD timeout_ms);
int bw_owner_removal_cancel(BwOwnerRemoval *owner, DWORD timeout_ms);
void bw_owner_removal_release(BwOwnerRemoval *owner);
/* All accounts prepare before reservation/retirement. Successful Retire retains
 * a fresh empty registry and exclusive native application custody; it does not
 * delete any file or clear the pending hold. Failures after reservation require
 * explicit repair and cannot be cancelled/replayed. Caller retains inventory. */
typedef struct bw_removal_group BwRemovalGroup;
BwRemovalGroup *bw_removal_group_open(BwConsumerSnapshot *inventory, const char *operation);
int bw_removal_group_prepare(BwRemovalGroup *group);
int bw_removal_group_cancel(BwRemovalGroup *group);
int bw_removal_group_retire(BwRemovalGroup *group);
/* One-time transfer after every account has retired and exclusive image custody
 * is held. The recipient owns both handles and must retain an owners-settled
 * recovery record before removing files. Release alone never clears the hold. */
int bw_removal_group_take_files(BwRemovalGroup *group, BranespaceWindowsUpdateGuard **guard,
    BwConsumerSnapshot **empty);
void bw_removal_group_release(BwRemovalGroup *group);
#endif
