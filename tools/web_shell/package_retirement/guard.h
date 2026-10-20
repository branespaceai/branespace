#ifndef BRANESPACE_PACKAGE_REMOVAL_GUARD_H
#define BRANESPACE_PACKAGE_REMOVAL_GUARD_H
#ifdef __cplusplus
extern "C" {
#endif

struct brane_package_removal;
enum brane_removal_result {
    BRANE_REMOVAL_READY = 1,
    BRANE_REMOVAL_BUSY = -2,
    BRANE_REMOVAL_UNSETTLED = -5
};
/* Terminal file-removal phase only. Root's native manager supplies fixed package
 * coordinates. An empty frozen consumer inventory and exclusive executable
 * leases are required; this does not settle or retire private registrations.
 * Retry accepts only the exact pending removal, never an update intent. */
int branespace_package_removal_begin(const char *application, const char *manager,
    const char *coordinates, const char *operation, struct brane_package_removal **result);
/* The owning manager must first prove this native transaction succeeded and
 * its package/database integration is absent. The guard independently requires
 * application absence and the unchanged empty inventory before completion. */
int branespace_package_removal_complete(struct brane_package_removal *removal);
/* Read-only observation while the native manager replaces/removes its files. */
int branespace_package_removal_current(struct brane_package_removal *removal);
/* Closing never releases a pending durable hold or claims removal succeeded. */
void branespace_package_removal_close(struct brane_package_removal *removal);

#ifdef __cplusplus
}
#endif
#endif
