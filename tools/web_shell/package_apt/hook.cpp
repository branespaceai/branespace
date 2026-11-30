// Installed native APT hooks. Root handles public package bytes and the native
// coordinator; private instance/storage authority remains with each OS user.
#include "authentication.hpp"
#include "bridge.hpp"
#include "deb_stage.hpp"
#include "installed.hpp"
#include "protocol.hpp"
#include "../package_linux/stage_io.hpp"
#include <apt-pkg/configuration.h>
#include <iostream>
#include <sys/random.h>
#include <sys/utsname.h>

#ifndef BRANE_PACKAGE_NAME
#define BRANE_PACKAGE_NAME "branespace-rd"
#endif

namespace {
using namespace branespace::package_linux::stage_io;
using branespace::package_linux::ManagerSession;
namespace apt = branespace::package_apt;
const std::string package_name{BRANE_PACKAGE_NAME};
const fs::path application = fs::path("/opt") / package_name;
const fs::path candidates = fs::path("/var/lib") / package_name / "package-candidates";
bool removing = false;

void directory(const fs::path &path, bool create = false) {
    if (create) {
        if (!mkdir(path.c_str(), 0755)) require(!chmod(path.c_str(), 0755), "APT workspace permissions could not be set");
        else require(errno == EEXIST, "APT workspace could not be created");
    }
    ancestry(path);
    struct stat value{};
    require(!lstat(path.c_str(), &value) && (value.st_mode & 07777) == 0755,
        "APT workspace is not a protected shared directory");
}

std::string identifier() {
    unsigned char bytes[16];
    std::size_t used = 0;
    while (used < sizeof(bytes)) {
        ssize_t count = getrandom(bytes + used, sizeof(bytes) - used, 0);
        if (count < 0 && errno == EINTR) continue;
        require(count > 0, "APT update identity could not be generated");
        used += static_cast<std::size_t>(count);
    }
    bytes[6] = (bytes[6] & 15) | 64; bytes[8] = (bytes[8] & 63) | 128;
    const char *hex = "0123456789abcdef";
    std::string result;
    for (std::size_t i = 0; i < sizeof(bytes); i++) {
        if (i == 4 || i == 6 || i == 8 || i == 10) result += '-';
        result += hex[bytes[i] >> 4]; result += hex[bytes[i] & 15];
    }
    return result;
}

void ordinary_transaction(const std::string &architecture) {
    std::error_code path_error;
    const auto dpkg = fs::canonical(_config->FindFile("Dir::Bin::dpkg"), path_error);
    require(_config->FindDir("Dir") == "/" && _config->Find("RootDir").empty() &&
        _config->FindDir("DPkg::Chroot-Directory", "/") == "/" &&
        _config->FindFile("Dir::State::status") == "/var/lib/dpkg/status" &&
        !path_error && dpkg == "/usr/bin/dpkg" &&
        !_config->FindB("Debug::NoLocking", false) && !_config->FindB("Debug::pkgDPkgPM", false),
        "Branespace requires an ordinary APT/dpkg transaction in the current system root");
    for (const auto &option : _config->FindVector("DPkg::Options"))
        require(option == "--force-confdef" || option == "--force-confold" || option == "--force-confnew",
            "Branespace refuses dpkg options that change ordinary replacement or durability");
    utsname host{};
    require(!uname(&host) && ((architecture == "arm64" && std::string(host.machine) == "aarch64") ||
        (architecture == "amd64" && std::string(host.machine) == "x86_64")),
        "Branespace APT package architecture differs from this host");
}

void prepare() {
    const auto transaction = apt::read_transaction(std::cin, package_name);
    if (!transaction) return;
    std::visit([](const auto &package) { ordinary_transaction(package.architecture); }, transaction->package);
    if (const auto removed = std::get_if<apt::RemovedPackage>(&transaction->package)) {
        require(!std::getenv(reviewed_update_variable), "A reviewed Branespace update cannot remove the package");
        removing = true;
        apt::prepare_removal(application, *removed, identifier());
        return;
    }
    const auto &selected = std::get<apt::Candidate>(transaction->package);
    const auto marker = application.parent_path() / ("." + package_name + ".branespace-update-pending");
    bool initial = !fs::exists(fs::symlink_status(application)) && !fs::exists(fs::symlink_status(marker));
    if (initial) {
        require(!std::getenv(reviewed_update_variable), "A reviewed Branespace update requires its installed application");
        require(transaction->previous_version == "-", "Installed Branespace files are missing; inspect package recovery state");
        for (const char *suffix : {".branespace-consumers", ".branespace-package-updates"})
            require(!fs::exists(fs::symlink_status(application.parent_path() / ("." + package_name + suffix))),
                "Branespace has retained registrations; inspect them before reinstalling");
    }
    directory("/var"); directory("/var/lib");
    directory(candidates.parent_path(), true); directory(candidates, true);
    const auto pending = ManagerSession::pending(application, candidates, "apt");
    const auto id = identifier();
    const auto sha256 = apt::authenticate_deb(selected, candidates / (id + ".authentication"));
    const auto staged = apt::stage_deb({selected.package, candidates / id, sha256,
        selected.name, selected.version, selected.architecture, BRANE_APT_DISTRIBUTION});
    require(staged.apt_integration, "Selected Branespace package is missing its native APT integration");
    require_reviewed_candidate(application, staged.application, "apt", selected.name, selected.version, sha256);
    if (initial) return;  // Initial package postinst owns registry creation only.
    if (pending) {
        apt::verify_retained_deb(pending->candidate.parent_path(), sha256);
        require(staged.application_sha256 == pending->candidate_sha256, "APT retry differs from the interrupted candidate");
        apt::restore(application, *pending);
    } else {
        require(transaction->previous_version != "-", "APT has no previous installed Branespace package");
        apt::prepare(application, staged.application, id, staged.application_sha256);
    }
}

void complete() {
    // Only APT::Install::Post-Invoke-Success calls this entrypoint. Dpkg's
    // unconditional Post-Invoke also runs after a failed same-version reinstall,
    // when the old files and configured version can still match the candidate.
    const auto pending = ManagerSession::pending(application, candidates, "apt");
    if (!pending || !apt::owns(pending->candidate)) return;
    apt::verify_deb_installation(pending->candidate, package_name);
    apt::complete(pending->candidate);
}
}

