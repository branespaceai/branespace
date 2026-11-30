#ifndef BRANESPACE_REMOVAL_RECOVERY_DATABASE_H
#define BRANESPACE_REMOVAL_RECOVERY_DATABASE_H
#include <limits.h>
#include <sys/stat.h>
struct brane_removal_database {
    int locks[2], database;
    char lock_paths[2][PATH_MAX], database_path[PATH_MAX], rpm_path[PATH_MAX];
    struct stat facts;
};
/* Retain the native manager's transaction locks through removal completion. */
int branespace_removal_database_open(const char *manager, struct brane_removal_database *database);
int branespace_removal_database_current(struct brane_removal_database *database);
int branespace_removal_database_absent(struct brane_removal_database *database,
    const char *manager, const char *name, const char *coordinates);
void branespace_removal_database_close(struct brane_removal_database *database);
#endif
