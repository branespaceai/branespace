#ifndef BRANESPACE_MACOS_PACKAGE_AUTHENTICATION_HPP
#define BRANESPACE_MACOS_PACKAGE_AUTHENTICATION_HPP
#include <cstdint>
#include <filesystem>
#include <string>

namespace branespace::package_macos {
// Explicit pins from the installation owner's authenticated release selection.
// This is neither a new release manifest nor feed freshness/rollback authority.
struct ReleasePins {
    std::string team, version, build, architecture, minimum_os, maximum_os, compatibility_sha256;
};
struct ImagePins {
    std::string team, sha256;
    std::uint64_t size;
};
// Capture inert input into a new protected file, then require its pinned Developer
// ID image signature and notarization. Does not mount or execute the image.
void capture_authenticated_image(const std::filesystem::path &source,
    const std::filesystem::path &destination, const ImagePins &);
// Reverify a previously captured image before mounting it. A prior successful
// invocation is not durable authority to reuse a mutable pathname.
void authenticate_captured_image(const std::filesystem::path &, const ImagePins &);
// Authenticate the image, mount it read-only, verify/copy the selected app, and
// confirm detachment before returning its digest. No application is executed.
std::string stage_authenticated_image(const std::filesystem::path &image,
    const std::filesystem::path &candidate, const ImagePins &, const ReleasePins &);
// Native platform verification only; never executes application code. Returns
// the exact inspected application tree digest for the existing update protocol.
std::string authenticate_application(const std::filesystem::path &, const ReleasePins &);
}
#endif
