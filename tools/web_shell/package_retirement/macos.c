/* The vendor owns these files; Homebrew owns its separate installed receipt. */
#include "macos.h"
#include "guard.h"
#include "owners.h"
#include "recovery_files.h"
#include "../native/application_guard.h"
#include "../native/update_custody.h"
#include "../package_linux/consumer_registry.h"
#include <errno.h>
#include <fcntl.h>
#include <fts.h>
#include <limits.h>
#include <mach-o/dyld.h>
#include <pthread.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

struct removal_record {
    char raw[1024], parsed[1024];
    char *fields[6];
};

static int read_record(const char *directory, struct removal_record *record) {
    char path[PATH_MAX];
    int size = snprintf(path, sizeof(path), "%s/intent", directory);
    if (size <= 0 || size >= (int)sizeof(path) ||
        !branespace_removal_read(path, 0400, record->raw, sizeof(record->raw))) return 0;
    strcpy(record->parsed, record->raw);
    char *cursor = record->parsed;
    for (int i = 0; i < 6; i++) {
        record->fields[i] = cursor;
        cursor = strchr(cursor, '\n');
        if (!cursor) return 0;
        *cursor++ = '\0';
    }
    return !*cursor && !strcmp(record->fields[0], "branespace.package_removal.v1") &&
        !strcmp(record->fields[2], "homebrew");
}

static int completed(const char *application, const char *coordinates) {
    char directory[256];
    struct removal_record record;
    struct stat value;
    if (!branespace_removal_directory(application, directory) ||
        !read_record(directory, &record) || strcmp(record.fields[3], application) ||
        strcmp(record.fields[4], coordinates) || !lstat(application, &value) || errno != ENOENT) return 0;
    struct brane_consumer_snapshot inventory = {.parent = -1, .directory = -1};
    int result = branespace_consumer_registry_freeze(application, &inventory);
    if (result == BRANE_CONSUMERS_OK)
        result = !inventory.count && branespace_consumer_registry_current(&inventory) &&
            branespace_application_update_completed(application, record.fields[1], record.raw, strlen(record.raw));
    else result = 0;
    branespace_consumer_registry_release(&inventory);
    return result;
}

static int removable_tree(const char *application) {
    struct stat root;
    if (lstat(application, &root)) return errno == ENOENT;
    if (!S_ISDIR(root.st_mode) || root.st_uid != 0 || (root.st_mode & 0022)) return 0;
    char *paths[] = {(char *)application, NULL};
    FTS *tree = fts_open(paths, FTS_PHYSICAL | FTS_NOCHDIR | FTS_XDEV, NULL);
    if (!tree) return 0;
    int result = 1;
    for (;;) {
        errno = 0;
        FTSENT *entry = fts_read(tree);
        if (!entry) { if (errno) result = 0; break; }
        if (entry->fts_info == FTS_ERR || entry->fts_info == FTS_DNR || entry->fts_info == FTS_NS) {
            result = 0; break;
        }
        const struct stat *facts = entry->fts_statp;
        if (!facts || facts->st_dev != root.st_dev || facts->st_uid != 0 ||
            (!S_ISLNK(facts->st_mode) && (facts->st_mode & 0022)) ||
            (!S_ISDIR(facts->st_mode) && !S_ISREG(facts->st_mode) && !S_ISLNK(facts->st_mode)) ||
            (!S_ISDIR(facts->st_mode) && facts->st_nlink != 1)) {
            result = 0; break;
        }
    }
    if (fts_close(tree)) result = 0;
    return result;
}

static long long milliseconds(void) {
    struct timespec now;
    return clock_gettime(CLOCK_MONOTONIC, &now) ? -1 : (long long)now.tv_sec * 1000 + now.tv_nsec / 1000000;
}

