/* Native coordinator regressions with deterministic transport/task outcomes.
 * The encoder, SHA-256 and Windows allocation/string APIs are real. No tasks,
 * accounts, files, private paths or Core instances are created by this binary. */
#define _WIN32_WINNT 0x0A00
#include <windows.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "owner_inspection.h"
#include "owner_launch.h"
#include "owner_channel.h"

#define ROW_PREFIX "branespace.windows_package_consumer.v1\nS-1-5-21-123-456-789-1001\n"
#define ROW_SUFFIX "12345678-1234-1234-1234-123456789abc\n" \
    "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\n" \
    "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb\nactive\n"
static const char expected_body[] = "branespace.package_owner_inspect.v1\n"
    ROW_PREFIX "ai.branespace.desktop.000000000000000000000001\n" ROW_SUFFIX
    ROW_PREFIX "ai.branespace.desktop.000000000000000000000002\n" ROW_SUFFIX;
static const char expected_reply[] = "1\n2013005f2cd0b5f878697639f0d1eb4e1f8025b048c01aaf98824ca512b04c08\n";
static const char preflight_body[] = "branespace.package_owner_preflight.v1\nC:\\Program Files\\ExactApplication\n"
    ROW_PREFIX "ai.branespace.desktop.000000000000000000000001\n" ROW_SUFFIX
    ROW_PREFIX "ai.branespace.desktop.000000000000000000000002\n" ROW_SUFFIX;
static const char preflight_reply[] = "1\nbf2fe40306190c318b4bac5a97c7ed1581db54c914a8245a99e357681791bc94\n";
static const char owner[] = "S-1-5-21-123-456-789-1001";
static const char request_id[] = "12345678-1234-1234-1234-123456789abc";
static const wchar_t *candidate_path = L"C:\\Program Files\\Candidate";
static int preflight, candidate_checks;
struct bw_verified_candidate { int unused; };
static struct bw_verified_candidate candidate;
static const wchar_t application[] = L"C:\\Program Files\\ExactApplication";

struct bw_consumer_snapshot { struct bw_consumer records[BW_CONSUMER_LIMIT]; size_t count; };
struct bw_owner_launch { int unused; };
struct bw_owner_channel { int unused; };
static struct bw_consumer_snapshot snapshot;
static struct bw_owner_launch task;
static struct bw_owner_channel channel;
static unsigned faults;
static int prepares, listens, starts, accepts, sends, receives, finishes, releases, currents, closed;
enum fault {
    PREPARE = 1, LISTEN = 2, START = 4, ACCEPT = 8, SEND = 16, RECEIVE = 32,
    NEGATIVE = 64, WRONG_DIGEST = 128, OVERSIZED = 256, CLEANUP = 512,
    CHANGED_BEFORE = 1024, CHANGED_AFTER = 2048, CANDIDATE_BEFORE = 4096, CANDIDATE_AFTER = 8192
};

