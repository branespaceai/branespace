/* Bounded native root-to-user update sessions. Root exchanges only public
 * coordinates and closed states; all private work occurs after UID drop. */
#if defined(__linux__)
#define _GNU_SOURCE
#elif !defined(__APPLE__)
#error "Package owner sessions require an admitted native platform"
#endif
#include "owner_update.h"
#include "../linux/fingerprint.h"
#include "../linux/sha256.h"
#include "../native/application_lease.h"
#include "../native/application_guard.h"
#include <errno.h>
#include <fcntl.h>
#if defined(__linux__)
#include <linux/capability.h>
#include <sys/syscall.h>
#elif defined(__APPLE__)
#include <libproc.h>
#include <sys/proc_info.h>
#include <sys/un.h>
#endif
#include <poll.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#define REQUEST_LIMIT (BRANE_CONSUMER_LIMIT * BRANE_CONSUMER_RECORD_LIMIT + 4096 + 128)

static long long milliseconds(void) {
    struct timespec value;
    return clock_gettime(CLOCK_MONOTONIC, &value) ? -1 :
        (long long)value.tv_sec * 1000 + value.tv_nsec / 1000000;
}

static int hex(const char *text, size_t length) {
    if (!text || strnlen(text, length + 1) != length) return 0;
    for (size_t i = 0; i < length; i++)
        if (!((text[i] >= '0' && text[i] <= '9') || (text[i] >= 'a' && text[i] <= 'f'))) return 0;
    return 1;
}

static int identifier(const char *text) {
    if (!text || strnlen(text, 37) != 36) return 0;
    for (size_t i = 0; i < 36; i++) {
        if (i == 8 || i == 13 || i == 18 || i == 23) { if (text[i] != '-') return 0; }
        else if (!((text[i] >= '0' && text[i] <= '9') || (text[i] >= 'a' && text[i] <= 'f'))) return 0;
    }
    return 1;
}

static int child_custody(void) {
    struct sigaction action;
    if (getuid() != 0 || geteuid() != 0 || getgid() != getegid() ||
        sigaction(SIGCHLD, NULL, &action) || action.sa_handler != SIG_DFL ||
        (action.sa_flags & SA_NOCLDWAIT)) return 0;
#if defined(__linux__)
    struct __user_cap_header_struct header = {.version = _LINUX_CAPABILITY_VERSION_3, .pid = 0};
    struct __user_cap_data_struct data[2] = {{0}};
    return !syscall(SYS_capget, &header, data) &&
        (data[0].effective & (1U << CAP_KILL));
#else
    struct proc_taskinfo task = {0};
    return proc_pidinfo(getpid(), PROC_PIDTASKINFO, 0, &task, sizeof(task)) == sizeof(task) &&
        task.pti_threadnum == 1;
#endif
}

int branespace_owner_update_peer(void) {
    struct stat input, output;
    struct sockaddr_storage address;
    int type = 0;
    socklen_t address_size = sizeof(address), value_size = sizeof(type);
    if (getuid() == 0 || getuid() != geteuid() || getgid() != getegid() ||
        fstat(STDIN_FILENO, &input) || fstat(STDOUT_FILENO, &output) ||
        !S_ISSOCK(input.st_mode) || input.st_dev != output.st_dev || input.st_ino != output.st_ino ||
        getsockname(STDIN_FILENO, (struct sockaddr *)&address, &address_size) || address.ss_family != AF_UNIX ||
        getsockopt(STDIN_FILENO, SOL_SOCKET, SO_TYPE, &type, &value_size) ||
        value_size != sizeof(type) || type != SOCK_STREAM)
        return 0;
#if defined(__linux__)
    struct ucred peer;
    socklen_t peer_size = sizeof(peer);
    return !getsockopt(STDIN_FILENO, SOL_SOCKET, SO_PEERCRED, &peer, &peer_size) &&
        peer_size == sizeof(peer) && peer.uid == 0 && peer.pid > 1 && peer.pid == getppid();
#else
    uid_t uid;
    gid_t gid;
    pid_t pid = 0;
    socklen_t pid_size = sizeof(pid);
    return !getpeereid(STDIN_FILENO, &uid, &gid) && uid == 0 &&
        !getsockopt(STDIN_FILENO, SOL_LOCAL, LOCAL_PEERPID, &pid, &pid_size) &&
        pid_size == sizeof(pid) && pid > 1 && pid == getppid();
#endif
}