static int remove_files(const char *application, struct brane_package_removal *guard) {
    if (!removable_tree(application) || !branespace_package_removal_current(guard)) return 0;
    long long started = milliseconds();
    if (started < 0) return 0;
    pid_t child = fork();
    if (!child) {
        if (branespace_close_other_descriptors(NULL, 0) != 1) _exit(75);
        char *const arguments[] = {"/bin/rm", "-rf", "--", (char *)application, NULL};
        char *const environment[] = {"PATH=/usr/bin:/bin", "LC_ALL=C", "HOME=/var/root", NULL};
        execve(arguments[0], arguments, environment);
        _exit(75);
    }
    if (child < 0) return 0;
    int status = 0;
    for (;;) {
        pid_t ended = waitpid(child, &status, WNOHANG);
        if (ended == child) return WIFEXITED(status) && WEXITSTATUS(status) == 0;
        if (ended < 0) { if (errno == EINTR) continue; return 0; }
        long long now = milliseconds();
        if (now < started || now - started >= 120000 || !branespace_package_removal_current(guard)) break;
        struct timespec delay = {.tv_sec = 0, .tv_nsec = 20000000};
        nanosleep(&delay, NULL);
    }
    /* This exact child only removes the admitted application. An interrupted
     * removal retains its durable hold; the owner must explicitly retry. */
    kill(child, SIGKILL);
    while (waitpid(child, NULL, 0) < 0 && errno == EINTR) {}
    return 0;
}

static int execute_removal(const char *application, const char *coordinates,
    const char *operation, int finish_only) {
    char directory[256], pending[PATH_MAX], image[PATH_MAX], canonical[PATH_MAX];
    uint32_t capacity = sizeof(image);
    if (!branespace_package_removal_request_valid(application, "homebrew", coordinates, operation) ||
        !branespace_removal_directory(application, directory)) return 126;
    size_t application_size = strlen(application);
    if (_NSGetExecutablePath(image, &capacity) || !realpath(image, canonical) || strcmp(image, canonical) ||
        (!strncmp(image, application, application_size) && image[application_size] == '/')) return 126;
    if (completed(application, coordinates)) return 0;
    char parent[256];
    strcpy(parent, directory); *strrchr(parent, '/') = '\0';
    int size = snprintf(pending, sizeof(pending), "%s/.%s.branespace-update-pending",
        parent, strrchr(application, '/') + 1);
    if (size <= 0 || size >= (int)sizeof(pending)) return 126;
    struct stat value;
    if (lstat(pending, &value)) {
        if (errno != ENOENT || finish_only || !branespace_removal_retain(application) ||
            branespace_package_retire_owners(application, operation) != BRANE_CONSUMERS_OK) return 75;
    } else if (!branespace_removal_retain(application)) return 75;
    struct brane_package_removal *guard = NULL;
    if (branespace_package_removal_begin(application, "homebrew", coordinates, operation, &guard) != BRANE_CONSUMERS_OK)
        return 75;
    int result = (finish_only || remove_files(application, guard)) && branespace_package_removal_complete(guard);
    branespace_package_removal_close(guard);
    return result ? 0 : 75;
}

int branespace_macos_package_removal_command(int argc, char **argv) {
    if (getuid() || geteuid() || getgid() != getegid() || pthread_is_threaded_np() ||
        !branespace_validate_package_guard_image() ||
        branespace_close_other_descriptors(NULL, 0) != 1) {
        fputs("Application removal requires the retained native helper and administrator authority.\n", stderr);
        return 126;
    }
    signal(SIGCHLD, SIG_DFL);
    signal(SIGPIPE, SIG_IGN);
    int result = 126;
    if (argc == 5 && !strcmp(argv[1], "--branespace-package-remove")) {
        result = execute_removal(argv[2], argv[3], argv[4], 0);
    } else if (argc == 2 && !strcmp(argv[1], "--branespace-finish-package-removal")) {
        char image[PATH_MAX], directory[PATH_MAX], expected[PATH_MAX], recovery[256];
        uint32_t capacity = sizeof(image);
        struct removal_record record;
        if (_NSGetExecutablePath(image, &capacity) || !realpath(image, directory) || strcmp(image, directory)) return 126;
        char *slash = strrchr(directory, '/');
        if (!slash || slash == directory) return 126;
        *slash = '\0';
        if (!read_record(directory, &record) || !branespace_removal_directory(record.fields[3], recovery)) return 126;
        int size = snprintf(expected, sizeof(expected), "%s/BranespacePackageGuard", recovery);
        if (size <= 0 || size >= (int)sizeof(expected) || strcmp(image, expected)) return 126;
        result = execute_removal(record.fields[3], record.fields[4], record.fields[1], 1);
    }
    if (!result) puts("Application files removed. Instance data was retained.");
    else if (result == 75) fputs("Application removal is incomplete. Retained custody requires explicit removal or repair.\n", stderr);
    return result;
}
