/* Read-only package-to-user handoff. The native parent sees public registration
 * coordinates only; the private inventory is opened after dropping to its UID. */
#if defined(__linux__)
#define _GNU_SOURCE
#elif !defined(__APPLE__)
#error "Package owner inspection requires an admitted native platform"
#endif
#include "consumer_registry.h"
#include "../linux/fingerprint.h"
#include "../linux/sha256.h"
#include "../native/application_lease.h"
#include "../native/update_custody.h"
#include <errno.h>
#include <fcntl.h>
#include <grp.h>
#include <limits.h>
#if defined(__linux__)
#include <linux/capability.h>
#include <sys/prctl.h>
#include <sys/syscall.h>
#elif defined(__APPLE__)
#include <libproc.h>
#include <sys/proc_info.h>
#endif
#include <poll.h>
#include <pwd.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

static long long milliseconds(void) {
    struct timespec value;
    if (clock_gettime(CLOCK_MONOTONIC, &value)) return -1;
    return (long long)value.tv_sec * 1000 + value.tv_nsec / 1000000;
}

static int uid_number(const char *text, uid_t *uid) {
    if (!text || *text < '1' || *text > '9') return 0;
    uint64_t value = 0;
    for (; *text; text++) {
        if (*text < '0' || *text > '9' || value > (UINT32_MAX - (unsigned)(*text - '0')) / 10) return 0;
        value = value * 10 + (unsigned)(*text - '0');
    }
    *uid = (uid_t)value;
    return value == (uint64_t)*uid && *uid != (uid_t)-1;
}

_Noreturn void branespace_package_owner_exec(const char *executable, const char *operation, uid_t uid,
    int input, int output, pid_t parent) {
#if defined(__linux__)
    if (prctl(PR_SET_PDEATHSIG, SIGKILL) || getppid() != parent) _exit(126);
#else
    if (getppid() != parent) _exit(126);
#endif
    struct passwd *account = getpwuid(uid);
    if (!account || account->pw_uid != uid || !account->pw_name || !*account->pw_name ||
        account->pw_gid == (gid_t)-1 || setpgid(0, 0)) _exit(126);
    gid_t gid = account->pw_gid;
    if (initgroups(account->pw_name, gid)) _exit(126);
#if defined(__linux__)
    if (setresgid(gid, gid, gid) || setresuid(uid, uid, uid) ||
        getuid() != uid || geteuid() != uid || getgid() != gid || getegid() != gid ||
        prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) || prctl(PR_SET_PDEATHSIG, SIGKILL) ||
        getppid() != parent) _exit(126);
    struct __user_cap_header_struct header = {.version = _LINUX_CAPABILITY_VERSION_3, .pid = 0};
    struct __user_cap_data_struct empty[2] = {{0}};
    if (syscall(SYS_capset, &header, empty) ||
        prctl(PR_CAP_AMBIENT, PR_CAP_AMBIENT_CLEAR_ALL, 0, 0, 0)) _exit(126);
#else
    /* Privileged setgid/setuid replace the real, effective and saved IDs.
     * Verify the resulting account and that saved root privilege is gone.
     * macOS has no Linux parent-death signal; bounded parent observation and
     * the closed inspection pipes own cleanup, never a live Core process. */
    if (setgid(gid) || setuid(uid) || getuid() != uid || geteuid() != uid ||
        getgid() != gid || getegid() != gid || getppid() != parent) _exit(126);
    errno = 0;
    if (seteuid(0) != -1 || errno != EPERM) _exit(126);
#endif
    int errors = open("/dev/null", O_WRONLY | O_CLOEXEC);
    if (errors < 0 || dup2(input, STDIN_FILENO) < 0 || dup2(output, STDOUT_FILENO) < 0 ||
        dup2(errors, STDERR_FILENO) < 0 || chdir("/")) _exit(126);
    /* A UID drop does not revoke access through already-open root descriptors.
     * Retain only the dedicated protocol streams and the closed error sink. */
    if (!branespace_close_other_descriptors(NULL, 0)) _exit(126);
    char *const arguments[] = {(char *)executable, (char *)operation, NULL};
    char *const environment[] = {"PATH=/usr/bin:/bin", "LC_ALL=C", NULL};
    execve(executable, arguments, environment);
    _exit(126);
}

