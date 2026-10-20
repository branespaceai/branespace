/* Native terminal package removal. No interpreter, home or database access. */
#define _GNU_SOURCE
#include "guard.h"
#include "recovery_files.h"
#include "../native/application_guard.h"
#include "../package_linux/consumer_registry.h"
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

static const char schema[] = "branespace.package_removal.v1\n";

struct brane_package_removal {
    char application[PATH_MAX], operation[37], intent[1024];
    size_t length;
    int files[4];
    struct brane_consumer_snapshot inventory;
};

static int identifier(const char *text) {
    if (!text || strnlen(text, 37) != 36) return 0;
    for (size_t i = 0; i < 36; i++) {
        if (i == 8 || i == 13 || i == 18 || i == 23) {
            if (text[i] != '-') return 0;
        } else if (!((text[i] >= '0' && text[i] <= '9') || (text[i] >= 'a' && text[i] <= 'f'))) return 0;
    }
    return 1;
}

static int package_coordinates(const char *text) {
    if (!text || !text[0] || strnlen(text, 513) > 512) return 0;
    for (const char *p = text; *p; p++)
        if (!((*p >= 'a' && *p <= 'z') || (*p >= 'A' && *p <= 'Z') ||
            (*p >= '0' && *p <= '9') || strchr("-_.+~^:", *p))) return 0;
    return 1;
}

static int retained_intent(struct brane_package_removal *removal, char raw[1024]) {
    char marker[128];
    snprintf(marker, sizeof(marker), ".%s.branespace-update-pending",
        strrchr(removal->application, '/') + 1);
    int fd = openat(removal->inventory.parent, marker, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC);
    struct stat facts;
    int result = 0;
    if (fd < 0) return 0;
    if (fstat(fd, &facts) || !S_ISREG(facts.st_mode) || facts.st_uid != 0 ||
        facts.st_nlink != 1 || (facts.st_mode & 07777) != 0600 ||
        facts.st_size <= (off_t)(sizeof(schema) - 1 + 37) || facts.st_size >= 1024) goto done;
    size_t used = 0;
    while (used < (size_t)facts.st_size) {
        ssize_t count = read(fd, raw + used, (size_t)facts.st_size - used);
        if (count < 0 && errno == EINTR) continue;
        if (count <= 0) goto done;
        used += (size_t)count;
    }
    raw[used] = '\0';
    if (strlen(raw) != used || strncmp(raw, schema, sizeof(schema) - 1) ||
        raw[sizeof(schema) - 1 + 36] != '\n') goto done;
    memcpy(removal->operation, raw + sizeof(schema) - 1, 36);
    removal->operation[36] = '\0';
    result = identifier(removal->operation);
done:
    close(fd);
    return result;
}

void branespace_package_removal_close(struct brane_package_removal *removal) {
    if (!removal) return;
    for (int i = 0; i < 4; i++) if (removal->files[i] >= 0) close(removal->files[i]);
    branespace_consumer_registry_release(&removal->inventory);
    free(removal);
}

int branespace_package_removal_request_valid(const char *application, const char *manager,
    const char *coordinates, const char *operation) {
    if (!application ||
        strnlen(application, PATH_MAX) >= PATH_MAX ||
#if defined(__APPLE__)
        !manager || strcmp(manager, "homebrew") ||
#else
        (strcmp(application, "/opt/branespace") && strcmp(application, "/opt/branespace-rd")) ||
        !manager || (strcmp(manager, "dnf") && strcmp(manager, "apt")) ||
#endif
        !package_coordinates(coordinates) || !identifier(operation)) return 0;
    for (const char *p = application; *p; p++) if ((unsigned char)*p < 32) return 0;
    char directory[256];
    return branespace_removal_directory(application, directory);
}

int branespace_package_removal_begin(const char *application, const char *manager,
    const char *coordinates, const char *operation, struct brane_package_removal **output) {
    if (!output) return BRANE_CONSUMERS_UNAVAILABLE;
    *output = NULL;
    if (getuid() != 0 || geteuid() != 0 || getgid() != getegid() ||
        !branespace_package_removal_request_valid(application, manager, coordinates, operation))
        return BRANE_CONSUMERS_UNAVAILABLE;
    struct brane_package_removal *removal = calloc(1, sizeof(*removal));
    if (!removal) return BRANE_CONSUMERS_UNAVAILABLE;
    for (int i = 0; i < 4; i++) removal->files[i] = -1;
    removal->inventory.parent = removal->inventory.directory = -1;
    strcpy(removal->application, application);
    strcpy(removal->operation, operation);
    char previous[1024] = {0};
    int result = branespace_consumer_registry_freeze(application, &removal->inventory);
    int resume = result == BRANE_CONSUMERS_UPDATE_PENDING;
    if (resume) result = branespace_consumer_registry_resume(application, &removal->inventory);
    if (result != BRANE_CONSUMERS_OK) goto done;
    if (removal->inventory.count) { result = BRANE_CONSUMERS_UNSETTLED; goto done; }
    result = BRANE_CONSUMERS_CHANGED;
    if (resume && !retained_intent(removal, previous)) goto done;
    int size = snprintf(removal->intent, sizeof(removal->intent), "%s%s\n%s\n%s\n%s\n%s\n",
        schema, removal->operation, manager, application, coordinates, removal->inventory.sha256);
    if (size <= 0 || size >= (int)sizeof(removal->intent)) goto done;
    removal->length = (size_t)size;
    if ((resume && strcmp(previous, removal->intent)) ||
        !branespace_consumer_registry_current(&removal->inventory)) goto done;
    /* Persist repair coordinates before a new hold can survive interruption.
     * A preparatory record alone never authorizes completion or file removal. */
    if (!branespace_removal_record(application, removal->intent, removal->length, resume)) goto done;
    result = branespace_application_update_guard(application, removal->intent,
        removal->length, resume, removal->files);
    if (result != 1) goto done;
    if (!branespace_consumer_registry_current(&removal->inventory)) {
        result = BRANE_CONSUMERS_CHANGED; goto done;
    }
    *output = removal;
    return BRANE_CONSUMERS_OK;
done:
    branespace_package_removal_close(removal);
    return result;
}

int branespace_package_removal_current(struct brane_package_removal *removal) {
    return removal && getuid() == 0 && geteuid() == 0 &&
        branespace_consumer_registry_current(&removal->inventory) &&
        branespace_application_update_guard_current(removal->application, removal->intent,
            removal->length, removal->files);
}

int branespace_package_removal_complete(struct brane_package_removal *removal) {
    if (!branespace_package_removal_current(removal)) return 0;
    struct stat facts;
    if (fstatat(removal->inventory.parent, strrchr(removal->application, '/') + 1,
            &facts, AT_SYMLINK_NOFOLLOW) != -1 || errno != ENOENT) return 0;
    return branespace_application_update_complete(removal->application, removal->operation,
        removal->intent, removal->length, removal->files);
}
