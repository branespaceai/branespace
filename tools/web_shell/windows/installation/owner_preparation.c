/* Installer side of one exact ordinary-account update participant. */
#define _WIN32_WINNT 0x0A00
#include "owner_preparation.h"
#include "owner_launch.h"
#include "owner_channel.h"
#include "owner_command.h"
#include "application_files.h"
#include <bcrypt.h>
#include <string.h>
#include <strsafe.h>

#ifndef BRANESPACE_WINDOWS_INSTALLER
#error Preparation coordination belongs only to the native installation owner.
#endif

struct bw_owner_preparation {
    const BwConsumerSnapshot *inventory;
    BwVerifiedCandidate *candidate;
    BwOwnerLaunch *launch;
    BwOwnerChannel *channel;
    DWORD thread;
    char digest[65], selection[65], update_id[37];
    int state; /* 1 inspected; 2 unknown; 3 ready; 4 terminal; 5 stopped;
                * 6 admitted; 7 selected; 8 published; 9 backed up. */
};

static int sha256_text(const char *body, size_t length, char text[65]) {
    BCRYPT_ALG_HANDLE algorithm = NULL; BCRYPT_HASH_HANDLE hash = NULL;
    BYTE digest[32]; int ok = 0;
    if (!length || length > BW_OWNER_PREPARATION_LIMIT ||
        BCryptOpenAlgorithmProvider(&algorithm, BCRYPT_SHA256_ALGORITHM, NULL, 0) < 0 ||
        BCryptCreateHash(algorithm, &hash, NULL, 0, NULL, 0, 0) < 0 ||
        BCryptHashData(hash, (PUCHAR)body, (ULONG)length, 0) < 0 ||
        BCryptFinishHash(hash, digest, sizeof(digest), 0) < 0) goto done;
    const char digits[] = "0123456789abcdef";
    for (unsigned i = 0; i < 32; ++i) {
        text[i*2] = digits[digest[i] >> 4]; text[i*2+1] = digits[digest[i] & 15];
    }
    text[64] = '\0'; ok = 1;
done:
    if (hash) BCryptDestroyHash(hash);
    if (algorithm) BCryptCloseAlgorithmProvider(algorithm, 0);
    return ok;
}

static int identifier(const char *id) {
    if (!id || strlen(id) != 36) return 0;
    for (unsigned i = 0; i < 36; ++i) {
        char c = id[i];
        if (i == 8 || i == 13 || i == 18 || i == 23) { if (c != '-') return 0; }
        else if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'))) return 0;
    }
    return 1;
}

static size_t request_prefix(const BwConsumerSnapshot *snapshot, BwVerifiedCandidate *candidate,
    const char *id, char *body, char selection[65]) {
    char archive[65], compatibility[65], path[BW_OWNER_APPLICATION_LIMIT+1];
    const wchar_t *installed = bw_consumers_application(snapshot);
    const char *inventory = bw_consumers_digest(snapshot);
    if (!identifier(id) || !installed || !inventory || strlen(inventory) != 64 ||
        !bw_candidate_selection_digests(candidate, archive, compatibility)) return 0;
    int bytes = WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, installed, -1,
        path, sizeof(path), NULL, NULL);
    if (bytes <= 1) return 0;
    for (int i = 0; i < bytes-1; ++i)
        if ((unsigned char)path[i] < 32 || path[i] == 127) return 0;
    if (FAILED(StringCchPrintfA(body, BW_OWNER_PREPARATION_LIMIT, "%s%s\n%s\n%s\n%s\n%s\n",
        BW_OWNER_PREPARATION_SCHEMA, id, inventory, archive, compatibility, path))) return 0;
    size_t used = strlen(body);
    /* The common prefix binds the full inventory and authenticated candidate;
     * the response digest additionally binds this account's exact records. */
    return sha256_text(body, used, selection) ? used : 0;
}

