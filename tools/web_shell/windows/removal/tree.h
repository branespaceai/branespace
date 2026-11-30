#ifndef BRANESPACE_WINDOWS_REMOVAL_TREE_H
#define BRANESPACE_WINDOWS_REMOVAL_TREE_H
#include "application_files.h"
/* Metadata-only preflight and exact-object postorder removal. The caller retains
 * native image custody, the protected startup hold and empty consumer inventory.
 * No content read, file-size ceiling, external path, private home or DB access. */
int bw_removal_tree(const wchar_t *application, const BY_HANDLE_FILE_INFORMATION *root,
    const struct bw_principals *principals, int remove_files);
#endif
