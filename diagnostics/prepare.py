"""Validate the sealed inputs, restore exact clean Git trees, and install the stock private wheel environment."""

from pathlib import Path, PurePosixPath
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile

ARCHIVE='7072f65ec57d8e5c85b6ba4f51bd60a7b442d4bd469c9eebd2ac095197b032ea'
SELECTION='f951ba2d9d8b0ca8e5c59b0cecc95fb70674f0cac81c19a9fcb4e0f6325ce38d'
CORE='faf1383421f40966e5d5976bfcc1ad502c259a40'
PLUGINS='acfb2b91762cb536f21ee5b95687e2b001a0cb2a'
VERIFIER='bae7fd85edbb37ddb72bce0624bfdbd78026a9e7'


def sha(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        for b in iter(lambda: f.read(1024*1024),b''): h.update(b)
    return h.hexdigest()


def quiet(*args, **kwargs):
    subprocess.run(args,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True,timeout=140,**kwargs)


def prepare(inputs,work,facts):
    assert inputs.stat().st_size==201349120 and sha(inputs)==ARCHIVE
    with tarfile.open(inputs,'r:') as tar:
        raw=tar.extractfile('selection.json').read(131072)
        assert hashlib.sha256(raw).hexdigest()==SELECTION
        selection=json.loads(raw);rows=selection['files'];members=tar.getmembers()
        assert len(members)==len(rows)+1==56 and {m.name for m in members}==set(rows)|{'selection.json'}
        assert (selection['core'],selection['plugins'],selection['verifier'])==(CORE,PLUGINS,VERIFIER)
        for m in members:
            name=PurePosixPath(m.name);assert m.isfile() and not name.is_absolute() and '..' not in name.parts and name.as_posix()==m.name and '\\' not in m.name
            if m.name=='selection.json': continue
            expected=rows[m.name];assert m.size==expected['bytes'] and 0<m.size<100_000_000
            dest=work/name; dest.parent.mkdir(parents=True,exist_ok=True)
            with dest.open('xb') as f:shutil.copyfileobj(tar.extractfile(m),f)
            assert sha(dest)==expected['sha256']
        (work/'selection.json').write_bytes(raw)
    facts['sealedMembers']=len(members);facts['stage']='immutable Git checkouts'
    work_sources=work/'checkout';work_sources.mkdir()
    old=os.umask(0o022)
    try:
        for name,commit,repo in [('core',CORE,'branespace'),('plugins',PLUGINS,'branespace_plugins'),('verifier',VERIFIER,'branespace')]:
            target=work_sources/name;quiet('git','init','-q',target)
            (target/'.git/shallow').write_text(commit+'\n')
            with (work/'source'/(name+'.pack')).open('rb') as f:quiet('git','-C',target,'index-pack','--stdin',stdin=f)
            quiet('git','-C',target,'remote','add','origin',f'https://github.com/branespaceai/{repo}.git')
            quiet('git','-C',target,'checkout','--detach','-q',commit)
            assert subprocess.check_output(['git','--no-optional-locks','-C',target,'rev-parse','HEAD']).decode().strip()==commit
            assert not subprocess.check_output(['git','--no-optional-locks','-C',target,'status','--porcelain'])
    finally:os.umask(old)
    facts['gitSubjects']=3;facts['stage']='admitted CPython installer'
    package=work/'python/python-3.14.5-macos11.pkg'
    signature=subprocess.check_output(['/usr/sbin/pkgutil','--check-signature',package],text=True,stderr=subprocess.DEVNULL,timeout=25)
    assert 'Python Software Foundation' in signature and 'Developer ID Installer' in signature
    quiet('/usr/bin/sudo','-n','/usr/sbin/installer','-pkg',package,'-target','/')
    base=Path('/Library/Frameworks/Python.framework/Versions/3.14/bin/python3.14')
    assert subprocess.check_output([base,'-I','-B','-c','import sys; print(sys.version.split()[0])']).decode().strip()=='3.14.5'
    facts['python']='3.14.5';facts['stage']='offline dependency install'
    env=work/'env';quiet(base,'-I','-B','-m','venv',env)
    exe=env/'bin/python';pip_args=[exe,'-I','-B','-m','pip','--isolated','install','--no-index','--no-deps','--no-compile','--no-cache-dir','--require-hashes','--disable-pip-version-check']
    wheelrows=[name for name in sorted(rows) if name.startswith('wheels/')]
    assert len(wheelrows)==45
    pipfile=work/'pinned-pip.txt';deps=work/'pinned-deps.txt'
    def line(name):return str(work/name)+' --hash=sha256:'+rows[name]['sha256']+'\n'
    pipfile.write_text(line('wheels/pip-26.1.1-py3-none-any.whl'))
    deps.write_text(''.join(line(s) for s in wheelrows if not s.startswith('wheels/pip-')))
    quiet(*pip_args,'-r',pipfile);quiet(*pip_args,'-r',deps)
    facts['installedWheelClosure']=len(wheelrows);facts['stage']='installed spatial control'
    return exe


def main(inputs,result):
    assert os.environ.get('GITHUB_ACTIONS')=='true' and os.environ.get('GITHUB_REPOSITORY')=='branespaceai/branespace'
    assert shutil.disk_usage(result.parent).free>1_500_000_000
    os.umask(0o077)
    work=Path(tempfile.mkdtemp(prefix='bsrd-',dir='/private/tmp'))
    facts={'stage':'sealed fixture','fixtureSha256':ARCHIVE,'selectionSha256':SELECTION,'core':CORE,'plugins':PLUGINS,'verifier':VERIFIER}
    try:
        exe=prepare(inputs,work,facts)
        child=work/'spatial.json'
        p=subprocess.run([exe,'-I','-B',Path(__file__).with_name('spatial.py'),work,child],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=390)
        facts['spatialExit']=p.returncode
        if child.is_file(): facts['spatial']=json.loads(child.read_bytes())
        if p.returncode==0 and facts.get('spatial',{}).get('stage')=='passed':facts['stage']='passed'
    except Exception as exc:
        facts['errorClass']=type(exc).__name__
        at=exc.__traceback__
        while at.tb_next is not None:at=at.tb_next
        facts['line']=at.tb_lineno
        if isinstance(exc,subprocess.CalledProcessError):facts['exit']=exc.returncode
    finally:
        result.write_text(json.dumps(facts,sort_keys=True,indent=2)+'\n')
        print(json.dumps({k:v for k,v in facts.items() if k!='spatial'},sort_keys=True))
    return int(facts['stage']!='passed')


if __name__=='__main__':raise SystemExit(main(Path(sys.argv[1]),Path(sys.argv[2])))
