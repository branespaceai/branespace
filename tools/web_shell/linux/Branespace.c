/* Native Linux entry custody, before any replaceable Python or desktop code.
 * This cooperative file lease is not release authentication or administrator
 * isolation. Package owners must retain exclusive custody during replacement. */
#define _GNU_SOURCE
#include "fingerprint.h"
#include "../native/application_lease.h"
#include "../native/update_holder.h"
#include "../package_linux/consumer_registry.h"
#include "../package_linux/owner_update.h"
#include "../package_linux/transaction.h"
#include "../package_retirement/recovery_files.h"
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <unistd.h>

static _Noreturn void fail(const char *message) {
    fprintf(stderr, "%s\n", message);
    exit(126);
}

int main(int argc, char **argv) {
    char executable[PATH_MAX], canonical[PATH_MAX], application[PATH_MAX];
    char python[PATH_MAX], script[PATH_MAX];
    if (getuid() != geteuid() || getgid() != getegid())
        fail("Branespace cannot start through a privileged launcher.");
    if (argc > 1 && !strcmp(argv[1], "--branespace-finish-package-removal"))
        return branespace_removal_recovery_command(argc, argv);
    if (argc > 1 && (!strcmp(argv[1], "--branespace-package-transaction") ||
            !strcmp(argv[1], "--branespace-package-repair") ||
            !strcmp(argv[1], "--branespace-package-restore")))
        branespace_package_transaction_command(argc, argv);
    if (argc > 1 && !strcmp(argv[1], "--branespace-application-guard"))
        branespace_linux_application_guard(argc, argv);
    if (argc > 1 && !strcmp(argv[1], "--branespace-update-hold"))
        branespace_linux_update_hold(argc, argv);
    ssize_t size = readlink("/proc/self/exe", executable, sizeof(executable) - 1);
    if (size <= 0 || (size_t)size >= sizeof(executable) - 1)
        fail("Branespace could not locate its native command launcher.");
    executable[size] = '\0';
    if (!realpath(executable, canonical) || strcmp(executable, canonical))
        fail("Branespace could not retain its current native application image.");
    strcpy(application, executable);
    char *name = strrchr(application, '/');
    int desktop = name && strcmp(name + 1, "branespace-desktop") == 0;
    if (!name || (!desktop && strcmp(name + 1, "branespace")))
        fail("Keep the branespace command inside its complete application; link to it instead of copying it.");
    *name = '\0';
    name = strrchr(application, '/');
    if (!name || strcmp(name, "/bin"))
        fail("Keep the branespace command inside its complete application; link to it instead of copying it.");
    *name = '\0';
    if (argc > 1 && !strcmp(argv[1], "--branespace-package-consumers")) {
        if (desktop) fail("Package registration requires the native command launcher.");
        branespace_linux_consumer_command(argc, argv, application, executable);
    }
    int lease = branespace_application_lease(executable, application, 1);
    if (lease < 0) fail(branespace_application_lease_error(lease));
    int length = snprintf(python, sizeof(python), "%s/runtime/bin/python3.14", application);
    if (length < 0 || (size_t)length >= sizeof(python) || access(python, X_OK))
        fail("Branespace's bundled Python runtime is missing. Restore or reinstall the complete application.");
    if (argc > 1 && !strcmp(argv[1], "--branespace-service-resume")) {
        if (desktop) fail("Service resume requires the native command launcher.");
        branespace_linux_service_resume(argc, argv, application, python, lease);
    }
    if (argc > 1 && !strcmp(argv[1], "--branespace-package-owner-retirement")) {
        if (desktop || argc != 2 || getuid() == 0 || !branespace_owner_update_peer())
            fail("Package retirement requires its native installation owner.");
        char *const retirement[] = {python, "-I", "-B", "-m",
            "branespace.app.runtime.custody.updates", "--package-owner-retirement", application, NULL};
        execv(python, retirement);
        fail("Branespace could not retire its package owner.");
    }
    int repair = argc > 1 && !strcmp(argv[1], "--branespace-package-owner-repair");
    if (repair || (argc > 1 && !strcmp(argv[1], "--branespace-package-owner-update"))) {
        if (desktop || argc != 2 || getuid() == 0 || !branespace_owner_update_peer())
            fail("Package update requires its native installation owner.");
        char *const update[] = {python, "-I", "-B", "-m",
            "branespace.app.runtime.custody.direct_update",
            repair ? "--package-owner-repair" : "--package-owner-update", application, NULL};
        execv(python, update);
        fail("Branespace could not coordinate its package owner.");
    }
    int preflight = argc > 1 && !strcmp(argv[1], "--branespace-package-owner-preflight");
    if (preflight || (argc > 1 && !strcmp(argv[1], "--branespace-package-owner-inspect"))) {
        if (desktop || argc != 2 || getuid() == 0)
            fail("Package owner inspection requires an ordinary account.");
        char *const inspection[] = {python, "-I", "-B", "-m",
            "branespace.app.runtime.custody.registrations",
            preflight ? "--package-owner-preflight" : "--package-owner-inspect", application, NULL};
        execv(python, inspection);
        fail("Branespace could not inspect its package owner.");
    }
    if (desktop) {
        struct stat value;
        length = snprintf(script, sizeof(script), "%s/desktop/desktop_ui.py", application);
        if (length < 0 || (size_t)length >= sizeof(script) || lstat(script, &value) ||
            !S_ISREG(value.st_mode) || access(script, R_OK))
            fail("Restore or reinstall the complete Branespace application.");
    }
    if (argc < 1 || (size_t)argc > SIZE_MAX / sizeof(char *) - 7)
        fail("Branespace could not retain its command arguments.");
    char **arguments = calloc((size_t)argc + 7, sizeof(char *));
    if (!arguments) fail("Branespace could not retain its command arguments.");
    arguments[0] = python;
    arguments[1] = "-I";
    arguments[2] = "-B";
    int offset;
    if (desktop) {
        arguments[3] = script;
        arguments[4] = "--resources";
        arguments[5] = application;
        offset = 6;
    } else {
        arguments[3] = "-m";
        arguments[4] = "branespace";
        offset = 5;
    }
    for (int index = 1; index < argc; index++) arguments[offset++] = argv[index];
    execv(python, arguments);
    fail("Branespace could not start its bundled Python runtime. Restore or reinstall the complete application.");
}
