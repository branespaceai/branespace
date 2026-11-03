#ifndef BRANESPACE_HOMEBREW_HANDOFF_HPP
#define BRANESPACE_HOMEBREW_HANDOFF_HPP
#include "handoff_store.hpp"
namespace branespace::homebrew {
void detach(const fs::path &application, const fs::path &candidate, const std::string &sha256,
    const fs::path &temporary);
// False means a first installation, with no handoff and no prior package state.
bool attach(const fs::path &application, const fs::path &candidate, const std::string &sha256,
    const fs::path &temporary);
void repair(const fs::path &application);
}
#endif
