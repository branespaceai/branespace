/* Installer-owned all-account preparation and stopped application custody. */
#define _WIN32_WINNT 0x0A00
#include "owner_preparation.h"
#include "application_files.h"
#include "application_guard.h"
#include "extract.h"
#include "../removal/start_menu.h"
#include <string.h>
#include <strsafe.h>

#ifndef BRANESPACE_WINDOWS_INSTALLER
#error All-account update coordination belongs only to the native installer.
#endif

enum phase { INSPECTED, PREPARING, PREPARED, RESERVING, STOPPING, BACKING_UP, HELD, PUBLISHING, PUBLISHED, ADMITTING, ADMITTED, SELECTING, SELECTED, COMPLETING_FILES, FILES_COMPLETED, PUBLISHING_REGISTRATIONS, REGISTRATIONS_PUBLISHED, COMPLETING_PRIVATE, COMPLETED, CANCELLING, CANCELLED };
struct bw_owner_group {
    BwConsumerSnapshot *inventory;
    BwVerifiedCandidate *candidate;
    BwCandidatePublication *publication;
    BwOwnerPreparation **owners;
    BranespaceWindowsUpdateGuard *guard;
    size_t count;
    DWORD thread, intent_size;
    ULONGLONG until;
    wchar_t application[PATH_CAPACITY];
    char intent[192];
    enum phase phase;
    int recovery;
};

static DWORD remaining(ULONGLONG until) {
    ULONGLONG now = GetTickCount64();
    if (now >= until) return 0;
    return until - now < 120000 ? (DWORD)(until - now) : 120000;
}

static int current(BwOwnerGroup *g) {
    return g && g->thread == GetCurrentThreadId() &&
        bw_consumers_current(g->inventory) && bw_candidate_current(g->candidate);
}

void bw_owner_group_release(BwOwnerGroup *g) {
    if (!g || g->thread != GetCurrentThreadId()) return;
    /* EOF is not terminal confirmation. Pre-stop participants cancel themselves;
     * stopped participants keep their journals. No pending record is deleted. */
    for (size_t i = 0; i < g->count; ++i) bw_owner_preparation_release(g->owners[i]);
    if (g->owners) HeapFree(GetProcessHeap(), 0, g->owners);
    if (g->guard) branespace_windows_update_guard_close(g->guard);
    bw_publication_release(g->publication);
    HeapFree(GetProcessHeap(), 0, g);
}

static BwOwnerGroup *open_group(BwConsumerSnapshot *snapshot,
    BwVerifiedCandidate *candidate, const char *id, const char *attempt) {
    size_t count = 0, own = 0;
    const struct bw_consumer *records = bw_consumers_records(snapshot, &count);
    if (!records || count > BW_CONSUMER_LIMIT) return NULL;
    /* Validate the complete frozen inventory before starting any account. It is
     * canonical by SID/registration; repeated registrations cannot be skipped. */
    for (size_t i = 0; i < count; ++i) {
        char raw[BW_CONSUMER_RECORD_LIMIT];
        if (!bw_consumer_encode(&records[i], raw) || strcmp(records[i].state, "active")) return NULL;
        int order = i ? strcmp(records[i-1].sid, records[i].sid) : -1;
        if (order > 0 || (i && !order && strcmp(records[i-1].registration, records[i].registration) >= 0)) return NULL;
        own = order ? 1 : own + 1;
        if (own > 64) return NULL;
    }
    const wchar_t *application = bw_consumers_application(snapshot);
    if (!application || !bw_start_menu_preflight(application)) return NULL;
    BwOwnerGroup *g = HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, sizeof(*g));
    if (!g) return NULL;
    g->inventory = snapshot; g->candidate = candidate; g->thread = GetCurrentThreadId();
    g->recovery = attempt != NULL;
    if (FAILED(StringCchCopyW(g->application, PATH_CAPACITY, application))) goto failed;
    if (!bw_owner_preparation_intent(snapshot, candidate, id, g->intent, &g->intent_size) || !current(g)) goto failed;
    if (count) {
        g->owners = HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, count * sizeof(*g->owners));
        if (!g->owners) goto failed;
    }
    /* Stage verified files before asking any ordinary account to wait on its
     * channel. Slow storage uses the archive limit, never an owner's time. */
    if (!g->recovery) {
        g->publication = bw_publication_prepare(candidate, bw_consumers_application(snapshot),
            g->intent, g->intent_size, BW_EXTRACT_MAX_MS);
        if (!g->publication || !current(g)) goto failed;
    }
    g->until = GetTickCount64() + 120000;
    for (size_t i = 0; i < count; ++i) {
        if (i && !strcmp(records[i-1].sid, records[i].sid)) continue;
        BwOwnerPreparation *owner = attempt ?
            bw_owner_recovery_open(snapshot, candidate, records[i].sid, id, attempt, remaining(g->until)) :
            bw_owner_preparation_open(snapshot, candidate, records[i].sid, id, remaining(g->until));
        if (!owner) goto failed;
        g->owners[g->count++] = owner;
    }
    if (!current(g)) goto failed;
    return g;
