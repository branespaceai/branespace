#include "signature.hpp"
#include "../package_linux/stage_io.hpp"
#include <apt-pkg/acquire.h>
#include <apt-pkg/acquire-item.h>
#include <apt-pkg/configuration.h>
#include <apt-pkg/error.h>
#include <apt-pkg/strutl.h>
#include <chrono>

namespace branespace::package_apt {
namespace {
using namespace package_linux::stage_io;

class Deadline final : public pkgAcquireStatus {
    const std::chrono::steady_clock::time_point until =
        std::chrono::steady_clock::now() + std::chrono::seconds(30);
public:
    bool MediaChange(std::string, std::string) override { return false; }
    bool Pulse(pkgAcquire *owner) override {
        pkgAcquireStatus::Pulse(owner);
        return std::chrono::steady_clock::now() < until;
    }
};

class Signature final : public pkgAcquire::Item {
    const std::string keys;
public:
    bool verified{};
    Signature(pkgAcquire &owner, const fs::path &path, std::string signed_by, const std::string &method)
        : pkgAcquire::Item(&owner), keys(std::move(signed_by)) {
        Local = true; Retries = 0; DestFile = path.string();
        Desc.URI = method + ':' + QuoteString(path.string(), "?#");
        Desc.Owner = this; Desc.Description = "Branespace repository signature";
        require(QueueURI(Desc), "APT signature check could not be queued");
    }
    std::string DescURI() const override { return Desc.URI; }
    HashStringList GetExpectedHashes() const override { return {}; }
    bool HashesRequired() const override { return false; }
    std::string Custom600Headers() const override { return "\nSigned-By: " + keys; }
    bool VerifyDone(const std::string &message, const pkgAcquire::MethodConfig *config) override {
        return Item::VerifyDone(message, config) && LookupTag(message, "Filename") == DestFile &&
            !LookupTag(message, "Signed-By").empty();
    }
    void Done(const std::string &message, const HashStringList &hashes,
            const pkgAcquire::MethodConfig *config) override {
        Item::Done(message, hashes, config);
        Complete = true; verified = true;
    }
};

void native_executable(const fs::path &path) {
    ancestry(path.parent_path());
    struct stat value{};
    require(!lstat(path.c_str(), &value) && S_ISREG(value.st_mode) && value.st_uid == 0 &&
        !(value.st_mode & 0022) && (value.st_mode & 0111), "APT native signature verifier is unavailable");
}
}

void verify_release_signature(const fs::path &inrelease, const std::string &signed_by) {
    require(inrelease.is_absolute() && text(inrelease.string()) && text(signed_by, 8192),
        "APT signature inputs are invalid");
    require(_config->Find("APT::Key::GPGVCommand").empty() &&
        fs::canonical(_config->FindDir("Dir::Bin::Methods")) == "/usr/lib/apt/methods" &&
        !getenv("APT_SEQUOIA_CRYPTO_POLICY") && !getenv("SEQUOIA_CRYPTO_POLICY"),
        "Branespace requires native APT signature verification without command or environment overrides");
    const std::string method = fs::exists("/usr/bin/sqv") ? "sqv" : "gpgv";
    native_executable(fs::path("/usr/bin") / method);
    native_executable(fs::path("/usr/lib/apt/methods") / method);
    Deadline deadline;
    pkgAcquire owner(&deadline);
    Signature signature(owner, inrelease, signed_by, method);
    auto result = owner.Run(100000);
    require(result == pkgAcquire::Continue && signature.Status == pkgAcquire::Item::StatDone &&
        signature.verified && !_error->PendingError(), "APT rejected the repository signature; refresh the configured repository");
}
}
