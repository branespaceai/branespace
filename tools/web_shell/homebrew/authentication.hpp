#ifndef BRANESPACE_MACOS_PACKAGE_AUTHENTICATION_HPP
#define BRANESPACE_MACOS_PACKAGE_AUTHENTICATION_HPP
#include <filesystem>
#include <string>

namespace branespace::package_macos {
// Explicit pins from the installation owner's authenticated release selection.
// This is neither a new release manifest nor feed freshness/rollback authority.
struct ReleasePins {
    std::string team, version, build, architecture, minimum_os, maximum_os, compatibility_sha256;
};
// Native platform verification only; never executes application code. Returns
// the exact inspected application tree digest for the existing update protocol.
std::string authenticate_application(const std::filesystem::path &, const ReleasePins &);
}
#endif