static int request(const BwConsumerSnapshot *snapshot, BwVerifiedCandidate *candidate,
    const char *sid, const char *id, char *body, size_t *length, char digest[65], char selection[65]) {
    size_t count = 0, own = 0;
    const struct bw_consumer *records = bw_consumers_records(snapshot, &count);
    size_t used = request_prefix(snapshot, candidate, id, body, selection);
    if (!records || count > BW_CONSUMER_LIMIT || !used) return 0;
    for (size_t i = 0; i < count; ++i) if (!strcmp(records[i].sid, sid)) {
        char raw[BW_CONSUMER_RECORD_LIMIT]; int size = bw_consumer_encode(&records[i], raw);
        if (size <= 0 || strcmp(records[i].state, "active") || ++own > 64 ||
            (size_t)size > BW_OWNER_PREPARATION_LIMIT - used) return 0;
        memcpy(body+used, raw, (size_t)size); used += (size_t)size;
    }
    if (!own || !sha256_text(body, used, digest)) return 0;
    *length = used; return 1;
}

int bw_owner_preparation_intent(const BwConsumerSnapshot *snapshot, BwVerifiedCandidate *candidate,
    const char *id, char body[192], DWORD *length) {
    const wchar_t *installed = bw_consumers_application(snapshot);
    const wchar_t *application = bw_candidate_application(candidate);
    if (!body || !length || !installed || !application || !identifier(id) ||
        !bw_disjoint_applications(installed, application) ||
        !bw_consumers_current(snapshot) || !bw_candidate_current(candidate)) return 0;
    char *prefix = HeapAlloc(GetProcessHeap(), 0, BW_OWNER_PREPARATION_LIMIT), selection[65];
    int ok = prefix && request_prefix(snapshot, candidate, id, prefix, selection) &&
        SUCCEEDED(StringCchPrintfA(body, 192, "branespace.windows_package_reservation.v1\n%s\n%s\n", id, selection)) &&
        bw_consumers_current(snapshot) && bw_candidate_current(candidate);
    if (prefix) HeapFree(GetProcessHeap(), 0, prefix);
    if (ok) *length = (DWORD)strlen(body);
    return ok;
}

static size_t frame(BwOwnerPreparation *owner, const char *phase, char body[96]) {
    if (FAILED(StringCchPrintfA(body, 96, "%s\n%s\n", phase, owner->digest))) return 0;
    return strlen(body);
}

static DWORD remaining(ULONGLONG until, DWORD limit) {
    ULONGLONG now = GetTickCount64();
    if (now >= until) return 0;
    return until - now < limit ? (DWORD)(until - now) : limit;
}

static int received(BwOwnerPreparation *owner, const char *phase, ULONGLONG until) {
    char body[96], actual[96]; size_t length = frame(owner, phase, body), count = 0;
    return length && bw_owner_receive(owner->channel, actual, sizeof(actual), &count, remaining(until, 120000)) &&
        count == length && !memcmp(actual, body, length);
}

static int current(BwOwnerPreparation *owner) {
    return owner && owner->thread == GetCurrentThreadId() &&
        bw_consumers_current(owner->inventory) && bw_candidate_current(owner->candidate);
}

static BwOwnerPreparation *open_owner(const BwConsumerSnapshot *snapshot,
    BwVerifiedCandidate *candidate, const char *sid, const char *id, const char *recovery, DWORD timeout) {
    const wchar_t *installed = bw_consumers_application(snapshot);
    const wchar_t *application = bw_candidate_application(candidate);
    wchar_t account[184], identity[37];
    char *body = NULL; size_t length = 0;
    BwOwnerPreparation *owner = NULL; int ok = 0;
    if (!timeout || timeout > 120000 || !installed || !application || !sid || !id || strlen(id) != 36 ||
        !bw_disjoint_applications(installed, application) ||
        !MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, sid, -1, account, 184) ||
        !identifier(id) || (recovery && (!identifier(recovery) || !strcmp(recovery, id))) ||
        !MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, recovery ? recovery : id, -1, identity, 37)) return NULL;
    ULONGLONG until = GetTickCount64() + timeout;
    owner = HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, sizeof(*owner));
    body = HeapAlloc(GetProcessHeap(), 0, BW_OWNER_PREPARATION_LIMIT);
    if (!owner || !body) goto done;
    owner->inventory = snapshot; owner->candidate = candidate; owner->thread = GetCurrentThreadId();
    memcpy(owner->update_id, id, 37);
    if (!current(owner) || !request(snapshot, candidate, sid, id, body, &length, owner->digest, owner->selection) ||
        !(owner->launch = recovery ? bw_owner_launch_recovery(application, account, identity) :
            bw_owner_launch_update(application, account, identity)) ||
        !(owner->channel = bw_owner_listen(sid, recovery ? recovery : id)) || !bw_owner_launch_start(owner->launch, until) ||
        !bw_owner_accept(owner->channel, remaining(until, 10000)) || !bw_owner_send(owner->channel, body, length, remaining(until, 10000)) ||
        !received(owner, "inspected", until) || !current(owner)) goto done;
    owner->state = 1; ok = 1;
