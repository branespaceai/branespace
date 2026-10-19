/* Native updater protocol, deliberately entered before application/Python
 * custody. Only a private copy staged outside the replaced tree is admitted.
 * The installation owner separately authenticates the candidate and settles
 * every consumer. No home, database or service operation belongs here. */
#define _GNU_SOURCE
#include "fingerprint.h"
#include "../native/application_guard.h"
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <poll.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#define FRAME_LIMIT 4096

static _Noreturn void fail(void) {
    fputs("The application update guard could not confirm this operation. Inspect the unfinished update.\n", stderr);
    exit(75);
}

static int64_t milliseconds(void) {
    struct timespec value;
    if (clock_gettime(CLOCK_MONOTONIC, &value)) fail();
    return (int64_t)value.tv_sec * 1000 + value.tv_nsec / 1000000;
}

static void transfer(int descriptor, void *bytes, size_t length, int writing) {
    unsigned char *cursor = bytes;
    int64_t deadline = milliseconds() + 10000;
    while (length) {
        int64_t remaining = deadline - milliseconds();
        if (remaining <= 0) fail();
        struct pollfd observation = { .fd = descriptor, .events = writing ? POLLOUT : POLLIN };
        int result = poll(&observation, 1, (int)remaining);
        if (result < 0 && errno == EINTR) continue;
        if (result <= 0) fail();
        ssize_t count = writing ? write(descriptor, cursor, length) : read(descriptor, cursor, length);
        if (count < 0 && (errno == EINTR || errno == EAGAIN)) continue;
        if (count <= 0) fail();
        cursor += count; length -= (size_t)count;
    }
}

static size_t decimal(const char *text) {
    size_t value = 0;
    if (!*text || *text == '0') fail();
    for (; *text; text++) {
        if (*text < '0' || *text > '9' || value > FRAME_LIMIT / 10) fail();
        value = value * 10 + (unsigned)(*text - '0');
    }
    if (!value || value > FRAME_LIMIT) fail();
    return value;
}

/* A closed canonical object of string fields, not a general JSON parser.
 * Field order, duplicates, unknown keys, whitespace and alternate escape forms
 * are rejected. Only quotes/backslashes need escaping in the admitted paths. */
static void field(const char **cursor, const char *key, char *value, size_t capacity, int last) {
    char prefix[80];
    int length = snprintf(prefix, sizeof(prefix), "\"%s\":\"", key);
    if (length <= 0 || (size_t)length >= sizeof(prefix) || strncmp(*cursor, prefix, (size_t)length)) fail();
    const unsigned char *p = (const unsigned char *)*cursor + length;
    size_t used = 0;
    while (*p && *p != '"') {
        unsigned char byte = *p++;
        if (byte < 32) fail();
        if (byte == '\\') {
            byte = *p++;
            if (byte != '\\' && byte != '"') fail();
        }
        if (used + 1 >= capacity) fail();
        value[used++] = (char)byte;
    }
    value[used] = '\0';
    if (*p++ != '"' || *p++ != (last ? '}' : ',')) fail();
    *cursor = (const char *)p;
}

static int lower_hex(const char *text, size_t count) {
    if (strlen(text) != count) return 0;
    for (size_t i = 0; i < count; i++)
        if (!((text[i] >= '0' && text[i] <= '9') || (text[i] >= 'a' && text[i] <= 'f'))) return 0;
    return 1;
}

static int uuid(const char *text) {
    if (strlen(text) != 36) return 0;
    for (size_t i = 0; i < 36; i++) {
        if (i == 8 || i == 13 || i == 18 || i == 23) { if (text[i] != '-') return 0; }
        else if (!((text[i] >= '0' && text[i] <= '9') || (text[i] >= 'a' && text[i] <= 'f'))) return 0;
    }
    return 1;
}

