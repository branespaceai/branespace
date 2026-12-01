"""Run the selected ordinary Safari case in the actual installed interpreter on this isolated host."""

import hashlib
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import zipfile

import branespace


def run(work,output):
    result={'stage':'installed code audit'}
    try:
        assert Path(branespace.__file__).is_relative_to(Path(sys.prefix).resolve())
        source=work/'checkout/core';plugins=work/'checkout/plugins';verifier=work/'checkout/verifier'
        selected=json.loads((work/'selection.json').read_bytes())
        wheel=work/'wheels/branespace-0.1.0-py3-none-any.whl'
        site=Path(branespace.__file__).parent.parent
        with zipfile.ZipFile(wheel) as z:
            names=[n for n in z.namelist() if n.startswith('branespace/') and not n.endswith('/')]
            assert len(names)==4178 and all((source/n).read_bytes()==(site/n).read_bytes()==z.read(n) for n in names)
        result['installedSourceByteMatches']=len(names)
        assert (site/'usearch').is_dir() and (site/'numpy').is_dir()
        sys.path.insert(0,str(verifier)); sys.path.insert(0,str(work/'observation'))
        from short_spatial_failure import observing_short
        from short_spatial_cold import measure
        from tools.web_shell.runtime_harness import runtime
        from tools.web_shell_browser_support.runtime import capture_safari_runtime_coordinates
        runtime._CORE_REPOSITORY_ROOT=source
        def fp(path):return hashlib.file_digest(path.open('rb'),'sha256').hexdigest()
        base=work/'product'
        lockpath=base/'compatibility-lock.json';envelope=base/'shell-compatibility.json';shell=base/'branespace-web-shell-0.1.0.tar.gz'
        lock=json.loads(lockpath.read_bytes());roles={name:plugins/lock['source_pins'][role]['source_subpath'] for role,name in runtime._CONTEXT_ROLE_BY_RELEASE_ROLE.items()}
        contract=source/'docs/release/0.1.0-web-shell-integration-v2.md'
        assert fp(contract)=='0d46b06919f5144b5750dfdfbfa2b607f362985350b49040e0d2c8fca131fd26'
        spec=SimpleNamespace(shell_archive=shell,core_wheel=wheel,shell_compatibility=envelope,compatibility_lock=lockpath,
                            integration_contract=contract,repositories=roles,runtime_pin=selected['core'],expected_shell_compatibility_sha256='sha256:'+fp(envelope))
        result['stage']='native Safari coordinates'
        listener=capture_safari_runtime_coordinates()
        facts=listener.as_dict()
        pairs={'safaridriver_binary_sha256':'0e113cd573e6cfdcf0329107c78c50fca01a15ed448e1b6827042df5335d33e8',
               'safari_executable_sha256':'773bfd818b5b924d34a8749248203a6bab1c9af3b6aa8c2c93bef3ae6ce9dc79',
               'safari_info_plist_sha256':'c7a2287bf108c42ed733c53dfa337f520da4ebb52a905216f8703da225750bbd'}
        assert all(facts[k]=='sha256:'+v for k,v in pairs.items()) and facts['safari_build']=='22625.1.29.11.28' and facts['safari_version']=='27.0.1'
        result['portableSafariFingerprints']=pairs
        context=SimpleNamespace(spec=spec,lock=lock,source_pins=lock['source_pins'],installed_python=Path(sys.executable),safari=listener)
        result['stage']='two real sessions and provider loss'
        with observing_short() as trace:
            result['observation']=trace
            measured=measure(context)
        result['actual']=measured;result['stage']='passed'
    except Exception as exc:
        result['errorClass']=type(exc).__name__
        if 'observation' not in result:
            root=exc.__traceback__
            while root.tb_next is not None:root=root.tb_next
            result['line']=root.tb_lineno
        elif type(exc).__name__=='WebShellAcceptanceError':
            # Only exact source-owned labels. Never emit a diagnostic body, URL, selection or browser credential.
            known={'Safari origin preflight was not empty','Spatial desktop reader requires a 1040 CSS pixel viewport','Spatial provider loss was not a closed 503','Spatial unavailable projection fabricated targets','Spatial browser binding changed before origin cleanup','Safari origin storage custody failed','Spatial provider-loss HTTP evidence disappeared','stable Safari phase failed closed','Safari retained trusted launch material in its URL','Safari resource history retained launch material','installed Web Shell stable catalog capture failed','installed Web Shell process did not stop','installed product element was unavailable','Spatial provider-loss session was not populated','Cold Spatial workspace did not restore a populated session'}
            result['knownGuard']=str(exc) if str(exc) in known else 'other source guard'
    output.write_text(json.dumps(result,sort_keys=True,indent=2)+'\n')
    return int(result['stage']!='passed')


if __name__=='__main__':
    assert os.environ.get('GITHUB_ACTIONS')=='true' and os.environ.get('GITHUB_REPOSITORY')=='branespaceai/branespace'
    raise SystemExit(run(Path(sys.argv[1]),Path(sys.argv[2])))