done:
    if (body) HeapFree(GetProcessHeap(), 0, body);
    if (!ok) { bw_owner_preparation_release(owner); return NULL; }
    return owner;
}

BwOwnerPreparation *bw_owner_preparation_open(const BwConsumerSnapshot *snapshot,
    BwVerifiedCandidate *candidate, const char *sid, const char *id, DWORD timeout) {
    return open_owner(snapshot, candidate, sid, id, NULL, timeout);
}

BwOwnerPreparation *bw_owner_recovery_open(const BwConsumerSnapshot *snapshot,
    BwVerifiedCandidate *candidate, const char *sid, const char *id, const char *attempt, DWORD timeout) {
    return attempt ? open_owner(snapshot, candidate, sid, id, attempt, timeout) : NULL;
}

int bw_owner_preparation_prepare(BwOwnerPreparation *owner, DWORD timeout) {
    if (!timeout || timeout > 120000) return 0;
    ULONGLONG until = GetTickCount64() + timeout;
    if (!owner || owner->state != 1 || !current(owner)) return 0;
    char body[96]; size_t length = frame(owner, "prepare", body);
    owner->state = 2;
    if (!length || !bw_owner_send(owner->channel, body, length, remaining(until, 10000)) ||
        !received(owner, "ready", until) || !current(owner)) return 0;
    owner->state = 3; return 1;
}

int bw_owner_preparation_reservation(BwOwnerPreparation *owner, char body[192], DWORD *length) {
    if (!owner || !body || !length || owner->state != 3 || !current(owner) ||
        FAILED(StringCchPrintfA(body, 192, "branespace.windows_package_reservation.v1\n%s\n%s\n",
            owner->update_id, owner->selection))) return 0;
    *length = (DWORD)strlen(body); return 1;
}

int bw_owner_preparation_stop(BwOwnerPreparation *owner, DWORD timeout) {
    if (!timeout || timeout > 120000) return 0;
    ULONGLONG until = GetTickCount64() + timeout;
    if (!owner || owner->state != 3 || !current(owner)) return 0;
    char body[96]; size_t length = frame(owner, "stop", body);
    owner->state = 2;
    /* The ordinary participant independently requires the exact protected
     * reservation. A ready reply alone never permits stopping or replacement. */
    if (!length || !bw_owner_send(owner->channel, body, length, remaining(until, 10000)) ||
        !received(owner, "stopped", until) || !current(owner)) return 0;
    owner->state = 5; return 1;
}

int bw_owner_preparation_hold(BwOwnerPreparation *owner, DWORD timeout) {
    if (!timeout || timeout > 120000 || !owner ||
        (owner->state != 5 && owner->state != 9) || !current(owner)) return 0;
    ULONGLONG until = GetTickCount64() + timeout;
    char body[96]; size_t length = frame(owner, "hold", body);
    int prior = owner->state;
    owner->state = 2;
    if (!length || !bw_owner_send(owner->channel, body, length, remaining(until, 10000)) ||
        !received(owner, "held", until) || !current(owner)) return 0;
    owner->state = prior; return 1;
}

int bw_owner_preparation_backup(BwOwnerPreparation *owner,
    int (*keep_peers)(void *, BwOwnerPreparation *), void *context) {
    if (!owner || owner->state != 5 || !current(owner) || !keep_peers) return 0;
    char command[96], expected[96], pulse[96], actual[96];
    size_t length = frame(owner, "backup", command), count = 0;
    size_t done_size = frame(owner, "backed_up", expected), pulse_size = frame(owner, "backing_up", pulse);
    owner->state = 2; /* Capture may have happened even when its reply is lost. */
    if (!length || !done_size || !pulse_size || !keep_peers(context, owner) ||
        !bw_owner_send(owner->channel, command, length, 10000)) return 0;
    for (;;) {
        if (!bw_owner_receive(owner->channel, actual, sizeof(actual), &count, 120000) ||
            !current(owner)) return 0;
        if (count == done_size && !memcmp(actual, expected, count)) {
            owner->state = 9; return 1;
        }
        if (count != pulse_size || memcmp(actual, pulse, count) || !keep_peers(context, owner)) return 0;
    }
}

