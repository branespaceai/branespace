#ifndef BRANESPACE_MACOS_PACKAGE_FILES_HPP
#define BRANESPACE_MACOS_PACKAGE_FILES_HPP
#include <filesystem>
#include <string>

namespace branespace::package_macos {
// Native macOS byte operations. The caller authenticates the release and retains
// ManagerSession's live all-owner hold before calling exchange. Neither copying
// nor comparing bytes grants package or private-instance authority.
// Output parents must be canonical, current-owner directories without write grants to others.
void validate_output_parent(const std::filesystem::path &);
std::string inspect_tree(const std::filesystem::path &path, bool flush = false);
void validate_update_paths(const std::filesystem::path &application, const std::filesystem::path &candidate,
    const std::filesystem::path &replacement);
// Initial installation has no old application to lease. The installation owner
// validates protected parents and retains an empty consumer inventory instead.
void validate_install_paths(const std::filesystem::path &application,
    const std::filesystem::path &candidate, const std::filesystem::path &replacement);
// Publish a fully prepared tree without replacing any entry, including a link.
void publish_new(const std::filesystem::path &application, const std::filesystem::path &replacement,
    const std::string &expected);
void copy_tree(const std::filesystem::path &source, const std::filesystem::path &destination,
    const std::string &expected);
// The caller has authenticated the exact image and its read-only mount. Foreign
// recorded owners are allowed only there; the new candidate becomes current-owner
// under a private capture directory before exposure or app authentication.
void capture_image_tree(const std::filesystem::path &source, const std::filesystem::path &destination);
void exchange(const std::filesystem::path &application, const std::filesystem::path &replacement,
    const std::string &previous, const std::string &candidate);
}
#endif