failed:
    bw_owner_group_release(g);
    return NULL;
}

BwOwnerGroup *bw_owner_group_open(BwConsumerSnapshot *snapshot,
    BwVerifiedCandidate *candidate, const char *id) {
    return open_group(snapshot, candidate, id, NULL);
}

BwOwnerGroup *bw_owner_group_recover(BwConsumerSnapshot *snapshot,
    BwVerifiedCandidate *candidate, const char *id, const char *attempt) {
    return attempt && id && strcmp(attempt, id) ? open_group(snapshot, candidate, id, attempt) : NULL;
}

int bw_owner_group_prepare(BwOwnerGroup *g) {
    if (!g || g->phase != INSPECTED || !remaining(g->until) || !current(g)) return 0;
    g->phase = PREPARING; /* One attempt; uncertainty cannot repeat preparation. */
    for (size_t i = 0; i < g->count; ++i) {
        char intent[192]; DWORD size = 0;
        if (!bw_owner_preparation_prepare(g->owners[i], remaining(g->until)) ||
            !bw_owner_preparation_reservation(g->owners[i], intent, &size) ||
            size != g->intent_size || memcmp(intent, g->intent, size)) return 0;
    }
    if (!current(g)) return 0;
    g->phase = PREPARED;
    return 1;
}

int bw_owner_group_cancel(BwOwnerGroup *g) {
    if (!g || g->thread != GetCurrentThreadId() || g->recovery ||
        (g->phase != INSPECTED && g->phase != PREPARING && g->phase != PREPARED)) return 0;
    g->phase = CANCELLING;
    int settled = 1;
    ULONGLONG until = GetTickCount64() + 35000;
    /* Try every reversible participant even when another reply is uncertain.
     * Neither uncertainty nor EOF can become confirmed group cancellation. */
    for (size_t i = 0; i < g->count; ++i)
        if (!bw_owner_preparation_cancel(g->owners[i], remaining(until))) settled = 0;
    if (settled) g->phase = CANCELLED;
    return settled;
}

static int keep_backup_peers(void *context, BwOwnerPreparation *active) {
    BwOwnerGroup *g = context;
    if (!g || g->phase != BACKING_UP || !current(g)) return 0;
    ULONGLONG until = GetTickCount64() + 10000;
    for (size_t i = 0; i < g->count; ++i)
        if (g->owners[i] != active && !bw_owner_preparation_hold(g->owners[i], remaining(until))) return 0;
    return current(g);
}

int bw_owner_group_stop(BwOwnerGroup *g) {
    if (!g || g->phase != PREPARED || !remaining(g->until) || !current(g)) return 0;
    /* Recheck each participant's live binding before publishing the common
     * record. Loss after this point retains the hold; it cannot authorize retry. */
    for (size_t i = 0; i < g->count; ++i) {
        char intent[192]; DWORD size = 0;
        if (!bw_owner_preparation_reservation(g->owners[i], intent, &size) ||
            size != g->intent_size || memcmp(intent, g->intent, size)) return 0;
    }
    if (!current(g)) return 0;
    if (!remaining(g->until)) return 0;
    g->phase = RESERVING;
    if (!g->recovery && branespace_windows_update_guard(bw_consumers_application(g->inventory),
        g->intent, g->intent_size, BRANESPACE_GUARD_RESERVE, &g->guard) != BRANESPACE_GUARD_OK) return 0;
    if (!g->recovery && !bw_publication_checkpoint(g->publication, g->candidate, g->guard)) return 0;
    g->phase = STOPPING;
    for (size_t i = 0; i < g->count; ++i)
        if (!bw_owner_preparation_stop(g->owners[i], remaining(g->until))) return 0;
    if (!current(g) || (!g->recovery && branespace_windows_update_guard_claim(g->guard) != BRANESPACE_GUARD_OK) || !current(g)) return 0;
    g->phase = BACKING_UP;
    for (size_t i = 0; i < g->count; ++i)
        if (!bw_owner_preparation_backup(g->owners[i], keep_backup_peers, g)) return 0;
    if (!current(g)) return 0;
    g->phase = HELD;
    return 1;
}

