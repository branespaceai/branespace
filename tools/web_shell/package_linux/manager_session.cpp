// Native manager holds one root coordinator across its file transaction.
#include "manager_session.hpp"
#include "../linux/fingerprint.h"
#include <cerrno>
#include <csignal>
#include <fcntl.h>
#include <poll.h>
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

long long milliseconds() {
    timespec value{};
    return clock_gettime(CLOCK_MONOTONIC, &value) ? -1 :
        static_cast<long long>(value.tv_sec) * 1000 + value.tv_nsec / 1000000;
}

void sync_path(const fs::path &path, bool directory) {
    int fd = open(path.c_str(), O_RDONLY | O_NOFOLLOW | O_CLOEXEC | (directory ? O_DIRECTORY : 0));
    if (fd < 0) throw std::runtime_error("Branespace update workspace is unavailable");
    int result = fsync(fd);
    ::close(fd);
    require(!result, "Branespace update workspace could not be retained");
}

void protected_path(const fs::path &path) {
    require(path.is_absolute() && fs::canonical(path) == path,
        "Branespace update requires canonical application paths");
    for (auto current = path;; current = current.parent_path()) {
        struct stat value{};
        require(!lstat(current.c_str(), &value) && S_ISDIR(value.st_mode) && value.st_uid == 0 &&
            (!(value.st_mode & 0022) || (value.st_mode & S_ISVTX)),
            "Branespace update paths are not protected by the installation owner");
        if (current == current.root_path()) break;
    }
}

std::string fingerprint(const fs::path &path) {
    char digest[65];
    require(branespace_linux_fingerprint(path.c_str(), digest),
        "Branespace application failed native integrity inspection");
    return digest;
}
}

std::unique_ptr<ManagerSession> ManagerSession::prepare(
    const fs::path &application, const fs::path &candidate, const std::string &owner,
    const std::string &update_id, const std::string &candidate_sha256) {
    auto result = std::unique_ptr<ManagerSession>(new ManagerSession);
    result->begin(application, candidate, owner, update_id, candidate_sha256);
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

void ManagerSession::reply(const char *expected) {
    const auto now = milliseconds();
    require(now >= 0, "Branespace update clock is unavailable");
    std::string line;
    while (line.size() < 32) {
        char value;
        bytes(&value, 1, false, now + 130000);
        if (value == '\n') {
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
    reply(expected);
}

void ManagerSession::begin(
    const fs::path &application, const fs::path &candidate, const std::string &owner,
    const std::string &update_id, const std::string &candidate_sha256) {
    require(getuid() == 0 && geteuid() == 0 && getgid() == getegid() && (owner == "dnf" || owner == "apt"),
        "Branespace package update requires its native installation owner");
    parent = getpid();
    protected_path(application);
    protected_path(candidate);
    protected_path(candidate.parent_path());
    require(application != candidate && !application.string().starts_with(candidate.string() + '/') &&
        !candidate.string().starts_with(application.string() + '/'), "Branespace update requires a separate candidate");
    require(fingerprint(candidate) == candidate_sha256, "Branespace staged application changed");
    const auto previous = fingerprint(application);
    const auto control = candidate.parent_path() / "control";
    require(!mkdir(control.c_str(), 0700) && !chmod(control.c_str(), 0700),
        "Branespace update control directory is not new");
    const auto helper = control / "BranespacePackageGuard";
    const auto source = application / "bin/branespace";
    struct stat native{};
    require(!lstat(source.c_str(), &native) && S_ISREG(native.st_mode) && native.st_uid == 0 &&
        native.st_nlink == 1 && (native.st_mode & 07777) == 0755,
        "Branespace installed native helper is invalid");
    require(fs::copy_file(source, helper, fs::copy_options::none) && !chmod(helper.c_str(), 0500),
        "Branespace native helper could not be retained");
    sync_path(helper, false); sync_path(control, true); sync_path(candidate.parent_path(), true);
    require(fingerprint(application) == previous && fingerprint(candidate) == candidate_sha256,
        "Branespace application changed while retaining its update helper");
    struct sigaction disposition{};
    require(!sigaction(SIGCHLD, nullptr, &disposition) && disposition.sa_handler == SIG_DFL &&
        !(disposition.sa_flags & SA_NOCLDWAIT), "Branespace update cannot retain its native child");
    std::vector<std::string> arguments{helper.string(), "--branespace-package-transaction",
        application.string(), candidate.string(), owner, update_id, previous, candidate_sha256};
    std::vector<char *> argv;
    for (auto &argument : arguments) argv.push_back(argument.data());
    argv.push_back(nullptr);
    int pair[2]{-1, -1};
    require(!socketpair(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0, pair), "Branespace update channel is unavailable");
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
    reply("1 1"); step("prepare", "1 2"); step("stop", "1 3");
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