static void private_image(const char *application) {
    char path[PATH_MAX], canonical[PATH_MAX];
    struct stat image, mapped, parent;
    ssize_t length = readlink("/proc/self/exe", path, sizeof(path) - 1);
    if (length <= 0 || length >= (ssize_t)sizeof(path) - 1) fail();
    path[length] = '\0';
    if (!realpath(path, canonical) || strcmp(path, canonical) ||
        (!strncmp(path, application, strlen(application)) && path[strlen(application)] == '/')) fail();
    char *name = strrchr(path, '/');
    if (!name || strcmp(name + 1, "BranespacePackageGuard") ||
        lstat(path, &image) || stat("/proc/self/exe", &mapped) ||
        !S_ISREG(image.st_mode) || image.st_uid != getuid() || image.st_nlink != 1 ||
        (image.st_mode & 07777) != 0500 || image.st_dev != mapped.st_dev || image.st_ino != mapped.st_ino) fail();
    *name = '\0';
    if (lstat(path, &parent) || !S_ISDIR(parent.st_mode) ||
        parent.st_uid != getuid() || (parent.st_mode & 07777) != 0700) fail();
    while ((name = strrchr(path, '/')) && name != path) {
        *name = '\0';
        if (lstat(path, &parent) || !S_ISDIR(parent.st_mode) ||
            ((parent.st_mode & 0022) && !(parent.st_mode & S_ISVTX))) fail();
    }
}

static void close_inherited(void) {
    DIR *directory = opendir("/proc/self/fd");
    if (!directory) fail();
    int own = dirfd(directory);
    while (1) {
        errno = 0;
        struct dirent *entry = readdir(directory);
        if (!entry) { if (errno) fail(); break; }
        char *end;
        long descriptor = strtol(entry->d_name, &end, 10);
        if (*entry->d_name && !*end && descriptor > 2 && descriptor <= INT_MAX && descriptor != own)
            close((int)descriptor);
    }
    closedir(directory);
}

static void respond(const char *update, const char *state, int resume) {
    char response[256];
    int length = snprintf(response, sizeof(response),
        "{\"resumed\":%s,\"schema\":\"branespace.application_guard_result.v1\",\"state\":\"%s\",\"update_id\":\"%s\"}\n",
        resume ? "true" : "false", state, update);
    if (length <= 0 || (size_t)length >= sizeof(response)) fail();
    transfer(STDOUT_FILENO, response, (size_t)length, 1);
}

static int fingerprint_matches(const char *application, const char *expected) {
    char observed[65];
    return branespace_linux_fingerprint(application, observed) && !strcmp(expected, observed);
}