static int owner_pair(int pair[2]) {
#if defined(__linux__)
    return socketpair(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0, pair);
#else
    /* child_custody has already established this native parent is single-threaded. */
    if (socketpair(AF_UNIX, SOCK_STREAM, 0, pair)) return -1;
    return fcntl(pair[0], F_SETFD, FD_CLOEXEC) || fcntl(pair[1], F_SETFD, FD_CLOEXEC) ? -1 : 0;
#endif
}

static int owner_command(char *destination, size_t size, const char *application) {
    return snprintf(destination, size,
#if defined(__APPLE__)
        "%s/Contents/MacOS/BranespaceCLI",
#else
        "%s/bin/branespace",
#endif
        application);
}

static int transfer(int socket, void *raw, size_t size, int writing, long long deadline) {
    unsigned char *cursor = raw;
    while (size) {
        long long now = milliseconds(), remaining = deadline - now;
        if (now < 0 || remaining <= 0) return 0;
        struct pollfd stream = {.fd = socket, .events = writing ? POLLOUT : POLLIN};
        int ready = poll(&stream, 1, (int)remaining);
        if (ready < 0 && errno == EINTR) continue;
        if (ready <= 0) return 0;
        ssize_t count = writing ? send(socket, cursor, size, MSG_NOSIGNAL) : recv(socket, cursor, size, 0);
        if (count < 0 && (errno == EINTR || errno == EAGAIN)) continue;
        if (count <= 0) return 0;
        cursor += count; size -= (size_t)count;
    }
    return 1;
}

static int exchange(struct brane_owner_update *session, const char *request, size_t length,
    const char *expected_state, int timeout_ms) {
    long long now = milliseconds();
    if (now < 0 || timeout_ms <= 0 || timeout_ms > 120000 || length > REQUEST_LIMIT) return 0;
    long long deadline = now + timeout_ms;
    unsigned char prefix[4] = {(unsigned char)(length >> 24), (unsigned char)(length >> 16),
        (unsigned char)(length >> 8), (unsigned char)length};
    if (!transfer(session->socket, prefix, 4, 1, deadline) ||
        !transfer(session->socket, (void *)request, length, 1, deadline)) return 0;
    char response[96], expected[96], pulse[96], stopped[96];
    int rejoining = !strcmp(expected_state, "rejoined");
    int size = snprintf(expected, sizeof(expected), "%s\n%s\n",
        rejoining ? "backed_up" : expected_state, session->digest);
    int stopped_size = snprintf(stopped, sizeof(stopped), "stopped\n%s\n", session->digest);
    int pulse_size = snprintf(pulse, sizeof(pulse), "backing_up\n%s\n", session->digest);
    if (size <= 0 || (size_t)size >= sizeof(expected) || pulse_size <= 0 ||
        (size_t)pulse_size >= sizeof(pulse) || stopped_size <= 0 ||
        (size_t)stopped_size >= sizeof(stopped)) return 0;
    for (;;) {
        if (!transfer(session->socket, prefix, 4, 0, deadline)) return 0;
        size_t received = ((size_t)prefix[0] << 24) | ((size_t)prefix[1] << 16) |
            ((size_t)prefix[2] << 8) | prefix[3];
        if (!received || received > sizeof(response) ||
            !transfer(session->socket, response, received, 0, deadline)) return 0;
        if (received == (size_t)size && !memcmp(response, expected, received)) {
            if (rejoining) session->phase = BRANE_OWNER_BACKED_UP;
            return 1;
        }
        if (rejoining && received == (size_t)stopped_size && !memcmp(response, stopped, received)) {
            session->phase = BRANE_OWNER_STOPPED;
            return 1;
        }
        // Only this exact backup may extend its idle wait. Never resend a command.
        if (strcmp(expected_state, "backed_up") || received != (size_t)pulse_size ||
            memcmp(response, pulse, received) ||
            (session->backup_liveness && !session->backup_liveness())) return 0;
        now = milliseconds();
        if (now < 0) return 0;
        deadline = now + timeout_ms;
    }
}