int bw_owner_group_ready(BwOwnerGroup *g) {
    return g && g->phase == HELD && current(g);
}

int bw_owner_group_publish(BwOwnerGroup *g) {
    if (!g || g->phase != HELD || !current(g)) return 0;
    g->phase = PUBLISHING;
    if (g->recovery) {
        /* Every original owner now holds fresh private locks and verified backup
         * evidence. The native journal separately proves any remaining moves. */
        g->publication = bw_publication_recover(g->candidate, bw_consumers_application(g->inventory),
            g->intent, g->intent_size, &g->guard);
        if (!g->publication) return 0;
    } else if (!bw_publication_place(g->publication, g->candidate, g->guard, g->intent, g->intent_size)) return 0;
    if (!current(g)) return 0;
    g->phase = PUBLISHED;
    return 1;
}

int bw_owner_group_admit(BwOwnerGroup *g) {
    if (!g || g->phase != PUBLISHED || !current(g)) return 0;
    g->phase = ADMITTING;
    /* One shared observation budget for this phase; expiration preserves the
     * pending hold and any uncertain admission, never retries or kills owners. */
    ULONGLONG until = GetTickCount64() + 120000;
    for (size_t i = 0; i < g->count; ++i)
        if (!bw_owner_preparation_admit(g->owners[i], remaining(until))) return 0;
    if (!current(g)) return 0;
    g->phase = ADMITTED;
    return 1;
}

int bw_owner_group_select(BwOwnerGroup *g) {
    if (!g || g->phase != ADMITTED || !current(g)) return 0;
    g->phase = SELECTING;
    ULONGLONG until = GetTickCount64() + 120000;
    for (size_t i = 0; i < g->count; ++i)
        if (!bw_owner_preparation_select(g->owners[i], remaining(until))) return 0;
    if (!current(g)) return 0;
    g->phase = SELECTED;
    return 1;
}

int bw_owner_group_complete_files(BwOwnerGroup *g) {
    if (!g || g->phase != SELECTED || !current(g)) return 0;
    g->phase = COMPLETING_FILES;
    if (!bw_publication_complete(g->publication, g->candidate, g->guard) || !current(g)) return 0;
    g->phase = FILES_COMPLETED;
    return 1;
}

int bw_owner_group_publish_registrations(BwOwnerGroup *g) {
    if (!g || g->phase != FILES_COMPLETED || !current(g)) return 0;
    g->phase = PUBLISHING_REGISTRATIONS;
    /* Each ordinary native CAS needs the registry lock and its record handle.
     * Release only after all selected replies and protected file completion. */
    if (bw_consumers_thaw(g->inventory) != BW_CONSUMERS_OK) return 0;
    ULONGLONG until = GetTickCount64() + 120000;
    for (size_t i = 0; i < g->count; ++i)
        if (!bw_owner_preparation_publish(g->owners[i], remaining(until))) return 0;
    if (!bw_consumers_thawed(g->inventory) || !bw_candidate_current(g->candidate)) return 0;
    g->phase = REGISTRATIONS_PUBLISHED;
    return 1;
}

int bw_owner_group_complete(BwOwnerGroup *g) {
    if (!g || g->thread != GetCurrentThreadId() || g->phase != REGISTRATIONS_PUBLISHED ||
        !bw_consumers_thawed(g->inventory) || !bw_candidate_current(g->candidate)) return 0;
    g->phase = COMPLETING_PRIVATE;
    if (!bw_publication_allow_runtime(g->publication, g->candidate, &g->guard)) return 0;
    ULONGLONG until = GetTickCount64() + 120000;
    for (size_t i = 0; i < g->count; ++i)
        if (!bw_owner_preparation_complete(g->owners[i], remaining(until))) return 0;
    if (!bw_consumers_thawed(g->inventory) || !bw_candidate_current(g->candidate)) return 0;
    if (!bw_start_menu_publish(g->application)) return 0;
    g->phase = COMPLETED;
    return 1;
}
