#include "../../../tools/web_shell/package_apt/deb_stage.hpp"
#include <apt-pkg/error.h>
#include <iostream>
#include <stdexcept>

int main(int argc, char **argv) {
    try {
        if (argc != 8) return 75;
        auto result = branespace::package_apt::stage_deb({argv[1], argv[2], argv[3], argv[4], argv[5], argv[6], argv[7]});
        std::cout << result.application.string() << '\n' << result.application_sha256 << '\n'
                  << result.apt_integration << '\n';
        return 0;
    } catch (const std::exception &error) {
        std::cerr << error.what() << '\n';
        _error->DumpErrors();
        return 75;
    }
}
