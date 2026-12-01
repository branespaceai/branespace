"""Reopen the independently selected application from public sources and build with stock dpkg."""
from pathlib import Path
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys

ROOT=Path('/work')
APP=ROOT/'expanded/opt/branespace'
CORE=Path('/source/core')
LAUNCHER=Path('/source/launcher')
PLUGINS=Path('/source/plugins')
CORE_REF='7090bd59cf6956125ba3679070330ab82a862c18'
PLUGINS_REF='0d7980e06053c835890f0068db23f0c8851a55e9'
WORKER_SHA='62d053e3b0d8145393aea0ae6176b532853c91566a9dc6b2cfaf0f660c08b247'
STARTER_SHA='5024e951b4b4df3d79fe3b8f0c623ef42f7f3dc23e30d4a2c8598a94ccb9777b'
RUNTIME_SHA='d38b7a75bcb295bd29da7e6fe9a2c38bb802104cb703164d4a3a584ce4f37be3'
LOCK_SHA='dfdc39e545fea3b4b84307d7a164d29915bc0ac8e68fd3e75311ad78bfd9094d'
ENVELOPE_SHA='f615ad28c28657407ba225c63afe7f8b0dd08efd6a904c058ddb7f8658e57dd2'
APP_SHA='e0dc1b3661a4d65ed22aa3d3f0cfa0335c36e5638c5e5539203799d37b0bafa5'

def sha(path):
    with path.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()

def emit(path, value, *, compact=False):
    data=json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')) if compact else json.dumps(value,sort_keys=True,indent=2)+'\n'
    path.write_text(data)

def read(path):return json.loads(path.read_bytes())

def relocate_paths(value):
    """Restore the paths of the independently captured, digest-bound native build record."""
    if isinstance(value,str):return value.replace('/work/build/work-desktop/','/work/building/')
    if isinstance(value,dict):return {k:relocate_paths(v) for k,v in value.items()}
    if isinstance(value,list):return [relocate_paths(v) for v in value]
    return value

def launcher():
    sys.path.insert(0,str(LAUNCHER))
    from tools.web_shell.linux.launcher import install_launcher
    from tools.web_shell.linux.desktop_entry import install_desktop
    from tools.web_shell.linux.python_archive import runtime_inventory
    from tools.web_shell.linux.application_runtime import inspect_native_runtime
    payload=ROOT/'launcher-payload'; workspace=ROOT/'launcher-work'
    payload.mkdir(mode=0o700);workspace.mkdir(mode=0o700)
    install_launcher(payload,workspace=workspace);install_desktop(payload)
    files=runtime_inventory(payload/'bin'); images=inspect_native_runtime(payload/'bin',workspace,label_prefix='command',architecture='x86_64')
    for name in ('branespace','branespace-desktop'):assert sha(payload/'bin'/name)==WORKER_SHA
    emit(ROOT/'launcher-images.json',images);emit(ROOT/'launcher-files.json',files)

