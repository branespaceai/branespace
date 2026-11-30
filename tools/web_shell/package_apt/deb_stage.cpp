#include "deb_stage.hpp"
#include "../package_linux/stage_io.hpp"
#include "../linux/fingerprint.h"
#include <archive.h>
#include <archive_entry.h>
#include <apt-pkg/fileutl.h>
#include <apt-pkg/tagfile.h>
#include <cctype>
#include <map>
#include <set>
#include <vector>

namespace branespace::package_apt {
namespace {
using namespace package_linux::stage_io;

enum class Type { file, directory, link };

struct Reader {
    struct archive *value{archive_read_new()};
    ~Reader() { if (value) archive_read_free(value); }
};

struct Entry {
    fs::path destination;
    std::string link;
    Type type;
    unsigned long mode;
    unsigned long long size;
    bool application;
};

std::string path_name(archive_entry *item) {
    auto raw = archive_entry_pathname(item);
    require(raw && text(raw), "DEB entry name is invalid");
    std::string name(raw);
    if (name.starts_with("./")) name.erase(0, 2);
    if (archive_entry_filetype(item) == AE_IFDIR && name.ends_with('/')) name.pop_back();
    if (name.empty()) name = ".";
    fs::path path(name);
    require(!path.is_absolute() && path.lexically_normal() == path &&
        *path.begin() != "..", "DEB contains an indirect path");
    return name;
}

class Stream final {
    const DebStageRequest &request;
    const bool control;
    std::uint64_t total{};
    std::vector<fs::path> directories;
public:
    std::map<std::string, Entry> entries;
    Stream(const DebStageRequest &selected, bool metadata) : request(selected), control(metadata) {}

    void consume(struct archive *reader, archive_entry *item) {
        auto name = path_name(item);
        const auto mode = archive_entry_perm(item);
        const auto kind = archive_entry_filetype(item);
        const auto length = archive_entry_size(item);
        require(archive_entry_uid(item) == 0 && archive_entry_gid(item) == 0 && length >= 0 &&
            !archive_entry_hardlink(item) && !archive_entry_sparse_count(item) &&
            !archive_entry_xattr_count(item) &&
            ((kind == AE_IFREG && (mode == 0644 || mode == 0755)) ||
             (kind == AE_IFDIR && mode == 0755 && length == 0) ||
             (kind == AE_IFLNK && mode == 0777 && length == 0)),
            "DEB entry has unsupported ownership, type or permissions");
        const auto size = static_cast<std::uint64_t>(length);
        const Type type = kind == AE_IFREG ? Type::file : kind == AE_IFDIR ? Type::directory : Type::link;
        require(size <= maximum_bytes - total && entries.size() < maximum_entries,
            "DEB payload exceeds the distribution package bound");
        total += size;
        const char *link = archive_entry_symlink(item);
        Entry entry{{}, link ? link : "", type, mode, size, false};
        fs::path path(name);
        const fs::path installed = fs::path("opt") / request.name;
        if (control) {
            const std::set<std::string> names{"control", "md5sums", "preinst", "postinst", "prerm", "postrm"};
            require(name == "." ? type == Type::directory :
                names.contains(name) && type == Type::file &&
                size <= (name == "md5sums" ? 16 * 1024 * 1024 : 65536),
                "DEB contains unsupported maintainer metadata");
            if (name != ".") entry.destination = request.workspace / "control-metadata" / name;
        } else if ((entry.application = below(path, installed))) {
            entry.destination = name == installed ? request.workspace / "application" :
                request.workspace / "application" / path.lexically_relative(installed);
            if (type == Type::link)
                require(text(entry.link) && !fs::path(entry.link).is_absolute() &&
                    below((path.parent_path() / entry.link).lexically_normal(), installed),
                    "DEB application link escapes its package");
        } else if (name == "usr/bin/" + request.name) {
            require(type == Type::link && entry.link == "/opt/" + request.name + "/bin/branespace",
                "DEB command does not name its native launcher");
        } else if (name == "usr/share/applications/" + request.name + ".desktop") {
            require(type == Type::file && mode == 0644 && size <= 65536,
                "DEB desktop entry is invalid");
            entry.destination = request.workspace / "desktop-entry";
        } else if (name == "usr/libexec/" + request.name + "-apt") {
            require(type == Type::file && mode == 0755 && size > 0 && size <= 16 * 1024 * 1024,
                "DEB native APT hook is invalid");
            entry.destination = request.workspace / "apt-hook";
        } else if (name == "etc/apt/apt.conf.d/60" + request.name) {
            require(type == Type::file && mode == 0644 && size > 0 && size <= 4096,
                "DEB APT configuration is invalid");
            entry.destination = request.workspace / "apt-configuration";
        } else {
            const std::set<std::string> parents{".", "opt", "usr", "usr/bin", "usr/share",
                "usr/share/applications", "usr/libexec", "etc", "etc/apt", "etc/apt/apt.conf.d"};
            require(parents.contains(name) && type == Type::directory,
                "DEB contains an unrelated installation path");
        }
        require(entries.emplace(name, entry).second, "DEB contains repeated paths");
        if (entry.application && path != installed) {
            auto parent = entries.find(path.parent_path().string());
            require(parent != entries.end() && parent->second.type == Type::directory,
                "DEB application parent is not a declared directory");
        }
        if (entry.destination.empty()) return;
        if (type == Type::directory) {
            require(!mkdir(entry.destination.c_str(), 0755) && !chmod(entry.destination.c_str(), 0755),
                "DEB application directory could not be staged");
            directories.push_back(entry.destination);
        } else if (type == Type::file) {
            Descriptor output(open(entry.destination.c_str(), O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0600));
            require(output.value >= 0, "DEB file could not be staged");
            unsigned char buffer[65536];
            std::uint64_t written = 0;
            for (;;) {
                const auto count = archive_read_data(reader, buffer, sizeof(buffer));
                require(count >= 0 && static_cast<std::uint64_t>(count) <= size - written,
                    "DEB content differs from its declared extent");
                if (!count) break;
                require(FileFd::Write(output.value, buffer, count), "DEB file could not be written");
                written += count;
            }
            require(written == size && !fchmod(output.value, entry.application ? mode : 0600) && !fsync(output.value),
                "DEB content is incomplete or could not be retained");
        }
    }