int main(int argc, char **argv) {
    try {
        require(getuid() == 0 && geteuid() == 0 && getgid() == getegid() && argc == 2 &&
            (package_name == "branespace" || package_name == "branespace-rd"),
            "Branespace APT hooks require their native installation owner");
        if (std::string(argv[1]) == "pre") prepare();
        else if (std::string(argv[1]) == "post") complete();
        else if (std::string(argv[1]) == "post-remove") {
            removing = true;
            apt::complete_removal(application);
        }
        else throw std::runtime_error("Unsupported Branespace APT hook phase");
        return 0;
    } catch (const std::exception &error) {
        std::cerr << "Branespace APT operation stopped: ";
        if (dynamic_cast<const fs::filesystem_error *>(&error))
            std::cerr << "Required package filesystem evidence is unavailable\n";
        else std::cerr << error.what() << '\n';
        // Fixed recovery guidance; never echo native configuration, credentials
        // or private instance diagnostics. A failed exchange is never replayed.
        const auto marker = application.parent_path() / ("." + package_name + ".branespace-update-pending");
        std::error_code ignored;
        if (removing && !fs::exists(fs::symlink_status(marker, ignored)))
            std::cerr << "Package removal was postponed. Let active work finish. If an affected account reports "
                "interrupted background startup removal, open Branespace in that account and choose "
                "Finish disabling background startup for that instance. Then retry apt-get remove. "
                "Instance data has been retained.\n";
        else if (removing)
            std::cerr << "Removal is incomplete. If the package remains installed, retry the same explicit apt-get remove. "
                "Otherwise inspect any remaining application files, then run as administrator: /var/lib/"
                << package_name << "/package-removal-recovery/BranespacePackageGuard --branespace-finish-package-removal. "
                "This verifies completion without deleting files or instance data.\n";
        else if (fs::exists(fs::symlink_status(marker, ignored)))
            std::cerr << "Retry the same explicit package version with apt-get install --reinstall. "
                "Keep the retained update state for inspection if it still fails.\n";
        else if (argc == 2 && std::string(argv[1]) == "post")
            std::cerr << "Use Repair interrupted update in Branespace's desktop controls for unfinished accounts.\n";
        return 75;
    }
}