static int reap(struct brane_owner_update *session, int timeout_ms, int *status) {
    long long start = milliseconds();
    if (start < 0) return 0;
    while (1) {
        pid_t result = waitpid(session->process, status, WNOHANG);
        if (result == session->process) { session->process = -1; return 1; }
        if (result < 0 && errno != EINTR) { session->process = -1; return -1; }
        long long now = milliseconds();
        if (now < 0 || now - start >= timeout_ms) return 0;
        const struct timespec pause = {.tv_nsec = 5000000};
        nanosleep(&pause, NULL);
    }
}

void branespace_owner_update_close_bounded(struct brane_owner_update *session, int grace_ms) {
    if (!session || session->parent != getpid() || grace_ms < 0 || grace_ms > 35000) return;
    if (session->socket >= 0) { shutdown(session->socket, SHUT_WR); close(session->socket); session->socket = -1; }
    if (session->process > 0) {
        int status = 0;
        if (!reap(session, grace_ms, &status) && session->process > 0 && child_custody()) {
            /* This is only the temporary coordinator's process group. Existing
             * Core/service holders are independent, never children of this group. */
            kill(-session->process, SIGKILL);
            kill(session->process, SIGKILL);
            reap(session, grace_ms > 0 ? 1000 : 0, &status);
        }
    }
    if (session->installed_lease >= 0) close(session->installed_lease);
    if (session->candidate_lease >= 0) close(session->candidate_lease);
    session->installed_lease = session->candidate_lease = -1;
}

void branespace_owner_update_close(struct brane_owner_update *session) {
    branespace_owner_update_close_bounded(session, 35000);
}

int branespace_package_update_intent(const struct brane_package_update *update,
    const struct brane_consumer_snapshot *inventory, char intent[4096]) {
    if (!update || !inventory || !intent || !update->application || !update->candidate || !update->owner ||
#if defined(__APPLE__)
        strcmp(update->owner, "homebrew") ||
#else
        (strcmp(update->owner, "apt") && strcmp(update->owner, "dnf")) ||
#endif
        !identifier(update->update_id) ||
        !hex(update->previous_sha256, 64) || !hex(update->candidate_sha256, 64) ||
        !hex(inventory->sha256, 64)) return 0;
    size_t a = strnlen(update->application, PATH_MAX), b = strnlen(update->candidate, PATH_MAX);
    if (!a || a >= PATH_MAX || !b || b >= PATH_MAX ||
        (!strncmp(update->application, update->candidate, b) &&
            (!update->application[b] || update->application[b] == '/')) ||
        (!strncmp(update->candidate, update->application, a) &&
            (!update->candidate[a] || update->candidate[a] == '/'))) return 0;
    char quoted[PATH_MAX * 2 + 3];
    if (!branespace_linux_json_quote(update->application, quoted, sizeof(quoted), 0)) return 0;
    int length = snprintf(intent, 4096,
        "{\"application\":%s,\"candidate_sha256\":\"%s\",\"owner\":\"%s\",\"previous_sha256\":\"%s\","
        "\"registrations_sha256\":\"%s\",\"schema\":\"branespace.application_update_intent.v1\",\"update_id\":\"%s\"}",
        quoted, update->candidate_sha256, update->owner, update->previous_sha256, inventory->sha256, update->update_id);
    return length > 0 && length < 4096 ? length : 0;
}

