"""Private package-mechanics R&D with the genuine native launcher and inert desktop evidence."""

import hashlib
import json
from pathlib import Path
import shutil
import sys
import tarfile

from tests.unit.release.web_shell_delivery.linux.test_package import LinuxPackagePreparationTests
from tools.web_shell.delivery import linux_package as pkg
from tools.web_shell.delivery.linux_distribution import write_distribution
from tools.web_shell.delivery.linux_package_payload import inventory,inventory_digest
from tools.web_shell.linux.launcher import install_launcher
import platform
assert platform.machine() == "x86_64"

out = Path(sys.argv[1])
out.mkdir(mode=0o700)
for child in ("launcher", "build-launcher", "unsigned"):
    (out/child).mkdir(mode=0o700)
install_launcher(out/"launcher",workspace=out/"build-launcher")
for rev in (1,2):
    test=LinuxPackagePreparationTests()
    test.setUp()
    try:
        test.update_configuration()
        target = test.app/"release/compatibility-lock.json"
        lock=json.loads(target.read_bytes())
        lock["release"]["version"]="0.1.0"
        lock["qualified_host"]["operating_system_version"]="6.12.0-284.el10.x86_64"
        test.write("release/compatibility-lock.json",json.dumps(lock).encode())
        envelope=test.record["envelope"]
        envelope["operating_system"]["version"]="6.12.0-284.el10.x86_64"
        profile=envelope["support_profile"]
        profile["operating_system"]["versions"]={"minimum":"6.12.0","maximum_exclusive":"6.12.1"}
        profile["operating_system"]["libc"]["minimum"]="2.39"
        profile["service"]["minimum"]=257
        test.select_native_architecture()
        for leaf in ("branespace", "branespace-desktop"):
            shutil.copyfile(out/"launcher/bin/branespace",test.app/"bin"/leaf)
            (test.app/"bin"/leaf).chmod(0o755)
        config=write_distribution(test.app,{"origin":"https://private.example.test","channel":"production","track":"stable"},
                                  identity=pkg.PackageCoordinates("branespace","0.1.0",rev),package_format="rpm")
        assert config["linux_distribution"] == "centos/10"
        selected=inventory_digest(inventory(test.app))
        result=pkg.prepare(app=test.app,workspace=out/f"build-{rev}",expected_sha256=selected,
                           package_format="rpm",package_name="branespace",package_revision=rev)
        dest=out/"unsigned"/f"r{rev}"
        dest.mkdir(mode=0o700)
        for field in ("package","dnf4_helper_package"):
            archived=Path(result[field])
            shutil.copyfile(archived,dest/archived.name)
        (dest/"preparation.json").write_text(json.dumps(result,indent=2)+"\n")
        with tarfile.open(dest/"application.tar","w") as archive:
            archive.add(test.app,arcname="app")
        print(rev,result["package_sha256"],result["dnf4_helper_package_sha256"],result["dnf4_library_sha256"],flush=True)
    finally:
        test.doCleanups()
