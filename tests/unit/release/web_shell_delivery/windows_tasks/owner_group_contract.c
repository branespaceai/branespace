/* Closed-state regression for the native all-account coordinator. Real record
 * validation and allocation; participant/guard effects and time are substituted. */
#define _WIN32_WINNT 0x0A00
#include <windows.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
static ULONGLONG clock_now;
static ULONGLONG fixture_clock(void) { return clock_now; }
#define GetTickCount64 fixture_clock
#include "owner_group.c"
#undef GetTickCount64

struct bw_consumer_snapshot { struct bw_consumer records[65]; size_t count; };
struct bw_verified_candidate { int unused; };
struct bw_candidate_publication { int unused; };
struct bw_owner_preparation { int number, state; };
static struct bw_consumer_snapshot snapshot;
static struct bw_verified_candidate candidate;
static struct bw_candidate_publication publication;
static struct bw_owner_preparation owners[2];
static BranespaceWindowsUpdateGuard guard;
static const wchar_t app[] = L"C:\\Program Files\\BranespaceFixture";
static const char id[] = "b9e6149a-8324-4fab-aa59-037e3fe1a955";
static const char body[] = "branespace.windows_package_reservation.v1\nb9e6149a-8324-4fab-aa59-037e3fe1a955\n0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef\n";
static unsigned opens, prepares, stops, cancels, releases, reservations, claims, closes;
static int bad_open, bad_prepare, bad_binding, bad_stop, bad_cancel, bad_reserve, bad_claim;
static int stale, stale_on_stop, marker, guarded, bad_stage, bad_publish;
static unsigned stages, checkpoints, publications, stage_releases, admissions;
static int bad_admit, bad_select;
static unsigned selections, completions;
static int bad_completion, thawed, bad_thaw, bad_record;
static unsigned thaws, record_publications, private_completions;
static int bad_private_completion, bad_allow_runtime;
static unsigned runtime_allowed;
static unsigned menu_preflights, menu_publications;
static int bad_menu_preflight, bad_menu_publish;
static DWORD stage_delay, prepare_delay, stop_delay, backup_delay, budgets[2];
static unsigned backups, holds;
static int bad_backup, bad_hold, recovering, bad_checkpoint;
static const char *scenario;

