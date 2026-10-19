#ifndef BRANESPACE_UPDATE_HOLDER_H
#define BRANESPACE_UPDATE_HOLDER_H
/* Private native continuations of the existing OS-user service, not installers.
 * They never choose a release, acquire new instance authority or replay work. */
_Noreturn void branespace_linux_update_hold(int argc, char **argv);
_Noreturn void branespace_linux_service_resume(int argc, char **argv,
    const char *application, const char *python, int lease);
#endif
