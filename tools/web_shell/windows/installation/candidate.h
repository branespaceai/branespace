#ifndef BRANESPACE_WINDOWS_VERIFIED_CANDIDATE_H
#define BRANESPACE_WINDOWS_VERIFIED_CANDIDATE_H
#include "payload.h"

/* Native owner of a freshly materialized, authenticated candidate. There is no
 * admission API for an existing directory. The caller retains payload custody
 * throughout this object's lifetime, on the creating thread. Failed output is
 * retained, never silently retried or promoted into an admitted candidate.
 * Successful admission binds the exact compatibility record and native publisher
 * for both Branespace entrypoints. It grants no private-data access, task launch,
 * release qualification, storage admission or replacement authority. */
typedef struct bw_verified_candidate BwVerifiedCandidate;
BwVerifiedCandidate *bw_candidate_prepare(BwVerifiedPayload *payload,
    const wchar_t *destination, DWORD timeout_ms);
int bw_candidate_current(BwVerifiedCandidate *candidate);
/* Borrowed canonical path, valid only with the live current candidate. */
const wchar_t *bw_candidate_application(BwVerifiedCandidate *candidate);
int bw_candidate_selection_digests(BwVerifiedCandidate *candidate, char archive[65], char compatibility[65]);
void bw_candidate_release(BwVerifiedCandidate *candidate);
#endif
