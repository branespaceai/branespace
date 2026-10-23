// DNF5 installation-owner adapter. Candidate Python runs only after UID drop
// in the retained native coordinator, never in this privileged plugin.
#include "manager_session.hpp"
#include "rpm_stage.hpp"
#include "stage_io.hpp"
#include "../package_retirement/guard.h"
#include "../package_retirement/recovery_files.h"
#include "../package_retirement/owners.h"
#include <libdnf5/base/base.hpp>
#include <libdnf5/base/transaction.hpp>
#include <libdnf5/base/transaction_package.hpp>
#include <libdnf5/conf/config_main.hpp>
#include <libdnf5/plugin/iplugin.hpp>
#include <libdnf5/repo/config_repo.hpp>
#include <libdnf5/repo/repo.hpp>
#include <libdnf5/rpm/package.hpp>
#include <libdnf5/transaction/transaction_item_action.hpp>
#include <libdnf5/transaction/transaction.hpp>
#include <algorithm>
#include <cerrno>
#include <filesystem>
#include <limits>
#include <optional>
#include <stdexcept>
#include <tuple>
#include <utility>
#include <vector>
#include <sys/random.h>
#include <sys/stat.h>
#include <sys/utsname.h>
#include <unistd.h>

#ifndef BRANE_PACKAGE_NAME
#define BRANE_PACKAGE_NAME "branespace-rd"
#endif