static void require(int condition, const char *message) {
    if (!condition) { fprintf(stderr, "inspection-contract: %s\n", message); exit(1); }
}
static void reset(unsigned failure) {
    memset(&snapshot, 0, sizeof(snapshot));
    faults = failure; preflight = candidate_checks = 0; candidate_path = L"C:\\Program Files\\Candidate";
    prepares = listens = starts = accepts = sends = receives = finishes = releases = currents = closed = 0;
    snapshot.count = 3;
    for (unsigned i = 0; i < 3; ++i) {
        struct bw_consumer *r = &snapshot.records[i];
        memcpy(r->sid, owner, sizeof(owner));
        snprintf(r->registration, sizeof(r->registration), "ai.branespace.desktop.%024x", i);
        memcpy(r->installation, request_id, sizeof(request_id));
        memset(r->selection_sha256, 'a', 64); memset(r->definition_sha256, 'b', 64);
        memcpy(r->state, "active", 7);
    }
    /* This record must never reach the requested owner's channel. */
    snapshot.records[0].sid[sizeof(owner) - 2] = '0';
}
const wchar_t *bw_consumers_application(const BwConsumerSnapshot *s) {
    return s == &snapshot ? application : NULL;
}
const struct bw_consumer *bw_consumers_records(const BwConsumerSnapshot *s, size_t *count) {
    require(s == &snapshot, "different snapshot"); *count = s->count; return s->records;
}
int bw_consumers_current(const BwConsumerSnapshot *s) {
    require(s == &snapshot, "different currentness scope"); ++currents;
    return !((faults & CHANGED_BEFORE) || ((faults & CHANGED_AFTER) && currents > 1));
}
const wchar_t *bw_candidate_application(BwVerifiedCandidate *c) {
    require(c == &candidate, "foreign candidate");
    ++candidate_checks; return faults & CANDIDATE_BEFORE ? NULL : candidate_path;
}
int bw_candidate_current(BwVerifiedCandidate *c) {
    require(c == &candidate, "foreign candidate currentness"); ++candidate_checks;
    return !(faults & CANDIDATE_AFTER);
}
BwOwnerLaunch *bw_owner_launch_preflight(const wchar_t *app, const wchar_t *sid, const wchar_t *id) {
    require(preflight && !wcscmp(app, candidate_path), "preflight used installed code or raw path");
    return bw_owner_launch_prepare(application, sid, id);
}
BwOwnerLaunch *bw_owner_launch_prepare(const wchar_t *app, const wchar_t *sid, const wchar_t *id) {
    require(!wcscmp(app, application) && !wcscmp(sid, L"S-1-5-21-123-456-789-1001") &&
        !wcscmp(id, L"12345678-1234-1234-1234-123456789abc"), "launch binding changed");
    ++prepares; return faults & PREPARE ? NULL : &task;
}
BwOwnerChannel *bw_owner_listen(const char *sid, const char *id) {
    require(!strcmp(sid, owner) && !strcmp(id, request_id), "channel binding changed");
    ++listens; return faults & LISTEN ? NULL : &channel;
}
int bw_owner_launch_start(BwOwnerLaunch *l, ULONGLONG until) {
    require(l == &task && listens == 1 && !(faults & LISTEN) && until > GetTickCount64(),
        "launch before listener or after expiry");
    require(++starts == 1, "launch retried"); return !(faults & START);
}
int bw_owner_accept(BwOwnerChannel *c, DWORD timeout) {
    require(c == &channel && starts == 1 && timeout && timeout <= 10000, "invalid accept");
    ++accepts; return !(faults & ACCEPT);
}
int bw_owner_send(BwOwnerChannel *c, const void *body, size_t length, DWORD timeout) {
    require(c == &channel && accepts == 1 && timeout && timeout <= 10000, "invalid send");
    const char *want = preflight ? preflight_body : expected_body;
    require(length == strlen(want) && !memcmp(body, want, length),
        "owner filtering, canonical body or registration order changed");
    require(++sends == 1, "request replayed"); return !(faults & SEND);
}
int bw_owner_receive(BwOwnerChannel *c, void *body, size_t capacity, size_t *length, DWORD timeout) {
    require(c == &channel && sends == 1 && capacity == 67 && timeout && timeout <= 120000, "invalid receive");
    ++receives;
    if (faults & (RECEIVE | OVERSIZED)) return 0;
    if (faults & NEGATIVE) { memcpy(body, "-1\n", 3); *length = 3; return 1; }
    memcpy(body, preflight ? preflight_reply : expected_reply, 67); *length = 67;
    if (faults & WRONG_DIGEST) ((char *)body)[2] = 'a';
    return 1;
}
void bw_owner_close(BwOwnerChannel *c) {
    require(!c || c == &channel, "foreign channel closed"); closed = 1;
}
int bw_owner_launch_finish(BwOwnerLaunch *l, DWORD timeout) {
    require(l == &task && closed && timeout == 5000, "task cleanup before channel close");
    require(++finishes == 1, "cleanup retried"); return !(faults & CLEANUP);
}
void bw_owner_launch_release(BwOwnerLaunch *l) {
    require(l == &task && finishes == 1, "launch released without settlement attempt"); ++releases;
}
static int inspect(void) {
    return preflight ? bw_preflight_registered_owner(&snapshot, &candidate, owner, request_id) :
        bw_inspect_registered_owner(&snapshot, owner, request_id);
}
static void no_launch(void) {
    require(!prepares && !listens && !starts && !accepts && !sends && !receives && !finishes && !releases,
        "invalid inventory reached the OS launch boundary");
}

