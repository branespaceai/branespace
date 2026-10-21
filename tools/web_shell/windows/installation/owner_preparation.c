/* Installer side of one exact ordinary-account pre-stop transaction. */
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
    char digest[65];
    int state; /* 1 inspected; 2 dispatch started/unknown; 3 ready; 4 terminal. */
};

static int request(const BwConsumerSnapshot *snapshot, BwVerifiedCandidate *candidate,
    const char *sid, const char *id, char *body, size_t *length, char digest_text[65]) {
    char archive[65], compatibility[65], path[BW_OWNER_APPLICATION_LIMIT+1];
    const wchar_t *installed = bw_consumers_application(snapshot);
    const char *inventory = bw_consumers_digest(snapshot);
    size_t count = 0, own = 0, used;
    const struct bw_consumer *records = bw_consumers_records(snapshot, &count);
    BCRYPT_ALG_HANDLE algorithm = NULL; BCRYPT_HASH_HANDLE hash = NULL;
    BYTE digest[32]; int ok = 0;
    if (!installed || !inventory || strlen(inventory) != 64 || !records || count > BW_CONSUMER_LIMIT ||
        !bw_candidate_selection_digests(candidate, archive, compatibility)) return 0;
    int bytes = WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, installed, -1,
        path, sizeof(path), NULL, NULL);
    if (bytes <= 1) return 0;
    for (int i = 0; i < bytes-1; ++i)
        if ((unsigned char)path[i] < 32 || path[i] == 127) return 0;
    if (FAILED(StringCchPrintfA(body, BW_OWNER_PREPARATION_LIMIT, "%s%s\n%s\n%s\n%s\n%s\n",
        BW_OWNER_PREPARATION_SCHEMA, id, inventory, archive, compatibility, path))) return 0;
    used = strlen(body);
    for (size_t i = 0; i < count; ++i) if (!strcmp(records[i].sid, sid)) {
        char raw[BW_CONSUMER_RECORD_LIMIT]; int size = bw_consumer_encode(&records[i], raw);
        if (size <= 0 || strcmp(records[i].state, "active") || ++own > 64 ||
            (size_t)size > BW_OWNER_PREPARATION_LIMIT - used) return 0;
        memcpy(body+used, raw, (size_t)size); used += (size_t)size;
    }
    if (!own || BCryptOpenAlgorithmProvider(&algorithm, BCRYPT_SHA256_ALGORITHM, NULL, 0) < 0 ||
        BCryptCreateHash(algorithm, &hash, NULL, 0, NULL, 0, 0) < 0 ||
        BCryptHashData(hash, (PUCHAR)body, (ULONG)used, 0) < 0 ||
        BCryptFinishHash(hash, digest, sizeof(digest), 0) < 0) goto done;
    const char digits[] = "0123456789abcdef";
    for (unsigned i = 0; i < 32; ++i) {
        digest_text[i*2] = digits[digest[i] >> 4]; digest_text[i*2+1] = digits[digest[i] & 15];
    }
    digest_text[64] = '\0'; *length = used; ok = 1;
done:
    if (hash) BCryptDestroyHash(hash);
    if (algorithm) BCryptCloseAlgorithmProvider(algorithm, 0);
    return ok;
}

static size_t frame(BwOwnerPreparation *owner, const char *phase, char body[96]) {
    if (FAILED(StringCchPrintfA(body, 96, "%s\n%s\n", phase, owner->digest))) return 0;
    return strlen(body);
}

static int received(BwOwnerPreparation *owner, const char *phase) {
    char body[96], actual[96]; size_t length = frame(owner, phase, body), count = 0;
    return length && bw_owner_receive(owner->channel, actual, sizeof(actual), &count, 120000) &&
        count == length && !memcmp(actual, body, length);
}

static int current(BwOwnerPreparation *owner) {
    return owner && owner->thread == GetCurrentThreadId() &&
        bw_consumers_current(owner->inventory) && bw_candidate_current(owner->candidate);
}

BwOwnerPreparation *bw_owner_preparation_open(const BwConsumerSnapshot *snapshot,
    BwVerifiedCandidate *candidate, const char *sid, const char *id) {
    const wchar_t *installed = bw_consumers_application(snapshot);
    const wchar_t *application = bw_candidate_application(candidate);
    wchar_t account[184], identity[37];
    char *body = NULL; size_t length = 0;
    BwOwnerPreparation *owner = NULL; int ok = 0;
    if (!installed || !application || !sid || !id || strlen(id) != 36 ||
        !bw_disjoint_applications(installed, application) ||
        !MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, sid, -1, account, 184) ||
        !MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, id, -1, identity, 37)) return NULL;
    owner = HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, sizeof(*owner));
    body = HeapAlloc(GetProcessHeap(), 0, BW_OWNER_PREPARATION_LIMIT);
    if (!owner || !body) goto done;
    owner->inventory = snapshot; owner->candidate = candidate; owner->thread = GetCurrentThreadId();
    if (!current(owner) || !request(snapshot, candidate, sid, id, body, &length, owner->digest) ||
        !(owner->launch = bw_owner_launch_update(application, account, identity)) ||
        !(owner->channel = bw_owner_listen(sid, id)) || !bw_owner_launch_start(owner->launch) ||
        !bw_owner_accept(owner->channel, 10000) || !bw_owner_send(owner->channel, body, length, 10000) ||
        !received(owner, "inspected") || !current(owner)) goto done;
    owner->state = 1; ok = 1;
done:
    if (body) HeapFree(GetProcessHeap(), 0, body);
    if (!ok) { bw_owner_preparation_release(owner); return NULL; }
    return owner;
}

int bw_owner_preparation_prepare(BwOwnerPreparation *owner) {
    if (!owner || owner->state != 1 || !current(owner)) return 0;
    char body[96]; size_t length = frame(owner, "prepare", body);
    owner->state = 2;
    if (!length || !bw_owner_send(owner->channel, body, length, 10000) ||
        !received(owner, "ready") || !current(owner)) return 0;
    owner->state = 3; return 1;
}

int bw_owner_preparation_cancel(BwOwnerPreparation *owner) {
    if (!owner || owner->thread != GetCurrentThreadId() ||
        (owner->state != 1 && owner->state != 3)) return 0;
    char body[96]; size_t length = frame(owner, "cancel", body);
    owner->state = 2;
    if (!length || !bw_owner_send(owner->channel, body, length, 10000) ||
        !received(owner, "cancelled")) return 0;
    bw_owner_close(owner->channel); owner->channel = NULL;
    if (!bw_owner_launch_complete_update(owner->launch, BW_OWNER_UPDATE_CANCELLED, 5000)) return 0;
    owner->state = 4; return 1;
}

void bw_owner_preparation_release(BwOwnerPreparation *owner) {
    if (!owner) return;
    /* EOF asks the pre-stop child to cancel cooperatively. Without an exact
     * terminal reply its task remains registered, even when it later exits. */
    bw_owner_close(owner->channel);
    bw_owner_launch_release(owner->launch);
    HeapFree(GetProcessHeap(), 0, owner);
}
