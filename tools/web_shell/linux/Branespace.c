/* Native Linux entry custody, before any replaceable Python or desktop code.
 * This cooperative file lease is not release authentication or administrator
 * isolation. Package owners must retain exclusive custody during replacement. */
#define _GNU_SOURCE
#include "fingerprint.h"
#include "../../../shell/package_managers/dnf4/selection.h"
#include "sha256.h"
#include "../native/application_lease.h"
#include "../native/update_holder.h"
#include "../package_linux/consumer_registry.h"
#include "../package_linux/owner_update.h"
#include "../package_linux/transaction.h"
#include "../package_retirement/recovery_files.h"
#include <errno.h>
#include <fcntl.h>
#include <linux/capability.h>
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <unistd.h>
#include <sys/wait.h>
#include <time.h>
#ifdef __aarch64__
#include <asm/hwcap.h>
#include <sys/auxv.h>
/* The release compiler's older Linux UAPI headers predate SME. */
#ifndef HWCAP2_SME
#define HWCAP2_SME (1UL << 23)
#endif
#endif

static _Noreturn void fail(const char *message) {
    fprintf(stderr, "%s\n", message);
    exit(126);
}

static void drop_desktop_wake_inheritance(void) {
    uid_t uid, euid, suid;
    gid_t gid, egid, sgid;
    if (getresuid(&uid, &euid, &suid) || !uid || uid != euid || uid != suid ||
        getresgid(&gid, &egid, &sgid) || !gid || gid != egid || gid != sgid) return;

    struct __user_cap_header_struct header = {.version = _LINUX_CAPABILITY_VERSION_3, .pid = 0};
    struct __user_cap_data_struct caps[_LINUX_CAPABILITY_U32S_3] = {{0}};
    if (syscall(SYS_capget, &header, caps)) return;
    /* A desktop login can inherit CAP_WAKE_ALARM without holding any active
     * authority. Ambient capabilities are always a subset of permitted.
     * Leave every other capability profile to the normal authority checks. */
    if (caps[0].permitted || caps[1].permitted || caps[0].effective || caps[1].effective ||
        caps[0].inheritable || caps[1].inheritable != CAP_TO_MASK(CAP_WAKE_ALARM)) return;
    caps[CAP_TO_INDEX(CAP_WAKE_ALARM)].inheritable = 0;
    if (syscall(SYS_capset, &header, caps))
        fail("Branespace could not drop the inherited desktop wake capability.");
}

/* Fixed package-manager dispatch. The OS elevation broker owns authorization;
 * the installed hooks authenticate candidate bytes and coordinate private owners.
 * This native image keeps running across replacement without loading app Python. */
static void update_require(int condition, const char *message) {
    if (!condition) fail(message);
}

static int decimal(const char *text) {
    if (!*text || strlen(text) > 20 || (*text == '0' && text[1])) return 0;
    for (const char *at = text; *at; ++at) if (*at < '0' || *at > '9') return 0;
    return 1;
}

static int update_digest_text(const char *text) {
    if (strlen(text) != 64) return 0;
    for (const char *at = text; *at; ++at)
        if (!(*at >= '0' && *at <= '9') && !(*at >= 'a' && *at <= 'f')) return 0;
    return 1;
}

static void update_protected_path(const char *path, int directory) {
    char current[PATH_MAX], canonical[PATH_MAX];
    update_require(strlen(path) < sizeof(current) && realpath(path, canonical) &&
        !strcmp(path, canonical), "Branespace update requires its installed native application.");
    strcpy(current, path);
    for (;;) {
        struct stat value;
        update_require(!lstat(current, &value) && value.st_uid == 0 && !(value.st_mode & 0022) &&
            (directory ? S_ISDIR(value.st_mode) : S_ISREG(value.st_mode) && value.st_nlink == 1),
            "Branespace update requires administrator-owned application files.");
        if (!strcmp(current, "/")) break;
        char *slash = strrchr(current, '/');
        update_require(slash != NULL, "Branespace update path is invalid.");
        if (slash == current) slash[1] = '\0'; else *slash = '\0';
        directory = 1;
    }
}