int bw_owner_preparation_admit(BwOwnerPreparation *owner, DWORD timeout) {
    if (!timeout || timeout > 120000) return 0;
    ULONGLONG until = GetTickCount64() + timeout;
    if (!owner || owner->state != 9 || !current(owner)) return 0;
    char body[96]; size_t length = frame(owner, "admit", body);
    owner->state = 2; /* Lost storage outcome is never automatically replayed. */
    if (!length || !bw_owner_send(owner->channel, body, length, remaining(until, 10000)) ||
        !received(owner, "admitted", until) || !current(owner)) return 0;
    owner->state = 6; return 1;
}

int bw_owner_preparation_select(BwOwnerPreparation *owner, DWORD timeout) {
    if (!timeout || timeout > 120000) return 0;
    ULONGLONG until = GetTickCount64() + timeout;
    if (!owner || owner->state != 6 || !current(owner)) return 0;
    char body[96]; size_t length = frame(owner, "select", body);
    owner->state = 2;
    if (!length || !bw_owner_send(owner->channel, body, length, remaining(until, 10000)) ||
        !received(owner, "selected", until) || !current(owner)) return 0;
    owner->state = 7; return 1;
}

int bw_owner_preparation_publish(BwOwnerPreparation *owner, DWORD timeout) {
    if (!timeout || timeout > 120000 || !owner || owner->state != 7 ||
        owner->thread != GetCurrentThreadId() || !bw_consumers_thawed(owner->inventory) ||
        !bw_candidate_current(owner->candidate)) return 0;
    ULONGLONG until = GetTickCount64() + timeout;
    char body[96]; size_t length = frame(owner, "publish", body);
    owner->state = 2;
    if (!length || !bw_owner_send(owner->channel, body, length, remaining(until, 10000)) ||
        !received(owner, "published", until) || !bw_consumers_thawed(owner->inventory) ||
        !bw_candidate_current(owner->candidate)) return 0;
    owner->state = 8; return 1;
}

int bw_owner_preparation_complete(BwOwnerPreparation *owner, DWORD timeout) {
    if (!timeout || timeout > 120000 || !owner || owner->state != 8 ||
        owner->thread != GetCurrentThreadId() || !bw_consumers_thawed(owner->inventory) ||
        !bw_candidate_current(owner->candidate)) return 0;
    ULONGLONG until = GetTickCount64() + timeout;
    char body[96]; size_t length = frame(owner, "complete", body);
    owner->state = 2;
    if (!length || !bw_owner_send(owner->channel, body, length, remaining(until, 10000)) ||
        !received(owner, "completed", until)) return 0;
    bw_owner_close(owner->channel); owner->channel = NULL;
    if (!bw_owner_launch_complete_update(owner->launch, BW_OWNER_UPDATE_COMPLETED, remaining(until, 5000))) return 0;
    owner->state = 4; return 1;
}

int bw_owner_preparation_cancel(BwOwnerPreparation *owner, DWORD timeout) {
    if (!timeout || timeout > 120000) return 0;
    ULONGLONG until = GetTickCount64() + timeout;
    if (!owner || owner->thread != GetCurrentThreadId() ||
        (owner->state != 1 && owner->state != 3)) return 0;
    char body[96]; size_t length = frame(owner, "cancel", body);
    owner->state = 2;
    if (!length || !bw_owner_send(owner->channel, body, length, remaining(until, 10000)) ||
        !received(owner, "cancelled", until)) return 0;
    bw_owner_close(owner->channel); owner->channel = NULL;
    if (!bw_owner_launch_complete_update(owner->launch, BW_OWNER_UPDATE_CANCELLED, remaining(until, 5000))) return 0;
    owner->state = 4; return 1;
}

void bw_owner_preparation_release(BwOwnerPreparation *owner) {
    if (!owner) return;
    /* EOF cancels only before stop dispatch. Later exits retain the private
     * journal and native hold for repair. No unconfirmed task is removed. */
    bw_owner_close(owner->channel);
    bw_owner_launch_release(owner->launch);
    HeapFree(GetProcessHeap(), 0, owner);
}

