#ifndef BRANESPACE_WINDOWS_OWNER_COMMAND_H
#define BRANESPACE_WINDOWS_OWNER_COMMAND_H
#include <windows.h>
/* Read-only private inventory inspection. Caller paths never select a command,
 * user home or interpreter; the native launcher supplies its own application. */
int bw_owner_inspection_command(const wchar_t *application, int argc, wchar_t **argv);
#endif
