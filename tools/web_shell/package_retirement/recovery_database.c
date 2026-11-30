/* Bounded native readback; a failed query is never evidence of absence. */
#define _GNU_SOURCE
#include "recovery_database.h"
#include "recovery_files.h"
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

static long long milliseconds(void) {
    struct timespec value;
    return clock_gettime(CLOCK_MONOTONIC, &value) ? -1 : (long long)value.tv_sec * 1000 + value.tv_nsec / 1000000;
}

static int query(char *const arguments[], char *output, size_t capacity) {
    int image = branespace_removal_file(arguments[0], 0);
    struct stat native;
    if (image < 0) return -1;
    int valid = !fstat(image, &native) && (native.st_mode & 0111);
    close(image);
    if (!valid) return -1;
    int channel[2];
    if (pipe2(channel, O_CLOEXEC | O_NONBLOCK)) return -1;
    pid_t child = fork();
    if (!child) {
        int empty = open("/dev/null", O_RDWR | O_CLOEXEC);
        if (empty < 0 || dup2(empty, 0) != 0 || dup2(channel[1], 1) != 1 || dup2(channel[1], 2) != 2 ||
            chdir("/") || clearenv() || setenv("PATH", "/usr/bin:/bin", 1) ||
            setenv("HOME", "/root", 1) || setenv("LC_ALL", "C", 1)) _exit(75);
        execv(arguments[0], arguments);
        _exit(75);
    }
    close(channel[1]);
    if (child < 0) { close(channel[0]); return -1; }
    long long start = milliseconds();
    int result = -1, status = 0, reaped = 0, eof = 0;
    size_t used = 0;
    while (start >= 0 && (!reaped || !eof)) {
        long long now = milliseconds();
        if (now < start || now - start >= 5000 || used + 1 >= capacity) break;
        struct pollfd item = {.fd = eof ? -1 : channel[0], .events = POLLIN};
        int ready = poll(&item, 1, 50);
        if (ready < 0 && errno == EINTR) continue;
        if (ready < 0) break;
        if (ready && !eof) {
            ssize_t count = read(channel[0], output + used, capacity - used - 1);
            if (count < 0 && (errno == EINTR || errno == EAGAIN)) continue;
            if (count < 0) break;
            if (!count) eof = 1;
            used += (size_t)count;
        }
        if (!reaped) {
            pid_t ended = waitpid(child, &status, WNOHANG);
            if (ended < 0 && errno == EINTR) continue;
            if (ended < 0) break;
            reaped = ended == child;
        }
    }
    output[used] = '\0';
    if (reaped && eof && WIFEXITED(status) && strlen(output) == used) result = WEXITSTATUS(status);
    if (!reaped) {
        /* This exact unreaped child performs read-only native inspection. */
        kill(child, SIGKILL);
        while (waitpid(child, NULL, 0) < 0 && errno == EINTR) {}
    }
    close(channel[0]);
    return result;
}

void branespace_removal_database_close(struct brane_removal_database *database) {
    for (int i = 0; i < 2; i++) if (database->locks[i] >= 0) close(database->locks[i]);
    if (database->database >= 0) close(database->database);
    database->locks[0] = database->locks[1] = database->database = -1;
}

static int lock_file(const char *path) {
    char parent[PATH_MAX];
    if (strlen(path) >= sizeof(parent)) return -1;
    strcpy(parent, path);
    char *slash = strrchr(parent, '/');
    if (!slash || slash == parent) return -1;
    *slash = '\0';
    if (!branespace_removal_root_path(parent)) return -1;
    /* Existing lock only: do not invent an empty package database. */
    int fd = open(path, O_RDWR | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC);
    struct stat facts;
    struct flock lock = {.l_type = F_WRLCK, .l_whence = SEEK_SET, .l_start = 0, .l_len = 0};
    if (fd < 0) return -1;
    if (fstat(fd, &facts) || !S_ISREG(facts.st_mode) || facts.st_uid != 0 ||
        facts.st_nlink != 1 || (facts.st_mode & 0022) || fcntl(fd, F_SETLK, &lock)) {
        close(fd); return -1;
    }
    return fd;
}

int branespace_removal_database_current(struct brane_removal_database *database) {
    struct stat opened, named;
    for (int i = 0; i < 2; i++) {
        if (database->locks[i] < 0) continue;
        if (fstat(database->locks[i], &opened) || lstat(database->lock_paths[i], &named) ||
            opened.st_dev != named.st_dev || opened.st_ino != named.st_ino ||
            !S_ISREG(named.st_mode) || named.st_uid != 0 || named.st_nlink != 1 || (named.st_mode & 0022)) return 0;
    }
    return !fstat(database->database, &opened) && !lstat(database->database_path, &named) &&
        branespace_removal_same(&opened, &named) && branespace_removal_same(&database->facts, &opened);
}