/* Removal has its own closed request and terminal phases; no candidate, storage
 * admission, release selection or restart operation can be requested here. */
struct bw_owner_removal {
    const BwConsumerSnapshot *inventory;
    BwOwnerLaunch *launch;
    BwOwnerChannel *channel;
    HANDLE peer;
    DWORD thread;
    char digest[65], selection[65], operation[37];
    int state; /* 1 inspected; 2 dispatched/unknown; 3 prepared; 4 terminal. */
};

static size_t removal_prefix(const BwConsumerSnapshot *snapshot, const char *id,
    char *body, char selection[65]) {
    const wchar_t *app = bw_consumers_application(snapshot);
    const char *inventory = bw_consumers_digest(snapshot);
    char path[BW_OWNER_APPLICATION_LIMIT+1];
    size_t count = 0;
    const struct bw_consumer *records = bw_consumers_records(snapshot, &count);
    if (!identifier(id) || !app || !inventory || strlen(inventory) != 64 ||
        !records || count > BW_CONSUMER_LIMIT || !bw_consumers_current(snapshot)) return 0;
    for (size_t i = 0; i < count; ++i) {
        char raw[BW_CONSUMER_RECORD_LIMIT];
        if (!bw_consumer_encode(&records[i], raw) || strcmp(records[i].state, "active")) return 0;
    }
    int bytes = WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, app, -1,
        path, sizeof(path), NULL, NULL);
    if (bytes <= 1 || (unsigned)bytes > BW_OWNER_APPLICATION_LIMIT) return 0;
    for (int i = 0; i < bytes-1; ++i)
        if ((unsigned char)path[i] < 32 || path[i] == 127) return 0;
    if (FAILED(StringCchPrintfA(body, BW_OWNER_PREPARATION_LIMIT, "%s%s\n%s\n%s\n",
        BW_CONSUMER_RETIREMENT_SCHEMA, id, inventory, path))) return 0;
    size_t length = strlen(body);
    return sha256_text(body, length, selection) ? length : 0;
}

int bw_owner_removal_intent(const BwConsumerSnapshot *snapshot, const char *id,
    char body[192], DWORD *length) {
    if (!body || !length) return 0;
    char *prefix = HeapAlloc(GetProcessHeap(), 0, BW_OWNER_PREPARATION_LIMIT), selection[65];
    int ok = prefix && removal_prefix(snapshot, id, prefix, selection) &&
        SUCCEEDED(StringCchPrintfA(body, 192, "branespace.windows_package_reservation.v1\n%s\n%s\n", id, selection)) &&
        bw_consumers_current(snapshot);
    if (prefix) HeapFree(GetProcessHeap(), 0, prefix);
    if (ok) *length = (DWORD)strlen(body);
    return ok;
}

static int removal_current(BwOwnerRemoval *owner, int thawed) {
    return owner && owner->thread == GetCurrentThreadId() &&
        (thawed ? bw_consumers_thawed(owner->inventory) : bw_consumers_current(owner->inventory));
}

static size_t removal_frame(BwOwnerRemoval *owner, const char *phase, char body[96]) {
    if (FAILED(StringCchPrintfA(body, 96, "%s\n%s\n", phase, owner->digest))) return 0;
    return strlen(body);
}

static int removal_received(BwOwnerRemoval *owner, const char *phase, ULONGLONG until) {
    char expected[96], actual[96]; size_t length = removal_frame(owner, phase, expected), count = 0;
    return length && bw_owner_receive(owner->channel, actual, sizeof(actual), &count, remaining(until, 120000)) &&
        count == length && !memcmp(actual, expected, length);
}

