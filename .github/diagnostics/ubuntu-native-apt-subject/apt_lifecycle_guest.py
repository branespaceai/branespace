"""Install a just-authenticated signed target in this new offline VM, run Core, and remove it."""
from pathlib import Path
import hashlib
import json
import os
import platform
import pwd
import shutil
import signal
import socket
import subprocess
import time
from urllib.request import build_opener, ProxyHandler

root=Path('/q')
selected=root/'ordinary/native/in/selection.json'
subject=json.loads(selected.read_bytes())
signed=root/'ordinary/native/in/signed'
signed_read=root/'ordinary/native/native/admission/native-signed-readback.json'
receipt=json.loads(signed_read.read_bytes())
distro,arch=subject['distribution'],subject['architecture']
assert os.geteuid()==0 and platform.freedesktop_os_release()['ID']+'/'+platform.freedesktop_os_release()['VERSION_ID']==distro
assert platform.machine()=={'arm64':'aarch64','x86_64':'x86_64'}[arch] and os.uname().release==subject['native_kernel']
assert receipt['stock_manager_authenticated_and_downloaded'] and receipt['signer']=='436605859CA9E92B0D52DB1918099D3764EAA143' and receipt['valid_until']==1798718400
assert receipt['source']==subject['core'] and receipt['final_packages']['branespace']==subject['package_sha256']
assert os.path.ismount('/q') and Path('/mnt/braneq/route.txt').is_file()
user=pwd.getpwnam('braneapt')
assert user.pw_uid>=1000 and user.pw_gid>0
pkg='branespace'; version='0.1.0-1'; name=pkg+'='+version
step='initial-custody'
safe_env={'HOME':'/root','PATH':'/usr/sbin:/usr/bin:/sbin:/bin','LC_ALL':'C','DEBIAN_FRONTEND':'noninteractive'}
private=(root/'native-lifecycle-private.log').open('xb')
def command(*args,ordinary=False,capture=False,secs=150):
 opts={'env':dict(safe_env),'stderr':private,'stdout':subprocess.PIPE if capture else private,'stdin':subprocess.DEVNULL,
       'cwd':'/','timeout':secs,'check':True}
 if ordinary: opts.update(user=user.pw_uid,group=user.pw_gid,extra_groups=[],env=dict(safe_env,HOME=user.pw_dir,USER=user.pw_name,LOGNAME=user.pw_name))
 return subprocess.run([str(x) for x in args],**opts).stdout
def sha(p):
 with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def signal_stage(marker):
 assert marker.replace('-','').isalnum()
 print('APT_LIFECYCLE_STAGE '+marker,flush=True)
