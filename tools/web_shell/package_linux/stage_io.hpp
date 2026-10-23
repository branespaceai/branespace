#ifndef BRANESPACE_PACKAGE_STAGE_IO_HPP
#define BRANESPACE_PACKAGE_STAGE_IO_HPP
// Shared inert byte capture for the two native package formats. This is not
// repository authentication or instance-data storage.
#include "../linux/sha256.h"
#include <algorithm>
#include <cerrno>
#include <cstdint>
#include <cstring>
#include <cstdlib>
#include <filesystem>
#include <fcntl.h>
#include <limits.h>
#include <stdexcept>
#include <string>
#include <sys/stat.h>
#include <unistd.h>

namespace branespace::package_linux::stage_io {
namespace fs = std::filesystem;
constexpr std::uint64_t maximum_bytes = UINT64_C(8) * 1024 * 1024 * 1024;
constexpr std::size_t maximum_entries = 100000;

inline void require(bool condition, const char *message) {
    if (!condition) throw std::runtime_error(message);
}

struct Descriptor {
    int value;
    explicit Descriptor(int descriptor) : value(descriptor) {}
    ~Descriptor() { if (value >= 0) close(value); }
    Descriptor(const Descriptor &) = delete;
    Descriptor &operator=(const Descriptor &) = delete;
};


inline bool text(const std::string &value, std::size_t limit = PATH_MAX - 1) {
    return !value.empty() && value.size() <= limit &&
        std::all_of(value.begin(), value.end(), [](unsigned char c) { return c >= 32 && c != 127; });
}

inline bool below(const fs::path &path, const fs::path &parent) {
    auto relative = path.lexically_relative(parent);
    return !relative.empty() && *relative.begin() != "..";
}

inline void ancestry(const fs::path &path) {
    require(path.is_absolute() && path.lexically_normal() == path && text(path.string()) &&
        fs::canonical(path) == path, "Staging requires canonical protected ancestry");
    for (fs::path current = path;; current = current.parent_path()) {
        struct stat value{};
        require(!lstat(current.c_str(), &value) && S_ISDIR(value.st_mode) && value.st_uid == 0 &&
            (value.st_mode & 0001) && (!(value.st_mode & 0022) || (value.st_mode & S_ISVTX)),
            "Staging ancestry is not protected by the installation owner");
        if (current == current.root_path()) break;
    }
}

inline bool unchanged(const struct stat &before, const struct stat &after) {
    return before.st_dev == after.st_dev && before.st_ino == after.st_ino &&
        before.st_mode == after.st_mode && before.st_uid == after.st_uid &&
        before.st_nlink == after.st_nlink && before.st_size == after.st_size &&
        before.st_mtim.tv_sec == after.st_mtim.tv_sec && before.st_mtim.tv_nsec == after.st_mtim.tv_nsec &&
        before.st_ctim.tv_sec == after.st_ctim.tv_sec && before.st_ctim.tv_nsec == after.st_ctim.tv_nsec;
}

inline void capture_package(const fs::path &package, const std::string &sha256, int destination) {
    Descriptor source(open(package.c_str(), O_RDONLY | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK));
    struct stat before{}, after{};
    require(source.value >= 0 && !fstat(source.value, &before) && S_ISREG(before.st_mode) &&
        before.st_nlink == 1 && before.st_size > 0 && static_cast<std::uint64_t>(before.st_size) <= maximum_bytes,
        "Package input is not one bounded regular file");
    require(destination >= 0 || (before.st_uid == 0 && (before.st_mode & 07777) == 0400),
        "Retained package is not protected by the installation owner");
    brane_sha256 hash;
    brane_sha256_init(&hash);
    unsigned char buffer[65536];
    auto remaining = before.st_size;
    while (remaining > 0) {
        auto take = std::min<std::uint64_t>(remaining, sizeof(buffer));
        ssize_t count = read(source.value, buffer, take);
        if (count < 0 && errno == EINTR) continue;
        require(count > 0, "Package input was truncated");
        brane_sha256_update(&hash, buffer, count);
        std::size_t used = 0;
        while (destination >= 0 && used < static_cast<std::size_t>(count)) {
            ssize_t written = write(destination, buffer + used, count - used);
            if (written < 0 && errno == EINTR) continue;
            require(written > 0, "Package copy failed");
            used += written;
        }
        remaining -= count;
    }
    require(read(source.value, buffer, 1) == 0 && !fstat(source.value, &after) && unchanged(before, after),
        "Package input changed during capture");
    char digest[65];
    brane_sha256_hex(&hash, digest);
    require(sha256 == digest, "Package differs from the manager's authenticated bytes");
    if (destination < 0) return;
    require(!fsync(destination) && !fchmod(destination, 0400) && lseek(destination, 0, SEEK_SET) == 0,
        "Package copy could not be retained");
}

// The native desktop may narrow an explicit manager transaction to its reviewed
// offer. This optional constraint grants no repository or installation authority.
// No private instance path/data or downloaded command enters the environment.
inline constexpr const char *reviewed_update_variable = "BRANESPACE_REVIEWED_UPDATE";

inline std::string protected_record_digest(const fs::path &record) {
    ancestry(record.parent_path());
    Descriptor input(open(record.c_str(), O_RDONLY | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK));
    struct stat before{}, after{};
    require(input.value >= 0 && !fstat(input.value, &before) && S_ISREG(before.st_mode) &&
        before.st_uid == 0 && !(before.st_mode & 0022) && before.st_nlink == 1 &&
        before.st_size > 0 && before.st_size <= 65536,
        "Branespace candidate compatibility record is unavailable");
    brane_sha256 hash;
    brane_sha256_init(&hash);
    char buffer[8192];
    auto remaining = before.st_size;
    while (remaining > 0) {
        const auto take = std::min<std::uint64_t>(remaining, sizeof(buffer));
        const ssize_t count = read(input.value, buffer, take);
        if (count < 0 && errno == EINTR) continue;
        require(count > 0, "Branespace candidate compatibility record is incomplete");
        brane_sha256_update(&hash, buffer, count);
        remaining -= count;
    }
    require(read(input.value, buffer, 1) == 0 && !fstat(input.value, &after) && unchanged(before, after),
        "Branespace candidate compatibility record changed");
    char digest[65];
    brane_sha256_hex(&hash, digest);
    return digest;
}

inline void require_reviewed_candidate(const fs::path &installed, const fs::path &application,
    const std::string &owner, const std::string &name, const std::string &version,
    const std::string &package_sha256) {
    const char *selection = std::getenv(reviewed_update_variable);
    if (!selection) return;  // Ordinary explicit apt/dnf operations remain native.
    require(strnlen(selection, 513) <= 512, "Branespace reviewed update selection is invalid");
    const auto digest = protected_record_digest(application / "release/shell-compatibility.json");
    const auto configuration = protected_record_digest(installed / "distribution.json");
    const auto observed = "v1\n" + owner + "\n" + name + "\n" + version + "\n" + package_sha256 + "\n" + digest + "\n" + configuration;
    require(observed == selection,
        "Branespace package selection changed; check for updates again before installing");
}

}
#endif
