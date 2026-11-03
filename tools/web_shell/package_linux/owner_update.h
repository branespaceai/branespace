#ifndef BRANESPACE_PACKAGE_OWNER_UPDATE_H
#define BRANESPACE_PACKAGE_OWNER_UPDATE_H
#include "consumer_registry.h"
#include <limits.h>

/* One single-threaded native parent and its ordinary-account participant. No private path,
 * storage coordinate or arbitrary command crosses this interface. The caller
 * authenticates/stages the candidate and retains the frozen public inventory
 * until file completion; only the owning installer replaces shared files. */
struct brane_package_update {
    const char *application;
    const char *candidate;
    const char *owner; /* homebrew on macOS; apt or dnf on Linux */
    const char *update_id;
    const char *previous_sha256;
    const char *candidate_sha256;
};

enum brane_owner_phase {
    BRANE_OWNER_UNKNOWN = -1,
    BRANE_OWNER_INSPECTED = 1,
    BRANE_OWNER_PREPARED,
    BRANE_OWNER_STOPPED,
    BRANE_OWNER_SELECTED,
    BRANE_OWNER_COMPLETED,
    BRANE_OWNER_CANCELLED,
    BRANE_OWNER_BACKED_UP
};

struct brane_owner_update {
    pid_t parent, process;
    int socket, installed_lease, candidate_lease, phase, retirement;
    int (*backup_liveness)(void); /* Optional native-manager relay, no private data. */
    char candidate[PATH_MAX], candidate_sha256[65], digest[65];
};

/* Canonical public intent for both one-account and all-account coordination. */
int branespace_package_update_intent(const struct brane_package_update *update,
    const struct brane_consumer_snapshot *inventory, char intent[4096]);
int branespace_owner_update_start(const struct brane_package_update *update,
    const struct brane_consumer_snapshot *inventory, uid_t uid,
    struct brane_owner_update *session, int timeout_ms);
/* Rejoin reports the private stopped/backed-up stage, including equal-byte reinstall. */
int branespace_owner_update_resume(const struct brane_package_update *update,
    const struct brane_consumer_snapshot *inventory, uid_t uid, const int guard[4],
    struct brane_owner_update *session, int timeout_ms);
/* Removal uses the installed image, a distinct bounded request, and only the
 * current account's records. Prepare all owners while the inventory is frozen;
 * release that lease before retire so ordinary-user registration CAS can run. */
int branespace_owner_retirement_start(const char *application, const char *operation,
    const struct brane_consumer_snapshot *inventory, uid_t uid,
    struct brane_owner_update *session, int timeout_ms);
/* Dedicated stock-Homebrew handoff peer. Request is closed public data built by
 * its native owner, never a private path or an executable command. */
int branespace_homebrew_owner_start(const char *application, const char *sha256,
    const char *request, size_t length, uid_t uid, int detaching,
    struct brane_owner_update *session, int timeout_ms);
/* Closed update operations: prepare, stop, backup, publish, finish, cancel. Retirement
 * accepts prepare then retire. An uncertain reply
 * invalidates the session. No operation retries a mutation. Stop releases this
 * participant's installed-image lease only after actual private settlement. */
int branespace_owner_update_step(struct brane_owner_update *session,
    const char *operation, int timeout_ms);
/* Close only the owned updater, never Core or its native service holder. EOF
 * permits pre-stop cancellation; timeout preserves unknown private outcomes. */
void branespace_owner_update_close(struct brane_owner_update *session);
/* Multi-account cleanup disconnects all peers first, then shares one bounded
 * grace window. Zero still polls/reaps once and signals only its owned child. */
void branespace_owner_update_close_bounded(struct brane_owner_update *session, int grace_ms);
/* Called by the mapped candidate before loading Python. Both standard streams
 * must be the same local socket whose root peer is this process's parent. */
int branespace_owner_update_peer(void);
#endif
