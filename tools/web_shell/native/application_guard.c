#include "application_guard.h"
#include <errno.h>
#include <fcntl.h>
#include <grp.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <unistd.h>

/* Operational custody only. The owning installer must independently verify the
 * candidate, installation owner and complete consumer inventory before entry. */
static int safe_directory(int descriptor) {
    struct stat value;
    return !fstat(descriptor, &value) && S_ISDIR(value.st_mode) &&
        (value.st_uid == getuid() || value.st_uid == 0) &&
        !(value.st_mode & (S_IWGRP | S_IWOTH));
}

/* macOS /Applications is normally root:admin and group writable. Host
 * administrators are within the accepted application-file trust boundary;
 * this exception does not admit ordinary group-writable program inputs. */
static int safe_parent(int descriptor) {
    struct stat value;
    if (fstat(descriptor, &value) || !S_ISDIR(value.st_mode) ||
        (value.st_uid != getuid() && value.st_uid != 0) || (value.st_mode & S_IWOTH)) return 0;
    if (!(value.st_mode & S_IWGRP)) return 1;
    struct group *administrators = getgrnam("admin");
    return value.st_uid == 0 && administrators && value.st_gid == administrators->gr_gid;
}

static int same_file(const struct stat *a, const struct stat *b) {
    return a->st_dev == b->st_dev && a->st_ino == b->st_ino;
}

static int current_name(int parent, int descriptor, const char *name) {
    struct stat opened, named;
    return !fstat(descriptor, &opened) &&
        !fstatat(parent, name, &named, AT_SYMLINK_NOFOLLOW) && same_file(&opened, &named);
}

static int image(int binaries, const char *name) {
    struct stat value;
    int descriptor = openat(binaries, name, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC);
    if (descriptor < 0) return -1;
    if (fstat(descriptor, &value) || !S_ISREG(value.st_mode) || value.st_nlink != 1 ||
        (value.st_uid != getuid() && value.st_uid != 0) ||
        (value.st_mode & (S_ISUID | S_ISGID | S_IWGRP | S_IWOTH)) ||
        !(value.st_mode & (S_IXUSR | S_IXGRP | S_IXOTH))) {
        close(descriptor);
        return -1;
    }
    return descriptor;
}

static int exact_intent(int parent, int descriptor, const char *name,
                        const void *intent, size_t length) {
    struct stat value;
    unsigned char bytes[4096];
    if (fstat(descriptor, &value) || !S_ISREG(value.st_mode) ||
        value.st_uid != getuid() || (value.st_mode & 07777) != 0600 ||
        value.st_nlink != 1 || value.st_size != (off_t)length ||
        !current_name(parent, descriptor, name)) return 0;
    size_t offset = 0;
    while (offset < length) {
        ssize_t received = pread(descriptor, bytes + offset, length - offset, (off_t)offset);
        if (received < 0 && errno == EINTR) continue;
        if (received <= 0) return 0;
        offset += (size_t)received;
    }
    return !memcmp(bytes, intent, length);
}

