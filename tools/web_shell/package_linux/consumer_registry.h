#ifndef BRANESPACE_LINUX_CONSUMER_REGISTRY_H
#define BRANESPACE_LINUX_CONSUMER_REGISTRY_H
#include <stddef.h>
#include <sys/types.h>

/* Content-free package custody, not instance or storage authority. The native
 * installation owner supplies the fixed package application path. No operation
 * opens a home, interprets a command or proves that private startup state settled.
 * Same-user registration workflows must prove that before changing these facts. */
#define BRANE_CONSUMER_LIMIT 4096
#define BRANE_CONSUMER_RECORD_LIMIT 512
enum brane_consumer_result {
    BRANE_CONSUMERS_OK = 1,
    BRANE_CONSUMERS_ABSENT = 2,
    BRANE_CONSUMERS_UNAVAILABLE = -1,
    BRANE_CONSUMERS_BUSY = -2,
    BRANE_CONSUMERS_CHANGED = -3,
    BRANE_CONSUMERS_UPDATE_PENDING = -4,
    BRANE_CONSUMERS_UNSETTLED = -5
};

struct brane_package_consumer {
    uid_t uid;
    char registration[47]; /* ai.branespace.desktop. + 24 lowercase hex */
    char installation[37];
    char selection_sha256[65];
    char definition_sha256[65];
    char state[12]; /* preparing, active, retiring */
};

struct brane_consumer_snapshot {
    int parent;
    int directory;
    char directory_name[256];
    struct brane_package_consumer *records;
    size_t count;
    char sha256[65];
};

/* Root creates a dedicated sticky registry next to the package. Ordinary users
 * need no elevation to manage their own private records. Native file ownership
 * proves UID; other-user files cannot be replaced or retired by a caller. */
int branespace_consumer_registry_initialize(const char *application);
/* Bounded inert wire codec for the native same-user client. */
int branespace_consumer_record_encode(const struct brane_package_consumer *record,
    char raw[BRANE_CONSUMER_RECORD_LIMIT]);
int branespace_consumer_record_decode(char *raw, size_t size, struct brane_package_consumer *record);
int branespace_consumer_registry_observe(const char *application, const char *registration,
    struct brane_package_consumer *record);
/* Exact compare-and-set; NULL before creates preparing, NULL after removes
 * retiring. Interrupted writes remain visible and block package coordination.
 * This never repairs, retries, or removes an unrecognized/unfinished record. */
int branespace_consumer_registry_change(const char *application,
    const struct brane_package_consumer *before, const struct brane_package_consumer *after);
/* Explicit same-user retry may discard only an unpublished prefix for these
 * exact coordinates. Facts use state=preparing; the committed phase determines
 * allowed prefixes. Never publishes a candidate or alters a committed record. */
int branespace_consumer_registry_discard_pending(const char *application,
    const struct brane_package_consumer *facts);
/* Root-only stable inventory. Keep its exclusive directory lease through
 * publishing the native pending guard; no package replacement is authorized by
 * an inventory alone. Pending updates, partial records and non-active consumers
 * postpone. The application guard separately excludes live entrypoints. */
int branespace_consumer_registry_freeze(const char *application,
    struct brane_consumer_snapshot *snapshot);
/* Root repair freezes the still-original inventory while a pending marker
 * exists. The caller must then verify the retained request and acquire that
 * exact native guard before contacting private participants. */
int branespace_consumer_registry_resume(const char *application,
    struct brane_consumer_snapshot *snapshot);
int branespace_consumer_registry_current(const struct brane_consumer_snapshot *snapshot);
void branespace_consumer_registry_release(struct brane_consumer_snapshot *snapshot);
/* Root observes whether one registered UID matches its exact private inventory.
 * The bounded child runs under that account; success does not mean update-ready. */
int branespace_consumer_owner_inspect(const char *application, const char *executable,
    const char *uid_text);
/* Inspect the candidate's release and selected-storage compatibility after
 * dropping to the registered UID. Both application leases remain held. This
 * observation never prepares, stops, replaces, or authorizes an update. */
int branespace_consumer_owner_preflight(const char *application, const char *executable,
    const char *uid_text, const char *candidate);
/* Fixed native participant entry after complete UID/group/capability drop. */
_Noreturn void branespace_package_owner_exec(const char *executable, const char *operation,
    uid_t uid, int input, int output, pid_t parent);
_Noreturn void branespace_linux_consumer_command(int argc, char **argv,
    const char *application, const char *executable);
#endif
