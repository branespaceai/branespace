/* POSIX package consumer inventory. Only OS UIDs and exact registration digests
 * cross this boundary; private paths, credentials and commands never do. */
#if defined(__linux__)
#define _GNU_SOURCE
#elif !defined(__APPLE__)
#error "Package consumer inventory requires an admitted native platform"
#endif
#include "consumer_registry.h"
#include "../linux/sha256.h"
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <grp.h>
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <unistd.h>

static const char record_schema[] = "branespace.package_consumer.v1\n";

static int same(const struct stat *a, const struct stat *b) {
    return a->st_dev == b->st_dev && a->st_ino == b->st_ino;
}

static int named(int parent, int fd, const char *name) {
    struct stat a, b;
    return !fstat(fd, &a) && !fstatat(parent, name, &b, AT_SYMLINK_NOFOLLOW) && same(&a, &b);
}

static int unchanged(const struct stat *before, const struct stat *after) {
    return same(before, after) && before->st_mode == after->st_mode && before->st_uid == after->st_uid &&
        after->st_nlink == 1 && before->st_size == after->st_size &&
#if defined(__APPLE__)
        before->st_mtimespec.tv_sec == after->st_mtimespec.tv_sec &&
        before->st_mtimespec.tv_nsec == after->st_mtimespec.tv_nsec &&
        before->st_ctimespec.tv_sec == after->st_ctimespec.tv_sec &&
        before->st_ctimespec.tv_nsec == after->st_ctimespec.tv_nsec;
#else
        before->st_mtim.tv_sec == after->st_mtim.tv_sec && before->st_mtim.tv_nsec == after->st_mtim.tv_nsec &&
        before->st_ctim.tv_sec == after->st_ctim.tv_sec && before->st_ctim.tv_nsec == after->st_ctim.tv_nsec;
#endif
}

static int durable(int fd) {
    if (fsync(fd)) return -1;
#if defined(__APPLE__)
    return fcntl(fd, F_FULLFSYNC);
#else
    return 0;
#endif
}

static int safe_parent(const struct stat *value, int final) {
    if (!S_ISDIR(value->st_mode) || value->st_uid != 0) return 0;
    if (!(value->st_mode & 0022) || (!final && (value->st_mode & S_ISVTX))) return 1;
#if defined(__APPLE__)
    /* Match application_guard: /Applications is root:admin, group writable.
     * Host administrators are already within the application trust boundary. */
    struct group *administrators = getgrnam("admin");
    return !(value->st_mode & S_IWOTH) && administrators && value->st_gid == administrators->gr_gid;
#else
    return 0;
#endif
}

static int lower_hex(const char *text, size_t length) {
    if (strnlen(text, length + 1) != length) return 0;
    for (size_t i = 0; i < length; i++)
        if (!((text[i] >= '0' && text[i] <= '9') || (text[i] >= 'a' && text[i] <= 'f'))) return 0;
    return 1;
}

static int valid(const struct brane_package_consumer *record) {
    if (!record || record->uid == 0 || record->uid == (uid_t)-1 ||
        strncmp(record->registration, "ai.branespace.desktop.", 22) ||
        !lower_hex(record->registration + 22, 24) ||
        strnlen(record->installation, 37) != 36 ||
        !lower_hex(record->selection_sha256, 64) || !lower_hex(record->definition_sha256, 64) ||
        strnlen(record->state, sizeof(record->state)) >= sizeof(record->state)) return 0;
    for (size_t i = 0; i < 36; i++) {
        char byte = record->installation[i];
        if (i == 8 || i == 13 || i == 18 || i == 23) { if (byte != '-') return 0; }
        else if (!((byte >= '0' && byte <= '9') || (byte >= 'a' && byte <= 'f'))) return 0;
    }
    return !strcmp(record->state, "preparing") || !strcmp(record->state, "active") ||
           !strcmp(record->state, "retiring");
}

int branespace_consumer_record_encode(const struct brane_package_consumer *record, char raw[BRANE_CONSUMER_RECORD_LIMIT]) {
    if (!valid(record)) return 0;
    int size = snprintf(raw, BRANE_CONSUMER_RECORD_LIMIT, "%s%u\n%s\n%s\n%s\n%s\n%s\n",
        record_schema, (unsigned)record->uid, record->registration, record->installation,
        record->selection_sha256, record->definition_sha256, record->state);
    return size > 0 && size < BRANE_CONSUMER_RECORD_LIMIT ? size : 0;
}

