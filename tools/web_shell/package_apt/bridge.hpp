#ifndef BRANESPACE_APT_BRIDGE_HPP
#define BRANESPACE_APT_BRIDGE_HPP
#include <filesystem>
#include <string>

namespace branespace::package_apt {
// Called by a root Pre-Install-Pkgs hook from apt/apt-get, directly or through
// its one native /bin/sh parent. Authentication
// and staging are upstream. Retains native/private custody after this hook exits.
// No file replacement, private-home inspection or Python runs in the root bridge.
void prepare(const std::filesystem::path &application, const std::filesystem::path &candidate,
    const std::string &update_id, const std::string &candidate_sha256);

// The post hook must verify dpkg's exact configured package and integration bytes
// first. Only a root hook from that same live APT can complete the retained hold.
// A lost reply is an uncertain outcome, never an instruction to send it again.
void complete(const std::filesystem::path &candidate);
}
#endif