def reopen():
    sys.path.insert(0,str(CORE))
    from tools.web_shell.distribution.starter_plugins import capture_starter_plugins,PluginSource
    from tools.web_shell.delivery.linux_distribution import write_distribution
    from tools.web_shell.delivery.linux_coordinates import PackageCoordinates
    from tools.web_shell.delivery.linux_package_payload import inventory,inventory_digest
    from branespace.app.runtime.web_shell.installed_core import validate_desktop_runtime_binding
    starter=ROOT/'starter';starter.mkdir(mode=0o700)
    capture_starter_plugins((PluginSource(CORE,CORE_REF,'plugins'),PluginSource(PLUGINS,PLUGINS_REF,'.'),PluginSource(PLUGINS,PLUGINS_REF,'agentic_computer_resource_local/plugins')),starter,computer_plugin_id='ai.branespace.provider.computer.local_linux')
    assert sha(starter/'starter-plugins.json')==STARTER_SHA
    for p in starter.iterdir():
        dest=APP/p.name
        if dest.is_dir():shutil.rmtree(dest)
        else:dest.unlink()
        p.rename(dest)
    for n in ('branespace','branespace-desktop'):shutil.copyfile(ROOT/'launcher-payload/bin'/n,APP/'bin'/n)
    runtime=APP/'runtime/desktop-runtime.json'; record=read(runtime)
    record.update(command_files=read(ROOT/'launcher-files.json'),command_native_images=read(ROOT/'launcher-images.json'),starter_inventory_sha256=STARTER_SHA)
    record['wheel_native_images']=relocate_paths(record['wheel_native_images']);emit(runtime,record);assert sha(runtime)==RUNTIME_SHA
    application=APP/'application-preparation.json'; old=read(application)
    old['runtime']=record;old['probes']=relocate_paths(old['probes']);emit(application,old)
    release=APP/'release';lock=release/'compatibility-lock.json'; data=read(lock)
    data['artifacts']['runtime_preparation']['sha256']='sha256:'+RUNTIME_SHA;data['artifacts']['starter_inventory']['sha256']='sha256:'+STARTER_SHA
    emit(lock,data,compact=True);assert sha(lock)==LOCK_SHA
    envelope=release/'shell-compatibility.json'; data=read(envelope);data['core']['compatibility_lock_sha256']='sha256:'+LOCK_SHA
    emit(envelope,data,compact=True);assert sha(envelope)==ENVELOPE_SHA
    validate_desktop_runtime_binding(read(lock),preparation_bytes=runtime.read_bytes(),starter_bytes=(APP/'starter-plugins.json').read_bytes())
    (APP/'desktop.json').write_text(json.dumps({'schema':'branespace.desktop_app.v1','compatibility_sha256':'sha256:'+ENVELOPE_SHA},sort_keys=True)+'\n')
    (APP/'distribution.json').unlink();write_distribution(APP,{'origin':'https://branespace.ai','channel':'production','track':'stable'},identity=PackageCoordinates('branespace','0.1.0',2),package_format='deb')
    values=inventory(APP);actual=inventory_digest(values);print('Compared independently selected application',len(values),actual,flush=True)
    assert len(values)==14645 and actual==APP_SHA

def package():
    sys.path.insert(0,str(CORE))
    from tools.web_shell.delivery.linux_package import prepare
    assert platform.freedesktop_os_release()['VERSION_ID']=='26.04' and subprocess.check_output(['dpkg','--print-architecture'],text=True).strip()=='amd64' and platform.machine()=='x86_64' and os.getuid()!=0
    work=ROOT/'stock-package';out=ROOT/'export';out.mkdir(mode=0o700)
    p=prepare(app=APP,workspace=work,expected_sha256=APP_SHA,package_format='deb',package_name='branespace',package_revision=2)
    deb=out/'branespace_0.1.0-2_amd64.deb';shutil.copyfile(p['package'],deb)
    assert sha(deb)==p['package_sha256'] and p['archive_payload_verified'] and p['application_entries']==14645
    shutil.copyfile(work/'preparation.json',out/'preparation.json');shutil.copyfile(APP/'distribution.json',out/'distribution.json')
    for name in ('shell-compatibility.json','compatibility-lock.json'):shutil.copyfile(APP/'release'/name,out/name)
    emit(out/'intel-build.json',dict(cpu=platform.processor(),machine=platform.machine(),kernel=platform.release(),distro=platform.freedesktop_os_release()['PRETTY_NAME'],package=p['package_sha256'],app=APP_SHA,files={j.name:sha(j) for j in out.iterdir()}))
    print('Actual unsigned Resolute native package',p['package_sha256'],p['application_sha256'],flush=True)

if __name__=='__main__':
    os.umask(0o077)
    {'launcher':launcher,'reopen':reopen,'package':package}[sys.argv[1]]()
