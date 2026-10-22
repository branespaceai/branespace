/* Native all-account update coordination; candidate/manager trust is upstream.
 * Root retains public progress and file custody. Ordinary participants retain
 * their own private registrations, database authority and service controls. */
#if defined(__linux__)
#define _GNU_SOURCE
#elif !defined(__APPLE__)
#error "Package coordination requires an admitted native platform"
#endif
#include "transaction.h"
#include "../linux/fingerprint.h"
#include "../native/application_guard.h"
#include "../native/application_lease.h"
#include "../native/update_custody.h"
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/file.h>
#include <sys/random.h>
#if defined(__APPLE__)
#include <mach-o/dyld.h>
#endif
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

static long long milliseconds(void) {
    struct timespec value;
    return clock_gettime(CLOCK_MONOTONIC, &value) ? -1 :
        (long long)value.tv_sec * 1000 + value.tv_nsec / 1000000;
}

static int remaining(long long deadline) {
    long long now = milliseconds(), left = deadline - now;
    return now >= 0 && left > 0 && left <= 120000 ? (int)left : 0;
}

static int same_bytes(const char *path, const char *expected) {
    char observed[65];
    return branespace_linux_fingerprint(path, observed) && !strcmp(observed, expected);
}

static int write_all(int descriptor, const void *raw, size_t length) {
    const unsigned char *cursor = raw;
    while (length) {
        ssize_t count = write(descriptor, cursor, length);
        if (count < 0 && errno == EINTR) continue;
        if (count <= 0) return 0;
        cursor += count; length -= (size_t)count;
    }
    return 1;
}

static int private_directory(int descriptor) {
    struct stat value;
    return descriptor >= 3 && !fstat(descriptor, &value) && S_ISDIR(value.st_mode) &&
        value.st_uid == 0 && (value.st_mode & 07777) == 0700;
}

static int flush_device(int descriptor) {
#if defined(__APPLE__)
    return fcntl(descriptor, F_FULLFSYNC);
#else
    (void)descriptor;
    return 0;
#endif
}

static int phase(struct brane_package_transaction *transaction, const char *state) {
    transaction->phase = BRANE_PACKAGE_UNKNOWN;
    unsigned char nonce[16];
    char name[48] = "state-";
#if defined(__APPLE__)
    if (getentropy(nonce, sizeof(nonce))) return 0;
#else
    if (getrandom(nonce, sizeof(nonce), 0) != (ssize_t)sizeof(nonce)) return 0;
#endif
    for (size_t i = 0; i < sizeof(nonce); i++) snprintf(name + 6 + i * 2, 3, "%02x", nonce[i]);
    int descriptor = openat(transaction->journal, name,
        O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0600);
    if (descriptor < 3) { if (descriptor >= 0) close(descriptor); return 0; }
    int result = write_all(descriptor, state, strlen(state)) && write_all(descriptor, "\n", 1) &&
        !fsync(descriptor) && !renameat(transaction->journal, name, transaction->journal, "state") &&
        !fsync(transaction->journal) && !flush_device(descriptor);
    close(descriptor);
    return result;
}

static int request_bytes(int descriptor, const void *raw, size_t length, int resume) {
    if (!resume) return write_all(descriptor, raw, length);
    const unsigned char *expected = raw;
    unsigned char buffer[256];
    while (length) {
        size_t size = length < sizeof(buffer) ? length : sizeof(buffer);
        ssize_t count = read(descriptor, buffer, size);
        if (count < 0 && errno == EINTR) continue;
        if (count <= 0 || memcmp(buffer, expected, (size_t)count)) return 0;
        expected += count; length -= (size_t)count;
    }
    return 1;
}

static int repair_phase(int journal) {
    int descriptor = openat(journal, "state", O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC);
    if (descriptor < 3) { if (descriptor >= 0) close(descriptor); return 0; }
    char state[32];
    struct stat value;
    int result = !fstat(descriptor, &value) && S_ISREG(value.st_mode) && value.st_uid == 0 &&
        value.st_nlink == 1 && (value.st_mode & 07777) == 0600 && value.st_size > 0 && value.st_size < (off_t)sizeof(state);
    ssize_t size = result ? read(descriptor, state, sizeof(state) - 1) : -1;
    close(descriptor);
    if (size <= 0 || size != value.st_size) return 0;
    state[size] = '\0';
    if (!strcmp(state, "stopping\n") || !strcmp(state, "backing_up\n")) return 2;
    return !strcmp(state, "held\n") || !strcmp(state, "admitting\n") ||
        !strcmp(state, "selected\n") || !strcmp(state, "completing\n") || !strcmp(state, "restoring\n");
}

