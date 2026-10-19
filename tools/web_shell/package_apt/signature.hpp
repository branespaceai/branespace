#ifndef BRANESPACE_APT_SIGNATURE_HPP
#define BRANESPACE_APT_SIGNATURE_HPP
#include <filesystem>
#include <string>

namespace branespace::package_apt {
// Verify a captured public InRelease using APT's native local method and the
// caller's captured, repository-scoped Signed-By selection. No download, key
// import, candidate execution or instance access. Configuration is checked by
// the acquisition caller; this function never accepts a custom verifier.
void verify_release_signature(const std::filesystem::path &inrelease, const std::string &signed_by);
}
#endif