int main(void) {
    reset(0);
    require(inspect() == BW_CONSUMERS_OK && currents == 2 && finishes == 1 && releases == 1,
        "exact two-registration reply did not complete");
    puts("exact-owner-records-and-digest");
    unsigned failures[] = {PREPARE, LISTEN, START, ACCEPT, SEND, RECEIVE, NEGATIVE, WRONG_DIGEST, OVERSIZED};
    for (size_t i = 0; i < sizeof(failures)/sizeof(*failures); ++i) {
        reset(failures[i]); require(inspect() == BW_CONSUMERS_UNAVAILABLE, "failure became readiness");
        require(starts <= 1 && sends <= 1 && currents == 1, "failure retried or inspected as success");
        require(finishes == (failures[i] == PREPARE ? 0 : 1) && releases == finishes, "cleanup omitted");
    }
    puts("unavailable-negative-wrong-digest-and-oversized-replies-refused");
    reset(CLEANUP); require(inspect() == BW_CONSUMERS_UNSETTLED && receives == 1 && releases == 1,
        "valid reply hid uncertain cleanup");
    reset(START | CLEANUP); require(inspect() == BW_CONSUMERS_UNSETTLED && !sends && releases == 1,
        "uncertain launch was retried or forgotten");
    puts("uncertain-task-state-retained");
    reset(CHANGED_BEFORE); require(inspect() == BW_CONSUMERS_CHANGED, "stale snapshot admitted"); no_launch();
    reset(CHANGED_AFTER); require(inspect() == BW_CONSUMERS_CHANGED && finishes == 1 && releases == 1,
        "changed final inventory admitted");
    puts("inventory-current-before-launch-and-after-cleanup");
    reset(0); snapshot.count = 0;
    require(inspect() == BW_CONSUMERS_UNAVAILABLE, "empty owner inspected"); no_launch();
    reset(0); snapshot.count = 1;
    require(inspect() == BW_CONSUMERS_UNAVAILABLE, "foreign-only inventory inspected"); no_launch();
    reset(0); memcpy(snapshot.records[1].state, "preparing", 10);
    require(inspect() == BW_CONSUMERS_UNAVAILABLE, "unsettled registration inspected"); no_launch();
    reset(0); snapshot.records[1].selection_sha256[0] = 'z';
    require(inspect() == BW_CONSUMERS_UNAVAILABLE, "malformed record inspected"); no_launch();
    puts("absent-foreign-unsettled-and-malformed-inventory-refused");
    reset(ACCEPT);
    for (unsigned i = 0; i < 1025; ++i) {
        snapshot.records[i] = snapshot.records[1];
        snprintf(snapshot.records[i].registration, sizeof(snapshot.records[i].registration),
            "ai.branespace.desktop.%024x", i);
    }
    snapshot.count = 1024;
    require(inspect() == BW_CONSUMERS_UNAVAILABLE && accepts == 1 && finishes == 1,
        "full bounded inventory could not reach the peer");
    prepares = listens = starts = accepts = sends = receives = finishes = releases = currents = closed = 0;
    snapshot.count = 1025;
    require(inspect() == BW_CONSUMERS_UNAVAILABLE, "oversized owner inventory admitted"); no_launch();
    reset(0); snapshot.count = BW_CONSUMER_LIMIT + 1;
    require(inspect() == BW_CONSUMERS_UNAVAILABLE, "oversized snapshot admitted"); no_launch();
    puts("owner-and-snapshot-bounds-enforced-before-launch");
    reset(0);
    require(bw_inspect_registered_owner(NULL, owner, request_id) == BW_CONSUMERS_UNAVAILABLE &&
        bw_inspect_registered_owner(&snapshot, NULL, request_id) == BW_CONSUMERS_UNAVAILABLE &&
        bw_inspect_registered_owner(&snapshot, owner, NULL) == BW_CONSUMERS_UNAVAILABLE &&
        bw_inspect_registered_owner(&snapshot, owner, "12345678-1234-1234-1234-123456789abc-extra") == BW_CONSUMERS_UNAVAILABLE,
        "invalid call arguments admitted"); no_launch();
    puts("invalid-inputs-refused");
    reset(0); preflight = 1;
    require(inspect() == BW_CONSUMERS_OK && candidate_checks == 2 && currents == 2,
        "authenticated candidate preflight binding failed");
    for (size_t i = 0; i < sizeof(failures)/sizeof(*failures); ++i) {
        reset(failures[i]); preflight = 1;
        require(inspect() == BW_CONSUMERS_UNAVAILABLE && starts <= 1 && sends <= 1,
            "failed preflight admitted or replayed");
    }
    reset(CANDIDATE_BEFORE); preflight = 1;
    require(inspect() == BW_CONSUMERS_UNAVAILABLE, "stale candidate launched"); no_launch();
    reset(CANDIDATE_AFTER); preflight = 1;
    require(inspect() == BW_CONSUMERS_CHANGED && finishes == 1, "changed candidate admitted");
    reset(CLEANUP); preflight = 1;
    require(inspect() == BW_CONSUMERS_UNSETTLED, "preflight hid uncertain task cleanup");
    const wchar_t *overlaps[] = {application, L"c:\\program files\\exactapplication", L"C:\\Program Files",
        L"C:\\Program Files\\ExactApplication\\nested"};
    for (size_t i = 0; i < sizeof(overlaps)/sizeof(*overlaps); ++i) {
        reset(0); preflight = 1; candidate_path = overlaps[i];
        require(inspect() == BW_CONSUMERS_UNAVAILABLE, "overlapping candidate admitted"); no_launch();
    }
    reset(0);
    require(bw_preflight_registered_owner(&snapshot, NULL, owner, request_id) == BW_CONSUMERS_UNAVAILABLE,
        "missing authenticated candidate admitted"); no_launch();
    puts("preflight-binds-current-candidate-installed-path-owner-and-settlement");
    return 0;
}