static int owner_start(const struct brane_package_update *update,
    const struct brane_consumer_snapshot *inventory, uid_t uid,
    struct brane_owner_update *session, int timeout_ms, const int guard[4]) {
    if (!session) return 0;
    *session = (struct brane_owner_update){.parent = getpid(), .process = -1, .socket = -1,
        .installed_lease = -1, .candidate_lease = -1, .phase = BRANE_OWNER_UNKNOWN};
    char intent[4096];
    if (timeout_ms <= 0 || timeout_ms > 120000 || !child_custody() || !update || !inventory || uid == 0 || uid == (uid_t)-1 ||
        !branespace_package_update_intent(update, inventory, intent) || !inventory->count ||
        inventory->count > BRANE_CONSUMER_LIMIT || !branespace_consumer_registry_current(inventory)) return 0;
    size_t owned = 0;
    for (size_t i = 0; i < inventory->count; i++) if (inventory->records[i].uid == uid) owned++;
    if (!owned || owned > 64) return 0;
    char executable[PATH_MAX], installed[PATH_MAX], digest[65];
    int length = owner_command(executable, sizeof(executable), update->candidate);
    int installed_length = owner_command(installed, sizeof(installed), update->application);
    if (length <= 0 || (size_t)length >= sizeof(executable) || installed_length <= 0 ||
        (size_t)installed_length >= sizeof(installed)) return 0;
    /* The installer runs outside both trees; these are inert-byte leases, not
     * a claim that its own mapped executable is the installed application. */
    int repair = guard != NULL, replaced = 0;
    if (!repair) session->installed_lease = branespace_candidate_application_lease(installed, update->application);
    session->candidate_lease = branespace_candidate_application_lease(executable, update->candidate);
    int success = 0, pair[2] = {-1, -1};
    char *request = NULL;
    if ((!repair && session->installed_lease < 0) || session->candidate_lease < 0 ||
        (repair && !branespace_application_update_guard_current(update->application, intent, strlen(intent), guard)) ||
        !branespace_linux_fingerprint(update->application, digest)) goto done;
    replaced = repair && !strcmp(digest, update->candidate_sha256);
    if ((!replaced && strcmp(digest, update->previous_sha256)) ||
        !branespace_linux_fingerprint(update->candidate, digest) || strcmp(digest, update->candidate_sha256)) goto done;
    request = calloc(REQUEST_LIMIT, 1);
    if (!request) goto done;
    size_t size = (size_t)snprintf(request, REQUEST_LIMIT, "%s\n%s\n",
        repair ? "branespace.package_owner_repair.v1" : "branespace.package_owner_update.v1", intent);
    for (size_t i = 0; i < inventory->count; i++) {
        if (size + BRANE_CONSUMER_RECORD_LIMIT > REQUEST_LIMIT) goto done;
        length = branespace_consumer_record_encode(&inventory->records[i], request + size);
        if (length <= 0) goto done;
        size += (size_t)length;
    }
    brane_sha256 hash;
    brane_sha256_init(&hash); brane_sha256_update(&hash, request, size); brane_sha256_hex(&hash, session->digest);
    strcpy(session->candidate, update->candidate);
    strcpy(session->candidate_sha256, update->candidate_sha256);
    if (owner_pair(pair)) goto done;
    pid_t parent = getpid();
    session->process = fork();
    if (session->process == 0)
        branespace_package_owner_exec(executable,
            repair ? "--branespace-package-owner-repair" : "--branespace-package-owner-update",
            uid, pair[1], pair[1], parent);
    if (session->process < 0) goto done;
    close(pair[1]); pair[1] = -1;
    session->socket = pair[0]; pair[0] = -1;
    if (fcntl(session->socket, F_SETFL, O_NONBLOCK) ||
        !exchange(session, request, size, repair ? "rejoined" : "inspected", timeout_ms) ||
        !branespace_consumer_registry_current(inventory) ||
        (repair && !branespace_application_update_guard_current(update->application, intent, strlen(intent), guard)) ||
        !branespace_linux_fingerprint(update->candidate, digest) || strcmp(digest, update->candidate_sha256)) goto done;
    if (!repair) session->phase = BRANE_OWNER_INSPECTED;
    success = 1;
done:
    free(request);
    for (int i = 0; i < 2; i++) if (pair[i] >= 0) close(pair[i]);
    if (!success) branespace_owner_update_close(session);
    return success;
}

int branespace_owner_update_start(const struct brane_package_update *update,
    const struct brane_consumer_snapshot *inventory, uid_t uid,
    struct brane_owner_update *session, int timeout_ms) {
    return owner_start(update, inventory, uid, session, timeout_ms, NULL);
}

int branespace_owner_update_resume(const struct brane_package_update *update,
    const struct brane_consumer_snapshot *inventory, uid_t uid, const int guard[4],
    struct brane_owner_update *session, int timeout_ms) {
    if (!guard) return 0;
    return owner_start(update, inventory, uid, session, timeout_ms, guard);
}

