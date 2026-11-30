#ifndef BRANESPACE_WINDOWS_CONSUMER_COMMAND_H
#define BRANESPACE_WINDOWS_CONSUMER_COMMAND_H
#include <wchar.h>
/* Called only by the fixed native entry while its application lease is held. */
int bw_consumer_command(const wchar_t *application, int argc, wchar_t **argv);
#endif
