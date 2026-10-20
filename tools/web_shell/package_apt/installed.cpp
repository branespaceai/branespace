#include "installed.hpp"
#include "../package_linux/stage_io.hpp"
#include <apt-pkg/fileutl.h>
#include <apt-pkg/tagfile.h>
#include <chrono>
#include <csignal>
#include <poll.h>
#include <sys/wait.h>
#include <vector>

namespace branespace::package_apt {
namespace {
using namespace package_linux::stage_io;

std::string small_file(const fs::path &path) {
    ancestry(path.parent_path().parent_path());
    struct stat directory{};
    require(fs::canonical(path.parent_path()) == path.parent_path() &&
        !lstat(path.parent_path().c_str(), &directory) && S_ISDIR(directory.st_mode) &&
        directory.st_uid == 0 && (directory.st_mode & 07777) == 0700,
        "Retained DEB metadata directory is not protected");
    Descriptor input(open(path.c_str(), O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC));
    struct stat before{}, after{};
    require(input.value >= 0 && !fstat(input.value, &before) && S_ISREG(before.st_mode) && before.st_uid == 0 &&
        before.st_nlink == 1 && (before.st_mode & 07777) == 0600 && before.st_size > 0 && before.st_size <= 65536,
        "Retained DEB coordinates are unavailable");
    std::string raw(before.st_size, '\0');
    char extra;
    require(FileFd::Read(input.value, raw.data(), raw.size()) && read(input.value, &extra, 1) == 0 &&
        !fstat(input.value, &after) && unchanged(before, after), "Retained DEB coordinates changed");
    return raw;
}

std::string dpkg_status(const std::string &name, bool missing_ok = false) {
    ancestry("/usr/bin");
    ancestry("/var/lib/dpkg");
    struct stat database{}, current_database{};
    require(!lstat("/var/lib/dpkg/status", &database) && S_ISREG(database.st_mode) &&
        database.st_uid == 0 && database.st_nlink == 1 && !(database.st_mode & 0022),
        "Native dpkg status database is unavailable");
    struct stat binary{};
    require(!lstat("/usr/bin/dpkg-query", &binary) && S_ISREG(binary.st_mode) && binary.st_uid == 0 &&
        !(binary.st_mode & 0022) && (binary.st_mode & 0111), "Native dpkg status inspection is unavailable");
    int descriptors[2];
    require(!pipe2(descriptors, O_CLOEXEC | O_NONBLOCK), "Native dpkg status channel is unavailable");
    Descriptor input(descriptors[0]), output(descriptors[1]);
    pid_t process = fork();
    require(process >= 0, "Native dpkg status inspector could not start");
    if (!process) {
        int empty = open("/dev/null", O_RDWR | O_CLOEXEC);
        if (empty < 0 || dup2(empty, 0) != 0 || dup2(output.value, 1) != 1 || dup2(output.value, 2) != 2 ||
            clearenv() || setenv("PATH", "/usr/bin:/bin", 1) || setenv("LC_ALL", "C", 1)) _exit(75);
        execl("/usr/bin/dpkg-query", "dpkg-query", "--admindir=/var/lib/dpkg", "-W",
            "-f=${Package}\n${Version}\n${Architecture}\n${Status}\n", name.c_str(), nullptr);
        _exit(75);
    }
    struct Child {
        pid_t pid;
        bool reaped{};
        ~Child() {
            if (reaped) return;
            // Only our unreaped native query child; it owns no external effect.
            kill(pid, SIGKILL);
            while (waitpid(pid, nullptr, 0) < 0 && errno == EINTR) {}
        }
    } child{process};
    close(output.value); output.value = -1;
    const auto until = std::chrono::steady_clock::now() + std::chrono::seconds(10);
    std::string result;
    bool eof = false;
    int status{};
    while (!eof || !child.reaped) {
        require(std::chrono::steady_clock::now() < until, "Native dpkg status inspection timed out");
        pollfd item{eof ? -1 : input.value, POLLIN, 0};
        int ready = poll(&item, 1, 50);
        if (ready < 0 && errno == EINTR) continue;
        require(ready >= 0, "Native dpkg status channel failed");
        if (ready && !eof) {
            char buffer[1024];
            ssize_t size = read(input.value, buffer, sizeof(buffer));
            if (size < 0 && (errno == EINTR || errno == EAGAIN)) continue;
            require(size >= 0 && result.size() + size <= sizeof(buffer), "Native dpkg status is invalid");
            if (!size) eof = true;
            else result.append(buffer, size);
        }
        if (!child.reaped) {
            pid_t exited = waitpid(process, &status, WNOHANG);
            if (exited < 0 && errno == EINTR) continue;
            require(exited >= 0, "Native dpkg status was not confirmed");
            child.reaped = exited == process;
        }
    }
    require(!lstat("/var/lib/dpkg/status", &current_database) && unchanged(database, current_database),
        "Native dpkg status database changed during inspection");
    if (missing_ok && WIFEXITED(status) && WEXITSTATUS(status) == 1 &&
        result == "dpkg-query: no packages found matching " + name + "\n") return {};
    require(WIFEXITED(status) && WEXITSTATUS(status) == 0, "Native dpkg status was not confirmed");
    return result;
}

void installed_file(const fs::path &source, const fs::path &target, unsigned int mode) {
    ancestry(target.parent_path());
    Descriptor left(open(source.c_str(), O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC));
    Descriptor right(open(target.c_str(), O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC));
    struct stat a{}, b{}, after_a{}, after_b{};
    require(left.value >= 0 && right.value >= 0 && !fstat(left.value, &a) && !fstat(right.value, &b) &&
        S_ISREG(a.st_mode) && S_ISREG(b.st_mode) && a.st_uid == 0 && b.st_uid == 0 &&
        a.st_nlink == 1 && b.st_nlink == 1 && (a.st_mode & 07777) == 0600 && (b.st_mode & 07777) == mode &&
        a.st_size > 0 && a.st_size <= 16 * 1024 * 1024 && a.st_size == b.st_size,
        "Installed APT integration metadata differs from the selected package");
    unsigned char first[65536], second[65536];
    auto remaining = a.st_size;
    while (remaining > 0) {
        auto size = static_cast<std::size_t>(std::min<std::uint64_t>(remaining, sizeof(first)));
        require(FileFd::Read(left.value, first, size) && FileFd::Read(right.value, second, size) &&
            !memcmp(first, second, size), "Installed APT integration differs from the selected package");
        remaining -= size;
    }
    require(read(left.value, first, 1) == 0 && read(right.value, second, 1) == 0 &&
        !fstat(left.value, &after_a) && !fstat(right.value, &after_b) && unchanged(a, after_a) && unchanged(b, after_b),
        "Installed APT integration changed during inspection");
}
}

void verify_retained_deb(const fs::path &workspace, const std::string &sha256) {
    require(getuid() == 0 && geteuid() == 0 && getgid() == getegid(), "Retained DEB verification requires its installation owner");
    ancestry(workspace);
    capture_package(workspace / "package.deb", sha256, -1);
}

void verify_deb_installation(const fs::path &candidate, const std::string &name) {
    require(getuid() == 0 && geteuid() == 0 && getgid() == getegid() &&
        (name == "branespace" || name == "branespace-rd"), "APT completion requires its installation owner");
    const auto workspace = candidate.parent_path();
    ancestry(workspace);
    auto raw = small_file(workspace / "control-metadata/control") + "\n\n";
    pkgTagSection record;
    require(record.Scan(raw.data(), raw.size()) && record.Find("Package") == name &&
        text(record.FindS("Version"), 256) &&
        (record.Find("Architecture") == "arm64" || record.Find("Architecture") == "amd64"),
        "Retained DEB coordinates are invalid");
    const auto expected = name + '\n' + record.FindS("Version") + '\n' + record.FindS("Architecture") + '\n';
    const auto actual = dpkg_status(name);
    // Dpkg's wanted selection can be install or hold; actual installed state
    // must be complete, with no reinstreq, unpacked or pending-trigger state.
    require(actual == expected + "install ok installed\n" || actual == expected + "hold ok installed\n",
        "Native dpkg has not configured the exact selected Branespace package");
    installed_file(workspace / "apt-hook", fs::path("/usr/libexec") / (name + "-apt"), 0755);
    installed_file(workspace / "apt-configuration", fs::path("/etc/apt/apt.conf.d") / ("60" + name), 0644);
}

void verify_deb_removal(const std::string &name, const std::string &version, const std::string &architecture) {
    require(getuid() == 0 && geteuid() == 0 && getgid() == getegid() &&
        (name == "branespace" || name == "branespace-rd"), "APT removal completion requires its installation owner");
    const auto actual = dpkg_status(name, true);
    const auto prefix = name + '\n' + version + '\n' + architecture + '\n';
    require(actual.empty() || actual == prefix + "deinstall ok config-files\n" || actual == prefix + "purge ok config-files\n",
        "Native dpkg has not removed the selected Branespace package");
    for (const auto &path : {fs::path("/usr/libexec") / (name + "-apt"),
            fs::path("/etc/apt/apt.conf.d") / ("60" + name)}) {
        ancestry(path.parent_path());
        struct stat value{};
        require(lstat(path.c_str(), &value) == -1 && errno == ENOENT,
            "Removed Branespace package integration is still present");
    }
}
}
