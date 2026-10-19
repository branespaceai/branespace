#if defined(__linux__)
#define _GNU_SOURCE
#elif defined(__APPLE__)
#include <libproc.h>
#include <mach-o/dyld.h>
#include <sys/proc_info.h>
#else
#error "Application leases require an admitted native platform"
#endif
#include "application_lease.h"

#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <unistd.h>

#define LEASE_ENV "BRANESPACE_APPLICATION_LEASE"
#define INVALID (-1)
#define PENDING (-2)
#define BUSY (-3)
#define UNAVAILABLE (-4)

static int same_file(const struct stat *a, const struct stat *b) {
    return a->st_dev == b->st_dev && a->st_ino == b->st_ino;
}

static int safe_executable(const struct stat *value) {
    return S_ISREG(value->st_mode) && value->st_nlink == 1 &&
        (value->st_uid == getuid() || value->st_uid == 0) &&
        !(value->st_mode & (S_ISUID | S_ISGID | S_IWGRP | S_IWOTH)) &&
        (value->st_mode & (S_IXUSR | S_IXGRP | S_IXOTH));
}

/* A marker is a hold, regardless of its contents or file type. Runtime entry
 * never parses, repairs or clears it. Only the owning installer may reconcile
 * its exact protected intent. It lives beside the app, outside replacement. */
static int no_pending_update(int parent, const char *marker) {
    struct stat value;
    if (fstatat(parent, marker, &value, AT_SYMLINK_NOFOLLOW) == 0) return PENDING;
    return errno == ENOENT ? 0 : UNAVAILABLE;
}

static int application_lease(const char *executable, const char *application,
                             int inherit_through_exec, int require_mapped) {
    char canonical_executable[PATH_MAX], canonical_application[PATH_MAX];
    char parent_path[PATH_MAX], marker[NAME_MAX + 1];
    struct stat owned, current;
    int parent = -1, descriptor = -1, result = INVALID;
    if (getuid() != geteuid() || getgid() != getegid()) return INVALID;
    if (!executable || !application ||
        !realpath(executable, canonical_executable) ||
        !realpath(application, canonical_application) ||
        strcmp(executable, canonical_executable) ||
        strcmp(application, canonical_application)) return INVALID;
    size_t length = strlen(application);
#if defined(__linux__)
    const char *binaries = "/bin/";
#else
    const char *binaries = "/Contents/MacOS/";
#endif
    if (strncmp(executable, application, length) ||
        strncmp(executable + length, binaries, strlen(binaries)) ||
        !executable[length + strlen(binaries)] ||
        strchr(executable + length + strlen(binaries), '/')) return INVALID;
    memcpy(parent_path, application, length + 1);
    char *name = strrchr(parent_path, '/');
    if (!name || name == parent_path || !name[1]) return INVALID;
    int marker_length = snprintf(marker, sizeof(marker), ".%s.branespace-update-pending", name + 1);
    if (marker_length < 0 || (size_t)marker_length >= sizeof(marker)) return INVALID;
    *name = '\0';
    parent = open(parent_path, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    if (parent < 0) return UNAVAILABLE;
#if defined(__linux__)
    struct stat parent_info;
    if (fstat(parent, &parent_info) ||
        (parent_info.st_uid != 0 && parent_info.st_uid != getuid()) ||
        (parent_info.st_mode & 0022)) goto done;
#endif
    result = no_pending_update(parent, marker);
    if (result) goto done;
    descriptor = open(executable, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC);
    result = INVALID;
    if (descriptor < 0) goto done;
    if (descriptor < 3) {
        int retained = fcntl(descriptor, F_DUPFD_CLOEXEC, 3);
        close(descriptor);
        descriptor = retained;
    }
    if (descriptor < 0 || fstat(descriptor, &owned) || !safe_executable(&owned)) goto done;
    /* Compare with the image actually mapped into this process. An old launcher
     * paused before acquiring custody must not adopt a replacement's inode. */
#if defined(__linux__)
    struct stat mapped;
    if (require_mapped && (stat("/proc/self/exe", &mapped) || !same_file(&mapped, &owned))) goto done;
#else
    struct proc_regionwithpathinfo mapped = {0};
    if (require_mapped && (proc_pidinfo(getpid(), PROC_PIDREGIONPATHINFO,
                    (uint64_t)_dyld_get_image_header(0), &mapped, sizeof(mapped)) != sizeof(mapped) ||
        mapped.prp_vip.vip_vi.vi_stat.vst_ino != owned.st_ino ||
        mapped.prp_vip.vip_vi.vi_stat.vst_dev != (uint32_t)owned.st_dev)) goto done;
#endif
    result = BUSY;
    if (flock(descriptor, LOCK_SH | LOCK_NB)) goto done;
    result = no_pending_update(parent, marker);
    if (result) goto done;
    result = INVALID;
    if (lstat(executable, &current) || !same_file(&owned, &current) ||
        !safe_executable(&current)) goto done;
    if (inherit_through_exec) {
        char value[96];
        int flags = fcntl(descriptor, F_GETFD);
        int size = snprintf(value, sizeof(value), "%d:%llu:%llu", descriptor,
#if defined(__linux__)
                            (unsigned long long)owned.st_dev,
#else
                            (unsigned long long)(uint32_t)owned.st_dev,
#endif
                            (unsigned long long)owned.st_ino);
        if (flags < 0 || size < 0 || (size_t)size >= sizeof(value) ||
            fcntl(descriptor, F_SETFD, flags & ~FD_CLOEXEC) ||
            setenv(LEASE_ENV, value, 1)) goto done;
    }
    close(parent);
    return descriptor; /* Deliberately retained until this process and children exit. */
done:
    if (descriptor >= 0) close(descriptor);
    close(parent);
    return result;
}

int branespace_application_lease(const char *executable, const char *application,
                                int inherit_through_exec) {
    return application_lease(executable, application, inherit_through_exec, 1);
}

int branespace_candidate_application_lease(const char *executable, const char *application) {
    return application_lease(executable, application, 0, 0);
}

const char *branespace_application_lease_error(int result) {
    if (result == PENDING)
        return "A Branespace update is unfinished. Complete or repair it with the installation owner before starting this app.";
    if (result == BUSY)
        return "Branespace application files are in use by an installer. Try again when it finishes.";
    return "Branespace could not retain its application files. Restore or reinstall the complete app.";
}
