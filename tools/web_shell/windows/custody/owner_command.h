#ifndef BRANESPACE_WINDOWS_OWNER_COMMAND_H
#define BRANESPACE_WINDOWS_OWNER_COMMAND_H
#include <windows.h>
#include "consumer_registry.h"

#define BW_OWNER_PREPARATION_SCHEMA "branespace.windows_package_preparation.v1\n"
#define BW_OWNER_PREPARATION_LIMIT 65536UL
/* Mutating preparation uses a non-terminating child and closed phase replies. */
int bw_owner_preparation_command(const wchar_t *application, int argc, wchar_t **argv);

#define BW_OWNER_PREFLIGHT_SCHEMA "branespace.package_owner_preflight.v1\n"
#define BW_OWNER_APPLICATION_LIMIT 4096U
#define BW_OWNER_INSPECTION_SCHEMA "branespace.package_owner_inspect.v1\n"
#define BW_OWNER_INSPECTION_RECORDS 1024U
#define BW_OWNER_INSPECTION_LIMIT (BW_OWNER_INSPECTION_RECORDS * BW_CONSUMER_RECORD_LIMIT + 8192UL)

/* Read-only private inventory or selected-storage preflight. Paths never select a command,
 * user home or interpreter; the native launcher supplies its own application. */
int bw_owner_inspection_command(const wchar_t *application, int argc, wchar_t **argv);
#endif
