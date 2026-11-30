#ifndef BRANESPACE_WINDOWS_REMOVAL_FILES_H
#define BRANESPACE_WINDOWS_REMOVAL_FILES_H
#include "owner_preparation.h"
/* Begin only from confirmed all-account retirement. Retain an exact native helper
 * and owners-settled record outside the application before any file deletion.
 * Failure keeps both recovery material and the startup hold. Explicit finish is
 * available only from that retained helper and derives its target from the record.
 * These operations never open an instance, database or private owner directory. */
int bw_removal_files_begin(BwRemovalGroup *group);
int bw_removal_files_finish(void);
#endif
