#include "handoff.hpp"
#include "handoff_ticket.hpp"
#include "files.hpp"
extern "C" {
#include "../../package_linux/owner_update.h"
#include "../../native/application_guard.h"
#include "../../package_retirement/recovery_files.h"
}
#include <algorithm>
#include <cerrno>
#include <chrono>
#include <cstring>
#include <iostream>
#include <fcntl.h>
#include <mach-o/dyld.h>
#include <set>
#include <signal.h>
#include <sys/file.h>
#include <sys/socket.h>
#include <unistd.h>

namespace branespace::homebrew {
namespace {
namespace files = branespace::package_macos;
struct Inventory {
    brane_consumer_snapshot value{.parent = -1, .directory = -1};
    explicit Inventory(const fs::path &application, bool resume = false) {
        require((resume ? branespace_consumer_registry_resume(application.c_str(), &value) :
            branespace_consumer_registry_freeze(application.c_str(), &value)) == BRANE_CONSUMERS_OK,
            "Package consumers are busy or unavailable");
    }
    ~Inventory() { branespace_consumer_registry_release(&value); }
    void release() { branespace_consumer_registry_release(&value); }
    void empty() const {
        require(!value.count && branespace_consumer_registry_current(&value), "Package consumers changed");
    }
};
struct Guard {
    fs::path application;
    std::string operation, intent;
    int retained[4]{-1, -1, -1, -1}, selected[2]{-1, -1};
    bool completed = false;
    Guard(const fs::path &app, const Intent &record, bool resume) :
        application(app), operation(record.operation), intent(record.guard(app)) {
        if (resume && branespace_application_update_completed(app.c_str(), operation.c_str(), intent.data(), intent.size())) {
            completed = true;
            return;
        }
        require(branespace_application_update_guard(app.c_str(), intent.data(), intent.size(), resume, retained) == 1,
            "The exact application hold is unavailable");
    }
    ~Guard() {
        for (int fd : retained) if (fd >= 0) close(fd);
        for (int fd : selected) if (fd >= 0) close(fd);
    }
    void select(const std::string &expected) {
        require(files::inspect_tree(application) == expected, "Selected application changed");
        int i = 0;
        for (const char *name : {"Branespace", "BranespaceCLI"}) {
            auto executable = application / "Contents/MacOS" / name;
            selected[i] = open(executable.c_str(), O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
            require(selected[i] >= 0 && !flock(selected[i], LOCK_SH | LOCK_NB), "Selected application is busy");
            i++;
        }
        require(files::inspect_tree(application) == expected, "Selected application changed while acquiring custody");
    }
    void complete() {
        if (!completed) {
            require(branespace_application_update_complete(application.c_str(), operation.c_str(),
                intent.data(), intent.size(), retained), "Application completion was not confirmed");
            completed = true;
        }
        require(branespace_application_update_completed(application.c_str(), operation.c_str(), intent.data(), intent.size()),
            "Application completion receipt changed");
    }
};
struct Owners {
    std::vector<brane_owner_update> sessions;
    Owners(const fs::path &application, const fs::path &worker, const std::string &candidate,
        const Intent &intent, const char *mode) {
        std::set<uid_t> users;
        for (const auto &record : intent.records) users.insert(record.uid);
        try {
            for (uid_t uid : users) {
                std::string request = "branespace.homebrew_owner.v1\n" + std::string(mode) + '\n' +
                    intent.operation + '\n' + application.string() + '\n' + intent.previous + '\n' + candidate + '\n';
                for (const auto &record : intent.records) if (record.uid == uid) {
                    char raw[BRANE_CONSUMER_RECORD_LIMIT];
                    int size = branespace_consumer_record_encode(&record, raw);
                    require(size > 0, "Invalid public consumer");
                    request.append(raw, size);
                }
                sessions.emplace_back();
                require(branespace_homebrew_owner_start(worker.c_str(), candidate.c_str(), request.data(), request.size(),
                    uid, !strcmp(mode, "detach") || !strcmp(mode, "discard") || !strcmp(mode, "verify-detached"),
                    &sessions.back(), 120000),
                    "A private Homebrew participant is unavailable");
            }
        } catch (...) { close(); throw; }
    }
    ~Owners() { close(); }
    void close() {
        for (auto &session : sessions) if (session.socket >= 0) shutdown(session.socket, SHUT_WR);
        // The wait is shared across owners, not multiplied by the account count.
        auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(35);
        for (auto &session : sessions) {
            auto left = std::chrono::duration_cast<std::chrono::milliseconds>(deadline - std::chrono::steady_clock::now()).count();
            branespace_owner_update_close_bounded(&session, static_cast<int>(std::max<int64_t>(0, left)));
        }
        sessions.clear();
    }
    void step(const char *name) {
        for (auto &session : sessions)
            require(branespace_owner_update_step(&session, name, 120000), "Homebrew participant did not confirm its phase");
    }
};
void retain_helper(Store &store) {
    char image[PATH_MAX], canonical[PATH_MAX]; uint32_t capacity = sizeof(image);
    require(!_NSGetExecutablePath(image, &capacity) && realpath(image, canonical) && !strcmp(image, canonical),
        "Native recovery image is unavailable");
    // The command remains discoverable in the public operation directory, but
    // the executable's immediate holder must satisfy private_image's 0700 rule.
    auto holder = store.path / "native";
    require(!mkdir(holder.c_str(), 0700) && !chmod(holder.c_str(), 0700),
        "Native recovery holder could not be retained");
    auto destination = holder / "BranespacePackageGuard";
    require(fs::copy_file(image, destination, fs::copy_options::none) && !chmod(destination.c_str(), 0500),
        "Native recovery image could not be retained");
    flush(destination); flush(holder); flush(store.path);
    // A root-created, fixed command is useful even when Branespace.app is absent.
    // No instance path, credential or untrusted executable enters this script.
    auto script = "#!/bin/bash\nset -euo pipefail\n/usr/bin/sudo -- '" + destination.string() +
        "' --branespace-homebrew-repair '" + store.application.string() + "'\n";
    require(store.application.string().find('\'') == std::string::npos && destination.string().find('\'') == std::string::npos,
        "Recovery command path is invalid");
    write(store.path / "Finish update.command", script);
    require(!chmod((store.path / "Finish update.command").c_str(), 0755), "Recovery command permissions failed");
    flush(store.path / "Finish update.command");
    std::cerr << "If this operation is interrupted, finish or repair it with:\n  sudo \""
        << destination.string() << "\" --branespace-homebrew-repair \"" << store.application.string() << "\"\n";
}
Intent retained(Store &store) {
    store.select(store.active());
    auto result = Intent::decode(read(store.path / "intent", 2 * 1024 * 1024));
    require(result.operation == store.path.filename(), "Handoff identity changed");
    return result;
}
void candidate(const fs::path &path, const std::string &expected) {
    require(digest(expected) && path.filename() == "application" && identifier(path.parent_path().filename()) &&
        branespace_removal_root_path(path.c_str()) && files::inspect_tree(path) == expected,
        "Retained candidate changed");
}
void publish(Store &store, const fs::path &source, const std::string &digest) {
    if (has_entry(store.application)) {
        require(files::inspect_tree(store.application) == digest, "An unrelated application occupies the installation path");
        return; // Exact rename may already have completed before acknowledgement.
    }
    auto replacement = source.parent_path() / "homebrew-replacement.app";
    if (has_entry(replacement)) require(files::inspect_tree(replacement) == digest, "Incomplete replacement needs inspection");
    else files::copy_tree(source, replacement, digest);
    files::publish_new(store.application, replacement, digest);
}
void restore(Store &store, const Intent &intent, const fs::path &source, const std::string &digest,
    bool repair, bool previous = false) {
    candidate(source, digest);
    Guard guard(store.application, intent, true);
    const auto phase = store.phase();
    if (!guard.completed) {
        Inventory inventory(store.application, true);
        inventory.empty();
    }
    Owners owners(store.application, source, digest, intent, previous ? "restore-old" : repair ? "repair" : "attach");
    owners.step("prepare");
    owners.step("stop");
    owners.step("backup");
    if (!guard.completed) {
        store.phase("replacing");
        Inventory inventory(store.application, true);
        inventory.empty();
        publish(store, source, digest);
        inventory.empty();
    } else require(phase == "finishing" || phase == "completed" || phase == "restored", "Unexpected completed application hold");
    guard.select(digest);
    if (!guard.completed) store.phase("admitting");
    owners.step("publish");
    store.phase("finishing");
    guard.complete();
    owners.step("finish");
    require(files::inspect_tree(store.application) == digest, "Completed application changed");
    owners.close();
    store.finish(previous ? "restored" : "completed");
}
void restore_previous(Store &store, const Intent &intent) {
    require(store.phase() == "preparing" && !has_entry(store.application),
        "An update which may have admitted storage cannot restore the previous release");
    write(store.path / "restore-previous", intent.previous + '\n');
    restore(store, intent, intent.prior_candidate, intent.previous, true, true);
    std::cerr << "The rejected update did not admit a database revision. The verified previous release "
        "and its service selections have been restored.\n";
}
void discard(Store &store, const Intent &intent, const fs::path &source, const std::string &digest) {
    require(store.phase() == "detached" && !has_entry(store.path / "candidate") && !manager_alive(intent.manager) &&
        !has_entry(store.application), "Earlier Homebrew operation requires explicit repair");
    Guard guard(store.application, intent, true);
    { Inventory inventory(store.application, true); inventory.empty(); }
    Owners owners(store.application, source, digest, intent, "discard");
    owners.step("prepare"); owners.step("retire"); owners.close();
    { Inventory inventory(store.application, true); inventory.empty(); guard.complete(); }
    // A separate installation is fresh: no registration is recreated or started.
    { Inventory inventory(store.application); inventory.empty(); publish(store, source, digest); inventory.empty(); }
    store.finish("retired");
}
void finish_detachment(Store &store, const Intent &intent) {
    candidate(intent.prior_candidate, intent.previous);
    Owners owners(store.application, intent.prior_candidate, intent.previous, intent, "verify-detached");
    owners.step("prepare"); owners.step("retire"); owners.close();
    const auto marker = store.application.parent_path() / ("." + store.application.filename().string() + ".branespace-update-pending");
    bool held = has_entry(marker);
    Inventory inventory(store.application, held);
    inventory.empty();
    if (!held) require(files::inspect_tree(store.application) == intent.previous,
        "Unheld application changed during retirement");
    Guard guard(store.application, intent, held);
    require(!guard.completed, "Retirement has an unrelated completion receipt");
    if (has_entry(store.application)) fs::remove_all(store.application);
    flush(store.application.parent_path());
    require(!has_entry(store.application), "Application removal was not confirmed");
    inventory.empty();
    store.phase("detached");
}
}

void detach(const fs::path &application, const fs::path &prior, const std::string &sha256, const fs::path &temporary) {
    Ticket ticket(temporary); // Unsupported Brew must refuse before touching service state.
    require(ticket.operation().empty(), "Homebrew already has a handoff; use explicit recovery");
    candidate(prior, sha256);
    require(files::inspect_tree(application) == sha256, "Installed application differs from the selected uninstall release");
    Store store(application);
    require(store.active().empty(), "An earlier Homebrew update requires repair");
    Inventory inventory(application);
    Intent intent{prior.parent_path().filename(), sha256, prior.string(), ticket.manager, ticket.identity,
        inventory.value.sha256, {}};
    if (inventory.value.count) intent.records.assign(inventory.value.records, inventory.value.records + inventory.value.count);
    store.create(intent.operation);
    write(store.path / "intent", intent.encode());
    retain_helper(store);
    store.phase("captured");
    ticket.publish(intent.operation);
    std::unique_ptr<Owners> preparing;
    try {
        preparing = std::make_unique<Owners>(application, application, sha256, intent, "detach");
        preparing->step("prepare");
    } catch (...) {
        preparing.reset();
        // No retire command has been sent. The frozen public inventory and old
        // bytes must still be exact; release only this pre-effect operation.
        if (branespace_consumer_registry_current(&inventory.value) && files::inspect_tree(application) == sha256) {
            ticket.cancel(intent.operation);
            store.finish("cancelled");
        }
        throw;
    }
    auto &owners = *preparing;
    ticket.current();
    require(branespace_consumer_registry_current(&inventory.value), "Consumer inventory changed");
    store.phase("detaching");
    inventory.release();
    owners.step("retire");
    owners.close();
    Inventory empty(application);
    empty.empty();
    Guard guard(application, intent, false);
    require(files::inspect_tree(application) == sha256, "Installed bytes changed before removal");
    ticket.current();
    // The verified native file guard excludes all app entrypoints; private owners
    // have independently settled work and removed every registration.
    fs::remove_all(application);
    flush(application.parent_path());
    require(!has_entry(application), "Application removal was not confirmed");
    empty.empty();
    store.phase("detached");
}

bool attach(const fs::path &application, const fs::path &source, const std::string &sha256, const fs::path &temporary) {
    Ticket ticket(temporary);
    candidate(source, sha256);
    Store store(application);
    auto operation = ticket.operation();
    if (operation.empty()) {
        if (store.active().empty()) return false;
        auto intent = retained(store);
        discard(store, intent, source, sha256);
        return true;
    }
    if (store.active().empty()) {
        // Stock Brew may run the old postflight during rollback. A completed,
        // proven prior-release restoration can acknowledge it without any effect.
        store.path = store.base / operation;
        require(branespace_removal_root_path(store.path.c_str()) && store.phase() == "restored",
            "Stale or consumed Homebrew ticket");
        auto intent = Intent::decode(read(store.path / "intent", 2 * 1024 * 1024));
        require(intent.operation == operation && intent.manager == ticket.manager && intent.temporary == ticket.identity &&
            sha256 == intent.previous && files::inspect_tree(application) == intent.previous,
            "Rollback postflight differs from the proven restored release");
        Inventory inventory(application);
        require(inventory.value.count == intent.records.size() &&
            inventory.value.sha256 == intent.inventory_sha256, "Restored consumer inventory changed");
        return true;
    }
    require(store.active() == operation, "Stale or consumed Homebrew ticket");
    auto intent = retained(store);
    require(intent.manager == ticket.manager && intent.temporary == ticket.identity && store.phase() == "detached" &&
        !has_entry(store.path / "candidate"), "Homebrew handoff cannot be rebound; use Finish update");
    ticket.current();
    // Bind before any private candidate inspection, backup or admission. The old
    // postflight which Brew may replay on failure cannot change this selection.
    write(store.path / "candidate", source.string() + '\n' + sha256 + '\n');
    store.phase("preparing");
    try { restore(store, intent, source, sha256, false); }
    catch (...) {
        if (store.phase() == "preparing") {
            restore_previous(store, intent);
            throw RejectedWithRestoration();
        }
        throw; // Brew must retain/revert its package receipt when the new release was rejected.
    }
    return true;
}

void repair(const fs::path &application) {
    Store store(application);
    auto intent = retained(store);
    require(!manager_alive(intent.manager), "Wait for the original Homebrew command to finish before recovery");
    if (store.phase() == "detaching") finish_detachment(store, intent);
    if (!has_entry(store.path / "candidate")) {
        require(store.phase() == "detached", "Removal was not confirmed; retain the operation for inspection");
        // No replacement was accepted. Restoring the exact old release still
        // requires every ordinary owner to verify the unchanged selected store.
        candidate(intent.prior_candidate, intent.previous);
        write(store.path / "candidate", intent.prior_candidate + '\n' + intent.previous + '\n');
        store.phase("preparing");
    }
    auto selected = lines(read(store.path / "candidate"));
    require(selected.size() == 2 && digest(selected[1]), "Invalid retained candidate");
    if (has_entry(store.path / "restore-previous")) {
        require(read(store.path / "restore-previous") == intent.previous + '\n', "Prior-release recovery changed");
        restore(store, intent, intent.prior_candidate, intent.previous, true, true);
    } else {
        try { restore(store, intent, selected[0], selected[1], true); }
        catch (...) {
            if (store.phase() == "preparing") restore_previous(store, intent);
            else throw;
        }
    }
}
}
