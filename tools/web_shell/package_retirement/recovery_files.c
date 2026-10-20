/* Retain native repair before removing the package which provides it. */
#define _GNU_SOURCE
#include "recovery_files.h"
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/random.h>
#include <unistd.h>
#if defined(__APPLE__)
#include <grp.h>
#endif

static int durable(int fd) {
    if (fsync(fd)) return -1;
#if defined(__APPLE__)
    return fcntl(fd, F_FULLFSYNC);
#else
    return 0;
#endif
}

int branespace_removal_same(const struct stat *a, const struct stat *b) {
    return a->st_dev == b->st_dev && a->st_ino == b->st_ino && a->st_mode == b->st_mode &&
        a->st_uid == b->st_uid && a->st_gid == b->st_gid && a->st_nlink == b->st_nlink &&
        a->st_size == b->st_size &&
#if defined(__APPLE__)
        a->st_mtimespec.tv_sec == b->st_mtimespec.tv_sec &&
        a->st_mtimespec.tv_nsec == b->st_mtimespec.tv_nsec &&
        a->st_ctimespec.tv_sec == b->st_ctimespec.tv_sec &&
        a->st_ctimespec.tv_nsec == b->st_ctimespec.tv_nsec;
#else
        a->st_mtim.tv_sec == b->st_mtim.tv_sec &&
        a->st_mtim.tv_nsec == b->st_mtim.tv_nsec && a->st_ctim.tv_sec == b->st_ctim.tv_sec &&
        a->st_ctim.tv_nsec == b->st_ctim.tv_nsec;
#endif
}

int branespace_removal_root_path(const char *path) {
    char canonical[PATH_MAX], parent[PATH_MAX];
    if (!path || path[0] != '/' || !realpath(path, canonical) || strcmp(path, canonical)) return 0;
    strcpy(parent, path);
    for (;;) {
        struct stat value;
        if (lstat(parent, &value) || !S_ISDIR(value.st_mode) || value.st_uid != 0) return 0;
        if (value.st_mode & 0022) {
#if defined(__APPLE__)
            struct group *administrators = getgrnam("admin");
            int standard_applications = !strcmp(parent, "/Applications") &&
                !(value.st_mode & S_IWOTH) && administrators && value.st_gid == administrators->gr_gid;
            if (!standard_applications && !(strcmp(parent, path) && (value.st_mode & S_ISVTX))) return 0;
#else
            return 0;
#endif
        }
        char *slash = strrchr(parent, '/');
        if (!slash || slash == parent) return 1;
        *slash = '\0';
    }
}

int branespace_removal_file(const char *path, mode_t mode) {
    char parent[PATH_MAX];
    if (!path || strlen(path) >= sizeof(parent)) return -1;
    strcpy(parent, path);
    char *slash = strrchr(parent, '/');
    if (!slash || slash == parent) return -1;
    *slash = '\0';
    if (!branespace_removal_root_path(parent)) return -1;
    int fd = open(path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC);
    struct stat value;
    if (fd < 0) return -1;
    if (fstat(fd, &value) || !S_ISREG(value.st_mode) || value.st_uid != 0 ||
        value.st_nlink != 1 || (value.st_mode & 0022) ||
        (mode && (value.st_mode & 07777) != mode)) { close(fd); return -1; }
    return fd;
}

int branespace_removal_read(const char *path, mode_t mode, char *bytes, size_t capacity) {
    int fd = branespace_removal_file(path, mode), result = 0;
    struct stat before, after, named;
    if (fd < 0) return 0;
    if (fstat(fd, &before) || before.st_size <= 0 || (size_t)before.st_size >= capacity) goto done;
    size_t used = 0;
    while (used < (size_t)before.st_size) {
        ssize_t count = read(fd, bytes + used, (size_t)before.st_size - used);
        if (count < 0 && errno == EINTR) continue;
        if (count <= 0) goto done;
        used += (size_t)count;
    }
    bytes[used] = '\0';
    result = strlen(bytes) == used && !fstat(fd, &after) && !lstat(path, &named) &&
        branespace_removal_same(&before, &after) && branespace_removal_same(&before, &named);
done:
    close(fd);
    return result;
}

int branespace_removal_directory(const char *application, char path[256]) {
#if defined(__APPLE__)
    if (!application || application[0] != '/' || strnlen(application, PATH_MAX) >= PATH_MAX) return 0;
    const char *slash = strrchr(application, '/');
    if (!slash || slash == application ||
        (strcmp(slash + 1, "Branespace.app") && strcmp(slash + 1, "Branespace-rd.app"))) return 0;
    int size = snprintf(path, 256, "%.*s/.%s.branespace-removal-recovery",
        (int)(slash - application), application, slash + 1);
#else
    if (!application || (strcmp(application, "/opt/branespace") && strcmp(application, "/opt/branespace-rd"))) return 0;
    int size = snprintf(path, 256, "/var/lib/%s/package-removal-recovery", strrchr(application, '/') + 1);
#endif
    return size > 0 && size < 256;
}

static int private_directory(const char *path) {
    if (mkdir(path, 0700) && errno != EEXIST) return 0;
    struct stat value;
    return branespace_removal_root_path(path) && !lstat(path, &value) && (value.st_mode & 07777) == 0700;
}

static int write_all(int fd, const char *bytes, size_t size) {
    while (size) {
        ssize_t count = write(fd, bytes, size);
        if (count < 0 && errno == EINTR) continue;
        if (count <= 0) return 0;
        bytes += count; size -= (size_t)count;
    }
    return 1;
}

