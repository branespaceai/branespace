/* Installer composition of public inventory, fixed account launch and channel.
 * Private registration matching stays in the ordinary account's native entry. */
#define _WIN32_WINNT 0x0A00
#include "owner_inspection.h"
#include "owner_launch.h"
#include "owner_channel.h"
#include "owner_command.h"
#include "application_files.h"
#include <bcrypt.h>
#include <string.h>

#ifndef BRANESPACE_WINDOWS_INSTALLER
#error This coordinator belongs only to the native installation owner.
#endif

static int request(const BwConsumerSnapshot *snapshot, const char *sid,
                   const wchar_t *installed, char *body, size_t *length, char expected[67]) {
    const char *header = installed ? BW_OWNER_PREFLIGHT_SCHEMA : BW_OWNER_INSPECTION_SCHEMA;
    size_t count = 0, own = 0, used = strlen(header);
    const struct bw_consumer *records = bw_consumers_records(snapshot, &count);
    BCRYPT_ALG_HANDLE algorithm = NULL;
    BCRYPT_HASH_HANDLE hash = NULL;
    BYTE digest[32];
    int ok = 0;
    if (!records || count > BW_CONSUMER_LIMIT ||
        BCryptOpenAlgorithmProvider(&algorithm, BCRYPT_SHA256_ALGORITHM, NULL, 0) < 0 ||
        BCryptCreateHash(algorithm, &hash, NULL, 0, NULL, 0, 0) < 0) goto done;
    memcpy(body, header, used);
    if (installed) {
        char path[BW_OWNER_APPLICATION_LIMIT + 1];
        int bytes = WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, installed, -1,
            path, sizeof(path), NULL, NULL);
        if (bytes <= 1) goto done;
        for (int i = 0; i < bytes - 1; ++i)
            if ((unsigned char)path[i] < 32 || path[i] == 127) goto done;
        path[bytes - 1] = '\n';
        if (BCryptHashData(hash, (PUCHAR)path, (ULONG)bytes, 0) < 0) goto done;
        memcpy(body + used, path, (size_t)bytes); used += (size_t)bytes;
    }
    for (size_t i = 0; i < count; ++i) if (!strcmp(records[i].sid, sid)) {
        char raw[BW_CONSUMER_RECORD_LIMIT];
        int size = bw_consumer_encode(&records[i], raw);
        if (size <= 0 || strcmp(records[i].state, "active") ||
            ++own > BW_OWNER_INSPECTION_RECORDS || (size_t)size > BW_OWNER_INSPECTION_LIMIT - used ||
            BCryptHashData(hash, (PUCHAR)raw, (ULONG)size, 0) < 0) goto done;
        memcpy(body + used, raw, (size_t)size); used += (size_t)size;
    }
    if (!own || BCryptFinishHash(hash, digest, sizeof(digest), 0) < 0) goto done;
    memcpy(expected, "1\n", 2);
    const char digits[] = "0123456789abcdef";
    for (unsigned i = 0; i < 32; ++i) {
        expected[2 + i * 2] = digits[digest[i] >> 4];
        expected[3 + i * 2] = digits[digest[i] & 15];
    }
    expected[66] = '\n'; *length = used; ok = 1;
done:
    if (hash) BCryptDestroyHash(hash);
    if (algorithm) BCryptCloseAlgorithmProvider(algorithm, 0);
    return ok;
}

static DWORD remaining(ULONGLONG until, DWORD limit) {
    ULONGLONG now = GetTickCount64();
    if (now >= until) return 0;
    return until - now < limit ? (DWORD)(until - now) : limit;
}

static int inspect(const BwConsumerSnapshot *snapshot, BwVerifiedCandidate *candidate,
                   const char *owner_sid, const char *request_id) {
    BwOwnerLaunch *launch = NULL;
    BwOwnerChannel *channel = NULL;
    char *body = NULL, expected[67], response[67];
    wchar_t owner[184], identity[37];
    size_t size = 0, received = 0;
    int result = BW_CONSUMERS_UNAVAILABLE;
    const wchar_t *installed = bw_consumers_application(snapshot);
    const wchar_t *application = candidate ? bw_candidate_application(candidate) : installed;
    if (!installed || !application || !owner_sid || !request_id ||
        (candidate && !bw_disjoint_applications(installed, application)) ||
        !MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, owner_sid, -1, owner, 184) ||
        !MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, request_id, -1, identity, 37)) goto done;
    if (!bw_consumers_current(snapshot)) { result = BW_CONSUMERS_CHANGED; goto done; }
    body = HeapAlloc(GetProcessHeap(), 0, BW_OWNER_INSPECTION_LIMIT);
    if (!body || !request(snapshot, owner_sid, candidate ? installed : NULL, body, &size, expected)) goto done;
    /* Validate and prepare without creating a task. The listener must exist
     * before Run can start the ordinary entry, which immediately connects. */
    launch = candidate ? bw_owner_launch_preflight(application, owner, identity) :
        bw_owner_launch_prepare(application, owner, identity);
    if (!launch || !(channel = bw_owner_listen(owner_sid, request_id))) goto done;
    ULONGLONG until = GetTickCount64() + 120000;
    if (!bw_owner_launch_start(launch, until)) goto done;
    DWORD budget = remaining(until, 10000);
    if (!budget || !bw_owner_accept(channel, budget)) goto done;
    budget = remaining(until, 10000);
    if (!budget || !bw_owner_send(channel, body, size, budget)) goto done;
    budget = remaining(until, 120000);
    if (!budget || !bw_owner_receive(channel, response, sizeof(response), &received, budget) ||
        received != sizeof(expected) || memcmp(response, expected, sizeof(expected))) goto done;
    result = BW_CONSUMERS_OK;
done:
    bw_owner_close(channel);
    /* Close the transport before settling this exact read-only task. No Core,
     * startup task or mutating owner participant is stoppable through this API. */
    if (launch) {
        if (!bw_owner_launch_finish(launch, 5000)) result = BW_CONSUMERS_UNSETTLED;
        bw_owner_launch_release(launch);
    }
    if (body) HeapFree(GetProcessHeap(), 0, body);
    if (result == BW_CONSUMERS_OK && (!bw_consumers_current(snapshot) ||
        (candidate && !bw_candidate_current(candidate)))) result = BW_CONSUMERS_CHANGED;
    return result;
}

int bw_inspect_registered_owner(const BwConsumerSnapshot *snapshot,
                               const char *owner_sid, const char *request_id) {
    return inspect(snapshot, NULL, owner_sid, request_id);
}
int bw_preflight_registered_owner(const BwConsumerSnapshot *snapshot,
    BwVerifiedCandidate *candidate, const char *owner_sid, const char *request_id) {
    return candidate ? inspect(snapshot, candidate, owner_sid, request_id) : BW_CONSUMERS_UNAVAILABLE;
}