static int record_name(const struct brane_package_consumer *record, char name[80]) {
    if (!valid(record)) return 0;
    int size = snprintf(name, 80, "%u-%s", (unsigned)record->uid, record->registration);
    return size > 0 && size < 80;
}

static int line(char **cursor, char *value, size_t capacity) {
    char *end = strchr(*cursor, '\n');
    if (!end || end == *cursor || (size_t)(end - *cursor) >= capacity) return 0;
    memcpy(value, *cursor, (size_t)(end - *cursor)); value[end - *cursor] = '\0';
    *cursor = end + 1;
    return 1;
}

int branespace_consumer_record_decode(char *raw, size_t size, struct brane_package_consumer *record) {
    char uid[16], canonical[BRANE_CONSUMER_RECORD_LIMIT];
    if (!raw || !record || !size || size >= BRANE_CONSUMER_RECORD_LIMIT ||
        strnlen(raw, size + 1) != size || strncmp(raw, record_schema, sizeof(record_schema) - 1)) return 0;
    char *cursor = raw + sizeof(record_schema) - 1;
    if (!line(&cursor, uid, sizeof(uid)) || uid[0] < '1' || uid[0] > '9') return 0;
    uint64_t number = 0;
    for (char *p = uid; *p; p++) {
        if (*p < '0' || *p > '9' || number > (UINT32_MAX - (unsigned)(*p - '0')) / 10) return 0;
        number = number * 10 + (unsigned)(*p - '0');
    }
    record->uid = (uid_t)number;
    if ((uint64_t)record->uid != number || !line(&cursor, record->registration, sizeof(record->registration)) ||
        !line(&cursor, record->installation, sizeof(record->installation)) ||
        !line(&cursor, record->selection_sha256, sizeof(record->selection_sha256)) ||
        !line(&cursor, record->definition_sha256, sizeof(record->definition_sha256)) ||
        !line(&cursor, record->state, sizeof(record->state)) || *cursor) return 0;
    int length = branespace_consumer_record_encode(record, canonical);
    return length > 0 && (size_t)length == size && !memcmp(raw, canonical, size);
}

/* Open every component, not only the final directory. Root-owned sticky /tmp
 * is permissible for disposable native tests; the immediate package parent is
 * always root-owned and non-writable by ordinary users. */