static int publish(const char *directory, const char *name, mode_t mode,
                   int input, const char *bytes, size_t size) {
    if (!branespace_removal_root_path(directory)) return 0;
    int parent = open(directory, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    if (parent < 0) return 0;
    struct stat previous, before, after;
    int result = 0, output = -1;
    char temporary[64] = {0};
    unsigned char random[16];
    if (!fstatat(parent, name, &previous, AT_SYMLINK_NOFOLLOW)) {
        if (!S_ISREG(previous.st_mode) || previous.st_uid != 0 || previous.st_nlink != 1 ||
            (previous.st_mode & 07777) != mode) goto done;
    } else if (errno != ENOENT) goto done;
#if defined(__APPLE__)
    if (getentropy(random, sizeof(random))) goto done;
#else
    if (getrandom(random, sizeof(random), 0) != sizeof(random)) goto done;
#endif
    strcpy(temporary, ".pending-");
    for (size_t i = 0; i < sizeof(random); i++) snprintf(temporary + 9 + i * 2, 3, "%02x", random[i]);
    output = openat(parent, temporary, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0600);
    if (output < 0) goto done;
    if (input >= 0) {
        /* This bound is for the small native launcher, never user files. */
        if (fstat(input, &before) || before.st_size <= 0 || before.st_size > 32 * 1024 * 1024) goto done;
        char buffer[65536];
        off_t remaining = before.st_size;
        while (remaining) {
            size_t wanted = remaining < (off_t)sizeof(buffer) ? (size_t)remaining : sizeof(buffer);
            ssize_t count = read(input, buffer, wanted);
            if (count < 0 && errno == EINTR) continue;
            if (count <= 0 || !write_all(output, buffer, (size_t)count)) goto done;
            remaining -= count;
        }
        if (fstat(input, &after) || !branespace_removal_same(&before, &after)) goto done;
    } else if (!write_all(output, bytes, size)) goto done;
    if (fchmod(output, mode) || durable(output) || renameat(parent, temporary, parent, name) || durable(parent)) goto done;
    temporary[0] = '\0';
    result = 1;
done:
    if (output >= 0) close(output);
    if (temporary[0]) unlinkat(parent, temporary, 0);
    close(parent);
    return result;
}

int branespace_removal_retain(const char *application) {
    char directory[256], parent[256], source[PATH_MAX], marker[PATH_MAX];
    if (getuid() || geteuid() || getgid() != getegid() ||
        !branespace_removal_directory(application, directory)) return 0;
    strcpy(parent, directory); *strrchr(parent, '/') = '\0';
#if defined(__APPLE__)
    if (!branespace_removal_root_path(parent) || !private_directory(directory)) return 0;
    snprintf(marker, sizeof(marker), "%s/.%s.branespace-update-pending", parent, strrchr(application, '/') + 1);
#else
    if (!branespace_removal_root_path("/var/lib")) return 0;
    if ((mkdir(parent, 0700) && errno != EEXIST) ||
        !branespace_removal_root_path(parent) || !private_directory(directory)) return 0;
    snprintf(marker, sizeof(marker), "/opt/.%s.branespace-update-pending", strrchr(application, '/') + 1);
#endif
    struct stat pending;
    if (!lstat(marker, &pending)) {
        char retained[320];
        snprintf(retained, sizeof(retained), "%s/BranespacePackageGuard", directory);
        int fd = branespace_removal_file(retained, 0500);
        if (fd >= 0) close(fd);
        return fd >= 0;
    }
    if (errno != ENOENT) return 0;
#if defined(__APPLE__)
    int source_size = snprintf(source, sizeof(source), "%s/Contents/MacOS/BranespaceCLI", application);
#else
    int source_size = snprintf(source, sizeof(source), "%s/bin/branespace", application);
#endif
    if (source_size <= 0 || source_size >= (int)sizeof(source)) return 0;
    int fd = branespace_removal_file(source, 0755);
    if (fd < 0) return 0;
    unsigned char header[4];
    int native_image = pread(fd, header, sizeof(header), 0) == sizeof(header) &&
#if defined(__APPLE__)
        !memcmp(header, "\xcf\xfa\xed\xfe", sizeof(header));
#else
        !memcmp(header, "\177ELF", sizeof(header));
#endif
    int result = native_image && publish(directory, "BranespacePackageGuard", 0500, fd, NULL, 0);
    close(fd);
    /* Persist newly created directory entries as well as their contents. */
    int ancestors = 2;
#if defined(__APPLE__)
    ancestors = 1; /* The adjacent application's parent already existed. */
#endif
    for (int i = 0; result && i < ancestors; i++) {
        int ancestor = open(parent, O_RDONLY | O_DIRECTORY | O_CLOEXEC | O_NOFOLLOW);
        result = ancestor >= 0 && !durable(ancestor);
        if (ancestor >= 0) close(ancestor);
        *strrchr(parent, '/') = '\0';
    }
    return result;
}

int branespace_removal_record(const char *application, const char *intent, size_t size, int resume) {
    char directory[256], path[320], previous[1024];
    if (!branespace_removal_directory(application, directory)) return 0;
    snprintf(path, sizeof(path), "%s/intent", directory);
    struct stat value;
    if (resume && !lstat(path, &value))
        return branespace_removal_read(path, 0400, previous, sizeof(previous)) &&
            strlen(previous) == size && !memcmp(previous, intent, size);
    if (resume && errno != ENOENT) return 0;
    return size > 0 && size < sizeof(previous) && publish(directory, "intent", 0400, -1, intent, size);
}
