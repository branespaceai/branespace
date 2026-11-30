#ifndef BRANESPACE_RPM_STAGE_HPP
#define BRANESPACE_RPM_STAGE_HPP
#include <cstdint>
#include <filesystem>
#include <string>

namespace branespace::package_linux {

struct RpmStageRequest {
    std::filesystem::path package, workspace;
    std::string sha256, name, version, release, architecture;
    std::uint32_t epoch{};
    // In DNF4 the manager hook belongs to a separately signed RPM.
    bool separate_manager{};
};

struct RpmStageResult {
    std::filesystem::path application;
    std::string application_sha256;
    bool dnf_integration{};
};

// Root installer only, before owner preparation. The native manager must supply
// the authenticated package digest and exact coordinates from its transaction;
// a checksum supplied beside an arbitrary download is not authentication.
// Creates a NEW workspace under root-owned protected ancestry. Retains failed
// attempts, never overwrites installed files, executes scripts or loads Python.
// RPM's existing native library verifies header/payload integrity; this function
// does not supply channel/key trust, freshness or application release admission.
RpmStageResult stage_rpm(const RpmStageRequest &request);
// A retry may restore only the original captured whole RPM, freshly selected
// through the manager's repository trust. No old journal confers feed trust.
void verify_retained_rpm(const RpmStageRequest &, const std::filesystem::path &workspace);
// Check native RPM database identity and the fixed installed DNF integration
// before publishing application completion. No code is loaded by this check.
void verify_rpm_installation(const RpmStageRequest &, const RpmStageResult &);
// Fresh native database readback plus absence of fixed package integration.
void verify_rpm_removal(const std::string &name, bool separate_manager = false);

}
#endif
