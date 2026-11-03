#include "handoff_ticket.hpp"
#include <cerrno>
#include <climits>
#include <stdexcept>
#include <fcntl.h>
#include <libproc.h>
#include <sys/proc_info.h>
#include <sys/stat.h>
#include <unistd.h>

namespace branespace::homebrew {
namespace {
const char *name = "branespace-handoff";
std::string process(const proc_bsdinfo &value) {
    return std::to_string(value.pbi_pid) + ':' + std::to_string(value.pbi_uid) + ':' +
        std::to_string(value.pbi_start_tvsec) + ':' + std::to_string(value.pbi_start_tvusec);
}
std::string parent(uid_t owner) {
    pid_t pid = getppid();
    for (unsigned i = 0; i < 128 && pid > 1; i++) {
        proc_bsdinfo value{};
        require(proc_pidinfo(pid, PROC_PIDTBSDINFO, 0, &value, sizeof(value)) == sizeof(value),
            "Homebrew's native parent is unavailable");
        if (value.pbi_uid != 0) {
            require(value.pbi_uid == owner && value.pbi_ruid == owner, "Homebrew's account changed");
            return process(value);
        }
        require(value.pbi_ppid != static_cast<unsigned>(pid), "Invalid Homebrew parent chain");
        pid = value.pbi_ppid;
    }
    throw Error("Run this hook from an ordinary-account Homebrew operation");
}
std::string directory_identity(const struct stat &value) {
    require(S_ISDIR(value.st_mode) && value.st_uid != 0 && (value.st_mode & 07777) == 0700,
        "Update Homebrew to 7.0.10 or newer; a private operation temp directory is required");
    return std::to_string(value.st_uid) + ':' + std::to_string(value.st_dev) + ':' +
        std::to_string(value.st_ino) + ':' + std::to_string(value.st_birthtimespec.tv_sec) + ':' +
        std::to_string(value.st_birthtimespec.tv_nsec);
}
}
bool manager_alive(const std::string &identity) {
    auto separator = identity.find(':');
    if (separator == std::string::npos || separator == 0 || separator > 10 ||
        identity.substr(0, separator).find_first_not_of("0123456789") != std::string::npos) return false;
    auto number = std::stoull(identity.substr(0, separator));
    if (number <= 1 || number > INT_MAX) return false;
    proc_bsdinfo value{};
    return proc_pidinfo(static_cast<int>(number), PROC_PIDTBSDINFO, 0, &value, sizeof(value)) == sizeof(value) &&
        process(value) == identity;
}
Ticket::Ticket(const fs::path &supplied) {
    require(supplied.is_absolute() && supplied.string().find("{{") == std::string::npos,
        "Update Homebrew to 7.0.10 or newer before changing Branespace");
    struct stat named{}, opened{};
    require(!lstat(supplied.c_str(), &named) && S_ISDIR(named.st_mode), "Homebrew temp directory is unavailable");
    path = fs::canonical(supplied);
    directory = open(path.c_str(), O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    try {
        require(directory >= 0 && !fstat(directory, &opened), "Homebrew temp directory cannot be retained");
        identity = directory_identity(opened) + ':' + hash(path.string());
        require(directory_identity(named) + ':' + hash(path.string()) == identity, "Homebrew temp directory changed");
        manager = parent(opened.st_uid);
        current();
    } catch (...) { if (directory >= 0) close(directory); directory = -1; throw; }
}
Ticket::~Ticket() { if (directory >= 0) close(directory); }
void Ticket::current() const {
    struct stat named{}, opened{};
    require(!lstat(path.c_str(), &named) && !fstat(directory, &opened) &&
        directory_identity(named) + ':' + hash(path.string()) == identity &&
        directory_identity(opened) + ':' + hash(path.string()) == identity &&
        parent(opened.st_uid) == manager && manager_alive(manager), "Homebrew operation is no longer current");
}
std::string Ticket::operation() const {
    current();
    int fd = openat(directory, name, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC);
    if (fd < 0) { require(errno == ENOENT, "Homebrew ticket is unavailable"); return {}; }
    struct stat info{}, named{};
    char buffer[38]{};
    bool valid = !fstat(fd, &info) && S_ISREG(info.st_mode) && info.st_uid == 0 &&
        info.st_nlink == 1 && (info.st_mode & 07777) == 0400 && info.st_size == 37 &&
        ::read(fd, buffer, sizeof(buffer)) == 37 && buffer[36] == '\n' &&
        !fstatat(directory, name, &named, AT_SYMLINK_NOFOLLOW) &&
        info.st_dev == named.st_dev && info.st_ino == named.st_ino;
    close(fd);
    require(valid && identifier(std::string(buffer, 36)), "Homebrew ticket is invalid");
    current();
    return std::string(buffer, 36);
}
void Ticket::publish(const std::string &operation) {
    current();
    require(identifier(operation) && this->operation().empty(), "Homebrew ticket is already consumed");
    int fd = openat(directory, name, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0400);
    require(fd >= 0, "Homebrew ticket could not be created");
    auto raw = operation + '\n';
    bool valid = !fchmod(fd, 0400) && ::write(fd, raw.data(), raw.size()) == static_cast<ssize_t>(raw.size()) &&
        !fsync(fd) && !fcntl(fd, F_FULLFSYNC) && !fsync(directory);
    close(fd);
    require(valid && this->operation() == operation, "Homebrew ticket publication was not confirmed");
}
void Ticket::cancel(const std::string &expected) {
    require(operation() == expected, "Homebrew cancellation ticket changed");
    require(!unlinkat(directory, name, 0) && !fsync(directory), "Homebrew cancellation was not confirmed");
    current();
}
}