_Noreturn void branespace_linux_application_guard(int argc, char **argv) {
    if (argc != 3 || getuid() == 0 || getuid() != geteuid() || getgid() != getegid()) fail();
    signal(SIGPIPE, SIG_IGN);
    close_inherited();
    for (int i = 0; i <= 1; i++) {
        int flags = fcntl(i, F_GETFL);
        if (flags < 0 || fcntl(i, F_SETFL, flags | O_NONBLOCK)) fail();
    }
    char raw[FRAME_LIMIT + 1], intent[FRAME_LIMIT + 1], application[PATH_MAX];
    char previous[65], candidate[65], registrations[65], mode[8], owner[16], update[37], schema[64];
    size_t count = decimal(argv[2]);
    transfer(STDIN_FILENO, raw, count, 0); raw[count] = '\0';
    if (strlen(raw) != count || raw[0] != '{') fail();
    const char *cursor = raw + 1;
    field(&cursor, "application", application, sizeof(application), 0);
    field(&cursor, "candidate_sha256", candidate, sizeof(candidate), 0);
    field(&cursor, "mode", mode, sizeof(mode), 0);
    field(&cursor, "owner", owner, sizeof(owner), 0);
    field(&cursor, "previous_sha256", previous, sizeof(previous), 0);
    field(&cursor, "registrations_sha256", registrations, sizeof(registrations), 0);
    field(&cursor, "schema", schema, sizeof(schema), 0);
    field(&cursor, "update_id", update, sizeof(update), 1);
    if (*cursor || (strcmp(mode, "begin") && strcmp(mode, "resume")) || application[0] != '/' ||
        (strcmp(owner, "direct") && strcmp(owner, "apt") && strcmp(owner, "dnf")) || !uuid(update) ||
        !lower_hex(previous, 64) || !lower_hex(candidate, 64) || !lower_hex(registrations, 64) ||
        !strcmp(previous, candidate) || strcmp(schema, "branespace.application_guard_request.v1")) fail();
    char quoted[FRAME_LIMIT + 1];
    if (!branespace_linux_json_quote(application, quoted, sizeof(quoted), 0)) fail();
    int length = snprintf(intent, sizeof(intent),
        "{\"application\":%s,\"candidate_sha256\":\"%s\",\"owner\":\"%s\",\"previous_sha256\":\"%s\","
        "\"registrations_sha256\":\"%s\",\"schema\":\"branespace.application_update_intent.v1\",\"update_id\":\"%s\"}",
        quoted, candidate, owner, previous, registrations, update);
    if (length <= 0 || (size_t)length >= sizeof(intent)) fail();
    private_image(application);
    if (chdir("/")) fail();
    int resume = !strcmp(mode, "resume"), retained[4];
    if (resume && branespace_application_update_completed(application, update, intent, (size_t)length) == 1 &&
        fingerprint_matches(application, candidate) &&
        branespace_application_update_completed(application, update, intent, (size_t)length) == 1) {
        respond(update, "completed", resume);
        exit(0);
    }
    if (branespace_application_update_guard(application, intent, (size_t)length, resume, retained) != 1) fail();
    if (!resume && (branespace_application_update_guard_current(application, intent, (size_t)length, retained) != 1 ||
        !fingerprint_matches(application, previous) ||
        branespace_application_update_guard_current(application, intent, (size_t)length, retained) != 1)) fail();
    respond(update, "held", resume);
    while (1) {
        struct pollfd observation = { .fd = STDIN_FILENO, .events = POLLIN };
        int ready = poll(&observation, 1, -1);
        if (ready < 0 && errno == EINTR) continue;
        if (ready <= 0) fail();
        unsigned char header[4];
        transfer(STDIN_FILENO, header, sizeof(header), 0);
        uint32_t size = ((uint32_t)header[0] << 24) | ((uint32_t)header[1] << 16) |
                        ((uint32_t)header[2] << 8) | header[3];
        if (!size || size > FRAME_LIMIT) fail();
        transfer(STDIN_FILENO, raw, size, 0); raw[size] = '\0';
        if (strlen(raw) != size || raw[0] != '{') fail();
        char operation[32], selected[37];
        cursor = raw + 1;
        field(&cursor, "operation", operation, sizeof(operation), 0);
        field(&cursor, "schema", schema, sizeof(schema), 0);
        field(&cursor, "update_id", selected, sizeof(selected), 1);
        if (*cursor || (strcmp(operation, "verify_candidate") && strcmp(operation, "complete_update")) ||
            strcmp(selected, update) || strcmp(schema, "branespace.application_guard_command.v1")) fail();
        const char *state = "guard_changed";
        if (branespace_application_update_guard_current(application, intent, (size_t)length, retained) == 1) {
            int matches = fingerprint_matches(application, candidate);
            if (branespace_application_update_guard_current(application, intent, (size_t)length, retained) == 1)
                state = matches ? "candidate_bytes_verified" : "candidate_mismatch";
        }
        if (!strcmp(operation, "complete_update") && !strcmp(state, "candidate_bytes_verified")) {
            int result = branespace_application_update_complete(application, update, intent, (size_t)length, retained);
            respond(update, result == 1 ? "completed" : "completion_unverified", resume);
            exit(result == 1 ? 0 : 75);
        }
        respond(update, state, resume);
    }
}
