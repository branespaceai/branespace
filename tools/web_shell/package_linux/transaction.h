#ifndef BRANESPACE_PACKAGE_TRANSACTION_H
#define BRANESPACE_PACKAGE_TRANSACTION_H
#include "owner_update.h"

enum brane_package_phase {
    BRANE_PACKAGE_UNKNOWN = -1,
    BRANE_PACKAGE_INSPECTED = 1,
    BRANE_PACKAGE_PREPARED,
    BRANE_PACKAGE_HELD,
    BRANE_PACKAGE_SELECTED,
    BRANE_PACKAGE_COMPLETED,
    BRANE_PACKAGE_CANCELLED,
    BRANE_PACKAGE_RESTORING
};

/* One single-threaded native process; do not copy or transfer this object.
 * The owning manager authenticates/stages the candidate and replaces files only
 * after HELD. This component opens public package facts, never private homes.
 * Interrupted journals/holds are retained; start never replays an old attempt. */
struct brane_package_transaction {
    pid_t process;
    int phase, journal, installed_lease, candidate_lease, guard[4], backup_pending;
    int (*backup_liveness)(void);
    struct brane_consumer_snapshot inventory;
    struct brane_owner_update *participants;
    size_t participants_count, intent_size;
    struct brane_package_update update;
    char application[PATH_MAX], candidate[PATH_MAX], update_id[37];
    char previous_sha256[65], candidate_sha256[65], intent[4096];
};

int branespace_package_transaction_start(const struct brane_package_update *update,
    struct brane_package_transaction *transaction, int timeout_ms);
/* Explicit recovery at the same update identity with verified old or new files.
 * Rejoins only the exact retained journal, original public inventory and candidate
 * under the existing pending hold. Old files require backup reconciliation first. */
int branespace_package_transaction_resume(const struct brane_package_update *update,
    struct brane_package_transaction *transaction, int timeout_ms);
/* Retain the exact existing hold while the manager restores interrupted files.
 * With intact old files, reconcile all private backups before returning custody.
 * A partial replacement requires an already-held backup boundary; its private
 * owners join on publish after the installed candidate verifies. */
int branespace_package_transaction_restore(const struct brane_package_update *update,
    struct brane_package_transaction *transaction, int timeout_ms);
/* Prepare all accounts before stop; capture required backups before HELD.
 * Backup liveness extends only its bounded idle wait. Publish only under a verified replacement
 * hold; finish publishes native completion, releases the public inventory, then
 * confirms all private completions. An accepted phase with uncertain completion
 * is never dispatched again. */
int branespace_package_transaction_step(struct brane_package_transaction *transaction,
    const char *operation, int timeout_ms);
void branespace_package_transaction_close(struct brane_package_transaction *transaction);
/* Fixed entry in a root-owned BranespacePackageGuard copy outside both trees.
 * Arguments carry public coordinates; bounded stdin commands retain one native
 * coordinator until completion. There is no detached service or package trust. */
_Noreturn void branespace_package_transaction_command(int argc, char **argv);
#endif
