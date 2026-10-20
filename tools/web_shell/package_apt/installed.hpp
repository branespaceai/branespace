#ifndef BRANESPACE_APT_INSTALLED_HPP
#define BRANESPACE_APT_INSTALLED_HPP
#include <filesystem>
#include <string>

namespace branespace::package_apt {
void verify_retained_deb(const std::filesystem::path &workspace, const std::string &authenticated_sha256);
// Read native dpkg status and compare the fixed installed integration with its
// protected staged bytes before requesting completion. No candidate code runs.
void verify_deb_installation(const std::filesystem::path &candidate, const std::string &package_name);
void verify_deb_removal(const std::string &name, const std::string &version, const std::string &architecture);
}
#endif
