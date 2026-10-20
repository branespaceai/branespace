#ifndef BRANESPACE_REMOVAL_RECOVERY_FILES_H
#define BRANESPACE_REMOVAL_RECOVERY_FILES_H
#include <stddef.h>
#include <sys/stat.h>
#ifdef __cplusplus
extern "C" {
#endif
/* Fixed native package custody only; never instance data or executable input. */
int branespace_removal_retain(const char *application);
int branespace_removal_record(const char *application, const char *intent, size_t size, int resume);
int branespace_removal_directory(const char *application, char path[256]);
int branespace_removal_root_path(const char *path);
int branespace_removal_file(const char *path, mode_t mode);
int branespace_removal_read(const char *path, mode_t mode, char *bytes, size_t capacity);
int branespace_removal_same(const struct stat *before, const struct stat *after);
int branespace_removal_recovery_command(int argc, char **argv);
#ifdef __cplusplus
}
#endif
#endif
