/* The DNF plugin itself is unloaded during helper removal. Keep the public
 * inventory frozen through that RPM operation. This never opens a home. */
#define _GNU_SOURCE
#include "../../../tools/web_shell/package_linux/consumer_registry.h"
#include "../../../tools/web_shell/package_retirement/guard.h"
#include "../../../tools/web_shell/package_retirement/recovery_files.h"
#include <dirent.h>
#include <errno.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

static const char app[] = "/opt/branespace";
static const char registry[] = "/opt/.branespace.branespace-consumers";

static int absent(const char *path) {
    struct stat info;
    return lstat(path, &info) == -1 && errno == ENOENT;
}

static int journals_settled(void) {
    const char *path = "/opt/.branespace.branespace-package-updates";
    if (absent(path)) return 1;
    if (!branespace_removal_root_path(path)) return 0;
    DIR *entries = opendir(path);
    if (!entries) return 0;
    int done = 0;
    for (size_t count = 0; count < 100000; count++) {
        errno = 0;
        struct dirent *entry = readdir(entries);
        if (!entry) { done = !errno; break; }
        if (!strcmp(entry->d_name, ".") || !strcmp(entry->d_name, "..")) continue;
        if (!branespace_package_removal_request_valid(app, "dnf", "branespace", entry->d_name)) break;
        char file[384], state[32];
        snprintf(file, sizeof(file), "%s/%s/state", path, entry->d_name);
        if (!branespace_removal_read(file, 0600, state, sizeof(state)) ||
            (strcmp(state, "completed\n") && strcmp(state, "cancelled\n"))) break;
    }
    closedir(entries);
    return done;
}

static int removal_settled(void) {
    const char *directory = "/var/lib/branespace/package-removal-recovery";
    if (absent(directory)) return absent(registry);
    char intent[1024], copy[1024], path[256], receipt[1024], *cursor, *id, *manager, *application, *coordinates;
    if (!branespace_removal_root_path(directory) ||
        !branespace_removal_read("/var/lib/branespace/package-removal-recovery/intent", 0400, intent, sizeof(intent))) return 0;
    strcpy(copy, intent);
    cursor = copy;
    const char *schema = strsep(&cursor, "\n");
    id = strsep(&cursor, "\n"); manager = strsep(&cursor, "\n"); application = strsep(&cursor, "\n");
    coordinates = strsep(&cursor, "\n");
    if (strcmp(schema, "branespace.package_removal.v1") || !application || strcmp(application, app) ||
        !branespace_package_removal_request_valid(app, manager, coordinates, id) || strcmp(manager, "dnf")) return 0;
    snprintf(path, sizeof(path), "/opt/.branespace.branespace-update-completed-%s", id);
    return branespace_removal_read(path, 0444, receipt, sizeof(receipt)) && !strcmp(receipt, intent);
}

void *brane_dnf4_cleanup(void) {
    if (getuid() || geteuid() || getgid() != getegid() ||
        !branespace_removal_root_path("/opt") || !branespace_removal_root_path("/var/lib") ||
        !absent(app) || !absent("/opt/.branespace.branespace-update-pending") ||
        !absent("/usr/bin/branespace") || !absent("/usr/share/applications/branespace.desktop")) return NULL;
    struct brane_consumer_snapshot *held = calloc(1, sizeof(*held));
    if (!held) return NULL;
    held->parent = held->directory = -1;
    if ((!absent(registry) && (branespace_consumer_registry_freeze(app, held) != BRANE_CONSUMERS_OK ||
        held->count || !branespace_consumer_registry_current(held))) || !journals_settled() || !removal_settled()) {
        branespace_consumer_registry_release(held);
        free(held);
        return NULL;
    }
    return held;
}

void brane_dnf4_cleanup_close(void *state) {
    if (state) branespace_consumer_registry_release(state);
    free(state);
}
