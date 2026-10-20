/* Explicit completion after native removal has deleted its application/hook.
 * No package operation, owner command, interpreter or private home is opened. */
#define _GNU_SOURCE
#include "guard.h"
#include "recovery_database.h"
#include "recovery_files.h"
#include "../native/update_custody.h"
#include <limits.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

int branespace_removal_recovery_command(int argc, char **argv) {
    (void)argv;
    if (argc != 2 || getuid() || geteuid() || getgid() != getegid() ||
        !branespace_validate_package_guard_image()) {
        fputs("Package removal repair requires the retained native helper and administrator authority.\n", stderr);
        return 126;
    }
    char image[PATH_MAX], directory[256], path[320], intent[1024], parsed[1024], pending[1024];
    ssize_t size = readlink("/proc/self/exe", image, sizeof(image) - 1);
    if (size <= 0 || size >= (ssize_t)sizeof(image) - 1) return 126;
    image[size] = '\0';
    const char *application = NULL;
    for (int i = 0; i < 2; i++) {
        const char *candidate = i ? "/opt/branespace-rd" : "/opt/branespace";
        if (!branespace_removal_directory(candidate, directory)) return 126;
        snprintf(path, sizeof(path), "%s/BranespacePackageGuard", directory);
        if (!strcmp(path, image)) { application = candidate; break; }
    }
    if (!application) return 126;
    snprintf(path, sizeof(path), "%s/intent", directory);
    const char *error = "The retained removal record is unavailable or changed.";
    if (!branespace_removal_read(path, 0400, intent, sizeof(intent))) goto fail;
    strcpy(parsed, intent);
    char *fields[6], *cursor = parsed;
    for (int i = 0; i < 6; i++) {
        fields[i] = cursor;
        cursor = strchr(cursor, '\n');
        if (!cursor) goto fail;
        *cursor++ = '\0';
    }
    if (*cursor || strcmp(fields[0], "branespace.package_removal.v1") || strcmp(fields[3], application) ||
        (strcmp(fields[2], "apt") && strcmp(fields[2], "dnf"))) goto fail;
    struct brane_removal_database database;
    error = "The native package database is unavailable or busy. Wait for other package operations to finish, then retry.";
    if (!branespace_removal_database_open(fields[2], &database)) goto fail;
    snprintf(path, sizeof(path), "/opt/.%s.branespace-update-pending", strrchr(application, '/') + 1);
    error = "The exact pending removal is unavailable or changed. No hold was cleared.";
    struct brane_package_removal *guard = NULL;
    if (!branespace_removal_read(path, 0600, pending, sizeof(pending)) || strcmp(intent, pending)) goto close;
    if (branespace_package_removal_begin(application, fields[2], fields[4], fields[1], &guard) != 1) {
        error = "The removal hold or startup inventory changed. No hold was cleared.";
        goto close;
    }
    error = "Package removal is incomplete: the package, its integration or application files remain. Nothing was deleted.";
    if (!branespace_removal_database_absent(&database, fields[2], strrchr(application, '/') + 1, fields[4]) ||
        !branespace_package_removal_complete(guard)) goto close;
    branespace_package_removal_close(guard);
    branespace_removal_database_close(&database);
    puts("Package removal finished. Instance data was retained.");
    return 0;
close:
    branespace_package_removal_close(guard);
    branespace_removal_database_close(&database);
fail:
    fprintf(stderr, "%s\n", error);
    return 75;
}