static void update_record_digest(const char *application, const char *name, char digest[65], char *captured) {
    char path[PATH_MAX];
    int length = snprintf(path, sizeof(path), "%s/%s", application, name);
    update_require(length > 0 && (size_t)length < sizeof(path), "Branespace update path is invalid.");
    update_protected_path(path, 0);
    int input = open(path, O_RDONLY | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK);
    struct stat before, after;
    update_require(input >= 0 && !fstat(input, &before) && S_ISREG(before.st_mode) &&
        before.st_uid == 0 && !(before.st_mode & 0022) && before.st_nlink == 1 &&
        before.st_size > 0 && before.st_size <= 65536, "Branespace update metadata is unavailable.");
    brane_sha256 hash;
    brane_sha256_init(&hash);
    char buffer[8192];
    off_t remaining = before.st_size;
    while (remaining > 0) {
        size_t take = remaining < (off_t)sizeof(buffer) ? (size_t)remaining : sizeof(buffer);
        ssize_t count = read(input, buffer, take);
        if (count < 0 && errno == EINTR) continue;
        update_require(count > 0, "Branespace update metadata is incomplete.");
        brane_sha256_update(&hash, (unsigned char *)buffer, (size_t)count);
        if (captured) memcpy(captured + before.st_size - remaining, buffer, (size_t)count);
        remaining -= count;
    }
    update_require(read(input, buffer, 1) == 0 && !fstat(input, &after) &&
        before.st_dev == after.st_dev && before.st_ino == after.st_ino &&
        before.st_mode == after.st_mode && before.st_uid == after.st_uid &&
        before.st_nlink == after.st_nlink && before.st_size == after.st_size &&
        before.st_mtim.tv_sec == after.st_mtim.tv_sec && before.st_mtim.tv_nsec == after.st_mtim.tv_nsec &&
        before.st_ctim.tv_sec == after.st_ctim.tv_sec && before.st_ctim.tv_nsec == after.st_ctim.tv_nsec,
        "Branespace update metadata changed.");
    close(input);
    if (captured) {
        captured[before.st_size] = 0;
        update_require(strlen(captured) == (size_t)before.st_size, "Branespace distribution metadata is invalid.");
    }
    brane_sha256_hex(&hash, digest);
}

