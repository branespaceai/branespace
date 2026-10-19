#ifndef BRANESPACE_APT_PROTOCOL_HPP
#define BRANESPACE_APT_PROTOCOL_HPP
#include "authentication.hpp"
#include <istream>
#include <optional>

namespace branespace::package_apt {
struct Transaction {
    Candidate candidate;
    std::string previous_version;
    bool reinstall{};
};

// Consume native Pre-Install-Pkgs v3, including the manager's actual effective
// configuration (which can contain credentials and must never be logged).
// Select one supported incoming package plus its matching configure action.
// No input grants manager identity, feed trust, owner access or execution.
std::optional<Transaction> read_transaction(std::istream &, const std::string &package_name);
}
#endif