BwOwnerRemoval *bw_owner_removal_open(const BwConsumerSnapshot *snapshot,
    const char *sid, const char *id, DWORD timeout) {
    const wchar_t *app = bw_consumers_application(snapshot);
    wchar_t account[184], identity[37];
    char *body = NULL; size_t used = 0, count = 0, own = 0;
    const struct bw_consumer *records = bw_consumers_records(snapshot, &count);
    BwOwnerRemoval *owner = NULL; int ok = 0;
    if (!timeout || timeout > 120000 || !app || !records || !sid || !identifier(id) ||
        !MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, sid, -1, account, 184) ||
        !MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, id, -1, identity, 37)) return NULL;
    ULONGLONG until = GetTickCount64()+timeout;
    owner = HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, sizeof(*owner));
    if (owner) owner->thread = GetCurrentThreadId();
    body = HeapAlloc(GetProcessHeap(), 0, BW_OWNER_PREPARATION_LIMIT);
    if (!owner || !body) goto done;
    owner->inventory = snapshot;
    memcpy(owner->operation, id, 37);
    used = removal_prefix(snapshot, id, body, owner->selection);
    if (!used) goto done;
    for (size_t i = 0; i < count; ++i) if (!strcmp(records[i].sid, sid)) {
        char raw[BW_CONSUMER_RECORD_LIMIT]; int size = bw_consumer_encode(&records[i], raw);
        if (size <= 0 || ++own > 64 || (size_t)size > BW_OWNER_PREPARATION_LIMIT-used) goto done;
        memcpy(body+used, raw, (size_t)size); used += (size_t)size;
    }
    if (!own || !sha256_text(body, used, owner->digest) || !removal_current(owner, 0) ||
        !(owner->launch = bw_owner_launch_removal(app, account, identity)) ||
        !(owner->channel = bw_owner_listen(sid, id)) || !bw_owner_launch_start(owner->launch, until) ||
        !bw_owner_accept(owner->channel, remaining(until, 10000)) ||
        !(owner->peer = bw_owner_peer_exit_handle(owner->channel)) ||
        !bw_owner_send(owner->channel, body, used, remaining(until, 10000)) ||
        !removal_received(owner, "inspected", until) || !removal_current(owner, 0)) goto done;
    owner->state = 1; ok = 1;
done:
    if (body) HeapFree(GetProcessHeap(), 0, body);
    if (!ok) { bw_owner_removal_release(owner); return NULL; }
    return owner;
}

int bw_owner_removal_prepare(BwOwnerRemoval *owner, DWORD timeout) {
    if (!timeout || timeout > 120000 || !owner || owner->state != 1 || !removal_current(owner, 0)) return 0;
    char body[96]; size_t length = removal_frame(owner, "prepare", body);
    ULONGLONG until = GetTickCount64()+timeout;
    owner->state = 2;
    if (!length || !bw_owner_send(owner->channel, body, length, remaining(until, 10000)) ||
        !removal_received(owner, "ready", until) || !removal_current(owner, 0)) return 0;
    owner->state = 3; return 1;
}

int bw_owner_removal_reservation(BwOwnerRemoval *owner, char body[192], DWORD *length) {
    if (!owner || !body || !length || owner->state != 3 || !removal_current(owner, 0) ||
        FAILED(StringCchPrintfA(body, 192, "branespace.windows_package_reservation.v1\n%s\n%s\n",
            owner->operation, owner->selection))) return 0;
    *length = (DWORD)strlen(body); return 1;
}

int bw_owner_removal_retire(BwOwnerRemoval *owner, DWORD timeout) {
    if (!timeout || timeout > 120000 || !owner || owner->state != 3 || !removal_current(owner, 1)) return 0;
    char body[96]; size_t length = removal_frame(owner, "retire", body);
    ULONGLONG until = GetTickCount64()+timeout;
    owner->state = 2;
    if (!length || !bw_owner_send(owner->channel, body, length, remaining(until, 10000)) ||
        !removal_received(owner, "completed", until)) return 0;
    bw_owner_close(owner->channel); owner->channel = NULL;
    if (WaitForSingleObject(owner->peer, remaining(until, 5000)) != WAIT_OBJECT_0 ||
        !bw_owner_launch_complete_removal(owner->launch, BW_OWNER_UPDATE_COMPLETED, remaining(until, 5000))) return 0;
    owner->state = 4; return 1;
}

int bw_owner_removal_cancel(BwOwnerRemoval *owner, DWORD timeout) {
    if (!timeout || timeout > 120000 || !owner || owner->thread != GetCurrentThreadId() ||
        (owner->state != 1 && owner->state != 3)) return 0;
    char body[96]; size_t length = removal_frame(owner, "cancel", body);
    ULONGLONG until = GetTickCount64()+timeout;
    owner->state = 2;
    if (!length || !bw_owner_send(owner->channel, body, length, remaining(until, 10000)) ||
        !removal_received(owner, "cancelled", until)) return 0;
    bw_owner_close(owner->channel); owner->channel = NULL;
    if (WaitForSingleObject(owner->peer, remaining(until, 5000)) != WAIT_OBJECT_0 ||
        !bw_owner_launch_complete_removal(owner->launch, BW_OWNER_UPDATE_CANCELLED, remaining(until, 5000))) return 0;
    owner->state = 4; return 1;
}

