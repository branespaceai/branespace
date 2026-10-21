#ifndef BRANESPACE_WINDOWS_OWNER_PREPARATION_H
#define BRANESPACE_WINDOWS_OWNER_PREPARATION_H
#include "candidate.h"
#include "consumer_registry.h"

/* The installer retains candidate and full inventory for this object's lifetime.
 * Prepare every account before reserving the application or requesting stop.
 * Reservation bytes are common across those owners; they grant no mutation.
 * Stopped readiness retains private custody, never file replacement authority.
 * Releasing handles never stops or removes an unconfirmed participant task. */
typedef struct bw_owner_preparation BwOwnerPreparation;
BwOwnerPreparation *bw_owner_preparation_open(const BwConsumerSnapshot *snapshot,
    BwVerifiedCandidate *candidate, const char *owner_sid, const char *update_id);
int bw_owner_preparation_prepare(BwOwnerPreparation *owner);
int bw_owner_preparation_reservation(BwOwnerPreparation *owner, char body[192], DWORD *length);
int bw_owner_preparation_stop(BwOwnerPreparation *owner);
int bw_owner_preparation_cancel(BwOwnerPreparation *owner);
void bw_owner_preparation_release(BwOwnerPreparation *owner);
#endif
