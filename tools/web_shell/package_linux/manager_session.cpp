// Native manager holds one root coordinator across its file transaction.
#include "manager_session.hpp"
#include "../linux/fingerprint.h"
#include <cerrno>
#include <csignal>
#include <fcntl.h>
#include <grp.h>
#include <poll.h>
#if defined(__APPLE__)
#include <pthread.h>
#endif
#include <stdexcept>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
#include <vector>

namespace branespace::package_linux {
namespace {
namespace fs = std::filesystem;

void require(bool condition, const char *message) {
    if (!condition) throw std::runtime_error(message);
}

bool native_owner(const std::string &owner) {
    if (getuid() || geteuid() || getgid() != getegid()) return false;
#if defined(__APPLE__)
    return owner == "homebrew" && !pthread_is_threaded_np();
#else
    return owner == "apt" || owner == "dnf";
#endif
}

int coordinator_channel(int pair[2]) {
#if defined(__APPLE__)
    // The caller has already required a single-threaded native installer.
    if (socketpair(AF_UNIX, SOCK_STREAM, 0, pair)) return -1;
    int enabled = 1;
    for (int i = 0; i < 2; i++) {
        if (fcntl(pair[i], F_SETFD, FD_CLOEXEC) ||
            setsockopt(pair[i], SOL_SOCKET, SO_NOSIGPIPE, &enabled, sizeof(enabled))) {
            ::close(pair[0]); ::close(pair[1]); pair[0] = pair[1] = -1;
            return -1;
        }
    }
    return 0;
#else
    return socketpair(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0, pair);
#endif
}

long long milliseconds() {
    timespec value{};
    return clock_gettime(CLOCK_MONOTONIC, &value) ? -1 :
        static_cast<long long>(value.tv_sec) * 1000 + value.tv_nsec / 1000000;
}

void sync_path(const fs::path &path, bool directory) {
    int fd = open(path.c_str(), O_RDONLY | O_NOFOLLOW | O_CLOEXEC | (directory ? O_DIRECTORY : 0));
    if (fd < 0) throw std::runtime_error("Branespace update workspace is unavailable");
    int result = fsync(fd);
#if defined(__APPLE__)
    if (!result) result = fcntl(fd, F_FULLFSYNC);
#endif
    ::close(fd);
    require(!result, "Branespace update workspace could not be retained");
}

void protected_path(const fs::path &path) {
    require(path.is_absolute() && fs::canonical(path) == path,
        "Branespace update requires canonical application paths");
    for (auto current = path;; current = current.parent_path()) {
        struct stat value{};
        require(!lstat(current.c_str(), &value) && S_ISDIR(value.st_mode) && value.st_uid == 0,
            "Branespace update paths are not protected by the installation owner");
        bool protected_mode = !(value.st_mode & 0022) || (value.st_mode & S_ISVTX);
#if defined(__APPLE__)
        // Only the standard root:admin Applications ancestor shares this access.
        // Candidate files and private control directories retain their own checks.
        const auto administrators = getgrnam("admin");
        if (current == "/Applications" && !(value.st_mode & S_IWOTH) && administrators &&
            value.st_gid == administrators->gr_gid) protected_mode = true;
#endif
        require(protected_mode, "Branespace update paths are not protected by the installation owner");
        if (current == current.root_path()) break;
    }
}

std::string fingerprint(const fs::path &path) {
    char digest[65];
    require(branespace_linux_fingerprint(path.c_str(), digest),
        "Branespace application failed native integrity inspection");
    return digest;
}

std::optional<std::string> pending_bytes(const fs::path &application) {
    const auto path = application.parent_path() / ("." + application.filename().string() + ".branespace-update-pending");
    int fd = open(path.c_str(), O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC);
    if (fd < 0 && errno == ENOENT) return {};
    struct Close { int fd; ~Close() { if (fd >= 0) ::close(fd); } } close{fd};
    struct stat before{}, after{};
    require(fd >= 0 && !fstat(fd, &before) && S_ISREG(before.st_mode) && before.st_uid == 0 &&
        before.st_nlink == 1 && (before.st_mode & 07777) == 0600 && before.st_size > 0 && before.st_size <= 4096,
        "Branespace pending package update is not a protected bounded record");
    std::string raw(static_cast<std::size_t>(before.st_size), '\0');
    std::size_t used = 0;
    while (used < raw.size()) {
        ssize_t count = read(fd, raw.data() + used, raw.size() - used);
        if (count < 0 && errno == EINTR) continue;
        require(count > 0, "Branespace pending update changed during observation");
        used += static_cast<std::size_t>(count);
    }
    char extra;
    require(read(fd, &extra, 1) == 0 && !fstat(fd, &after) && before.st_dev == after.st_dev &&
        before.st_ino == after.st_ino && before.st_size == after.st_size && before.st_mode == after.st_mode &&
        before.st_uid == after.st_uid && before.st_nlink == after.st_nlink &&
#if defined(__APPLE__)
        before.st_mtimespec.tv_sec == after.st_mtimespec.tv_sec && before.st_mtimespec.tv_nsec == after.st_mtimespec.tv_nsec &&
        before.st_ctimespec.tv_sec == after.st_ctimespec.tv_sec && before.st_ctimespec.tv_nsec == after.st_ctimespec.tv_nsec,
#else
        before.st_mtim.tv_sec == after.st_mtim.tv_sec && before.st_mtim.tv_nsec == after.st_mtim.tv_nsec &&
        before.st_ctim.tv_sec == after.st_ctim.tv_sec && before.st_ctim.tv_nsec == after.st_ctim.tv_nsec,
#endif
        "Branespace pending update changed during observation");
    return raw;
}
}

std::optional<PendingPackageUpdate> ManagerSession::pending(
    const fs::path &application, const fs::path &candidates, const std::string &owner) {
    require(native_owner(owner),
        "Branespace pending update requires its native installation owner");
    protected_path(application.parent_path());
    auto raw = pending_bytes(application);
    if (!raw) return {};
    protected_path(candidates);
    std::size_t offset = 0;
    auto literal = [&](const std::string &expected) {
        require(raw->compare(offset, expected.size(), expected) == 0, "Branespace pending update differs from this installation");
        offset += expected.size();
    };
    auto hex = [&]() {
        auto value = raw->substr(offset, 64);
        require(value.size() == 64 && value.find_first_not_of("0123456789abcdef") == std::string::npos,
            "Branespace pending package digest is invalid");
        offset += value.size();
        return value;
    };
    char quoted[8192];
    require(branespace_linux_json_quote(application.c_str(), quoted, sizeof(quoted), 0),
        "Branespace installation path is invalid");
    literal(std::string("{\"application\":") + quoted + ",\"candidate_sha256\":\"");
    PendingPackageUpdate value;
    value.candidate_sha256 = hex();
    literal("\",\"owner\":\"" + owner + "\",\"previous_sha256\":\"");
    value.previous_sha256 = hex();
    literal("\",\"registrations_sha256\":\""); hex();
    literal("\",\"schema\":\"branespace.application_update_intent.v1\",\"update_id\":\"");
    value.update_id = raw->substr(offset, 36);
    require(value.update_id.size() == 36, "Branespace pending package identity is invalid");
    for (std::size_t i = 0; i < 36; i++) {
        const auto byte = value.update_id[i];
        require(i == 8 || i == 13 || i == 18 || i == 23 ? byte == '-' :
            (byte >= '0' && byte <= '9') || (byte >= 'a' && byte <= 'f'),
            "Branespace pending package identity is invalid");
    }
    offset += 36; literal("\"}");
    require(offset == raw->size(),
        "Branespace pending package update is invalid");
    value.candidate = candidates / value.update_id / "application";
    protected_path(value.candidate);
    require(fingerprint(value.candidate) == value.candidate_sha256, "Branespace retained candidate changed");
    return value;
}

std::unique_ptr<ManagerSession> ManagerSession::prepare(
    const fs::path &application, const fs::path &candidate, const std::string &owner,
    const std::string &update_id, const std::string &candidate_sha256) {
    auto result = std::unique_ptr<ManagerSession>(new ManagerSession);
    result->begin(application, candidate, owner, update_id, candidate_sha256);
    return result;
}

std::unique_ptr<ManagerSession> ManagerSession::restore(
    const fs::path &application, const PendingPackageUpdate &pending, const std::string &owner) {
    auto result = std::unique_ptr<ManagerSession>(new ManagerSession);
    result->begin(application, pending.candidate, owner, pending.update_id, pending.candidate_sha256, &pending);
    return result;
}

ManagerSession::~ManagerSession() { close(); }

void ManagerSession::bytes(char *data, std::size_t size, bool writing, long long deadline) {
    while (size) {
        const auto now = milliseconds();
        require(now >= 0 && now < deadline, "Branespace update coordinator timed out; retained state needs inspection");
        pollfd stream{channel, static_cast<short>(writing ? POLLOUT : POLLIN), 0};
        int ready = poll(&stream, 1, static_cast<int>(deadline - now));
        if (ready < 0 && errno == EINTR) continue;
        require(ready > 0, "Branespace update coordinator stream is unavailable");
        ssize_t count = writing ? send(channel, data, size, MSG_NOSIGNAL) : recv(channel, data, size, 0);
        if (count < 0 && (errno == EINTR || errno == EAGAIN)) continue;
        require(count > 0, "Branespace update coordinator disconnected; retained state needs inspection");
        data += count; size -= static_cast<std::size_t>(count);
    }
}

void ManagerSession::reply(const char *expected, bool backup) {
    auto now = milliseconds();
    require(now >= 0, "Branespace update clock is unavailable");
    std::string line;
    while (line.size() < 32) {
        char value;
        bytes(&value, 1, false, now + 130000);
        if (value == '\n') {
            if (backup && line == "backing_up") {
                now = milliseconds();
                require(now >= 0, "Branespace update clock is unavailable");
                line.clear();
                continue;
            }
            require(line == expected,
                "Branespace could not complete this update phase; inspect the retained update state");
            return;
        }
        line += value;
    }
    throw std::runtime_error("Branespace update coordinator returned an invalid response");
}

void ManagerSession::step(const char *operation, const char *expected) {
    std::string command = std::string(operation) + '\n';
    const auto now = milliseconds();
    require(now >= 0, "Branespace update clock is unavailable");
    bytes(command.data(), command.size(), true, now + 10000);
    reply(expected, std::string(operation) == "stop");
}

void ManagerSession::begin(
    const fs::path &application, const fs::path &candidate, const std::string &owner,
    const std::string &update_id, const std::string &candidate_sha256, const PendingPackageUpdate *pending) {
    require(native_owner(owner),
        "Branespace package update requires its native installation owner");
    parent = getpid();
    protected_path(application.parent_path());
    if (!pending || fs::exists(fs::symlink_status(application))) protected_path(application);
    protected_path(candidate);
    protected_path(candidate.parent_path());
    require(application != candidate && !application.string().starts_with(candidate.string() + '/') &&
        !candidate.string().starts_with(application.string() + '/'), "Branespace update requires a separate candidate");
    require(fingerprint(candidate) == candidate_sha256, "Branespace staged application changed");
    const auto previous = pending ? pending->previous_sha256 : fingerprint(application);
    const auto control = candidate.parent_path() / "control";
    if (!pending)
        require(!mkdir(control.c_str(), 0700) && !chmod(control.c_str(), 0700),
            "Branespace update control directory is not new");
    protected_path(control);
    struct stat retained{};
    require(!lstat(control.c_str(), &retained) && (retained.st_mode & 07777) == 0700,
        "Branespace retained update control directory is not private");
    const auto helper = control / "BranespacePackageGuard";
    struct stat native{};
    if (!pending) {
        const auto source = application /
#if defined(__APPLE__)
            "Contents/MacOS/BranespaceCLI";
#else
            "bin/branespace";
#endif
        require(!lstat(source.c_str(), &native) && S_ISREG(native.st_mode) && native.st_uid == 0 &&
            native.st_nlink == 1 && (native.st_mode & 07777) == 0755,
            "Branespace installed native helper is invalid");
        require(fs::copy_file(source, helper, fs::copy_options::none) && !chmod(helper.c_str(), 0500),
            "Branespace native helper could not be retained");
    }
    require(!lstat(helper.c_str(), &native) && S_ISREG(native.st_mode) && native.st_uid == 0 &&
        native.st_nlink == 1 && (native.st_mode & 07777) == 0500,
        "Branespace retained native helper is invalid");
    sync_path(helper, false); sync_path(control, true); sync_path(candidate.parent_path(), true);
    require((pending || fingerprint(application) == previous) && fingerprint(candidate) == candidate_sha256,
        "Branespace application changed while retaining its update helper");
    struct sigaction disposition{};
    require(!sigaction(SIGCHLD, nullptr, &disposition) && disposition.sa_handler == SIG_DFL &&
        !(disposition.sa_flags & SA_NOCLDWAIT), "Branespace update cannot retain its native child");
    std::vector<std::string> arguments{helper.string(), pending ? "--branespace-package-restore" : "--branespace-package-transaction",
        application.string(), candidate.string(), owner, update_id, previous, candidate_sha256};
    std::vector<char *> argv;
    for (auto &argument : arguments) argv.push_back(argument.data());
    argv.push_back(nullptr);
#if defined(__APPLE__)
    // Path/account lookup and helper preparation precede this final fork check.
    // A library-created macOS thread must not weaken the native caller boundary.
    require(native_owner(owner), "Branespace update lost its native installer authority");
#endif
    int pair[2]{-1, -1};
    require(!coordinator_channel(pair), "Branespace update channel is unavailable");
    if (pair[0] < 3 || pair[1] < 3) {
        ::close(pair[0]); ::close(pair[1]);
        throw std::runtime_error("Branespace update requires normal standard streams");
    }
    process = fork();
    if (process == 0) {
        int errors = open("/dev/null", O_WRONLY | O_CLOEXEC);
        if (errors < 0 || setpgid(0, 0) || dup2(pair[1], 0) != 0 || dup2(pair[1], 1) != 1 || dup2(errors, 2) != 2)
            _exit(75);
        ::close(pair[0]); ::close(pair[1]); ::close(errors);
        char path[] = "PATH=/usr/bin:/bin", locale[] = "LC_ALL=C";
        char *environment[]{path, locale, nullptr};
        execve(argv[0], argv.data(), environment);
        _exit(75);
    }
    ::close(pair[1]); channel = pair[0];
    require(process > 0, "Branespace update coordinator could not start");
    int flags = fcntl(channel, F_GETFL);
    require(flags >= 0 && !fcntl(channel, F_SETFL, flags | O_NONBLOCK), "Branespace update channel could not be retained");
    restoring = pending != nullptr;
    if (pending) reply("1 7", true);
    else { reply("1 1"); step("prepare", "1 2"); step("stop", "1 3"); }
    held = true;
}

void ManagerSession::inspect_hold() {
    require(parent == getpid() && held, "Branespace update has no live prepared transaction");
    held = false;
    step("hold", restoring ? "1 7" : "1 3");
    held = true;
}

void ManagerSession::complete() {
    require(parent == getpid() && held, "Branespace update has no live prepared transaction");
    held = false;  // A failed/uncertain completion can never dispatch again.
    step("publish", "1 4"); step("finish", "1 5");
    std::string command = "close\n";
    const auto now = milliseconds();
    require(now >= 0, "Branespace update clock is unavailable");
    bytes(command.data(), command.size(), true, now + 10000);
    require(close(), "Branespace update completion could not be confirmed");
}

bool ManagerSession::close() noexcept {
    if (parent != getpid()) return false;
    held = false;
    if (channel >= 0) ::close(channel);
    channel = -1;
    if (process <= 0) return true;
    const auto start = milliseconds();
    bool signalled = false;
    int status = 0;
    for (;;) {
        pid_t result = waitpid(process, &status, WNOHANG);
        if (result == process) { process = -1; return WIFEXITED(status) && WEXITSTATUS(status) == 0; }
        if (result < 0 && errno != EINTR) { process = -1; return false; }
        auto now = milliseconds();
        if (start < 0 || now < 0 || now - start >= (signalled ? 41000 : 40000)) {
            if (signalled) { process = -1; return false; }
            // Only our unreaped temporary coordinator and its own helper group.
            // Core/services are independent; native/private holds survive loss.
            kill(-process, SIGKILL); kill(process, SIGKILL); signalled = true;
        }
        timespec pause{0, 10000000}; nanosleep(&pause, nullptr);
    }
}
}
