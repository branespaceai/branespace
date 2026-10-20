#ifndef BRANESPACE_APT_PROTOCOL_HPP
#define BRANESPACE_APT_PROTOCOL_HPP
#include "authentication.hpp"
#include <istream>
#include <optional>
#include <variant>

namespace branespace::package_apt {
struct RemovedPackage {
    std::string name, version, architecture;
};
struct Transaction {
    std::variant<Candidate, RemovedPackage> package;
    std::string previous_version;
    bool reinstall{};
};

// Consume native Pre-Install-Pkgs v3, including the manager's actual effective
// configuration (which can contain credentials and must never be logged).
// Select one incoming package plus its matching configure action, or one exact
// removal. A removal never supplies a candidate artifact or authentication input.
// No input grants manager identity, feed trust, owner access or execution.
std::optional<Transaction> read_transaction(std::istream &, const std::string &package_name);
}
#endif
