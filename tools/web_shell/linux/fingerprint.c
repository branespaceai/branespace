#define _GNU_SOURCE
#include "fingerprint.h"
#include "sha256.h"
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/stat.h>
#include <unistd.h>

#define MAX_ENTRIES 100000
#define MAX_BYTES (UINT64_C(8) * 1024 * 1024 * 1024)

static int same(const struct stat *a, const struct stat *b) {
    return a->st_dev == b->st_dev && a->st_ino == b->st_ino && a->st_mode == b->st_mode &&
        a->st_uid == b->st_uid && a->st_nlink == b->st_nlink && a->st_size == b->st_size &&
#if defined(__APPLE__)
        a->st_mtimespec.tv_sec == b->st_mtimespec.tv_sec && a->st_mtimespec.tv_nsec == b->st_mtimespec.tv_nsec &&
        a->st_ctimespec.tv_sec == b->st_ctimespec.tv_sec && a->st_ctimespec.tv_nsec == b->st_ctimespec.tv_nsec;
#else
        a->st_mtim.tv_sec == b->st_mtim.tv_sec && a->st_mtim.tv_nsec == b->st_mtim.tv_nsec &&
        a->st_ctim.tv_sec == b->st_ctim.tv_sec && a->st_ctim.tv_nsec == b->st_ctim.tv_nsec;
#endif
}

/* Reject overlong encodings, surrogate code points and truncated sequences.
 * Filesystem bytes without a Unicode spelling have no canonical JSON identity. */
static int codepoint(const unsigned char **cursor, uint32_t *value) {
    const unsigned char *p = *cursor;
    unsigned char first = *p++;
    unsigned count;
    uint32_t minimum;
    if (first < 128) { *value = first; *cursor = p; return 1; }
    if (first >= 0xc2 && first <= 0xdf) { count = 1; *value = first & 31; minimum = 0x80; }
    else if (first >= 0xe0 && first <= 0xef) { count = 2; *value = first & 15; minimum = 0x800; }
    else if (first >= 0xf0 && first <= 0xf4) { count = 3; *value = first & 7; minimum = 0x10000; }
    else return 0;
    for (unsigned i = 0; i < count; i++) {
        if ((*p & 0xc0) != 0x80) return 0;
        *value = (*value << 6) | (*p++ & 63);
    }
    if (*value < minimum || *value > 0x10ffff || (*value >= 0xd800 && *value <= 0xdfff)) return 0;
    *cursor = p;
    return 1;
}

int branespace_linux_json_quote(const char *text, char *output, size_t capacity, int ascii) {
    if (capacity < 3) return 0;
    const unsigned char *cursor = (const unsigned char *)text;
    size_t used = 0;
    output[used++] = '"';
    while (*cursor) {
        const unsigned char *start = cursor;
        uint32_t value;
        char escaped[13];
        const char *bytes = escaped;
        size_t length;
        if (!codepoint(&cursor, &value)) return 0;
        if (value == '"' || value == '\\') {
            escaped[0] = '\\'; escaped[1] = (char)value; length = 2;
        } else if (value == 8 || value == 9 || value == 10 || value == 12 || value == 13) {
            escaped[0] = '\\';
            escaped[1] = value == 8 ? 'b' : value == 9 ? 't' : value == 10 ? 'n' : value == 12 ? 'f' : 'r';
            length = 2;
        } else if (value < 32 || (ascii && value >= 127)) {
            if (value < 0x10000) length = (size_t)snprintf(escaped, sizeof(escaped), "\\u%04x", value);
            else {
                value -= 0x10000;
                length = (size_t)snprintf(escaped, sizeof(escaped), "\\u%04x\\u%04x",
                                         0xd800 + (value >> 10), 0xdc00 + (value & 1023));
            }
        } else { bytes = (const char *)start; length = (size_t)(cursor - start); }
        if (length > capacity - used - 2) return 0;
        memcpy(output + used, bytes, length); used += length;
    }
    output[used++] = '"'; output[used] = '\0';
    return 1;
}

static int file_digest(const char *path, const struct stat *before, char output[65]) {
    int descriptor = open(path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC);
    if (descriptor < 0) return 0;
    struct stat opened;
    brane_sha256 hash;
    brane_sha256_init(&hash);
    int valid = !fstat(descriptor, &opened) && same(before, &opened);
    unsigned char buffer[65536];
    off_t remaining = before->st_size;
    while (valid && remaining) {
        size_t take = remaining < (off_t)sizeof(buffer) ? (size_t)remaining : sizeof(buffer);
        ssize_t count = read(descriptor, buffer, take);
        if (count < 0 && errno == EINTR) continue;
        if (count <= 0) { valid = 0; break; }
        brane_sha256_update(&hash, buffer, (size_t)count);
        remaining -= count;
    }
    if (valid) valid = read(descriptor, buffer, 1) == 0 &&
        !fstat(descriptor, &opened) && same(before, &opened);
    close(descriptor);
    if (valid) brane_sha256_hex(&hash, output);
    return valid;
}

