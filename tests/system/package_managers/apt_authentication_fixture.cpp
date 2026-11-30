#include "../../../tools/web_shell/package_apt/signature.hpp"
#include "../../../tools/web_shell/package_apt/authentication.hpp"
#include "../../../tools/web_shell/package_apt/deb_stage.hpp"
#include "../../../tools/web_shell/package_apt/protocol.hpp"
#include <apt-pkg/configuration.h>
#include <apt-pkg/error.h>
#include <apt-pkg/init.h>
#include <iostream>

int main(int argc, char **argv) {
    try {
        if (argc < 2 || !pkgInitConfig(*_config)) return 75;
        if (std::string(argv[1]) == "signature" && argc == 4) {
            branespace::package_apt::verify_release_signature(argv[2], argv[3]);
            std::cout << "verified\n";
        } else if (std::string(argv[1]) == "candidate" && argc == 8) {
            if (!ReadConfigFile(*_config, argv[7])) return 75;
            std::cout << branespace::package_apt::authenticate_deb(
                {argv[2], argv[3], argv[4], argv[5]}, argv[6]) << '\n';
        } else if (std::string(argv[1]) == "hook" && argc == 3) {
            auto transaction = branespace::package_apt::read_transaction(std::cin, "branespace-rd");
            if (!transaction) return 0;
            const auto &selected = std::get<branespace::package_apt::Candidate>(transaction->package);
            const std::filesystem::path workspace(argv[2]);
            const auto digest = branespace::package_apt::authenticate_deb(selected, workspace / "proof");
            const auto staged = branespace::package_apt::stage_deb({selected.package, workspace / "stage",
                digest, selected.name, selected.version, selected.architecture, BRANE_APT_DISTRIBUTION});
            std::cout << staged.application_sha256 << '\n';
        } else if (std::string(argv[1]) == "protocol" && argc == 2) {
            auto transaction = branespace::package_apt::read_transaction(std::cin, "branespace-rd");
            if (transaction) std::visit([](const auto &package) { std::cout << package.version << '\n'; }, transaction->package);
        } else return 75;
        return 0;
    } catch (const std::exception &error) {
        std::cerr << error.what() << '\n';
        _error->DumpErrors();
        return 75;
    }
}