void bw_owner_removal_release(BwOwnerRemoval *owner) {
    if (!owner || owner->thread != GetCurrentThreadId()) return;
    bw_owner_close(owner->channel);
    bw_owner_launch_release(owner->launch);
    if (owner->peer) CloseHandle(owner->peer);
    HeapFree(GetProcessHeap(), 0, owner);
}

/* All-account removal retains its protected hold after every terminal reply.
 * The original inventory is borrowed; the fresh empty inventory and native
 * image-write custody stay owned here until the installer finishes or exits. */
enum removal_phase { REMOVAL_INSPECTED, REMOVAL_PREPARING, REMOVAL_PREPARED,
    REMOVAL_RESERVING, REMOVAL_RETIRING, REMOVAL_HELD, REMOVAL_TRANSFERRED, REMOVAL_CANCELLING, REMOVAL_CANCELLED };
struct bw_removal_group {
    BwConsumerSnapshot *inventory, *empty;
    BwOwnerRemoval **owners;
    BranespaceWindowsUpdateGuard *guard;
    wchar_t *application;
    size_t count;
    DWORD thread, intent_size;
    ULONGLONG until;
    char intent[192];
    enum removal_phase phase;
};

static int removal_group_current(BwRemovalGroup *group) {
    return group && group->thread == GetCurrentThreadId() && bw_consumers_current(group->inventory);
}

void bw_removal_group_release(BwRemovalGroup *group) {
    if (!group || group->thread != GetCurrentThreadId()) return;
    for (size_t i = 0; i < group->count; ++i) bw_owner_removal_release(group->owners[i]);
    if (group->owners) HeapFree(GetProcessHeap(), 0, group->owners);
    bw_consumers_release(group->empty);
    if (group->guard) branespace_windows_update_guard_close(group->guard);
    if (group->application) HeapFree(GetProcessHeap(), 0, group->application);
    HeapFree(GetProcessHeap(), 0, group);
}

BwRemovalGroup *bw_removal_group_open(BwConsumerSnapshot *inventory, const char *operation) {
    const wchar_t *application = bw_consumers_application(inventory);
    size_t count = 0, own = 0;
    const struct bw_consumer *records = bw_consumers_records(inventory, &count);
    if (!application || !records || count > BW_CONSUMER_LIMIT || !bw_consumers_current(inventory)) return NULL;
    for (size_t i = 0; i < count; ++i) {
        char raw[BW_CONSUMER_RECORD_LIMIT];
        if (!bw_consumer_encode(&records[i], raw) || strcmp(records[i].state, "active")) return NULL;
        int order = i ? strcmp(records[i-1].sid, records[i].sid) : -1;
        if (order > 0 || (i && !order && strcmp(records[i-1].registration, records[i].registration) >= 0)) return NULL;
        own = order ? 1 : own+1;
        if (own > 64) return NULL;
    }
    BwRemovalGroup *group = HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, sizeof(*group));
    if (!group) return NULL;
    group->thread = GetCurrentThreadId(); group->inventory = inventory;
    group->until = GetTickCount64()+120000;
    size_t bytes = (wcslen(application)+1)*sizeof(wchar_t);
    group->application = HeapAlloc(GetProcessHeap(), 0, bytes);
    if (!group->application) goto failed;
    memcpy(group->application, application, bytes);
    if (!bw_owner_removal_intent(inventory, operation, group->intent, &group->intent_size)) goto failed;
    if (count) {
        group->owners = HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, count*sizeof(*group->owners));
        if (!group->owners) goto failed;
    }
    for (size_t i = 0; i < count; ++i) {
        if (i && !strcmp(records[i-1].sid, records[i].sid)) continue;
        BwOwnerRemoval *owner = bw_owner_removal_open(inventory, records[i].sid, operation,
            remaining(group->until, 120000));
        if (!owner) goto failed;
        group->owners[group->count++] = owner;
    }
    if (!removal_group_current(group)) goto failed;
    return group;