/* A reused PID is already a different desktop. Never signal or stop a process. */
static int update_desktop_present(const char *pid, const char *birth) {
    char path[64], raw[4096];
    int length = snprintf(path, sizeof(path), "/proc/%s/stat", pid);
    update_require(length > 0 && (size_t)length < sizeof(path), "Desktop identity is invalid.");
    int input = open(path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
    if (input < 0 && errno == ENOENT) return 0;
    update_require(input >= 0, "Branespace could not observe desktop shutdown.");
    ssize_t size = read(input, raw, sizeof(raw) - 1);
    close(input);
    update_require(size > 0 && (size_t)size < sizeof(raw) - 1, "Desktop identity is unavailable.");
    raw[size] = '\0';
    char *after_name = strrchr(raw, ')'), *saved = NULL;
    update_require(after_name && after_name[1] == ' ', "Desktop identity is invalid.");
    char *token = strtok_r(after_name + 2, " ", &saved);
    int zombie = token && !strcmp(token, "Z");
    for (int field = 3; field < 22 && token; ++field) token = strtok_r(NULL, " ", &saved);
    update_require(token && decimal(token), "Desktop identity is invalid.");
    return !zombie && !strcmp(token, birth);
}

static int update_manager(char *const arguments[], char *const environment[]) {
    fflush(NULL);
    pid_t child = fork();
    update_require(child >= 0, "Branespace could not start its package manager.");
    if (!child) {
        execve(arguments[0], arguments, environment);
        _exit(127);
    }
    int status;
    pid_t result;
    do { result = waitpid(child, &status, 0); } while (result < 0 && errno == EINTR);
    update_require(result == child, "Package-manager completion is unconfirmed; inspect its result before retrying.");
    if (!WIFEXITED(status) || WEXITSTATUS(status)) {
        fputs("Branespace update did not complete. Inspect the package-manager result above before starting another attempt.\n", stderr);
        return 75;
    }
    return 0;
}

static int reviewed_package_update(int argc, char **argv, const char *application,
    const char *executable, int desktop) {
    update_require(getuid() == 0 && !desktop && argc == 10 &&
        (!strcmp(application, "/opt/branespace") || !strcmp(application, "/opt/branespace-rd")),
        "Branespace update requires the OS administrator prompt and installed native command.");
    const char *owner = argv[2], *version = argv[3], *package_hash = argv[4];
    const char *compatibility_hash = argv[5], *configuration_hash = argv[6];
    const char *pid = argv[7], *birth = argv[8], *schema = argv[9];
    update_require((!strcmp(owner, "apt") || !strcmp(owner, "dnf")) && !strcmp(schema, "v1") &&
        update_digest_text(package_hash) && update_digest_text(compatibility_hash) &&
        update_digest_text(configuration_hash) && decimal(pid) && strcmp(pid, "0") &&
        strlen(pid) <= 10 && decimal(birth) && strcmp(birth, "0") &&
        strlen(version) > 0 && strlen(version) <= 128 && version[0] >= '0' && version[0] <= '9',
        "Branespace update selection is invalid; check for updates again.");
    for (const char *at = version; *at; ++at)
        update_require((*at >= '0' && *at <= '9') || (*at >= 'a' && *at <= 'z') ||
            (*at >= 'A' && *at <= 'Z') || strchr(".+_~-", *at), "Native package version is invalid.");
    update_protected_path(executable, 0);
    const char *name = strrchr(application, '/') + 1;
    char digest[65], selection[512], package[160], hold[PATH_MAX];
    update_record_digest(application, "distribution.json", digest, NULL);
    update_require(!strcmp(digest, configuration_hash), "Branespace configuration changed; check for updates again.");
    int length = snprintf(hold, sizeof(hold), "/opt/.%s.branespace-update-pending", name);
    update_require(length > 0 && (size_t)length < sizeof(hold), "Branespace update path is invalid.");
    struct stat pending;
    update_require(lstat(hold, &pending) && errno == ENOENT,
        "Branespace has an interrupted update. Inspect its recovery state before another update.");
    puts("Branespace update: waiting for the desktop window to close.");
    fflush(stdout);
    struct timespec delay = {0, 100000000};
    int wait;
    for (wait = 0; wait < 300 && update_desktop_present(pid, birth); ++wait) nanosleep(&delay, NULL);
    update_require(wait < 300, "Close the Branespace desktop window, then check for updates again.");
    char distribution[65537];
    update_record_digest(application, "distribution.json", digest, distribution);
    update_require(!strcmp(digest, configuration_hash), "Branespace configuration changed; check for updates again.");
    length = snprintf(selection, sizeof(selection),
        "BRANESPACE_REVIEWED_UPDATE=v1\n%s\n%s\n%s\n%s\n%s\n%s", owner, name, version,
        package_hash, compatibility_hash, configuration_hash);
    update_require(length > 0 && (size_t)length < sizeof(selection), "Branespace update selection is invalid.");
    length = snprintf(package, sizeof(package), "%s%s%s", name, !strcmp(owner, "apt") ? "=" : "-", version);
    update_require(length > 0 && (size_t)length < sizeof(package), "Native package selection is invalid.");
    char *environment[] = {"PATH=/usr/sbin:/usr/bin:/sbin:/bin",
        "LANG=C.UTF-8", "LC_ALL=C.UTF-8", "TERM=xterm", "DEBIAN_FRONTEND=noninteractive", selection, NULL};
    puts("Branespace update: refreshing authenticated package metadata.");
    if (!strcmp(owner, "apt")) {
        char *refresh[] = {"/usr/bin/apt-get", "-o", "APT::Update::Error-Mode=any", "update", NULL};
        if (update_manager(refresh, environment)) return 75;
        char *install[] = {"/usr/bin/apt-get", "--yes", "--only-upgrade", "--no-remove", "install", package, NULL};
        if (update_manager(install, environment)) return 75;
    } else {
        int dnf4 = brane_distribution_dnf4(distribution, NULL, NULL);
        update_require(dnf4 >= 0, "Unsupported Branespace package distribution. Inspect the installed selection.");
        if (dnf4) {
            update_protected_path("/usr/bin/dnf-3", 0);
            update_protected_path("/usr/libexec/branespace-dnf4-transaction.so", 0);
            update_protected_path("/usr/lib/python3.12/site-packages/dnf-plugins/branespace_transaction.py", 0);
            char *install[] = {"/usr/bin/dnf-3", "--refresh", "--assumeyes", "--setopt=*.skip_if_unavailable=False",
                "--setopt=plugins=1", "--enableplugin=branespace_transaction", "upgrade", package, NULL};
            if (update_manager(install, environment)) return 75;
        } else {
            char *install[] = {"/usr/bin/dnf5", "--refresh", "--assumeyes", "--setopt=*.skip_if_unavailable=False",
                "upgrade", "--no-allow-downgrade", package, NULL};
            if (update_manager(install, environment)) return 75;
        }
    }
    update_record_digest(application, "release/shell-compatibility.json", digest, NULL);
    update_require(!strcmp(digest, compatibility_hash) && lstat(hold, &pending) && errno == ENOENT,
        "Branespace update completion is unconfirmed. Inspect its recovery state before another attempt.");
    puts("The selected Branespace release is installed. Open Branespace to see workspace status.\nYou may close this window.");
    return 0;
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
        branespace_consumer_command(argc, argv, application, executable);
    }
    if (argc > 1 && !strcmp(argv[1], "--branespace-reviewed-update"))
        return reviewed_package_update(argc, argv, application, executable, desktop);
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
    drop_desktop_wake_inheritance();
#ifdef __aarch64__
    /* NumPy 2.5.2's bundled OpenBLAS can choose ARMV9SME here, but its dot
     * kernel uses non-streaming SVE. Both installed entry points recheck the
     * kernel capabilities before any Python extension can load the library. */
    if ((getauxval(AT_HWCAP2) & HWCAP2_SME) && !(getauxval(AT_HWCAP) & HWCAP_SVE) &&
            setenv("OPENBLAS_CORETYPE", "ARMV8", 1) != 0)
        fail("Branespace could not select a compatible numerical runtime.");
#endif
    execv(python, arguments);
    fail("Branespace could not start its bundled Python runtime. Restore or reinstall the complete application.");
}