int branespace_owner_retirement_start(const char *application, const char *operation,
    const struct brane_consumer_snapshot *inventory, uid_t uid,
    struct brane_owner_update *session, int timeout_ms) {
    if (!session) return 0;
    *session = (struct brane_owner_update){.parent = getpid(), .process = -1, .socket = -1,
        .installed_lease = -1, .candidate_lease = -1, .phase = BRANE_OWNER_UNKNOWN, .retirement = 1};
    if (timeout_ms <= 0 || timeout_ms > 120000 || !child_custody() || !application ||
        !identifier(operation) || uid == 0 || uid == (uid_t)-1 ||
        !inventory || !inventory->count || inventory->count > BRANE_CONSUMER_LIMIT ||
        !branespace_consumer_registry_current(inventory)) return 0;
    char executable[PATH_MAX], observed[65];
    int length = owner_command(executable, sizeof(executable), application);
    if (length <= 0 || (size_t)length >= sizeof(executable) || strlen(application) >= PATH_MAX) return 0;
    session->installed_lease = branespace_candidate_application_lease(executable, application);
    int success = 0, pair[2] = {-1, -1};
    char *request = NULL;
    if (session->installed_lease < 0 || !branespace_linux_fingerprint(application, session->candidate_sha256)) goto done;
    strcpy(session->candidate, application);
    request = calloc(64 * BRANE_CONSUMER_RECORD_LIMIT + 256, 1);
    if (!request) goto done;
    size_t size = (size_t)snprintf(request, 256, "branespace.package_owner_retirement.v1\n%s\n%s\n",
        operation, session->candidate_sha256);
    size_t owned = 0;
    for (size_t i = 0; i < inventory->count; i++) {
        if (inventory->records[i].uid != uid) continue;
        if (++owned > 64) goto done;
        length = branespace_consumer_record_encode(&inventory->records[i], request + size);
        if (length <= 0) goto done;
        size += (size_t)length;
    }
    if (!owned) goto done;
    brane_sha256 hash;
    brane_sha256_init(&hash); brane_sha256_update(&hash, request, size); brane_sha256_hex(&hash, session->digest);
    if (owner_pair(pair)) goto done;
    pid_t parent = getpid();
    session->process = fork();
    if (session->process == 0)
        branespace_package_owner_exec(executable, "--branespace-package-owner-retirement",
            uid, pair[1], pair[1], parent);
    if (session->process < 0) goto done;
    close(pair[1]); pair[1] = -1;
    session->socket = pair[0]; pair[0] = -1;
    if (fcntl(session->socket, F_SETFL, O_NONBLOCK) || !exchange(session, request, size, "inspected", timeout_ms) ||
        !branespace_consumer_registry_current(inventory) || !branespace_linux_fingerprint(application, observed) ||
        strcmp(observed, session->candidate_sha256)) goto done;
    session->phase = BRANE_OWNER_INSPECTED;
    success = 1;
done:
    free(request);
    for (int i = 0; i < 2; i++) if (pair[i] >= 0) close(pair[i]);
    if (!success) branespace_owner_update_close(session);
    return success;
}

int branespace_homebrew_owner_start(const char *application, const char *sha256,
    const char *request, size_t size, uid_t uid, int detaching,
    struct brane_owner_update *session, int timeout_ms) {
    if (!session) return 0;
    *session = (struct brane_owner_update){.parent = getpid(), .process = -1, .socket = -1,
        .installed_lease = -1, .candidate_lease = -1, .phase = BRANE_OWNER_UNKNOWN, .retirement = detaching};
#if !defined(__APPLE__)
    (void)application; (void)sha256; (void)request; (void)size; (void)uid; (void)timeout_ms;
    return 0;
#else
    if (!child_custody() || !application || strlen(application) >= PATH_MAX || !hex(sha256, 64) ||
        !request || !size || size > 64 * 512 + 8192 || !uid || uid == (uid_t)-1 ||
        (detaching != 0 && detaching != 1)) return 0;
    char executable[PATH_MAX], observed[65];
    int length = owner_command(executable, sizeof(executable), application);
    if (length <= 0 || (size_t)length >= sizeof(executable)) return 0;
    session->candidate_lease = branespace_candidate_application_lease(executable, application);
    int success = 0, pair[2] = {-1, -1};
    if (session->candidate_lease < 0 || !branespace_linux_fingerprint(application, observed) ||
        strcmp(observed, sha256)) goto done;
    strcpy(session->candidate, application);
    strcpy(session->candidate_sha256, sha256);
    brane_sha256 hash;
    brane_sha256_init(&hash); brane_sha256_update(&hash, request, size); brane_sha256_hex(&hash, session->digest);
    if (owner_pair(pair)) goto done;
    pid_t parent = getpid();
    session->process = fork();
    if (session->process == 0)
        branespace_package_owner_exec(executable, "--branespace-homebrew-owner", uid, pair[1], pair[1], parent);
    if (session->process < 0) goto done;
    close(pair[1]); pair[1] = -1;
    session->socket = pair[0]; pair[0] = -1;
    if (fcntl(session->socket, F_SETFL, O_NONBLOCK) ||
        !exchange(session, request, size, "inspected", timeout_ms) ||
        !branespace_linux_fingerprint(application, observed) || strcmp(observed, sha256)) goto done;
    session->phase = BRANE_OWNER_INSPECTED;
    success = 1;
done:
    for (int i = 0; i < 2; i++) if (pair[i] >= 0) close(pair[i]);
    if (!success) branespace_owner_update_close(session);
    return success;
#endif
}