static int closed_pipe(int descriptors[2]) {
#if defined(__linux__)
    return pipe2(descriptors, O_CLOEXEC);
#else
    /* The native coordinator is single-threaded. Nothing forks between pipe
     * creation and setting both close-on-exec flags. */
    if (pipe(descriptors)) return -1;
    return fcntl(descriptors[0], F_SETFD, FD_CLOEXEC) ||
        fcntl(descriptors[1], F_SETFD, FD_CLOEXEC) ? -1 : 0;
#endif
}

static int inspect(const char *executable, const char *operation, uid_t uid,
    const char *request, size_t size, const char *digest) {
    int input[2] = {-1, -1}, output[2] = {-1, -1}, result = 0, finished = 0, status = 0;
    int disposition_changed = 0;
    struct sigaction previous, disposition = {.sa_handler = SIG_DFL};
#if defined(__linux__)
    struct __user_cap_header_struct capabilities = {.version = _LINUX_CAPABILITY_VERSION_3, .pid = 0};
    struct __user_cap_data_struct capability_data[2] = {{0}};
    if (syscall(SYS_capget, &capabilities, capability_data) ||
        !(capability_data[0].effective & (1U << CAP_KILL))) return 0;
#else
    struct proc_taskinfo task = {0};
    if (getuid() != 0 || geteuid() != 0 || getgid() != getegid() ||
        proc_pidinfo(getpid(), PROC_PIDTASKINFO, 0, &task, sizeof(task)) != sizeof(task) ||
        task.pti_threadnum != 1) return 0;
#endif
    pid_t process = -1;
    long long start = milliseconds();
    /* An inherited ignored SIGCHLD must not auto-reap this child and make its
     * PID available for reuse before bounded cleanup establishes ownership. */
    sigemptyset(&disposition.sa_mask);
    if (start < 0 || sigaction(SIGCHLD, &disposition, &previous)) goto done;
    disposition_changed = 1;
    if (closed_pipe(input) || closed_pipe(output)) goto done;
    pid_t parent = getpid();
    process = fork();
    if (process == 0) branespace_package_owner_exec(executable, operation, uid, input[0], output[1], parent);
    if (process < 0) goto done;
    close(input[0]); input[0] = -1;
    close(output[1]); output[1] = -1;
    if (fcntl(input[1], F_SETFL, O_NONBLOCK) || fcntl(output[0], F_SETFL, O_NONBLOCK)) goto done;
    size_t sent = 0, received = 0;
    char response[72], expected[72];
    int expected_size = snprintf(expected, sizeof(expected), "1\n%s\n", digest);
    while (input[1] >= 0 || output[0] >= 0 || !finished) {
        long long now = milliseconds(), remaining = start + 10000 - now;
        if (now < 0 || remaining <= 0) goto done;
        struct pollfd streams[2] = {{.fd=input[1], .events=POLLOUT}, {.fd=output[0], .events=POLLIN}};
        int available = poll(streams, 2, remaining < 100 ? (int)remaining : 100);
        if (available < 0 && errno != EINTR) goto done;
        if (available > 0 && input[1] >= 0 && streams[0].revents) {
            ssize_t count = write(input[1], request + sent, size - sent);
            if (count > 0) sent += (size_t)count;
            else if (count == 0 || (errno != EINTR && errno != EAGAIN)) goto done;
            if (sent == size) { close(input[1]); input[1] = -1; }
        }
        if (available > 0 && output[0] >= 0 && streams[1].revents) {
            if (received == sizeof(response)) goto done;
            ssize_t count = read(output[0], response + received, sizeof(response) - received);
            if (count > 0) received += (size_t)count;
            else if (!count) { close(output[0]); output[0] = -1; }
            else if (errno != EINTR && errno != EAGAIN) goto done;
        }
        if (!finished) {
            pid_t reaped = waitpid(process, &status, WNOHANG);
            if (reaped == process) finished = 1;
            else if (reaped < 0 && errno != EINTR) {
                finished = 1; /* Unknown ownership never authorizes a kill. */
                goto done;
            }
        }
    }
    result = WIFEXITED(status) && WEXITSTATUS(status) == 0 && received == (size_t)expected_size &&
        !memcmp(response, expected, received);
done:
    if (process > 0 && !finished) {
        /* Only this read-only inspection child is owned here. This is never
         * update settlement and must not be reused to terminate a live Core. */
        kill(-process, SIGKILL);
        kill(process, SIGKILL);
        /* Capability presence cannot override a later MAC denial or an
         * uninterruptible task. Never turn uncertain cleanup into an unbounded
         * wait. This native command exits next; the child retains its application
         * lease until actual exit (and its parent-death signal on Linux). */
        const struct timespec pause = {.tv_nsec = 5000000};
        for (int i = 0; i < 200; i++) {
            pid_t reaped = waitpid(process, &status, WNOHANG);
            if (reaped == process || (reaped < 0 && errno != EINTR)) break;
            nanosleep(&pause, NULL);
        }
    }
    for (int i = 0; i < 2; i++) {
        if (input[i] >= 0) close(input[i]);
        if (output[i] >= 0) close(output[i]);
    }
    if (disposition_changed) sigaction(SIGCHLD, &previous, NULL);
    return result;
}

