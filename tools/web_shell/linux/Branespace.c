/* Native Linux entry custody, before any replaceable Python or desktop code.
 * This cooperative file lease is not release authentication or administrator
 * isolation. Package owners must retain exclusive custody during replacement. */
#define _GNU_SOURCE
#include "fingerprint.h"
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <unistd.h>

#define LEASE_ENV "BRANESPACE_APPLICATION_LEASE"

static _Noreturn void fail(const char *message) {
    fprintf(stderr, "%s\n", message);
    exit(126);
}

static int same_file(const struct stat *left, const struct stat *right) {
    return left->st_dev == right->st_dev && left->st_ino == right->st_ino;
}

static int safe_image(const struct stat *value) {
    return S_ISREG(value->st_mode) && value->st_nlink == 1 &&
        (value->st_uid == 0 || value->st_uid == getuid()) &&
        !(value->st_mode & (S_ISUID | S_ISGID | S_IWGRP | S_IWOTH)) &&
        (value->st_mode & (S_IXUSR | S_IXGRP | S_IXOTH));
}

static void require_no_pending(int parent, const char *marker) {
    struct stat value;
    /* Any entry is a hold, including an empty file, directory or dangling link.
     * Runtime entry never parses, repairs, removes or interprets its contents. */
    if (fstatat(parent, marker, &value, AT_SYMLINK_NOFOLLOW) == 0)
        fail("A Branespace update is unfinished. Complete or repair it with the installation owner before starting this app.");
    if (errno != ENOENT)
        fail("Branespace could not inspect its application update state.");
}

static int retain_application(const char *executable, const char *application) {
    char parent_path[PATH_MAX], marker[NAME_MAX + 1], identity[96];
    struct stat parent_info, mapped, owned, current;
    if (strlen(application) >= sizeof(parent_path)) return -1;
    strcpy(parent_path, application);
    char *name = strrchr(parent_path, '/');
    if (!name || name == parent_path || !name[1]) return -1;
    int length = snprintf(marker, sizeof(marker), ".%s.branespace-update-pending", name + 1);
    if (length < 0 || (size_t)length >= sizeof(marker)) return -1;
    *name = '\0';
    int parent = open(parent_path, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    if (parent < 0 || fstat(parent, &parent_info) ||
        (parent_info.st_uid != 0 && parent_info.st_uid != getuid()) ||
        (parent_info.st_mode & (S_IWGRP | S_IWOTH))) return -1;
    require_no_pending(parent, marker);
    /* /proc/self/exe identifies the mapped image, not merely today's path. A
     * launcher paused before its lease cannot adopt a replacement's inode. */
    int image = open("/proc/self/exe", O_RDONLY | O_CLOEXEC);
    if (image < 0 || fstat(image, &mapped)) return -1;
    close(image);
    int descriptor = open(executable, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC);
    if (descriptor < 0) return -1;
    if (descriptor < 3) {
        int replacement = fcntl(descriptor, F_DUPFD_CLOEXEC, 3);
        close(descriptor);
        descriptor = replacement;
    }
    if (descriptor < 0 || fstat(descriptor, &owned) || !safe_image(&owned) ||
        !same_file(&mapped, &owned)) return -1;
    if (flock(descriptor, LOCK_SH | LOCK_NB))
        fail("Branespace application files are in use by an installer. Try again when it finishes.");
    require_no_pending(parent, marker);
    if (lstat(executable, &current) || !safe_image(&current) ||
        !same_file(&owned, &current)) return -1;
    int flags = fcntl(descriptor, F_GETFD);
    length = snprintf(identity, sizeof(identity), "%d:%llu:%llu", descriptor,
                      (unsigned long long)owned.st_dev, (unsigned long long)owned.st_ino);
    if (flags < 0 || length < 0 || (size_t)length >= sizeof(identity) ||
        fcntl(descriptor, F_SETFD, flags & ~FD_CLOEXEC) || setenv(LEASE_ENV, identity, 1))
        return -1;
    close(parent);
    return descriptor; /* Exec and explicitly admitted children retain this lease. */
}

int main(int argc, char **argv) {
    char executable[PATH_MAX], canonical[PATH_MAX], application[PATH_MAX];
    char python[PATH_MAX], script[PATH_MAX];
    if (getuid() != geteuid() || getgid() != getegid())
        fail("Branespace cannot start through a privileged launcher.");
    if (argc > 1 && !strcmp(argv[1], "--branespace-application-guard"))
        branespace_linux_application_guard(argc, argv);
    ssize_t size = readlink("/proc/self/exe", executable, sizeof(executable) - 1);
    if (size <= 0 || (size_t)size >= sizeof(executable) - 1)
        fail("Branespace could not locate its native command launcher.");
    executable[size] = '\0';
    if (!realpath(executable, canonical) || strcmp(executable, canonical))
        fail("Branespace could not retain its current native application image.");
    strcpy(application, executable);
    char *name = strrchr(application, '/');
    int desktop = name && strcmp(name + 1, "branespace-desktop") == 0;
    if (!name || (!desktop && strcmp(name + 1, "branespace")))
        fail("Keep the branespace command inside its complete application; link to it instead of copying it.");
    *name = '\0';
    name = strrchr(application, '/');
    if (!name || strcmp(name, "/bin"))
        fail("Keep the branespace command inside its complete application; link to it instead of copying it.");
    *name = '\0';
    if (retain_application(executable, application) < 0)
        fail("Branespace could not retain its application files. Restore or reinstall the complete app.");
    int length = snprintf(python, sizeof(python), "%s/runtime/bin/python3.14", application);
    if (length < 0 || (size_t)length >= sizeof(python) || access(python, X_OK))
        fail("Branespace's bundled Python runtime is missing. Restore or reinstall the complete application.");
    if (desktop) {
        struct stat value;
        length = snprintf(script, sizeof(script), "%s/desktop/desktop_ui.py", application);
        if (length < 0 || (size_t)length >= sizeof(script) || lstat(script, &value) ||
            !S_ISREG(value.st_mode) || access(script, R_OK))
            fail("Restore or reinstall the complete Branespace application.");
    }
    if (argc < 1 || (size_t)argc > SIZE_MAX / sizeof(char *) - 7)
        fail("Branespace could not retain its command arguments.");
    char **arguments = calloc((size_t)argc + 7, sizeof(char *));
    if (!arguments) fail("Branespace could not retain its command arguments.");
    arguments[0] = python;
    arguments[1] = "-I";
    arguments[2] = "-B";
    int offset;
    if (desktop) {
        arguments[3] = script;
        arguments[4] = "--resources";
        arguments[5] = application;
        offset = 6;
    } else {
        arguments[3] = "-m";
        arguments[4] = "branespace";
        offset = 5;
    }
    for (int index = 1; index < argc; index++) arguments[offset++] = argv[index];
    execv(python, arguments);
    fail("Branespace could not start its bundled Python runtime. Restore or reinstall the complete application.");
}
