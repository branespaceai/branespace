#ifndef BRANESPACE_WINDOWS_CONSUMER_REGISTRY_H
#define BRANESPACE_WINDOWS_CONSUMER_REGISTRY_H
#include <windows.h>
#include <stddef.h>

/* Inert shared package inventory. These facts authorize no instance operation.
 * Native Windows account ownership proves SID; private homes stay with users. */
#define BW_CONSUMER_LIMIT 4096
#define BW_CONSUMER_RECORD_LIMIT 512
enum bw_consumer_result {
    BW_CONSUMERS_OK = 1, BW_CONSUMERS_ABSENT = 2,
    BW_CONSUMERS_UNAVAILABLE = -1, BW_CONSUMERS_BUSY = -2,
    BW_CONSUMERS_CHANGED = -3, BW_CONSUMERS_UPDATE_PENDING = -4,
    BW_CONSUMERS_UNSETTLED = -5
};
struct bw_consumer {
    char sid[184], registration[47], installation[37];
    char selection_sha256[65], definition_sha256[65], state[12];
};
typedef struct bw_consumer_snapshot BwConsumerSnapshot;
int bw_consumer_encode(const struct bw_consumer *record, char raw[BW_CONSUMER_RECORD_LIMIT]);
int bw_consumer_decode(const char *raw, size_t length, struct bw_consumer *record);
int bw_consumer_name(const struct bw_consumer *record, wchar_t name[256]);
int bw_consumer_observe(const wchar_t *application, const char *registration, struct bw_consumer *record);
int bw_consumer_change(const wchar_t *application,
    const struct bw_consumer *before, const struct bw_consumer *after);
/* Under an exact installer removal reservation, an ordinary account may only
 * retire an unchanged active record or remove that same retired record. The
 * bounded common prefix binds the operation, original inventory and application;
 * its digest must match the protected pending record. No hold is cleared and no
 * new registration or release selection can be published through this entry. */
#define BW_CONSUMER_RETIREMENT_SCHEMA "branespace.windows_package_retirement.v1\n"
#define BW_CONSUMER_RETIREMENT_LIMIT 8192U
int bw_consumer_retire_reserved(const wchar_t *application, const char *prefix, size_t length,
    const struct bw_consumer *before, const struct bw_consumer *after);

/* Explicit current-owner retry removes only a recognized unpublished prefix. */
int bw_consumer_discard_pending(const wchar_t *application, const struct bw_consumer *facts);
#ifdef BRANESPACE_WINDOWS_INSTALLER
#include "application_guard.h"
int bw_consumer_initialize(const wchar_t *application);
/* Create and freeze a fresh empty inventory under a live absent-application
 * reservation. Existing inventory is never adopted, even when empty. Failure
 * retains both the reservation and any created files; no implicit retry. */
int bw_consumers_initialize_guarded(BranespaceWindowsUpdateGuard *guard,
    BwConsumerSnapshot **snapshot);
/* Elevated installer freezes a bounded inventory. Hold it through native update
 * admission; a snapshot is not proof of settlement and never runs a command. */
int bw_consumers_freeze(const wchar_t *application, int resume, BwConsumerSnapshot **snapshot);
const struct bw_consumer *bw_consumers_records(const BwConsumerSnapshot *snapshot, size_t *count);
const char *bw_consumers_digest(const BwConsumerSnapshot *snapshot);
/* Borrowed canonical application from this exact held inventory. */
const wchar_t *bw_consumers_application(const BwConsumerSnapshot *snapshot);
int bw_consumers_current(const BwConsumerSnapshot *snapshot);
/* Release frozen public records after update file completion, or under the exact
 * removal reservation after all accounts prepare. Original facts stay inert for
 * participant bindings; a thawed snapshot is never current custody. */
int bw_consumers_thaw(BwConsumerSnapshot *snapshot);
int bw_consumers_thawed(const BwConsumerSnapshot *snapshot);
/* After confirmed removal, the original thawed inventory is inert. Release its
 * filesystem readers before deleting the separately verified empty registry. */
int bw_consumers_retire_snapshot(BwConsumerSnapshot *snapshot);
struct bw_consumer_identity {
    BY_HANDLE_FILE_INFORMATION directory, lock;
};
int bw_consumers_empty_identity(const BwConsumerSnapshot *snapshot, struct bw_consumer_identity *identity);
/* The application must already be absent under the live removal guard. Only
 * the original empty directory/lock may be removed. Partial absence is admitted
 * solely by the retained owners-settled identity supplied by the removal owner. */
int bw_consumers_remove_empty(BranespaceWindowsUpdateGuard *guard, const struct bw_consumer_identity *identity);
int bw_consumers_absent(const wchar_t *application);
#endif
void bw_consumers_release(BwConsumerSnapshot *snapshot);
#endif
