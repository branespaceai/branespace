#ifndef BRANESPACE_WINDOWS_INSTALLER_OWNER_INSPECTION_H
#define BRANESPACE_WINDOWS_INSTALLER_OWNER_INSPECTION_H
#include "consumer_registry.h"
#include "candidate.h"

/* Read-only inspection of one account in the caller's held inventory. The
 * application comes only from that snapshot. No private path, password, command
 * or candidate is accepted. The caller supplies a fresh canonical request UUID.
 * Call on one thread, retaining the snapshot throughout; no request is retried.
 *
 * BW_CONSUMERS_OK proves only an exact public-request digest from the verified
 * account channel, unchanged shared inventory and settled temporary-task cleanup.
 * It neither proves idle/dormant runtime state nor authorizes replacement.
 * A missing usable login is UNAVAILABLE; changed inventory is CHANGED. Uncertain
 * task creation/cleanup is UNSETTLED, even if a valid reply was received.
 * Transport waits share a two-minute budget; cleanup has five additional seconds.
 * Synchronous Windows COM calls themselves have no hard deadline. */
int bw_inspect_registered_owner(const BwConsumerSnapshot *snapshot,
    const char *owner_sid, const char *request_id);
/* Read-only candidate/storage preflight through the same owner protocol. Both
 * the inventory and authenticated candidate (including its payload) must remain
 * retained on this thread. The only additional request field is the installed
 * application's canonical public path; private homes stay under owner control.
 * Success is an observation, not a storage admission, idle reservation, update
 * hold or authorization to replace files. Recheck during update preparation. */
int bw_preflight_registered_owner(const BwConsumerSnapshot *snapshot,
    BwVerifiedCandidate *candidate, const char *owner_sid, const char *request_id);
#endif