failed:
    bw_removal_group_release(group);
    return NULL;
}

int bw_removal_group_prepare(BwRemovalGroup *group) {
    if (!group || group->phase != REMOVAL_INSPECTED || !remaining(group->until, 120000) ||
        !removal_group_current(group)) return 0;
    group->phase = REMOVAL_PREPARING;
    for (size_t i = 0; i < group->count; ++i) {
        char intent[192]; DWORD length = 0;
        if (!bw_owner_removal_prepare(group->owners[i], remaining(group->until, 120000)) ||
            !bw_owner_removal_reservation(group->owners[i], intent, &length) ||
            length != group->intent_size || memcmp(intent, group->intent, length)) return 0;
    }
    if (!removal_group_current(group)) return 0;
    group->phase = REMOVAL_PREPARED;
    return 1;
}

int bw_removal_group_cancel(BwRemovalGroup *group) {
    if (!group || group->thread != GetCurrentThreadId() ||
        (group->phase != REMOVAL_INSPECTED && group->phase != REMOVAL_PREPARING &&
         group->phase != REMOVAL_PREPARED)) return 0;
    group->phase = REMOVAL_CANCELLING;
    ULONGLONG until = GetTickCount64()+35000;
    int settled = 1;
    for (size_t i = 0; i < group->count; ++i)
        if (!bw_owner_removal_cancel(group->owners[i], remaining(until, 35000))) settled = 0;
    if (settled) group->phase = REMOVAL_CANCELLED;
    return settled;
}

int bw_removal_group_retire(BwRemovalGroup *group) {
    if (!group || group->phase != REMOVAL_PREPARED || !remaining(group->until, 120000) ||
        !removal_group_current(group)) return 0;
    for (size_t i = 0; i < group->count; ++i) {
        char intent[192]; DWORD length = 0;
        if (!bw_owner_removal_reservation(group->owners[i], intent, &length) ||
            length != group->intent_size || memcmp(intent, group->intent, length)) return 0;
    }
    if (!removal_group_current(group)) return 0;
    group->phase = REMOVAL_RESERVING; /* No cancellation or replay after this attempt. */
    if (branespace_windows_update_guard(group->application, group->intent, group->intent_size,
        BRANESPACE_GUARD_RESERVE, &group->guard) != BRANESPACE_GUARD_OK ||
        !removal_group_current(group) || bw_consumers_thaw(group->inventory) != BW_CONSUMERS_OK) return 0;
    group->phase = REMOVAL_RETIRING;
    for (size_t i = 0; i < group->count; ++i)
        if (!bw_owner_removal_retire(group->owners[i], remaining(group->until, 120000))) return 0;
    if (!bw_consumers_thawed(group->inventory)) return 0;
    /* Confirmed terminal replies include ordinary child exit and exact task
     * cleanup. Release installer-side native image readers before claiming. */
    for (size_t i = 0; i < group->count; ++i) {
        bw_owner_removal_release(group->owners[i]); group->owners[i] = NULL;
    }
    size_t count = 1;
    if (bw_consumers_freeze(group->application, 1, &group->empty) != BW_CONSUMERS_OK ||
        !bw_consumers_records(group->empty, &count) || count || !bw_consumers_current(group->empty) ||
        branespace_windows_update_guard_claim(group->guard) != BRANESPACE_GUARD_OK ||
        !bw_consumers_current(group->empty)) return 0;
    group->phase = REMOVAL_HELD;
    return 1;
}

int bw_removal_group_take_files(BwRemovalGroup *group, BranespaceWindowsUpdateGuard **guard,
    BwConsumerSnapshot **empty) {
    size_t count = 1;
    if (!guard || !empty) return 0;
    *guard = NULL; *empty = NULL;
    if (!group || group->thread != GetCurrentThreadId() || group->phase != REMOVAL_HELD ||
        !group->guard || !bw_consumers_records(group->empty, &count) || count ||
        !bw_consumers_current(group->empty)) return 0;
    group->phase = REMOVAL_TRANSFERRED;
    if (!bw_consumers_retire_snapshot(group->inventory)) return 0;
    *guard = group->guard; group->guard = NULL;
    *empty = group->empty; group->empty = NULL;
    return 1;
}