int branespace_removal_database_open(const char *manager, struct brane_removal_database *database) {
    memset(database, 0, sizeof(*database));
    database->locks[0] = database->locks[1] = database->database = -1;
    if (!strcmp(manager, "apt")) {
        strcpy(database->lock_paths[0], "/var/lib/dpkg/lock-frontend");
        strcpy(database->lock_paths[1], "/var/lib/dpkg/lock");
        strcpy(database->database_path, "/var/lib/dpkg/status");
    } else if (!strcmp(manager, "dnf")) {
        char raw[PATH_MAX];
        char *const arguments[] = {"/usr/bin/rpm", "--eval", "%{_dbpath}\n%{_rpmlock_path}", NULL};
        if (query(arguments, raw, sizeof(raw))) goto fail;
        char *second = strchr(raw, '\n');
        if (!second) goto fail;
        *second++ = '\0';
        char *end = strchr(second, '\n');
        if (!end || end[1]) goto fail;
        *end = '\0';
        if (!branespace_removal_root_path(raw)) goto fail;
        strcpy(database->rpm_path, raw);
        int size = snprintf(database->lock_paths[0], PATH_MAX, "%s/.rpm.lock", raw);
        if (size <= 0 || size >= PATH_MAX || strcmp(second, database->lock_paths[0])) goto fail;
        /* Supported modern RPM uses its existing SQLite rpmdb, not an empty
         * database synthesized by a query against a missing directory. */
        size = snprintf(database->database_path, PATH_MAX, "%s/rpmdb.sqlite", raw);
        if (size <= 0 || size >= PATH_MAX) goto fail;
    } else goto fail;
    for (int i = 0; i < 2; i++) if (database->lock_paths[i][0]) {
        database->locks[i] = lock_file(database->lock_paths[i]);
        if (database->locks[i] < 0) goto fail;
    }
    database->database = branespace_removal_file(database->database_path, 0);
    if (database->database < 0 || fstat(database->database, &database->facts) ||
        database->facts.st_size <= 0 || !branespace_removal_database_current(database)) goto fail;
    return 1;
fail:
    branespace_removal_database_close(database);
    return 0;
}

static int absent_path(const char *path) {
    char parent[PATH_MAX];
    if (strlen(path) >= sizeof(parent)) return 0;
    strcpy(parent, path); *strrchr(parent, '/') = '\0';
    struct stat value;
    return branespace_removal_root_path(parent) && lstat(path, &value) == -1 && errno == ENOENT;
}

/* A DNF4 system need not provide libdnf5's directories. An absent suffix is
 * conclusive only below an existing protected ancestor. */
static int absent_rpm_hook(const char *path) {
    char parent[PATH_MAX];
    if (strlen(path) >= sizeof(parent)) return 0;
    strcpy(parent, path);
    struct stat s;
    if (lstat(parent, &s) != -1 || errno != ENOENT) return 0;
    for (;;) {
        char *slash = strrchr(parent, '/');
        if (!slash || slash == parent) return 0;
        *slash = '\0';
        if (lstat(parent, &s) == 0) return branespace_removal_root_path(parent);
        if (errno != ENOENT) return 0;
    }
}

int branespace_removal_database_absent(struct brane_removal_database *database,
        const char *manager, const char *name, const char *coordinates) {
    if (strcmp(name, "branespace") && strcmp(name, "branespace-rd")) return 0;
    if (!branespace_removal_database_current(database)) return 0;
    char output[2048], expected[1024], hook[128], config[128];
    int removed = 0;
    if (!strcmp(manager, "apt")) {
        char *const arguments[] = {"/usr/bin/dpkg-query", "--admindir=/var/lib/dpkg", "-W",
            "-f=${Package}_${Version}_${Architecture}\n${Status}\n", (char *)name, NULL};
        int status = query(arguments, output, sizeof(output));
        snprintf(expected, sizeof(expected), "dpkg-query: no packages found matching %s\n", name);
        removed = status == 1 && !strcmp(output, expected);
        for (int i = 0; !removed && i < 2; i++) {
            snprintf(expected, sizeof(expected), "%s\n%s ok config-files\n", coordinates, i ? "purge" : "deinstall");
            removed = !status && !strcmp(output, expected);
        }
        snprintf(hook, sizeof(hook), "/usr/libexec/%s-apt", name);
        snprintf(config, sizeof(config), "/etc/apt/apt.conf.d/60%s", name);
    } else if (!strcmp(manager, "dnf")) {
        /* Query the installed database only. No package signature verification
         * is requested or bypassed; --nosignature avoids RPM 6.0's key-import
         * write-lock side effect during a read-only query under our lock. */
        char *const arguments[] = {"/usr/bin/rpm", "--nosignature", "--dbpath", database->rpm_path,
            "-q", (char *)name, NULL};
        int status = query(arguments, output, sizeof(output));
        snprintf(expected, sizeof(expected), "package %s is not installed\n", name);
        removed = status == 1 && !strcmp(output, expected);
        snprintf(hook, sizeof(hook), "/usr/lib64/libdnf5/plugins/%s.so", name);
        snprintf(config, sizeof(config), "/etc/dnf/libdnf5-plugins/%s.conf", name);
        char command[128], menu[128];
        snprintf(command, sizeof(command), "/usr/bin/%s", name);
        snprintf(menu, sizeof(menu), "/usr/share/applications/%s.desktop", name);
        return removed && absent_rpm_hook(hook) && absent_rpm_hook(config) &&
            absent_path(command) && absent_path(menu) && branespace_removal_database_current(database);
    }
    return removed && absent_path(hook) && absent_path(config) && branespace_removal_database_current(database);
}
