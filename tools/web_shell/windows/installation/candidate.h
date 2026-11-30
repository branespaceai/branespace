#ifndef BRANESPACE_WINDOWS_VERIFIED_CANDIDATE_H
#define BRANESPACE_WINDOWS_VERIFIED_CANDIDATE_H
#include "payload.h"
#include "application_guard.h"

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
/* One native first installation. The already verified payload stays borrowed.
 * Reserve an absent protected destination, create/freeze an empty inventory,
 * materialize and authenticate files, then archive the initial reservation.
 * Returns BRANESPACE_GUARD_OK only after successful completion and closure.
 * Existing or interrupted state is retained and refused. No instance, Python
 * entrypoint, account task, database or browser authority is created. */
int bw_initial_install(BwVerifiedPayload *payload, const wchar_t *application,
    const char *request_id, DWORD timeout_ms);
/* Data-only second materialization leaves the original candidate available to
 * ordinary update workers. Prepare it before stopping any installed instance.
 * The original candidate/payload stay borrowed and current until release.
 * Place requires claimed native custody and grants no storage/restart authority. */
typedef struct bw_candidate_publication BwCandidatePublication;
BwCandidatePublication *bw_publication_prepare(BwVerifiedCandidate *worker,
    const wchar_t *installed, const void *intent, DWORD length, DWORD timeout_ms);
/* Recovery is allowed only after every original owner acquired fresh custody
 * and verified retained backups. The original journal proves object identities;
 * the freshly authenticated worker binds the original payload and selection. */
BwCandidatePublication *bw_publication_recover(BwVerifiedCandidate *worker,
    const wchar_t *application, const void *intent, DWORD length,
    BranespaceWindowsUpdateGuard **installed);
/* Checkpoint the verified original/staged objects before owner stop. */
int bw_publication_checkpoint(BwCandidatePublication *publication, BwVerifiedCandidate *worker,
    BranespaceWindowsUpdateGuard *installed);
int bw_publication_place(BwCandidatePublication *publication, BwVerifiedCandidate *worker,
    BranespaceWindowsUpdateGuard *installed, const void *intent, DWORD length);
/* After all private selections are fenced, publish the native file receipt.
 * This releases no private journal and does not complete/restart an instance. */
int bw_publication_complete(BwCandidatePublication *publication, BwVerifiedCandidate *worker,
    BranespaceWindowsUpdateGuard *installed);
/* Release completed application image gates before ordinary-account restart.
 * No pending/private record is removed; each close is attempted only once. */
int bw_publication_allow_runtime(BwCandidatePublication *publication, BwVerifiedCandidate *worker,
    BranespaceWindowsUpdateGuard **installed);
void bw_publication_release(BwCandidatePublication *publication);
#endif