static int owner_inspect(const char *application, const char *executable,
    const char *uid_text, const char *candidate) {
    uid_t uid;
    if (getuid() != 0 || geteuid() != 0 || !uid_number(uid_text, &uid)) return BRANE_CONSUMERS_UNAVAILABLE;
    struct brane_consumer_snapshot snapshot;
    int result = branespace_consumer_registry_freeze(application, &snapshot);
    if (result != BRANE_CONSUMERS_OK) return result;
    const char *header = candidate ? "branespace.package_owner_preflight.v1\n" :
        "branespace.package_owner_inspect.v1\n";
    const char *operation = candidate ? "--branespace-package-owner-preflight" :
        "--branespace-package-owner-inspect";
    size_t count = 0, size = strlen(header);
    char *request = calloc(1024 * BRANE_CONSUMER_RECORD_LIMIT + PATH_MAX + 64, 1);
    int candidate_lease = -1;
    char command[PATH_MAX], before[65], after[65];
    result = BRANE_CONSUMERS_UNAVAILABLE;
    if (!request) goto done;
    memcpy(request, header, size);
    if (candidate) {
        size_t installed_size = strlen(application), candidate_size = strlen(candidate);
        if (!installed_size || installed_size >= PATH_MAX || !candidate_size || candidate_size >= PATH_MAX ||
            (!strncmp(application, candidate, candidate_size) &&
                (!application[candidate_size] || application[candidate_size] == '/')) ||
            (!strncmp(candidate, application, installed_size) &&
                (!candidate[installed_size] || candidate[installed_size] == '/'))) goto done;
        for (const unsigned char *p = (const unsigned char *)application; *p; p++)
            if (*p < 32 || *p == 127) goto done;
        for (const unsigned char *p = (const unsigned char *)candidate; *p; p++)
            if (*p < 32 || *p == 127) goto done;
        int length = snprintf(command, sizeof(command),
#if defined(__APPLE__)
            "%s/Contents/MacOS/BranespaceCLI",
#else
            "%s/bin/branespace",
#endif
            candidate);
        if (length <= 0 || (size_t)length >= sizeof(command)) goto done;
        candidate_lease = branespace_candidate_application_lease(command, candidate);
        /* Root fingerprints inert bytes before any candidate code executes.
         * With getuid()==0 every entry must be root-owned and non-writable by
         * ordinary users. Authenticating the archive remains the installer's job. */
        if (candidate_lease < 0 || !branespace_linux_fingerprint(candidate, before)) goto done;
        executable = command;
        memcpy(request + size, application, installed_size);
        size += installed_size;
        request[size++] = '\n';
    }
    for (size_t i = 0; i < snapshot.count; i++) {
        if (snapshot.records[i].uid != uid) continue;
        if (++count > 1024) goto done;
        int length = branespace_consumer_record_encode(&snapshot.records[i], request + size);
        if (!length) goto done;
        size += (size_t)length;
    }
    if (!count) goto done;
    brane_sha256 hash;
    char digest[65];
    brane_sha256_init(&hash);
    brane_sha256_update(&hash, request + strlen(header), size - strlen(header));
    brane_sha256_hex(&hash, digest);
    if (inspect(executable, operation, uid, request, size, digest)) {
        int current = branespace_consumer_registry_current(&snapshot);
        if (candidate && (!branespace_linux_fingerprint(candidate, after) || strcmp(before, after))) current = 0;
        result = current ? BRANE_CONSUMERS_OK : BRANE_CONSUMERS_CHANGED;
    }
done:
    if (candidate_lease >= 0) close(candidate_lease);
    free(request);
    branespace_consumer_registry_release(&snapshot);
    return result;
}

int branespace_consumer_owner_inspect(const char *application, const char *executable, const char *uid_text) {
    return owner_inspect(application, executable, uid_text, NULL);
}

int branespace_consumer_owner_preflight(const char *application, const char *executable,
    const char *uid_text, const char *candidate) {
    return owner_inspect(application, executable, uid_text, candidate);
}
