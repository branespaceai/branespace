#ifndef BRANESPACE_WINDOWS_REMOVAL_RECOVERY_H
#define BRANESPACE_WINDOWS_REMOVAL_RECOVERY_H
#include "application_guard.h"
#include "application_files.h"
struct bw_removal_record {
    char schema[48];
    struct branespace_windows_removal_facts facts;
    BYTE helper_sha256[32];
};
typedef struct bw_removal_recovery BwRemovalRecovery;
BwRemovalRecovery *bw_removal_retain(const struct branespace_windows_removal_facts *facts);
BwRemovalRecovery *bw_removal_load(void);
const struct bw_removal_record *bw_removal_record(const BwRemovalRecovery *recovery);
int bw_removal_operation(const struct branespace_windows_removal_facts *facts, char id[37]);
void bw_removal_recovery_close(BwRemovalRecovery *recovery);
#endif
