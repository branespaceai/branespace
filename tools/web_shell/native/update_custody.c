#include "update_custody.h"
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <libproc.h>
#include <mach-o/dyld.h>
#include <sys/proc_info.h>
#include <netinet/in.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/time.h>
#include <sys/un.h>
#include <sys/proc.h>
#include <unistd.h>

static int private_image(const char *expected_name) {
    struct proc_regionwithpathinfo mapped = {0};
    struct stat image, parent;
    if (proc_pidinfo(getpid(), PROC_PIDREGIONPATHINFO,
                    (uint64_t)_dyld_get_image_header(0), &mapped, sizeof(mapped)) != sizeof(mapped)) return 0;
    char *path = mapped.prp_vip.vip_path;
    char *name = strrchr(path, '/');
    if (!name || strcmp(name + 1, expected_name) || strstr(path, "/Contents/MacOS/")) return 0;
    if (lstat(path, &image) || !S_ISREG(image.st_mode) || image.st_nlink != 1 ||
        image.st_uid != getuid() || (image.st_mode & 07777) != 0500 ||
        image.st_ino != mapped.prp_vip.vip_vi.vi_stat.vst_ino ||
        (uint32_t)image.st_dev != mapped.prp_vip.vip_vi.vi_stat.vst_dev) return 0;
    *name = '\0';
    return !lstat(path, &parent) && S_ISDIR(parent.st_mode) && parent.st_uid == getuid() &&
        (parent.st_mode & 07777) == 0700;
}

int branespace_validate_update_image(void) {
    return private_image("BranespaceUpdateHold");
}

int branespace_validate_package_guard_image(void) {
    return private_image("BranespacePackageGuard");
}

static int named_gate(int directory, int descriptor, const char *name) {
    struct stat opened, named;
    return !fstat(descriptor, &opened) &&
        !fstatat(directory, name, &named, AT_SYMLINK_NOFOLLOW) &&
        S_ISREG(opened.st_mode) && opened.st_uid == getuid() &&
        (opened.st_mode & 07777) == 0600 && opened.st_nlink == 1 &&
        opened.st_dev == named.st_dev && opened.st_ino == named.st_ino;
}

static int exclusive_gate(int directory, int descriptor, const char *name) {
    if (!named_gate(directory, descriptor, name)) return 0;
    int probe = openat(directory, name, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC);
    if (probe < 0) return 0;
    int held = named_gate(directory, probe, name) &&
        flock(probe, LOCK_SH | LOCK_NB) == -1 && errno == EWOULDBLOCK;
    close(probe);
    /* Require pre-existing exclusive custody, then prove it belongs to this
     * inherited open-file description. Never upgrade a shared lock here. */
    return held && !flock(descriptor, LOCK_EX | LOCK_NB);
}

static int listener(int descriptor, int family) {
    int accepting = 0, type = 0;
    socklen_t size = sizeof(accepting);
    struct sockaddr_storage address = {0};
    /* Darwin does not expose SO_ACCEPTCONN through getsockopt for these
     * listeners. Read the exact descriptor's native socket record instead. */
    struct socket_fdinfo information = {0};
    if (proc_pidfdinfo(getpid(), descriptor, PROC_PIDFDSOCKETINFO,
                       &information, sizeof(information)) != sizeof(information) ||
        information.psi.soi_family != family || information.psi.soi_type != SOCK_STREAM) return -1;
    accepting = (information.psi.soi_options & SO_ACCEPTCONN) != 0;
    if (!accepting) return -2;
    size = sizeof(type);
    if (getsockopt(descriptor, SOL_SOCKET, SO_TYPE, &type, &size)) return -3;
    if (type != SOCK_STREAM) return -4;
    size = sizeof(address);
    if (getsockname(descriptor, (struct sockaddr *)&address, &size)) return -5;
    if (address.ss_family != family) return -6;
    if (family == AF_INET) {
        struct sockaddr_in *internet = (struct sockaddr_in *)&address;
        if (internet->sin_addr.s_addr != htonl(INADDR_LOOPBACK) || !internet->sin_port) return -7;
    }
    return 1;
}

