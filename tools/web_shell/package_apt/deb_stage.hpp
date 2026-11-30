#ifndef BRANESPACE_DEB_STAGE_HPP
#define BRANESPACE_DEB_STAGE_HPP
#include <filesystem>
#include <string>

namespace branespace::package_apt {
struct DebStageRequest {
    std::filesystem::path package, workspace;
    std::string sha256, name, version, architecture, distribution;
};

struct DebStageResult {
    std::filesystem::path application;
    std::string application_sha256;
    bool apt_integration{};
};

// Root installer only. The caller must authenticate the exact package digest
// through APT's configured repository before using the staged candidate. Native
// APT/libarchive readers decode metadata and payload; no script or Python runs.
// A new protected workspace retains failed attempts privately. Success exposes
// only the inert application tree; it grants no release/instance authority.
DebStageResult stage_deb(const DebStageRequest &);
std::string hook_configuration(const std::string &package_name);
}
#endif
