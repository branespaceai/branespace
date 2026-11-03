// Native Homebrew-owned application bytes; no download, interpreter or private data.
#include "files.hpp"
#include "../../linux/fingerprint.h"
#include <cerrno>
#include <cstdlib>
#include <copyfile.h>
#include <fcntl.h>
#include <fts.h>
#include <stdexcept>
#include <stdio.h>
#include <sys/acl.h>
#include <sys/mount.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

namespace branespace::package_macos {
namespace {
namespace fs = std::filesystem;
void require(bool value, const char *message) {
    if (!value) throw std::runtime_error(message);
}
long long milliseconds() {
    timespec value{};
    require(!clock_gettime(CLOCK_MONOTONIC, &value), "Application copy clock is unavailable");
    return static_cast<long long>(value.tv_sec) * 1000 + value.tv_nsec / 1000000;
}
struct Descriptor {
    int value;
    explicit Descriptor(int fd) : value(fd) { require(fd >= 0, "Application file is unavailable"); }
    Descriptor(const Descriptor &) = delete;
    Descriptor &operator=(const Descriptor &) = delete;
    ~Descriptor() { ::close(value); }
};
void sync_path(const fs::path &path, bool directory) {
    Descriptor held(open(path.c_str(), O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC | (directory ? O_DIRECTORY : 0)));
    require(!fsync(held.value) && !fcntl(held.value, F_FULLFSYNC), "Application bytes could not be flushed");
}
bool no_acl(const char *path) {
    acl_t acl = acl_get_file(path, ACL_TYPE_EXTENDED);
    // Darwin reports ENOENT when the existing entry has no extended ACL.
    // The enclosing stat/fingerprint checks still require the entry to exist.
    if (!acl) return errno == ENOENT;
    acl_entry_t entry;
    bool empty = !acl_valid(acl) && acl_get_entry(acl, ACL_FIRST_ENTRY, &entry) == -1 && errno == EINVAL;
    acl_free(acl);
    return empty;
}
void require_canonical(const fs::path &path) {
    require(path.is_absolute() && path.lexically_normal() == path && fs::canonical(path) == path,
        "Application paths must be canonical");
}
void separate(const fs::path &left, const fs::path &right) {
    const auto below = [](const fs::path &path, const fs::path &parent) {
        auto relative = path.lexically_relative(parent);
        return !relative.empty() && *relative.begin() != "..";
    };
    require(!below(left, right) && !below(right, left), "Application trees must be separate");
}
int copy_progress(int, int, copyfile_state_t, const char *, const char *, void *context) {
    timespec now{};
    if (clock_gettime(CLOCK_MONOTONIC, &now)) return COPYFILE_QUIT;
    auto elapsed = static_cast<long long>(now.tv_sec) * 1000 + now.tv_nsec / 1000000;
    return elapsed < *static_cast<long long *>(context) ? COPYFILE_CONTINUE : COPYFILE_QUIT;
}
void copy_entries(const fs::path &source, const fs::path &destination) {
    auto deadline = milliseconds() + 120000;
    auto state = copyfile_state_alloc();
    require(state, "Application copy state is unavailable");
    int forbid_mounts = 1;
    auto callback = copy_progress;
    int configured = !copyfile_state_set(state, COPYFILE_STATE_FORBID_CROSS_MOUNT, &forbid_mounts) &&
        !copyfile_state_set(state, COPYFILE_STATE_STATUS_CB, reinterpret_cast<void *>(callback)) &&
        !copyfile_state_set(state, COPYFILE_STATE_STATUS_CTX, &deadline);
    int copied = configured ? copyfile(source.c_str(), destination.c_str(), state,
        COPYFILE_STAT | COPYFILE_XATTR | COPYFILE_DATA | COPYFILE_RECURSIVE | COPYFILE_EXCL | COPYFILE_NOFOLLOW) : -1;
    copyfile_state_free(state);
    require(!copied && milliseconds() < deadline, "Application copy did not complete");
}

// This is a data-only capture from an already authenticated, read-only image.
// Its recorded UID is not installation authority. No copied code is executed.
void image_entries(const fs::path &path, bool adopt) {
    struct stat root{};
    require(!lstat(path.c_str(), &root) && S_ISDIR(root.st_mode), "Image application is unavailable");
    std::string named = path.string();
    char *paths[]{named.data(), nullptr};
    FTS *tree = fts_open(paths, FTS_PHYSICAL | FTS_NOCHDIR | FTS_XDEV, nullptr);
    require(tree, "Image application cannot be inspected");
    std::uint64_t bytes = 0;
    std::size_t entries = 0;
    try {
        FTSENT *entry;
        errno = 0;
        while ((entry = fts_read(tree))) {
            require(entry->fts_statp && entry->fts_statp->st_dev == root.st_dev &&
                (entry->fts_info == FTS_D || entry->fts_info == FTS_DP || entry->fts_info == FTS_F || entry->fts_info == FTS_SL),
                "Image application contains a mounted or unsupported entry");
            if (entry->fts_info == FTS_DP) { errno = 0; continue; }
            const auto &facts = *entry->fts_statp;
            require(++entries <= 100000, "Image application contains excessive entries");
            if (entry->fts_info != FTS_SL)
                require(!(facts.st_mode & 07022) && no_acl(entry->fts_accpath), "Image application permissions are invalid");
            if (entry->fts_info == FTS_F) {
                require(facts.st_nlink == 1 && facts.st_size >= 0 &&
                    static_cast<std::uint64_t>(facts.st_size) <= 8ULL * 1024 * 1024 * 1024 - bytes,
                    "Image application bytes exceed the native copy bound");
                bytes += static_cast<std::uint64_t>(facts.st_size);
            }
            if (adopt) require(!lchown(entry->fts_accpath, getuid(), getgid()), "Captured application ownership is unavailable");
            errno = 0;
        }
        require(!errno, "Image application inspection was interrupted");
    } catch (...) { fts_close(tree); throw; }
    require(!fts_close(tree), "Image application inspection did not complete");
}

}

void validate_output_parent(const fs::path &path) {
    require_canonical(path);
    struct stat parent{};
    require(!lstat(path.c_str(), &parent) && S_ISDIR(parent.st_mode) &&
        parent.st_uid == getuid() && !(parent.st_mode & 0022) && no_acl(path.c_str()),
        "Output directory is not protected");
}

std::string inspect_tree(const fs::path &path, bool flush) {
    require_canonical(path);
    char digest[65];
    require(branespace_linux_fingerprint(path.c_str(), digest), "Application bytes failed native inspection");
    struct stat root{};
    require(!lstat(path.c_str(), &root) && S_ISDIR(root.st_mode), "Application tree is unavailable");
    std::string named = path.string();
    char *paths[]{named.data(), nullptr};
    FTS *tree = fts_open(paths, FTS_PHYSICAL | FTS_NOCHDIR | FTS_XDEV, nullptr);
    require(tree, "Application tree cannot be inspected");
    try {
        FTSENT *entry;
        errno = 0;
        while ((entry = fts_read(tree))) {
            require(entry->fts_statp && entry->fts_statp->st_dev == root.st_dev &&
                (entry->fts_info == FTS_D || entry->fts_info == FTS_DP || entry->fts_info == FTS_F || entry->fts_info == FTS_SL),
                "Application tree contains a mounted or unsupported entry");
            const auto &facts = *entry->fts_statp;
            require(facts.st_uid == getuid(), "Application tree has another owner");
            if (entry->fts_info != FTS_SL) {
                require(!(facts.st_mode & 07022) && no_acl(entry->fts_accpath),
                    "Application tree has writable, privileged or ACL-bearing entries");
                if (flush && (entry->fts_info == FTS_F || entry->fts_info == FTS_DP))
                    sync_path(entry->fts_accpath, entry->fts_info == FTS_DP);
            }
            errno = 0;
        }
        require(!errno, "Application tree inspection was interrupted");
    } catch (...) { fts_close(tree); throw; }
    require(!fts_close(tree), "Application tree inspection did not complete");
    char after[65];
    require(branespace_linux_fingerprint(path.c_str(), after) && std::string(digest) == after,
        "Application bytes changed during native inspection");
    return digest;
}

void validate_update_paths(const fs::path &application, const fs::path &candidate, const fs::path &replacement) {
    require_canonical(application); require_canonical(candidate); require_canonical(replacement.parent_path());
    separate(application, replacement.parent_path()); separate(candidate, replacement);
    require(replacement.is_absolute() && replacement.lexically_normal() == replacement &&
        !replacement.filename().empty(), "Replacement path is invalid");
    struct stat installed{}, staged{};
    require(!lstat(application.c_str(), &installed) && !lstat(replacement.parent_path().c_str(), &staged) &&
        S_ISDIR(installed.st_mode) && S_ISDIR(staged.st_mode) && installed.st_dev == staged.st_dev,
        "Application replacement requires the same filesystem");
}

void validate_install_paths(const fs::path &application, const fs::path &candidate,
    const fs::path &replacement) {
    require_canonical(application.parent_path()); require_canonical(candidate);
    require_canonical(replacement.parent_path());
    separate(application, replacement.parent_path()); separate(candidate, replacement);
    require(application.is_absolute() && application.lexically_normal() == application &&
        !application.filename().empty() && replacement.is_absolute() &&
        replacement.lexically_normal() == replacement && !replacement.filename().empty(),
        "Initial application paths are invalid");
    struct stat existing{}, installed_parent{}, replacement_parent{};
    require(lstat(application.c_str(), &existing) && errno == ENOENT,
        "Initial installation cannot replace an existing application");
    require(!lstat(application.parent_path().c_str(), &installed_parent) &&
        !lstat(replacement.parent_path().c_str(), &replacement_parent) &&
        S_ISDIR(installed_parent.st_mode) && S_ISDIR(replacement_parent.st_mode) &&
        installed_parent.st_dev == replacement_parent.st_dev,
        "Initial application publication requires the same filesystem");
}

void publish_new(const fs::path &application, const fs::path &replacement, const std::string &expected) {
    require_canonical(application.parent_path()); require_canonical(replacement);
    separate(application, replacement);
    require(application.is_absolute() && application.lexically_normal() == application &&
        !application.filename().empty(), "Initial application path is invalid");
    require(inspect_tree(replacement, true) == expected, "Prepared application bytes changed");
    Descriptor installed_parent(open(application.parent_path().c_str(), O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC));
    Descriptor replacement_parent(open(replacement.parent_path().c_str(), O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC));
    // EXCL is the final absence check, including concurrent publication. Never
    // copy into the visible app, fall back to replacing it, or undo an uncertain
    // rename. A retry must inspect the resulting application first.
    require(!renameatx_np(replacement_parent.value, replacement.filename().c_str(), installed_parent.value,
        application.filename().c_str(), RENAME_EXCL | RENAME_NOFOLLOW_ANY), "Initial application publication failed");
    require(!fsync(installed_parent.value) && !fsync(replacement_parent.value) &&
        !fcntl(installed_parent.value, F_FULLFSYNC) && !fcntl(replacement_parent.value, F_FULLFSYNC),
        "Initial application durability is unconfirmed");
    require(inspect_tree(application) == expected, "Initial application outcome is unconfirmed");
}

void copy_tree(const fs::path &source, const fs::path &destination, const std::string &expected) {
    require_canonical(source); require_canonical(destination.parent_path()); separate(source, destination);
    require(destination.is_absolute() && destination.lexically_normal() == destination &&
        !destination.filename().empty(), "Replacement path is invalid");
    validate_output_parent(destination.parent_path());
    struct stat existing{};
    require(lstat(destination.c_str(), &existing) && errno == ENOENT, "Replacement output must be new");
    require(!getenv(COPYFILE_DISABLE_VAR), "Native metadata copying must remain enabled");
    require(inspect_tree(source) == expected, "Candidate bytes changed before copying");
    copy_entries(source, destination);
    require(inspect_tree(source) == expected && inspect_tree(destination, true) == expected,
        "Copied application differs from the selected candidate");
    sync_path(destination.parent_path(), true);
}


void capture_image_tree(const fs::path &source, const fs::path &destination) {
    require_canonical(source); require_canonical(destination.parent_path()); separate(source, destination);
    validate_output_parent(destination.parent_path());
    struct statfs filesystem{};
    require(source.filename() == "Branespace.app" && !statfs(source.c_str(), &filesystem) &&
        source.parent_path().string() == filesystem.f_mntonname && filesystem.f_owner == getuid() &&
        (filesystem.f_flags & (MNT_RDONLY | MNT_IGNORE_OWNERSHIP)) == (MNT_RDONLY | MNT_IGNORE_OWNERSHIP),
        "Image capture requires the exact read-only mount");
    struct stat existing{};
    require(destination.filename() == "application" && lstat(destination.c_str(), &existing) && errno == ENOENT,
        "Replacement output must be new");
    require(!getenv(COPYFILE_DISABLE_VAR), "Native metadata copying must remain enabled");
    image_entries(source, false);
    // The image's recorded owner must never gain a writable path to the copy.
    // Only this process's UID can traverse the separate 0700 capture parent.
    const auto held = destination.parent_path() / "image-capture";
    require(!mkdir(held.c_str(), 0700) && !chmod(held.c_str(), 0700), "Image capture requires fresh private custody");
    const auto captured = held / "application";
    copy_entries(source, captured);
    image_entries(captured, true);
    const auto digest = inspect_tree(captured, true);
    Descriptor from(open(held.c_str(), O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC));
    Descriptor to(open(destination.parent_path().c_str(), O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC));
    require(!renameatx_np(from.value, "application", to.value, destination.filename().c_str(), RENAME_EXCL),
        "Captured application could not be published");
    require(inspect_tree(destination, true) == digest && !rmdir(held.c_str()), "Captured application outcome is unconfirmed");
    sync_path(destination.parent_path(), true);
}

void exchange(const fs::path &application, const fs::path &replacement,
    const std::string &previous, const std::string &candidate) {
    require_canonical(application); require_canonical(replacement); separate(application, replacement);
    require(inspect_tree(application) == previous && inspect_tree(replacement, true) == candidate,
        "Application bytes changed before replacement");
    Descriptor installed_parent(open(application.parent_path().c_str(), O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC));
    Descriptor replacement_parent(open(replacement.parent_path().c_str(), O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC));
    // No remove/rename fallback and no reverse exchange, including after a lost
    // flush acknowledgement. The existing package hold survives any uncertainty.
    require(!renameatx_np(installed_parent.value, application.filename().c_str(), replacement_parent.value,
        replacement.filename().c_str(), RENAME_SWAP | RENAME_NOFOLLOW_ANY), "Atomic application exchange failed");
    require(!fsync(installed_parent.value) && !fsync(replacement_parent.value) &&
        !fcntl(installed_parent.value, F_FULLFSYNC) && !fcntl(replacement_parent.value, F_FULLFSYNC),
        "Application exchange durability is unconfirmed");
    require(inspect_tree(application) == candidate && inspect_tree(replacement) == previous,
        "Application exchange outcome is unconfirmed");
}
}
