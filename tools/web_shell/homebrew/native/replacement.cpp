#include "replacement.h"
#include "files.hpp"
#include "authentication.hpp"
#include "handoff.hpp"
#include "../../package_linux/manager_session.hpp"
extern "C" {
#include "../../native/update_custody.h"
#include "../../package_retirement/recovery_files.h"
#include "../../package_linux/consumer_registry.h"
}
#include <cerrno>
#include <cstring>
#include <cstdlib>
#include <iostream>
#include <limits.h>
#include <mach-o/dyld.h>
#include <pthread.h>
#include <stdexcept>
#include <sys/stat.h>
#include <unistd.h>

namespace {
namespace fs = std::filesystem;
namespace files = branespace::package_macos;
using branespace::package_linux::ManagerSession;

void require(bool value, const char *message) {
    if (!value) throw std::runtime_error(message);
}
bool digest(const std::string &value) {
    return value.size() == 64 && value.find_first_not_of("0123456789abcdef") == std::string::npos;
}
bool identifier(const std::string &value) {
    if (value.size() != 36) return false;
    for (size_t index = 0; index < value.size(); index++) {
        auto byte = value[index];
        if (index == 8 || index == 13 || index == 18 || index == 23) { if (byte != '-') return false; }
        else if (!((byte >= 'a' && byte <= 'f') || (byte >= '0' && byte <= '9'))) return false;
    }
    return true;
}
void application_path(const fs::path &application) {
    require(application.is_absolute() && application.lexically_normal() == application &&
        (application.filename() == "Branespace.app" || application.filename() == "Branespace-rd.app") &&
        branespace_removal_root_path(application.parent_path().c_str()), "Invalid shared application path");
}
void retained_entry(const fs::path &application, const fs::path &candidate, const fs::path &replacement) {
    char image[PATH_MAX], canonical[PATH_MAX];
    uint32_t capacity = sizeof(image);
    require(!_NSGetExecutablePath(image, &capacity) && realpath(image, canonical) && !strcmp(image, canonical),
        "Native installer image is unavailable");
    for (const auto &tree : {application, candidate, replacement}) {
        const auto prefix = tree.string() + '/';
        require(std::string(image).find(prefix) != 0, "Retain the native installer outside application trees");
    }
}
fs::path replacement_path(const fs::path &candidate, const std::string &update) {
    require(identifier(update) && candidate.filename() == "application" &&
        candidate.parent_path().filename() == update && branespace_removal_root_path(candidate.c_str()),
        "Candidate must be retained at its exact update coordinate");
    return candidate.parent_path() / "replacement.app";
}

void image(const fs::path &source, const fs::path &destination, const char *team,
    const char *sha256, const std::string &size) {
    require(destination.is_absolute() && destination.lexically_normal() == destination &&
        destination.filename() == "release.dmg" && identifier(destination.parent_path().filename().string()) &&
        branespace_removal_root_path(destination.parent_path().c_str()), "Image capture requires a protected coordinate");
    require(!size.empty() && size.size() <= 10 && size.front() != '0' &&
        size.find_first_not_of("0123456789") == std::string::npos, "An exact image size is required");
    const files::ImagePins pins{team, sha256, std::stoull(size)};
    files::capture_authenticated_image(source, destination, pins);
}

std::string prepare_image(const fs::path &image, const fs::path &candidate, const files::ReleasePins &release,
    const char *sha256, const std::string &size) {
    require(candidate.is_absolute() && candidate.lexically_normal() == candidate &&
        candidate.filename() == "application" && identifier(candidate.parent_path().filename().string()) &&
        branespace_removal_root_path(candidate.parent_path().c_str()), "Image staging requires a protected coordinate");
    require(!size.empty() && size.size() <= 10 && size.front() != '0' &&
        size.find_first_not_of("0123456789") == std::string::npos, "An exact image size is required");
    retained_entry(candidate.parent_path() / "mounted", candidate, candidate.parent_path() / "replacement.app");
    return files::stage_authenticated_image(image, candidate, {release.team, sha256, std::stoull(size)}, release);
}

std::string stage(const fs::path &source, const fs::path &candidate, const files::ReleasePins &pins) {
    require(candidate.is_absolute() && candidate.lexically_normal() == candidate &&
        candidate.filename() == "application" && identifier(candidate.parent_path().filename().string()) &&
        branespace_removal_root_path(candidate.parent_path().c_str()) &&
        branespace_removal_root_path(source.c_str()), "Staging requires separate protected native inputs");
    retained_entry(source, candidate, candidate.parent_path() / "replacement.app");
    const auto digest = files::authenticate_application(source, pins);
    files::copy_tree(source, candidate, digest);
    require(files::authenticate_application(candidate, pins) == digest,
        "Retained application differs from the authenticated source");
    return digest;
}

void install(const fs::path &application, const fs::path &candidate, const std::string &next) {
    application_path(application);
    require(digest(next), "Select the exact application digest");
    const auto replacement = replacement_path(candidate, candidate.parent_path().filename().string());
    retained_entry(application, candidate, replacement);
    files::validate_install_paths(application, candidate, replacement);
    // A missing app alone does not prove first installation. Prior registrations,
    // update/removal history or an interrupted first install require inspection.
    for (const char *suffix : {".branespace-consumers", ".branespace-update-pending",
            ".branespace-package-updates", ".branespace-removal-recovery"}) {
        const auto path = application.parent_path() / ("." + application.filename().string() + suffix);
        struct stat existing{};
        require(lstat(path.c_str(), &existing) && errno == ENOENT,
            "Retained package state prevents first installation");
    }
    files::copy_tree(candidate, replacement, next);
    require(branespace_consumer_registry_initialize(application.c_str()) == BRANE_CONSUMERS_OK,
        "Initial consumer inventory could not be prepared");
    brane_consumer_snapshot inventory{};
    require(branespace_consumer_registry_freeze(application.c_str(), &inventory) == BRANE_CONSUMERS_OK,
        "Initial consumer inventory is unavailable");
    try {
        require(!inventory.count && branespace_consumer_registry_current(&inventory),
            "Initial installation requires an empty consumer inventory");
        files::publish_new(application, replacement, next);
        require(branespace_consumer_registry_current(&inventory), "Initial consumer inventory changed");
    } catch (...) { branespace_consumer_registry_release(&inventory); throw; }
    branespace_consumer_registry_release(&inventory);
}

void update(const fs::path &application, const fs::path &candidate, const std::string &id,
    const std::string &previous, const std::string &next) {
    application_path(application);
    require(digest(previous) && digest(next), "Select exact application digests");
    const auto replacement = replacement_path(candidate, id);
    retained_entry(application, candidate, replacement);
    files::validate_update_paths(application, candidate, replacement);
    const auto candidates = candidate.parent_path().parent_path();
    require(!ManagerSession::pending(application, candidates, "homebrew"), "An earlier update needs explicit repair");
    require(files::inspect_tree(application) == previous, "Installed application changed before preparation");
    // Prepare and flush the entire replacement before any instance is stopped.
    files::copy_tree(candidate, replacement, next);
    auto session = ManagerSession::prepare(application, candidate, "homebrew", id, next);
    session->inspect_hold();
    files::exchange(application, replacement, previous, next);
    session->complete();
}

std::string install_or_update(const fs::path &application, const fs::path &candidate,
    const std::string &next) {
    application_path(application);
    struct stat existing{};
    if (lstat(application.c_str(), &existing)) {
        require(errno == ENOENT, "Installed application state is unavailable");
        install(application, candidate, next);
        return "installed";
    }
    require(S_ISDIR(existing.st_mode), "Existing application is not a package directory");
    // The installation owner captures the old bytes here. The existing update
    // operation checks them again before coordinating every registered consumer.
    // Missing or uncertain state is never interpreted as an initial install.
    const auto previous = files::inspect_tree(application);
    update(application, candidate, candidate.parent_path().filename().string(), previous, next);
    return "updated";
}

void repair(const fs::path &application, const fs::path &candidates) {
    application_path(application);
    const auto pending = ManagerSession::pending(application, candidates, "homebrew");
    require(pending.has_value(), "No retained package update is available");
    const auto replacement = replacement_path(pending->candidate, pending->update_id);
    retained_entry(application, pending->candidate, replacement);
    files::validate_update_paths(application, pending->candidate, replacement);
    const auto installed = files::inspect_tree(application), retained = files::inspect_tree(replacement);
    const bool exchanged = installed == pending->candidate_sha256 && retained == pending->previous_sha256;
    require(exchanged || (installed == pending->previous_sha256 && retained == pending->candidate_sha256),
        "Retained application trees do not prove this exact update");
    auto session = ManagerSession::restore(application, *pending, "homebrew");
    session->inspect_hold();
    // An exact observed exchange is never dispatched again or reversed. Equal
    // digests (reinstall) already satisfy the selected-byte condition as well.
    if (!exchanged) files::exchange(application, replacement, pending->previous_sha256, pending->candidate_sha256);
    session->complete();
}
}

