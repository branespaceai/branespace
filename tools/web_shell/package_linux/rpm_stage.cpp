// Inert RPM staging for the native installation owner. No package scripts run.
#include "rpm_stage.hpp"
#include "../linux/sha256.h"
#include "../linux/fingerprint.h"
#include <rpm/header.h>
#include <rpm/rpmarchive.h>
#include <rpm/rpmdb.h>
#include <rpm/rpmfi.h>
#include <rpm/rpmio.h>
#include <rpm/rpmlib.h>
#include <rpm/rpmts.h>
#include <algorithm>
#include <cerrno>
#include <fcntl.h>
#include <limits.h>
#include <map>
#include <set>
#include <stdexcept>
#include <sys/stat.h>
#include <unistd.h>
#include <vector>

namespace branespace::package_linux {
namespace {
namespace fs = std::filesystem;
constexpr std::uint64_t maximum_bytes = UINT64_C(8) * 1024 * 1024 * 1024;
constexpr std::size_t maximum_entries = 100000;

void require(bool condition, const char *message) {
    if (!condition) throw std::runtime_error(message);
}

struct Descriptor {
    int value;
    explicit Descriptor(int descriptor) : value(descriptor) {}
    ~Descriptor() { if (value >= 0) close(value); }
    Descriptor(const Descriptor &) = delete;
    Descriptor &operator=(const Descriptor &) = delete;
};

struct Rpm {
    rpmts transaction{};
    Header header{};
    rpmfiles files{};
    rpmfi iterator{}, archive{};
    rpmdbMatchIterator installed{};
    FD_t input{};
    ~Rpm() {
        if (installed) rpmdbFreeIterator(installed);
        if (archive) rpmfiFree(archive);
        if (iterator) rpmfiFree(iterator);
        if (files) rpmfilesFree(files);
        if (header) headerFree(header);
        if (input) Fclose(input);
        if (transaction) rpmtsFree(transaction);
    }
};

bool text(const std::string &value, std::size_t limit = PATH_MAX - 1) {
    return !value.empty() && value.size() <= limit &&
        std::all_of(value.begin(), value.end(), [](unsigned char c) { return c >= 32 && c != 127; });
}

bool below(const fs::path &path, const fs::path &parent) {
    auto relative = path.lexically_relative(parent);
    return !relative.empty() && *relative.begin() != "..";
}

void ancestry(const fs::path &path) {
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

bool unchanged(const struct stat &before, const struct stat &after) {
    return before.st_dev == after.st_dev && before.st_ino == after.st_ino &&
        before.st_mode == after.st_mode && before.st_uid == after.st_uid &&
        before.st_nlink == after.st_nlink && before.st_size == after.st_size &&
        before.st_mtim.tv_sec == after.st_mtim.tv_sec && before.st_mtim.tv_nsec == after.st_mtim.tv_nsec &&
        before.st_ctim.tv_sec == after.st_ctim.tv_sec && before.st_ctim.tv_nsec == after.st_ctim.tv_nsec;
}

void capture_package(const RpmStageRequest &request, int destination) {
    Descriptor source(open(request.package.c_str(), O_RDONLY | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK));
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
    require(request.sha256 == digest, "Package differs from the manager's authenticated bytes");
    if (destination < 0) return;
    require(!fsync(destination) && !fchmod(destination, 0400) && lseek(destination, 0, SEEK_SET) == 0,
        "Package copy could not be retained");
}

std::string field(Header header, rpmTagVal tag) {
    const char *value = headerGetString(header, tag);
    require(value && text(value, 256), "Package coordinate is missing or invalid");
    return value;
}

struct Entry {
    fs::path destination;
    std::string link;
    mode_t mode;
    std::uint64_t size;
    bool application;
};

std::map<std::string, Entry> entries(Rpm &rpm, const RpmStageRequest &request, const fs::path &application) {
    const fs::path installed = fs::path("/opt") / request.name;
    const std::string command = "/usr/bin/" + request.name;
    const std::string menu = "/usr/share/applications/" + request.name + ".desktop";
    const std::string plugin = "/usr/lib64/libdnf5/plugins/" + request.name + ".so";
    const std::string configuration = "/etc/dnf/libdnf5-plugins/" + request.name + ".conf";
    std::map<std::string, Entry> result;
    std::uint64_t total = 0;
    rpm.files = rpmfilesNew(nullptr, rpm.header, RPMTAG_BASENAMES, RPMFI_NOHEADER);
    require(rpm.files, "Package file metadata is unavailable");
    rpm.iterator = rpmfilesIter(rpm.files, RPMFI_ITER_FWD);
    require(rpm.iterator, "Package file iterator is unavailable");
    int index;
    while ((index = rpmfiNext(rpm.iterator)) >= 0) {
        const char *name = rpmfiFN(rpm.iterator), *user = rpmfiFUser(rpm.iterator),
            *group = rpmfiFGroup(rpm.iterator), *caps = rpmfiFCaps(rpm.iterator);
        require(name && text(name) && user && !strcmp(user, "root") && group && !strcmp(group, "root") &&
            (!caps || !*caps), "Package file identity or ownership is invalid");
        fs::path path(name);
        require(path.is_absolute() && path.lexically_normal() == path, "Package contains an indirect path");
        const auto mode = rpmfiFMode(rpm.iterator);
        auto size = rpmfiFSize(rpm.iterator);
        const auto flags = rpmfiFFlags(rpm.iterator);
        require(!(flags & (RPMFILE_CONFIG | RPMFILE_GHOST | RPMFILE_MISSINGOK | RPMFILE_NOREPLACE | RPMFILE_DOC)) &&
            size <= maximum_bytes - total, "Package file is not an immutable bounded payload");
        total += size;
        require((S_ISREG(mode) && (mode & 07777) == 0644) ||
            (S_ISREG(mode) && (mode & 07777) == 0755) ||
            (S_ISDIR(mode) && (mode & 07777) == 0755) ||
            (S_ISLNK(mode) && (mode & 07777) == 0777), "Package contains an unsupported file type or mode");
        require(!S_ISREG(mode) || rpmfiFNlink(rpm.iterator) == 1, "Package contains hard links");
        const char *target = rpmfiFLink(rpm.iterator);
        Entry entry{{}, target ? target : "", mode, size, below(path, installed)};
        if (entry.application) {
            entry.destination = path == installed ? application : application / path.lexically_relative(installed);
            if (S_ISLNK(mode)) {
                require(text(entry.link) && !fs::path(entry.link).is_absolute() &&
                    below((path.parent_path() / entry.link).lexically_normal(), installed),
                    "Application link escapes its package");
            }
        } else if (path == command) {
            require(S_ISLNK(mode) && entry.link == (installed / "bin/branespace").string(),
                "Package command does not name its native launcher");
        } else if (path == menu) {
            require(S_ISREG(mode) && (mode & 07777) == 0644 && size <= 65536,
                "Package desktop entry is invalid");
            entry.destination = request.workspace / "desktop-entry";
        } else if (path == plugin || path == configuration) {
            require(S_ISREG(mode) && (mode & 07777) == 0644 &&
                size > 0 && size <= (path == plugin ? 16 * 1024 * 1024 : 512),
                "Package DNF integration is invalid");
            entry.destination = request.workspace / (path == plugin ? "dnf-plugin" : "dnf-configuration");
        } else require(false, "Package contains an unrelated installation path");
        require(result.size() < maximum_entries && result.emplace(name, entry).second,
            "Package contains repeated or excessive paths");
    }
    require(index == -1 && result.contains(installed.string()) &&
        S_ISDIR(result.at(installed.string()).mode), "Package application directory is missing");
    require(result.contains(plugin) == result.contains(configuration), "Package DNF integration is incomplete");
    for (const auto &[path, entry] : result) {
        if (!entry.application || path == installed) continue;
        auto parent = result.find(fs::path(path).parent_path().string());
        require(parent != result.end() && S_ISDIR(parent->second.mode), "Application parent is not a declared directory");
    }
    for (const char *name : {"bin/branespace", "bin/branespace-desktop"}) {
        auto launcher = result.find((installed / name).string());
        require(launcher != result.end() && S_ISREG(launcher->second.mode) &&
            (launcher->second.mode & 07777) == 0755, "Package native launcher is missing");
    }
    return result;
}

void extract(Rpm &rpm, const std::map<std::string, Entry> &records) {
    std::vector<fs::path> directories;
    for (const auto &[name, entry] : records) {
        if (S_ISDIR(entry.mode)) {
            require(!mkdir(entry.destination.c_str(), 0755) && !chmod(entry.destination.c_str(), 0755),
                "Application directory could not be staged");
            directories.push_back(entry.destination);
        }
    }
    const auto compressor = field(rpm.header, RPMTAG_PAYLOADCOMPRESSOR);
    require(compressor == "gzip" || compressor == "xz" || compressor == "zstd", "Unsupported RPM payload compression");
    FD_t payload = Fdopen(rpm.input, ("r." + compressor).c_str());
    require(payload && !Ferror(payload), "RPM payload could not be opened");
    rpm.input = payload;
    rpm.archive = rpmfiNewArchiveReader(payload, rpm.files, RPMFI_ITER_READ_ARCHIVE);
    require(rpm.archive, "RPM archive could not be opened");
    std::set<std::string> visited;
    int index;
    while ((index = rpmfiNext(rpm.archive)) >= 0) {
        const char *name = rpmfiFN(rpm.archive);
        require(name && records.contains(name) && visited.emplace(name).second, "RPM payload differs from its header");
        const Entry &entry = records.at(name);
        if (!S_ISREG(entry.mode)) continue;
        Descriptor output(open(entry.destination.c_str(), O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0600));
        require(output.value >= 0 && rpmfiArchiveHasContent(rpm.archive), "RPM file could not be staged");
        FD_t destination = fdDup(output.value);
        require(destination, "RPM destination could not be opened");
        int result = rpmfiArchiveReadToFile(rpm.archive, destination, 0);
        int closed = Fclose(destination);
        struct stat value{};
        require(!result && !closed && !fstat(output.value, &value) &&
            value.st_size >= 0 && static_cast<std::uint64_t>(value.st_size) == entry.size &&
            !fchmod(output.value, entry.application ? entry.mode & 07777 : 0600) && !fsync(output.value),
            "RPM file content failed verification");
    }
    require(index == RPMERR_ITER_END && visited.size() == records.size() && !rpmfiArchiveClose(rpm.archive),
        "RPM payload is incomplete or invalid");
    rpm.archive = rpmfiFree(rpm.archive);
    // No symlink exists while regular-file destinations are opened.
    for (const auto &[name, entry] : records)
        if (entry.application && S_ISLNK(entry.mode))
            require(!symlink(entry.link.c_str(), entry.destination.c_str()), "Application link could not be staged");
    for (auto it = directories.rbegin(); it != directories.rend(); ++it) {
        Descriptor directory(open(it->c_str(), O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC));
        require(directory.value >= 0 && !fsync(directory.value), "Staged application directory could not be retained");
    }
}
}

RpmStageResult stage_rpm(const RpmStageRequest &request) {
    require(getuid() == 0 && geteuid() == 0 && getgid() == getegid(), "RPM staging requires its native installation owner");
    require((request.name == "branespace-rd" || request.name == "branespace") &&
        (request.architecture == "aarch64" || request.architecture == "x86_64") &&
        text(request.version, 256) && text(request.release, 256) && request.sha256.size() == 64 &&
        request.sha256.find_first_not_of("0123456789abcdef") == std::string::npos,
        "RPM staging requires exact supported package coordinates");
    const fs::path installed = fs::path("/opt") / request.name;
    require(request.package.is_absolute() && text(request.package.string()) &&
        request.workspace.is_absolute() && text(request.workspace.string()) &&
        request.workspace.lexically_normal() == request.workspace && request.workspace.filename() != "." &&
        !below(request.workspace, installed) && !below(installed, request.workspace),
        "Choose a separate new package staging workspace");
    ancestry(request.workspace.parent_path());
    require(!mkdir(request.workspace.c_str(), 0700), "Package staging workspace already exists or is unavailable");
    Descriptor workspace(open(request.workspace.c_str(), O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC));
    require(workspace.value >= 0 && !fchmod(workspace.value, 0700), "Package staging workspace is unavailable");
    Descriptor package(openat(workspace.value, "package.rpm", O_RDWR | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0600));
    require(package.value >= 0, "Package copy could not be created");
    capture_package(request, package.value);
    Rpm rpm;
    rpm.transaction = rpmtsCreate(); rpm.input = fdDup(package.value);
    require(rpm.transaction && rpm.input &&
        rpmReadPackageFile(rpm.transaction, rpm.input, "branespace-candidate", &rpm.header) == RPMRC_OK,
        "RPM header verification failed");
    require(field(rpm.header, RPMTAG_NAME) == request.name && field(rpm.header, RPMTAG_VERSION) == request.version &&
        field(rpm.header, RPMTAG_RELEASE) == request.release && field(rpm.header, RPMTAG_ARCH) == request.architecture &&
        headerGetNumber(rpm.header, RPMTAG_EPOCH) == request.epoch, "RPM identity differs from its selected transaction");
    const fs::path application = request.workspace / "application";
    auto records = entries(rpm, request, application);
    extract(rpm, records);
    const bool integration = records.contains("/usr/lib64/libdnf5/plugins/" + request.name + ".so");
    if (integration) {
        Descriptor config(open((request.workspace / "dnf-configuration").c_str(), O_RDONLY | O_NOFOLLOW | O_CLOEXEC));
        const std::string expected = "[main]\nname=" + request.name + "\nenabled=yes\n";
        char raw[513];
        ssize_t size = config.value < 0 ? -1 : read(config.value, raw, sizeof(raw));
        require(size == static_cast<ssize_t>(expected.size()) && !memcmp(raw, expected.data(), expected.size()),
            "Package DNF configuration differs from its fixed integration");
    }
    char digest[65];
    require(branespace_linux_fingerprint(application.c_str(), digest), "Staged application failed native integrity inspection");
    require(!fchmod(workspace.value, 0755) && !fsync(workspace.value), "Staged package could not be published to its owners");
    Descriptor parent(open(request.workspace.parent_path().c_str(), O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC));
    require(parent.value >= 0 && !fsync(parent.value), "Staged package namespace could not be retained");
    return {application, digest, integration};
}

void verify_retained_rpm(const RpmStageRequest &request, const fs::path &workspace) {
    require(getuid() == 0 && geteuid() == 0 && getgid() == getegid(),
        "Retained RPM verification requires its native installation owner");
    ancestry(workspace);
    auto original = request;
    original.package = workspace / "package.rpm";
    capture_package(original, -1);
}

void verify_rpm_installation(const RpmStageRequest &request, const RpmStageResult &staged) {
    const auto &name = request.name;
    require(getuid() == 0 && geteuid() == 0 && staged.dnf_integration &&
        (name == "branespace-rd" || name == "branespace"), "DNF integration verification requires its installation owner");
    Rpm rpm;
    rpm.transaction = rpmtsCreate();
    require(rpm.transaction, "Installed RPM database is unavailable");
    rpm.installed = rpmtsInitIterator(rpm.transaction, RPMDBI_NAME, name.c_str(), name.size());
    require(rpm.installed, "Branespace is missing from the installed RPM database");
    Header header = rpmdbNextIterator(rpm.installed);
    require(header && field(header, RPMTAG_NAME) == name && field(header, RPMTAG_VERSION) == request.version &&
        field(header, RPMTAG_RELEASE) == request.release && field(header, RPMTAG_ARCH) == request.architecture &&
        headerGetNumber(header, RPMTAG_EPOCH) == request.epoch && !rpmdbNextIterator(rpm.installed),
        "Installed RPM identity differs from the selected Branespace package");
    ancestry(staged.application.parent_path());
    for (const auto &[source, target] : std::vector<std::pair<fs::path, fs::path>>{
        {staged.application.parent_path() / "dnf-plugin", fs::path("/usr/lib64/libdnf5/plugins") / (name + ".so")},
        {staged.application.parent_path() / "dnf-configuration", fs::path("/etc/dnf/libdnf5-plugins") / (name + ".conf")}}) {
        ancestry(target.parent_path());
        Descriptor left(open(source.c_str(), O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC));
        Descriptor right(open(target.c_str(), O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC));
        struct stat a{}, b{}, after_a{}, after_b{};
        require(left.value >= 0 && right.value >= 0 && !fstat(left.value, &a) && !fstat(right.value, &b) &&
            S_ISREG(a.st_mode) && S_ISREG(b.st_mode) && a.st_uid == 0 && b.st_uid == 0 &&
            a.st_nlink == 1 && b.st_nlink == 1 && (a.st_mode & 07777) == 0600 && (b.st_mode & 07777) == 0644 &&
            a.st_size > 0 && a.st_size <= 16 * 1024 * 1024 && a.st_size == b.st_size,
            "Installed DNF integration metadata differs from the staged package");
        unsigned char first[65536], second[65536];
        auto remaining = a.st_size;
        while (remaining > 0) {
            auto size = static_cast<std::size_t>(std::min<std::uint64_t>(remaining, sizeof(first)));
            for (const auto &[fd, output] : {std::pair{left.value, first}, std::pair{right.value, second}}) {
                std::size_t used = 0;
                while (used < size) {
                    ssize_t count = read(fd, output + used, size - used);
                    if (count < 0 && errno == EINTR) continue;
                    require(count > 0, "Installed DNF integration changed during inspection");
                    used += static_cast<std::size_t>(count);
                }
            }
            require(!memcmp(first, second, size), "Installed DNF integration differs from the staged package");
            remaining -= size;
        }
        require(read(left.value, first, 1) == 0 && read(right.value, second, 1) == 0 &&
            !fstat(left.value, &after_a) && !fstat(right.value, &after_b) &&
            unchanged(a, after_a) && unchanged(b, after_b), "DNF integration changed during verification");
    }
}
}
