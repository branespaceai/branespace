#ifndef BRANESPACE_APT_BRIDGE_HPP
#define BRANESPACE_APT_BRIDGE_HPP
#include <filesystem>
#include <string>
#include "../package_linux/manager_session.hpp"

namespace branespace::package_apt {
struct RemovedPackage;
// Called by a root Pre-Install-Pkgs hook from apt/apt-get, directly or through
// its one native /bin/sh parent. Authentication
// and staging are upstream. Retains native/private custody after this hook exits.
// No file replacement, private-home inspection or Python runs in the root bridge.
void prepare(const std::filesystem::path &application, const std::filesystem::path &candidate,
    const std::string &update_id, const std::string &candidate_sha256);

// Explicit native retry, after fresh authentication of the original package.
// Reacquires the original coordinator; never repeats private prepare/stop.
void restore(const std::filesystem::path &application, const package_linux::PendingPackageUpdate &);

// Removal retires ordinary-account owners before retaining empty-inventory and
// native file custody. Its callback survives removal of the installed hook.
void prepare_removal(const std::filesystem::path &application, const RemovedPackage &, const std::string &operation);
void complete_removal(const std::filesystem::path &application);

// Read-only rendezvous probe. A stale socket or a different native transaction
// is not this hook's work. A lost/invalid response is an error, not completion.
bool owns(const std::filesystem::path &candidate);

// The post hook must verify dpkg's exact configured package and integration bytes
// first. Only a root hook from that same live APT can complete the retained hold.
// A lost reply is an uncertain outcome, never an instruction to send it again.
void complete(const std::filesystem::path &candidate);
}
#endif
