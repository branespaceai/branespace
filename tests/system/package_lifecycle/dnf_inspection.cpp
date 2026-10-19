// Inert libdnf5 interface experiment, never an application update coordinator.
#include <libdnf5/base/transaction.hpp>
#include <libdnf5/base/transaction_package.hpp>
#include <libdnf5/plugin/iplugin.hpp>
#include <libdnf5/rpm/package.hpp>
#include <libdnf5/transaction/transaction_item_action.hpp>
#include <filesystem>
#include <fstream>
#include <stdexcept>

namespace {
const std::filesystem::path root{FIXTURE_ROOT};
const char *const attributes[] = {nullptr};
std::exception_ptr last_exception;

struct Rejected : std::runtime_error, libdnf5::plugin::StopRequest {
    explicit Rejected(const char *message) : std::runtime_error(message) {}
};

class Inspection final : public libdnf5::plugin::IPlugin {
public:
    using IPlugin::IPlugin;
    libdnf5::PluginAPIVersion get_api_version() const noexcept override { return {2, 0}; }
    const char *get_name() const noexcept override { return "brane_fixture"; }
    libdnf5::plugin::Version get_version() const noexcept override { return {0, 0, 1}; }
    const char *const *get_attributes() const noexcept override { return attributes; }
    const char *get_attribute(const char *) const noexcept override { return nullptr; }

    void pre_transaction(const libdnf5::base::Transaction &transaction) override {
        bool inbound = false, found = false;
        std::ifstream installed("/opt/branespace-hook-test/version");
        std::string before;
        installed >> before;
        std::ofstream observed(root / "observed");
        observed << before << '\n';
        for (const auto &item : transaction.get_transaction_packages()) {
            const auto package = item.get_package();
            if (package.get_name() != "branespace-hook-test") continue;
            found = true;
            if (libdnf5::transaction::transaction_item_action_is_inbound(item.get_action())) {
                if (inbound || before != "1" || package.get_version() != "2")
                    throw Rejected("Unexpected fixture upgrade");
                inbound = true;
                const auto path = package.get_package_path();
                observed << path << '\n';
                std::ifstream candidate(path, std::ios::binary);
                std::ofstream copy(root / "candidate-copy", std::ios::binary);
                if (!candidate || !copy) throw Rejected("Missing fixture candidate");
                copy << candidate.rdbuf();
                copy.flush();
                if (!copy) throw Rejected("Unreadable fixture candidate");
            }
        }
        observed.close();
        if (!found || (!inbound && before != "2")) throw Rejected("Unexpected fixture removal");
        if (std::filesystem::exists(root / "reject")) throw Rejected("Fixture rejects before mutation");
        std::ofstream ready(root / (inbound ? "prepared" : "removal-prepared"));
        ready << "ready\n";
        if (!ready) throw Rejected("Cannot record fixture preparation");
    }

    void post_transaction(const libdnf5::base::Transaction &) override {
        std::ofstream report(root / "after");
        std::ifstream installed("/opt/branespace-hook-test/version");
        std::string value;
        if (installed >> value) report << value;
        else report << "absent";
    }
};
}  // namespace

libdnf5::PluginAPIVersion libdnf_plugin_get_api_version() { return {2, 0}; }
const char *libdnf_plugin_get_name() { return "brane_fixture"; }
libdnf5::plugin::Version libdnf_plugin_get_version() { return {0, 0, 1}; }
libdnf5::plugin::IPlugin *libdnf_plugin_new_instance(
    libdnf5::LibraryVersion, libdnf5::plugin::IPluginData &data, libdnf5::ConfigParser &) {
    try { return new Inspection(data); }
    catch (...) { last_exception = std::current_exception(); return nullptr; }
}
void libdnf_plugin_delete_instance(libdnf5::plugin::IPlugin *value) { delete value; }
std::exception_ptr *libdnf_plugin_get_last_exception() { return &last_exception; }
