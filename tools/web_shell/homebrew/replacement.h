#ifndef BRANESPACE_MACOS_PACKAGE_REPLACEMENT_H
#define BRANESPACE_MACOS_PACKAGE_REPLACEMENT_H
#ifdef __cplusplus
extern "C" {
#endif
/* Internal root Homebrew-owner entry. The installer must authenticate and stage
 * the exact candidate first; no download or elevation is performed here. */
int branespace_macos_package_update_command(int argc, char **argv);
#ifdef __cplusplus
}
#endif
#endif
