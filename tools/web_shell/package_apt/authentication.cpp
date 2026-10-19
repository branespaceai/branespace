#include "authentication.hpp"
#include "signature.hpp"
#include "../package_linux/stage_io.hpp"
#include <apt-pkg/cachefile.h>
#include <apt-pkg/configuration.h>
#include <apt-pkg/error.h>
#include <apt-pkg/fileutl.h>
#include <apt-pkg/gpgv.h>
#include <apt-pkg/hashes.h>
#include <apt-pkg/metaindex.h>
#include <apt-pkg/pkgsystem.h>
#include <apt-pkg/sourcelist.h>
#include <apt-pkg/strutl.h>
#include <apt-pkg/tagfile.h>
#include <cctype>
#include <ctime>
#include <set>

namespace branespace::package_apt {
namespace {
using namespace package_linux::stage_io;
constexpr std::uint64_t release_limit = 10 * 1000 * 1000;
constexpr std::uint64_t index_limit = 512 * 1024 * 1024;

struct Captured {
    std::string sha256;
    std::uint64_t size;
};

Captured capture(const fs::path &source, const fs::path &destination, std::uint64_t limit,
        FileFd::CompressMode compression = FileFd::None, bool package_input = false) {
    if (package_input) ancestry(source.parent_path());
    Descriptor input(open(source.c_str(), O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC));
    struct stat before{}, after{};
    require(input.value >= 0 && !fstat(input.value, &before) && S_ISREG(before.st_mode) &&
        before.st_nlink == 1 && before.st_size > 0 && static_cast<std::uint64_t>(before.st_size) <= limit,
        "APT verification input is not one bounded regular file");
    // APT later opens its original pathname, not our verified staging copy.
    // Keep that pathname and inode outside ordinary-user write authority until
    // dpkg reads it. Do not chmod/chown an untrusted local download in place.
    require(!package_input || (before.st_uid == 0 && !(before.st_mode & 0022)),
        "APT package input is writable outside the installation owner; acquire it through the configured repository");
    FileFd decoded;
    require(decoded.OpenDescriptor(dup(input.value), FileFd::ReadOnly, compression, true),
        "APT verification input could not be decoded");
    Descriptor output(destination.empty() ? -1 :
        open(destination.c_str(), O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0600));
    require(destination.empty() || output.value >= 0, "APT verification workspace is not new");
    Hashes hash(Hashes::SHA256SUM);
    std::uint64_t size = 0;
    unsigned char buffer[65536];
    for (;;) {
        unsigned long long count = 0;
        require(decoded.Read(buffer, sizeof(buffer), &count) && count <= limit - size,
            "APT verification input is incomplete or exceeds its bound");
        if (!count) break;
        require(hash.Add(buffer, count) && (output.value < 0 || FileFd::Write(output.value, buffer, count)),
            "APT verification input could not be captured");
        size += count;
    }
    require(decoded.Close() && !fstat(input.value, &after) && unchanged(before, after),
        "APT verification input changed during capture");
    if (output.value >= 0)
        require(!fchmod(output.value, 0444) && !fsync(output.value), "APT verification input could not be retained");
    return {hash.GetHashString(Hashes::SHA256SUM).HashValue(), size};
}

void unique_fields(const pkgTagSection &section) {
    std::set<std::string> fields;
    for (unsigned int i = 0; i < section.Count(); i++) {
        const char *begin, *end;
        section.Get(begin, end, i);
        std::string name(begin, end);
        auto colon = name.find(':');
        require(colon != std::string::npos, "APT metadata field is invalid");
        name.resize(colon);
        for (char &c : name) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
        require(fields.emplace(name).second, "APT metadata repeats a field");
    }
}

void configuration() {
    require(_config->FindDir("Dir") == "/" && _config->Find("RootDir").empty(),
        "Branespace APT verification requires the current system root");
    for (const char *name : {"APT::Get::AllowUnauthenticated", "Acquire::AllowInsecureRepositories",
            "Acquire::AllowWeakRepositories", "Acquire::AllowDowngradeToInsecureRepositories"})
        require(!_config->FindB(name, false), "Branespace refuses disabled APT authentication");
    require(_config->FindB("Acquire::Check-Date", true) && _config->FindB("Acquire::Check-Valid-Until", true),
        "Branespace requires APT date and expiry checks");
    require(_config->FindVector("Acquire::gpgv::Options").empty(),
        "Branespace requires native APT verifier policy without command options");
}

std::string scoped_keys(const std::string &selected, const fs::path &workspace) {
    require(text(selected, 8192), "Branespace requires repository-scoped Signed-By key files");
    std::string result;
    unsigned int count = 0;
    for (const auto &key : VectorizeString(selected, ',')) {
        std::string item = key;
        if (key.starts_with('/')) {
            const fs::path path(key);
            ancestry(path.parent_path());
            struct stat value{};
            require(!lstat(path.c_str(), &value) && S_ISREG(value.st_mode) && value.st_uid == 0 &&
                !(value.st_mode & 0022) && (path.extension() == ".gpg" || path.extension() == ".asc"),
                "APT signing key is not protected by the installation owner");
            require(++count <= 8, "APT signing-key selection is too large");
            const auto captured = workspace / ("key-" + std::to_string(count) + path.extension().string());
            capture(path, captured, 1024 * 1024);
            item = captured.string();
        } else {
            auto fingerprint = key;
            if (fingerprint.ends_with('!')) fingerprint.pop_back();
            require((fingerprint.size() == 40 || fingerprint.size() == 64) &&
                fingerprint.find_first_not_of("0123456789ABCDEF") == std::string::npos,
                "APT signing-key fingerprint is invalid");
        }
        if (!result.empty()) result += ',';
        result += item;
    }
    require(count > 0, "Branespace refuses implicit global APT signing keys");
    return result;
}

void expiry(metaIndex &source, const fs::path &inrelease, const fs::path &workspace) {
    const auto content = workspace / "Release";
    FileFd output;
    require(output.Open(content.string(), FileFd::WriteOnly | FileFd::Create | FileFd::Exclusive, 0600) &&
        SplitClearSignedFile(inrelease.string(), &output, nullptr, nullptr) && output.Sync() && output.Close(),
        "APT signed Release content is unavailable");
    FileFd input(content.string(), FileFd::ReadOnly);
    pkgTagFile records(&input);
    pkgTagSection record;
    require(records.Step(record), "APT signed Release record is missing");
    unique_fields(record);
    time_t issued{}, expires{}, now = time(nullptr);
    require(RFC1123StrToTime(record.FindS("Date"), issued) &&
        RFC1123StrToTime(record.FindS("Valid-Until"), expires) && issued > 0 &&
        expires > issued && expires >= now && issued <= now + 10,
        "APT signed metadata is expired, future-dated or missing its explicit validity interval");
    require(!records.Step(record) && !_error->PendingError(), "APT Release contains additional or invalid records");
    std::string error;
    require(source.Load(inrelease.string(), &error) && source.GetDate() == issued &&
        source.GetValidUntil() > 0 && source.GetValidUntil() >= now &&
        source.GetNotBefore() > 0 && source.GetNotBefore() <= now,
        "APT native date or expiry admission did not succeed");
}

void package_record(const Candidate &selected, const Captured &package, const fs::path &path) {
    FileFd input(path.string(), FileFd::ReadOnly);
    pkgTagFile records(&input);
    pkgTagSection record;
    unsigned int matches = 0;
    while (records.Step(record)) {
        if (record.Find("Package") != selected.name || record.Find("Version") != selected.version ||
            record.Find("Architecture") != selected.architecture) continue;
        unique_fields(record);
        const fs::path filename(record.FindS("Filename"));
        require(++matches == 1 && record.Find("SHA256") == package.sha256 &&
            record.FindULL("Size", 0) == package.size && text(filename.string()) &&
            !filename.is_absolute() && filename.lexically_normal() == filename && *filename.begin() != "..",
            "APT authenticated package record is ambiguous or differs from the selected bytes");
    }
    require(matches == 1 && !_error->PendingError(), "Selected DEB is absent from the authenticated package index");
}

void authenticate_index(metaIndex &source, const IndexTarget &target, const fs::path &release,
        const Candidate &selected, const Captured &package, const fs::path &workspace) {
    require(source.GetTrusted() != metaIndex::TRI_YES && source.IsTrusted() &&
        !target.OptionBool(IndexTarget::ALLOW_INSECURE) && !target.OptionBool(IndexTarget::ALLOW_WEAK) &&
        !target.OptionBool(IndexTarget::ALLOW_DOWNGRADE_TO_INSECURE),
        "Branespace refuses unverified or implicitly trusted APT repositories");
    require(release.filename().string().ends_with("_InRelease"),
        "Branespace requires the configured repository's signed InRelease");
    const auto signed_by = scoped_keys(source.GetSignedBy(), workspace);
    const auto inrelease = workspace / "InRelease";
    capture(release, inrelease, release_limit);
    verify_release_signature(inrelease, signed_by);
    expiry(source, inrelease, workspace);
    const auto sum = source.Lookup(target.MetaKey);
    require(sum && sum->Hashes.find("SHA256") && sum->Size > 0 && sum->Size <= index_limit,
        "APT signed metadata does not authenticate this package index");
    const fs::path index = target.Option(IndexTarget::EXISTING_FILENAME);
    FileFd::CompressMode compression = FileFd::None;
    if (index.extension() == ".lz4") compression = FileFd::Lz4;
    else if (index.extension() == ".gz") compression = FileFd::Gzip;
    else if (index.extension() == ".xz") compression = FileFd::Xz;
    else if (index.extension() == ".zst") compression = FileFd::Zstd;
    else require(index.filename().string().ends_with("_Packages"), "APT index compression is unsupported");
    const auto captured = workspace / "Packages";
    const auto bytes = capture(index, captured, index_limit, compression);
    require(bytes.sha256 == sum->Hashes.find("SHA256")->HashValue() && bytes.size == sum->Size,
        "APT package index differs from its signed Release");
    package_record(selected, package, captured);
}
}

std::string authenticate_deb(const Candidate &selected, const fs::path &workspace) {
    require(getuid() == 0 && geteuid() == 0 && getgid() == getegid(), "APT acquisition requires its native installation owner");
    require((selected.name == "branespace" || selected.name == "branespace-rd") && text(selected.version, 256) &&
        (selected.architecture == "arm64" || selected.architecture == "amd64") &&
        selected.package.is_absolute() && text(selected.package.string()) &&
        workspace.is_absolute() && workspace.lexically_normal() == workspace,
        "APT acquisition requires exact supported package coordinates");
    configuration();
    ancestry(workspace.parent_path());
    require(!mkdir(workspace.c_str(), 0755) && !chmod(workspace.c_str(), 0755), "APT verification workspace is not new");
    require(pkgInitSystem(*_config, _system), "APT native system state is unavailable");
    pkgCacheFile cache_file;
    require(cache_file.ReadOnlyOpen(), "APT package cache is unavailable; refresh the configured repository");
    auto &cache = *cache_file.GetPkgCache();
    auto &sources = *cache_file.GetSourceList();
    const auto package = capture(selected.package, {}, maximum_bytes, FileFd::None, true);
    auto found = cache.FindPkg(selected.name, selected.architecture);
    require(!found.end(), "Selected DEB has no configured APT repository record");
    pkgRecords records(cache);
    for (auto version = found.VersionList(); !version.end(); ++version) {
        if (version.VerStr() != selected.version) continue;
        for (auto row = version.FileList(); !row.end(); ++row) {
            const auto hashes = records.Lookup(row).Hashes();
            if (!hashes.find("SHA256") || hashes.find("SHA256")->HashValue() != package.sha256) continue;
            const auto file = row.File();
            if (file.ReleaseFile().end() || !file.FileName() || !file.ReleaseFile().FileName()) continue;
            for (auto *source : sources) {
                if (source->FindInCache(cache, false) != file.ReleaseFile()) continue;
                for (const auto &target : source->GetIndexTargets()) {
                    if (target.Option(IndexTarget::CREATED_BY) != "Packages" ||
                        target.Option(IndexTarget::ARCHITECTURE) != selected.architecture ||
                        target.Option(IndexTarget::EXISTING_FILENAME) != file.FileName()) continue;
                    authenticate_index(*source, target, file.ReleaseFile().FileName(), selected, package, workspace);
                    return package.sha256;
                }
            }
        }
    }
    throw std::runtime_error("Selected DEB is not the exact package in the configured authenticated APT index");
}
}
