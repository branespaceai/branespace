#ifndef BRANESPACE_PACKAGE_RETIREMENT_APT_HPP
#define BRANESPACE_PACKAGE_RETIREMENT_APT_HPP
#include "guard.h"
#include "../package_apt/protocol.hpp"
#include <filesystem>
#include <memory>

namespace branespace::package_apt {
// Native APT owns this transient session. It holds no private instance paths,
// data or interpreter. The retained callback survives removal of its package.
class RemovalSession {
    std::filesystem::path application;
    RemovedPackage package;
    std::unique_ptr<brane_package_removal, decltype(&branespace_package_removal_close)>
        guard{nullptr, branespace_package_removal_close};
    int directory{-1}, callback{-1};
    void release_callback() noexcept;
public:
    static std::filesystem::path control_target(const std::filesystem::path &application);
    static void prepare_directory(const std::filesystem::path &application);
    RemovalSession(const std::filesystem::path &, const RemovedPackage &, const std::string &operation);
    ~RemovalSession();
    RemovalSession(const RemovalSession &) = delete;
    RemovalSession &operator=(const RemovalSession &) = delete;
    void inspect_hold();
    void complete();
};
}
#endif