namespace {
namespace fs = std::filesystem;
using branespace::package_linux::ManagerSession;
using branespace::package_linux::stage_io::reviewed_update_variable;
using branespace::package_linux::stage_io::require_reviewed_candidate;
const std::string package_name{BRANE_PACKAGE_NAME};
const char *const attributes[]{nullptr};
std::exception_ptr last_exception;

struct Rejected : std::runtime_error, libdnf5::plugin::StopRequest {
    explicit Rejected(const std::string &message) : std::runtime_error(message) {}
};

void require(bool condition, const char *message) {
    if (!condition) throw Rejected(message);
}

void owned_directory(const fs::path &path, bool create = false) {
    if (create) {
        if (!mkdir(path.c_str(), 0755))
            require(!chmod(path.c_str(), 0755), "Branespace package workspace permissions could not be set");
        else if (errno != EEXIST) throw Rejected("Branespace package workspace could not be created");
    }
    struct stat value{};
    require(!lstat(path.c_str(), &value) && S_ISDIR(value.st_mode) && value.st_uid == 0 &&
        (value.st_mode & 07777) == 0755 && fs::canonical(path) == path,
        "Branespace package workspace is not a protected shared directory");
}

std::string identifier() {
    unsigned char bytes[16];
    std::size_t used = 0;
    while (used < sizeof(bytes)) {
        ssize_t count = getrandom(bytes + used, sizeof(bytes) - used, 0);
        if (count < 0 && errno == EINTR) continue;
        require(count > 0, "Branespace update identity could not be generated");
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

class Branespace final : public libdnf5::plugin::IPlugin {
    std::unique_ptr<ManagerSession> update;
    std::unique_ptr<brane_package_removal, decltype(&branespace_package_removal_close)>
        removal{nullptr, branespace_package_removal_close};
    std::optional<branespace::package_linux::RpmStageResult> staged;
    std::optional<branespace::package_linux::RpmStageRequest> selected;
    std::int64_t previous_history = 0;

    void protected_history() {
        const auto &config = get_base().get_config();
        const fs::path directory = config.get_transaction_history_dir_option().get_value();
        require(config.get_history_record_option().get_value() && directory.is_absolute() &&
            fs::canonical(directory) == directory,
            "Branespace requires native DNF transaction history");
        for (auto path = directory;; path = path.parent_path()) {
            struct stat value{};
            require(!lstat(path.c_str(), &value) && S_ISDIR(value.st_mode) && value.st_uid == 0 &&
                (!(value.st_mode & 0022) || (path != directory && (value.st_mode & S_ISVTX))),
                "DNF history ancestry is not protected by its installation owner");
            if (path == path.root_path()) break;
        }
        for (const char *suffix : {"", "-wal", "-shm", "-journal"}) {
            const auto path = directory / (std::string("transaction_history.sqlite") + suffix);
            struct stat value{};
            if (lstat(path.c_str(), &value)) {
                require(errno == ENOENT, "DNF history could not be inspected");
                continue;
            }
            require(S_ISREG(value.st_mode) && value.st_uid == 0 && value.st_nlink == 1 &&
                !(value.st_mode & 0022), "DNF history is not protected by its installation owner");
        }
    }

    void successful_transaction(const libdnf5::base::Transaction &transaction) {
        // DNF invokes post_transaction even when RPM fails. Old installed bytes
        // cannot establish success, especially for an identical-version reinstall.
        // Its native transaction lock spans both callbacks and history completion.
        protected_history();
        auto records = get_base().get_transaction_history()->list_transactions(
            previous_history + 1, std::numeric_limits<std::int64_t>::max());
        require(records.size() == 1 && records.front().get_state() == libdnf5::transaction::TransactionState::OK,
            "Native DNF has not confirmed this package transaction succeeded");
        auto fact = [](const auto &package, auto action) {
            return std::make_tuple(package.get_name(), package.get_epoch(), package.get_version(),
                package.get_release(), package.get_arch(), action);
        };
        using Fact = decltype(fact(std::declval<libdnf5::rpm::Package>(),
            libdnf5::transaction::TransactionItemAction::INSTALL));
        std::vector<Fact> expected, actual;
        for (const auto &item : transaction.get_transaction_packages())
            expected.push_back(fact(item.get_package(), item.get_action()));
        for (const auto &item : records.front().get_packages())
            actual.push_back(fact(item, item.get_action()));
        std::sort(expected.begin(), expected.end());
        std::sort(actual.begin(), actual.end());
        require(actual == expected, "Native DNF completion differs from this package transaction");
    }

    void prepare(const libdnf5::base::Transaction &transaction) {
        std::optional<libdnf5::rpm::Package> incoming, outgoing;
        bool removing = false;
        using Action = libdnf5::transaction::TransactionItemAction;
        for (const auto &item : transaction.get_transaction_packages()) {
            const auto package = item.get_package();
            if (package.get_name() != package_name) continue;
            const auto action = item.get_action();
            if (action == Action::REASON_CHANGE) continue;
            if (libdnf5::transaction::transaction_item_action_is_inbound(action)) {
                require(!incoming && (action == Action::INSTALL || action == Action::UPGRADE || action == Action::REINSTALL),
                    "Branespace package downgrade requires explicit recovery");
                incoming = package;
            } else {
                require(!outgoing && libdnf5::transaction::transaction_item_action_is_outbound(action),
                    "Unsupported Branespace package operation");
                outgoing = package;
                removing = action == Action::REMOVE;
            }
        }
        if (!incoming && !outgoing) return;
        require(!update && !removal && getuid() == 0 && geteuid() == 0 && getgid() == getegid(),
            "Branespace package transaction requires its native installation owner");
        const auto &config = get_base().get_config();
        const auto &flags = config.get_tsflags_option().get_value();
        require(config.get_installroot_option().get_value() == "/" &&
            std::all_of(flags.begin(), flags.end(), [](const auto &flag) { return flag == "nodocs"; }),
            "Branespace updates require the current system root and an ordinary RPM transaction");
        const fs::path application = fs::path("/opt") / package_name;
        if (!incoming) {
            require(!std::getenv(reviewed_update_variable), "A reviewed Branespace update cannot remove the package");
            require(removing, "Unsupported Branespace package removal operation");
            remember_history();
            const auto operation = identifier();
            const auto pending = application.parent_path() / ("." + package_name + ".branespace-update-pending");
            require(branespace_removal_retain(application.c_str()),
                "Branespace removal could not retain its native recovery command");
            if (!fs::exists(fs::symlink_status(pending)))
                require(branespace_package_retire_owners(application.c_str(), operation.c_str()) == 1,
                    "Branespace removal is postponed. Let active work finish. If an affected account reports "
                    "interrupted background startup removal, open Branespace in that account and choose "
                    "Finish disabling background startup for that instance. Then retry dnf remove. "
                    "Instance data has been retained.");
            const auto coordinates = outgoing->get_name() + "-" + outgoing->get_epoch() + ":" +
                outgoing->get_version() + "-" + outgoing->get_release() + "." + outgoing->get_arch();
            brane_package_removal *held = nullptr;
            const auto result = branespace_package_removal_begin(application.c_str(), "dnf",
                coordinates.c_str(), operation.c_str(), &held);
            removal.reset(held);
            require(result != BRANE_REMOVAL_UNSETTLED,
                "Branespace removal is postponed: startup registrations still require retirement");
            require(result != BRANE_REMOVAL_BUSY, "Branespace removal is postponed: application files are in use");
            require(result == BRANE_REMOVAL_READY,
                "Branespace removal could not establish exact empty inventory and native file custody");
            return;
        }
        const auto repo = incoming->get_repo();
        require(repo.is_valid() && repo->get_type() == libdnf5::repo::Repo::Type::AVAILABLE,
            "Branespace updates require a configured signed repository");
        const auto &repository = repo->get_config();
        require(incoming->is_pkg_gpgcheck_enabled() && repository.get_repo_gpgcheck_option().get_value() &&
            !repository.get_gpgkey_option().get_value().empty() &&
            !repository.get_skip_if_unavailable_option().get_value(),
            "Branespace updates require repository and package signature verification without unavailable-feed fallback");
        const auto checksum = incoming->get_checksum();
        require(checksum.get_type() == libdnf5::rpm::Checksum::Type::SHA256,
            "Branespace updates require the authenticated whole-package SHA-256");
        utsname host{};
        require(!uname(&host) && incoming->get_arch() == host.machine,
            "Branespace package architecture does not match this host");
        const auto marker = application.parent_path() / ("." + package_name + ".branespace-update-pending");
        if (!fs::exists(fs::symlink_status(application)) && !fs::exists(fs::symlink_status(marker))) {
            require(!std::getenv(reviewed_update_variable), "A reviewed Branespace update requires its installed application");
            for (const char *suffix : {".branespace-consumers", ".branespace-update-pending",
                    ".branespace-package-updates"})
                require(!fs::exists(fs::symlink_status(application.parent_path() / ("." + package_name + suffix))),
                    "Branespace has retained package state; inspect it before reinstalling");
            return;  // First install has no existing application or private consumers.
        }
        remember_history();
        owned_directory("/var"); owned_directory("/var/lib");
        const auto root = fs::path("/var/lib") / package_name;
        owned_directory(root, true);
        const auto candidates = root / "package-candidates";
        owned_directory(candidates, true);
        const auto pending = ManagerSession::pending(application, candidates, "dnf");
        const auto id = identifier();
        const auto epoch = incoming->get_epoch();
        std::size_t parsed = 0;
        auto value = std::stoul(epoch, &parsed);
        require(parsed == epoch.size() && value <= UINT32_MAX, "Invalid Branespace package epoch");
        selected = branespace::package_linux::RpmStageRequest{
            incoming->get_package_path(), candidates / id, checksum.get_checksum(), package_name,
            incoming->get_version(), incoming->get_release(), incoming->get_arch(),
            static_cast<std::uint32_t>(value)};
        staged = branespace::package_linux::stage_rpm(*selected);
        require(staged->dnf_integration, "Branespace update package is missing its DNF integration");
        require_reviewed_candidate(application, staged->application, "dnf", package_name,
            (value ? epoch + ":" : "") + incoming->get_version() + "-" + incoming->get_release(),
            checksum.get_checksum());
        if (pending) {
            branespace::package_linux::verify_retained_rpm(*selected, pending->candidate.parent_path());
            require(staged->application_sha256 == pending->candidate_sha256,
                "Branespace retry differs from the interrupted candidate");
            update = ManagerSession::restore(application, *pending, "dnf");
        } else {
            update = ManagerSession::prepare(application, staged->application, "dnf", id, staged->application_sha256);
        }
    }

    void remember_history() {
        protected_history();
        const auto history = get_base().get_transaction_history()->list_transaction_ids();
        previous_history = history.empty() ? 0 : history.back();
        require(previous_history >= 0 && previous_history < std::numeric_limits<std::int64_t>::max(),
            "Native DNF history identity is invalid");
    }

public:
    using IPlugin::IPlugin;
    libdnf5::PluginAPIVersion get_api_version() const noexcept override { return {2, 0}; }
    const char *get_name() const noexcept override { return BRANE_PACKAGE_NAME; }
    libdnf5::plugin::Version get_version() const noexcept override { return {0, 0, 1}; }
    const char *const *get_attributes() const noexcept override { return attributes; }
    const char *get_attribute(const char *) const noexcept override { return nullptr; }
    void pre_transaction(const libdnf5::base::Transaction &transaction) override {
        try { prepare(transaction); }
        catch (const Rejected &) { throw; }
        catch (const std::exception &error) { throw Rejected(error.what()); }
    }
    void post_transaction(const libdnf5::base::Transaction &transaction) override {
        if (!update && !removal) return;
        try {
            successful_transaction(transaction);
            if (removal) {
                branespace::package_linux::verify_rpm_removal(package_name);
                require(branespace_package_removal_complete(removal.get()) == 1,
                    "Branespace removal completion could not be verified");
                return;
            }
            branespace::package_linux::verify_rpm_installation(*selected, *staged);
            update->complete();
        }
        catch (const std::exception &error) {
            if (removal)
                throw Rejected(std::string(error.what()) +
                    ". Removal is incomplete. If the package is still installed, repeat the same dnf remove; "
                    "otherwise inspect any remaining application files, then run as administrator: /var/lib/" +
                    package_name + "/package-removal-recovery/BranespacePackageGuard --branespace-finish-package-removal. "
                    "This verifies completion without deleting files or instance data.");
            const auto marker = fs::path("/opt") / ("." + package_name + ".branespace-update-pending");
            const char *next = fs::exists(fs::symlink_status(marker)) ?
                ". Retry installation of the same package version. If DNF says it is already installed, "
                "use dnf reinstall for that version to finish the interrupted update." :
                ". Use Repair interrupted update in Branespace's desktop controls for each affected account.";
            throw Rejected(std::string(error.what()) + next);
        }
    }
    void finish() noexcept override { update.reset(); removal.reset(); }
};
}

libdnf5::PluginAPIVersion libdnf_plugin_get_api_version() { return {2, 0}; }
const char *libdnf_plugin_get_name() { return BRANE_PACKAGE_NAME; }
libdnf5::plugin::Version libdnf_plugin_get_version() { return {0, 0, 1}; }
libdnf5::plugin::IPlugin *libdnf_plugin_new_instance(
    libdnf5::LibraryVersion, libdnf5::plugin::IPluginData &data, libdnf5::ConfigParser &) {
    try {
        require(package_name == "branespace-rd" || package_name == "branespace", "Unsupported Branespace package identity");
        return new Branespace(data);
    } catch (...) { last_exception = std::current_exception(); return nullptr; }
}
void libdnf_plugin_delete_instance(libdnf5::plugin::IPlugin *value) { delete value; }
std::exception_ptr *libdnf_plugin_get_last_exception() { return &last_exception; }