    void finish() {
        // Every regular file is closed before any archive symlink is created.
        for (const auto &[name, entry] : entries)
            if (entry.application && entry.type == Type::link)
                require(!symlink(entry.link.c_str(), entry.destination.c_str()), "DEB link could not be staged");
        for (auto path = directories.rbegin(); path != directories.rend(); ++path) {
            Descriptor directory(open(path->c_str(), O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC));
            require(directory.value >= 0 && !fsync(directory.value), "DEB directory could not be retained");
        }
    }
};

// APT's tar reader omits ustar prefixes and ignores unknown header types. Use
// libarchive's effective paths, restricted to dpkg's supported tar formats.
// The callback prevents decompression from consuming an adjacent AR member.
void read_tar(struct archive *package, const std::string &name, std::uint64_t size, Stream &stream) {
    struct Input {
        struct archive *package;
        std::uint64_t remaining;
        unsigned char bytes[65536];
        static la_ssize_t read(struct archive *reader, void *context, const void **buffer) {
            auto &input = *static_cast<Input *>(context);
            if (!input.remaining) return 0;
            const auto count = archive_read_data(input.package, input.bytes,
                std::min<std::uint64_t>(sizeof(input.bytes), input.remaining));
            if (count <= 0) { archive_set_error(reader, EIO, "Incomplete DEB member"); return -1; }
            input.remaining -= count; *buffer = input.bytes;
            return count;
        }
    } input{package, size, {}};
    Reader reader;
    require(reader.value && archive_read_support_format_tar(reader.value) == ARCHIVE_OK,
        "Native DEB tar reader is unavailable");
    int filter = ARCHIVE_FILTER_NONE, supported = ARCHIVE_OK;
    if (name.ends_with(".gz")) {
        filter = ARCHIVE_FILTER_GZIP; supported = archive_read_support_filter_gzip(reader.value);
    } else if (name.ends_with(".xz")) {
        filter = ARCHIVE_FILTER_XZ; supported = archive_read_support_filter_xz(reader.value);
    } else if (name.ends_with(".zst")) {
        filter = ARCHIVE_FILTER_ZSTD; supported = archive_read_support_filter_zstd(reader.value);
    }
    require(supported == ARCHIVE_OK &&
        archive_read_open(reader.value, &input, nullptr, Input::read, nullptr) == ARCHIVE_OK &&
        archive_filter_code(reader.value, 0) == filter, "DEB compressed member is invalid");
    for (;;) {
        archive_entry *entry{};
        int status = archive_read_next_header(reader.value, &entry);
        if (status == ARCHIVE_EOF) break;
        const auto format = archive_format(reader.value);
        require(status == ARCHIVE_OK && (format == ARCHIVE_FORMAT_TAR || format == ARCHIVE_FORMAT_TAR_USTAR ||
            format == ARCHIVE_FORMAT_TAR_GNUTAR), "DEB tar format is unsupported or incomplete");
        stream.consume(reader.value, entry);
    }
    require(archive_read_close(reader.value) == ARCHIVE_OK, "DEB tar reader could not finish");
    stream.finish();
}

std::string small_file(const fs::path &path, std::size_t limit) {
    Descriptor fd(open(path.c_str(), O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC));
    struct stat value{};
    require(fd.value >= 0 && !fstat(fd.value, &value) && S_ISREG(value.st_mode) && value.st_size > 0 &&
        static_cast<std::uint64_t>(value.st_size) <= limit, "DEB metadata file is invalid");
    std::string raw(value.st_size, '\0');
    require(FileFd::Read(fd.value, raw.data(), raw.size()), "DEB metadata is incomplete");
    return raw;
}

void coordinates(const DebStageRequest &request) {
    auto raw = small_file(request.workspace / "control-metadata/control", 65536) + "\n\n";
    pkgTagSection section;
    require(section.Scan(raw.data(), raw.size()), "DEB control record is invalid");
    require(std::all_of(raw.begin() + section.size(), raw.end(), [](char c) { return c == '\n'; }),
        "DEB contains additional control records");
    std::set<std::string> fields;
    for (unsigned int i = 0; i < section.Count(); i++) {
        const char *begin, *end;
        section.Get(begin, end, i);
        std::string field(begin, end);
        auto colon = field.find(':');
        require(colon != std::string::npos, "DEB control field is invalid");
        field.resize(colon);
        for (char &c : field) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
        require(fields.emplace(field).second, "DEB repeats a control field");
    }
    require(section.Find("Package") == request.name && section.Find("Version") == request.version &&
        section.Find("Architecture") == request.architecture && !section.Exists("Multi-Arch") &&
        !section.Exists("Essential"), "DEB identity differs from its selected transaction");
    require(!request.distribution.empty() &&
        section.Find("X-Branespace-APT-Distribution") == request.distribution,
        "DEB distribution differs from its native APT installation");
}
}

std::string hook_configuration(const std::string &name) {
    require(name == "branespace" || name == "branespace-rd", "Unsupported APT package identity");
    const auto command = "/usr/libexec/" + name + "-apt";
    const auto retirement = "/usr/libexec/" + name + "-apt-retirement/post";
    return "DPkg::Pre-Install-Pkgs { \"" + command + " pre\"; };\n" +
        "DPkg::Tools::Options::" + command + "::Version \"3\";\n" +
        "DPkg::Tools::Options::" + command + "::InfoFD \"0\";\n" +
        "APT::Install::Post-Invoke-Success { \"if test -x " + command + "; then " + command +
        " post; else " + retirement + " post-remove; fi\"; };\n";
}

DebStageResult stage_deb(const DebStageRequest &request) {
    require(getuid() == 0 && geteuid() == 0 && getgid() == getegid(), "DEB staging requires its native installation owner");
    require((request.name == "branespace" || request.name == "branespace-rd") &&
        (request.architecture == "arm64" || request.architecture == "amd64") && text(request.version, 256) &&
        request.sha256.size() == 64 && request.sha256.find_first_not_of("0123456789abcdef") == std::string::npos,
        "DEB staging requires exact supported coordinates");
    const fs::path installed = fs::path("/opt") / request.name;
    require(request.package.is_absolute() && text(request.package.string()) &&
        request.workspace.is_absolute() && text(request.workspace.string()) &&
        request.workspace.lexically_normal() == request.workspace && request.workspace.filename() != "." &&
        !below(request.workspace, installed) && !below(installed, request.workspace), "Choose a separate new DEB workspace");
    ancestry(request.workspace.parent_path());
    require(!mkdir(request.workspace.c_str(), 0700), "DEB workspace is not new");
    Descriptor workspace(open(request.workspace.c_str(), O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC));
    require(workspace.value >= 0 && !fchmod(workspace.value, 0700), "DEB workspace is unavailable");
    Descriptor package(openat(workspace.value, "package.deb", O_RDWR | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0600));
    require(package.value >= 0, "DEB capture could not be created");
    capture_package(request.package, request.sha256, package.value);
    const auto metadata = request.workspace / "control-metadata";
    require(!mkdir(metadata.c_str(), 0700), "DEB metadata directory could not be created");
    Reader reader;
    require(reader.value && archive_read_support_format_ar(reader.value) == ARCHIVE_OK &&
        archive_read_open_fd(reader.value, package.value, 65536) == ARCHIVE_OK,
        "DEB capture could not be opened");
    Stream contents(request, false);
    archive_entry *member{};
    for (const char *expected : {"debian-binary", "control.tar", "data.tar"}) {
        require(archive_read_next_header(reader.value, &member) == ARCHIVE_OK &&
            archive_entry_filetype(member) == AE_IFREG && !archive_entry_hardlink(member) &&
            archive_entry_pathname(member), "DEB AR members are incomplete or invalid");
        std::string name = archive_entry_pathname(member);
        const auto size = archive_entry_size(member);
        require(size > 0 && static_cast<std::uint64_t>(size) <= maximum_bytes, "DEB AR member extent is invalid");
        if (std::string(expected) == "debian-binary") {
            char raw[4];
            require(name == expected && size == 4 && archive_read_data(reader.value, raw, 4) == 4 &&
                !memcmp(raw, "2.0\n", 4), "DEB format is unsupported");
        } else {
            require(name == expected || name == std::string(expected) + ".gz" ||
                name == std::string(expected) + ".xz" || name == std::string(expected) + ".zst",
                "DEB AR member order, name or compression is unsupported");
            if (std::string(expected) == "control.tar") {
                Stream control(request, true);
                read_tar(reader.value, name, size, control);
                coordinates(request);
            } else read_tar(reader.value, name, size, contents);
        }
    }
    require(archive_read_next_header(reader.value, &member) == ARCHIVE_EOF &&
        archive_read_close(reader.value) == ARCHIVE_OK, "DEB contains incomplete or extra AR members");
    for (const char *name : {"bin/branespace", "bin/branespace-desktop"}) {
        auto found = contents.entries.find("opt/" + request.name + '/' + name);
        require(found != contents.entries.end() && found->second.type == Type::file &&
            found->second.mode == 0755, "DEB native launcher is missing");
    }
    const bool integration = contents.entries.contains("usr/libexec/" + request.name + "-apt");
    require(integration == contents.entries.contains("etc/apt/apt.conf.d/60" + request.name),
        "DEB APT integration is incomplete");
    if (integration)
        require(small_file(request.workspace / "apt-configuration", 4096) == hook_configuration(request.name),
            "DEB APT configuration differs from its fixed integration");
    char digest[65];
    const auto application = request.workspace / "application";
    require(branespace_linux_fingerprint(application.c_str(), digest), "DEB application failed native integrity inspection");
    Descriptor control_directory(open(metadata.c_str(), O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC));
    require(control_directory.value >= 0 && !fsync(control_directory.value) &&
        !fchmod(workspace.value, 0755) && !fsync(workspace.value), "DEB workspace could not be published");
    Descriptor parent(open(request.workspace.parent_path().c_str(), O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC));
    require(parent.value >= 0 && !fsync(parent.value), "DEB workspace namespace could not be retained");
    return {application, digest, integration};
}
}