static int descending(const void *left, const void *right) {
    return strcmp(*(char *const *)right, *(char *const *)left);
}

static int children(const char *path, const struct stat *before, char **pending,
                    size_t *waiting, size_t visited) {
    int descriptor = open(path, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    if (descriptor < 0) return 0;
    struct stat opened;
    if (fstat(descriptor, &opened) || !same(before, &opened)) { close(descriptor); return 0; }
    DIR *directory = fdopendir(descriptor);
    if (!directory) { close(descriptor); return 0; }
    size_t start = *waiting;
    int valid = 1;
    while (valid) {
        errno = 0;
        struct dirent *entry = readdir(directory);
        if (!entry) { valid = errno == 0; break; }
        if (!strcmp(entry->d_name, ".") || !strcmp(entry->d_name, "..")) continue;
        size_t parent_length = strlen(path), name_length = strlen(entry->d_name);
        size_t length = parent_length + name_length + 2;
        if (visited + *waiting >= MAX_ENTRIES || length > PATH_MAX) { valid = 0; break; }
        char *child = malloc(length);
        if (!child) { valid = 0; break; }
        memcpy(child, path, parent_length);
        child[parent_length] = '/';
        memcpy(child + parent_length + 1, entry->d_name, name_length + 1);
        pending[(*waiting)++] = child;
    }
    if (fstat(descriptor, &opened) || !same(before, &opened)) valid = 0;
    closedir(directory);
    if (valid) qsort(pending + start, *waiting - start, sizeof(*pending), descending);
    return valid;
}

int branespace_linux_fingerprint(const char *root, char output[65]) {
    char canonical[PATH_MAX];
    struct stat before, after;
    if (!realpath(root, canonical) || strcmp(root, canonical) ||
        lstat(root, &before) || !S_ISDIR(before.st_mode)) return 0;
    char **pending = calloc(MAX_ENTRIES, sizeof(*pending));
    if (!pending) return 0;
    pending[0] = strdup(root);
    size_t waiting = pending[0] ? 1 : 0, visited = 0;
    int valid = waiting == 1;
    uint64_t total = 0;
    brane_sha256 hash;
    brane_sha256_init(&hash);
    while (valid && waiting) {
        char *path = pending[--waiting];
        char quoted_path[PATH_MAX * 6 + 3], record[PATH_MAX * 12 + 256];
        const char *relative = strcmp(path, root) ? path + strlen(root) + 1 : ".";
        int length = -1;
        valid = ++visited <= MAX_ENTRIES && !lstat(path, &before) &&
            (before.st_uid == getuid() || before.st_uid == 0) &&
            (S_ISLNK(before.st_mode) || !(before.st_mode & 0022)) &&
            branespace_linux_json_quote(relative, quoted_path, sizeof(quoted_path), 1);
        if (valid && S_ISDIR(before.st_mode)) {
            valid = children(path, &before, pending, &waiting, visited);
            length = snprintf(record, sizeof(record), "{\"kind\":\"directory\",\"mode\":%u,\"path\":%s}\n",
                              before.st_mode & 07777, quoted_path);
        } else if (valid && S_ISLNK(before.st_mode)) {
            char target[PATH_MAX], quoted_target[PATH_MAX * 6 + 3];
            ssize_t size = readlink(path, target, sizeof(target) - 1);
            valid = size > 0 && size < (ssize_t)sizeof(target) - 1;
            if (valid) {
                target[size] = '\0';
                valid = target[0] != '/' && realpath(path, canonical) &&
                    (!strcmp(root, canonical) || (!strncmp(root, canonical, strlen(root)) &&
                                                  canonical[strlen(root)] == '/')) &&
                    branespace_linux_json_quote(target, quoted_target, sizeof(quoted_target), 1);
                if (valid) length = snprintf(record, sizeof(record),
                    "{\"kind\":\"link\",\"mode\":%u,\"path\":%s,\"target\":%s}\n",
                    before.st_mode & 07777, quoted_path, quoted_target);
            }
        } else if (valid && S_ISREG(before.st_mode) && before.st_nlink == 1 &&
                   before.st_size >= 0 && (uint64_t)before.st_size <= MAX_BYTES - total) {
            char content[65];
            total += (uint64_t)before.st_size;
            valid = file_digest(path, &before, content);
            if (valid) length = snprintf(record, sizeof(record),
                "{\"kind\":\"file\",\"mode\":%u,\"path\":%s,\"sha256\":\"%s\"}\n",
                before.st_mode & 07777, quoted_path, content);
        } else valid = 0;
        valid = valid && length > 0 && (size_t)length < sizeof(record) &&
            !lstat(path, &after) && same(&before, &after);
        if (valid) brane_sha256_update(&hash, record, (size_t)length);
        free(path);
    }
    while (waiting) free(pending[--waiting]);
    free(pending);
    if (valid) brane_sha256_hex(&hash, output);
    return valid;
}
