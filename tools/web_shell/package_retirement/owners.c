/* Root sees only UID/registration coordinates and closed participant states. */
#define _GNU_SOURCE
#include "owners.h"
#include "../package_linux/owner_update.h"
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

static long long milliseconds(void) {
    struct timespec value;
    return clock_gettime(CLOCK_MONOTONIC, &value) ? -1 :
        (long long)value.tv_sec * 1000 + value.tv_nsec / 1000000;
}

static int remaining(long long deadline) {
    long long now = milliseconds(), left = deadline - now;
    return now >= 0 && left > 0 && left <= 120000 ? (int)left : 0;
}

int branespace_package_retire_owners(const char *application, const char *operation) {
    if (getuid() != 0 || geteuid() != 0 || !application ||
        (strcmp(application, "/opt/branespace") && strcmp(application, "/opt/branespace-rd"))) return 0;
    struct brane_consumer_snapshot inventory = {.parent = -1, .directory = -1};
    if (branespace_consumer_registry_freeze(application, &inventory) != BRANE_CONSUMERS_OK) return 0;
    struct brane_owner_update *owners = calloc(inventory.count + 1, sizeof(*owners));
    size_t count = 0;
    int success = 0;
    long long start = milliseconds(), deadline = start < 0 ? 0 : start + 120000;
    if (!owners || start < 0) goto done;
    for (size_t i = 0; i < inventory.count; i++) {
        uid_t uid = inventory.records[i].uid;
        if (i && uid == inventory.records[i - 1].uid) continue;
        if (!branespace_owner_retirement_start(application, operation, &inventory,
                uid, &owners[count++], remaining(deadline))) goto done;
    }
    for (size_t i = 0; i < count; i++)
        if (!branespace_owner_update_step(&owners[i], "prepare", remaining(deadline))) goto done;
    if (!branespace_consumer_registry_current(&inventory)) goto done;
    /* Every private owner now retains its own registration/operator custody.
     * Ordinary-account CAS must be able to take the public registry lease.
     * Other accounts may register meanwhile: the final empty-inventory guard
     * observes them and postpones file removal. No stale scan licenses removal. */
    branespace_consumer_registry_release(&inventory);
    for (size_t i = 0; i < count; i++)
        if (!branespace_owner_update_step(&owners[i], "retire", remaining(deadline))) goto done;
    success = 1;
done:
    branespace_consumer_registry_release(&inventory);
    /* Drop all streams first so prepared peers can cancel concurrently. Only
     * owned temporary workers may be terminated; existing services are separate. */
    for (size_t i = 0; i < count; i++)
        if (owners[i].socket >= 0) shutdown(owners[i].socket, SHUT_WR);
    start = milliseconds();
    deadline = start < 0 ? 0 : start + 35000;
    for (size_t i = 0; i < count; i++)
        branespace_owner_update_close_bounded(&owners[i], remaining(deadline));
    free(owners);
    return success;
}
