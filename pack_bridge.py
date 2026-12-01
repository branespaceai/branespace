"""Transfer only a frozen Chocolatey recipe; pack it with the ordinary Prague native CLI."""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import sysconfig
import tempfile
from xml.etree import ElementTree as ET
import zipfile


NAME = 'branespace.0.1.0.1.nupkg'
SOURCES = {'branespace.nuspec', 'tools/branespace.ps1', 'tools/chocolateyInstall.ps1',
           'tools/chocolateyUninstall.ps1', 'tools/payload.json'}
HEX = re.compile('[a-f0-9]{64}')


def check(condition, message):
    if not condition:
        raise ValueError(message)


def decode(data):
    def distinct(items):
        obj = dict(items)
        check(len(items) == len(obj), 'Duplicate record member.')
        return obj
    return json.loads(data, object_pairs_hook=distinct)


def facts(raw):
    return {'sha256': hashlib.sha256(raw).hexdigest(), 'bytes': len(raw)}


def encoded(obj):
    return (json.dumps(obj, sort_keys=True, indent=2) + '\n').encode('ascii')


def small_file(path, limit):
    info = path.lstat()
    check(stat.S_ISREG(info.st_mode) and not path.is_symlink() and info.st_nlink == 1
          and not getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
          and 0 < info.st_size <= limit, 'Input must be one bounded ordinary file.')
    data = path.read_bytes()
    check(len(data) == info.st_size, 'Input changed during capture.')
    return data


def members(raw, limit):
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        rows = archive.infolist()
        check(0 < len(rows) <= 12 and sum(x.file_size for x in rows) <= limit
              and len({x.filename.casefold() for x in rows}) == len(rows)
              and all(not x.is_dir() and not x.flag_bits & 1 and 0 < x.file_size <= 1024**2
                      and stat.S_IFMT(x.external_attr >> 16) in (0, stat.S_IFREG) for x in rows),
              'Unexpected ZIP tree or member size.')
        return {x.filename: archive.read(x) for x in rows}


def validate_sources(files, core, manifest_sha):
    check(set(files) == SOURCES and re.fullmatch('[a-f0-9]{40}', core) and HEX.fullmatch(manifest_sha)
          and facts(files['tools/payload.json'])['sha256'] == manifest_sha, 'Wrong recipe layout or identity.')
    manifest = decode(files['tools/payload.json'])
    check(manifest['schema'] == 'branespace.windows_download.v1' and manifest['version'] == '0.1.0'
          and manifest['architecture'] == 'x86_64', 'Unexpected recipe manifest identity.')
    raw = files['branespace.nuspec']
    check(len(raw) <= 16384 and b'<!DOCTYPE' not in raw.upper() and b'<!ENTITY' not in raw.upper(),
          'Unexpected NuSpec document.')
    root = ET.fromstring(raw); n = '{http://schemas.microsoft.com/packaging/2015/06/nuspec.xsd}'
    check(root.tag == n+'package' and [x.tag for x in root] == [n+'metadata', n+'files']
          and root[0].findtext(n+'id') == 'branespace' and root[0].findtext(n+'version') == '0.1.0.1'
          and len(root[1]) == 1 and root[1][0].tag == n+'file'
          and root[1][0].attrib == {'src':r'tools\**', 'target':'tools'}, 'Wrong NuSpec file selection.')


def read_selection(path):
    files = members(small_file(path, 2*1024**2), 2*1024**2)
    selection = decode(files.pop('source.json'))
    check(set(selection) == {'core','manifest_sha256','source_files','scope'}
          and selection['scope'] in ('real-owner','private-fixture')
          and selection['source_files'] == {key:facts(value) for key,value in files.items()}, 'Source receipt differs.')
    validate_sources(files, selection['core'], selection['manifest_sha256'])
    return selection, files


def select(args):
    paths = args.recipe.rglob('*')
    check({p.relative_to(args.recipe).as_posix() for p in paths} == SOURCES | {'tools'}, 'Different renderer tree.')
    files = {key:small_file(args.recipe/key, 1024**2) for key in SOURCES}
    validate_sources(files, args.core, args.manifest_sha)
    selection = {'core':args.core,'manifest_sha256':args.manifest_sha,'scope':args.scope,
                 'source_files':{key:facts(value) for key,value in files.items()}}
    with args.output.open('xb') as target, zipfile.ZipFile(target,'w',compression=zipfile.ZIP_DEFLATED) as z:
        for key,value in sorted({**files,'source.json':encoded(selection)}.items()):
            z.writestr(key,value)
    checked,_=read_selection(args.output)
    check(checked==selection,'Selection did not round trip.')
    print(facts(args.output.read_bytes())['sha256'])