int branespace_macos_package_update_command(int argc, char **argv) {
    if (getuid() || geteuid() || getgid() != getegid() || pthread_is_threaded_np() ||
        branespace_validate_package_guard_image() != 1 || branespace_close_other_descriptors(nullptr, 0) != 1) {
        std::cerr << "Package preparation requires the retained native helper and administrator authority.\n";
        return 126;
    }
    try {
        if (argc == 7 && std::string(argv[1]) == "--branespace-macos-package-image") {
            image(argv[2], argv[3], argv[4], argv[5], argv[6]);
            std::cout << "captured\n";
            return 0;
        } else if (argc == 13 && std::string(argv[1]) == "--branespace-macos-package-prepare-image") {
            const files::ReleasePins pins{argv[4], argv[5], argv[6], argv[7], argv[8], argv[9], argv[10]};
            std::cout << prepare_image(argv[2], argv[3], pins, argv[11], argv[12]) << '\n';
            return 0;
        } else if (argc == 11 && std::string(argv[1]) == "--branespace-macos-package-stage") {
            const files::ReleasePins pins{argv[4], argv[5], argv[6], argv[7], argv[8], argv[9], argv[10]};
            std::cout << stage(argv[2], argv[3], pins) << '\n';
            return 0;
        } else if (argc == 6 && std::string(argv[1]) == "--branespace-homebrew-detach") {
            branespace::homebrew::detach(argv[2], argv[3], argv[4], argv[5]);
            std::cout << "detached\n";
            return 0;
        } else if (argc == 6 && std::string(argv[1]) == "--branespace-homebrew-attach") {
            if (branespace::homebrew::attach(argv[2], argv[3], argv[4], argv[5])) std::cout << "updated\n";
            else std::cout << install_or_update(argv[2], argv[3], argv[4]) << '\n';
            return 0;
        } else if (argc == 3 && std::string(argv[1]) == "--branespace-homebrew-repair") {
            branespace::homebrew::repair(argv[2]);
            std::cout << "updated\n";
            return 0;
        } else if (argc == 5 && std::string(argv[1]) == "--branespace-macos-package-apply") {
            std::cout << install_or_update(argv[2], argv[3], argv[4]) << '\n';
            return 0;
        } else if (argc == 5 && std::string(argv[1]) == "--branespace-macos-package-install") {
            install(argv[2], argv[3], argv[4]);
            std::cout << "installed\n";
            return 0;
        } else if (argc == 7 && std::string(argv[1]) == "--branespace-macos-package-update")
            update(argv[2], argv[3], argv[4], argv[5], argv[6]);
        else if (argc == 4 && std::string(argv[1]) == "--branespace-macos-package-repair") repair(argv[2], argv[3]);
        else return 126;
        std::cout << "updated\n";
        return 0;
    } catch (const branespace::homebrew::RejectedWithRestoration &error) {
        std::cerr << error.what() << ".\n";
        return 75; // Permit Brew to restore its old receipt, not claim the new release installed.
    } catch (const branespace::homebrew::Error &error) {
        std::cerr << "Branespace Homebrew operation needs attention: " << error.what() << ".\n"
            "Use the retained Finish update.command after the original Brew command exits. "
            "If an owner cannot prove settled retirement or an exact database receipt, keep the operation held for inspection.\n";
        return 75;
    } catch (const std::exception &) {
        std::cerr << "Package operation did not complete. Retained files and any pending hold require inspection.\n"
            "For a Homebrew handoff, use Finish update.command in the retained operation directory. "
            "Restarting Branespace or the computer cannot clear an unfinished update.\n";
        return 75;
    }
}