static int journal(struct brane_package_transaction *transaction, int resume) {
    char name[NAME_MAX + 1], quoted[PATH_MAX * 2 + 3];
    const char *base = strrchr(transaction->application, '/');
    if (!base || base == transaction->application || !base[1]) return 0;
    int length = snprintf(name, sizeof(name), ".%s.branespace-package-updates", base + 1);
    if (length <= 0 || (size_t)length >= sizeof(name) ||
        !branespace_linux_json_quote(transaction->candidate, quoted, sizeof(quoted), 0)) return 0;
    /* Reuse the exact native parent already validated and retained by the
     * inventory. Its platform rules include macOS's root:admin /Applications. */
    int directory = fcntl(transaction->inventory.parent, F_DUPFD_CLOEXEC, 3), workspace = -1, descriptor = -1;
    int result = 0;
    struct stat value;
    if (directory < 3 || !branespace_consumer_registry_current(&transaction->inventory)) goto done;
    if (!resume && mkdirat(directory, name, 0700) && errno != EEXIST) goto done;
    workspace = openat(directory, name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    if (!private_directory(workspace) || (!resume && mkdirat(workspace, transaction->update_id, 0700))) goto done;
    transaction->journal = openat(workspace, transaction->update_id, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    if (!private_directory(transaction->journal) || flock(transaction->journal, LOCK_EX | LOCK_NB)) goto done;
    descriptor = openat(transaction->journal, "request",
        (resume ? O_RDONLY : O_WRONLY | O_CREAT | O_EXCL) | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC, 0600);
    static const char schema[] = "branespace.package_transaction.v1\n";
    if (descriptor < 3 || fstat(descriptor, &value) || !S_ISREG(value.st_mode) || value.st_uid != 0 ||
        value.st_nlink != 1 || (value.st_mode & 07777) != 0600 ||
        !request_bytes(descriptor, schema, sizeof(schema) - 1, resume) ||
        !request_bytes(descriptor, quoted, strlen(quoted), resume) || !request_bytes(descriptor, "\n", 1, resume) ||
        !request_bytes(descriptor, transaction->intent, transaction->intent_size, resume) ||
        !request_bytes(descriptor, "\n", 1, resume)) goto done;
    for (size_t i = 0; i < transaction->inventory.count; i++) {
        char record[BRANE_CONSUMER_RECORD_LIMIT];
        int size = branespace_consumer_record_encode(&transaction->inventory.records[i], record);
        if (!size || !request_bytes(descriptor, record, (size_t)size, resume)) goto done;
    }
    char extra;
    if (resume) {
        int recorded_phase = repair_phase(transaction->journal);
        if (read(descriptor, &extra, 1) != 0 || !recorded_phase) goto done;
        transaction->backup_pending = recorded_phase == 2;
    }
    result = !fsync(descriptor) && !fsync(transaction->journal) && !fsync(workspace) && !fsync(directory) &&
        (resume || !flush_device(descriptor));
done:
    if (descriptor >= 0) close(descriptor);
    if (workspace >= 0) close(workspace);
    if (directory >= 0) close(directory);
    return result;
}

void branespace_package_transaction_close(struct brane_package_transaction *transaction) {
    if (!transaction || transaction->process != getpid()) return;
    long long start = milliseconds(), deadline = start < 0 ? 0 : start + 35000;
    /* Deliver EOF to every account before waiting on any one of them. */
    for (size_t i = 0; i < transaction->participants_count; i++) {
        struct brane_owner_update *participant = &transaction->participants[i];
        if (participant->socket >= 0) shutdown(participant->socket, SHUT_WR);
    }
    for (size_t i = 0; i < transaction->participants_count; i++)
        branespace_owner_update_close_bounded(&transaction->participants[i], remaining(deadline));
    free(transaction->participants);
    transaction->participants = NULL; transaction->participants_count = 0;
    branespace_consumer_registry_release(&transaction->inventory);
    for (int i = 0; i < 4; i++) {
        if (transaction->guard[i] >= 0) close(transaction->guard[i]);
        transaction->guard[i] = -1;
    }
    if (transaction->installed_lease >= 0) close(transaction->installed_lease);
    if (transaction->candidate_lease >= 0) close(transaction->candidate_lease);
    if (transaction->journal >= 0) close(transaction->journal);
    transaction->journal = transaction->installed_lease = transaction->candidate_lease = -1;
    transaction->process = -1;
}

static int join_owners(struct brane_package_transaction *transaction, int resume, long long deadline) {
    if (transaction->participants || transaction->participants_count) return 0;
    transaction->participants = calloc(transaction->inventory.count + 1, sizeof(*transaction->participants));
    if (!transaction->participants) return 0;
    for (size_t i = 0; i < transaction->inventory.count; i++) {
        uid_t uid = transaction->inventory.records[i].uid;
        if (i && uid == transaction->inventory.records[i - 1].uid) continue;
        struct brane_owner_update *participant = &transaction->participants[transaction->participants_count++];
        int joined = resume ? branespace_owner_update_resume(&transaction->update,
            &transaction->inventory, uid, transaction->guard, participant, remaining(deadline)) :
            branespace_owner_update_start(&transaction->update, &transaction->inventory, uid, participant, remaining(deadline));
        if (!joined) return 0;
    }
    return branespace_consumer_registry_current(&transaction->inventory);
}

enum start_mode { FRESH, REJOIN, RESTORE_FILES };

static int transaction_start(const struct brane_package_update *update,
    struct brane_package_transaction *transaction, int timeout_ms, enum start_mode mode,
    int (*relay_backup)(void)) {
    int resume = mode != FRESH, restore = mode == RESTORE_FILES;
    if (!transaction) return 0;
    *transaction = (struct brane_package_transaction){.process = getpid(), .phase = BRANE_PACKAGE_UNKNOWN,
        .journal = -1, .installed_lease = -1, .candidate_lease = -1, .guard = {-1, -1, -1, -1},
        .inventory = {.parent = -1, .directory = -1}, .backup_liveness = relay_backup};
    long long start = milliseconds();
    if (start < 0 || timeout_ms <= 0 || timeout_ms > 120000 || getuid() != 0 || geteuid() != 0 ||
        getgid() != getegid() || !update || !update->application ||
        (resume ? branespace_consumer_registry_resume : branespace_consumer_registry_freeze)
            (update->application, &transaction->inventory) != BRANE_CONSUMERS_OK) return 0;
    long long deadline = start + timeout_ms;
    int success = 0, size = branespace_package_update_intent(update, &transaction->inventory, transaction->intent);
    if (!size || transaction->inventory.count > BRANE_CONSUMER_LIMIT) goto done;
    transaction->intent_size = (size_t)size;
    strcpy(transaction->application, update->application); strcpy(transaction->candidate, update->candidate);
    strcpy(transaction->update_id, update->update_id);
    strcpy(transaction->previous_sha256, update->previous_sha256);
    strcpy(transaction->candidate_sha256, update->candidate_sha256);
    transaction->update = (struct brane_package_update){transaction->application, transaction->candidate,
#if defined(__APPLE__)
        "homebrew",
#else
        !strcmp(update->owner, "apt") ? "apt" : "dnf",
#endif
        transaction->update_id,
        transaction->previous_sha256, transaction->candidate_sha256};
    char installed[PATH_MAX], candidate[PATH_MAX];
    const char *entry =
#if defined(__APPLE__)
        "Contents/MacOS/BranespaceCLI";
#else
        "bin/branespace";
#endif
    int a = snprintf(installed, sizeof(installed), "%s/%s", transaction->application, entry);
    int b = snprintf(candidate, sizeof(candidate), "%s/%s", transaction->candidate, entry);
    if (a <= 0 || (size_t)a >= sizeof(installed) || b <= 0 || (size_t)b >= sizeof(candidate)) goto done;
    if (!resume) transaction->installed_lease = branespace_candidate_application_lease(installed, transaction->application);
    transaction->candidate_lease = branespace_candidate_application_lease(candidate, transaction->candidate);
    if ((!resume && transaction->installed_lease < 0) || transaction->candidate_lease < 0 ||
        (!restore && !same_bytes(transaction->application, transaction->previous_sha256) &&
            !(resume && same_bytes(transaction->application, transaction->candidate_sha256))) ||
        !same_bytes(transaction->candidate, transaction->candidate_sha256) || !journal(transaction, resume)) goto done;
    int before_replacement = 0;
    if (resume) {
        if (branespace_application_update_guard(transaction->application, transaction->intent,
                transaction->intent_size, 1, transaction->guard) != 1) goto done;
        before_replacement = same_bytes(transaction->application, transaction->previous_sha256) &&
            (transaction->backup_pending || !same_bytes(transaction->application, transaction->candidate_sha256));
        if ((!restore && !before_replacement &&
                !same_bytes(transaction->application, transaction->candidate_sha256)) ||
            (transaction->backup_pending && !before_replacement)) goto done;
    } else if (!phase(transaction, "inspecting")) goto done;
    if ((!restore || before_replacement) && !join_owners(transaction, resume, deadline)) goto done;
    if (before_replacement) {
        if (!phase(transaction, "backing_up")) goto done;
        for (size_t i = 0; i < transaction->participants_count; i++) {
            struct brane_owner_update *participant = &transaction->participants[i];
            participant->backup_liveness = transaction->backup_liveness;
            if (participant->phase == BRANE_OWNER_STOPPED &&
                !branespace_owner_update_step(participant, "backup", timeout_ms)) goto done;
            if (participant->phase != BRANE_OWNER_BACKED_UP) goto done;
        }
        if (!same_bytes(transaction->application, transaction->previous_sha256)) goto done;
    }
    if (!branespace_consumer_registry_current(&transaction->inventory) ||
        !phase(transaction, restore ? "restoring" : resume ? "held" : "inspected")) goto done;
    transaction->phase = restore ? BRANE_PACKAGE_RESTORING : resume ? BRANE_PACKAGE_HELD : BRANE_PACKAGE_INSPECTED;
    success = 1;
done:
    if (!success) branespace_package_transaction_close(transaction);
    return success;
}

int branespace_package_transaction_start(const struct brane_package_update *update,
    struct brane_package_transaction *transaction, int timeout_ms) {
    return transaction_start(update, transaction, timeout_ms, FRESH, NULL);
}

int branespace_package_transaction_resume(const struct brane_package_update *update,
    struct brane_package_transaction *transaction, int timeout_ms) {
    return transaction_start(update, transaction, timeout_ms, REJOIN, NULL);
}

int branespace_package_transaction_restore(const struct brane_package_update *update,
    struct brane_package_transaction *transaction, int timeout_ms) {
    return transaction_start(update, transaction, timeout_ms, RESTORE_FILES, NULL);
}

static int guarded(struct brane_package_transaction *transaction, const char *expected) {
    return branespace_application_update_guard_current(transaction->application, transaction->intent,
        transaction->intent_size, transaction->guard) && same_bytes(transaction->application, expected) &&
        branespace_application_update_guard_current(transaction->application, transaction->intent,
            transaction->intent_size, transaction->guard);
}

int branespace_package_transaction_step(struct brane_package_transaction *transaction,
    const char *operation, int timeout_ms) {
    if (!transaction || transaction->process != getpid() || getuid() != 0 || geteuid() != 0 ||
        getgid() != getegid() || !operation || timeout_ms <= 0 || timeout_ms > 120000) return 0;
    if (!strcmp(operation, "hold") &&
        (transaction->phase == BRANE_PACKAGE_HELD || transaction->phase == BRANE_PACKAGE_RESTORING)) {
        int held = transaction->phase;
        transaction->phase = BRANE_PACKAGE_UNKNOWN;
        long long now = milliseconds();
        if (now < 0 || !branespace_consumer_registry_current(&transaction->inventory) ||
            !same_bytes(transaction->candidate, transaction->candidate_sha256) ||
            !branespace_application_update_guard_current(transaction->application, transaction->intent,
                transaction->intent_size, transaction->guard)) return 0;
        for (size_t i = 0; i < transaction->participants_count; i++)
            if (!branespace_owner_update_step(&transaction->participants[i], "hold", remaining(now + timeout_ms)))
                return 0;
        transaction->phase = held;
        return 1;  // No journal, installed-tree or storage mutation during unpack.
    }
    const char *state = NULL, *completed = NULL;
    int restore = transaction->phase == BRANE_PACKAGE_RESTORING;
    int next = BRANE_PACKAGE_UNKNOWN;
    if (!strcmp(operation, "prepare") && transaction->phase == BRANE_PACKAGE_INSPECTED)
        state = "preparing", completed = "prepared", next = BRANE_PACKAGE_PREPARED;
    else if (!strcmp(operation, "stop") && transaction->phase == BRANE_PACKAGE_PREPARED)
        state = "stopping", completed = "held", next = BRANE_PACKAGE_HELD;
    else if (!strcmp(operation, "publish") && (transaction->phase == BRANE_PACKAGE_HELD || restore))
        state = "admitting", completed = "selected", next = BRANE_PACKAGE_SELECTED;
    else if (!strcmp(operation, "finish") && transaction->phase == BRANE_PACKAGE_SELECTED)
        state = "completing", completed = "completed", next = BRANE_PACKAGE_COMPLETED;
    else if (!strcmp(operation, "cancel") &&
        (transaction->phase == BRANE_PACKAGE_INSPECTED || transaction->phase == BRANE_PACKAGE_PREPARED))
        state = "cancelling", completed = "cancelled", next = BRANE_PACKAGE_CANCELLED;
    if (!state) return 0;
    transaction->phase = BRANE_PACKAGE_UNKNOWN;
    long long now = milliseconds();
    if (now < 0 || !branespace_consumer_registry_current(&transaction->inventory) ||
        !same_bytes(transaction->candidate, transaction->candidate_sha256) ||
        !phase(transaction, state)) return 0;
    long long deadline = now + timeout_ms;
    if ((next == BRANE_PACKAGE_SELECTED || next == BRANE_PACKAGE_COMPLETED) &&
        !guarded(transaction, transaction->candidate_sha256)) return 0;
    if (restore && !transaction->participants && !join_owners(transaction, 1, deadline)) return 0;
    if (next == BRANE_PACKAGE_COMPLETED) {
        if (!branespace_application_update_complete(transaction->application, transaction->update_id,
            transaction->intent, transaction->intent_size, transaction->guard)) return 0;
        for (int i = 0; i < 4; i++) { close(transaction->guard[i]); transaction->guard[i] = -1; }
        branespace_consumer_registry_release(&transaction->inventory);
    }
    for (size_t i = 0; i < transaction->participants_count; i++)
        if (!branespace_owner_update_step(&transaction->participants[i], operation, remaining(deadline))) return 0;
    if (next == BRANE_PACKAGE_HELD) {
        close(transaction->installed_lease); transaction->installed_lease = -1;
        if (!branespace_consumer_registry_current(&transaction->inventory) ||
            branespace_application_update_guard(transaction->application, transaction->intent,
                transaction->intent_size, 0, transaction->guard) != 1 ||
            !guarded(transaction, transaction->previous_sha256) || !phase(transaction, "backing_up")) return 0;
        for (size_t i = 0; i < transaction->participants_count; i++) {
            transaction->participants[i].backup_liveness = transaction->backup_liveness;
            if (!branespace_owner_update_step(&transaction->participants[i], "backup", timeout_ms)) return 0;
        }
        if (!guarded(transaction, transaction->previous_sha256)) return 0;
    }
    if (!same_bytes(transaction->candidate, transaction->candidate_sha256) || !phase(transaction, completed)) return 0;
    transaction->phase = next;
    return 1;
}

static int stream_bytes(int descriptor, void *raw, size_t length, int writing, long long deadline) {
    unsigned char *cursor = raw;
    while (length) {
        int left = remaining(deadline);
        if (!left) return 0;
        struct pollfd stream = {.fd = descriptor, .events = writing ? POLLOUT : POLLIN};
        int ready = poll(&stream, 1, left);
        if (ready < 0 && errno == EINTR) continue;
        if (ready <= 0) return 0;
        ssize_t count = writing ? write(descriptor, cursor, length) : read(descriptor, cursor, length);
        if (count < 0 && (errno == EINTR || errno == EAGAIN)) continue;
        if (count <= 0) return 0;
        cursor += count; length -= (size_t)count;
    }
    return 1;
}

static int response(int result, int phase) {
    char raw[32];
    int length = snprintf(raw, sizeof(raw), "%d %d\n", result, phase);
    long long now = milliseconds();
    return now >= 0 && length > 0 && (size_t)length < sizeof(raw) &&
        stream_bytes(STDOUT_FILENO, raw, (size_t)length, 1, now + 10000);
}

static int backup_liveness(void) {
    char message[] = "backing_up\n";
    long long now = milliseconds();
    return now >= 0 && stream_bytes(STDOUT_FILENO, message, sizeof(message)-1, 1, now+10000);
}

_Noreturn void branespace_package_transaction_command(int argc, char **argv) {
    int status = 75;
    if (argc != 8 || (strcmp(argv[1], "--branespace-package-transaction") &&
            strcmp(argv[1], "--branespace-package-repair") &&
            strcmp(argv[1], "--branespace-package-restore")) ||
        getuid() != 0 || geteuid() != 0 || getgid() != getegid() ||
        branespace_validate_package_guard_image() != 1 ||
        branespace_close_other_descriptors(NULL, 0) != 1) exit(status);
    char executable[PATH_MAX], canonical[PATH_MAX];
#if defined(__APPLE__)
    uint32_t capacity = sizeof(executable);
    if (_NSGetExecutablePath(executable, &capacity)) exit(status);
#else
    ssize_t length = readlink("/proc/self/exe", executable, sizeof(executable) - 1);
    if (length <= 0 || (size_t)length >= sizeof(executable) - 1) exit(status);
    executable[length] = '\0';
#endif
    if (!realpath(executable, canonical) || strcmp(executable, canonical)) exit(status);
    for (int i = 2; i <= 3; i++) {
        size_t size = strnlen(argv[i], PATH_MAX);
        if (!size || size >= PATH_MAX || (!strncmp(executable, argv[i], size) && executable[size] == '/')) exit(status);
    }
    signal(SIGPIPE, SIG_IGN);
    struct sigaction action = {.sa_handler = SIG_DFL};
    sigemptyset(&action.sa_mask);
    if (sigaction(SIGCHLD, &action, NULL)) exit(status);
    for (int i = 0; i < 2; i++) {
        int flags = fcntl(i, F_GETFL);
        if (flags < 0 || fcntl(i, F_SETFL, flags | O_NONBLOCK)) exit(status);
    }
    struct brane_package_update update = {argv[2], argv[3], argv[4], argv[5], argv[6], argv[7]};
    struct brane_package_transaction transaction;
    enum start_mode mode = !strcmp(argv[1], "--branespace-package-restore") ? RESTORE_FILES :
        !strcmp(argv[1], "--branespace-package-repair") ? REJOIN : FRESH;
    int started = transaction_start(&update, &transaction, 120000, mode, backup_liveness);
    if (!response(started, transaction.phase) || !started) goto done;
    transaction.backup_liveness = backup_liveness;
    while (1) {
        char command[16];
        size_t used = 0;
        long long now = milliseconds();
        if (now < 0) break;
        while (used < sizeof(command) - 1) {
            if (!stream_bytes(STDIN_FILENO, &command[used], 1, 0, now + 120000)) goto done;
            if (command[used] == '\n') break;
            if (command[used] < 'a' || command[used] > 'z') goto done;
            used++;
        }
        if (!used || used == sizeof(command) - 1) break;
        command[used] = '\0';
        if (!strcmp(command, "close")) {
            if (transaction.phase == BRANE_PACKAGE_COMPLETED || transaction.phase == BRANE_PACKAGE_CANCELLED) status = 0;
            break;
        }
        int result = branespace_package_transaction_step(&transaction, command, 120000);
        if (!response(result, transaction.phase)) break;
    }
done:
    branespace_package_transaction_close(&transaction);
    exit(status);
}
