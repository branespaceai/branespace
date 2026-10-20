#ifndef BRANESPACE_MACOS_PACKAGE_FILES_HPP
#define BRANESPACE_MACOS_PACKAGE_FILES_HPP
#include <filesystem>
#include <string>

namespace branespace::package_macos {
// Native macOS byte operations. The caller authenticates the release and retains
// ManagerSession's live all-owner hold before calling exchange. Neither copying
// nor comparing bytes grants package or private-instance authority.
std::string inspect_tree(const std::filesystem::path &path, bool flush = false);
void validate_update_paths(const std::filesystem::path &application, const std::filesystem::path &candidate,
    const std::filesystem::path &replacement);
void copy_tree(const std::filesystem::path &source, const std::filesystem::path &destination,
    const std::string &expected);
void exchange(const std::filesystem::path &application, const std::filesystem::path &replacement,
    const std::string &previous, const std::string &candidate);
}
#endif