int branespace_application_update_guard(const char *application, const void *intent,
                                       size_t length, int resume, int retained[4]) {
    char parent_path[PATH_MAX], canonical[PATH_MAX], marker[NAME_MAX + 1];
    int app = -1, contents = -1, binaries = -1, result = -1;
    for (int i = 0; i < 4; i++) retained[i] = -1;
    if (getuid() != geteuid() || getgid() != getegid() || !application || !intent ||
        !length || length > 4096 || (resume != 0 && resume != 1) ||
        strlen(application) >= sizeof(parent_path) || application[0] != '/') return -1;
    strcpy(parent_path, application);
    char *name = strrchr(parent_path, '/');
    if (!name || name == parent_path || strlen(name + 1) < 5 ||
        strcmp(name + strlen(name) - 4, ".app")) return -1;
    int written = snprintf(marker, sizeof(marker), ".%s.branespace-update-pending", name + 1);
    if (written < 0 || written >= (int)sizeof(marker)) return -1;
    *name++ = '\0';
    if (!realpath(parent_path, canonical) || strcmp(canonical, parent_path)) return -1;
    retained[0] = open(parent_path, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    if (retained[0] < 3 || !safe_parent(retained[0])) goto done;

    if (resume) {
        retained[1] = openat(retained[0], marker, O_RDWR | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC);
        if (retained[1] < 3) goto done;
        if (flock(retained[1], LOCK_EX | LOCK_NB)) { result = -2; goto done; }
        if (!exact_intent(retained[0], retained[1], marker, intent, length)) {
            result = -3; goto done;
        }
    } else {
        app = openat(retained[0], name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
        if (app < 0 || !safe_directory(app)) goto done;
        contents = openat(app, "Contents", O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
        if (contents < 0 || !safe_directory(contents)) goto done;
        binaries = openat(contents, "MacOS", O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
        if (binaries < 0 || !safe_directory(binaries)) goto done;
        retained[2] = image(binaries, "Branespace");
        retained[3] = image(binaries, "BranespaceCLI");
        if (retained[2] < 3 || retained[3] < 3) goto done;
        for (int i = 2; i < 4; i++) {
            if (flock(retained[i], LOCK_EX | LOCK_NB)) { result = -2; goto done; }
        }
        if (!current_name(retained[0], app, name) || !current_name(app, contents, "Contents") ||
            !current_name(contents, binaries, "MacOS") ||
            !current_name(binaries, retained[2], "Branespace") ||
            !current_name(binaries, retained[3], "BranespaceCLI")) goto done;
        retained[1] = openat(retained[0], marker,
            O_RDWR | O_CREAT | O_EXCL | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC, 0600);
        if (retained[1] < 3) { result = errno == EEXIST ? -3 : -1; goto done; }
        /* From this point any failure deliberately leaves a hold. An empty or
         * partial record requires repair; it never licenses a second attempt. */
        if (fchmod(retained[1], 0600) || flock(retained[1], LOCK_EX | LOCK_NB)) goto done;
        size_t offset = 0;
        while (offset < length) {
            ssize_t count = write(retained[1], (const char *)intent + offset, length - offset);
            if (count < 0 && errno == EINTR) continue;
            if (count <= 0) goto done;
            offset += (size_t)count;
        }
        if (!exact_intent(retained[0], retained[1], marker, intent, length)) goto done;
    }
    /* Flush the namespace before the drive-cache barrier. Resume also establishes
     * this barrier when an earlier process lost the acknowledgement after write. */
    if (fsync(retained[1]) || fsync(retained[0]) || fcntl(retained[1], F_FULLFSYNC)) goto done;
    result = 1;
done:
    if (binaries >= 0) close(binaries);
    if (contents >= 0) close(contents);
    if (app >= 0) close(app);
    if (result != 1) {
        for (int i = 0; i < 4; i++) {
            if (retained[i] >= 0) close(retained[i]);
            retained[i] = -1;
        }
    }
    return result;
}

int branespace_application_update_guard_current(const char *application, const void *intent,
                                               size_t length, const int retained[4]) {
    char parent[PATH_MAX], canonical[PATH_MAX], marker[NAME_MAX + 1];
    struct stat opened, named;
    if (getuid() != geteuid() || getgid() != getegid() ||
        !application || !intent || !length || length > 4096 ||
        strlen(application) >= sizeof(parent) || retained[0] < 3 || retained[1] < 3) return 0;
    strcpy(parent, application);
    char *name = strrchr(parent, '/');
    if (!name || name == parent || !name[1]) return 0;
    int size = snprintf(marker, sizeof(marker), ".%s.branespace-update-pending", name + 1);
    if (size < 0 || size >= (int)sizeof(marker)) return 0;
    *name = '\0';
    if (!realpath(parent, canonical) || strcmp(parent, canonical) ||
        fstat(retained[0], &opened) || lstat(parent, &named) || !same_file(&opened, &named) ||
        !safe_parent(retained[0]) || flock(retained[1], LOCK_EX | LOCK_NB)) return 0;
    return exact_intent(retained[0], retained[1], marker, intent, length);
}