static int open_parent(const char *application, char registry[256], char pending[256]) {
    char path[PATH_MAX];
    if (getuid() != geteuid() || getgid() != getegid() || !application || application[0] != '/' ||
        strnlen(application, sizeof(path)) >= sizeof(path)) return -1;
    strcpy(path, application);
    char *leaf = strrchr(path, '/');
    if (!leaf || leaf == path || !leaf[1] || !strcmp(leaf + 1, ".") || !strcmp(leaf + 1, "..")) return -1;
    int a = snprintf(registry, 256, ".%s.branespace-consumers", leaf + 1);
    int b = snprintf(pending, 256, ".%s.branespace-update-pending", leaf + 1);
    if (a <= 0 || a >= 256 || b <= 0 || b >= 256) return -1;
    *leaf = '\0';
    int fd = open("/", O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    if (fd < 0) return -1;
    char *cursor = path + 1;
    while (*cursor) {
        char *end = strchr(cursor, '/');
        if (end) *end = '\0';
        if (!*cursor || !strcmp(cursor, ".") || !strcmp(cursor, "..")) { close(fd); return -1; }
        int child = openat(fd, cursor, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
        struct stat value;
        int final = end == NULL;
        if (child < 0 || fstat(child, &value) || !safe_parent(&value, final) ||
            !named(fd, child, cursor)) {
            if (child >= 0) close(child);
            close(fd); return -1;
        }
        close(fd); fd = child;
        if (!end) break;
        cursor = end + 1;
        if (!*cursor) { close(fd); return -1; }
    }
    return fd;
}

static int directory_valid(int parent, int fd, const char *name) {
    struct stat value;
    return !fstat(fd, &value) && S_ISDIR(value.st_mode) && value.st_uid == 0 &&
        (value.st_mode & 07777) == 01777 && named(parent, fd, name);
}

static int no_pending(int parent, const char *name) {
    struct stat value;
    return fstatat(parent, name, &value, AT_SYMLINK_NOFOLLOW) == -1 && errno == ENOENT;
}

int branespace_consumer_registry_initialize(const char *application) {
    char registry[256], pending[256];
    if (getuid() != 0) return BRANE_CONSUMERS_UNAVAILABLE;
    int parent = open_parent(application, registry, pending), directory = -1, result = BRANE_CONSUMERS_UNAVAILABLE;
    if (parent < 0) return result;
    if (!no_pending(parent, pending)) { result = BRANE_CONSUMERS_UPDATE_PENDING; goto done; }
    int created = !mkdirat(parent, registry, 01777);
    if (!created && errno != EEXIST) goto done;
    directory = openat(parent, registry, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    if (directory < 0) goto done;
    if (created && fchmod(directory, 01777)) goto done;
    if (!directory_valid(parent, directory, registry) || durable(directory) || durable(parent)) goto done;
    result = BRANE_CONSUMERS_OK;
done:
    if (directory >= 0) close(directory);
    close(parent); return result;
}

static int lock_registry(const char *application, struct brane_consumer_snapshot *snapshot) {
    *snapshot = (struct brane_consumer_snapshot){.parent = -1, .directory = -1};
    char pending[256];
    snapshot->parent = open_parent(application, snapshot->directory_name, pending);
    if (snapshot->parent < 0) return BRANE_CONSUMERS_UNAVAILABLE;
    snapshot->directory = openat(snapshot->parent, snapshot->directory_name,
        O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    if (snapshot->directory < 0 || !directory_valid(snapshot->parent, snapshot->directory, snapshot->directory_name))
        return BRANE_CONSUMERS_UNAVAILABLE;
    if (flock(snapshot->directory, LOCK_EX | LOCK_NB)) return BRANE_CONSUMERS_BUSY;
    if (!directory_valid(snapshot->parent, snapshot->directory, snapshot->directory_name)) return BRANE_CONSUMERS_CHANGED;
    if (!no_pending(snapshot->parent, pending)) return BRANE_CONSUMERS_UPDATE_PENDING;
    return BRANE_CONSUMERS_OK;
}

static int read_record(int directory, const char *name, struct brane_package_consumer *record) {
    char raw[BRANE_CONSUMER_RECORD_LIMIT], expected[80];
    struct stat before, after;
    int fd = openat(directory, name, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC);
    if (fd < 0) return 0;
    int result = 0;
    if (fstat(fd, &before) || !S_ISREG(before.st_mode) || before.st_nlink != 1 || before.st_uid == 0 ||
        (before.st_mode & 07777) != 0600 || before.st_size <= 0 || before.st_size >= (off_t)sizeof(raw)) goto done;
    size_t offset = 0;
    while (offset < (size_t)before.st_size) {
        ssize_t count = read(fd, raw + offset, (size_t)before.st_size - offset);
        if (count < 0 && errno == EINTR) continue;
        if (count <= 0) goto done;
        offset += (size_t)count;
    }
    raw[offset] = '\0';
    if (!branespace_consumer_record_decode(raw, offset, record) || record->uid != before.st_uid || !record_name(record, expected) ||
        strcmp(expected, name) || fstat(fd, &after) || !unchanged(&before, &after) ||
        !named(directory, fd, name)) goto done;
    result = 1;
done:
    close(fd); return result;
}

static int equal(const struct brane_package_consumer *a, const struct brane_package_consumer *b) {
    char left[BRANE_CONSUMER_RECORD_LIMIT], right[BRANE_CONSUMER_RECORD_LIMIT];
    int size = branespace_consumer_record_encode(a, left);
    return size && branespace_consumer_record_encode(b, right) == size && !memcmp(left, right, (size_t)size);
}

int branespace_consumer_registry_observe(const char *application, const char *registration,
    struct brane_package_consumer *record) {
    if (getuid() == 0 || !record || !registration || strncmp(registration, "ai.branespace.desktop.", 22) ||
        !lower_hex(registration + 22, 24)) return BRANE_CONSUMERS_UNAVAILABLE;
    struct brane_consumer_snapshot held;
    int result = lock_registry(application, &held);
    if (result != BRANE_CONSUMERS_OK) goto done;
    char name[80], temporary[90];
    struct stat facts;
    snprintf(name, sizeof(name), "%u-%s", (unsigned)getuid(), registration);
    snprintf(temporary, sizeof(temporary), "%s.next", name);
    if (fstatat(held.directory, temporary, &facts, AT_SYMLINK_NOFOLLOW) != -1 || errno != ENOENT) {
        result = BRANE_CONSUMERS_UNSETTLED; goto done;
    }
    if (fstatat(held.directory, name, &facts, AT_SYMLINK_NOFOLLOW)) {
        result = errno == ENOENT ? BRANE_CONSUMERS_ABSENT : BRANE_CONSUMERS_UNAVAILABLE;
        goto done;
    }
    if (!read_record(held.directory, name, record)) result = BRANE_CONSUMERS_CHANGED;
done:
    branespace_consumer_registry_release(&held);
    return result;
}

static int transition(const struct brane_package_consumer *before, const struct brane_package_consumer *after) {
    if ((!before && !after) || (before && (!valid(before) || before->uid != getuid())) ||
        (after && (!valid(after) || after->uid != getuid())) || getuid() == 0) return 0;
    if (!before) return !strcmp(after->state, "preparing");
    if (!after) return !strcmp(before->state, "retiring");
    if (strcmp(before->registration, after->registration) || strcmp(before->installation, after->installation)) return 0;
    if (!strcmp(before->state, "preparing")) return !strcmp(after->state, "active") || !strcmp(after->state, "retiring");
    return !strcmp(before->state, "active") && (!strcmp(after->state, "active") || !strcmp(after->state, "retiring"));
}

int branespace_consumer_registry_discard_pending(const char *application,
    const struct brane_package_consumer *facts) {
    if (!valid(facts) || facts->uid != getuid() || getuid() == 0 || strcmp(facts->state, "preparing"))
        return BRANE_CONSUMERS_UNAVAILABLE;
    struct brane_consumer_snapshot held;
    int result = lock_registry(application, &held), fd = -1;
    if (result != BRANE_CONSUMERS_OK) goto done;
    char name[80], temporary[90], raw[BRANE_CONSUMER_RECORD_LIMIT], candidate[BRANE_CONSUMER_RECORD_LIMIT];
    struct brane_package_consumer base, expected = *facts, observed;
    struct stat before, after;
    record_name(facts, name);
    snprintf(temporary, sizeof(temporary), "%s.next", name);
    fd = openat(held.directory, temporary, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC);
    if (fd < 0) {
        result = errno == ENOENT ? BRANE_CONSUMERS_ABSENT : BRANE_CONSUMERS_CHANGED;
        goto done;
    }
    result = BRANE_CONSUMERS_CHANGED;
    if (fstat(fd, &before) || !S_ISREG(before.st_mode) || before.st_uid != getuid() ||
        before.st_nlink != 1 || (before.st_mode & 07777) != 0600 || before.st_size < 0 ||
        before.st_size >= (off_t)sizeof(raw)) goto done;
    int exists = !fstatat(held.directory, name, &after, AT_SYMLINK_NOFOLLOW);
    if (exists) {
        if (!read_record(held.directory, name, &base)) goto done;
        strcpy(expected.state, base.state);
        if (!equal(&expected, &base)) goto done;
    } else if (errno != ENOENT) goto done;
    size_t offset = 0;
    while (offset < (size_t)before.st_size) {
        ssize_t count = read(fd, raw + offset, (size_t)before.st_size - offset);
        if (count < 0 && errno == EINTR) continue;
        if (count <= 0) goto done;
        offset += (size_t)count;
    }
    int recognized = 0;
    const char *states[] = {"preparing", "active", "retiring"};
    for (size_t i = 0; i < sizeof(states) / sizeof(states[0]); i++) {
        expected = *facts;
        strcpy(expected.state, states[i]);
        if (!transition(exists ? &base : NULL, &expected)) continue;
        int size = branespace_consumer_record_encode(&expected, candidate);
        if (size > 0 && offset <= (size_t)size && !memcmp(raw, candidate, offset)) recognized = 1;
    }
    if (!recognized || fstat(fd, &after) || !unchanged(&before, &after) ||
        !named(held.directory, fd, temporary) ||
        !directory_valid(held.parent, held.directory, held.directory_name)) goto done;
    if (exists) {
        if (!read_record(held.directory, name, &observed) || !equal(&base, &observed)) goto done;
    } else if (fstatat(held.directory, name, &after, AT_SYMLINK_NOFOLLOW) != -1 || errno != ENOENT) goto done;
    /* This staged file never became the committed record. Discard, do not
     * promote it or claim that its interrupted operation succeeded. */
    result = BRANE_CONSUMERS_UNAVAILABLE;
    if (unlinkat(held.directory, temporary, 0) || durable(held.directory)) goto done;
    result = BRANE_CONSUMERS_OK;
done:
    if (fd >= 0) close(fd);
    branespace_consumer_registry_release(&held);
    return result;
}

int branespace_consumer_registry_change(const char *application,
    const struct brane_package_consumer *before, const struct brane_package_consumer *after) {
    if (!transition(before, after)) return BRANE_CONSUMERS_UNAVAILABLE;
    struct brane_consumer_snapshot held;
    int result = lock_registry(application, &held), fd = -1;
    if (result != BRANE_CONSUMERS_OK) goto done;
    char name[80], temporary[90], raw[BRANE_CONSUMER_RECORD_LIMIT];
    struct brane_package_consumer observed;
    struct stat facts;
    if (!record_name(before ? before : after, name)) { result = BRANE_CONSUMERS_UNAVAILABLE; goto done; }
    snprintf(temporary, sizeof(temporary), "%s.next", name);
    /* A previous partial publication needs explicit owner repair, never replay. */
    if (fstatat(held.directory, temporary, &facts, AT_SYMLINK_NOFOLLOW) != -1 || errno != ENOENT) {
        result = BRANE_CONSUMERS_UNSETTLED; goto done;
    }
    if (before) {
        if (!read_record(held.directory, name, &observed) || !equal(before, &observed)) {
            result = BRANE_CONSUMERS_CHANGED; goto done;
        }
    } else if (fstatat(held.directory, name, &facts, AT_SYMLINK_NOFOLLOW) != -1 || errno != ENOENT) {
        result = BRANE_CONSUMERS_CHANGED; goto done;
    }
    result = BRANE_CONSUMERS_UNAVAILABLE;
    if (!after) {
        if (unlinkat(held.directory, name, 0) || durable(held.directory)) goto done;
    } else {
        int size = branespace_consumer_record_encode(after, raw);
        fd = openat(held.directory, temporary, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC, 0600);
        if (fd < 0 || fchmod(fd, 0600)) goto done;
        size_t offset = 0;
        while (offset < (size_t)size) {
            ssize_t count = write(fd, raw + offset, (size_t)size - offset);
            if (count < 0 && errno == EINTR) continue;
            if (count <= 0) goto done;
            offset += (size_t)count;
        }
        if (durable(fd) || !named(held.directory, fd, temporary) ||
            !directory_valid(held.parent, held.directory, held.directory_name)) goto done;
        if (before) {
            if (!read_record(held.directory, name, &observed) || !equal(before, &observed)) goto done;
            if (renameat(held.directory, temporary, held.directory, name)) goto done;
        } else {
#if defined(__APPLE__)
            if (renameatx_np(held.directory, temporary, held.directory, name, RENAME_EXCL)) goto done;
#else
            if (renameat2(held.directory, temporary, held.directory, name, RENAME_NOREPLACE)) goto done;
#endif
        }
        if (durable(held.directory) || !read_record(held.directory, name, &observed) || !equal(after, &observed)) goto done;
    }
    result = BRANE_CONSUMERS_OK;
done:
    if (fd >= 0) close(fd);
    branespace_consumer_registry_release(&held);
    return result;
}

static int compare(const void *a, const void *b) {
    const struct brane_package_consumer *left = a, *right = b;
    if (left->uid != right->uid) return left->uid < right->uid ? -1 : 1;
    return strcmp(left->registration, right->registration);
}

static int scan(struct brane_consumer_snapshot *snapshot) {
    int copy = openat(snapshot->directory, ".", O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    if (copy < 0) return BRANE_CONSUMERS_UNAVAILABLE;
    DIR *entries = fdopendir(copy);
    if (!entries) { close(copy); return BRANE_CONSUMERS_UNAVAILABLE; }
    snapshot->records = calloc(BRANE_CONSUMER_LIMIT, sizeof(*snapshot->records));
    int result = BRANE_CONSUMERS_UNAVAILABLE;
    if (!snapshot->records) goto done;
    struct dirent *entry;
    errno = 0;
    while ((entry = readdir(entries))) {
        if (!strcmp(entry->d_name, ".") || !strcmp(entry->d_name, "..")) continue;
        if (snapshot->count == BRANE_CONSUMER_LIMIT ||
            !read_record(snapshot->directory, entry->d_name, &snapshot->records[snapshot->count])) goto done;
        if (strcmp(snapshot->records[snapshot->count].state, "active")) {
            result = BRANE_CONSUMERS_UNSETTLED; goto done;
        }
        snapshot->count++;
        errno = 0;
    }
    if (errno || !directory_valid(snapshot->parent, snapshot->directory, snapshot->directory_name) ||
        durable(snapshot->directory)) goto done;
    qsort(snapshot->records, snapshot->count, sizeof(*snapshot->records), compare);
    brane_sha256 hash;
    brane_sha256_init(&hash);
    static const char schema[] = "branespace.package_consumers.v1\n";
    brane_sha256_update(&hash, schema, sizeof(schema) - 1);
    for (size_t i = 0; i < snapshot->count; i++) {
        char raw[BRANE_CONSUMER_RECORD_LIMIT];
        int size = branespace_consumer_record_encode(&snapshot->records[i], raw);
        if (!size) goto done;
        brane_sha256_update(&hash, raw, (size_t)size);
    }
    brane_sha256_hex(&hash, snapshot->sha256);
    result = BRANE_CONSUMERS_OK;
done:
    closedir(entries); return result;
}

int branespace_consumer_registry_freeze(const char *application, struct brane_consumer_snapshot *snapshot) {
    if (!snapshot) return BRANE_CONSUMERS_UNAVAILABLE;
    *snapshot = (struct brane_consumer_snapshot){.parent = -1, .directory = -1};
    if (getuid() != 0) return BRANE_CONSUMERS_UNAVAILABLE;
    int result = lock_registry(application, snapshot);
    if (result == BRANE_CONSUMERS_OK) result = scan(snapshot);
    if (result != BRANE_CONSUMERS_OK) branespace_consumer_registry_release(snapshot);
    return result;
}

int branespace_consumer_registry_resume(const char *application, struct brane_consumer_snapshot *snapshot) {
    if (!snapshot) return BRANE_CONSUMERS_UNAVAILABLE;
    *snapshot = (struct brane_consumer_snapshot){.parent = -1, .directory = -1};
    if (getuid() != 0 || geteuid() != 0) return BRANE_CONSUMERS_UNAVAILABLE;
    int result = lock_registry(application, snapshot);
    if (result == BRANE_CONSUMERS_UPDATE_PENDING) result = scan(snapshot);
    else if (result == BRANE_CONSUMERS_OK) result = BRANE_CONSUMERS_CHANGED;
    if (result != BRANE_CONSUMERS_OK) branespace_consumer_registry_release(snapshot);
    return result;
}

int branespace_consumer_registry_current(const struct brane_consumer_snapshot *snapshot) {
    if (getuid() != 0 || getuid() != geteuid() || !snapshot || snapshot->directory < 0 ||
        !snapshot->records || !directory_valid(snapshot->parent, snapshot->directory, snapshot->directory_name)) return 0;
    struct brane_consumer_snapshot check = *snapshot;
    check.records = NULL; check.count = 0; check.sha256[0] = '\0';
    int result = scan(&check);
    int current = result == BRANE_CONSUMERS_OK && check.count == snapshot->count && !strcmp(check.sha256, snapshot->sha256);
    free(check.records);
    return current;
}

void branespace_consumer_registry_release(struct brane_consumer_snapshot *snapshot) {
    if (!snapshot) return;
    free(snapshot->records);
    if (snapshot->directory >= 0) close(snapshot->directory);
    if (snapshot->parent >= 0) close(snapshot->parent);
    *snapshot = (struct brane_consumer_snapshot){.parent = -1, .directory = -1};
}
