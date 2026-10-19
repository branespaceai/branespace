#ifndef BRANESPACE_LINUX_FINGERPRINT_H
#define BRANESPACE_LINUX_FINGERPRINT_H
#include <stddef.h>
#ifdef __cplusplus
extern "C" {
#endif
/* Matches desktop.bundles' canonical JSON-lines tree digest. This is byte
 * comparison only; the installer must authenticate the selected release. */
int branespace_linux_fingerprint(const char *root, char output[65]);
/* Validate UTF-8 and produce a canonical JSON string, including its quotes. */
int branespace_linux_json_quote(const char *text, char *output, size_t capacity, int ascii);
#ifdef __cplusplus
[[noreturn]] void branespace_linux_application_guard(int argc, char **argv);
}
#else
_Noreturn void branespace_linux_application_guard(int argc, char **argv);
#endif
#endif