int branespace_owner_update_step(struct brane_owner_update *session, const char *operation, int timeout_ms) {
    if (timeout_ms <= 0 || timeout_ms > 120000 || !session || session->parent != getpid() || !child_custody() || !operation ||
        session->process <= 0 || session->socket < 0) return 0;
    int next = BRANE_OWNER_UNKNOWN;
    const char *expected = NULL;
    if (!strcmp(operation, "prepare") && session->phase == BRANE_OWNER_INSPECTED)
        next = BRANE_OWNER_PREPARED, expected = "ready";
    else if (session->retirement && !strcmp(operation, "retire") && session->phase == BRANE_OWNER_PREPARED)
        next = BRANE_OWNER_COMPLETED, expected = "completed";
    else if (!session->retirement && !strcmp(operation, "stop") && session->phase == BRANE_OWNER_PREPARED)
        next = BRANE_OWNER_STOPPED, expected = "stopped";
    else if (!session->retirement && !strcmp(operation, "backup") && session->phase == BRANE_OWNER_STOPPED)
        next = BRANE_OWNER_BACKED_UP, expected = "backed_up";
    else if (!session->retirement && !strcmp(operation, "hold") && session->phase == BRANE_OWNER_BACKED_UP)
        next = BRANE_OWNER_BACKED_UP, expected = "stopped";
    else if (!session->retirement && !strcmp(operation, "publish") && session->phase == BRANE_OWNER_BACKED_UP)
        next = BRANE_OWNER_SELECTED, expected = "selected";
    else if (!session->retirement && !strcmp(operation, "finish") && session->phase == BRANE_OWNER_SELECTED)
        next = BRANE_OWNER_COMPLETED, expected = "completed";
    else if (!session->retirement && !strcmp(operation, "cancel") &&
        (session->phase == BRANE_OWNER_INSPECTED || session->phase == BRANE_OWNER_PREPARED))
        next = BRANE_OWNER_CANCELLED, expected = "cancelled";
    if (!expected) return 0;
    char request[96], digest[65];
    int length = snprintf(request, sizeof(request), "%s\n%s\n", operation, session->digest);
    /* Mark uncertainty before dispatch. A later call cannot resend the command. */
    session->phase = BRANE_OWNER_UNKNOWN;
    if (length <= 0 || (size_t)length >= sizeof(request) ||
        !branespace_linux_fingerprint(session->candidate, digest) || strcmp(digest, session->candidate_sha256) ||
        !exchange(session, request, (size_t)length, expected, timeout_ms) ||
        !branespace_linux_fingerprint(session->candidate, digest) || strcmp(digest, session->candidate_sha256)) return 0;
    if (next == BRANE_OWNER_COMPLETED || next == BRANE_OWNER_CANCELLED) {
        int status = 0;
        if (reap(session, 1000, &status) != 1 || !WIFEXITED(status) || WEXITSTATUS(status) != 0) return 0;
    }
    if (next == BRANE_OWNER_STOPPED && session->installed_lease >= 0) {
        close(session->installed_lease); session->installed_lease = -1;
    }
    session->phase = next;
    return 1;
}