def package_receipt(package, selection, sources):
    entries = members(package, 8*1024**2)
    base = SOURCES | {'[Content_Types].xml', '_rels/.rels'}
    extra = set(entries)-base
    check(len(entries)==8 and set(entries) >= base and len(extra)==1
          and re.fullmatch(r'package/services/metadata/core-properties/[a-f0-9]{32}\.psmdcp', next(iter(extra)))
          and all(entries[name] == sources[name] for name in SOURCES if name.startswith('tools/')),
          'The packed unsigned recipe differs from the guest materialized sources.')
    return {'schema':'branespace.windows_unsigned_chocolatey.v1', 'version':'0.1.0.1',
            'pack_host':'windows-server-2025-x64', 'packer':'chocolatey','packer_version':'2.7.4',
            'core':selection['core'], 'manifest_sha256':selection['manifest_sha256'],
            'source_files':selection['source_files'],'scope':selection['scope'],'package_name':NAME,
            'package_sha256':facts(package)['sha256'],'package_bytes':len(package),
            'members':{k:facts(v) for k,v in entries.items()},'signed':False,'qualified':False}


def pack(args):
    selection,files=read_selection(args.source)
    check(facts(args.source.read_bytes())['sha256']==args.source_sha,'Selected package input bytes differ.')
    check(sys.platform=='win32' and sysconfig.get_platform()=='win-amd64','Pack in native Prague Windows x64.')
    windows=sys.getwindowsversion(); process=ctypes.c_ushort(); native=ctypes.c_ushort()
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    check(windows.build==26100 and windows.product_type==3 and kernel.IsWow64Process2(
          ctypes.c_void_p(-1),ctypes.byref(process),ctypes.byref(native)) and process.value==0 and native.value==0x8664,
          'Different Windows host or ABI.')
    choco=shutil.which('choco.exe');check(choco,'Chocolatey CLI unavailable.')
    args.output.mkdir(mode=0o700)
    work=args.output/'source';work.mkdir();(work/'tools').mkdir()
    for name,data in files.items(): (work/name).write_bytes(data)
    feed=args.output/'feed';feed.mkdir()
    def call(*argv):
        result=subprocess.run([choco,*argv],cwd=work,stdin=subprocess.DEVNULL,capture_output=True,timeout=90)
        check(result.returncode==0,'Native Chocolatey command did not complete.')
        return result.stdout.decode('utf-8','replace').strip()
    check(call('--version')=='2.7.4','The trusted packer must be Chocolatey 2.7.4.')
    call('pack',str((work/'branespace.nuspec').resolve()),'--outputdirectory',str(feed.resolve()),'--no-progress')
    check({p.name for p in feed.iterdir()}=={NAME},'Unexpected packer output.')
    package=small_file(feed/NAME,16*1024**2);receipt=package_receipt(package,selection,files)
    output=args.output/'return.zip'
    with output.open('xb') as target, zipfile.ZipFile(target,'w',compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr(NAME,package);z.writestr('unsigned-recipe.json',encoded(receipt))
    print(encoded({'return_sha256':facts(output.read_bytes())['sha256'],'package_sha256':receipt['package_sha256'],
                   'package_bytes':receipt['package_bytes'],'scope':selection['scope']}).decode().strip())


def verify(args):
    selection,files=read_selection(args.source)
    returned=small_file(args.returned,17*1024**2)
    check(facts(returned)['sha256']==args.return_sha,'Returned ZIP differs from the native transfer receipt.')
    raw=members(returned,17*1024**2)
    check(set(raw)=={NAME,'unsigned-recipe.json'},'Unexpected Prague return.')
    receipt=package_receipt(raw[NAME],selection,files)
    check(encoded(receipt)==raw['unsigned-recipe.json'],'Native package receipt differs from independent readback.')
    revision=subprocess.check_output(['git','-C',str(args.repo),'rev-parse','HEAD'],text=True).strip()
    check(revision==selection['core'] and not subprocess.check_output(['git','-C',str(args.repo),'status','--porcelain']),
          'Use the exact clean Core release renderer.')
    with tempfile.TemporaryDirectory(prefix='branespace-packed-recipe-') as tmp:
        checkdir=Path(tmp);recipe=checkdir/'recipe';(recipe/'tools').mkdir(parents=True)
        for name,body in files.items(): (recipe/name).write_bytes(body)
        pkg=checkdir/NAME;pkg.write_bytes(raw[NAME])
        observed=subprocess.check_output([str(args.release_python),'-B','-m','tools.web_shell.windows.signing.chocolatey_recipe',
            'capture','--recipe',str(recipe),'--package',str(pkg)],cwd=args.repo,text=True).strip()
        check(observed==receipt['package_sha256'],'The frozen product renderer refused the returned native package.')
    args.output.mkdir(mode=0o700)
    for name,body in raw.items(): (args.output/name).write_bytes(body)
    print(receipt['package_sha256'])


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__); modes=cli.add_subparsers(dest='mode',required=True)
    a=modes.add_parser('select');a.add_argument('--recipe',type=Path,required=True);a.add_argument('--core',required=True)
    a.add_argument('--manifest-sha',required=True);a.add_argument('--scope',choices=('real-owner','private-fixture'),required=True)
    b=modes.add_parser('pack');b.add_argument('--source-sha',required=True)
    c=modes.add_parser('verify');c.add_argument('--returned',type=Path,required=True);c.add_argument('--return-sha',required=True)
    c.add_argument('--repo',type=Path,required=True);c.add_argument('--release-python',type=Path,required=True)
    for item in (b,c): item.add_argument('--source',type=Path,required=True)
    for item in (a,b,c): item.add_argument('--output',type=Path,required=True)
    args=cli.parse_args();{'select':select,'pack':pack,'verify':verify}[args.mode](args)
