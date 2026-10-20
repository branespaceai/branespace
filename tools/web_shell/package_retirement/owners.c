/* Root sees only UID/registration coordinates and closed participant states. */
#if defined(__linux__)
#define _GNU_SOURCE
#elif !defined(__APPLE__)
#error "Package owner retirement requires an admitted native platform"
#endif
#include "owners.h"
#include "../package_linux/owner_update.h"
#include "../native/update_custody.h"
#include <signal.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#if defined(__APPLE__)
#include <mach-o/dyld.h>
#endif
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
    if (getuid() != 0 || geteuid() != 0 || getgid() != getegid() || !application ||
        !operation || strnlen(operation, 37) != 36) return 0;
    for (size_t i = 0; i < 36; i++) {
        if (i == 8 || i == 13 || i == 18 || i == 23) {
            if (operation[i] != '-') return 0;
        } else if (!((operation[i] >= '0' && operation[i] <= '9') ||
            (operation[i] >= 'a' && operation[i] <= 'f'))) return 0;
    }
#if defined(__linux__)
    if (strcmp(application, "/opt/branespace") && strcmp(application, "/opt/branespace-rd")) return 0;
#endif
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

int branespace_package_retirement_command(int argc, char **argv) {
    /* This fixed native entry retires registrations only. Its installation owner
     * must subsequently freeze an empty inventory under the file-removal guard.
     * No success here grants permission to delete application or private files. */
    if (argc != 4 || strcmp(argv[1], "--branespace-package-retire") ||
        getuid() != 0 || geteuid() != 0 || getgid() != getegid() ||
        branespace_validate_package_guard_image() != 1 ||
        branespace_close_other_descriptors(NULL, 0) != 1) return 75;
    char executable[PATH_MAX], canonical[PATH_MAX];
#if defined(__APPLE__)
    uint32_t capacity = sizeof(executable);
    if (_NSGetExecutablePath(executable, &capacity)) return 75;
#else
    ssize_t length = readlink("/proc/self/exe", executable, sizeof(executable) - 1);
    if (length <= 0 || (size_t)length >= sizeof(executable) - 1) return 75;
    executable[length] = '\0';
#endif
    size_t size = strnlen(argv[2], PATH_MAX);
    if (!realpath(executable, canonical) || strcmp(executable, canonical) ||
        !size || size >= PATH_MAX ||
        (!strncmp(executable, argv[2], size) && executable[size] == '/')) return 75;
    signal(SIGPIPE, SIG_IGN);
    struct sigaction action = {.sa_handler = SIG_DFL};
    sigemptyset(&action.sa_mask);
    if (sigaction(SIGCHLD, &action, NULL)) return 75;
    return branespace_package_retire_owners(argv[2], argv[3]) ? 0 : 75;
}
