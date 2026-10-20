// Retain exact native callback bytes and removal custody across APT's hooks.
#include "apt.hpp"
#include "owners.h"
#include "recovery_files.h"
#include "../package_apt/installed.hpp"
#include "../package_linux/stage_io.hpp"

namespace branespace::package_apt {
namespace {
using namespace package_linux::stage_io;

fs::path callback_directory(const fs::path &application) {
    // /run may be noexec. Retain code beside the installed native hook while
    // the live manager's control socket remains in its transient /run workspace.
    return fs::path("/usr/libexec") / (application.filename().string() + "-apt-retirement");
}

void private_directory(const fs::path &path) {
    require(path.is_absolute() && path.lexically_normal() == path && fs::canonical(path.parent_path()) == path.parent_path(),
        "APT removal workspace ancestry is not canonical");
    for (auto parent = path.parent_path();; parent = parent.parent_path()) {
        struct stat value{};
        require(!lstat(parent.c_str(), &value) && S_ISDIR(value.st_mode) && value.st_uid == 0 &&
            (!(value.st_mode & 0022) || (value.st_mode & S_ISVTX)), "APT removal workspace ancestry is not protected");
        if (parent == parent.root_path()) break;
    }
    if (mkdir(path.c_str(), 0700)) require(errno == EEXIST, "APT removal workspace could not be created");
    struct stat facts{};
    require(!lstat(path.c_str(), &facts) && S_ISDIR(facts.st_mode) && facts.st_uid == 0 &&
        (facts.st_mode & 07777) == 0700 && fs::canonical(path) == path,
        "APT removal workspace is not protected");
}

bool same_callback(int directory, int descriptor) {
    struct stat opened{}, named{};
    return directory >= 3 && descriptor >= 3 && !fstat(descriptor, &opened) &&
        !fstatat(directory, "post", &named, AT_SYMLINK_NOFOLLOW) &&
        S_ISREG(opened.st_mode) && opened.st_uid == 0 && opened.st_nlink == 1 &&
        (opened.st_mode & 07777) == 0500 && unchanged(opened, named);
}

int capture_callback(int directory, const std::string &operation) {
    Descriptor source(open("/proc/self/exe", O_RDONLY | O_CLOEXEC));
    struct stat before{}, after{}, old{};
    require(source.value >= 3 && !fstat(source.value, &before) && S_ISREG(before.st_mode) &&
        before.st_uid == 0 && !(before.st_mode & 0022) && before.st_size > 0 &&
        before.st_size <= 16 * 1024 * 1024, "APT removal callback image is unavailable");
    if (!fstatat(directory, "post", &old, AT_SYMLINK_NOFOLLOW))
        require(S_ISREG(old.st_mode) && old.st_uid == 0 && old.st_nlink == 1 &&
            (old.st_mode & 07777) == 0500, "Retained APT removal callback is invalid");
    else require(errno == ENOENT, "Retained APT removal callback could not be inspected");
    const auto temporary = "post-" + operation;
    Descriptor output(openat(directory, temporary.c_str(),
        O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC | O_NOFOLLOW, 0600));
    require(output.value >= 3, "APT removal callback output is not new");
    try {
        char bytes[65536];
        off_t remaining = before.st_size;
        while (remaining > 0) {
            ssize_t count = read(source.value, bytes, std::min<off_t>(remaining, sizeof(bytes)));
            if (count < 0 && errno == EINTR) continue;
            require(count > 0, "APT removal callback image changed");
            std::size_t used = 0;
            while (used < static_cast<std::size_t>(count)) {
                ssize_t written = write(output.value, bytes + used, count - used);
                if (written < 0 && errno == EINTR) continue;
                require(written > 0, "APT removal callback could not be retained");
                used += static_cast<std::size_t>(written);
            }
            remaining -= count;
        }
        require(read(source.value, bytes, 1) == 0 && !fstat(source.value, &after) && unchanged(before, after) &&
            !fchmod(output.value, 0500) && !fsync(output.value), "APT removal callback image changed");
        // An open write descriptor would prevent Linux from executing the image.
        close(output.value); output.value = -1;
        require(!renameat(directory, temporary.c_str(), directory, "post") && !fsync(directory),
            "APT removal callback publication failed");
        int result = openat(directory, "post", O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
        if (!same_callback(directory, result)) {
            if (result >= 0) close(result);
            throw std::runtime_error("APT removal callback publication is unconfirmed");
        }
        return result;
    } catch (...) {
        unlinkat(directory, temporary.c_str(), 0);
        throw;
    }
}
}

fs::path RemovalSession::control_target(const fs::path &application) {
    require(application == "/opt/branespace" || application == "/opt/branespace-rd",
        "APT removal requires its fixed application location");
    return fs::path("/run") / (application.filename().string() + "-apt-retirement") / "application";
}

void RemovalSession::prepare_directory(const fs::path &application) {
    require(getuid() == 0 && geteuid() == 0 && getgid() == getegid(), "APT removal requires its installation owner");
    const auto workspace = control_target(application).parent_path();
    private_directory(workspace);
    private_directory(workspace / "control");
    private_directory(callback_directory(application));
}

RemovalSession::RemovalSession(const fs::path &app, const RemovedPackage &selected, const std::string &operation)
    : application(app), package(selected) {
    require(application == fs::path("/opt") / package.name &&
        (package.name == "branespace" || package.name == "branespace-rd") &&
        (package.architecture == "arm64" || package.architecture == "amd64") && text(package.version, 256),
        "APT removal package coordinates are invalid");
    try {
        directory = open(callback_directory(application).c_str(),
            O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
        require(directory >= 3, "APT removal callback directory is unavailable");
        callback = capture_callback(directory, operation);
        require(!faccessat(directory, "post", X_OK, AT_EACCESS),
            "APT removal callback cannot execute on its retained filesystem");
        require(branespace_removal_retain(application.c_str()),
            "APT removal could not retain its native recovery command");
        // Establish the callback before disrupting any private consumer.
        const auto marker = application.parent_path() / ("." + package.name + ".branespace-update-pending");
        if (!fs::exists(fs::symlink_status(marker)))
            require(branespace_package_retire_owners(application.c_str(), operation.c_str()) == 1,
                "APT removal is postponed: startup registrations could not be retired");
        brane_package_removal *held = nullptr;
        const auto coordinates = package.name + "_" + package.version + "_" + package.architecture;
        const auto result = branespace_package_removal_begin(application.c_str(), "apt", coordinates.c_str(), operation.c_str(), &held);
        guard.reset(held);
        require(result == BRANE_REMOVAL_READY, "APT removal requires exact empty inventory and exclusive file custody");
    } catch (...) {
        release_callback();
        throw;
    }
}

void RemovalSession::release_callback() noexcept {
    if (same_callback(directory, callback)) {
        unlinkat(directory, "post", 0);
        fsync(directory);
    }
    if (callback >= 0) close(callback);
    if (directory >= 0) close(directory);
    callback = directory = -1;
}

RemovalSession::~RemovalSession() { release_callback(); }

void RemovalSession::inspect_hold() {
    require(same_callback(directory, callback) && branespace_package_removal_current(guard.get()),
        "APT removal custody changed");
}

void RemovalSession::complete() {
    inspect_hold();
    verify_deb_removal(package.name, package.version, package.architecture);
    require(branespace_package_removal_complete(guard.get()) == 1, "APT removal completion is unconfirmed");
}
}