int branespace_validate_update_custody(int directory, int runtime, int storage,
                                     int control, int core, int shell) {
    int descriptors[] = {directory, runtime, storage, control, core, shell};
    struct stat config, socket;
    struct sockaddr_un address = {0};
    socklen_t address_size = sizeof(address);
    char config_path[PATH_MAX], control_path[PATH_MAX];
    if (getuid() != geteuid() || getgid() != getegid()) return -1;
    for (int i = 0; i < 6; i++) {
        if (descriptors[i] < 3) return -1;
        for (int j = 0; j < i; j++) if (descriptors[j] == descriptors[i]) return -1;
    }
    if (fstat(directory, &config) || !S_ISDIR(config.st_mode) ||
        config.st_uid != getuid() || (config.st_mode & 07777) != 0700) return -2;
    if (!named_gate(directory, runtime, "installed-runtime.lock")) return -3;
    if (!named_gate(directory, storage, "core-runtime.lock")) return -4;
    int observed = listener(control, AF_UNIX);
    if (observed != 1) return -50 + observed;
    observed = listener(core, AF_INET);
    if (observed != 1) return -60 + observed;
    observed = listener(shell, AF_INET);
    if (observed != 1) return -70 + observed;
    if (fcntl(directory, F_GETPATH, config_path) ||
        getsockname(control, (struct sockaddr *)&address, &address_size)) return -8;
    int length = snprintf(control_path, sizeof(control_path), "%s/installed-runtime.sock", config_path);
    if (length < 0 || length >= (int)sizeof(control_path) || strcmp(control_path, address.sun_path) ||
        fstatat(directory, "installed-runtime.sock", &socket, AT_SYMLINK_NOFOLLOW) ||
        !S_ISSOCK(socket.st_mode) || socket.st_uid != getuid() || (socket.st_mode & 07777) != 0600)
        return -8;
    /* Same inherited open-file descriptions: no unlock/reopen window. */
    if (!exclusive_gate(directory, runtime, "installed-runtime.lock")) return -9;
    return exclusive_gate(directory, storage, "core-runtime.lock") ? 1 : -10;
}

int branespace_update_control_client(int client) {
    uid_t user;
    gid_t group;
    int flags = fcntl(client, F_GETFL), enabled = 1;
    struct timeval timeout = {.tv_sec = 1, .tv_usec = 0};
    return !getpeereid(client, &user, &group) && user == getuid() && flags >= 0 &&
        !fcntl(client, F_SETFL, flags & ~O_NONBLOCK) &&
        !setsockopt(client, SOL_SOCKET, SO_NOSIGPIPE, &enabled, sizeof(enabled)) &&
        !setsockopt(client, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout)) &&
        !setsockopt(client, SOL_SOCKET, SO_SNDTIMEO, &timeout, sizeof(timeout));
}

int branespace_update_receiver_identity(int client, uint64_t identity[3]) {
    pid_t pid = 0;
    uid_t user;
    gid_t group;
    socklen_t size = sizeof(pid);
    struct proc_bsdinfo process = {0};
    if (!identity || getpeereid(client, &user, &group) || user != getuid() ||
        getsockopt(client, SOL_LOCAL, LOCAL_PEERPID, &pid, &size) ||
        size != sizeof(pid) || pid <= 1 ||
        proc_pidinfo(pid, PROC_PIDTBSDINFO, 0, &process, sizeof(process)) != sizeof(process) ||
        process.pbi_pid != (uint32_t)pid || process.pbi_uid != getuid() ||
        process.pbi_ruid != getuid() || !process.pbi_start_tvsec) return 0;
    identity[0] = (uint64_t)pid;
    identity[1] = process.pbi_start_tvsec;
    identity[2] = process.pbi_start_tvusec;
    return 1;
}

