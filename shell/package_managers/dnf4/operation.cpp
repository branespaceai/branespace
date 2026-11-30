// DNF4 owns the transaction. Keep the normal OS-account coordinator alive
// between its pre/post callbacks; this library never interprets private data.
#include "../../../tools/web_shell/package_linux/manager_session.hpp"
#include "selection.h"
#include "../../../tools/web_shell/package_linux/rpm_stage.hpp"
#include "../../../tools/web_shell/package_linux/stage_io.hpp"
#include "../../../tools/web_shell/package_retirement/guard.h"
#include "../../../tools/web_shell/package_retirement/owners.h"
#include "../../../tools/web_shell/package_retirement/recovery_files.h"
extern "C" {
#include "../../../tools/web_shell/package_retirement/recovery_database.h"
}
#include <cstdio>
#include <cstring>
#include <memory>
#include <optional>

namespace {
namespace fs = std::filesystem;
using namespace branespace::package_linux;
using namespace branespace::package_linux::stage_io;
const fs::path application("/opt/branespace");
const fs::path marker("/opt/.branespace.branespace-update-pending");
using Removal = std::unique_ptr<brane_package_removal, decltype(&branespace_package_removal_close)>;
struct Operation {
    pid_t manager = getpid();
    std::optional<RpmStageRequest> request;
    std::optional<RpmStageResult> staged;
    std::unique_ptr<ManagerSession> update;
    Removal removal{nullptr, branespace_package_removal_close};
};

void root() {
    require(getuid() == 0 && geteuid() == 0 && getgid() == getegid(), "DNF4 requires its native installation owner");
}

void directory(const fs::path &path) {
    if (mkdir(path.c_str(), 0755) == 0)
        require(chmod(path.c_str(), 0755) == 0, "DNF4 could not set candidate directory permissions");
    else require(errno == EEXIST, "DNF4 could not create its candidate directory");
    ancestry(path);
    struct stat value{};
    require(!lstat(path.c_str(), &value) && (value.st_mode & 07777) == 0755,
        "DNF4 candidate directory permissions differ");
}

void error_text(char *output, const char *detail) {
    if (output) std::snprintf(output, 512, "%s", detail);
}
}

// The distro DNF in-process plugin supplies bounded native values. An opaque
// instance belongs only to that manager process and is never persisted.
extern "C" void *brane_dnf4_begin_for_distribution(const char *operation, const char *package, const char *digest,
        const char *version, const char *release, const char *arch, const char *scope, unsigned epoch, char *error) noexcept {
    try {
        root();
        auto handle = std::make_unique<Operation>();
        require(operation && version && release && arch && scope, "DNF4 coordinates are incomplete");
        const auto coordinates = "branespace-" + std::to_string(epoch) + ":" + version + "-" + release + "." + arch;
        require(branespace_package_removal_request_valid(application.c_str(), "dnf", coordinates.c_str(), operation),
            "DNF4 operation or package coordinates are invalid");
        // The native retirement helper creates a private recovery child. Create
        // its shared ancestor first so a refused removal cannot prevent ordinary
        // accounts from later traversing their authenticated candidate. Existing
        // private directory permissions never change.
        const fs::path base("/var/lib/branespace");
        directory(base);
        if (!package) {
            require(!std::getenv(reviewed_update_variable), "An accepted update cannot remove Branespace");
            require(branespace_removal_retain(application.c_str()), "DNF4 could not retain its native recovery command");
            if (!fs::exists(fs::symlink_status(marker)))
                require(branespace_package_retire_owners(application.c_str(), operation) == 1,
                    "DNF4 removal is postponed until each ordinary account retires and settles its registration");
            brane_package_removal *held = nullptr;
            auto status = branespace_package_removal_begin(application.c_str(), "dnf", coordinates.c_str(), operation, &held);
            handle->removal.reset(held);
            require(status == BRANE_REMOVAL_READY, "DNF4 removal could not acquire empty inventory and exclusive native file custody");
        } else {
            require(digest, "DNF4 package digest is missing");
            const fs::path candidates = base / "package-candidates";
            directory(candidates);
            const auto pending = ManagerSession::pending(application, candidates, "dnf");
            handle->request = RpmStageRequest{package, candidates / operation, digest, "branespace", version,
                release, arch, epoch, true};
            handle->staged = stage_rpm(*handle->request);
            auto &candidate = *handle->staged;
            char distribution[65537];
            require(branespace_removal_read((candidate.application / "distribution.json").c_str(),
                0644, distribution, sizeof(distribution)) &&
                brane_distribution_dnf4(distribution, scope, !std::strcmp(arch, "aarch64") ? "arm64" : arch) == 1,
                "Selected package does not match the host DNF4 distribution and architecture");
            const auto evr = (epoch ? std::to_string(epoch) + ":" : "") + version + "-" + release;
            require_reviewed_candidate(application, candidate.application, "dnf", "branespace", evr, digest);
            if (pending) {
                verify_retained_rpm(*handle->request, pending->candidate.parent_path());
                require(candidate.application_sha256 == pending->candidate_sha256,
                    "The selected DNF4 package differs from the interrupted update");
                handle->update = ManagerSession::restore(application, *pending, "dnf");
            } else {
                handle->update = ManagerSession::prepare(application, candidate.application, "dnf", operation,
                    candidate.application_sha256);
            }
        }
        return handle.release();
    } catch (const std::exception &e) { error_text(error, e.what()); }
    catch (...) { error_text(error, "DNF4 package preparation could not be verified"); }
    return nullptr;
}

// Called only under the two manager locks after the plugin admitted the bound
// native success and RPM generation. Any exception leaves repair custody intact.
extern "C" int brane_dnf4_complete(void *state, void *lease, char *error) noexcept {
    try {
        root();
        require(state && lease && branespace_removal_database_current(static_cast<brane_removal_database *>(lease)),
            "DNF4 has lost its native RPM writer custody");
        auto &handle = *static_cast<Operation *>(state);
        require(handle.manager == getpid(), "The owning DNF4 process changed");
        if (handle.removal) {
            verify_rpm_removal("branespace", true);
            require(branespace_package_removal_complete(handle.removal.get()) == 1,
                "DNF4 removal did not verify the unchanged empty consumer inventory");
        } else {
            require(handle.update && handle.request && handle.staged, "No prepared DNF4 operation");
            verify_rpm_installation(*handle.request, *handle.staged);
            handle.update->complete();
        }
        return 1;
    } catch (const std::exception &e) { error_text(error, e.what()); }
    catch (...) { error_text(error, "DNF4 package completion could not be verified"); }
    return 0;
}

extern "C" void brane_dnf4_close(void *state) noexcept { delete static_cast<Operation *>(state); }

extern "C" void *brane_dnf4_lock() noexcept {
    try {
        root();
        auto database = std::make_unique<brane_removal_database>();
        if (branespace_removal_database_open("dnf", database.get())) return database.release();
    } catch (...) {}
    return nullptr;
}

extern "C" void brane_dnf4_unlock(void *state) noexcept {
    std::unique_ptr<brane_removal_database> database(static_cast<brane_removal_database *>(state));
    if (database) branespace_removal_database_close(database.get());
}