def main():
 global step
 assert Path('/opt').is_dir() and not Path('/opt/branespace').exists() and not Path('/opt/.branespace.branespace-consumers').exists()
 assert shutil.disk_usage(root).free>2*1024**3
 dest=root/'package-root'
 assert (Path('/opt').stat().st_mode & 0o777)==0o755
 dest.mkdir(mode=0o755);dest.chmod(0o755)
 for path in Path('/opt').iterdir():
  assert path.name!='branespace' and not path.is_symlink()
  if path.is_dir():shutil.copytree(path,dest/path.name,symlinks=True)
  else:shutil.copy2(path,dest/path.name)
 command('/bin/mount','--bind',dest,'/opt')
 repo=root/'production-feed';shutil.copytree(signed/'public/production',repo)
 for child in (repo,*repo.rglob('*')):
  assert not child.is_symlink()
  child.chmod(0o755 if child.is_dir() else 0o644)
 feed=repo/'apt'/distro/arch
 assert sha(feed/'pool'/(subject['package_sha256']+'.deb'))==subject['package_sha256']
 key=repo/'application-key.asc';assert sha(key)=='b67ca960e59b0e153da2f168c258e68070bd8d4c41d531a8dd49dafb504ba35b'
 cpu={'arm64':'arm64','x86_64':'amd64'}[arch]
 sources=root/'branespace-signed.list';sources.write_text(f'deb [arch={cpu} signed-by={key}] {feed.as_uri()} production main\n');sources.chmod(0o644)
 apt=['/usr/bin/apt-get','-o','Dir::Etc::sourcelist='+str(sources),'-o','Dir::Etc::sourceparts=-',
      '-o','APT::Get::AllowUnauthenticated=false','-o','Acquire::Check-Valid-Until=true','-o','Acquire::AllowInsecureRepositories=false']
 def aptcmd(verb,*args):
  command(*apt,'-y',verb,*args,secs=175)
 step='apt-refresh';command(*apt,'update','--error-on=any');signal_stage(step)
 step='apt-install';command(*apt,'--simulate','--no-remove','install',name);command(*apt,'-y','--no-remove','install',name)
 def installed():
  return command('/usr/bin/dpkg-query','-W',"-f=${db:Status-Status} ${Version} ${Architecture}",pkg,capture=True).decode()
 assert installed()=='installed '+version+' '+cpu and sha(Path('/opt/branespace/distribution.json'))==subject['distribution_sha256'];signal_stage(step)
 step='ordinary-init';exe='/usr/bin/branespace';home=root/'ordinary/user-home'
 assert not home.exists() and command(exe,'--version',ordinary=True,capture=True).decode().strip()=='branespace 0.1.0'
 command(exe,'init','--home',home,'--storage-engine','sqlite',ordinary=True);signal_stage(step)
 step='ordinary-http';db=home/'data/branespace.sqlite3';assert db.is_file() and db.stat().st_uid==user.pw_uid
 with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
 env=dict(safe_env,HOME=user.pw_dir,USER=user.pw_name,LOGNAME=user.pw_name)
 child=subprocess.Popen([exe,'serve','--home',str(home),'--host','127.0.0.1','--port',str(port)],user=user.pw_uid,group=user.pw_gid,extra_groups=[],
    cwd='/',env=env,stdin=subprocess.DEVNULL,stdout=private,stderr=private)
 opener=build_opener(ProxyHandler({}));end=time.monotonic()+80;healthy=False
 try:
  while child.poll() is None and time.monotonic()<end:
   try:
    with opener.open('http://127.0.0.1:'+str(port)+'/api/v1/status',timeout=1.5) as response:
     result=json.loads(response.read(256*1024))
     healthy=response.status==200 and result.get('healthy') is True and isinstance(result.get('checks'),list) and bool(result['checks'])
    if healthy:break
   except OSError:pass
   time.sleep(.25)
 finally:
  if child.poll() is None:child.terminate()
  try:rc=child.wait(timeout=25)
  except subprocess.TimeoutExpired:child.kill();child.wait();raise
 assert healthy and rc in (0,-signal.SIGTERM);signal_stage(step)
 before=sha(db);ino=db.stat().st_ino
 step='apt-current';command(*apt,'update','--error-on=any');command(*apt,'-y','--only-upgrade','--no-remove','install',name)
 assert installed()=='installed '+version+' '+cpu;signal_stage(step)
 # The only publicly issued release is 0.1.0-1. An explicit same-release reinstall
 # uses the package manager's actual hook without claiming a between-version upgrade.
 step='apt-reinstall';command(*apt,'-y','--reinstall','--no-remove','install',name)
 assert installed()=='installed '+version+' '+cpu and sha(Path('/opt/branespace/distribution.json'))==subject['distribution_sha256'];signal_stage(step)
 step='apt-remove';aptcmd('remove',pkg)
 check=subprocess.run(['/usr/bin/dpkg-query','-W','-f=${db:Status-Status}',pkg],capture_output=True,env=safe_env)
 assert (check.returncode!=0 or check.stdout.strip()!=b'installed') and not Path('/opt/branespace').exists()
 assert db.is_file() and db.stat().st_ino==ino and sha(db)==before;signal_stage(step)
 out={'schema':'branespace.private.ubuntu_signed_native_lifecycle.v1','source':subject['core'],'selectionSha256':sha(selected),
  'productionSignedReadback':sha(signed_read),'packageSha256':subject['package_sha256'],'distribution':distro,'architecture':arch,'kernel':os.uname().release,
  'version':version,'nativeAptInstalled':True,'ordinaryCoreInitialized':True,'ordinaryCoreHealthHTTP':200,'ordinaryCoreHealthy':healthy,
  'currentVersionReachable':True,'sameVersionReinstallVerified':True,'nativeAptRemovalVerified':True,'separateUserDatabasePreserved':True}
 where=root/'public/lifecycle.json'
 with where.open('x') as outp:json.dump(out,outp,sort_keys=True,indent=2);outp.write('\n')
 print('APT_LIFECYCLE_OK '+sha(where),flush=True)
try:main()
except Exception as error:
 code=getattr(error,'returncode',None)
 print('APT_LIFECYCLE_FAILED',step,type(error).__name__,code if isinstance(code,int) else '-',flush=True)
 raise SystemExit(1)
finally:private.close()
