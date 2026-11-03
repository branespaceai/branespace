#include "authentication.hpp"
#include "replacement.h"
#include "files.hpp"
#include "../../linux/sha256.h"
#include <CoreFoundation/CoreFoundation.h>
#include <array>
#include <cerrno>
#include <cstring>
#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <spawn.h>
#include <stdexcept>
#include <sys/mount.h>
#include <sys/stat.h>
#include <sys/sysctl.h>
#include <sys/utsname.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
#include <vector>

namespace branespace::package_macos {
namespace {
namespace fs = std::filesystem;
void require(bool condition, const char *message) {
    if (!condition) throw std::runtime_error(message);
}
long long milliseconds() {
    timespec now{};
    require(!clock_gettime(CLOCK_MONOTONIC, &now), "Platform verification clock is unavailable");
    return static_cast<long long>(now.tv_sec) * 1000 + now.tv_nsec / 1000000;
}
struct Descriptor {
    int value;
    explicit Descriptor(int fd) : value(fd) { require(fd >= 0, "Verification input is unavailable"); }
    ~Descriptor() { if (value >= 0) close(value); }
    Descriptor(const Descriptor &) = delete;
    Descriptor &operator=(const Descriptor &) = delete;
};
struct Property {
    CFTypeRef value;
    explicit Property(CFTypeRef ref) : value(ref) { require(ref, "Platform verification data is invalid"); }
    ~Property() { CFRelease(value); }
    Property(const Property &) = delete;
    Property &operator=(const Property &) = delete;
};

std::string command(std::vector<std::string> arguments, long long budget = 120000) {
    require(!arguments.empty() && arguments.front().starts_with('/'), "Verifier command is invalid");
    require(budget > 0 && budget <= 120000, "Verifier wait budget is invalid");
    const auto deadline = milliseconds() + budget;
    int pair[2];
    require(!pipe(pair), "Platform verification channel is unavailable");
    Descriptor reader(pair[0]), writer(pair[1]);
    Descriptor empty(open("/dev/null", O_RDWR | O_CLOEXEC));
    require(!fcntl(reader.value, F_SETFD, FD_CLOEXEC) && !fcntl(writer.value, F_SETFD, FD_CLOEXEC) &&
        !fcntl(reader.value, F_SETFL, O_NONBLOCK), "Platform verification channel cannot be protected");
    posix_spawn_file_actions_t actions;
    posix_spawnattr_t attributes;
    require(!posix_spawn_file_actions_init(&actions), "Platform verification actions are unavailable");
    if (posix_spawnattr_init(&attributes)) {
        posix_spawn_file_actions_destroy(&actions);
        throw std::runtime_error("Platform verification attributes are unavailable");
    }
    std::vector<char *> argv;
    for (auto &argument : arguments) argv.push_back(argument.data());
    argv.push_back(nullptr);
    char path[] = "PATH=/usr/bin:/bin:/usr/sbin:/sbin", locale[] = "LC_ALL=C";
    char *environment[]{path, locale, nullptr};
    pid_t child = -1;
    int configured = !posix_spawn_file_actions_adddup2(&actions, empty.value, STDIN_FILENO) &&
        !posix_spawn_file_actions_adddup2(&actions, writer.value, STDOUT_FILENO) &&
        !posix_spawn_file_actions_adddup2(&actions, empty.value, STDERR_FILENO) &&
        !posix_spawnattr_setpgroup(&attributes, 0) &&
        !posix_spawnattr_setflags(&attributes, POSIX_SPAWN_CLOEXEC_DEFAULT | POSIX_SPAWN_SETPGROUP);
    int spawned = configured ? posix_spawn(&child, argv[0], &actions, &attributes, argv.data(), environment) : -1;
    posix_spawn_file_actions_destroy(&actions);
    posix_spawnattr_destroy(&attributes);
    require(!spawned && child > 0, "Platform verifier could not start");
    close(writer.value); writer.value = -1;
    std::string output;
    bool ended = false, closed = false;
    int status = 0;
    try {
        while (!ended || !closed) {
            require(milliseconds() < deadline, "Platform verification timed out");
            char buffer[4096];
            auto count = read(reader.value, buffer, sizeof(buffer));
            if (count > 0) {
                require(output.size() + count <= 65536, "Platform verifier returned excessive data");
                output.append(buffer, count);
            } else if (!count) closed = true;
            else require(errno == EAGAIN || errno == EINTR, "Platform verifier output is unavailable");
            if (!ended) {
                auto observed = waitpid(child, &status, WNOHANG);
                require(observed >= 0 || errno == EINTR, "Platform verifier state is unavailable");
                ended = observed == child;
            }
            if (closed && !ended) {
                timespec pause{0, 10000000}; nanosleep(&pause, nullptr);
            } else if (!closed) {
                pollfd ready{reader.value, POLLIN, 0};
                require(poll(&ready, 1, 10) >= 0 || errno == EINTR, "Platform verifier wait failed");
            }
        }
        require(WIFEXITED(status) && WEXITSTATUS(status) == 0, "Platform verification rejected this application");
    } catch (...) {
        // Only this verifier's unreaped process is terminated; no application or
        // service is involved. Already-observed process IDs are never signalled.
        if (!ended) {
            kill(-child, SIGKILL); kill(child, SIGKILL);
            while (waitpid(child, &status, 0) < 0 && errno == EINTR) {}
        }
        throw;
    }
    return output;
}

std::string read_file(const fs::path &path, std::size_t limit) {
    Descriptor input(open(path.c_str(), O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC));
    struct stat metadata{};
    require(!fstat(input.value, &metadata) && S_ISREG(metadata.st_mode) && metadata.st_nlink == 1 &&
        metadata.st_size > 0 && static_cast<std::uint64_t>(metadata.st_size) <= limit,
        "Application verification metadata is invalid");
    std::string result(metadata.st_size, '\0');
    std::size_t used = 0;
    while (used < result.size()) {
        auto count = read(input.value, result.data() + used, result.size() - used);
        if (count < 0 && errno == EINTR) continue;
        require(count > 0, "Application verification metadata was truncated");
        used += count;
    }
    char extra;
    require(read(input.value, &extra, 1) == 0, "Application verification metadata changed");
    return result;
}

bool unchanged_image(const struct stat &left, const struct stat &right) {
    return left.st_dev == right.st_dev && left.st_ino == right.st_ino && left.st_mode == right.st_mode &&
        left.st_uid == right.st_uid && left.st_gid == right.st_gid && left.st_nlink == right.st_nlink &&
        left.st_size == right.st_size && left.st_mtimespec.tv_sec == right.st_mtimespec.tv_sec &&
        left.st_mtimespec.tv_nsec == right.st_mtimespec.tv_nsec &&
        left.st_ctimespec.tv_sec == right.st_ctimespec.tv_sec && left.st_ctimespec.tv_nsec == right.st_ctimespec.tv_nsec;
}
void validate_image_pins(const ImagePins &pins) {
    require(pins.team.size() == 10 && pins.team.find_first_not_of("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ") == std::string::npos &&
        pins.sha256.size() == 64 && pins.sha256.find_first_not_of("0123456789abcdef") == std::string::npos &&
        pins.size > 0 && pins.size <= 2ULL * 1024 * 1024 * 1024, "Exact image coordinates are required");
}
struct stat image_facts(int descriptor, const ImagePins &pins) {
    struct stat value{};
    require(!fstat(descriptor, &value) && S_ISREG(value.st_mode) && value.st_nlink == 1 &&
        value.st_size > 0 && static_cast<std::uint64_t>(value.st_size) == pins.size,
        "Image input differs from the selected size or file type");
    return value;
}
void stream_image(int input, int output, const ImagePins &pins) {
    brane_sha256 hash; brane_sha256_init(&hash);
    std::array<char, 128 * 1024> buffer{};
    std::uint64_t total = 0;
    auto deadline = milliseconds() + 120000;
    for (;;) {
        require(milliseconds() < deadline, "Image capture timed out");
        auto count = read(input, buffer.data(), buffer.size());
        if (count < 0 && errno == EINTR) continue;
        require(count >= 0, "Image bytes could not be read");
        if (!count) break;
        require(total + static_cast<std::uint64_t>(count) <= pins.size, "Image grew during capture");
        brane_sha256_update(&hash, buffer.data(), static_cast<std::size_t>(count));
        for (ssize_t used = 0; output >= 0 && used < count;) {
            require(milliseconds() < deadline, "Image capture timed out");
            auto written = write(output, buffer.data() + used, static_cast<std::size_t>(count - used));
            if (written < 0 && errno == EINTR) continue;
            require(written > 0, "Image bytes could not be retained");
            used += written;
        }
        total += static_cast<std::uint64_t>(count);
    }
    char digest[65]; brane_sha256_hex(&hash, digest);
    require(total == pins.size && pins.sha256 == digest, "Image bytes differ from the selected release");
}
void verify_image_snapshot(int input, const fs::path &path, const struct stat &before) {
    struct stat after{}, named{};
    require(!fstat(input, &after) && !lstat(path.c_str(), &named) &&
        unchanged_image(before, after) && unchanged_image(before, named), "Image input changed during verification");
}
void capture_image_bytes(const fs::path &source, const fs::path &destination, const ImagePins &pins) {
    validate_image_pins(pins);
    require(source.is_absolute() && source.lexically_normal() == source &&
        fs::canonical(source.parent_path()) == source.parent_path() && destination.is_absolute() &&
        destination.lexically_normal() == destination && !destination.filename().empty(),
        "Image capture requires canonical input and output paths");
    validate_output_parent(destination.parent_path());
    Descriptor input(open(source.c_str(), O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC));
    const auto before = image_facts(input.value, pins);
    Descriptor parent(open(destination.parent_path().c_str(), O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC));
    Descriptor output(openat(parent.value, destination.filename().c_str(),
        O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0600));
    // Failure retains a private partial output. Never reuse or remove an
    // uncertain capture, and never parse the caller's mutable source as a DMG.
    stream_image(input.value, output.value, pins);
    verify_image_snapshot(input.value, source, before);
    require(!fchmod(output.value, 0400) && !fsync(output.value) && !fcntl(output.value, F_FULLFSYNC) &&
        !fsync(parent.value) && !fcntl(parent.value, F_FULLFSYNC), "Image capture durability is unconfirmed");
}
void verify_captured_image(const fs::path &image, const ImagePins &pins) {
    validate_output_parent(image.parent_path());
    Descriptor input(open(image.c_str(), O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC));
    const auto before = image_facts(input.value, pins);
    require(before.st_uid == getuid() && (before.st_mode & 07777) == 0400,
        "Captured image ownership changed");
    stream_image(input.value, -1, pins);
    verify_image_snapshot(input.value, image, before);
}
std::string developer_requirement(const std::string &team, const char *identity) {
    return "=anchor apple generic and certificate 1[field.1.2.840.113635.100.6.2.6] exists and "
        "certificate leaf[field.1.2.840.113635.100.6.1.13] exists and certificate leaf[subject.OU] = \"" + team +
        "\" and identifier \"" + identity + "\"";
}

CFPropertyListRef plist(const std::string &bytes) {
    Property data(CFDataCreate(nullptr, reinterpret_cast<const UInt8 *>(bytes.data()), bytes.size()));
    auto value = CFPropertyListCreateWithData(nullptr, static_cast<CFDataRef>(data.value),
        kCFPropertyListImmutable, nullptr, nullptr);
    require(value, "Application verification plist is invalid");
    if (CFGetTypeID(value) != CFDictionaryGetTypeID()) {
        CFRelease(value); throw std::runtime_error("Application verification requires a dictionary");
    }
    return value;
}
CFTypeRef field(CFTypeRef dictionary, const char *name) {
    require(dictionary && CFGetTypeID(dictionary) == CFDictionaryGetTypeID(), "Verification dictionary is invalid");
    Property key(CFStringCreateWithCString(nullptr, name, kCFStringEncodingUTF8));
    return CFDictionaryGetValue(static_cast<CFDictionaryRef>(dictionary), key.value);
}
bool equals(CFTypeRef value, const std::string &expected) {
    if (!value || CFGetTypeID(value) != CFStringGetTypeID()) return false;
    Property text(CFStringCreateWithBytes(nullptr, reinterpret_cast<const UInt8 *>(expected.data()),
        expected.size(), kCFStringEncodingUTF8, false));
    return CFEqual(value, text.value);
}
std::string mounted_device(const std::string &bytes, const fs::path &mount) {
    Property info(plist(bytes));
    auto entities = field(info.value, "system-entities");
    require(entities && CFGetTypeID(entities) == CFArrayGetTypeID(), "Image mount result is invalid");
    auto list = static_cast<CFArrayRef>(entities);
    const auto count = CFArrayGetCount(list);
    require(count > 0 && count <= 16, "Image mount result has an unsupported volume count");
    std::string device;
    for (CFIndex index = 0; index < count; ++index) {
        auto entity = CFArrayGetValueAtIndex(list, index);
        auto point = field(entity, "mount-point");
        if (!point) continue;
        require(device.empty() && equals(point, mount.string()), "Image mounted outside its selected coordinate");
        auto entry = field(entity, "dev-entry");
        char value[64]{};
        require(entry && CFGetTypeID(entry) == CFStringGetTypeID() &&
            CFStringGetCString(static_cast<CFStringRef>(entry), value, sizeof(value), kCFStringEncodingASCII),
            "Image mount device is unavailable");
        device = value;
        require(equals(entry, device) && device.starts_with("/dev/disk") && device.size() > 9,
            "Image mount device is invalid");
        bool digit = false;
        for (std::size_t part = 9; part < device.size(); ++part) {
            char byte = device[part];
            if (byte >= '0' && byte <= '9') digit = true;
            else { require(byte == 's' && digit, "Image mount device is invalid"); digit = false; }
        }
        require(digit, "Image mount device is invalid");
    }
    require(!device.empty(), "Image did not mount the selected volume");
    return device;
}

// Only the caller's already authenticated image may enter this native OS step.
// Constructor failure retains an unconfirmed mount for inspection. Cleanup is
// explicit and checks the exact observed mount; no destructor force-detaches it.
class MountedImage {
    fs::path point;
    struct stat original{};
    std::string device;
    bool active = false;
public:
    MountedImage(const fs::path &image, const fs::path &mount) : point(mount) {
        require(point.is_absolute() && point.lexically_normal() == point && !point.filename().empty(),
            "Image mount coordinate is invalid");
        validate_output_parent(point.parent_path());
        require(!mkdir(point.c_str(), 0700) && !chmod(point.c_str(), 0700) && !lstat(point.c_str(), &original),
            "Image mount requires a new directory");
        const auto response = command({"/usr/bin/hdiutil", "attach", image.string(), "-readonly", "-nobrowse",
            "-noautoopen", "-owners", "off", "-verify", "-noignorebadchecksums", "-mountpoint", point.string(), "-plist"});
        device = mounted_device(response, point);
        active = true;
        current();
    }
    MountedImage(const MountedImage &) = delete;
    MountedImage &operator=(const MountedImage &) = delete;
    void current() const {
        struct stat facts{};
        struct statfs filesystem{};
        require(active && !lstat(point.c_str(), &facts) && S_ISDIR(facts.st_mode) &&
            facts.st_dev != original.st_dev && !statfs(point.c_str(), &filesystem) && filesystem.f_owner == getuid() &&
            (filesystem.f_flags & (MNT_RDONLY | MNT_IGNORE_OWNERSHIP)) == (MNT_RDONLY | MNT_IGNORE_OWNERSHIP) &&
            point.string() == filesystem.f_mntonname && device == filesystem.f_mntfromname,
            "The exact read-only image mount could not be confirmed");
    }
    void detach() {
        current();
        command({"/usr/bin/hdiutil", "detach", point.string(), "-quiet"});
        struct stat after{};
        require(!lstat(point.c_str(), &after) && S_ISDIR(after.st_mode) &&
            after.st_dev == original.st_dev && after.st_ino == original.st_ino &&
            after.st_uid == original.st_uid && after.st_mode == original.st_mode && fs::is_empty(point),
            "Image detachment could not be confirmed");
        active = false;
    }
};

std::array<unsigned int, 4> version(const std::string &text) {
    std::array<unsigned int, 4> result{};
    std::size_t offset = 0, parts = 0;
    do {
        const auto end = text.find('.', offset);
        const auto value = text.substr(offset, end == std::string::npos ? end : end - offset);
        require(parts < 4 && !value.empty() && value.size() <= 6 &&
            value.find_first_not_of("0123456789") == std::string::npos &&
            (value.size() == 1 || value.front() != '0'), "Invalid macOS release bounds");
        result[parts++] = static_cast<unsigned int>(std::stoul(value));
        if (end == std::string::npos) break;
        offset = end + 1;
    } while (true);
    require(parts >= 2, "Invalid macOS release bounds");
    return result;
}
void validate_pins(const ReleasePins &pins) {
    require(pins.team.size() == 10 && pins.team.find_first_not_of("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ") == std::string::npos &&
        pins.compatibility_sha256.size() == 64 &&
        pins.compatibility_sha256.find_first_not_of("0123456789abcdef") == std::string::npos,
        "Explicit developer and compatibility pins are required");
    require(!pins.version.empty() && pins.version.size() <= 64 &&
        pins.version.find_first_not_of("0123456789.abrc") == std::string::npos &&
        !pins.build.empty() && pins.build.size() <= 4 && pins.build.front() != '0' &&
        pins.build.find_first_not_of("0123456789") == std::string::npos &&
        (pins.architecture == "arm64" || pins.architecture == "x86_64"), "Release coordinates are invalid");
    const auto lower = version(pins.minimum_os);
    require(pins.maximum_os.empty() || lower < version(pins.maximum_os), "Invalid macOS release interval");
}
void host_support(const ReleasePins &pins) {
    utsname host{};
    int arm = 0;
    std::size_t length = sizeof(arm);
    require(!uname(&host), "Native host architecture is unavailable");
    int found = sysctlbyname("hw.optional.arm64", &arm, &length, nullptr, 0);
    require(!found || errno == ENOENT, "Native host architecture is unavailable");
    require(pins.architecture == (!found && arm == 1 ? "arm64" : host.machine),
        "Selected application does not support this architecture");
    char os[64]{};
    length = sizeof(os);
    require(!sysctlbyname("kern.osproductversion", os, &length, nullptr, 0) &&
        length > 1 && length <= sizeof(os) && os[length - 1] == '\0', "Native macOS version is unavailable");
    const auto actual = version(os);
    require(pins.maximum_os.empty() ? pins.minimum_os == os :
        version(pins.minimum_os) <= actual && actual < version(pins.maximum_os),
        "Selected application does not support this macOS version");
}
void coordinates(const fs::path &application, const ReleasePins &pins) {
    Property info(plist(read_file(application / "Contents/Info.plist", 1024 * 1024)));
    const std::vector<std::pair<const char *, std::string>> labels{
        {"CFBundleIdentifier", "ai.branespace.desktop"}, {"CFBundleExecutable", "Branespace"},
        {"CFBundlePackageType", "APPL"}, {"BranespaceReleaseVersion", pins.version},
        {"CFBundleVersion", pins.build}, {"BranespaceArchitecture", pins.architecture},
        {"BranespaceTargetOSVersion", pins.minimum_os}, {"LSMinimumSystemVersion", pins.minimum_os},
        {"BranespaceCompatibilitySHA256", "sha256:" + pins.compatibility_sha256},
    };
    for (const auto &[key, expected] : labels)
        require(equals(field(info.value, key), expected), "Application differs from the selected release");
    if (!pins.maximum_os.empty()) {
        require(equals(field(info.value, "BranespaceRuntimeAdmission"), "bounded-v2") &&
            equals(field(info.value, "BranespaceOSMaximumExclusive"), pins.maximum_os),
            "Application runtime support differs from the selected release");
    } else {
        require(!field(info.value, "BranespaceRuntimeAdmission") && !field(info.value, "BranespaceOSMaximumExclusive"),
            "Legacy release cannot widen runtime support");
    }
    auto record = read_file(application / "Contents/Resources/release/shell-compatibility.json", 16 * 1024 * 1024);
    brane_sha256 hash; brane_sha256_init(&hash); brane_sha256_update(&hash, record.data(), record.size());
    char digest[65]; brane_sha256_hex(&hash, digest);
    require(pins.compatibility_sha256 == digest, "Application compatibility record differs");
}
void notarized_result(const std::string &bytes) {
    Property result(plist(bytes));
    auto verdict = field(result.value, "assessment:verdict");
    require(verdict && CFGetTypeID(verdict) == CFBooleanGetTypeID() && CFBooleanGetValue(static_cast<CFBooleanRef>(verdict)) &&
        equals(field(field(result.value, "assessment:authority"), "assessment:authority:source"), "Notarized Developer ID"),
        "Gatekeeper did not confirm a notarized Developer ID application");
}
void assess(const fs::path &application) {
    require(command({"/usr/sbin/spctl", "--status"}) == "assessments enabled\n", "Gatekeeper must remain enabled");
    notarized_result(command({"/usr/sbin/spctl", "--assess", "--ignore-cache", "--no-cache", "--raw",
        "--type", "execute", application.string()}));
}
}

void authenticate_captured_image(const fs::path &image, const ImagePins &pins) {
    validate_image_pins(pins);
    verify_captured_image(image, pins);
    const auto requirement = developer_requirement(pins.team, "ai.branespace.desktop.diskimage");
    command({"/usr/bin/codesign", "--verify", "--strict", "-R", requirement, image.string()});
    require(command({"/usr/sbin/spctl", "--status"}) == "assessments enabled\n", "Gatekeeper must remain enabled");
    notarized_result(command({"/usr/sbin/spctl", "--assess", "--ignore-cache", "--no-cache", "--raw",
        "--type", "open", "--context", "context:primary-signature", image.string()}));
    verify_captured_image(image, pins);
}

void capture_authenticated_image(const fs::path &source, const fs::path &destination, const ImagePins &pins) {
    capture_image_bytes(source, destination, pins);
    authenticate_captured_image(destination, pins);
}

std::string authenticate_application(const fs::path &application, const ReleasePins &pins) {
    validate_pins(pins);
    host_support(pins);
    const auto before = inspect_tree(application);
    const auto requirement = developer_requirement(pins.team, "ai.branespace.desktop");
    command({"/usr/bin/codesign", "--verify", "--deep", "--strict", "-R", requirement, application.string()});
    coordinates(application, pins);
    assess(application);
    require(inspect_tree(application) == before, "Authenticated application bytes changed");
    return before;
}

std::string stage_authenticated_image(const fs::path &image, const fs::path &candidate,
    const ImagePins &image_pins, const ReleasePins &release_pins) {
    validate_pins(release_pins);
    require(image_pins.team == release_pins.team, "Image and application must use the selected developer");
    host_support(release_pins);
    require(candidate.is_absolute() && candidate.lexically_normal() == candidate && candidate.filename() == "application" &&
        image == candidate.parent_path() / "release.dmg", "Image and candidate must share their retained coordinate");
    validate_output_parent(candidate.parent_path());
    struct stat existing{};
    require(lstat(candidate.c_str(), &existing) && errno == ENOENT, "Candidate output must be new");
    authenticate_captured_image(image, image_pins);
    MountedImage mounted(image, candidate.parent_path() / "mounted");
    std::string digest;
    try {
        const auto source = candidate.parent_path() / "mounted/Branespace.app";
        mounted.current();
        // Root sees the owners recorded in an image even with -owners off.
        // Capture from this authenticated read-only mount into private custody,
        // then verify the complete app after installing the intended ownership.
        capture_image_tree(source, candidate);
        digest = authenticate_application(candidate, release_pins);
        mounted.current();
    } catch (...) { mounted.detach(); throw; }
    mounted.detach();
    return digest;
}
}

int branespace_macos_acquire_update_image(int argc, const char *const *argv) {
    // An ordinary-account data capture only. This entry grants no root package
    // authority, replacement, instance access, or execution of candidate code.
    if (argc != 11 || !argv || !getuid() || getuid() != geteuid() || getgid() != getegid()) return 0;
    for (int index = 0; index < argc; ++index)
        if (!argv[index] || strnlen(argv[index], 4097) > 4096) return 0;
    try {
        namespace files = branespace::package_macos;
        const std::string size(argv[10]);
        if (size.empty() || size.size() > 10 || size.front() == '0' ||
            size.find_first_not_of("0123456789") != std::string::npos) return 0;
        const files::ImagePins image{argv[2], argv[9], std::stoull(size)};
        const files::ReleasePins release{argv[2], argv[3], argv[4], argv[5], argv[6], argv[7], argv[8]};
        const std::filesystem::path workspace(argv[1]);
        files::capture_authenticated_image(argv[0], workspace / "release.dmg", image);
        files::stage_authenticated_image(workspace / "release.dmg", workspace / "application", image, release);
        return 1;
    } catch (const std::exception &) { return 0; }
}
