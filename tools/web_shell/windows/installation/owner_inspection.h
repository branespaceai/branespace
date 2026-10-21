#ifndef BRANESPACE_WINDOWS_INSTALLER_OWNER_INSPECTION_H
#define BRANESPACE_WINDOWS_INSTALLER_OWNER_INSPECTION_H
#include "consumer_registry.h"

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
#endif