static void check(int result, const char *message) {
    if (!result) { fprintf(stderr, "owner-group-contract %s: %s\n", scenario, message); exit(1); }
}
static void reset(const char *name) {
    scenario = name; clock_now = 1000; recovering = bad_checkpoint = 0;
    backups = holds = backup_delay = stage_delay = 0; stop_delay = 5; bad_backup = bad_hold = 0;
    memset(&snapshot, 0, sizeof(snapshot)); memset(owners, 0, sizeof(owners));
    opens = prepares = stops = cancels = releases = reservations = claims = closes = 0;
    bad_open = bad_prepare = bad_binding = bad_stop = bad_cancel = bad_reserve = bad_claim = 0;
    stale = stale_on_stop = marker = guarded = bad_stage = bad_publish = 0; prepare_delay = 5;
    stages = checkpoints = publications = stage_releases = admissions = selections = completions = 0;
    bad_admit = bad_select = bad_completion = thawed = bad_thaw = bad_record = 0;
    thaws = record_publications = private_completions = 0;
    bad_private_completion = bad_allow_runtime = 0; runtime_allowed = 0;
    menu_preflights = menu_publications = 0;
    bad_menu_preflight = bad_menu_publish = 0;
    snapshot.count = 3;
    for (unsigned i = 0; i < 3; ++i) {
        struct bw_consumer *r = &snapshot.records[i];
        snprintf(r->sid, sizeof(r->sid), "S-1-5-21-123-456-789-%u", i < 2 ? 1001U : 1002U);
        snprintf(r->registration, sizeof(r->registration), "ai.branespace.desktop.%024x", i);
        memcpy(r->installation, id, sizeof(id));
        memset(r->selection_sha256, 'a', 64); memset(r->definition_sha256, 'b', 64);
        memcpy(r->state, "active", 7);
    }
}
const struct bw_consumer *bw_consumers_records(const BwConsumerSnapshot *s, size_t *count) {
    check(s == &snapshot, "foreign inventory"); *count = s->count; return s->records;
}
const wchar_t *bw_consumers_application(const BwConsumerSnapshot *s) {
    check(s == &snapshot, "foreign application"); return thawed ? NULL : app;
}
int bw_start_menu_preflight(const wchar_t *application) {
    check(application && !wcscmp(application, app) && !opens && !stages && !menu_preflights,
        "Start menu preflight used the wrong path or ran after preparation");
    ++menu_preflights; return !bad_menu_preflight;
}
int bw_start_menu_publish(const wchar_t *application) {
    check(application && !wcscmp(application, app) && menu_preflights == 1 && !menu_publications &&
        thawed && !guarded && runtime_allowed == 1 && private_completions == opens && !bad_private_completion,
        "Start menu publication lost the application path, ran early or repeated");
    ++menu_publications; return !bad_menu_publish;
}
int bw_consumers_current(const BwConsumerSnapshot *s) {
    check(s == &snapshot, "foreign inventory currentness"); return !stale && !thawed;
}
int bw_consumers_thaw(BwConsumerSnapshot *s) {
    check(s == &snapshot && !thaws && completions == 1 && !marker && guarded && !stale,
        "public thaw before protected completion or repeated");
    ++thaws;
    if (bad_thaw) return BW_CONSUMERS_UNAVAILABLE;
    thawed = 1; return BW_CONSUMERS_OK;
}
int bw_consumers_thawed(const BwConsumerSnapshot *s) {
    check(s == &snapshot, "foreign thawed inventory"); return thawed;
}
int bw_owner_preparation_publish(BwOwnerPreparation *o, DWORD timeout) {
    check(thawed && o->state == 7 && timeout && timeout <= 120000 && guarded && !marker,
        "public record publication before completion/thaw or selected reply");
    ++record_publications; o->state = 2;
    if (bad_record == o->number) return 0;
    o->state = 8; return 1;
}
int bw_owner_preparation_complete(BwOwnerPreparation *o, DWORD timeout) {
    check(thawed && o->state == 8 && record_publications == opens && !bad_record &&
        timeout && timeout <= 120000 && !guarded && runtime_allowed == 1 && !marker,
        "private completion before every public publication or outside custody");
    ++private_completions; o->state = 2;
    if (bad_private_completion == o->number) return 0;
    o->state = 4; return 1;
}
int bw_candidate_current(BwVerifiedCandidate *c) {
    check(c == &candidate, "foreign candidate"); return !stale;
}
BwCandidatePublication *bw_publication_prepare(BwVerifiedCandidate *c, const wchar_t *application,
    const void *intent, DWORD length, DWORD timeout) {
    check(c == &candidate && !wcscmp(application, app) && length == sizeof(body)-1 &&
        !memcmp(intent, body, length) && !prepares && !marker && !stages, "staging order/binding");
    ++stages;
    clock_now += stage_delay;
    return bad_stage || timeout < stage_delay ? NULL : &publication;
}
int bw_publication_checkpoint(BwCandidatePublication *p, BwVerifiedCandidate *c,
    BranespaceWindowsUpdateGuard *held) {
    check(p == &publication && c == &candidate && held == &guard && marker && guarded &&
        !recovering && !stops && !claims && !checkpoints, "checkpoint after stop/claim or without reservation");
    ++checkpoints; return !bad_checkpoint;
}
int bw_publication_place(BwCandidatePublication *p, BwVerifiedCandidate *c,
    BranespaceWindowsUpdateGuard *held, const void *intent, DWORD length) {
    check(p == &publication && c == &candidate && held == &guard && marker && guarded && claims == 1 &&
        length == sizeof(body)-1 && !memcmp(intent, body, length) && !publications, "publication before custody/replay");
    for (unsigned i = 0; i < opens; ++i) check(owners[i].state == 9, "publication before backed-up owner");
    ++publications; return !bad_publish;
}
int bw_publication_complete(BwCandidatePublication *p, BwVerifiedCandidate *c,
    BranespaceWindowsUpdateGuard *held) {
    check(p == &publication && c == &candidate && held == &guard && marker && guarded &&
        selections == opens && !bad_select && !completions, "completion before all selected or replay");
    for (unsigned i = 0; i < opens; ++i) check(owners[i].state == 7, "completion before selected owner");
    ++completions;
    if (bad_completion) return 0;
    marker = 0;
    return 1;
}
int bw_publication_allow_runtime(BwCandidatePublication *p, BwVerifiedCandidate *c,
    BranespaceWindowsUpdateGuard **held) {
    check(p == &publication && c == &candidate && *held == &guard && !marker && guarded &&
        !runtime_allowed && record_publications == opens && !bad_record,
        "runtime enabled before completion/publication or repeated");
    ++runtime_allowed;
    BranespaceWindowsUpdateGuard *owned = *held; *held = NULL;
    check(branespace_windows_update_guard_close(owned) == BRANESPACE_GUARD_OK, "guard close");
    return !bad_allow_runtime;
}
void bw_publication_release(BwCandidatePublication *p) {
    if (!p) return;
    check(p == &publication && !stage_releases, "foreign/duplicate staged release"); ++stage_releases;
}
int bw_owner_preparation_intent(const BwConsumerSnapshot *s, BwVerifiedCandidate *c,
    const char *request_id, char output[192], DWORD *length) {
    check(s == &snapshot && c == &candidate && !strcmp(request_id, id), "wrong common binding");
    memcpy(output, body, sizeof(body)); *length = sizeof(body) - 1; return !stale;
}
BwOwnerPreparation *bw_owner_preparation_open(const BwConsumerSnapshot *s,
    BwVerifiedCandidate *c, const char *sid, const char *request_id, DWORD timeout) {
    check(s == &snapshot && c == &candidate && !strcmp(request_id, id), "wrong participant binding");
    check(timeout && timeout <= 120000 && opens < 2 && !prepares && marker == recovering, "open order/budget");
    unsigned n = opens++;
    check(!strcmp(sid, snapshot.records[n ? 2 : 0].sid), "account duplicated, omitted or reordered");
    clock_now += 5;
    owners[n].number = (int)n + 1; owners[n].state = 1;
    return bad_open == (int)n + 1 ? NULL : &owners[n];
}
BwOwnerPreparation *bw_owner_recovery_open(const BwConsumerSnapshot *s,
    BwVerifiedCandidate *c, const char *sid, const char *request_id, const char *attempt, DWORD timeout) {
    check(recovering && attempt && strcmp(attempt, id), "recovery reused old transport identity");
    return bw_owner_preparation_open(s, c, sid, request_id, timeout);
}
BwCandidatePublication *bw_publication_recover(BwVerifiedCandidate *c,
    const wchar_t *application, const void *intent, DWORD length, BranespaceWindowsUpdateGuard **out) {
    check(recovering && c == &candidate && !wcscmp(application, app) && !*out && marker &&
        !guarded && !stages && !reservations && !claims && !publications && backups == opens &&
        length == sizeof(body)-1 && !memcmp(intent, body, length), "recovery before every private proof");
    for (unsigned i = 0; i < opens; ++i) check(owners[i].state == 9, "recovery before verified backup");
    ++publications;
    if (bad_publish) return NULL;
    guarded = 1; *out = &guard;
    return &publication;
}
int bw_owner_preparation_prepare(BwOwnerPreparation *o, DWORD timeout) {
    check(opens == 2 && stages == (recovering ? 0U : 1U) && o->state == 1 && marker == recovering && timeout && timeout <= 120000, "prepare before all inspections");
    budgets[prepares++] = timeout; o->state = 2;
    clock_now += prepare_delay < timeout ? prepare_delay : timeout;
    if (bad_prepare == o->number || prepare_delay >= timeout) return 0;
    o->state = 3; return 1;
}
int bw_owner_preparation_reservation(BwOwnerPreparation *o, char output[192], DWORD *length) {
    check(o->state == 3 && marker == recovering, "reservation binding after stop or before prepare");
    memcpy(output, body, sizeof(body)); *length = sizeof(body) - 1;
    if (bad_binding == o->number) output[*length - 2] = 'x';
    return 1;
}
int bw_owner_preparation_stop(BwOwnerPreparation *o, DWORD timeout) {
    check(marker && (guarded || recovering) && checkpoints == (recovering ? 0U : 1U) && prepares == 2 && o->state == 3 && timeout && timeout <= 120000,
          "stop before common reservation/all readiness");
    ++stops; o->state = 2;
    clock_now += stop_delay < timeout ? stop_delay : timeout;
    if (bad_stop == o->number || stop_delay >= timeout) return 0;
    o->state = 5; if (stale_on_stop == o->number) stale = 1;
    return 1;
}
int bw_owner_preparation_hold(BwOwnerPreparation *o, DWORD timeout) {
    check((o->state == 5 || o->state == 9) && timeout && timeout <= 10000 && (recovering || (guarded && claims == 1)),
        "keepalive outside stopped/backed-up custody or unbounded wait");
    ++holds; return bad_hold != o->number;
}
int bw_owner_preparation_backup(BwOwnerPreparation *o,
    int (*keep_peers)(void *, BwOwnerPreparation *), void *context) {
    check(o->state == 5 && (recovering || (guarded && claims == 1)) && stops == opens && !publications,
        "backup before all owners stopped or after publication");
    ++backups; o->state = 2;
    for (unsigned i = 0; i < 3; ++i) {
        if (!keep_peers(context, o)) return 0;
        clock_now += backup_delay;
    }
    if (bad_backup == o->number) return 0;
    o->state = 9; return 1;
}
int bw_owner_preparation_admit(BwOwnerPreparation *o, DWORD timeout) {
    check(publications == 1 && !bad_publish && guarded && marker && o->state == 9 &&
        timeout && timeout <= 120000, "admission before publication or outside custody");
    ++admissions; o->state = 2;
    if (bad_admit == o->number) return 0;
    o->state = 6; return 1;
}
int bw_owner_preparation_select(BwOwnerPreparation *o, DWORD timeout) {
    check(admissions == opens && !bad_admit && marker && guarded && o->state == 6 &&
        timeout && timeout <= 120000, "selection before every admission or outside custody");
    ++selections; o->state = 2;
    if (bad_select == o->number) return 0;
    o->state = 7; return 1;
}
int bw_owner_preparation_cancel(BwOwnerPreparation *o, DWORD timeout) {
    check(!marker && timeout && timeout <= 35000, "cancel after reservation or outside shared budget");
    ++cancels; clock_now += 5;
    if (bad_cancel == o->number || o->state == 2) return 0;
    check(o->state == 1 || o->state == 3, "cancellation replayed");
    o->state = 4; return 1;
}
void bw_owner_preparation_release(BwOwnerPreparation *o) {
    check(o == &owners[0] || o == &owners[1], "foreign participant release"); ++releases;
}
int branespace_windows_update_guard(const wchar_t *application, const void *intent, DWORD length,
    enum branespace_windows_guard_mode mode, BranespaceWindowsUpdateGuard **out) {
    check(!wcscmp(application, app) && mode == BRANESPACE_GUARD_RESERVE && !reservations &&
          length == sizeof(body)-1 && !memcmp(intent, body, length), "wrong reservation or replay");
    for (unsigned i = 0; i < opens; ++i) check(owners[i].state == 3, "reserved before every account ready");
    ++reservations; marker = 1; *out = NULL;
    if (bad_reserve) return BRANESPACE_GUARD_REVIEW;
    *out = &guard; guarded = 1; return BRANESPACE_GUARD_OK;
}
int branespace_windows_update_guard_claim(BranespaceWindowsUpdateGuard *g) {
    check(g == &guard && marker && guarded && !claims, "invalid image claim");
    for (unsigned i = 0; i < opens; ++i) check(owners[i].state == 5, "image claim before every stopped acknowledgement");
    ++claims; return bad_claim ? BRANESPACE_GUARD_BUSY : BRANESPACE_GUARD_OK;
}
int branespace_windows_update_guard_close(BranespaceWindowsUpdateGuard *g) {
    check(g == &guard && guarded && !closes, "guard closed twice");
    ++closes; guarded = 0; return BRANESPACE_GUARD_OK;
}
static BwOwnerGroup *opened(void) {
    BwOwnerGroup *g = bw_owner_group_open(&snapshot, &candidate, id);
    check(g != NULL && !bw_owner_group_ready(g), "group open/readiness"); return g;
}
static BwOwnerGroup *prepared(void) {
    BwOwnerGroup *g = opened(); check(bw_owner_group_prepare(g), "prepare failed"); return g;
}
static void retained(BwOwnerGroup *g) {
    check(!bw_owner_group_ready(g) && !bw_owner_group_stop(g) && !bw_owner_group_cancel(g), "uncertain stop reopened");
    bw_owner_group_release(g);
    check(marker && releases == 2 && closes == (bad_reserve ? 0U : 1U), "failure lost hold or participant");
}
int main(void) {
    reset("start-menu-preflight-failed"); bad_menu_preflight = 1;
    check(!bw_owner_group_open(&snapshot, &candidate, id) && menu_preflights == 1 &&
        !opens && !stages && !reservations, "failed Start menu preflight started the update");
    reset("timeout-after-reservation"); stage_delay = 110000; stop_delay = 15000;
    BwOwnerGroup *g = prepared();
    int stopped = bw_owner_group_stop(g);
    if (!stopped) {
        check(marker && checkpoints == 1 && stops == 1 && !claims && !backups && !publications,
            "unexpected state after the first owner's stop deadline");
        bw_owner_group_release(g);
        check(marker && releases == 2 && closes == 1, "timed-out update lost its hold");
        check(0, "archive time stranded the reserved update with its original checkpoint");
    }
    check(bw_owner_group_publish(g) && bw_owner_group_admit(g) && bw_owner_group_select(g) &&
        bw_owner_group_complete_files(g) && bw_owner_group_publish_registrations(g) &&
        bw_owner_group_complete(g) && !marker, "the slow update did not settle once");
    bw_owner_group_release(g);
    puts("large-archive-plus-ordinary-owner-stop-completes-without-stranding-reservation");
    reset("slow-staging"); stage_delay = 135000; g = prepared();
    check(budgets[0] > 119000 && bw_owner_group_stop(g) && bw_owner_group_publish(g),
        "archive work exhausted the participant deadline");
    bw_owner_group_release(g);
    puts("slow-archive-staging-leaves-the-full-account-coordination-budget");

    reset("two-accounts"); g = opened();
    check(opens == 2 && !bw_owner_group_stop(g), "did not deduplicate owners or stopped early");
    check(bw_owner_group_prepare(g) && !bw_owner_group_prepare(g) && !bw_owner_group_ready(g), "prepare replay/readiness");
    check(bw_owner_group_stop(g) && bw_owner_group_ready(g) && !bw_owner_group_stop(g) && !bw_owner_group_cancel(g), "complete stopped coordination");
    stale = 1; check(!bw_owner_group_ready(g), "stale custody stayed ready");
    bw_owner_group_release(g); check(marker && claims == 1 && closes == 1 && releases == 2, "close lost hold");
    puts("all-account-preparation-precedes-stop-and-image-claim");

    reset("checkpoint-failed"); g = prepared(); bad_checkpoint = 1;
    check(!bw_owner_group_stop(g) && !stops && !claims && !backups && checkpoints == 1,
        "checkpoint failure dispatched owner stop or backup");
    retained(g);
    puts("file-checkpoint-precedes-every-owner-stop-and-failure-is-terminal");

    reset("publication-order"); g = opened();
    check(!bw_owner_group_publish(g) && !publications && bw_owner_group_prepare(g) &&
        !bw_owner_group_publish(g) && bw_owner_group_stop(g) && bw_owner_group_publish(g), "publication lifecycle");
    check(!bw_owner_group_publish(g) && !bw_owner_group_ready(g) && !bw_owner_group_stop(g) &&
        !bw_owner_group_cancel(g), "published operation reopened");
    bw_owner_group_release(g); check(marker && stage_releases == 1, "published release lost pending hold");
    reset("storage-admission"); g = opened();
    check(!bw_owner_group_admit(g) && bw_owner_group_prepare(g) && !bw_owner_group_admit(g) &&
        bw_owner_group_stop(g) && !bw_owner_group_admit(g) && !admissions &&
        bw_owner_group_publish(g) && bw_owner_group_admit(g) && admissions == 2,
        "storage admission lifecycle");
    check(!bw_owner_group_admit(g) && !bw_owner_group_publish(g) && !bw_owner_group_cancel(g),
        "admitted group reopened");
    bw_owner_group_release(g); check(marker && releases == 2, "admission released startup hold");
    for (int n = 1; n <= 2; ++n) {
        reset("storage-admission-uncertain"); g = prepared();
        check(bw_owner_group_stop(g) && bw_owner_group_publish(g), "publication failed");
        bad_admit = n;
        check(!bw_owner_group_admit(g) && !bw_owner_group_admit(g) && admissions == (unsigned)n,
            "unknown admission repeated or other owner continued");
        retained(g);
    }
    puts("storage-admission-follows-publication-and-uncertainty-retains-hold");
    reset("private-selection"); g = opened();
    check(!bw_owner_group_select(g) && bw_owner_group_prepare(g) && !bw_owner_group_select(g) &&
        bw_owner_group_stop(g) && !bw_owner_group_select(g) && bw_owner_group_publish(g) &&
        !bw_owner_group_select(g) && !selections && bw_owner_group_admit(g) &&
        bw_owner_group_select(g) && selections == 2, "private selection lifecycle");
    check(!bw_owner_group_select(g) && !bw_owner_group_admit(g) && !bw_owner_group_publish(g) &&
        !bw_owner_group_cancel(g), "selected group reopened");
    bw_owner_group_release(g); check(marker && releases == 2, "selection released startup hold");
    for (int n = 1; n <= 2; ++n) {
        reset("private-selection-uncertain"); g = prepared();
        check(bw_owner_group_stop(g) && bw_owner_group_publish(g) && bw_owner_group_admit(g), "admission failed");
        bad_select = n;
        check(!bw_owner_group_select(g) && !bw_owner_group_select(g) && selections == (unsigned)n,
            "unknown selection repeated or other owner continued");
        retained(g);
    }
    puts("private-selection-follows-all-admissions-and-keeps-startup-hold");
    reset("file-completion"); g = opened();
    check(!bw_owner_group_complete_files(g) && bw_owner_group_prepare(g) && !bw_owner_group_complete_files(g) &&
        bw_owner_group_stop(g) && !bw_owner_group_complete_files(g) && bw_owner_group_publish(g) &&
        !bw_owner_group_complete_files(g) && bw_owner_group_admit(g) && !bw_owner_group_complete_files(g) &&
        bw_owner_group_select(g) && bw_owner_group_complete_files(g) && completions == 1 && !marker,
        "file completion lifecycle");
    check(!bw_owner_group_complete_files(g) && !bw_owner_group_select(g) && !bw_owner_group_cancel(g),
        "file completion reopened");
    bw_owner_group_release(g); check(!marker && releases == 2, "file completion/release");
    reset("file-completion-uncertain"); g = prepared();
    check(bw_owner_group_stop(g) && bw_owner_group_publish(g) && bw_owner_group_admit(g) && bw_owner_group_select(g),
        "selection failed");
    bad_completion = 1;
    check(!bw_owner_group_complete_files(g) && !bw_owner_group_complete_files(g) && completions == 1,
        "unknown file completion repeated");
    retained(g);
    reset("file-completion-stale"); g = prepared();
    check(bw_owner_group_stop(g) && bw_owner_group_publish(g) && bw_owner_group_admit(g) && bw_owner_group_select(g),
        "selection failed");
    stale = 1;
    check(!bw_owner_group_complete_files(g) && !completions, "stale file completion dispatched");
    retained(g);
    puts("file-completion-follows-all-private-selections-and-does-not-replay");
    reset("public-record-publication"); g = prepared();
    check(!bw_owner_group_publish_registrations(g) && bw_owner_group_stop(g) && bw_owner_group_publish(g) &&
        bw_owner_group_admit(g) && bw_owner_group_select(g) && !bw_owner_group_publish_registrations(g) &&
        !thaws && bw_owner_group_complete_files(g) && bw_owner_group_publish_registrations(g),
        "public record lifecycle");
    check(thaws == 1 && record_publications == 2 && !bw_consumers_current(&snapshot) &&
        !bw_owner_group_publish_registrations(g) && !bw_owner_group_complete_files(g) &&
        !bw_owner_group_select(g) && !bw_owner_group_cancel(g), "public phase reopened");
    bw_owner_group_release(g); check(releases == 2 && !marker, "public completion release");
    for (int failure = 0; failure <= 2; ++failure) {
        reset("public-record-uncertain"); g = prepared();
        check(bw_owner_group_stop(g) && bw_owner_group_publish(g) && bw_owner_group_admit(g) &&
            bw_owner_group_select(g) && bw_owner_group_complete_files(g), "file completion failed");
        bad_thaw = failure == 0; bad_record = failure;
        check(!bw_owner_group_publish_registrations(g) && !bw_owner_group_publish_registrations(g) &&
            thaws == 1 && record_publications == (unsigned)failure,
            "unknown public phase repeated or another owner continued");
        bw_owner_group_release(g); check(releases == 2 && !marker, "unknown phase release");
    }
    puts("public-records-follow-file-completion-and-release-frozen-inventory-once");
    for (int failure = 0; failure <= 3; ++failure) {
        reset("private-completion-and-start-menu"); g = prepared();
        check(!bw_owner_group_complete(g) && bw_owner_group_stop(g) && bw_owner_group_publish(g) &&
            bw_owner_group_admit(g) && bw_owner_group_select(g) && bw_owner_group_complete_files(g) &&
            !bw_owner_group_complete(g) && bw_owner_group_publish_registrations(g), "completion order");
        bad_private_completion = failure <= 2 ? failure : 0;
        bad_menu_publish = failure == 3;
        check(bw_owner_group_complete(g) == !failure &&
            private_completions == (bad_private_completion ? (unsigned)bad_private_completion : opens),
            "completion result or skipped owner");
        check(!bw_owner_group_complete(g) && !bw_owner_group_cancel(g) &&
            !bw_owner_group_publish_registrations(g) && menu_publications == (bad_private_completion ? 0U : 1U),
            "completed or uncertain publication replayed, or Start menu was skipped");
        bw_owner_group_release(g); check(releases == 2 && !marker, "completion release");
    }
    reset("runtime-image-release-uncertain"); g = prepared();
    check(bw_owner_group_stop(g) && bw_owner_group_publish(g) && bw_owner_group_admit(g) &&
        bw_owner_group_select(g) && bw_owner_group_complete_files(g) &&
        bw_owner_group_publish_registrations(g), "runtime release setup");
    bad_allow_runtime = 1;
    check(!bw_owner_group_complete(g) && !bw_owner_group_complete(g) && runtime_allowed == 1 &&
        !private_completions, "uncertain image release repeated or private completion dispatched");
    bw_owner_group_release(g); check(closes == 1, "closed image gate repeated on cleanup");
    puts("private-completion-follows-all-public-records-and-never-replays-uncertainty");
    reset("publication-uncertain"); g = prepared(); check(bw_owner_group_stop(g), "stop failed");
    bad_publish = 1;
    check(!bw_owner_group_publish(g) && !bw_owner_group_publish(g) && publications == 1 &&
        !bw_owner_group_admit(g) && !admissions && !bw_owner_group_select(g) && !selections, "publication failure retried/admitted");
    retained(g);
    reset("staging-failed"); bad_stage = 1;
    check(!bw_owner_group_open(&snapshot, &candidate, id) && !opens && !prepares && !reservations,
        "staging failure disrupted private instances");
    puts("staging-before-stop-and-one-shot-publication-under-all-account-custody");

    reset("long-private-backups"); backup_delay = 50000; g = prepared();
    check(bw_owner_group_stop(g) && backups == 2 && holds == 6 && clock_now > 300000 &&
        bw_owner_group_ready(g) && bw_owner_group_publish(g), "backup inherited prepare budget or lost peers");
    bw_owner_group_release(g);
    for (int n = 1; n <= 2; ++n) {
        reset("backup-unconfirmed"); bad_backup = n; g = prepared();
        check(!bw_owner_group_stop(g) && backups == (unsigned)n && !publications &&
            !bw_owner_group_publish(g) && !bw_owner_group_admit(g), "unknown backup permitted replacement");
        retained(g); check(backups == (unsigned)n, "unknown backup repeated");
    }
    reset("backup-peer-lost"); bad_hold = 2; g = prepared();
    check(!bw_owner_group_stop(g) && backups == 1 && !publications && !bw_owner_group_publish(g),
        "lost stopped peer permitted replacement"); retained(g);
    puts("all-backups-precede-replacement-with-bounded-peer-liveness-and-no-replay");

    reset("empty-inventory"); snapshot.count = 0; g = prepared();
    check(!opens && bw_owner_group_stop(g) && bw_owner_group_ready(g), "empty installation cannot acquire custody");
    bw_owner_group_release(g); check(marker && !releases && claims == 1 && closes == 1, "empty lifecycle");
    reset("late-unavailable-owner"); bad_open = 2;
    check(!bw_owner_group_open(&snapshot, &candidate, id) && opens == 2 && releases == 1 && !prepares && !reservations,
          "unavailable account was omitted");
    puts("empty-inventory-and-unavailable-account-are-distinct");

    reset("duplicate-registration"); snapshot.records[1] = snapshot.records[0];
    check(!bw_owner_group_open(&snapshot, &candidate, id) && !opens, "duplicate registration admitted");
    reset("unsorted-inventory"); snapshot.records[0] = snapshot.records[2];
    check(!bw_owner_group_open(&snapshot, &candidate, id) && !opens, "unsorted inventory admitted");
    reset("unsettled-record"); memcpy(snapshot.records[2].state, "retired", 8);
    check(!bw_owner_group_open(&snapshot, &candidate, id) && !opens, "inactive record omitted");
    reset("oversized-inventory"); snapshot.count = BW_CONSUMER_LIMIT + 1;
    check(!bw_owner_group_open(&snapshot, &candidate, id) && !opens, "oversized inventory admitted");
    reset("too-many-private-registrations"); snapshot.count = 65;
    for (unsigned i = 1; i < 65; ++i) {
        snapshot.records[i] = snapshot.records[0];
        snprintf(snapshot.records[i].registration, sizeof(snapshot.records[i].registration),
                 "ai.branespace.desktop.%024x", i);
    }
    check(!bw_owner_group_open(&snapshot, &candidate, id) && !opens, "private account bound checked after launch");
    puts("whole-inventory-validation-precedes-any-account-launch");

    reset("preparation-failed"); bad_prepare = 2; g = opened();
    check(!bw_owner_group_prepare(g) && !bw_owner_group_stop(g) && !reservations && !stops, "failed prepare became stop");
    check(!bw_owner_group_cancel(g) && cancels == 2 && !bw_owner_group_cancel(g), "uncertain cancellation claimed/replayed");
    bw_owner_group_release(g); check(releases == 2 && !marker, "pre-stop custody not released");
    reset("mismatched-common-binding"); bad_binding = 2; g = opened();
    check(!bw_owner_group_prepare(g) && !bw_owner_group_stop(g) && !reservations && bw_owner_group_cancel(g), "different candidate binding joined");
    bw_owner_group_release(g);
    reset("normal-cancel"); g = prepared();
    check(bw_owner_group_cancel(g) && cancels == 2 && !bw_owner_group_stop(g) && !bw_owner_group_cancel(g), "cancelled transaction reopened");
    bw_owner_group_release(g); check(!marker && releases == 2, "cancel created hold");
    reset("binding-changed-before-reservation"); g = prepared(); bad_binding = 2;
    check(!bw_owner_group_stop(g) && !marker && bw_owner_group_cancel(g), "changed last binding reserved");
    bw_owner_group_release(g);
    reset("cancellation-failed"); g = prepared(); bad_cancel = 1;
    check(!bw_owner_group_cancel(g) && cancels == 2 && !bw_owner_group_cancel(g) && !bw_owner_group_stop(g),
          "failed cancellation skipped another owner or reopened transaction");
    bw_owner_group_release(g);
    puts("pre-stop-cancellation-does-not-hide-uncertainty-or-binding-mismatch");

    reset("reservation-failed"); bad_reserve = 1; g = prepared();
    check(!bw_owner_group_stop(g) && !stops && !claims, "failed reservation dispatched stop"); retained(g);
    for (int n = 1; n <= 2; ++n) {
        reset("stop-failed"); bad_stop = n; g = prepared();
        check(!bw_owner_group_stop(g) && stops == (unsigned)n && !claims, "uncertain stop claimed images or continued"); retained(g);
    }
    reset("claim-failed"); bad_claim = 1; g = prepared();
    check(!bw_owner_group_stop(g) && claims == 1, "failed image claim became ready"); retained(g);
    reset("inventory-changed-after-stop"); stale_on_stop = 2; g = prepared();
    check(!bw_owner_group_stop(g) && !claims, "changed inventory claimed images"); retained(g);
    puts("post-reservation-failures-retain-hold-and-never-repeat-stop");

    const char recovery_attempt[] = "00000000-0000-4000-8000-000000000001";
    reset("explicit-recovery-completes-original"); recovering = marker = 1;
    g = bw_owner_group_recover(&snapshot, &candidate, id, recovery_attempt);
    check(g && !bw_owner_group_cancel(g) && !cancels && bw_owner_group_prepare(g) &&
        !stages && !reservations && !bw_owner_group_publish(g) && bw_owner_group_stop(g) &&
        !claims && !guarded && backups == 2 && bw_owner_group_publish(g) &&
        bw_owner_group_admit(g) && bw_owner_group_select(g) && bw_owner_group_complete_files(g) &&
        bw_owner_group_publish_registrations(g) && bw_owner_group_complete(g), "recovery workflow failed");
    check(!bw_owner_group_complete(g) && !bw_owner_group_cancel(g) && !cancels && !reservations && !stages,
        "recovery repeated effects or cancelled original");
    bw_owner_group_release(g);
    check(!marker && closes == 1 && private_completions == 2 && releases == 2, "recovery settlement");
    for (int n = 1; n <= 2; ++n) {
        reset("recovery-unconfirmed-backup"); recovering = marker = 1; bad_backup = n;
        g = bw_owner_group_recover(&snapshot, &candidate, id, recovery_attempt);
        check(g && bw_owner_group_prepare(g) && !bw_owner_group_stop(g) &&
            !bw_owner_group_publish(g) && !publications && !bw_owner_group_cancel(g) && !cancels,
            "recovery skipped another owner or cleared hold");
        bw_owner_group_release(g);
        check(marker && !closes && !stages && !reservations && !claims, "recovery proof failure changed files");
    }
    reset("recovery-uncertain-files"); recovering = marker = 1;
    g = bw_owner_group_recover(&snapshot, &candidate, id, recovery_attempt);
    check(g && bw_owner_group_prepare(g) && bw_owner_group_stop(g), "recovery setup");
    bad_publish = 1;
    check(!bw_owner_group_publish(g) && !bw_owner_group_publish(g) && publications == 1 &&
        !bw_owner_group_admit(g) && !admissions && !bw_owner_group_cancel(g), "uncertain recovery replayed");
    bw_owner_group_release(g); check(marker && !closes && releases == 2, "uncertain recovery hold lost");
    reset("recovery-fresh-attempt-required"); recovering = marker = 1;
    check(!bw_owner_group_recover(&snapshot, &candidate, id, id) && !opens, "old attempt reused");
    puts("explicit-recovery-requires-all-owner-proofs-and-keeps-original-hold-on-uncertainty");

    reset("shared-budget"); prepare_delay = 61000; g = opened();
    check(!bw_owner_group_prepare(g) && prepares == 2 && budgets[1] < 60000 && !reservations,
          "each owner received a fresh wait budget");
    bw_owner_group_release(g);
    reset("expired-before-reservation"); g = prepared(); clock_now += 120000;
    check(!bw_owner_group_stop(g) && !marker && bw_owner_group_cancel(g), "expired preparation reserved or could not cancel");
    bw_owner_group_release(g);
    puts("one-shared-io-budget-with-separate-bounded-cancellation");
    return 0;
}
