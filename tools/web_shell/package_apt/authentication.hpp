#ifndef BRANESPACE_APT_AUTHENTICATION_HPP
#define BRANESPACE_APT_AUTHENTICATION_HPP
#include <filesystem>
#include <string>

namespace branespace::package_apt {
struct Candidate {
    std::filesystem::path package;
    std::string name, version, architecture;
};

// The caller initializes APT from the actual manager's configuration. Its cache
// locates the candidate; it is not authentication evidence. Recheck the captured
// InRelease, scoped keys, signed/native expiry, index and selected package bytes.
// Public verification inputs go in a NEW protected workspace. No download, dpkg
// mutation, owner contact or candidate execution occurs. Returns the SHA-256 for
// stage_deb; the stager must bind the package bytes again when capturing them.
// APT's original DEB pathname must remain protected by root, since dpkg consumes
// that pathname later. This check never takes ownership of a user-writable file.
std::string authenticate_deb(const Candidate &, const std::filesystem::path &workspace);
}
#endif
