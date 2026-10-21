#ifndef BRANESPACE_MACOS_PACKAGE_REPLACEMENT_H
#define BRANESPACE_MACOS_PACKAGE_REPLACEMENT_H
#ifdef __cplusplus
extern "C" {
#endif
/* Internal root Homebrew-owner entries. Staging verifies an already captured
 * application against owner-selected pins; install/update/repair consume that
 * retained candidate. Archive acquisition and elevation remain the installer's
 * work. Image capture authenticates one local DMG; image preparation rechecks it,
 * mounts it read-only, stages the verified app, and confirms detachment.
 * First installation creates no instance or private storage. */
int branespace_macos_package_update_command(int argc, char **argv);
/* Ordinary-user update acquisition. Eleven bounded arguments: source image,
 * new private workspace, team, version, build, architecture, minimum OS,
 * maximum OS, compatibility hash, image hash and image size. Copies/verifies
 * inert bytes and detaches the image; never executes or installs an app. */
int branespace_macos_acquire_update_image(int argc, const char *const *argv);
#ifdef __cplusplus
}
#endif
#endif
