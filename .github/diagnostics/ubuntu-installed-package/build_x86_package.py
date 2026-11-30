'''Ordinary-user R&D package assembly for a fresh genuine Ubuntu build host.'''
import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

def digest(path):
    with path.open('rb') as data:
        return hashlib.file_digest(data,'sha256').hexdigest()

def main():
    parser=argparse.ArgumentParser()
    for name in ('core','runtime','wheelhouse','core-wheel','core-wheel-sha256','output','manifest'):
        parser.add_argument('--'+name,required=True)
    parser.add_argument('--assemble',action='store_true')
    args=parser.parse_args()
    if os.getuid()==0 or os.getuid()!=os.geteuid(): raise SystemExit('ordinary package builder required')
    facts=platform.freedesktop_os_release()
    if facts['ID']!='ubuntu' or facts['VERSION_ID']!='24.04' or platform.machine()!='x86_64':
        raise SystemExit('requires native Ubuntu 24.04 x86_64')
    core=Path(args.core).resolve(strict=True)
    runtime=Path(args.runtime).resolve(strict=True)
    wheelhouse=Path(args.wheelhouse).resolve(strict=True)
    wheel=Path(args.core_wheel).resolve(strict=True)
    manifest=Path(args.manifest).resolve(strict=True)
    output=Path(args.output).resolve()
    if digest(manifest)!='34dd17ed14cdb45385a1c9506dc342239bb2a46650b348155b36677fe823a863':
        raise SystemExit('wheel selection differs from reviewed input')
    if digest(wheel)!=args.core_wheel_sha256: raise SystemExit('Core wheel digest differs')
    if not args.assemble:
        output.mkdir(mode=0o700)
        copy=output/'builder-runtime'
        shutil.copytree(runtime,copy,symlinks=True)
        python=copy/'bin/python3.14'
        files=[]
        for name,spec in json.loads(manifest.read_text()).items():
            path=wheelhouse/name
            if path.is_symlink() or not path.is_file() or digest(path)!=spec['sha256']: raise SystemExit('wheel failed integrity check: '+name)
            files.append(str(path))
        subprocess.run([str(python),'-I','-B','-m','pip','--isolated','--disable-pip-version-check','install','--no-compile','--no-index','--no-deps',*files,str(wheel)],check=True)
        subprocess.run([str(python),'-I','-B','-m','pip','--isolated','--disable-pip-version-check','check'],check=True)
        subprocess.run([str(python),'-I','-B',str(Path(__file__).resolve()),*sys.argv[1:],'--assemble'],check=True)
        return
    sys.path.insert(0,str(core))
    from tests.unit.release.web_shell_delivery.linux.test_package import LinuxPackagePreparationTests
    from tools.web_shell.delivery import linux_package
    from tools.web_shell.delivery.linux_package_payload import inventory,inventory_digest
    from tools.web_shell.linux.launcher import install_launcher
    from tools.web_shell.package_apt import build as apt
    tree=subprocess.check_output(['git','-C',str(core),'write-tree'],text=True).strip()
    if tree!='602ae417d2a0ed9a08a5040f99f385ff3cf5abd9': raise SystemExit('packaging source differs: '+tree)
    f=LinuxPackagePreparationTests('test_native_deb_includes_exact_hook_and_dependencies')
    f.setUp()
    try:
        real_binary=f.root/'native-command'; real_binary.mkdir(mode=0o700)
        compile_at=f.root/'compiler'; compile_at.mkdir(mode=0o700)
        install_launcher(real_binary,workspace=compile_at)
        for command in ('branespace','branespace-desktop'):
            f.write('bin/'+command,(real_binary/'bin/branespace').read_bytes(),executable=True)
        shutil.rmtree(f.app/'runtime')
        shutil.copytree(output/'builder-runtime',f.app/'runtime',symlinks=True)
        # Stabilize foreign extended/mode bits from installer hooks. Tree is this fresh private copy.
        for path in (f.app/'runtime').rglob('*'):
            if not path.is_symlink():
                mode=path.stat().st_mode
                path.chmod(0o700 if path.is_dir() or mode&0o111 else 0o600)
        distro=apt.APT_DISTRIBUTIONS[apt.host_distribution()]
        p=f.record['envelope']['support_profile']
        p['operating_system']['libc']['minimum']=distro.glibc
        p['service']['minimum']=distro.systemd
        f.select_native_architecture()
        f.configure_update('deb',revision=2)
        f.digest=inventory_digest(inventory(f.app))
        prepared=linux_package.prepare(app=f.app,workspace=output/'prepared',expected_sha256=f.digest,package_format='deb',package_name='branespace',package_revision=2)
        retained=output/'native'; retained.mkdir(mode=0o700)
        readback=dict(app=f.app,artifact=Path(prepared['package']),package_format='deb',package_name='branespace',package_revision=2,
                      expected_application_sha256=f.digest,expected_package_sha256=prepared['package_sha256'],expected_apt_hook_sha256=prepared['apt_hook_sha256'])
        # Existing checked-in test opens only a disposable GPG key and exercises full native signer/inspection.
        # Its release-evidence fixture is deliberately unqualified and records that condition.
        f._native_repository(retained,readback,linux_package.package_identity(prepared))
        transfer=output/'transfer'; transfer.mkdir(mode=0o700)
        shutil.copytree(retained/'repository/public/staging',transfer/'staging')
        public=next((transfer/'staging/apt/x86_64/pool').glob('*.deb'))
        assert digest(public)==prepared['package_sha256']
        record={'source_tree':tree,'wheel_sha256':digest(wheel),'archive_sha256':digest(public),'hook_sha256':prepared['apt_hook_sha256'],
                'architecture':prepared['architecture'],'apt_distribution':prepared['apt_distribution'],
                'release_qualified':False,'application':'real checked-in launcher, pinned CPython, real Core + server dependencies. Disposable template release envelope; packaged Web Shell admission not exercised.'}
        (transfer/'research.json').write_text(json.dumps(record,indent=2)+'\n')
        print(json.dumps(record),flush=True)
    finally:
        f.doCleanups()
if __name__=='__main__':main()