int branespace_update_receiver_departed(const uint64_t identity[3], int completion) {
    /* Both facts are required: this exact peer process has ended and all read
     * references to its completion pipe are gone. No probe byte is written.
     * A timeout, socket disconnect, PID alone or unknown proc result is not proof. */
    if (!identity || identity[0] <= 1 || identity[0] > INT_MAX || !identity[1] ||
        !branespace_update_completion_writer(completion)) return 0;
    struct pollfd reader = {.fd = completion, .events = POLLOUT};
    if (poll(&reader, 1, 0) != 1 || !(reader.revents & POLLHUP) ||
        (reader.revents & POLLNVAL)) return 0;
    struct proc_bsdinfo process = {0};
    pid_t pid = (pid_t)identity[0];
    errno = 0;
    int count = proc_pidinfo(pid, PROC_PIDTBSDINFO, 0, &process, sizeof(process));
    if (count == sizeof(process) && process.pbi_pid == (uint32_t)pid) {
        return process.pbi_start_tvsec != identity[1] ||
            process.pbi_start_tvusec != identity[2] || process.pbi_status == SZOMB;
    }
    /* Signal zero is existence inspection only. Unknown/denied results retain
     * the old grant. A reused live PID cannot satisfy this branch. */
    return count == 0 && kill(pid, 0) == -1 && errno == ESRCH;
}

int branespace_update_home(int directory, char *home, size_t capacity) {
    char path[PATH_MAX];
    if (!home || fcntl(directory, F_GETPATH, path)) return 0;
    size_t length = strlen(path);
    if (length <= 7 || strcmp(path + length - 7, "/config") || length - 6 > capacity) return 0;
    memcpy(home, path, length - 7);
    home[length - 7] = '\0';
    return 1;
}

int branespace_update_completion_writer(int descriptor) {
    struct stat info;
    int flags = fcntl(descriptor, F_GETFL);
    return descriptor >= 3 && flags >= 0 && (flags & O_ACCMODE) == O_WRONLY &&
        !fstat(descriptor, &info) && S_ISFIFO(info.st_mode) && info.st_uid == getuid();
}

int branespace_send_update_custody(int client, const void *payload, size_t length,
                                 const int *descriptors, int count) {
    if (!payload || !length || length > 4096 || !descriptors || count != 7) return 0;
    union { struct cmsghdr alignment; unsigned char bytes[CMSG_SPACE(7 * sizeof(int))]; } control = {0};
    struct iovec vector = {.iov_base = (void *)payload, .iov_len = length};
    struct msghdr message = {0};
    message.msg_iov = &vector;
    message.msg_iovlen = 1;
    message.msg_control = control.bytes;
    message.msg_controllen = sizeof(control.bytes);
    struct cmsghdr *header = CMSG_FIRSTHDR(&message);
    header->cmsg_level = SOL_SOCKET;
    header->cmsg_type = SCM_RIGHTS;
    header->cmsg_len = CMSG_LEN(7 * sizeof(int));
    memcpy(CMSG_DATA(header), descriptors, 7 * sizeof(int));
    /* One attempt only. Even a partial write may already have transferred rights.
     * The holder retains its originals; no acknowledgement authorizes a retry. */
    return sendmsg(client, &message, 0) == (ssize_t)length;
}

int branespace_close_other_descriptors(const int *retained, int count) {
    /* Existing descriptors may exceed a subsequently lowered RLIMIT_NOFILE.
     * Enumerate the actual process table rather than guessing from that limit. */
    int capacity = 65536 * (int)sizeof(struct proc_fdinfo);
    struct proc_fdinfo *descriptors = malloc((size_t)capacity);
    if (!descriptors) return 0;
    int bytes = proc_pidinfo(getpid(), PROC_PIDLISTFDS, 0, descriptors, capacity);
    if (bytes <= 0 || bytes >= capacity || bytes % sizeof(struct proc_fdinfo)) {
        free(descriptors);
        return 0;
    }
    int length = bytes / (int)sizeof(struct proc_fdinfo);
    for (int index = 0; index < length; index++) {
        int descriptor = descriptors[index].proc_fd, keep = descriptor < 3;
        for (int i = 0; i < count; i++) if (retained[i] == descriptor) keep = 1;
        if (!keep) close(descriptor);
    }
    free(descriptors);
    for (int i = 0; i < count; i++) if (fcntl(retained[i], F_SETFD, FD_CLOEXEC)) return 0;
    return 1;
}
